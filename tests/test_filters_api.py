"""Airtable task 5 in the API: filters with their own price, and every money rule on service price + filters.

Postgres + sample data + every migration, today = 2026-09-30 (the client of tests/test_api_data.py). All trucks,
people, companies and filters are made up. SKIPPED without a database.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text

from backend.common import input_checks as C
from tests.test_api_data import client, pg  # noqa: F401  (fixtures)
from tests.test_debt_rules_api import APPROVER, body, company, fix, old_service, post, refused  # noqa: F401

A, B = "FLT-901", "FLT-902"


@pytest.fixture(autouse=True)
def filters(client: TestClient, pg: Connection) -> None:  # noqa: F811  (client: its savepoint comes first)
    pg.execute(text("INSERT INTO products (code, maker_code, name, category, filter_type, airtable_id, active) VALUES "
                    "('FLT-901', 'T901', 'Тест фильтр А', 'Фильтр', 'Тосны', 'rec1', true), "
                    "('FLT-902', NULL, 'Тест фильтр Б', 'Фильтр', NULL, 'rec2', true), "
                    "('FLT-903', 'T903', 'Хуучин фильтр', 'Фильтр', NULL, 'rec3', false), "
                    "('TOS-901', NULL, 'Тест тос', 'Тос', NULL, 'rec4', true)"))


def item(code: str = A, quantity: int = 2, price: int | None = 45000) -> dict[str, Any]:
    return {"code": code, "quantity": quantity, "unit_price_mnt": price}


def put(client: TestClient, sid: int, *items: dict, **more: Any) -> Any:  # noqa: F811
    return client.put(f"/services/{sid}/items", json={"items": list(items), **more})


def pay(client: TestClient, sid: int, action: str, **more: Any) -> Any:  # noqa: F811
    return client.post(f"/services/{sid}/payment", json={"action": action, **more})


def rows(pg: Connection, sid: int) -> list[tuple]:  # noqa: F811
    return [tuple(r) for r in pg.execute(text("SELECT product_code, quantity, unit_price_mnt FROM service_items "
                                              "WHERE service_id = :s ORDER BY 1"), {"s": sid})]


def test_filter_list_is_our_own_copy(client: TestClient, pg: Connection) -> None:  # noqa: F811
    answer = client.get("/products/filters").json()
    assert answer["filters"] == [
        {"code": A, "maker_code": "T901", "name": "Тест фильтр А", "filter_type": "Тосны"},
        {"code": B, "maker_code": None, "name": "Тест фильтр Б", "filter_type": None}]
    assert answer["updated_at"] is not None
    pg.execute(text("DELETE FROM products"))
    assert client.get("/products/filters").json() == {"updated_at": None, "filters": []}


@pytest.mark.parametrize(("price", "items", "filters_mnt", "total", "status"), [
    (555000, [item()], 90000, 645000, "pending"),
    (555000, [item(price=0)], 0, 555000, "pending"),
    (0, [item(quantity=1)], 45000, 45000, "pending"),
    (0, [item(price=0)], 0, 0, "paid"),
    (0, [], 0, 0, "paid"),
    (None, [item()], 90000, None, "pending"),
    (555000, [], 0, 555000, "pending"),
    (555000, [item(), item(B, 1, 30000)], 120000, 675000, "pending")])
def test_money_table(client: TestClient, pg: Connection, price: int | None, items: list, filters_mnt: int,  # noqa: F811
                     total: int | None, status: str) -> None:
    s = post(client, price_mnt=price, items=items)
    assert (s["price_mnt"], s["filters_mnt"], s["total_mnt"], s["payment_status"]) == (price, filters_mnt, total, status)
    assert s["filters_supplied"] is bool(items) and len(s["items"]) == len(items)
    if status != "paid":
        assert pay(client, s["id"], "unpaid").json()["amount_due"] == total
    card = client.get(f"/vehicles/{s['vehicle_id']}").json()["last_service"]
    assert (card["total_mnt"], card["items"]) == (total, s["items"])


def test_lines_are_shown_with_name_and_sum(client: TestClient, pg: Connection) -> None:  # noqa: F811
    s = post(client, price_mnt=1, items=[item(B, 1, 45), item()])
    assert s["items"][0] == {"code": A, "maker_code": "T901", "name": "Тест фильтр А", "quantity": 2,
                             "unit_price_mnt": 45000, "line_mnt": 90000}
    assert s["items"][1]["line_mnt"] == 45  # 45 stays 45: never multiplied


@pytest.mark.parametrize("bad", [
    item(price=None), {"code": A, "quantity": 1}, item(quantity=0), item(quantity=51), item(price=-1),
    item(price=10_000_001), item(price=45000.5), item(price="45000"), {**item(), "name": "x"}, item("")])
def test_a_bad_line_saves_nothing(client: TestClient, pg: Connection, bad: dict) -> None:  # noqa: F811
    refused(client, pg, "", price_mnt=555000, items=[bad])


def test_unknown_twice_or_too_much_saves_nothing(client: TestClient, pg: Connection) -> None:  # noqa: F811
    refused(client, pg, C.UNKNOWN_FILTER, items=[item("FLT-999")])
    refused(client, pg, C.UNKNOWN_FILTER, items=[item("TOS-901")])  # oil is a product, but no filter
    saved = post(client, items=[item()])
    assert put(client, saved["id"], item("TOS-901")).status_code == 422 and len(rows(pg, saved["id"])) == 1
    refused(client, pg, "twice", items=[item(), item()])
    refused(client, pg, "over", price_mnt=99_990_000, items=[item()])
    assert post(client, items=[item("FLT-903")])["items"][0]["code"] == "FLT-903"  # left the list meanwhile


# ---------------------------------------------------------------- task 3 rules on the total


def test_a_priced_filter_makes_a_free_service_a_debt(client: TestClient, pg: Connection) -> None:  # noqa: F811
    refused(client, pg, C.PHONE_NEEDED, price_mnt=0, items=[item()], driver_phone=None)
    assert post(client, price_mnt=0, items=[item(price=0)], driver_phone=None)["payment_status"] == "paid"
    s = post(client, price_mnt=0, items=[item()], paid=True, driver_phone=None)
    assert s["payment_status"] == "paid" and s["paid_at"] is not None
    r = pay(client, s["id"], "undo_paid")  # not «nothing owed»: 90 000 is
    assert (r.status_code, r.json()["detail"]["code"]) == (422, "phone_needed")
    assert pay(client, s["id"], "undo_paid", driver_phone="99110001").status_code == 200


def test_unknown_total_cannot_be_paid(client: TestClient, pg: Connection) -> None:  # noqa: F811
    refused(client, pg, C.PRICE_NEEDED, items=[item()], paid=True)
    s = post(client, items=[item()])
    assert pay(client, s["id"], "paid").json()["detail"]["code"] == "price_needed"
    assert client.put(f"/services/{s['id']}/price", json={"price_mnt": 0}).json()["total_mnt"] == 90000
    paid = pay(client, s["id"], "paid").json()
    assert (paid["payment_status"], paid["total_mnt"]) == ("paid", 90000)


def test_price_change_keeps_the_filters(client: TestClient, pg: Connection) -> None:  # noqa: F811
    s = post(client, price_mnt=555000, items=[item()])
    url = f"/services/{s['id']}/price"
    assert client.put(url, json={"price_mnt": 600000}).json()["total_mnt"] == 690000
    assert client.put(url, json={"price_mnt": 100_000_000}).status_code == 422  # over the limit with the filters


def test_company_owes_the_total(client: TestClient, pg: Connection, company: int) -> None:  # noqa: F811
    s = post(client, price_mnt=555000, items=[item()], payer="company", payer_company_id=company, **APPROVER)
    pay(client, s["id"], "unpaid")
    unknown = post(client, items=[item()])
    pay(client, unknown["id"], "unpaid")
    answer = client.get("/payments/receivables").json()
    truck = next(t for t in answer["trucks"] if t["vehicle_id"] == s["vehicle_id"])
    # The service without a price adds nothing and is counted as unknown: its 90 000 is not the total.
    assert (truck["amount_mnt"], truck["services"], truck["services_no_price"]) == (645000, 2, 1)
    before, after = fix(pg, s["id"], "driver")
    assert "645 000 MNT" in before and "645 000 MNT" in after


# ---------------------------------------------------------------- correcting


def test_a_filter_taken_off_stays_with_quantity_0(client: TestClient, pg: Connection) -> None:  # noqa: F811
    s = post(client, price_mnt=555000, items=[item(), item(B, 1, 30000)])
    now = put(client, s["id"], item(B, 3, 20000)).json()
    assert (now["filters_mnt"], now["total_mnt"], [i["code"] for i in now["items"]]) == (60000, 615000, [B])
    assert rows(pg, s["id"]) == [(A, 0, 45000), (B, 3, 20000)]
    none = put(client, s["id"]).json()
    assert (none["filters_supplied"], none["items"], none["total_mnt"]) == (False, [], 555000)
    assert rows(pg, s["id"]) == [(A, 0, 45000), (B, 0, 20000)]
    assert put(client, s["id"], item()).json()["total_mnt"] == 645000  # and back
    assert rows(pg, s["id"])[0] == (A, 2, 45000)


def test_a_paid_amount_never_changes_silently(client: TestClient, pg: Connection) -> None:  # noqa: F811
    s = post(client, price_mnt=555000, items=[item()], paid=True)
    r = put(client, s["id"], item(quantity=3))
    assert (r.status_code, r.json()["detail"]) == (422, {"code": "paid_amount", "message": C.PAID_AMOUNT_CHANGES})
    assert rows(pg, s["id"]) == [(A, 2, 45000)]
    assert put(client, s["id"], item(B)).json()["payment_status"] == "paid"  # another filter, same money
    pay(client, s["id"], "undo_paid")
    assert put(client, s["id"], item(quantity=3)).json()["total_mnt"] == 690000


def test_a_free_service_needs_a_phone_when_it_becomes_a_debt(client: TestClient, pg: Connection) -> None:  # noqa: F811
    s = post(client, price_mnt=0, items=[], driver_phone=None)
    assert put(client, s["id"], item()).json()["detail"]["code"] == "phone_needed"
    assert rows(pg, s["id"]) == []
    done = put(client, s["id"], item(), driver_phone="9911 0001").json()
    assert (done["driver_phone"], done["payment_status"], done["total_mnt"]) == ("99110001", "pending", 90000)


def test_refused_corrections(client: TestClient, pg: Connection) -> None:  # noqa: F811
    s = post(client, price_mnt=99_950_000, items=[])
    assert put(client, s["id"], item("FLT-999")).json()["detail"] == C.UNKNOWN_FILTER
    assert put(client, s["id"], item(), item()).status_code == 422
    assert put(client, s["id"], item()).status_code == 422  # over the limit
    assert put(client, 999999, item()).status_code == 404
    assert rows(pg, s["id"]) == []


def test_old_services_keep_their_amount_and_get_no_filters(client: TestClient, pg: Connection) -> None:  # noqa: F811
    sid = old_service(pg)
    shown = next(s for s in client.get("/vehicles/1").json()["history"] if s["id"] == sid)
    assert (shown["total_mnt"], shown["filters_supplied"], shown["items"]) == (80000, None, [])
    r = put(client, sid, item())
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "no_filters")
    assert pay(client, sid, "paid").json()["total_mnt"] == 80000


def test_search_rows_carry_the_total(client: TestClient, pg: Connection) -> None:  # noqa: F811
    s = post(client, price_mnt=555000, items=[item()])
    found = client.get("/vehicles/search", params={"q": "0777 ТЕС", "with_services": True}).json()
    row = next(v for v in found["vehicles"] if v["id"] == s["vehicle_id"])
    assert row["last_service"]["total_mnt"] == 645000 and row["services"][0]["items"][0]["quantity"] == 2
