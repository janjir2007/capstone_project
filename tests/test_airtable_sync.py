"""Airtable task 4: the sync against an Airtable in memory. No network, no token; all data is made up.

Needs a running PostgreSQL; otherwise SKIPPED (the client tests at the end run without it).
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import psycopg
import pytest

from backend.airtable import fields as F
from backend.airtable import sync as S
from backend.airtable.client import RETRY_SECONDS, Airtable, AirtableError, Refused
from backend.database import migrate as M
from tests.fake_airtable import BASE, TOKEN, FakeAirtable
from tests.test_migration_016 import lines, pg_015  # noqa: F401  (fixture)

CODE = Path(S.__file__).parent
PHONE_A, PHONE_B = "99110001", "99110002"


@pytest.fixture
def db(pg_015: psycopg.Connection) -> Iterator[psycopg.Connection]:  # noqa: F811
    """Our database without services; three trucks (the third has only a fleet number), one company with a contract."""
    for version in ("016", "017"):
        M.apply_one(pg_015, {m.version: m for m in M.find_migrations()}[version])
    pg_015.execute("TRUNCATE companies, vehicles, service_records, products RESTART IDENTITY CASCADE")
    pg_015.execute("INSERT INTO products (code, maker_code, name, category, airtable_id) VALUES "
                   "('TOS-011', NULL, 'Тос 20', 'Тос', 'recO11'), ('TOS-013', NULL, 'Тос 10', 'Тос', 'recO13'), "
                   "('TOS-015', NULL, 'Тос 15', 'Тос', 'recO15'), ('FLT-901', 'T901', 'Фильтр А', 'Фильтр', 'recF1'), "
                   "('FLT-902', 'T902', 'Фильтр Б', 'Фильтр', 'recF2')")
    pg_015.execute("INSERT INTO companies (name) VALUES ('Тест Тээвэр ХХК')")
    pg_015.execute("INSERT INTO vehicles (company_id, identifier_type, identifier, plate_normalized) VALUES "
                   "(1, 'plate', '1111ТЕС', '1111ТЕС'), (1, 'plate', '2222ТЕС', '2222ТЕС'), (1, 'fleet_no', 'Т-3', NULL)")
    pg_015.commit()
    pg_015.autocommit = True
    yield pg_015
    schema = pg_015.execute("SELECT current_schema()").fetchone()[0]
    pg_015.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.fixture
def air() -> FakeAirtable:
    return FakeAirtable()


def add(db: psycopg.Connection, items: dict[str, tuple[int, int]] | None = None, **values: Any) -> int:
    row = {"vehicle_id": 1, "service_date": "2026-12-01", "odometer_km": 250000, "oil_grade": "15W-40", "liters": 30,
           "driver_name": "Тест Нэг", "driver_phone": PHONE_A, "price_mnt": 1000, "payer": "driver", **values}
    sid = db.execute(f"INSERT INTO service_records ({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))}) RETURNING id",
                     tuple(row.values())).fetchone()[0]
    filters(db, sid, items or {})
    return sid


def filters(db: psycopg.Connection, sid: int, items: dict[str, tuple[int, int]]) -> None:
    """As the app saves them: a filter that is taken off stays as a line with quantity 0."""
    db.execute("UPDATE service_items SET quantity = 0 WHERE service_id = %s", (sid,))
    db.execute("UPDATE service_records SET filters_mnt = %s, filters_supplied = %s WHERE id = %s",
               (sum(q * p for q, p in items.values()), bool(items), sid))
    for code, (quantity, price) in items.items():
        db.execute("INSERT INTO service_items VALUES (%s, %s, %s, %s) ON CONFLICT (service_id, product_code) DO UPDATE SET "
                   "quantity = excluded.quantity, unit_price_mnt = excluded.unit_price_mnt", (sid, code, quantity, price))


def change(db: psycopg.Connection, sid: int, **values: Any) -> None:
    db.execute(f"UPDATE service_records SET {', '.join(f'{k} = %s' for k in values)} WHERE id = %s",
               (*values.values(), sid))


def first(db: psycopg.Connection, air: FakeAirtable, new: int) -> S.Result:
    return S.first(db, air.client(), new)


def sync(db: psycopg.Connection, air: FakeAirtable, **more: Any) -> S.Result:
    """One run; the requests before it are forgotten."""
    air.requests.clear()
    return S.Sync(db, air.client(), **more).run()


def dry(db: psycopg.Connection, air: FakeAirtable) -> tuple[S.Result, str]:
    run = S.Sync(db, air.client(), dry=True, full=True)
    return run.run(), "\n".join(S.report(run))


def old_service(db: psycopg.Connection, air: FakeAirtable, **values: Any) -> int:
    """A service that is in Airtable already, as Ari imported it: an old sale and its oil row."""
    sid = add(db, **values)
    day, plate, liters, grade, total, paid = db.execute(
        "SELECT s.service_date::text, v.plate_normalized, s.liters::float, s.oil_grade, s.total_mnt, s.paid_at IS NOT NULL "
        "FROM service_records s JOIN vehicles v ON v.id = s.vehicle_id WHERE s.id = %s", (sid,)).fetchone()
    name = f"{plate} · {day}"
    customer = next((r for r, f in air.tables[F.CUSTOMER_T].items() if f[F.C_KEY] == PHONE_A), None) or air.add(
        F.CUSTOMER_T, {F.C_KEY: PHONE_A, F.C_PHONE: "9911 0001", F.C_NAME: "Хуучин Нэр"})
    truck = next((r for r, f in air.tables[F.TRUCK_T].items() if f[F.T_KEY] == plate), None) or air.add(
        F.TRUCK_T, {F.T_KEY: plate, F.T_CUSTOMER: [customer], F.T_SOURCE: F.OLD})
    service = air.add(F.SERVICE_T, {F.S_KEY: name, F.S_APP_ID: sid, F.S_DATE: day, F.S_OIL: grade, F.S_LITERS: liters,
                                    F.S_TOTAL: total, F.S_PAID: total if paid else None, F.S_TRUCK: [truck],
                                    F.S_CUSTOMER: [customer]})
    sale = air.add(F.SALE_T, {F.B_KEY: name, F.B_DATE: day, F.B_SOURCE: F.OLD, F.B_SERVICE: [service],
                              F.B_CUSTOMER: [customer], F.B_BUYER: F.END_USER})
    air.add(F.GOODS_T, {F.G_KEY: f"{name} · {F.OIL_PRODUCT[grade]}", F.G_TYPE: F.SERVICE_TYPE, F.G_DATE: day,
                        F.G_PRODUCT: [f"recO{F.OIL_PRODUCT[grade][-2:]}"], F.G_QUANTITY: liters, F.G_UNIT: F.LITRE,
                        F.G_SERVICE: [service], F.G_SALE: [sale]})
    return sid


def counts(air: FakeAirtable) -> tuple[int, ...]:
    return tuple(len(air.tables[k]) for k in F.ORDER)


def only(air: FakeAirtable, kind: str) -> dict[str, Any]:
    (row,) = air.tables[kind].values()
    return row


# ---------------------------------------------------------------- the normal way


def test_a_new_service_arrives_complete_and_once(db: psycopg.Connection, air: FakeAirtable) -> None:
    add(db, {"FLT-901": (2, 45)}, paid_at="2026-12-01T20:00:00+00:00")  # already the 2nd in Ulaanbaatar
    result = first(db, air, 1)
    assert (result.sent, result.failed, result.look) == (1, 0, [])
    assert counts(air) == (1, 1, 1, 1, 2)
    (customer,), (truck,), (service,), (sale,) = (air.tables[k] for k in F.ORDER[:4])
    assert only(air, F.CUSTOMER_T) == {F.C_KEY: PHONE_A, F.C_PHONE: PHONE_A, F.C_NAME: "Тест Нэг"}
    assert only(air, F.TRUCK_T) == {F.T_KEY: "1111ТЕС", F.T_CUSTOMER: [customer], F.T_SOURCE: "Апп"}
    s = only(air, F.SERVICE_T)
    assert (s[F.S_TOTAL], s[F.S_PAID], s[F.S_PAID_ON], s[F.S_TRUCK], s[F.S_CUSTOMER]) == (
        1090, 1090, "2026-12-02", [truck], [customer])
    b = only(air, F.SALE_T)
    assert b == {F.B_KEY: "1111ТЕС · 2026-12-01", F.B_DATE: "2026-12-01", F.B_CUSTOMER: [customer], F.B_SERVICE: [service],
                 F.B_BUYER: F.END_USER, F.B_SOURCE: "Апп", F.B_WORK: 1000}
    goods = air.rows(F.GOODS_T)
    oil, filt = goods["1111ТЕС · 2026-12-01 · TOS-015"], goods["1111ТЕС · 2026-12-01 · FLT-901"]
    assert (oil[F.G_QUANTITY], oil[F.G_UNIT], oil[F.G_PRICE]) == (30, "л", 0)
    assert (filt[F.G_QUANTITY], filt[F.G_UNIT], filt[F.G_PRICE]) == (2, "ш", 45)
    assert all((g[F.G_SERVICE], g[F.G_SALE]) == ([service], [sale]) for g in goods.values())


def test_the_second_run_sends_nothing_and_asks_nothing(db: psycopg.Connection, air: FakeAirtable) -> None:
    add(db)
    first(db, air, 1)
    result = sync(db, air)
    assert (result.sent, result.failed, air.requests) == (0, 0, [])


def test_64_old_services_are_matched_and_never_copied(db: psycopg.Connection, air: FakeAirtable) -> None:
    for n in range(64):
        day = datetime(2026, 9, 1) + timedelta(days=n)
        old_service(db, air, vehicle_id=1 + n % 2, service_date=day.date(), payer=None)
    before, old_sales = counts(air), copy.deepcopy(air.tables[F.SALE_T])
    new = [add(db, {"FLT-902": (1, 7)}, service_date="2026-12-20"), add(db, vehicle_id=2, service_date="2026-12-21")]
    first(db, air, 2)
    assert counts(air) == (before[0], before[1], 66, 66, before[4] + 3)
    for rid, sale in old_sales.items():
        assert air.tables[F.SALE_T][rid] == sale  # source, work price and everything else as before
    goods = air.rows(F.GOODS_T)
    assert sum(F.G_PRICE in g for g in goods.values()) == 3  # only the new rows have a price, also 0
    assert only(air, F.CUSTOMER_T)[F.C_NAME] == "Хуучин Нэр"  # filled: never replaced
    assert {t[F.T_SOURCE] for t in air.tables[F.TRUCK_T].values()} == {F.OLD}
    # An old one gets a filter later: still no price and no work price for it.
    filters(db, 1, {"FLT-901": (1, 45)})
    change(db, new[0], price_mnt=2000)
    sync(db, air)
    assert F.G_PRICE not in air.rows(F.GOODS_T)["1111ТЕС · 2026-09-01 · FLT-901"]
    assert F.B_WORK not in air.rows(F.SALE_T)["1111ТЕС · 2026-09-01"]
    assert air.rows(F.SERVICE_T)["1111ТЕС · 2026-09-01"][F.S_TOTAL] == 1045
    assert air.rows(F.SALE_T)["1111ТЕС · 2026-12-20"][F.B_WORK] == 2000


def test_the_first_sync_stops_at_an_unexpected_number(db: psycopg.Connection, air: FakeAirtable) -> None:
    old_service(db, air)
    add(db, service_date="2026-12-05")
    with pytest.raises(S.SyncError, match="1 services and 1 sales would be created, you expected 2"):
        first(db, air, 2)
    assert air.writes() == 0 and db.execute("SELECT count(*) FROM airtable_sync").fetchone()[0] == 0
    # A service whose sale has another key: one service, but two sales would be new.
    next(iter(air.tables[F.SALE_T].values()))[F.B_KEY] = "Өөр"
    with pytest.raises(S.SyncError, match="1 services and 2 sales"):
        first(db, air, 1)
    assert air.writes() == 0


def test_the_dry_run_writes_nothing_and_says_what_the_real_run_does(db: psycopg.Connection, air: FakeAirtable) -> None:
    old_service(db, air, price_mnt=1234567)
    change(db, 1, price_mnt=1300000)
    add(db, {"FLT-901": (1, 45)}, vehicle_id=2, driver_phone=PHONE_B, driver_name="Тест Хоёр")
    before = copy.deepcopy(air.tables)
    planned, text = dry(db, air)
    assert air.tables == before and air.writes() == 0
    assert db.execute("SELECT (SELECT count(*) FROM airtable_sync) + (SELECT count(*) FROM airtable_changes)").fetchone()[0] == 0
    assert "Үнэ: 1,234,567 → 1,300,000" in text and "NEW    2222ТЕС · 2026-12-01" in text
    assert re.search(r"Airtable now +1 +1,234,567 +0 +1,234,567 +30.0", text)
    assert re.search(r"app: already in Airtable +1 +1,300,000", text) and re.search(r"app: new +1 +1,045", text)
    assert "Машин: «2222ТЕС»" in text and "rec0" not in text  # names, not record IDs
    real = first(db, air, 1)
    assert [(s.want.kind, s.want.app_key, s.record is None, set(s.fields)) for s in planned.steps] == [
        (s.want.kind, s.want.app_key, s.record is None, set(s.fields)) for s in real.steps]


# ---------------------------------------------------------------- changes


def test_another_plate_or_date_changes_the_same_records(db: psycopg.Connection, air: FakeAirtable) -> None:
    sid = add(db, {"FLT-901": (1, 45)})
    first(db, air, 1)
    ids = {k: set(air.tables[k]) for k in F.ORDER[2:]}
    change(db, sid, service_date="2026-11-30", vehicle_id=2)
    sync(db, air)
    assert {k: set(air.tables[k]) for k in F.ORDER[2:]} == ids
    assert set(air.rows(F.SERVICE_T)) == set(air.rows(F.SALE_T)) == {"2222ТЕС · 2026-11-30"}
    assert set(air.rows(F.GOODS_T)) == {"2222ТЕС · 2026-11-30 · TOS-015", "2222ТЕС · 2026-11-30 · FLT-901"}
    db.execute("UPDATE vehicles SET identifier = '3333ТЕС', plate_normalized = '3333ТЕС' WHERE id = 2")
    sync(db, air)
    assert set(air.rows(F.TRUCK_T)) == {"1111ТЕС", "3333ТЕС"} and len(air.tables[F.SERVICE_T]) == 1


def test_two_services_on_one_day_keep_their_own_records(db: psycopg.Connection, air: FakeAirtable) -> None:
    one, two = add(db, odometer_km=1000), add(db, odometer_km=2000)
    first(db, air, 2)
    change(db, one, service_date="2026-12-09")
    three = add(db, odometer_km=3000)
    sync(db, air)
    found = {k: (r[F.S_APP_ID], r[F.S_KM]) for k, r in air.rows(F.SERVICE_T).items()}
    assert found == {"1111ТЕС · 2026-12-09": (one, 1000), "1111ТЕС · 2026-12-01 · 2": (two, 2000),
                     "1111ТЕС · 2026-12-01 · 3": (three, 3000)}


def test_goods_that_are_gone_get_quantity_0(db: psycopg.Connection, air: FakeAirtable) -> None:
    sid = add(db, {"FLT-901": (2, 45), "FLT-902": (1, 7)})
    first(db, air, 1)
    filters(db, sid, {"FLT-902": (1, 7)})
    change(db, sid, oil_grade="10W-40")
    sync(db, air)
    amounts = {k.split(" · ")[-1]: r[F.G_QUANTITY] for k, r in air.rows(F.GOODS_T).items()}
    assert amounts == {"FLT-901": 0, "FLT-902": 1, "TOS-015": 0, "TOS-013": 30}
    filters(db, sid, {"FLT-901": (3, 45)})
    sync(db, air)
    amounts = {k.split(" · ")[-1]: r[F.G_QUANTITY] for k, r in air.rows(F.GOODS_T).items()}
    assert amounts == {"FLT-901": 3, "FLT-902": 0, "TOS-015": 0, "TOS-013": 30}


def test_a_filter_taken_off_before_the_sync_makes_no_row(db: psycopg.Connection, air: FakeAirtable) -> None:
    sid = add(db, {"FLT-901": (2, 45)})
    filters(db, sid, {})
    first(db, air, 1)
    assert set(air.rows(F.GOODS_T)) == {"1111ТЕС · 2026-12-01 · TOS-015"}


def test_an_old_oil_row_of_another_grade_is_set_to_0(db: psycopg.Connection, air: FakeAirtable) -> None:
    sid = old_service(db, air)
    change(db, sid, oil_grade="20W-50")  # corrected in the app after the import
    first(db, air, 0)
    assert {k[-7:]: r[F.G_QUANTITY] for k, r in air.rows(F.GOODS_T).items()} == {"TOS-015": 0, "TOS-011": 30}


def test_the_truck_follows_its_newest_service(db: psycopg.Connection, air: FakeAirtable) -> None:
    add(db)
    newest = add(db, service_date="2026-12-10", odometer_broken=True, odometer_km=None, driver_phone=PHONE_B)
    first(db, air, 2)
    b = next(r for r, f in air.tables[F.CUSTOMER_T].items() if f[F.C_KEY] == PHONE_B)
    assert only(air, F.TRUCK_T)[F.T_BROKEN] is True and only(air, F.TRUCK_T)[F.T_CUSTOMER] == [b]
    change(db, newest, service_date="2026-11-01")  # now the other one is the newest
    sync(db, air)
    assert F.T_BROKEN not in only(air, F.TRUCK_T) and only(air, F.TRUCK_T)[F.T_CUSTOMER] != [b]
    repaired = add(db, service_date="2026-12-20", odometer_replaced=True, driver_phone=PHONE_B)
    sync(db, air)
    assert air.rows(F.SERVICE_T)["1111ТЕС · 2026-12-20"][F.S_REPLACED] is True
    db.execute("DELETE FROM service_records WHERE id = %s", (repaired,))
    sync(db, air)
    assert only(air, F.TRUCK_T)[F.T_CUSTOMER] != [b] and len(air.tables[F.SERVICE_T]) == 3
    assert "deleted in the app" in dry(db, air)[1]  # listed, not deleted


# ---------------------------------------------------------------- a filled value is not emptied


def test_a_payment_taken_back_becomes_0_if_we_sent_it(db: psycopg.Connection, air: FakeAirtable) -> None:
    sid = add(db, paid_at="2026-12-02T05:00:00+00:00")
    first(db, air, 1)
    change(db, sid, paid_at=None)
    assert sync(db, air).look == []
    s = only(air, F.SERVICE_T)
    assert s[F.S_PAID] == 0 and F.S_PAID_ON not in s and s[F.S_TOTAL] == 1000
    change(db, sid, liters=31)
    assert sync(db, air).look == [] and only(air, F.SERVICE_T)[F.S_PAID] == 0  # 0 is not "filled"
    change(db, sid, paid_at="2026-12-03T05:00:00+00:00")
    sync(db, air)
    assert only(air, F.SERVICE_T)[F.S_PAID] == 1000


def test_what_somebody_typed_in_airtable_stays_and_is_listed(db: psycopg.Connection, air: FakeAirtable) -> None:
    sid = add(db, paid_at="2026-12-02T05:00:00+00:00")
    first(db, air, 1)
    only(air, F.SERVICE_T).update({F.S_PAID: 700, F.S_PAID_ON: "2026-12-05", F.S_APPROVER: "Тест Хүн"})
    change(db, sid, paid_at=None, driver_name=None)
    look = sync(db, air).look
    s = only(air, F.SERVICE_T)
    assert (s[F.S_PAID], s[F.S_PAID_ON], s[F.S_APPROVER]) == (700, "2026-12-05", "Тест Хүн")
    assert F.S_DRIVER not in s  # this one came from us
    assert len(look) == 3 and "«Төлсөн дүн» is empty in the app, but 700 in Airtable. It stays" in look[0]


def test_an_old_payment_phone_and_price_survive_an_empty_app(db: psycopg.Connection, air: FakeAirtable) -> None:
    old_service(db, air, price_mnt=None, driver_phone=None, driver_name=None, payer=None)
    (s,), (sale,) = air.tables[F.SERVICE_T].values(), air.tables[F.SALE_T].values()
    s.update({F.S_TOTAL: 5, F.S_PAID: 5, F.S_PHONE: PHONE_A, F.S_DRIVER: "Тест"})
    result = first(db, air, 0)
    assert (s[F.S_TOTAL], s[F.S_PAID], s[F.S_PHONE], s[F.S_DRIVER]) == (5, 5, PHONE_A, "Тест")
    assert len(s[F.S_CUSTOMER]) == len(sale[F.B_CUSTOMER]) == 1 and len(result.look) == 6


def test_a_corrected_phone_links_the_right_customer(db: psycopg.Connection, air: FakeAirtable) -> None:
    sid = add(db)
    add(db, vehicle_id=2, service_date="2026-12-03", driver_name="Тест Бусад")  # same phone, newer name
    first(db, air, 2)
    assert only(air, F.CUSTOMER_T)[F.C_NAME] == "Тест Бусад"
    change(db, sid, driver_phone=PHONE_B)
    sync(db, air)
    customers = {f[F.C_KEY]: (r, f[F.C_NAME]) for r, f in air.tables[F.CUSTOMER_T].items()}
    assert customers[PHONE_A][1] == "Тест Бусад" and customers[PHONE_B][1] == "Тест Нэг"
    assert air.rows(F.SERVICE_T)["1111ТЕС · 2026-12-01"][F.S_CUSTOMER] == [customers[PHONE_B][0]]
    assert air.rows(F.SALE_T)["1111ТЕС · 2026-12-01"][F.B_CUSTOMER] == [customers[PHONE_B][0]]


# ---------------------------------------------------------------- companies, missing things


def company_service(db: psycopg.Connection) -> int:
    return add(db, payer="company", payer_company_id=1, approved_by_name="Тест Нярав", approved_by_position="Нярав",
               approved_by_phone="88110002")


def test_a_company_is_linked_by_name_and_never_created(db: psycopg.Connection, air: FakeAirtable) -> None:
    company_service(db)
    result = first(db, air, 1)
    assert F.S_COMPANY not in only(air, F.SERVICE_T) and "was not found exactly once" in result.look[0]
    assert sync(db, air).sent == 0 and air.requests == []  # not looked up every 10 minutes
    rid = air.add(F.COMPANY_T, {F.K_NAME: " тест  ТЭЭВЭР ххк"})
    later = datetime.now(timezone.utc) + timedelta(days=1, minutes=1)
    assert sync(db, air, now=later).sent == 1
    assert only(air, F.SERVICE_T)[F.S_COMPANY] == only(air, F.SALE_T)[F.B_COMPANY] == [rid]
    assert only(air, F.SALE_T)[F.B_BUYER] == F.B2B and len(air.tables[F.COMPANY_T]) == 1


def test_a_company_that_is_there_twice_is_not_guessed(db: psycopg.Connection, air: FakeAirtable) -> None:
    for name in ("Тест Тээвэр ХХК", "ТЕСТ ТЭЭВЭР ХХК"):
        air.add(F.COMPANY_T, {F.K_NAME: name})
    company_service(db)
    first(db, air, 1)
    assert F.S_COMPANY not in only(air, F.SERVICE_T)


def test_a_company_deleted_in_airtable_does_not_block_the_service(db: psycopg.Connection, air: FakeAirtable) -> None:
    rid = air.add(F.COMPANY_T, {F.K_NAME: "Тест Тээвэр ХХК"})
    first(db, air, 0)
    company_service(db)
    sync(db, air)
    del air.tables[F.COMPANY_T][rid]
    only(air, F.SERVICE_T)[F.S_COMPANY] = []
    change(db, 1, liters=31)
    assert sync(db, air).failed == 1
    assert (sync(db, air).sent, only(air, F.SERVICE_T)[F.S_LITERS]) == (1, 31)


def test_listed_but_not_sent(db: psycopg.Connection, air: FakeAirtable) -> None:
    add(db, vehicle_id=3)
    add(db, driver_phone="99999999", oil_grade="Бусад")
    result, text = dry(db, air)
    assert len(result.look) == 3 and "no plate" in text
    first(db, air, 1)
    assert counts(air) == (0, 1, 1, 1, 0)


def test_nothing_is_sent_without_our_three_oils(db: psycopg.Connection, air: FakeAirtable) -> None:
    add(db)
    db.execute("DELETE FROM products WHERE code = 'TOS-013'")
    with pytest.raises(S.SyncError, match="TOS-013"):
        first(db, air, 1)
    assert air.writes() == 0


# ---------------------------------------------------------------- doubtful records


@pytest.mark.parametrize("kind", [F.CUSTOMER_T, F.TRUCK_T, F.SERVICE_T, F.SALE_T, F.GOODS_T])
def test_a_key_that_is_there_twice_holds_the_service_back(db: psycopg.Connection, air: FakeAirtable, kind: str) -> None:
    old_service(db, air)
    air.add(kind, dict(only(air, kind)))
    change(db, 1, liters=44)
    add(db, vehicle_id=2, driver_phone=PHONE_B)
    result = first(db, air, 1)
    assert (result.sent, result.failed) == (1, 1) and any("more than once" in x for x in result.look)
    assert 44 not in [s.get(F.S_LITERS) for s in air.tables[F.SERVICE_T].values()]


def test_another_app_id_is_not_our_service(db: psycopg.Connection, air: FakeAirtable) -> None:
    old_service(db, air)
    only(air, F.SERVICE_T)[F.S_APP_ID] = 77
    result = first(db, air, 0)
    assert result.failed == 1 and "«Апп ID» 77" in result.look[0]


def test_a_record_deleted_in_airtable_is_listed_and_not_made_again(db: psycopg.Connection, air: FakeAirtable) -> None:
    sid = add(db)
    first(db, air, 1)
    gone = air.tables[F.SALE_T].popitem()
    change(db, sid, price_mnt=3)
    result = sync(db, air)
    assert result.failed == 1 and "deleted in Airtable" in result.look[0] and not air.tables[F.SALE_T] and air.writes() == 0
    assert sync(db, air).failed == 1 and air.requests == []  # waits an hour ...
    air.tables[F.SALE_T][gone[0]] = gone[1]
    assert sync(db, air, now=datetime.now(timezone.utc) + timedelta(minutes=61)).sent == 1  # ... and then works


# ---------------------------------------------------------------- failures


@pytest.mark.parametrize("kind", F.ORDER)
@pytest.mark.parametrize("failure", [503, TimeoutError(), 422])
def test_every_step_may_fail_once(db: psycopg.Connection, air: FakeAirtable, kind: str, failure: Any) -> None:
    """503: nothing was written. TimeoutError: written, but the answer got lost. 422: refused."""
    add(db, {"FLT-901": (1, 45)})
    good = FakeAirtable()
    left = [failure] * (1 if failure != 422 else 3)  # a refused group is sent again one by one

    def fail(method: str, where: str, body: dict | None) -> Any:
        return left.pop() if left and method == "PATCH" and where == kind else None

    air.fail = fail
    if failure == 422:
        assert first(db, air, 1).failed == 1
    else:
        with pytest.raises(AirtableError):
            first(db, air, 1)
    left.clear()
    assert sync(db, air, now=datetime.now(timezone.utc) + timedelta(hours=2)).sent == 1
    assert counts(air) == (1, 1, 1, 1, 2)  # complete, and nothing twice
    db.execute("TRUNCATE airtable_sync")
    first(db, good, 1)
    plain = [[sorted((f, v) for f, v in r.items() if F.TABLES[k].fields[f].type != F.LINK) for r in t.values()]
             for k, t in air.tables.items()]
    assert plain == [[sorted((f, v) for f, v in r.items() if F.TABLES[k].fields[f].type != F.LINK) for r in t.values()]
                     for k, t in good.tables.items()]


def test_a_lost_answer_and_then_another_date_is_still_one_record(db: psycopg.Connection, air: FakeAirtable) -> None:
    sid = add(db, {"FLT-901": (1, 45)})
    lost = [TimeoutError()]
    air.fail = lambda method, kind, body: lost.pop() if lost and method == "PATCH" and kind == F.GOODS_T else None
    with pytest.raises(AirtableError):
        first(db, air, 1)
    change(db, sid, service_date="2026-12-08")
    filters(db, sid, {})
    sync(db, air)
    assert {k: r[F.G_QUANTITY] for k, r in air.rows(F.GOODS_T).items()} == {
        "1111ТЕС · 2026-12-08 · TOS-015": 30, "1111ТЕС · 2026-12-08 · FLT-901": 0}


def test_one_refused_service_does_not_stop_the_others(db: psycopg.Connection, air: FakeAirtable) -> None:
    for day in range(1, 15):
        add(db, service_date=f"2026-12-{day:02d}", liters=day)

    def fail(method: str, kind: str, body: dict | None) -> Any:
        bad = method == "PATCH" and any(r["fields"].get(F.S_LITERS) == 5 for r in body["records"])
        return 422 if bad else None

    air.fail = fail
    result = first(db, air, 14)
    assert (result.sent, result.failed) == (13, 1)
    assert "1111ТЕС · 2026-12-05" not in {*air.rows(F.SERVICE_T), *air.rows(F.SALE_T)}
    assert sync(db, air).failed == 1 and air.requests == []


def test_a_normal_run_needs_the_first_one(db: psycopg.Connection, air: FakeAirtable, monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    add(db)
    assert command(db, air, monkeypatch) == 1 and "first sync was not done" in capsys.readouterr().err
    assert air.requests == []


# ---------------------------------------------------------------- undo


def test_undo_puts_the_old_values_back(db: psycopg.Connection, air: FakeAirtable) -> None:
    old_service(db, air)
    before = copy.deepcopy(air.tables)
    change(db, 1, price_mnt=5000, paid_at="2026-12-02T05:00:00+00:00", odometer_replaced=True)
    add(db, vehicle_id=2, driver_phone=PHONE_B)
    run = first(db, air, 1).run
    only_old = next(iter(before[F.SERVICE_T]))
    air.tables[F.SERVICE_T][only_old][F.S_LITERS] = 99  # never written by us in this run
    air.tables[F.SERVICE_T][only_old][F.S_TOTAL] = 6000  # changed by hand after our run
    count, left = S.undo(db, air.client(), run)
    now = air.tables[F.SERVICE_T][only_old]
    assert now == {**before[F.SERVICE_T][only_old], F.S_LITERS: 99, F.S_TOTAL: 6000} and count > 0
    assert air.tables[F.TRUCK_T][next(iter(before[F.TRUCK_T]))] == before[F.TRUCK_T][next(iter(before[F.TRUCK_T]))]
    assert sum("Delete it in Airtable by hand" in x for x in left) == 5 and sum("changed again" in x for x in left) == 1
    assert len(air.tables[F.SERVICE_T]) == 2  # nothing is deleted by the program
    with pytest.raises(S.SyncError, match="no run 99"):
        S.undo(db, air.client(), 99)
    again = sync(db, air)  # turned on again without deleting them: found by their key, no second copy
    assert again.sent == 2 and counts(air) == (2, 2, 2, 2, 2)


# ---------------------------------------------------------------- command, log and limits


def command(db: psycopg.Connection, air: FakeAirtable, monkeypatch: pytest.MonkeyPatch, *argv: str,
            terminal: bool = False, out: Any = print) -> int:
    class Same:
        def __enter__(self) -> psycopg.Connection:
            return db

        def __exit__(self, *_: Any) -> None:
            db.execute("SELECT pg_advisory_unlock_all()")

    monkeypatch.setattr(S.psycopg, "connect", lambda *a, **k: Same())
    return S.main(list(argv), air.client(), out=out, terminal=terminal)


def test_the_log_has_counts_only(db: psycopg.Connection, air: FakeAirtable, monkeypatch: pytest.MonkeyPatch,
                                 capsys: pytest.CaptureFixture[str]) -> None:
    add(db, price_mnt=123456, driver_phone=PHONE_A)
    add(db, service_date="2026-12-02", driver_phone="99999999")
    assert command(db, air, monkeypatch, "--first", "--new", "2") == 0
    assert command(db, air, monkeypatch) == 0
    change(db, 1, price_mnt=654321)
    air.fail = lambda method, kind, body: 422 if method == "PATCH" else None
    assert command(db, air, monkeypatch) == 0
    change(db, 1, price_mnt=654322)
    air.fail = lambda method, kind, body: 503
    assert command(db, air, monkeypatch) == 1
    text = "".join(capsys.readouterr())
    assert re.findall(r"airtable sync: (\d+) services sent, (\d+) failed, (\d+) to look at", text) == [
        ("2", "0", "1"), ("0", "0", "0"), ("0", "1", "1")]
    for secret in ("ТЕС", "Тест", PHONE_A, "9999", "123456", "65432", TOKEN, BASE, "rec0", "fld"):
        assert secret not in text


def test_details_only_in_a_terminal(db: psycopg.Connection, air: FakeAirtable, monkeypatch: pytest.MonkeyPatch,
                                    capsys: pytest.CaptureFixture[str]) -> None:
    add(db)
    for argv in (["--dry-run"], ["--undo", "1"]):
        assert command(db, air, monkeypatch, *argv) == 1 and air.requests == []
    lines_: list[str] = []
    assert command(db, air, monkeypatch, "--dry-run", terminal=True, out=lines_.append) == 0
    assert lines_[-1] == "Nothing was written." and any("1111ТЕС" in x for x in lines_)


def test_two_runs_never_work_together(db: psycopg.Connection, air: FakeAirtable, monkeypatch: pytest.MonkeyPatch,
                                      capsys: pytest.CaptureFixture[str]) -> None:
    from tests.test_schema import database_url
    with psycopg.connect(database_url(), autocommit=True) as other:
        other.execute("SELECT pg_advisory_lock(%s)", (S.LOCK,))
        assert command(db, air, monkeypatch) == 0 and "still working" in capsys.readouterr().out
    assert air.requests == []


def test_no_service_in_our_database_changes(db: psycopg.Connection, air: FakeAirtable) -> None:
    add(db, {"FLT-901": (1, 45)})
    before = db.execute("SELECT * FROM service_records").fetchall(), lines(db, 1)
    first(db, air, 1)
    assert (db.execute("SELECT * FROM service_records").fetchall(), lines(db, 1)) == before


# ---------------------------------------------------------------- without a database


def test_check_finds_what_does_not_fit(air: FakeAirtable, monkeypatch: pytest.MonkeyPatch,
                                       capsys: pytest.CaptureFixture[str]) -> None:
    assert S.main(["--check"], air.client()) == 0 and "0 problems" in capsys.readouterr().out
    schema = air.schema()
    tables = {t["id"]: {f["id"]: f for f in t["fields"]} for t in schema["tables"]}
    tables[F.TABLES[F.SERVICE_T].id][F.S_KEY]["type"] = "formula"
    tables[F.TABLES[F.SERVICE_T].id][F.S_OIL]["options"]["choices"].pop()
    tables[F.TABLES[F.GOODS_T].id][F.G_PRODUCT]["options"]["linkedTableId"] = "tblOther"
    sale = next(t for t in schema["tables"] if t["id"] == F.TABLES[F.SALE_T].id)
    sale["fields"] = [f for f in sale["fields"] if f["id"] != F.B_WORK]
    schema["tables"] = [t for t in schema["tables"] if t["id"] != F.TABLES[F.COMPANY_T].id]
    monkeypatch.setattr(air, "schema", lambda: schema)
    problems = S.check(air.client())
    assert len(problems) == 5 and S.main(["--check"], air.client()) == 1


def test_wrong_options_and_missing_settings(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    for argv in (["--first"], ["--new", "2"], ["--first", "--dry-run", "--new", "2"]):
        with pytest.raises(SystemExit):
            S.main(argv)
    monkeypatch.setenv("AIRTABLE_BASE_ID", BASE)
    monkeypatch.setenv("AIRTABLE_WRITE_TOKEN", "")
    assert S.main([]) == 1 and "AIRTABLE_WRITE_TOKEN is missing" in capsys.readouterr().err


def test_waits_between_requests_and_after_too_many(air: FakeAirtable) -> None:
    codes = [429]
    air.fail = lambda *_: codes.pop() if codes else None
    client = air.client()
    client.schema()
    client.schema()
    assert air.waits == [RETRY_SECONDS, 0.25, 0.25] and client.calls == 3


@pytest.mark.parametrize(("code", "kind"), [(401, AirtableError), (403, AirtableError), (404, AirtableError),
                                            (429, AirtableError), (500, AirtableError), (400, Refused), (422, Refused)])
def test_errors_say_the_table_and_no_secret(air: FakeAirtable, code: int, kind: type) -> None:
    air.fail = lambda *_: code
    with pytest.raises(AirtableError) as error:
        air.client().read(F.TABLES[F.SALE_T])
    assert type(error.value) is kind and str(code) in str(error.value) and "Борлуулалт" in str(error.value)
    assert TOKEN not in str(error.value) and BASE not in str(error.value)


@pytest.mark.parametrize("answer", [[], {}, {"records": None}, {"records": []}])
def test_a_strange_answer_to_a_write_is_an_error(answer: Any) -> None:
    client = Airtable(BASE, TOKEN, lambda request: answer, lambda _: None)
    with pytest.raises(AirtableError, match="unexpected"):
        client.write(F.TABLES[F.SALE_T], [{"id": None, "fields": {F.B_KEY: "x"}}])


def test_a_key_with_quotes_cannot_break_the_formula(air: FakeAirtable) -> None:
    rid = air.add(F.TRUCK_T, {F.T_KEY: "А'Б\\В"})
    found = air.client().read(F.TABLES[F.TRUCK_T], "OR({%s}=%s)" % (F.T_KEY, S._quoted("А'Б\\В")))
    assert [r["id"] for r in found] == [rid]


def test_the_code_has_no_delete_request_and_guesses_no_choice() -> None:
    for path in CODE.glob("*.py"):
        code = path.read_text(encoding="utf-8")
        assert not re.search(r"""["']DELETE["']|["']PUT["']""", code), path.name
        assert "typecast" not in code, path.name
    assert set(re.findall(r'self\._call\("(\w+)"', (CODE / "client.py").read_text())) == {"GET", "POST", "PATCH"}


def test_field_ids_are_unique_and_only_ours() -> None:
    ids = [f for t in F.TABLES.values() for f in t.fields]
    assert len(ids) == len(set(ids)) == 46 and len({t.id for t in F.TABLES.values()}) == 6
    assert all(re.fullmatch(r"fld\w{14}", f) for f in ids) and all(t.key in t.fields for t in F.TABLES.values())
    assert set(F.LINKS) == {f for t in F.TABLES.values() for f, x in t.fields.items() if x.type == F.LINK}
    assert json.dumps(ids).isascii()
