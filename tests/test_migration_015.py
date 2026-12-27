"""Migration 015 (Airtable task 3): payer, approver, contracts, and the undo.

Throwaway schema with schema.sql + the 100% synthetic sample data + migrations 001–014, then 015.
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

UP = (SQL_DIR / "migrations" / "015_debt_rules.up.sql").read_text(encoding="utf-8")
DOWN = (SQL_DIR / "migrations" / "015_debt_rules.down.sql").read_text(encoding="utf-8")
PAYER = ("payer", "payer_company_id", "approved_by_name", "approved_by_position", "approved_by_phone")
COMPANY = {"payer": "company", "payer_company_id": 1, "approved_by_name": "Туршилт Б.",
           "approved_by_position": "Менежер", "approved_by_phone": "99110002"}
PHONE = {"driver_phone": "99110001"}


@pytest.fixture
def pg_014() -> Iterator[psycopg.Connection]:
    """State before 015: schema + sample data + 001–014."""
    try:
        conn = psycopg.connect(database_url(), connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL not reachable (run `docker compose up -d db`)")
    schema = f"test_m015_{uuid.uuid4().hex[:8]}"
    conn.execute(f"CREATE SCHEMA {schema}")
    conn.execute(f"SET search_path TO {schema}")
    conn.execute((SQL_DIR / "schema.sql").read_text(encoding="utf-8"))
    conn.execute((SQL_DIR / "sample_data.sql").read_text(encoding="utf-8"))
    M.ensure_table(conn)
    for migration in M.find_migrations():
        if migration.version < "015":
            M.apply_one(conn, migration)
    yield conn
    conn.rollback()
    conn.close()


def add(conn: psycopg.Connection, **values: object) -> int:
    """One more service of sample vehicle 1 -> its id."""
    row = {"vehicle_id": 1, "service_date": "2026-10-01", "odometer_km": 270000, "oil_grade": "10W-40", "liters": 30,
           **values}
    return conn.execute(f"INSERT INTO service_records ({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))}) "
                        "RETURNING id", tuple(row.values())).fetchone()[0]


def payers(conn: psycopg.Connection) -> dict[int, tuple]:
    return {r[0]: r[1:] for r in conn.execute(f"SELECT id, {', '.join(PAYER)} FROM service_records")}


def kept(conn: psycopg.Connection) -> list[tuple]:
    """What must never change: every service with its price, payment and phone."""
    return conn.execute("SELECT id, odometer_km, liters, price_mnt, paid_at, marked_unpaid_at, driver_phone "
                        "FROM service_records ORDER BY id").fetchall()


def test_old_services_have_no_payer_and_no_rule(pg_014: psycopg.Connection) -> None:
    old = add(pg_014, price_mnt=80000)  # an old debt without a phone
    before = kept(pg_014)
    M.apply_one(pg_014, {m.version: m for m in M.find_migrations()}["015"])
    assert kept(pg_014) == before
    assert set(payers(pg_014).values()) == {(None,) * 5}
    assert pg_014.execute("SELECT count(*) FROM companies WHERE has_contract").fetchone()[0] == 0
    for change in ("price_mnt = 90000", "paid_at = now()", "paid_at = NULL"):  # price, «Төлсөн», «Буцаах»
        pg_014.execute(f"UPDATE service_records SET {change} WHERE id = %s", (old,))
    new = add(pg_014, **PHONE)
    assert payers(pg_014)[new][0] == "driver"


@pytest.mark.parametrize(("values", "ok"), [
    (PHONE, True), ({"price_mnt": 0}, True), ({"price_mnt": 80000, "paid_at": "2026-10-01"}, True),
    (PHONE | COMPANY, True),
    ({}, False), ({"price_mnt": 80000}, False),  # {} = an EMPTY price is a debt too
    (COMPANY, False), (PHONE | {"payer": "company"}, False), (PHONE | {"payer": "boss"}, False),
    *[(PHONE | COMPANY | {name: None}, False) for name in PAYER[1:]],
    (PHONE | COMPANY | {"payer": "driver"}, False), (PHONE | COMPANY | {"payer": None}, False),
    (PHONE | COMPANY | {"approved_by_phone": "9911"}, False), (PHONE | COMPANY | {"approved_by_name": " "}, False)])
def test_rules(pg_014: psycopg.Connection, values: dict, ok: bool) -> None:
    pg_014.execute(UP)
    if ok:
        add(pg_014, **values)
    else:
        with pytest.raises(psycopg.errors.CheckViolation):
            add(pg_014, **values)


def test_undo_keeps_every_service_and_up_brings_payers_back(pg_014: psycopg.Connection) -> None:
    pg_014.execute(UP)
    pg_014.execute("UPDATE companies SET has_contract = true, contract_end = '2027-06-30' WHERE id = 1")
    pg_014.execute("UPDATE companies SET has_contract = true WHERE id = 2")
    company = add(pg_014, **PHONE, **COMPANY, price_mnt=500000)
    paid = add(pg_014, price_mnt=80000, paid_at="2026-10-01")
    pg_014.execute("INSERT INTO payer_changes (service_id, before, after) VALUES (%s, '{}', '{}')", (company,))
    before, payers_before = kept(pg_014), payers(pg_014)
    contracts = pg_014.execute("SELECT id, has_contract, contract_end FROM companies ORDER BY id").fetchall()
    for _ in range(2):
        pg_014.execute(DOWN)
        assert not set(PAYER) & set(columns(pg_014, "service_records"))
        assert kept(pg_014) == before
        pg_014.execute(UP)
        assert kept(pg_014) == before and payers(pg_014) == payers_before
    assert pg_014.execute("SELECT id, has_contract, contract_end FROM companies ORDER BY id").fetchall() == contracts
    assert pg_014.execute("SELECT count(*) FROM payer_changes").fetchone()[0] == 1
    # While the old app runs: a new debt without a phone, and «Буцаах» on a paid service without one.
    pg_014.execute(DOWN)
    old_app = add(pg_014, price_mnt=70000)
    pg_014.execute("UPDATE service_records SET paid_at = NULL WHERE id = %s", (paid,))
    pg_014.execute(UP)
    now = payers(pg_014)
    assert (now[old_app][0], now[paid][0], now[company]) == (None, None, payers_before[company])
    for table in ("debt_rules_undo", "company_contracts_undo"):
        assert pg_014.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0] is None
