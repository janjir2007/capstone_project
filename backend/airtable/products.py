"""Airtable -> app: the filters we stock, for the picker on the service form (Airtable task 5), and the three
oils the sync to Airtable needs (task 4; never in the picker, its category is not «Фильтр»).

    python -m backend.airtable.products            copy the list
    python -m backend.airtable.products --check    only read Airtable and print the counts (no database)
    python -m backend.airtable.products --force    also accept a much shorter list

.env: AIRTABLE_READ_TOKEN (scope data.records:read, only this base) and AIRTABLE_BASE_ID. Only the container
«airtable-products» gets them, never the web app (docker-compose.prod.yml, docs/deploy.md §18).

Safe: the only request is a GET of one table. When Airtable is down, refuses, or sends no filters or far fewer
than last time, the old list stays and the command ends with an error (exit 1, in the systemd log). The app only
reads our own table, so it does not notice. Prints counts, never the token.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import psycopg

from backend.airtable.fields import OIL_PRODUCT
from backend.api.config import load_settings

API = "https://api.airtable.com/v0"
TABLE = "tbl6UyQCvwShEA4T4"  # «Бүтээгдэхүүн». IDs, not names: renaming a column in Airtable breaks nothing.
NAME, CODE, MAKER_CODE = "fldquvFuXtpZwpcQx", "fldG2e3x4NaTkHeFC", "fld1F3N7Wq3bNtjA6"
CATEGORY, FILTER_TYPE = "fldXmIO9olHYluz7m", "fldNTyEgpyOeyHUr7"
FILTER = "Фильтр"
OILS = frozenset(OIL_PRODUCT.values())
MIN_SHARE = 0.75  # fewer than this part of the last list = something is wrong in Airtable, not a real change
RETRY_SECONDS = 31  # Airtable asks for 30 after "too many requests" (429)
TIMEOUT_SECONDS = 30
MAX_PAGES = 50  # 5 000 rows; stops an endless answer

Fetch = Callable[[urllib.request.Request], dict[str, Any]]


class ProductsError(Exception):
    """The list cannot be copied; the message says why. The old list stays."""


@dataclass(frozen=True)
class Product:
    code: str
    maker_code: str | None
    name: str
    filter_type: str | None
    airtable_id: str
    category: str = FILTER


def _open(request: urllib.request.Request) -> dict[str, Any]:
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as answer:
        return json.load(answer)


def get_page(base: str, token: str, offset: str | None, fetch: Fetch = _open,
             sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """One page (100 rows). Waits and tries once more after a 429."""
    params = [("pageSize", "100"), ("returnFieldsByFieldId", "true"),
              *(("fields[]", f) for f in (NAME, CODE, MAKER_CODE, CATEGORY, FILTER_TYPE))]
    if offset:
        params.append(("offset", offset))
    url = f"{API}/{urllib.parse.quote(base, safe='')}/{TABLE}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"}, method="GET")
    for attempt in (1, 2):
        try:
            page = fetch(request)
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt == 1:
                sleep(RETRY_SECONDS)
                continue
            hint = {401: "the token is wrong or was deleted", 403: "the token may not read this base",
                    404: "wrong AIRTABLE_BASE_ID, or the token has no access", 422: "a column was deleted",
                    429: "too many requests"}
            raise ProductsError(f"Airtable answered {exc.code} ({hint.get(exc.code, 'try later')})") from None
        except (OSError, ValueError) as exc:  # no connection, timeout, not JSON. The type only: no URL, no token
            raise ProductsError(f"Airtable cannot be read ({type(exc).__name__})") from None
        if not isinstance(page, dict) or not isinstance(page.get("records"), list):
            raise ProductsError("Airtable sent an unexpected answer")
        return page
    raise AssertionError("unreachable")


def _text(value: Any) -> str | None:
    """Cell text; None for an empty one. A single choice can come as {"name": ...}, a lookup as a list."""
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, dict):
        value = value.get("name")
    return (str(value).strip() or None) if value is not None else None


def read_filters(base: str, token: str, fetch: Fetch = _open,
                 sleep: Callable[[float], None] = time.sleep) -> tuple[list[Product], int]:
    """(every filter with a «Дотоод код» and a name, and our oils; number of them skipped because one is missing
    or the code is used twice)."""
    found: dict[str, Product] = {}
    skipped, offset = 0, None
    for _ in range(MAX_PAGES):
        page = get_page(base, token, offset, fetch, sleep)
        for record in page["records"]:
            cells = record.get("fields") or {}
            code, name, category = (_text(cells.get(f)) for f in (CODE, NAME, CATEGORY))
            if category != FILTER and (code not in OILS or category is None):
                continue
            if code is None or name is None or code in found:
                skipped += 1
                continue
            found[code] = Product(code, _text(cells.get(MAKER_CODE)), name, _text(cells.get(FILTER_TYPE)), record["id"],
                                  category)
        offset = page.get("offset")
        if not offset:
            return list(found.values()), skipped
        sleep(0.25)  # at most 5 requests a second
    raise ProductsError("Airtable did not stop sending pages")


def save_filters(connection: psycopg.Connection, products: list[Product], force: bool = False) -> int:
    """Replace the list in one transaction; returns the number of filters before. ProductsError = unchanged.
    Only filters are counted. An oil that is missing stays as it was copied last."""
    filters = [p for p in products if p.category == FILTER]
    with connection.transaction():
        before = connection.execute("SELECT count(*) FROM products WHERE active AND category = %s", (FILTER,)).fetchone()[0]
        if not filters:  # also with --force: an empty list would hide every filter
            raise ProductsError(f"Airtable sent no filters; the old list ({before}) stays")
        if len(filters) < before * MIN_SHARE and not force:
            raise ProductsError(f"Airtable sent only {len(filters)} filters, last time {before}; the old list stays "
                                "(use --force if this is right)")
        connection.execute("UPDATE products SET active = false WHERE category = %s", (FILTER,))
        with connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO products (code, maker_code, name, category, filter_type, airtable_id) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (code) DO UPDATE SET maker_code = excluded.maker_code, "
                "name = excluded.name, category = excluded.category, filter_type = excluded.filter_type, "
                "airtable_id = excluded.airtable_id, active = true, updated_at = now()",
                [(p.code, p.maker_code, p.name, p.category, p.filter_type, p.airtable_id) for p in products])
    return before


def main(argv: list[str] | None = None, fetch: Fetch = _open) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only read Airtable and print the counts")
    parser.add_argument("--force", action="store_true", help="also accept a much shorter list")
    args = parser.parse_args(argv)
    base, token = (os.environ.get(name, "").strip() for name in ("AIRTABLE_BASE_ID", "AIRTABLE_READ_TOKEN"))
    try:
        if not base or not token:
            raise ProductsError("AIRTABLE_BASE_ID or AIRTABLE_READ_TOKEN is missing in .env")
        products, skipped = read_filters(base, token, fetch)
        missing = sorted(OILS - {p.code for p in products if p.category != FILTER})
        counts = f"{sum(p.category == FILTER for p in products)} filters"
        oils = f", {len(OILS) - len(missing)} oils"
        note = f" ({skipped} skipped: no code, no name, or the code is used twice)" if skipped else ""
        if args.check:
            print(f"Airtable: {counts}{oils}{note}. Nothing was saved.")
            return 0 if products and not missing else 1
        url = load_settings().database_url.replace("postgresql+psycopg://", "postgresql://", 1)
        with psycopg.connect(url, autocommit=True, connect_timeout=10) as connection:
            before = save_filters(connection, products, args.force)
    except (ProductsError, psycopg.Error) as exc:
        reason = exc if isinstance(exc, ProductsError) else f"database: {type(exc).__name__}"
        print(f"airtable products: ERROR: {reason}", file=sys.stderr)
        return 1
    print(f"airtable products: {counts}, before {before}{oils}{note}")
    if missing:  # the filters are copied; the sync to Airtable waits until all three are there
        print(f"airtable products: ERROR: no oil {', '.join(missing)} in Airtable", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
