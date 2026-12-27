"""Airtable task 2: broken and replaced odometers in the API (saving, km per day, reminders, Messenger).

Postgres + sample data, today = 2026-10-12 (the client of tests/test_reminders.py). Trucks are made up.
SKIPPED without a database.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text

from backend.api.messenger.texts import STAFF_WILL_CHECK
from tests.test_api_data import pg  # noqa: F401  (fixture)
from tests.test_km_engine_api import card, check_ids, reading
from tests.test_messenger import ON_OTN, PSID, bot, message, send_events, settings_on  # noqa: F401  (fixture: bot)
from tests.test_reminders import client, default_rules, due, due_ids, new_service, sent  # noqa: F401
from tests.test_serving import model_dir  # noqa: F401  (fixture)

PLATE = "0777 ТЕС"


def broken(client: TestClient, day: str, **extra: object) -> dict:  # noqa: F811
    return new_service(client, PLATE, day, km=None, odometer_broken=True, **extra)


def refused(client: TestClient, **body: object) -> str:  # noqa: F811
    r = client.post("/services", json={"identifier": PLATE, "company_name": "Test", "oil_grade": "10W-40",
                                       "liters": 30, "driver_phone": "99110009", **body})
    assert r.status_code == 422, r.text
    return str(r.json()["detail"])


def pace(client: TestClient, vid: int) -> dict:  # noqa: F811
    return card(client, vid)["pace"]


# ---------------------------------------------------------------- saving


def test_broken_saved_without_km_and_without_a_reading(client: TestClient, pg: Connection) -> None:  # noqa: F811
    saved = broken(client, "2026-10-01")
    service = saved["service"]
    assert (service["odometer_broken"], service["odometer_replaced"], service["odometer_km"], service["target_km"],
            service["interval_km"]) == (True, False, None, None, None)
    assert pg.execute(text("SELECT count(*) FROM odometer_readings WHERE vehicle_id = :v"),
                      {"v": saved["vehicle_id"]}).scalar_one() == 0
    shown = card(client, saved["vehicle_id"])
    assert shown["last_service"]["odometer_broken"] is True and shown["readings"] == []


@pytest.mark.parametrize("body", [
    {"odometer_km": 200000, "odometer_broken": True}, {"engine_hours": 900, "odometer_replaced": True}, {},
    {"odometer_broken": True, "odometer_replaced": True}])
def test_contradictions_refused(client: TestClient, body: dict) -> None:  # noqa: F811
    refused(client, **body)


# ---------------------------------------------------------------- the km is compared with the last REAL km


def test_km_after_broken_compared_with_the_last_real_km(client: TestClient) -> None:  # noqa: F811
    new_service(client, PLATE, "2026-07-01", km=200_000)
    broken(client, "2026-08-20")
    assert "200 000" in refused(client, odometer_km=199_000)
    new_service(client, PLATE, "2026-10-10", km=215_000)


def test_km_never_compared_with_a_fake_one(client: TestClient, pg: Connection) -> None:  # noqa: F811
    """Before the cleanup an old service still holds 1111111: skipped, the 200 000 before it counts."""
    vid = new_service(client, PLATE, "2026-07-01", km=200_000)["vehicle_id"]
    fake = new_service(client, PLATE, "2026-08-20", km=205_000)["service"]["id"]
    pg.execute(text("UPDATE service_records SET odometer_km = 1111111, target_km = 1111111 + interval_km "
                    "WHERE id = :s"), {"s": fake})
    assert "200 000" in refused(client, odometer_km=150_000)
    new_service(client, PLATE, "2026-10-10", km=215_000)
    assert pace(client, vid)["rate_per_day"] is None


# ---------------------------------------------------------------- km per day starts again


def test_broken_then_repaired_starts_again(client: TestClient) -> None:  # noqa: F811
    vid = new_service(client, PLATE, "2026-05-01", km=200_000)["vehicle_id"]
    broken(client, "2026-06-20")
    new_service(client, PLATE, "2026-08-01", km=215_000)        # the first real km after the repair
    first = pace(client, vid)
    assert (first["rate_per_day"], first["basis"], first["reminder_on"]) == (None, "fixed", "2026-10-15")
    new_service(client, PLATE, "2026-09-20", km=225_000)        # 10 000 km in 50 days, from the repair
    assert pace(client, vid)["rate_per_day"] == 200.0


def test_broken_then_replaced_starts_again(client: TestClient, pg: Connection) -> None:  # noqa: F811
    vid = new_service(client, PLATE, "2026-05-01", km=200_000)["vehicle_id"]
    broken(client, "2026-06-20")
    assert "200 000" in refused(client, odometer_km=5_000, service_date="2026-08-01")
    new_service(client, PLATE, "2026-08-01", km=5_000, odometer_replaced=True)
    assert pace(client, vid)["rate_per_day"] is None
    new_service(client, PLATE, "2026-09-20", km=15_000)
    assert pace(client, vid)["rate_per_day"] == 200.0
    statuses = pg.execute(text("SELECT value, status, rate_per_day FROM odometer_readings WHERE vehicle_id = :v "
                               "ORDER BY id"), {"v": vid}).all()
    assert [(int(v), s, None if r is None else float(r)) for v, s, r in statuses] == \
        [(200_000, "ok", None), (5_000, "ok", None), (15_000, "ok", 200.0)]


@pytest.mark.parametrize("km", [5_000, 210_000])
def test_replaced_never_counts_from_the_old_meter(client: TestClient, km: int) -> None:  # noqa: F811
    """Also when the new meter shows more than the old one."""
    vid = new_service(client, PLATE, "2026-08-01", km=200_000)["vehicle_id"]
    new_service(client, PLATE, "2026-10-01", km=km, odometer_replaced=True)
    assert pace(client, vid)["rate_per_day"] is None
    assert reading(client, vid, km + 3_000, "2026-10-11").json()["pace"]["rate_per_day"] == 300.0


# ---------------------------------------------------------------- reminders by days


@pytest.mark.parametrize("extra", [{}, {"engine_hours": 900}])
def test_broken_reminded_after_75_days_never_asked_for_km(client: TestClient, extra: dict) -> None:  # noqa: F811
    saved = broken(client, "2026-07-29", **extra)               # + 75 days = 2026-10-12 = today
    vid, sid = saved["vehicle_id"], saved["service"]["id"]
    p = pace(client, vid)
    assert (p["basis"], p["reminder_on"], p["km_check_on"], p["rate_per_day"]) == ("fixed", "2026-10-12", None, None)
    assert vid not in due_ids(client, as_of="2026-10-11") and vid in due_ids(client)
    assert next(r for r in due(client)["reminders"] if r["vehicle_id"] == vid)["odometer_km"] is None
    for day in ("2026-09-01", "2026-10-01", "2026-10-11"):
        assert vid not in check_ids(client, as_of=day)
    assert client.post(f"/km-checks/{sid}/sent").status_code == 422
    assert sent(client, sid).status_code == 201
    assert vid not in due_ids(client)


def test_broken_not_due_or_stopped(client: TestClient) -> None:  # noqa: F811
    assert sent(client, broken(client, "2026-07-30")["service"]["id"]).status_code == 422
    late = new_service(client, "0778 ТЕС", "2026-07-01", km=None, phone="99119999", odometer_broken=True)
    assert client.post("/reminders/stops", json={"phone": "99119999"}).status_code in (200, 201)
    assert late["vehicle_id"] not in due_ids(client)


def test_mine_truck_as_before(client: TestClient) -> None:  # noqa: F811
    mine = new_service(client, "0779 ТЕС", "2026-07-01", km=None, engine_hours=900)
    assert pace(client, mine["vehicle_id"])["reminder_on"] is None
    assert mine["vehicle_id"] not in due_ids(client)


# ---------------------------------------------------------------- a driver's km for a broken truck


def test_driver_km_refused_for_a_broken_truck(client: TestClient, pg: Connection) -> None:  # noqa: F811
    vid = broken(client, "2026-10-01")["vehicle_id"]
    r = reading(client, vid, 210_000, "2026-10-11")
    assert r.status_code == 422 and "Спидометр ажиллахгүй" in r.json()["detail"]
    assert pg.execute(text("SELECT count(*) FROM odometer_readings WHERE vehicle_id = :v"), {"v": vid}).scalar_one() == 0


def test_messenger_km_for_a_broken_truck_goes_to_staff(bot, pg: Connection) -> None:  # noqa: F811
    api, sender = bot
    vid = broken(api, "2026-10-01")["vehicle_id"]
    send_events(api, message("0777ТЕС 210000"))
    assert sender.texts() == [STAFF_WILL_CHECK]
    assert pg.execute(text("SELECT count(*) FROM odometer_readings WHERE vehicle_id = :v"), {"v": vid}).scalar_one() == 0


def test_messenger_reminder_for_a_broken_truck(bot, pg: Connection) -> None:  # noqa: F811
    api, sender = bot
    settings_on(api, ON_OTN)
    saved = broken(api, "2026-07-01")
    pg.execute(text("INSERT INTO messenger_otn (psid, vehicle_id, token, expires_at) "
                    "VALUES (:p, :v, 'tok', '2027-01-01')"), {"p": PSID, "v": saved["vehicle_id"]})
    r = api.post(f"/reminders/{saved['service']['id']}/messenger")
    assert r.status_code == 201, r.text
    assert len(sender.calls) == 1
