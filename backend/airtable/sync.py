"""App -> Airtable, one way: every service with its customer, truck, sale and goods (Airtable task 4).

    python -m backend.airtable.sync --check            tables, fields and choices; writes nothing
    python -m backend.airtable.sync --dry-run          what would be created and changed; writes nothing
    python -m backend.airtable.sync --first --new 2    the first sync; stops unless exactly 2 services are new
    python -m backend.airtable.sync                    normal run (the timer)
    python -m backend.airtable.sync --undo 7           put the values of run 7 back

Our database is the master. Each service has a fingerprint of everything we would send; a service whose fingerprint
did not change costs no request. For a changed one we read its records first and write only the fields that differ.
Record IDs are kept in ``airtable_sync``, so another plate or date changes the same record. Nothing is ever deleted
in Airtable, and a filled field is emptied only if its value is the one this program wrote last.

The log gets counts only. Plates, names and amounts are printed only with --dry-run and --undo, and only in a terminal.
"""

from __future__ import annotations

import argparse
import copy
import os
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from backend.airtable import fields as F
from backend.airtable.client import BATCH, Airtable, AirtableError, Record, Refused
from backend.airtable.records import Known, Ref, Service, Want, assign_names, build, load_rows
from backend.api.config import load_settings
from backend.api.matching import company_key

LOCK = 417_004  # pg advisory lock: two runs never work together
RETRY_REFUSED = timedelta(hours=1)
RETRY_COMPANY = timedelta(days=1)
WHOLE_TABLES_FROM = 40  # from this many services on, reading whole tables is cheaper
KEYS_PER_READ = 100
OLD_SALE_SKIPS = {F.B_SOURCE, F.B_WORK, F.G_PRICE}  # never written for sales that were there before the app
Key = tuple[str, str]  # (kind, app_key)


class SyncError(Exception):
    """The run cannot start, or must not go on. Safe to log."""


@dataclass
class Stored:
    """One row of airtable_sync."""

    record_id: str | None = None
    name: str | None = None
    sent: dict[str, Any] = field(default_factory=dict)
    old_sale: bool = False
    sent_hash: str | None = None
    failed_hash: str | None = None
    failed_at: datetime | None = None


@dataclass
class Step:
    """One record to create or change."""

    want: Want
    record: Record | None  # as it is in Airtable now; None = create
    fields: dict[str, Any]
    services: list[int]


@dataclass
class Result:
    sent: int = 0
    failed: int = 0
    steps: list[Step] = field(default_factory=list)
    look: list[str] = field(default_factory=list)
    run: int | None = None

    def created(self, kind: str) -> int:
        return sum(s.want.kind == kind and s.record is None for s in self.steps)


# ---------------------------------------------------------------- comparing


def _digits(value: Any) -> str:
    digits = "".join(c for c in str(value) if c.isdigit())
    return digits[3:] if len(digits) == 11 and digits.startswith("976") else digits


def is_empty(value: Any) -> bool:
    return value is None or value == "" or value == []


def same(kind: str, a: Any, b: Any) -> bool:
    """Is this the same value for Airtable? It leaves out empty fields and boxes without a tick."""
    if kind == F.CHECKBOX:
        return bool(a) == bool(b)
    if is_empty(a) or is_empty(b):
        return is_empty(a) and is_empty(b)
    if kind == F.LINK:
        return set(a) == set(b)
    if kind in (F.NUMBER, F.MONEY):
        return abs(float(a) - float(b)) < 1e-6
    return _digits(a) == _digits(b) if kind == F.PHONE else a == b


def differences(table: F.Table, wanted: dict[str, Any], now: dict[str, Any], sent: dict[str, Any]
                ) -> tuple[dict[str, Any], list[str]]:
    """(fields to write, fields that stay although they are empty in the app)."""
    changes: dict[str, Any] = {}
    kept: list[str] = []
    for fid, value in wanted.items():
        kind, current = table.fields[fid].type, now.get(fid)
        if same(kind, current, value) or (fid == F.C_NAME and not is_empty(current)):
            continue
        if not is_empty(value):
            changes[fid] = value
        elif fid == F.S_PAID and current == 0:
            continue  # "not paid" is already there
        elif fid in sent and same(kind, current, sent[fid]):
            changes[fid] = 0 if fid == F.S_PAID else [] if kind == F.LINK else None
        else:
            kept.append(fid)
    return changes, kept


# ---------------------------------------------------------------- our side


def load_state(connection: psycopg.Connection) -> dict[Key, Stored]:
    with connection.cursor(row_factory=dict_row) as cursor:
        rows = cursor.execute("SELECT kind, app_key, record_id, name, sent, old_sale, sent_hash, failed_hash, failed_at "
                              "FROM airtable_sync").fetchall()
    return {(r.pop("kind"), r.pop("app_key")): Stored(**r) for r in rows}


def save(connection: psycopg.Connection, key: Key, row: Stored) -> None:
    connection.execute(
        "INSERT INTO airtable_sync (kind, app_key, record_id, name, sent, old_sale, sent_hash, failed_hash, failed_at, "
        "sent_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, now()) ON CONFLICT (kind, app_key) DO UPDATE SET "
        "record_id = excluded.record_id, name = excluded.name, sent = excluded.sent, old_sale = excluded.old_sale, "
        "sent_hash = excluded.sent_hash, failed_hash = excluded.failed_hash, failed_at = excluded.failed_at, "
        "sent_at = now()",
        (*key, row.record_id, row.name, Jsonb(row.sent), row.old_sale, row.sent_hash, row.failed_hash, row.failed_at))


def next_run(connection: psycopg.Connection) -> int:
    return connection.execute("SELECT COALESCE(max(run), 0) + 1 FROM airtable_changes").fetchone()[0]


def load_products(connection: psycopg.Connection) -> dict[str, str]:
    products = dict(connection.execute("SELECT code, airtable_id FROM products").fetchall())
    missing = sorted(set(F.OIL_PRODUCT.values()) - set(products))
    if missing:
        raise SyncError(f"no product {', '.join(missing)} yet; run backend.airtable.products first. Nothing was sent")
    return products


# ---------------------------------------------------------------- one run


class Sync:
    """One pass. ``dry`` uses the same code, but writes neither to Airtable nor to our database."""

    def __init__(self, connection: psycopg.Connection, airtable: Airtable, *, dry: bool = False, full: bool = False,
                 now: datetime | None = None) -> None:
        self.db, self.air, self.dry, self.full = connection, airtable, dry, full
        self.now = now or datetime.now(timezone.utc)
        self.state = load_state(connection)
        self.result = Result()
        self.failed: dict[int, str] = {}
        self.located: dict[Key, Record | None] = {}
        self.tables: dict[str, list[Record]] = {}  # whole tables that were read
        self.services: list[Service] = []

    def save(self, key: Key) -> None:
        if not self.dry:
            save(self.db, key, self.state[key])

    # ---- what to send

    def prepare(self) -> list[Service]:
        """The services that need sending; with ``full`` all of them."""
        products = load_products(self.db)
        rows = load_rows(self.db)
        plates = [r for r in rows if r["identifier_type"] == "plate" and r["plate"]]
        known = {int(k): s.name for (kind, k), s in self.state.items() if kind == F.SERVICE_T and s.name}
        names = assign_names(plates, known)
        companies = self._companies({r["payer_company_id"]: r["payer_company"] for r in plates if r["payer"] == "company"})
        self.services = [build(r, names[r["id"]], companies, products) for r in plates]
        if self.full:
            self.result.look += [f"service {r['id']} ({r['day']}): the truck has no plate, so it is not sent"
                                 for r in rows if r not in plates]
            self.result.look += [f"{s.name}: deleted in the app, still in Airtable" for (kind, k), s in self.state.items()
                                 if kind == F.SERVICE_T and s.record_id and int(k) not in {r["id"] for r in rows}]
            return self.services
        return [s for s in self.services if self._is_due(s)]

    def _is_due(self, service: Service) -> bool:
        row = self.state.get((F.SERVICE_T, str(service.id)))
        if row is None or row.sent_hash == service.digest:
            return row is None
        waiting = row.failed_hash == service.digest and row.failed_at and self.now - row.failed_at < RETRY_REFUSED
        return not waiting

    def _companies(self, needed: dict[int, str]) -> dict[int, str | None]:
        """Record IDs of companies that pay, by name. Looked up once; a missing one again after a day."""
        def unknown(cid: int) -> bool:
            row = self.state.get((F.COMPANY_T, str(cid)))
            return (self.full or row is None or row.name != needed[cid]
                    or (row.record_id is None and self.now - row.failed_at >= RETRY_COMPANY))

        search = [cid for cid in needed if unknown(cid)]
        if search:
            found = defaultdict(list)
            for record in self.air.read(F.TABLES[F.COMPANY_T]):
                found[company_key(str(record["fields"].get(F.K_NAME) or ""))].append(record["id"])
            for cid in search:
                ids = found[company_key(needed[cid])]
                self.state[F.COMPANY_T, str(cid)] = Stored(record_id=ids[0] if len(ids) == 1 else None, name=needed[cid],
                                                           failed_at=self.now)
                self.save((F.COMPANY_T, str(cid)))
        return {cid: self.state[F.COMPANY_T, str(cid)].record_id for cid in needed}

    def wants(self, kind: str, services: Iterable[Service]) -> Iterator[tuple[Want, list[int]]]:
        """The records of this table for the services that did not fail. A customer or truck shared by several
        services comes once; the fields come from the service that decides them (the newest)."""
        merged: dict[str, tuple[Want, list[int]]] = {}
        for service in services:
            if service.id in self.failed:
                continue
            for want in [*service.wants, *self._gone_goods(service)]:
                if want.kind != kind:
                    continue
                if want.app_key not in merged:
                    merged[want.app_key] = (copy.deepcopy(want), [])
                merged[want.app_key][0].fields.update(want.fields)
                merged[want.app_key][1].append(service.id)
        yield from merged.values()

    def _gone_goods(self, service: Service) -> list[Want]:
        """Goods we know in Airtable that the service no longer has: a removed filter, or the oil of the old grade."""
        sid = str(service.id)
        codes = {k.split(":", 1)[1] for kind, k in self.state if kind == F.GOODS_T and k.split(":", 1)[0] == sid}
        if not codes:  # seen for the first time: an oil row of another grade may already be there
            codes = set(F.OIL_PRODUCT.values())
        codes -= {w.app_key.split(":", 1)[1] for w in service.wants if w.kind == F.GOODS_T}
        return [Want(F.GOODS_T, f"{sid}:{code}", f"{service.name} · {code}", {F.G_QUANTITY: 0}, stale=True)
                for code in sorted(codes)]

    # ---- what is in Airtable

    def locate(self, services: list[Service]) -> None:
        """Find every record before anything is written. A service with a doubtful record is held back as a whole."""
        owner = {s.record_id: key for key, s in self.state.items() if s.record_id and key[0] != F.COMPANY_T}
        whole = self.full or len(services) > WHOLE_TABLES_FROM
        problems: list[tuple[list[int], str]] = []
        for kind in F.ORDER:
            wants = list(self.wants(kind, services))
            records = self._read(kind, [w for w, _ in wants], whole)
            by_id = {r["id"]: r for r in records}
            by_name: dict[str, list[Record]] = defaultdict(list)
            for record in records:
                by_name[record["fields"].get(F.TABLES[kind].key) or ""].append(record)
            for want, ids in wants:
                key = (kind, want.app_key)
                try:
                    self.located[key] = self._match(key, want, by_id, by_name, owner)
                except SyncError as exc:
                    problems.append((ids, f"{F.TABLES[kind].name} «{want.name}»: {exc}"))
        for ids, reason in problems:
            for sid in ids:
                self.failed.setdefault(sid, reason)

    def _read(self, kind: str, wants: list[Want], whole: bool) -> list[Record]:
        table = F.TABLES[kind]
        if whole:
            self.tables[kind] = self.air.read(table)
            return self.tables[kind]
        tests = []
        for want in wants:
            row = self.state.get((kind, want.app_key), Stored())
            if row.record_id:
                tests.append(f"RECORD_ID()={_quoted(row.record_id)}")
            if not row.record_id or row.name != want.name:
                tests += [f"{{{table.key}}}={_quoted(n)}" for n in {want.name, row.name} - {None}]
        tests = sorted(set(tests))
        found: dict[str, Record] = {}
        for i in range(0, len(tests), KEYS_PER_READ):
            found.update({r["id"]: r for r in self.air.read(table, f"OR({','.join(tests[i:i + KEYS_PER_READ])})")})
        return list(found.values())

    def _match(self, key: Key, want: Want, by_id: dict[str, Record], by_name: dict[str, list[Record]],
               owner: dict[str, Key]) -> Record | None:
        row = self.state.get(key, Stored())
        named = {r["id"]: r for n in {want.name, row.name} - {None} for r in by_name.get(n, [])}
        if row.record_id:
            if row.record_id not in by_id:
                raise SyncError("this record was deleted in Airtable (restore it from the trash there)")
            if any(r["id"] != row.record_id for r in by_name.get(want.name, [])):
                raise SyncError("another record already has this key")
            return by_id[row.record_id]
        if len(named) > 1:
            raise SyncError("this key is there more than once")
        record = next(iter(named.values()), None)
        if record and owner.setdefault(record["id"], key) != key:
            raise SyncError("this record already belongs to another one of ours")
        app_id = record["fields"].get(F.S_APP_ID) if record else None
        if app_id is not None and str(int(app_id)) != want.app_key:
            raise SyncError(f"it has «Апп ID» {int(app_id)} there, but it is {want.app_key} in the app")
        return record

    # ---- writing

    def run(self) -> Result:
        services = self.prepare()
        if services:
            self._send(services)
        digests = {(F.SERVICE_T, str(s.id)): s.digest for s in self.services}
        self.result.failed = len(self.failed) if self.dry else sum(
            row.failed_hash is not None and row.failed_hash == digests.get(key) for key, row in self.state.items())
        return self.result

    def _send(self, services: list[Service]) -> None:
        for service in services:  # names first: they must stay the same if this run breaks off
            row = self.state.setdefault((F.SERVICE_T, str(service.id)), Stored())
            if row.record_id is None and row.name is None:
                row.name = service.name
                self.save((F.SERVICE_T, str(service.id)))
        self.locate(services)
        self.result.run = None if self.dry else next_run(self.db)
        for kind in F.ORDER:
            steps = [s for want, ids in self.wants(kind, services) if (s := self._step(want, ids)) is not None]
            for i in range(0, len(steps), BATCH):
                self._write(kind, steps[i:i + BATCH])
        for service in services:
            self._finish(service)

    def _resolve(self, value: Any) -> Any:
        if isinstance(value, Ref):
            return [self.state[value.kind, value.app_key].record_id]
        return [value.record_id] if isinstance(value, Known) else value

    def _step(self, want: Want, services: list[int]) -> Step | None:
        """Compare one record. None = nothing to write (then the record ID is remembered here)."""
        key, table = (want.kind, want.app_key), F.TABLES[want.kind]
        record, row = self.located[key], self.state.get(key, Stored())
        if want.stale and record is None:
            return None
        if want.kind == F.SALE_T and record and record["fields"].get(F.B_SOURCE) not in (None, F.APP):
            row.old_sale = True
        sale = row if want.kind == F.SALE_T else self.state.get((F.SALE_T, want.app_key.split(":")[0]), Stored())
        wanted = {table.key: want.name, **{f: self._resolve(v) for f, v in want.fields.items()}}
        if want.kind in (F.SALE_T, F.GOODS_T) and sale.old_sale:
            wanted = {f: v for f, v in wanted.items() if f not in OLD_SALE_SKIPS}
        self.state[key] = row
        if record is None:
            row.name = want.name
            self.save(key)  # before writing: if the answer gets lost, the next run knows what to look for
            return Step(want, None, {f: v for f, v in {**wanted, **want.create_only}.items() if not is_empty(v)}, services)
        changes, kept = differences(table, wanted, record["fields"], row.sent)
        self.result.look += [f"{table.name} «{want.name}»: «{table.fields[f].name}» is empty in the app, but "
                             f"{show(record['fields'].get(f))} in Airtable. It stays" for f in kept]
        if changes:
            return Step(want, record, changes, services)
        if row.record_id is None:
            row.record_id, row.name = record["id"], want.name
            self.save(key)
        return None

    def _write(self, kind: str, steps: list[Step]) -> None:
        table = F.TABLES[kind]
        if self.dry:
            for step in steps:
                self._done(step, step.record["id"] if step.record else f"new:{kind}:{step.want.app_key}")
            return
        self._remember_old_values(kind, [s for s in steps if s.record])
        payload = [{"id": s.record["id"] if s.record else None, "fields": s.fields} for s in steps]
        try:
            ids = self.air.write(table, payload)
        except Refused as exc:
            if len(steps) > 1:  # one bad record must not stop the other nine
                for step in steps:
                    self._write(kind, [step])
                return
            for sid in steps[0].services:
                self.failed.setdefault(sid, f"{table.name} «{steps[0].want.name}»: {exc}")
            return
        for step, record_id in zip(steps, ids, strict=True):
            self._done(step, record_id)

    def _remember_old_values(self, kind: str, steps: list[Step]) -> None:
        for step in steps:
            for fid, after in step.fields.items():
                log_change(self.db, self.result.run, kind, step.record["id"], fid, step.record["fields"].get(fid), after)

    def _done(self, step: Step, record_id: str) -> None:
        key = (step.want.kind, step.want.app_key)
        row = self.state[key]
        row.record_id, row.name = record_id, step.want.name
        row.sent = {**row.sent, **step.fields}
        with self.db.transaction():
            self.save(key)
            if step.record is None and not self.dry:
                log_change(self.db, self.result.run, step.want.kind, record_id, None, None, step.want.name)
        self.result.steps.append(step)

    def _finish(self, service: Service) -> None:
        key = (F.SERVICE_T, str(service.id))
        row = self.state[key]
        self.result.look += [f"{service.name}: {note}" for note in service.notes]
        if service.id in self.failed:
            self.result.look.append(f"{service.name}: NOT SENT. {self.failed[service.id]}")
            row.failed_hash, row.failed_at = service.digest, self.now
            for want in service.wants:  # a company deleted in Airtable would be refused forever: look it up again
                company = want.fields.get(F.S_COMPANY)
                for other, found in list(self.state.items()):
                    if company and other[0] == F.COMPANY_T and found.record_id == company.record_id:
                        found.record_id, found.failed_at = None, self.now - RETRY_COMPANY
                        self.save(other)
        else:
            row.sent_hash, row.failed_hash, row.failed_at = service.digest, None, None
            self.result.sent += 1
        self.save(key)


def _quoted(text: str) -> str:
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def log_change(connection: psycopg.Connection, run: int | None, kind: str, record_id: str, field_id: str | None,
               before: Any, after: Any) -> None:
    connection.execute("INSERT INTO airtable_changes (run, kind, record_id, field_id, before, after) "
                       "VALUES (%s, %s, %s, %s, %s, %s)", (run, kind, record_id, field_id, Jsonb(before), Jsonb(after)))


# ---------------------------------------------------------------- undo


def undo(connection: psycopg.Connection, airtable: Airtable, run: int) -> tuple[int, list[str]]:
    """Put the values from before ``run`` back, where Airtable still has ours. (fields put back, what is left to do)."""
    rows = connection.execute("SELECT kind, record_id, field_id, before, after FROM airtable_changes WHERE run = %s "
                              "ORDER BY id", (run,)).fetchall()
    if not rows:
        raise SyncError(f"there is no run {run}")
    new_run, count, left = next_run(connection), 0, []
    for kind in F.ORDER:
        mine = [r[1:] for r in rows if r[0] == kind]
        if not mine:
            continue
        table = F.TABLES[kind]
        now = {r["id"]: r["fields"] for r in airtable.read(table)}
        back: dict[str, dict[str, Any]] = defaultdict(dict)
        for record_id, fid, before, after in mine:
            if fid is None:
                left.append(f"{table.name} «{after}»: created by run {run}. Delete it in Airtable by hand")
                connection.execute("DELETE FROM airtable_sync WHERE kind = %s AND record_id = %s", (kind, record_id))
                continue
            kind_of, name = table.fields[fid].type, table.fields[fid].name
            current = now.get(record_id, {}).get(fid)
            if record_id not in now:
                left.append(f"{table.name} {record_id}: «{name}» not put back, the record is gone")
            elif same(kind_of, current, before):
                continue  # this change never arrived
            elif same(kind_of, current, after):
                back[record_id][fid] = before if before is not None else (
                    [] if kind_of == F.LINK else False if kind_of == F.CHECKBOX else None)
            else:
                left.append(f"{table.name} «{now[record_id].get(table.key)}»: «{name}» was changed again later. It stays")
        batch = [{"id": r, "fields": f} for r, f in back.items()]
        for i in range(0, len(batch), BATCH):
            for record in batch[i:i + BATCH]:
                for fid, value in record["fields"].items():
                    log_change(connection, new_run, kind, record["id"], fid, now[record["id"]].get(fid), value)
            airtable.write(table, batch[i:i + BATCH])
            for record in batch[i:i + BATCH]:
                count += len(record["fields"])
                connection.execute("UPDATE airtable_sync SET sent = sent - %s::text[], name = COALESCE(%s, name) "
                                   "WHERE kind = %s AND record_id = %s",
                                   (list(record["fields"]), record["fields"].get(table.key), kind, record["id"]))
    connection.execute("UPDATE airtable_sync SET sent_hash = NULL WHERE kind = %s", (F.SERVICE_T,))
    return count, left


# ---------------------------------------------------------------- check and screen


def check(airtable: Airtable) -> list[str]:
    """What in the base does not fit to fields.py; empty = all good."""
    base = {t["id"]: {f["id"]: f for f in t["fields"]} for t in airtable.schema()}
    problems = []
    for table in F.TABLES.values():
        if table.id not in base:
            problems.append(f"table {table.name} is missing")
            continue
        for fid, wanted in table.fields.items():
            found, where = base[table.id].get(fid), f"{table.name} «{wanted.name}»"
            if found is None:
                problems.append(f"{where} is missing")
                continue
            options = found.get("options") or {}
            if found["type"] not in F.AIRTABLE_TYPES[wanted.type]:
                problems.append(f"{where} is of type {found['type']}, not {wanted.type}")
            elif fid in F.LINKS and options.get("linkedTableId") != F.LINKS[fid]:
                problems.append(f"{where} links to another table")
            missing = set(wanted.choices) - {c["name"] for c in options.get("choices") or []}
            problems += [f"{where} has no choice «{c}»" for c in sorted(missing)]
    return problems


def show(value: Any, names: dict[str, str] | None = None) -> str:
    if is_empty(value):
        return "(empty)"
    if isinstance(value, list):
        return ", ".join(f"«{(names or {}).get(v, v)}»" for v in value)
    if isinstance(value, bool):
        return "✓" if value else "no ✓"
    return f"{value:,}" if isinstance(value, (int, float)) else f"«{value}»"


def report(sync: Sync) -> Iterator[str]:
    """The lines of --dry-run."""
    result = sync.result
    names = {r["id"]: str(r["fields"].get(F.TABLES[k].key)) for k, rows in sync.tables.items() for r in rows}
    names |= {s.record_id: s.name for s in sync.state.values() if s.record_id and s.name}
    names |= dict(sync.db.execute("SELECT airtable_id, code FROM products").fetchall())
    there = sync.tables.get(F.SERVICE_T, [])
    new = {int(s.want.app_key) for s in result.steps if s.want.kind == F.SERVICE_T and s.record is None}

    def line(title: str, count: int, total: float, paid: float, liters: float) -> str:
        return f"  {title:<34}{count:>6}{total:>15,.0f}{paid:>15,.0f}{total - paid:>15,.0f}{liters:>11,.1f}"

    def ours(title: str, services: list[Service]) -> str:
        return line(title, len(services), sum(s.price or 0 for s in services), sum(s.paid for s in services),
                    sum(s.liters for s in services))

    def column(fid: str) -> float:
        return sum(r["fields"].get(fid) or 0 for r in there)

    yield f"  {'':<34}{'services':>6}{'total':>13}{'paid':>15}{'debt':>15}{'litres':>11}"
    yield line("Airtable now", len(there), column(F.S_TOTAL), column(F.S_PAID), column(F.S_LITERS))
    yield ours("app: already in Airtable", [s for s in sync.services if s.id not in new and s.id not in sync.failed])
    yield ours("app: new", [s for s in sync.services if s.id in new])
    if sync.failed:
        yield ours("app: cannot be sent", [s for s in sync.services if s.id in sync.failed])
    oil = sum(r["fields"].get(F.G_QUANTITY) or 0 for r in sync.tables.get(F.GOODS_T, [])
              if r["fields"].get(F.G_UNIT) == F.LITRE)
    yield f"  litres in the oil rows of «{F.TABLES[F.GOODS_T].name}»: {oil:,.1f}"
    mine = {s.record_id for (kind, _), s in sync.state.items() if kind == F.SERVICE_T}
    yield f"  services in Airtable that the app does not know: {sum(r['id'] not in mine for r in there)}"
    yield ""
    for kind in F.ORDER:
        steps = [s for s in result.steps if s.want.kind == kind]
        created = sum(s.record is None for s in steps)
        yield f"{F.TABLES[kind].name}: {created} to create, {len(steps) - created} to change"
        for step in steps:
            yield f"  {'NEW   ' if step.record is None else 'CHANGE'} {step.want.name}"
            for fid, value in step.fields.items():
                before = "" if step.record is None else f"{show(step.record['fields'].get(fid), names)} → "
                yield f"           {F.TABLES[kind].fields[fid].name}: {before}{show(value, names)}"
    yield ""
    yield f"To look at: {len(result.look)}"
    yield from (f"  - {text}" for text in result.look)


def first(connection: psycopg.Connection, airtable: Airtable, expected: int) -> Result:
    """The guarded first sync: a full comparison without writing, and only then the real one."""
    problems = check(airtable)
    if problems:
        raise SyncError(f"{len(problems)} fields do not fit (see --check). Nothing was written")
    plan = Sync(connection, airtable, dry=True, full=True)
    found = plan.run()
    services, sales = found.created(F.SERVICE_T), found.created(F.SALE_T)
    if (services, sales) != (expected, expected):
        raise SyncError(f"{services} services and {sales} sales would be created, you expected {expected}. "
                        "Nothing was written; look at --dry-run")
    return Sync(connection, airtable, full=True).run()


def main(argv: list[str] | None = None, airtable: Airtable | None = None,
         out: Callable[[str], None] = print, terminal: bool | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="compare the fields of the base with the code")
    group.add_argument("--dry-run", action="store_true", help="show what would be sent, send nothing")
    group.add_argument("--first", action="store_true", help="the first sync, needs --new")
    group.add_argument("--undo", type=int, metavar="RUN", help="put the old values of a run back")
    parser.add_argument("--new", type=int, metavar="N", help="how many services must be new in the first sync")
    args = parser.parse_args(argv)
    if args.first != (args.new is not None):
        parser.error("--first and --new N belong together")
    if (args.dry_run or args.undo is not None) and not (sys.stdout.isatty() if terminal is None else terminal):
        print("airtable sync: ERROR: this prints customer data, so it runs only in a terminal", file=sys.stderr)
        return 1
    try:
        if airtable is None:
            base, token = (os.environ.get(n, "").strip() for n in ("AIRTABLE_BASE_ID", "AIRTABLE_WRITE_TOKEN"))
            if not base or not token:
                raise SyncError("AIRTABLE_BASE_ID or AIRTABLE_WRITE_TOKEN is missing in .env")
            airtable = Airtable(base, token)
        if args.check:
            problems = check(airtable)
            for text in problems:
                out(f"  {text}")
            fields = sum(len(t.fields) for t in F.TABLES.values())
            out(f"airtable sync: {len(F.TABLES)} tables, {fields} fields, {len(problems)} problems")
            return 1 if problems else 0
        url = load_settings().database_url.replace("postgresql+psycopg://", "postgresql://", 1)
        with psycopg.connect(url, autocommit=True, connect_timeout=10) as connection:
            return _with_database(connection, airtable, args, out)
    except (SyncError, AirtableError, psycopg.Error) as exc:
        reason = f"database: {type(exc).__name__}" if isinstance(exc, psycopg.Error) else exc
        print(f"airtable sync: ERROR: {reason}", file=sys.stderr)
        return 1


def _with_database(connection: psycopg.Connection, airtable: Airtable, args: argparse.Namespace,
                   out: Callable[[str], None]) -> int:
    if not connection.execute("SELECT pg_try_advisory_lock(%s)", (LOCK,)).fetchone()[0]:
        out("airtable sync: another run is still working")
        return 0 if not (args.first or args.dry_run or args.undo is not None) else 1
    if args.undo is not None:
        count, left = undo(connection, airtable, args.undo)
        for text in left:
            out(f"  - {text}")
        out(f"airtable sync: {count} fields put back, {len(left)} left for you")
        return 0
    if args.dry_run:
        sync = Sync(connection, airtable, dry=True, full=True)
        sync.run()
        for text in report(sync):
            out(text)
        out("Nothing was written.")
        return 0
    if args.first:
        result = first(connection, airtable, args.new)
    elif not connection.execute("SELECT EXISTS (SELECT FROM airtable_sync WHERE kind = 'service')").fetchone()[0]:
        raise SyncError("the first sync was not done yet (--first --new N). Nothing was sent")
    else:
        result = Sync(connection, airtable).run()
    made = Counter(s.record is None for s in result.steps)
    details = f" (run {result.run}: {made[True]} records created, {made[False]} changed)" if result.steps else ""
    out(f"airtable sync: {result.sent} services sent, {result.failed} failed, {len(result.look)} to look at{details}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
