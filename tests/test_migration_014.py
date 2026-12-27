"""Migration 014 (Airtable task 2): service_records.odometer_broken + odometer_replaced, and its undo.

Throwaway schema with schema.sql + the 100% synthetic sample data + migrations 001–013, then 014.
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
from tests.test_schema import database_url

UP = (SQL_DIR / "migrations" / "014_odometer_flags.up.sql").read_text(encoding="utf-8")
DOWN = (SQL_DIR / "migrations" / "014_odometer_flags.down.sql").read_text(encoding="utf-8")
FLAGS = ("odometer_broken", "odometer_replaced")


@pytest.fixture
def pg_013() -> Iterator[psycopg.Connection]:
    """State before 014: schema + sample data + 001–013."""
    try:
        conn = psycopg.connect(database_url(), connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL not reachable (run `docker compose up -d db`)")
    schema = f"test_m014_{uuid.uuid4().hex[:8]}"
    conn.execute(f"CREATE SCHEMA {schema}")
    conn.execute(f"SET search_path TO {schema}")
    conn.execute((SQL_DIR / "schema.sql").read_text(encoding="utf-8"))
    conn.execute((SQL_DIR / "sample_data.sql").read_text(encoding="utf-8"))
    M.ensure_table(conn)
    for migration in M.find_migrations():
        if migration.version < "014":
            M.apply_one(conn, migration)
    yield conn
    conn.rollback()
    conn.close()


def add(conn: psycopg.Connection, km: int | None, hours: float | None = None, broken: bool = False,
        replaced: bool = False) -> int:
    """One more service of sample vehicle 1 -> its id."""
    return conn.execute(
        "INSERT INTO service_records (vehicle_id, service_date, odometer_km, engine_hours, oil_grade, liters, "
        "odometer_broken, odometer_replaced) VALUES (1, '2026-10-01', %s, %s, '10W-40', 30, %s, %s) RETURNING id",
        (km, hours, broken, replaced)).fetchone()[0]


def rows(conn: psycopg.Connection, extra: str = "") -> list[tuple]:
    return conn.execute(f"SELECT id, odometer_km, engine_hours{extra} FROM service_records ORDER BY id").fetchall()


def test_runner_applies_014_and_old_services_have_no_flag(pg_013: psycopg.Connection) -> None:
    before = rows(pg_013)
    M.apply_one(pg_013, {m.version: m for m in M.find_migrations()}["014"])
    assert set(FLAGS) <= set(columns(pg_013, "service_records"))
    assert rows(pg_013) == before
    assert pg_013.execute("SELECT count(*) FROM service_records WHERE odometer_broken OR odometer_replaced"
                          ).fetchone()[0] == 0


@pytest.mark.parametrize(("values", "ok"), [
    ({"km": None, "broken": True}, True), ({"km": None, "hours": 900, "broken": True}, True),
    ({"km": 5000, "replaced": True}, True),
    ({"km": None}, False), ({"km": 5000, "broken": True}, False),
    ({"km": None, "hours": 900, "replaced": True}, False)])
def test_rules(pg_013: psycopg.Connection, values: dict, ok: bool) -> None:
    pg_013.execute(UP)
    if ok:
        add(pg_013, **values)
    else:
        with pytest.raises(psycopg.errors.CheckViolation):
            add(pg_013, **values)


def test_undo_keeps_every_service_and_up_brings_the_flags_back(pg_013: psycopg.Connection) -> None:
    """Going back loses nothing: a broken service without hours gets 0 engine hours (the old app shows a
    mine truck, no made-up km), the flags wait in odometer_flags_undo and 014 puts them back."""
    pg_013.execute(UP)
    broken, with_hours, replaced = (add(pg_013, None, broken=True), add(pg_013, None, 900, broken=True),
                                    add(pg_013, 5000, replaced=True))
    before = rows(pg_013, ", odometer_broken, odometer_replaced")
    pg_013.execute(DOWN)
    assert not set(FLAGS) & set(columns(pg_013, "service_records"))
    after = {r[0]: r[1:] for r in rows(pg_013)}
    assert len(after) == len(before)
    assert (after[broken], after[with_hours], after[replaced]) == ((None, 0), (None, 900), (5000, None))
    old_app = pg_013.execute("INSERT INTO service_records (vehicle_id, service_date, odometer_km, oil_grade, liters) "
                             "VALUES (1, '2026-10-05', 270000, '10W-40', 30) RETURNING id").fetchone()[0]
    pg_013.execute(UP)
    now = rows(pg_013, ", odometer_broken, odometer_replaced")
    assert now == [*before, (old_app, 270000, None, False, False)]
    assert pg_013.execute("SELECT to_regclass('odometer_flags_undo')").fetchone()[0] is None


def test_undo_twice(pg_013: psycopg.Connection) -> None:
    pg_013.execute(UP)
    add(pg_013, None, broken=True)
    before = rows(pg_013, ", odometer_broken")
    for _ in range(2):
        pg_013.execute(DOWN)
        pg_013.execute(UP)
    assert rows(pg_013, ", odometer_broken") == before
