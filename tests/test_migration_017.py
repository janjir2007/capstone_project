"""Migration 017 (Airtable task 4): the tables that remember which Airtable record belongs to which service.

Made-up data only. Needs a running PostgreSQL; otherwise SKIPPED.
"""

from __future__ import annotations

import psycopg
import pytest

from backend.database import migrate as M
from tests.test_migrate import SQL_DIR
from tests.test_migration_015 import add
from tests.test_migration_016 import PHONE, pg_015  # noqa: F401  (fixture)

DOWN = (SQL_DIR / "migrations" / "017_airtable_sync.down.sql").read_text(encoding="utf-8")


def up(conn: psycopg.Connection, *versions: str) -> None:
    for version in versions:
        M.apply_one(conn, {m.version: m for m in M.find_migrations()}[version])


def services(conn: psycopg.Connection) -> list[tuple]:
    return conn.execute("SELECT * FROM service_records ORDER BY id").fetchall()


def remember(conn: psycopg.Connection, sid: int, record: str | None) -> None:
    conn.execute("INSERT INTO airtable_sync (kind, app_key, record_id) VALUES ('service', %s, %s)", (str(sid), record))


def test_no_service_changes(pg_015: psycopg.Connection) -> None:  # noqa: F811
    up(pg_015, "016")
    add(pg_015, **PHONE)
    before = services(pg_015)
    up(pg_015, "017")
    assert services(pg_015) == before
    pg_015.execute(DOWN)
    assert services(pg_015) == before


def test_down_and_up_again_keep_every_record_id(pg_015: psycopg.Connection) -> None:  # noqa: F811
    up(pg_015, "016", "017")
    remember(pg_015, 1, "recA")
    pg_015.execute("INSERT INTO airtable_changes (run, kind, record_id) VALUES (1, 'service', 'recA')")
    for _ in range(2):  # twice: the undo must not work only once
        pg_015.execute(DOWN)
        assert pg_015.execute("SELECT to_regclass('airtable_sync')").fetchone()[0] is None
        pg_015.execute("DELETE FROM schema_migrations WHERE version = '017'")
        up(pg_015, "017")
    assert pg_015.execute("SELECT app_key, record_id FROM airtable_sync").fetchall() == [("1", "recA")]
    assert pg_015.execute("SELECT run, record_id FROM airtable_changes").fetchall() == [(1, "recA")]


def test_a_deleted_service_keeps_its_record_id(pg_015: psycopg.Connection) -> None:  # noqa: F811
    up(pg_015, "016", "017")
    sid = add(pg_015, **PHONE)
    remember(pg_015, sid, "recA")
    pg_015.execute("DELETE FROM service_records WHERE id = %s", (sid,))
    assert pg_015.execute("SELECT count(*) FROM airtable_sync").fetchone()[0] == 1


def test_one_airtable_record_belongs_to_one_row(pg_015: psycopg.Connection) -> None:  # noqa: F811
    up(pg_015, "016", "017")
    remember(pg_015, 1, None)
    remember(pg_015, 2, None)  # several may be waiting
    remember(pg_015, 3, "recA")
    with pytest.raises(psycopg.errors.UniqueViolation):
        remember(pg_015, 4, "recA")
