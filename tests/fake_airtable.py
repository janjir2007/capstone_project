"""An Airtable in memory for the tests of task 4: same addresses, same limits, same refusals as the documented API.

Like the real one it leaves out empty fields and boxes without a tick, writes at most 10 records a request, matches an
upsert on a key (0 found = create, 1 = change, several = refused) and refuses unknown fields, choices and records.
"""

from __future__ import annotations

import io
import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from backend.airtable import fields as F
from backend.airtable.client import Airtable

TOKEN, BASE = "made-up-token-value", "made-up-base"
BY_ID = {t.id: (kind, t) for kind, t in F.TABLES.items()}
EXTRA_CHOICES = {F.T_SOURCE: {F.OLD}, F.B_SOURCE: {F.OLD}}  # exist there, the code never writes them


class FakeAirtable:
    def __init__(self) -> None:
        self.tables: dict[str, dict[str, dict[str, Any]]] = {kind: {} for kind in F.TABLES}
        self.requests: list[tuple[str, str, dict | None]] = []  # method, table or "schema", body
        self.fail: Callable[[str, str, dict | None], Any] = lambda method, kind, body: None
        self.waits: list[float] = []
        self.foreign = {"recO11", "recO13", "recO15", "recF1", "recF2"}  # products
        self._next = 0

    def client(self) -> Airtable:
        return Airtable(BASE, TOKEN, self.fetch, self.waits.append)

    def add(self, kind: str, fields: dict[str, Any]) -> str:
        self._next += 1
        rid = f"rec{self._next:04d}"
        self.tables[kind][rid] = {}
        self._set(kind, rid, fields)
        return rid

    def rows(self, kind: str) -> dict[str, dict[str, Any]]:
        """{key text: fields}"""
        key = F.TABLES[kind].key
        return {r.get(key, ""): r for r in self.tables[kind].values()}

    def writes(self) -> int:
        return sum(method == "PATCH" for method, _, _ in self.requests)

    # ---- the HTTP side

    def fetch(self, request: urllib.request.Request) -> dict[str, Any]:
        assert request.get_header("Authorization") == f"Bearer {TOKEN}"
        body = json.loads(request.data) if request.data else None
        path, method = request.full_url.removeprefix("https://api.airtable.com/v0/"), request.get_method()
        if path == f"meta/bases/{BASE}/tables" and method == "GET":
            kind = "schema"
        else:
            base, table, *rest = path.split("/")
            assert base == BASE and (method, rest) in (("POST", ["listRecords"]), ("PATCH", []))
            kind = BY_ID[table][0]
        self.requests.append((method, kind, body))
        problem = self.fail(method, kind, body)
        if isinstance(problem, int):
            raise self.error(problem)
        answer = self.schema() if kind == "schema" else self._list(kind, body) if method == "POST" else self._patch(kind, body)
        if isinstance(problem, Exception):  # it was done, but the answer got lost
            raise problem
        return json.loads(json.dumps(answer))

    @staticmethod
    def error(code: int) -> urllib.error.HTTPError:
        return urllib.error.HTTPError(f"https://x/{BASE}", code, "no", {}, io.BytesIO(b"{}"))

    def schema(self) -> dict[str, Any]:
        def one(fid: str, f: F.Field) -> dict[str, Any]:
            options = {"choices": [{"name": c} for c in f.choices]} if f.type == F.SELECT else (
                {"linkedTableId": F.LINKS[fid]} if f.type == F.LINK else {})
            return {"id": fid, "name": f.name, "type": sorted(F.AIRTABLE_TYPES[f.type])[-1], "options": options}
        return {"tables": [{"id": t.id, "name": t.name, "fields": [one(i, f) for i, f in t.fields.items()]}
                           for t in F.TABLES.values()]}

    def _list(self, kind: str, body: dict[str, Any]) -> dict[str, Any]:
        assert body["returnFieldsByFieldId"] is True and set(body["fields"]) <= set(F.TABLES[kind].fields)
        found = list(self.tables[kind].items())
        if "filterByFormula" in body:
            found = [(r, f) for r, f in found if self._matches(body["filterByFormula"], r, f)]
        start = int(body.get("offset", 0))
        page = {"records": [self._answer(r, f) for r, f in found[start:start + body["pageSize"]]]}
        if start + body["pageSize"] < len(found):
            page["offset"] = str(start + body["pageSize"])
        return page

    @staticmethod
    def _matches(formula: str, rid: str, fields: dict[str, Any]) -> bool:
        tests = re.findall(r"(RECORD_ID\(\)|\{(fld\w+)\})='((?:[^'\\]|\\.)*)'", formula)
        assert formula == "OR(" + ",".join(f"{a}='{v}'" for a, _, v in tests) + ")"
        return any((fields.get(f) if f else rid) == re.sub(r"\\(.)", r"\1", v) for _, f, v in tests)

    def _patch(self, kind: str, body: dict[str, Any]) -> dict[str, Any]:
        assert set(body) == {"performUpsert", "records", "returnFieldsByFieldId"}  # so no typecast
        key = F.TABLES[kind].key
        assert body["performUpsert"] == {"fieldsToMergeOn": [key]} and kind != F.COMPANY_T
        if not 1 <= len(body["records"]) <= 10:
            raise self.error(422)
        plan = []
        for record in body["records"]:
            self._check(kind, record["fields"])
            if "id" in record:
                if record["id"] not in self.tables[kind]:
                    raise self.error(422)
                plan.append(record["id"])
                continue
            same = [r for r, f in self.tables[kind].items() if f.get(key) == record["fields"][key]]
            if len(same) > 1:
                raise self.error(422)
            plan.append(same[0] if same else None)
        done = []
        for rid, record in zip(plan, body["records"], strict=True):
            rid = rid or self.add(kind, {})
            self._set(kind, rid, record["fields"])
            done.append(self._answer(rid, self.tables[kind][rid]))
        return {"records": done, "createdRecords": [], "updatedRecords": []}

    def _check(self, kind: str, fields: dict[str, Any]) -> None:
        for fid, value in fields.items():
            field = F.TABLES[kind].fields.get(fid)
            links = {*self.foreign, *(r for rows in self.tables.values() for r in rows)}
            bad = (field is None
                   or (field.type == F.SELECT and value is not None and value not in {*field.choices, *EXTRA_CHOICES.get(fid, ())})
                   or (field.type == F.LINK and not (isinstance(value, list) and set(value) <= links))
                   or (field.type in (F.NUMBER, F.MONEY) and isinstance(value, (str, bool)))
                   or (field.type in (F.TEXT, F.PHONE, F.DATE) and not isinstance(value, (str, type(None)))))
            if bad:
                raise self.error(422)

    def _set(self, kind: str, rid: str, fields: dict[str, Any]) -> None:
        now = self.tables[kind][rid]
        now.update(fields)
        for fid in [f for f, v in now.items() if v in (None, "", []) or v is False]:
            del now[fid]

    def _answer(self, rid: str, fields: dict[str, Any]) -> dict[str, Any]:
        return {"id": rid, "createdTime": "2026-12-25T00:00:00.000Z", "fields": dict(fields)}
