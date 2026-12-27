"""Migration 016 (Airtable task 5): filters, the total, and the undo that never changes what is owed.

Throwaway schema with schema.sql + the 100% synthetic sample data + migrations 001–015, then 016.
Needs a running PostgreSQL (``docker compose up -d db``); otherwise SKIPPED.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import psycopg
import pytest

from backend.database import migrate as M
from tests.test_migrate import SQL_DIR
from tests.test_migration_010 import columns
from tests.test_migration_015 import add
from tests.test_schema import database_url

UP = (SQL_DIR / "migrations" / "016_service_filters.up.sql").read_text(encoding="utf-8")
DOWN = (SQL_DIR / "migrations" / "016_service_filters.down.sql").read_text(encoding="utf-8")
PHONE = {"driver_phone": "99110001"}


@pytest.fixture
def pg_015() -> Iterator[psycopg.Connection]:
    """State before 016: schema + sample data + 001–015."""
    try:
        conn = psycopg.connect(database_url(), connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL not reachable (run `docker compose up -d db`)")
    schema = f"test_m016_{uuid.uuid4().hex[:8]}"
    conn.execute(f"CREATE SCHEMA {schema}")
    conn.execute(f"SET search_path TO {schema}")
    conn.execute((SQL_DIR / "schema.sql").read_text(encoding="utf-8"))
    conn.execute((SQL_DIR / "sample_data.sql").read_text(encoding="utf-8"))
    M.ensure_table(conn)
    for migration in M.find_migrations():
        if migration.version < "016":
            M.apply_one(conn, migration)
    yield conn
    conn.rollback()
    conn.close()


def products(conn: psycopg.Connection) -> None:
    conn.execute("INSERT INTO products (code, maker_code, name, category, airtable_id) VALUES "
                 "('FLT-901', 'T901', 'Тест фильтр А', 'Фильтр', 'rec1'), ('FLT-902', 'T902', 'Тест фильтр Б', 'Фильтр', 'rec2')")


def with_filters(conn: psycopg.Connection, items: dict[str, tuple[int, int]], **values: object) -> int:
    """A new service with these filters {code: (quantity, unit price)}, saved as the app does."""
    total = sum(q * p for q, p in items.values())
    sid = add(conn, **{**PHONE, "filters_supplied": bool(items), "filters_mnt": total, **values})
    for code, (quantity, price) in items.items():
        conn.execute("INSERT INTO service_items VALUES (%s, %s, %s, %s)", (sid, code, quantity, price))
    return sid


def money(conn: psycopg.Connection, sid: int) -> tuple:
    return conn.execute("SELECT price_mnt, filters_mnt, total_mnt FROM service_records WHERE id = %s", (sid,)).fetchone()


def lines(conn: psycopg.Connection, sid: int) -> list[tuple]:
    return conn.execute("SELECT product_code, quantity, unit_price_mnt FROM service_items WHERE service_id = %s "
                        "ORDER BY 1", (sid,)).fetchall()


def test_old_services_keep_their_amount(pg_015: psycopg.Connection) -> None:
    for price in (80000, 0, None):
        add(pg_015, price_mnt=price, **PHONE)
    before = pg_015.execute("SELECT id, price_mnt FROM service_records ORDER BY id").fetchall()
    M.apply_one(pg_015, {m.version: m for m in M.find_migrations()}["016"])
    after = pg_015.execute("SELECT id, price_mnt, total_mnt, filters_mnt, filters_supplied FROM service_records "
                           "ORDER BY id").fetchall()
    assert after == [(sid, price, price, 0, None) for sid, price in before]


def test_the_total_follows_both_prices(pg_015: psycopg.Connection) -> None:
    pg_015.execute(UP)
    products(pg_015)
    sid = with_filters(pg_015, {"FLT-901": (2, 45000)}, price_mnt=555000)
    assert money(pg_015, sid) == (555000, 90000, 645000)
    pg_015.execute("UPDATE service_records SET price_mnt = NULL WHERE id = %s", (sid,))
    assert money(pg_015, sid) == (None, 90000, None)  # unknown, not 90 000
    with pytest.raises(psycopg.errors.GeneratedAlways):
        pg_015.execute("UPDATE service_records SET total_mnt = 1 WHERE id = %s", (sid,))


@pytest.mark.parametrize(("values", "ok"), [
    ({"price_mnt": 0, "filters_mnt": 45000}, False), ({"price_mnt": None, "filters_mnt": 45000}, False),
    ({"price_mnt": None}, False), ({"price_mnt": 0}, True), ({"price_mnt": 0, "filters_mnt": 45000, **PHONE}, True),
    ({"price_mnt": 0, "filters_mnt": 45000, "paid_at": "2026-10-01"}, True), ({"filters_mnt": -1, **PHONE}, False)])
def test_a_debt_is_the_total(pg_015: psycopg.Connection, values: dict, ok: bool) -> None:
    pg_015.execute(UP)
    if ok:
        add(pg_015, **values)
    else:
        with pytest.raises(psycopg.errors.CheckViolation):
            add(pg_015, **values)


@pytest.mark.parametrize(("quantity", "price", "error"), [
    (1, None, psycopg.errors.NotNullViolation), (1, -1, psycopg.errors.CheckViolation),
    (-1, 5, psycopg.errors.CheckViolation)])
def test_a_line_needs_a_price(pg_015: psycopg.Connection, quantity: int, price: int | None, error: type) -> None:
    pg_015.execute(UP)
    products(pg_015)
    sid = add(pg_015, **PHONE)
    with pytest.raises(error):
        pg_015.execute("INSERT INTO service_items VALUES (%s, 'FLT-901', %s, %s)", (sid, quantity, price))


def test_undo_and_forward_twice_give_the_same_amounts(pg_015: psycopg.Connection) -> None:
    pg_015.execute(UP)
    products(pg_015)
    ids = [with_filters(pg_015, {"FLT-901": (2, 45000), "FLT-902": (0, 30000)}, price_mnt=555000),  # one taken off
           with_filters(pg_015, {"FLT-901": (1, 45000)}, price_mnt=0),
           with_filters(pg_015, {"FLT-901": (1, 0)}, price_mnt=555000),
           with_filters(pg_015, {"FLT-901": (2, 45000)}, price_mnt=None),
           with_filters(pg_015, {}, price_mnt=70000),
           with_filters(pg_015, {"FLT-901": (1, 45000)}, price_mnt=0, driver_phone=None, paid_at="2026-10-01")]
    everything = "SELECT id, price_mnt, filters_mnt, total_mnt, filters_supplied, paid_at, payer FROM service_records ORDER BY id"
    before, lines_before = pg_015.execute(everything).fetchall(), [lines(pg_015, i) for i in ids]
    for _ in range(2):
        pg_015.execute(DOWN)
        assert not {"filters_mnt", "total_mnt", "filters_supplied"} & set(columns(pg_015, "service_records"))
        prices = dict(pg_015.execute("SELECT id, price_mnt FROM service_records").fetchall())
        assert prices == {row[0]: row[3] for row in before}  # the old app shows the total
        pg_015.execute(UP)
        assert pg_015.execute(everything).fetchall() == before
        assert [lines(pg_015, i) for i in ids] == lines_before
    assert pg_015.execute("SELECT to_regclass('service_filters_undo')").fetchone()[0] is None
    assert pg_015.execute("SELECT count(*) FROM service_items_zeroed").fetchone()[0] == 0


@pytest.mark.parametrize(("typed", "price", "filters", "unit_price"), [
    (700000, 610000, 90000, 45000),  # changed: 700 000 was the whole amount
    (90000, 0, 90000, 45000),        # exactly the filters
    (50000, 50000, 0, 0), (0, 0, 0, 0),  # less than the filters: the amount typed there wins
    (None, None, 90000, 45000)])     # cleared: unknown again
@pytest.mark.parametrize("before", [555000, None])
def test_price_changed_in_the_old_app(pg_015: psycopg.Connection, before: int | None, typed: int | None,
                                      price: int | None, filters: int, unit_price: int) -> None:
    """Forward again: what is owed is what the old app showed, and the filters are counted once."""
    pg_015.execute(UP)
    products(pg_015)
    sid = with_filters(pg_015, {"FLT-901": (2, 45000)}, price_mnt=before)
    pg_015.execute(DOWN)
    pg_015.execute("UPDATE service_records SET price_mnt = %s WHERE id = %s", (typed, sid))
    new = add(pg_015, price_mnt=60000, **PHONE)  # saved in the old app meanwhile
    pg_015.execute(UP)
    assert money(pg_015, sid) == (price, filters, typed)
    assert lines(pg_015, sid) == [("FLT-901", 2, unit_price)]  # the quantity (stock) is never lost
    assert money(pg_015, new) == (60000, 0, 60000)
    kept = pg_015.execute("SELECT quantity, unit_price_mnt FROM service_items_zeroed").fetchall()
    assert kept == ([(2, 45000)] if unit_price == 0 else [])
    pg_015.execute(DOWN)  # and a second undo still shows the same amount
    assert pg_015.execute("SELECT price_mnt FROM service_records WHERE id = %s", (sid,)).fetchone()[0] == typed
