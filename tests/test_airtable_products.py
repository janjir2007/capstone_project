"""Airtable task 5: the filter list is copied, and a bad answer never hides the filters.

A fake Airtable (no network, no token). Codes and names are made up. The database part is SKIPPED without Postgres.
"""

from __future__ import annotations

import contextlib
import io
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import psycopg
import pytest

from backend.airtable import products as P
from tests.test_migration_016 import UP, pg_015  # noqa: F401  (fixture)

TOKEN, BASE = "made-up-token-value", "made-up-base"


def row(n: int, category: Any = P.FILTER, **cells: Any) -> dict:
    fields = {P.NAME: f"Тест фильтр {n}", P.CODE: f"FLT-{900 + n}", P.MAKER_CODE: f"T{n}L", P.CATEGORY: category,
              P.FILTER_TYPE: "Тосны", **cells}
    return {"id": f"rec{n}", "fields": {k: v for k, v in fields.items() if v is not None}}  # empty = left out


OILS = [row(90 + i, "Тос, тослох материал", **{P.CODE: code, P.FILTER_TYPE: None})
        for i, code in enumerate(("TOS-011", "TOS-013", "TOS-015"))]


def airtable(*pages: Any) -> Any:
    """Answers with these pages in turn (an exception is raised); remembers the requests."""
    queue, seen = list(pages), []

    def fetch(request: urllib.request.Request) -> dict:
        seen.append(request)
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    fetch.seen = seen
    return fetch


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(f"https://x/{BASE}", code, "no", {}, io.BytesIO(b"{}"))


def read(fetch: Any) -> tuple[list[P.Product], int]:
    return P.read_filters(BASE, TOKEN, fetch, sleep=lambda _: None)


def test_reads_every_page_by_field_id_and_only_with_get() -> None:
    fetch = airtable({"records": [row(1), row(2, "Тос")], "offset": "next"}, {"records": [row(3, {"name": "Фильтр"})]})
    found, skipped = read(fetch)
    assert [p.code for p in found] == ["FLT-901", "FLT-903"] and skipped == 0
    assert found[0] == P.Product("FLT-901", "T1L", "Тест фильтр 1", "Тосны", "rec1")
    asked = [urllib.parse.parse_qs(urllib.parse.urlsplit(r.full_url).query) for r in fetch.seen]
    assert asked[0]["returnFieldsByFieldId"] == ["true"] and P.CODE in asked[0]["fields[]"]
    assert "offset" not in asked[0] and asked[1]["offset"] == ["next"]
    assert {r.get_method() for r in fetch.seen} == {"GET"} and all(r.data is None for r in fetch.seen)
    assert all(TOKEN not in r.full_url for r in fetch.seen)


def test_incomplete_rows_are_skipped_and_counted() -> None:
    found, skipped = read(airtable({"records": [
        row(1), row(2, **{P.CODE: None}), row(3, **{P.NAME: " "}), row(1), row(4, **{P.MAKER_CODE: None, P.FILTER_TYPE: None})]}))
    assert ([p.code for p in found], skipped) == (["FLT-901", "FLT-904"], 3)
    assert (found[1].maker_code, found[1].filter_type) == (None, None)


def test_too_many_requests_waits_once() -> None:
    waits: list[float] = []
    found, _ = P.read_filters(BASE, TOKEN, airtable(http_error(429), {"records": [row(1)]}), sleep=waits.append)
    assert len(found) == 1 and waits == [P.RETRY_SECONDS]
    with pytest.raises(P.ProductsError, match="429"):
        read(airtable(http_error(429), http_error(429)))


@pytest.mark.parametrize("answer", [http_error(401), http_error(403), http_error(422), http_error(503),
                                    urllib.error.URLError("down"), TimeoutError(), ValueError("not JSON"),
                                    {"error": "x"}, []])
def test_a_bad_answer_is_one_clear_error_without_secrets(answer: Any, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("AIRTABLE_READ_TOKEN", TOKEN)
    monkeypatch.setenv("AIRTABLE_BASE_ID", BASE)
    assert P.main([], airtable(answer)) == 1  # before any database connection
    out = capsys.readouterr()
    assert out.out == "" and out.err.startswith("airtable products: ERROR: Airtable")
    assert TOKEN not in out.err and BASE not in out.err


def test_check_saves_nothing_and_missing_settings_say_so(monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("AIRTABLE_READ_TOKEN", TOKEN)
    monkeypatch.setenv("AIRTABLE_BASE_ID", BASE)
    monkeypatch.setattr(P.psycopg, "connect", lambda *a, **k: pytest.fail("--check opened the database"))
    assert P.main(["--check"], airtable({"records": [row(1), row(2), *OILS]})) == 0
    assert "2 filters, 3 oils" in capsys.readouterr().out
    assert P.main(["--check"], airtable({"records": [row(1), *OILS[:2]]})) == 1  # an oil is missing
    assert P.main(["--check"], airtable({"records": []})) == 1
    monkeypatch.setenv("AIRTABLE_READ_TOKEN", "")
    assert P.main([], airtable()) == 1 and "missing in .env" in capsys.readouterr().err


# ---------------------------------------------------------------- database


def items(*numbers: int) -> list[P.Product]:
    return read(airtable({"records": [row(n) for n in numbers]}))[0]


def active(conn: psycopg.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT code FROM products WHERE active ORDER BY code")]


def test_a_new_list_replaces_the_old_one(pg_015: psycopg.Connection) -> None:  # noqa: F811
    pg_015.execute(UP)
    assert P.save_filters(pg_015, items(1, 2, 3, 4)) == 0
    renamed = read(airtable({"records": [row(1, **{P.NAME: "Шинэ нэр"}), row(2), row(3), row(5)]}))[0]
    assert P.save_filters(pg_015, renamed) == 4
    assert active(pg_015) == ["FLT-901", "FLT-902", "FLT-903", "FLT-905"]  # 904 stays, but is not offered
    assert pg_015.execute("SELECT name FROM products WHERE code = 'FLT-901'").fetchone()[0] == "Шинэ нэр"
    assert pg_015.execute("SELECT count(*) FROM products").fetchone()[0] == 5


def test_an_empty_or_much_shorter_list_changes_nothing(pg_015: psycopg.Connection) -> None:  # noqa: F811
    pg_015.execute(UP)
    P.save_filters(pg_015, items(*range(1, 9)))
    before = active(pg_015)
    for few in ([], items(1, 2, 3, 4, 5)):  # 5 of 8 is less than 3/4
        with pytest.raises(P.ProductsError, match="old list"):
            P.save_filters(pg_015, few)
        assert active(pg_015) == before
    with pytest.raises(P.ProductsError):
        P.save_filters(pg_015, [], force=True)
    assert P.save_filters(pg_015, items(1, 2, 3, 4, 5, 6)) == 8  # 6 of 8 is fine
    assert P.save_filters(pg_015, items(1), force=True) == 6 and active(pg_015) == ["FLT-901"]


def test_our_three_oils_are_copied_with_their_own_category(pg_015: psycopg.Connection) -> None:  # noqa: F811
    pg_015.execute(UP)
    other = row(50, "Тос, тослох материал", **{P.CODE: "TOS-999"})
    P.save_filters(pg_015, read(airtable({"records": [row(1), other, *OILS]}))[0])
    assert active(pg_015) == ["FLT-901", "TOS-011", "TOS-013", "TOS-015"]  # no other oil
    assert pg_015.execute("SELECT DISTINCT category FROM products WHERE code LIKE 'TOS%%'").fetchall() == [
        ("Тос, тослох материал",)]
    # Only filters count for "far fewer than last time", and an oil that is gone keeps its last copy.
    assert P.save_filters(pg_015, items(1)) == 1 and len(active(pg_015)) == 4


def test_a_missing_oil_is_an_error_but_the_filters_are_copied(monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    saved: list[P.Product] = []
    monkeypatch.setenv("AIRTABLE_READ_TOKEN", TOKEN)
    monkeypatch.setenv("AIRTABLE_BASE_ID", BASE)
    monkeypatch.setattr(P.psycopg, "connect", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(P, "save_filters", lambda c, products, force: saved.extend(products) or 1)
    assert P.main([], airtable({"records": [row(1), *OILS[:2]]})) == 1
    out = capsys.readouterr()
    assert len(saved) == 3 and "1 filters" in out.out and "no oil TOS-015" in out.err
