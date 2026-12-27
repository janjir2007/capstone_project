"""Airtable task 3: debt rules in the API (saving, after saving, contracts, the two server commands).

Postgres + sample data + every migration, today = 2026-09-30 (the client of tests/test_api_data.py). All trucks,
people and companies are made up. SKIPPED without a database.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text
from sqlalchemy.orm import Session

from backend.api.models import ServiceRecord
from backend.common import input_checks as C
from backend.tools import company_contract, fix_payer
from tests.test_api_data import TODAY, client, pg, service_body  # noqa: F401  (fixtures)

PLATE = "0777 ТЕС"
APPROVER = {"approved_by_name": "Туршилт Б.", "approved_by_position": "Менежер", "approved_by_phone": "9911-0002"}


@pytest.fixture
def company(pg: Connection) -> int:  # noqa: F811
    """A made-up company with a contract and no end date."""
    return pg.execute(text("INSERT INTO companies (name, has_contract) VALUES ('Тест Гэрээт ХХК', true) RETURNING id")
                      ).scalar_one()


def body(**fields: Any) -> dict[str, Any]:
    return service_body(identifier=PLATE, company_name="Тест эзэн", **fields)


def post(client: TestClient, **fields: Any) -> dict:  # noqa: F811
    r = client.post("/services", params={"force": True}, json=body(**fields))
    assert r.status_code == 201, r.text
    return r.json()["service"]


def refused(client: TestClient, pg: Connection, message: str, **fields: Any) -> None:  # noqa: F811
    """422 with this text, and no service, truck or company was added."""
    count = text("SELECT (SELECT count(*) FROM service_records), (SELECT count(*) FROM vehicles), "
                 "(SELECT count(*) FROM companies)")
    before = pg.execute(count).one()
    r = client.post("/services", json=body(**fields))
    assert r.status_code == 422 and message in r.text, r.text
    assert pg.execute(count).one() == before


def old_service(pg: Connection, **fields: Any) -> int:  # noqa: F811
    """A tracked service saved before migration 015: empty payer, no phone."""
    row = {"price_mnt": 80000, **fields}
    return pg.execute(text("INSERT INTO service_records (vehicle_id, service_date, odometer_km, oil_grade, liters, payer, "
                           "price_mnt) VALUES (1, '2026-09-20', 260000, '15W-40', 30, NULL, :price_mnt) RETURNING id"),
                      row).scalar_one()


# ---------------------------------------------------------------- saving


def test_not_paid_needs_a_phone(client: TestClient, pg: Connection) -> None:  # noqa: F811
    refused(client, pg, C.PHONE_NEEDED, driver_phone=None, price_mnt=80000)
    refused(client, pg, C.PHONE_NEEDED, driver_phone=" ", price_mnt=80000)
    refused(client, pg, C.PHONE_NEEDED, driver_phone=None)  # an empty price is a debt too
    s = post(client, price_mnt=80000)
    assert (s["payer"], s["payer_company"], s["payment_status"], s["driver_phone"]) == (
        "driver", None, "pending", "99110009")


@pytest.mark.parametrize("phone", ["99999999", "12345678", "09911000", "40000001"])
def test_a_filler_phone_is_refused(client: TestClient, pg: Connection, phone: str) -> None:  # noqa: F811
    refused(client, pg, C.PHONE_WRONG, driver_phone=phone, price_mnt=80000)
    refused(client, pg, C.PHONE_WRONG, driver_phone=phone, price_mnt=80000, paid=True)


def test_paid_or_free_needs_no_phone(client: TestClient, pg: Connection) -> None:  # noqa: F811
    paid = post(client, driver_phone=None, price_mnt=80000, paid=True)
    assert paid["payment_status"] == "paid" and paid["paid_at"] is not None
    assert post(client, driver_phone=None, price_mnt=0)["payment_status"] == "paid"


def test_paid_without_a_price_is_refused(client: TestClient, pg: Connection) -> None:  # noqa: F811
    refused(client, pg, C.PRICE_NEEDED, paid=True)


def test_company_pays(client: TestClient, pg: Connection, company: int) -> None:  # noqa: F811
    s = post(client, price_mnt=80000, payer="company", payer_company_id=company, **APPROVER)
    assert (s["payer"], s["payer_company"]) == ("company", {"id": company, "name": "Тест Гэрээт ХХК"})
    assert (s["approved_by_name"], s["approved_by_position"], s["approved_by_phone"]) == (
        "Туршилт Б.", "Менежер", "99110002")
    card = client.get(f"/vehicles/{s['vehicle_id']}").json()
    assert card["last_service"]["payer_company"]["name"] == "Тест Гэрээт ХХК"
    assert card["company"]["name"] == "Тест эзэн"  # the truck keeps its own company


def test_company_needs_everything(client: TestClient, pg: Connection, company: int) -> None:  # noqa: F811
    full = {"price_mnt": 80000, "payer": "company", "payer_company_id": company, **APPROVER}
    refused(client, pg, C.COMPANY_NEEDED, **full | {"payer_company_id": None})
    refused(client, pg, C.PHONE_NEEDED, **full, driver_phone=None)
    for name in APPROVER:
        refused(client, pg, C.APPROVER_NEEDED, **full | {name: " "})
    refused(client, pg, C.PHONE_WRONG, **full | {"approved_by_phone": "99999999"})
    refused(client, pg, "takes no", **full | {"payer": "driver"})


def test_no_debt_without_a_running_contract(client: TestClient, pg: Connection, company: int) -> None:  # noqa: F811
    full = {"price_mnt": 80000, "payer": "company", **APPROVER}
    other = pg.execute(text("SELECT id FROM companies WHERE NOT has_contract LIMIT 1")).scalar_one()
    refused(client, pg, C.NO_CONTRACT, **full, payer_company_id=other)
    refused(client, pg, C.NO_CONTRACT, **full, payer_company_id=999999)
    listed = lambda: [c["id"] for c in client.get("/companies/with-contract").json()]  # noqa: E731
    end = text("UPDATE companies SET contract_end = :d WHERE id = :c")
    pg.execute(end, {"d": TODAY, "c": company})  # the last day still counts
    assert listed() == [company]
    debt = post(client, **full, payer_company_id=company)
    pg.execute(end, {"d": TODAY - timedelta(days=1), "c": company})
    assert listed() == []
    refused(client, pg, C.NO_CONTRACT, **full, payer_company_id=company)
    # The old debt stays, is shown, and can still be paid.
    client.post(f"/services/{debt['id']}/payment", json={"action": "unpaid"})
    truck = next(t for t in client.get("/payments/receivables").json()["trucks"] if t["vehicle_id"] == debt["vehicle_id"])
    assert (truck["payer_companies"], truck["approver_name"], truck["approver_phone"], truck["driver_phone"]) == (
        ["Тест Гэрээт ХХК"], "Туршилт Б.", "99110002", "99110009")
    paid = client.post(f"/services/{debt['id']}/payment", json={"action": "paid"}).json()
    assert (paid["payment_status"], paid["payer"]) == ("paid", "company")


# ---------------------------------------------------------------- after saving


@pytest.mark.parametrize("action", ["undo_paid", "unpaid"])
def test_paid_cannot_become_a_debt_without_a_phone(client: TestClient, pg: Connection, action: str) -> None:  # noqa: F811
    s = post(client, driver_phone=None, price_mnt=80000, paid=True)
    url = f"/services/{s['id']}/payment"
    r = client.post(url, json={"action": action})
    assert (r.status_code, r.json()["detail"]) == (422, {"code": "phone_needed", "message": C.PHONE_NEEDED})
    assert client.get(f"/vehicles/{s['vehicle_id']}").json()["last_service"]["payment_status"] == "paid"
    assert client.post(url, json={"action": action, "driver_phone": "99999999"}).status_code == 422
    done = client.post(url, json={"action": action, "driver_phone": "9911 0001"}).json()
    assert (done["driver_phone"], done["paid_at"]) == ("99110001", None)


def test_free_job_cannot_become_a_debt_without_a_phone(client: TestClient, pg: Connection) -> None:  # noqa: F811
    s = post(client, driver_phone=None, price_mnt=0)
    url = f"/services/{s['id']}/price"
    for price in (80000, None):
        assert client.put(url, json={"price_mnt": price}).json()["detail"]["code"] == "phone_needed"
    assert client.put(url, json={"price_mnt": 80000, "driver_phone": "99110001"}).json()["driver_phone"] == "99110001"


def test_a_saved_phone_is_never_replaced(client: TestClient, pg: Connection) -> None:  # noqa: F811
    s = post(client, price_mnt=80000)
    done = client.post(f"/services/{s['id']}/payment", json={"action": "unpaid", "driver_phone": "99110001"}).json()
    assert done["driver_phone"] == "99110009"


def test_no_price_cannot_be_marked_paid_later(client: TestClient, pg: Connection) -> None:  # noqa: F811
    s = post(client)
    url = f"/services/{s['id']}"
    r = client.post(f"{url}/payment", json={"action": "paid"})
    assert (r.status_code, r.json()["detail"]) == (422, {"code": "price_needed", "message": C.PRICE_NEEDED})
    assert client.get(f"/vehicles/{s['vehicle_id']}").json()["last_service"]["payment_status"] == "pending"
    assert client.post(f"{url}/payment", json={"action": "unpaid"}).status_code == 200  # «Авлага» needs no price
    assert client.put(f"{url}/price", json={"price_mnt": 80000}).status_code == 200
    assert client.post(f"{url}/payment", json={"action": "paid"}).json()["payment_status"] == "paid"


def test_price_of_a_paid_service_cannot_be_removed(client: TestClient, pg: Connection) -> None:  # noqa: F811
    """Otherwise: price, «Төлсөн», price away = paid without an amount."""
    s = post(client, price_mnt=80000, paid=True)
    url = f"/services/{s['id']}"
    r = client.put(f"{url}/price", json={"price_mnt": None})
    assert (r.status_code, r.json()["detail"]) == (422, {"code": "price_needed", "message": C.PAID_NEEDS_PRICE})
    kept = client.get(f"/vehicles/{s['vehicle_id']}").json()["last_service"]
    assert (kept["price_mnt"], kept["payment_status"]) == (80000, "paid")
    assert client.put(f"{url}/price", json={"price_mnt": 90000}).status_code == 200
    client.post(f"{url}/payment", json={"action": "undo_paid"})
    assert client.put(f"{url}/price", json={"price_mnt": None}).status_code == 200  # not paid: fine


def test_old_service_without_a_price_can_be_marked_paid(client: TestClient, pg: Connection) -> None:  # noqa: F811
    sid = old_service(pg, price_mnt=None)
    assert client.post(f"/services/{sid}/payment", json={"action": "paid"}).json()["payment_status"] == "paid"
    for price in (80000, None):
        r = client.put(f"/services/{sid}/price", json={"price_mnt": price})
        assert r.status_code == 200 and r.json()["payment_status"] == "paid"


def test_old_service_without_a_phone_works_as_before(client: TestClient, pg: Connection) -> None:  # noqa: F811
    sid = old_service(pg)
    shown = next(s for s in client.get("/vehicles/1").json()["history"] if s["id"] == sid)
    assert (shown["payer"], shown["driver_phone"], shown["price_mnt"]) == (None, None, 80000)
    for action, paid in (("paid", True), ("undo_paid", False), ("unpaid", False), ("paid", True)):
        r = client.post(f"/services/{sid}/payment", json={"action": action})
        assert r.status_code == 200 and (r.json()["paid_at"] is not None) == paid, r.text
    assert client.put(f"/services/{sid}/price", json={"price_mnt": 90000}).status_code == 200


# ---------------------------------------------------------------- backend.tools.company_contract


def test_contract_command(pg: Connection) -> None:  # noqa: F811
    def run(name: str, on: bool = True, until: date | None = None) -> str:
        with Session(pg, join_transaction_mode="create_savepoint") as session:
            answer = company_contract.set_contract(session, name, on, until, TODAY)
            session.commit()
            return answer

    def row(name: str) -> tuple:
        return tuple(pg.execute(text("SELECT has_contract, contract_end FROM companies WHERE name = :n"), {"n": name}).one())

    assert "new company added" in run("Тест  Нэг ХХК")
    assert row("Тест Нэг ХХК") == (True, None)
    assert "new company" not in run("тест нэг ххк", until=date(2027, 6, 30))  # same company
    assert row("Тест Нэг ХХК") == (True, date(2027, 6, 30))
    assert "Old debts stay" in run("Тест Нэг ХХК", on=False)
    assert row("Тест Нэг ХХК") == (False, None)
    for name, on, until in ((" ", True, None), ("тодорхойгүй", True, None), ("Байхгүй ХХК", False, None),
                            ("Тест Нэг ХХК", True, TODAY - timedelta(days=1))):
        with pytest.raises(company_contract.ContractError):
            run(name, on, until)


# ---------------------------------------------------------------- backend.tools.fix_payer


def fix(pg: Connection, sid: int, payer: str, **extra: Any) -> tuple[str, str]:  # noqa: F811
    with Session(pg, join_transaction_mode="create_savepoint") as session:
        answer = fix_payer.change_payer(session, sid, payer, **extra)
        session.commit()
        return answer


def test_fix_payer_both_ways_and_keeps_the_old_values(client: TestClient, pg: Connection, company: int) -> None:  # noqa: F811
    s = post(client, price_mnt=80000)
    to_company = {"company": "тест гэрээт ххк", "name": "Туршилт Б.", "position": "Менежер", "phone": "99110002"}
    before, after = fix(pg, s["id"], "company", **to_company)
    assert "driver 99110009" in before and "company Тест Гэрээт ХХК, approved by Туршилт Б." in after
    now = client.get(f"/vehicles/{s['vehicle_id']}").json()["last_service"]
    assert (now["payer"], now["payer_company"]["id"], now["price_mnt"], now["driver_phone"]) == (
        "company", company, 80000, "99110009")
    with pytest.raises(fix_payer.PayerError, match="already"):
        fix(pg, s["id"], "company", **to_company)
    fix(pg, s["id"], "driver")
    now = client.get(f"/vehicles/{s['vehicle_id']}").json()["last_service"]
    assert (now["payer"], now["payer_company"], now["approved_by_name"]) == ("driver", None, None)
    log = pg.execute(text("SELECT before->>'payer', after->>'payer', before->>'approved_by_phone' FROM payer_changes "
                          "WHERE service_id = :s ORDER BY id"), {"s": s["id"]}).all()
    assert [tuple(r) for r in log] == [("driver", "company", None), ("company", "driver", "99110002")]


def test_fix_payer_refusals_change_nothing(client: TestClient, pg: Connection, company: int) -> None:  # noqa: F811
    s = post(client, price_mnt=80000)
    good = {"company": "Тест Гэрээт ХХК", "name": "Туршилт Б.", "position": "Менежер", "phone": "99110002"}
    pg.execute(text("UPDATE companies SET contract_end = :d WHERE id = :c"), {"d": TODAY, "c": company})
    for sid, payer, extra in ((999999, "driver", {}), (old_service(pg), "driver", {}), (s["id"], "driver", {}),
                              (s["id"], "driver", {"phone": "99110003"}),
                              (s["id"], "company", good | {"company": "Тест эзэн"}),
                              (s["id"], "company", good | {"name": " "}),
                              (s["id"], "company", good | {"phone": "99999999"})):
        with pytest.raises(fix_payer.PayerError):
            fix(pg, sid, payer, **extra)
    assert pg.execute(text("SELECT count(*) FROM payer_changes")).scalar_one() == 0
    assert client.get(f"/vehicles/{s['vehicle_id']}").json()["last_service"]["payer"] == "driver"
    # The contract counts on the service's own day, so a late correction still works after it ended.
    pg.execute(text("UPDATE service_records SET service_date = service_date - 1 WHERE id = :s"), {"s": s["id"]})
    pg.execute(text("UPDATE companies SET contract_end = :d WHERE id = :c"), {"d": TODAY - timedelta(days=1), "c": company})
    fix(pg, s["id"], "company", **good)


def test_fix_payer_of_a_paid_service_without_a_phone(client: TestClient, pg: Connection, company: int) -> None:  # noqa: F811
    s = post(client, price_mnt=80000, paid=True, driver_phone=None)
    fix(pg, s["id"], "company", company="Тест Гэрээт ХХК", name="Туршилт Б.", position="Менежер", phone="99110002")
    with Session(pg, join_transaction_mode="create_savepoint") as session:
        assert session.get(ServiceRecord, s["id"]).driver_phone is None
        assert [line for line in fix_payer.show(session, "0777тес") if line.startswith(f"#{s['id']} ")]
