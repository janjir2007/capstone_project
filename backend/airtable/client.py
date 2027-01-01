"""The Airtable requests of the sync (Airtable task 4): read the base structure, read records, write records.

There is no request here that removes a record, on purpose. ``Airtable._call`` is the only place that talks to the
network. Errors say which table and which HTTP code, never the token, the base or a value.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from typing import Any

from backend.airtable.fields import Table

API = "https://api.airtable.com/v0"
BATCH = 10  # Airtable's limit for writing
PAUSE_SECONDS = 0.25  # at most 4 requests a second; Airtable allows 5
RETRY_SECONDS = 31  # Airtable asks for 30 after "too many requests" (429)
TIMEOUT_SECONDS = 30
MAX_PAGES = 1000  # 100 000 records; stops an endless answer

Record = dict[str, Any]  # {"id": "rec...", "fields": {field id: value}}; empty fields are left out
Fetch = Callable[[urllib.request.Request], Any]


class AirtableError(Exception):
    """Airtable cannot be used now (down, token, limit). The run stops; the next one continues."""


class Refused(AirtableError):
    """Airtable did not accept this content (422, or another 4xx about the records themselves)."""


def _open(request: urllib.request.Request) -> Any:
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as answer:
        return json.load(answer)


class Airtable:
    def __init__(self, base: str, token: str, fetch: Fetch = _open, sleep: Callable[[float], None] = time.sleep) -> None:
        self._base, self._token = urllib.parse.quote(base, safe=""), token
        self._fetch, self._sleep = fetch, sleep
        self.calls = 0

    def _call(self, method: str, path: str, what: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        request = urllib.request.Request(
            f"{API}/{path}", data=None if body is None else json.dumps(body).encode(), method=method,
            headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"})
        for attempt in (1, 2, 3):
            if self.calls:
                self._sleep(PAUSE_SECONDS)
            self.calls += 1
            try:
                answer = self._fetch(request)
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt < 3:
                    self._sleep(RETRY_SECONDS)
                    continue
                hint = {401: "the token is wrong or was deleted", 403: "the token may not do this",
                        404: "wrong AIRTABLE_BASE_ID, or the token has no access", 429: "too many requests"}
                kind = Refused if exc.code in (400, 413, 422) else AirtableError
                raise kind(f"Airtable answered {exc.code} for {what} ({hint.get(exc.code, 'see the code')})") from None
            except (OSError, ValueError) as exc:  # no connection, timeout, not JSON
                raise AirtableError(f"Airtable cannot be reached for {what} ({type(exc).__name__})") from None
            if not isinstance(answer, dict):
                raise AirtableError(f"Airtable sent an unexpected answer for {what}")
            return answer
        raise AssertionError("unreachable")

    def schema(self) -> list[dict[str, Any]]:
        """Every table of the base with its fields (scope schema.bases:read)."""
        tables = self._call("GET", f"meta/bases/{self._base}/tables", "the structure").get("tables")
        if not isinstance(tables, list):
            raise AirtableError("Airtable sent an unexpected answer for the structure")
        return tables

    def read(self, table: Table, formula: str | None = None) -> list[Record]:
        """The records of a table, or those the formula finds; only our own fields."""
        records: list[Record] = []
        body: dict[str, Any] = {"pageSize": 100, "returnFieldsByFieldId": True, "fields": list(table.fields)}
        if formula is not None:
            body["filterByFormula"] = formula
        for _ in range(MAX_PAGES):
            # A POST that only reads: a long formula does not fit into an address.
            page = self._call("POST", f"{self._base}/{table.id}/listRecords", table.name, body)
            if not isinstance(page.get("records"), list):
                raise AirtableError(f"Airtable sent an unexpected answer for {table.name}")
            records += [{"id": r["id"], "fields": r.get("fields") or {}} for r in page["records"]]
            if not page.get("offset"):
                return records
            body["offset"] = page["offset"]
        raise AirtableError(f"Airtable did not stop sending pages for {table.name}")

    def write(self, table: Table, records: Sequence[Record]) -> list[str]:
        """Write up to 10 records; the record IDs in the same order. With "id": change only the fields given.
        Without: create it, unless a record with this key exists already (then that one is changed). So a create
        whose answer got lost does not make a second copy."""
        body = {"performUpsert": {"fieldsToMergeOn": [table.key]}, "returnFieldsByFieldId": True,
                "records": [{k: r[k] for k in ("id", "fields") if r.get(k) is not None} for r in records]}
        answer = self._call("PATCH", f"{self._base}/{table.id}", table.name, body).get("records")
        if not isinstance(answer, list):
            raise AirtableError(f"Airtable sent an unexpected answer for {table.name}")
        by_key = {(r.get("fields") or {}).get(table.key): r["id"] for r in answer}
        ids = [r.get("id") or by_key.get(r["fields"][table.key]) for r in records]
        if None in ids:
            raise AirtableError(f"Airtable sent an unexpected answer for {table.name}")
        return ids
