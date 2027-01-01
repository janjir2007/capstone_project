"""Airtable task 4: what one service looks like in Airtable. Pure functions, made-up data, no network."""

from __future__ import annotations

from typing import Any

import pytest

from backend.airtable import fields as F
from backend.airtable.records import Known, Ref, Service, Want, assign_names, build

PRODUCTS = {"TOS-011": "recO11", "TOS-013": "recO13", "TOS-015": "recO15", "FLT-901": "recF1", "FLT-902": "recF2"}
NAME = "1234ТЕС · 2026-12-25"


def row(**values: Any) -> dict[str, Any]:
    return {"id": 7, "vehicle_id": 3, "identifier_type": "plate", "identifier": "1234 ТЕС", "plate": "1234ТЕС",
            "day": "2026-12-25", "odometer_km": 250000, "odometer_broken": False, "odometer_replaced": False,
            "oil_grade": "15W-40", "liters": 30.5, "driver_name": "Тест Жолооч", "driver_phone": "99110001",
            "price_mnt": 1000, "total_mnt": 1000, "payment_tracked": True, "paid_on": None, "payer": "driver",
            "payer_company_id": None, "payer_company": None, "approved_by_name": None, "approved_by_position": None,
            "approved_by_phone": None, "visit_no": 2, "is_newest": True, "newest_name": True, "items": [], **values}


def service(companies: dict | None = None, **values: Any) -> Service:
    return build(row(**values), NAME, companies or {}, PRODUCTS)


def want(s: Service, kind: str, app_key: str | None = None) -> Want:
    return next(w for w in s.wants if w.kind == kind and app_key in (None, w.app_key))


def test_a_plain_service() -> None:
    s = service()
    assert [w.kind for w in s.wants] == list(F.ORDER) and s.notes == []
    assert want(s, F.CUSTOMER_T).fields == {F.C_PHONE: "99110001", F.C_NAME: "Тест Жолооч"}
    truck = want(s, F.TRUCK_T)
    assert (truck.app_key, truck.name) == ("3", "1234ТЕС")
    assert truck.fields == {F.T_BROKEN: False, F.T_CUSTOMER: Ref(F.CUSTOMER_T, "99110001")}
    assert truck.create_only == {F.T_SOURCE: "Апп"}
    f = want(s, F.SERVICE_T).fields
    assert (f[F.S_APP_ID], f[F.S_DATE], f[F.S_VISIT], f[F.S_OIL], f[F.S_LITERS], f[F.S_KM]) == (
        7, "2026-12-25", 2, "15W-40", 30.5, 250000)
    assert f[F.S_PAYER] == "Жолооч / эзэмшигч өөрөө" and f[F.S_COMPANY] is None


@pytest.mark.parametrize(("price", "total", "paid_on", "paid"), [
    (1000, 1500, None, None), (1000, 1500, "2026-12-26", 1500), (0, 0, None, 0), (None, None, None, None),
    (0, 500, None, None)])
def test_money(price: int | None, total: int | None, paid_on: str | None, paid: int | None) -> None:
    s = service(price_mnt=price, total_mnt=total, paid_on=paid_on)
    f = want(s, F.SERVICE_T).fields
    assert (f[F.S_TOTAL], f[F.S_PAID], f[F.S_PAID_ON]) == (total, paid, paid_on)
    sale = want(s, F.SALE_T)
    assert sale.fields[F.B_WORK] == price  # without the filters
    assert sale.name == NAME and not {"Төлсөн дүн"} & {F.TABLES[F.SALE_T].fields[x].name for x in sale.fields}


def test_goods_are_linked_to_service_and_sale() -> None:
    s = service(items=[["FLT-901", 2, 45000]])
    oil, filt = [w for w in s.wants if w.kind == F.GOODS_T]
    assert (oil.app_key, oil.name) == ("7:TOS-015", f"{NAME} · TOS-015")
    assert [oil.fields[x] for x in (F.G_PRODUCT, F.G_QUANTITY, F.G_UNIT, F.G_PRICE)] == [Known("recO15"), 30.5, "л", 0]
    assert [filt.fields[x] for x in (F.G_PRODUCT, F.G_QUANTITY, F.G_UNIT, F.G_PRICE)] == [Known("recF1"), 2, "ш", 45000]
    for w in (oil, filt):
        assert (w.fields[F.G_SERVICE], w.fields[F.G_SALE]) == (Ref(F.SERVICE_T, "7"), Ref(F.SALE_T, "7"))


@pytest.mark.parametrize(("grade", "code"), [("10W-40", "TOS-013"), ("15W-40", "TOS-015"), ("20W-50", "TOS-011")])
def test_oil_products(grade: str, code: str) -> None:
    assert want(service(oil_grade=grade), F.GOODS_T).name.endswith(code)


def test_another_oil_is_listed_and_has_no_row() -> None:
    s = service(oil_grade="Бусад")
    assert F.S_OIL not in want(s, F.SERVICE_T).fields and not [w for w in s.wants if w.kind == F.GOODS_T]
    assert len(s.notes) == 1


def test_a_company_that_pays() -> None:
    who = {"payer": "company", "payer_company_id": 5, "payer_company": "Тест Тээвэр ХХК", "approved_by_name": "Тест Нярав",
           "approved_by_position": "Нярав", "approved_by_phone": "88110002"}
    s = service({5: "recK"}, **who)
    f, b = want(s, F.SERVICE_T).fields, want(s, F.SALE_T).fields
    assert (f[F.S_PAYER], f[F.S_COMPANY], f[F.S_APPROVER]) == (
        "Гэрээт компани", Known("recK"), "Тест Нярав, Нярав, 88110002")
    assert (b[F.B_BUYER], b[F.B_COMPANY]) == ("Гэрээт компани (B2B)", Known("recK"))
    lost = service({5: None}, **who)  # not in Airtable: sent without the link, and the link there is not touched
    assert F.S_COMPANY not in want(lost, F.SERVICE_T).fields and F.B_COMPANY not in want(lost, F.SALE_T).fields
    assert want(lost, F.SALE_T).fields[F.B_BUYER] == "Гэрээт компани (B2B)" and "Тест Тээвэр" in lost.notes[0]


def test_a_service_from_before_the_payer_question_says_nothing_about_it() -> None:
    s = service(payer=None)
    assert not {F.S_PAYER, F.S_APPROVER, F.S_COMPANY} & set(want(s, F.SERVICE_T).fields)
    sale = want(s, F.SALE_T)
    assert not {F.B_BUYER, F.B_COMPANY} & set(sale.fields) and sale.create_only == {F.B_BUYER: "Эцсийн хэрэглэгч"}


def test_km_and_the_truck_follow_the_newest_service() -> None:
    f = want(service(odometer_broken=True, odometer_km=None), F.SERVICE_T).fields
    assert (f[F.S_KM], f[F.S_BROKEN], f[F.S_REPLACED]) == (None, True, False)
    assert want(service(odometer_replaced=True), F.SERVICE_T).fields[F.S_REPLACED] is True
    assert want(service(is_newest=False), F.TRUCK_T).fields == {}


@pytest.mark.parametrize("phone", ["99999999", "11110000", None])
def test_no_customer_without_a_phone_that_can_be_called(phone: str | None) -> None:
    s = service(driver_phone=phone)
    assert not [w for w in s.wants if w.kind == F.CUSTOMER_T] and F.T_CUSTOMER not in want(s, F.TRUCK_T).fields
    assert want(s, F.SERVICE_T).fields[F.S_CUSTOMER] is None and len(s.notes) == (phone is not None)


def test_only_the_newest_name_of_a_phone_is_used() -> None:
    assert F.C_NAME not in want(service(newest_name=False), F.CUSTOMER_T).fields
    assert F.C_NAME not in want(service(driver_name=None), F.CUSTOMER_T).fields


def test_the_digest_changes_with_every_value() -> None:
    same, others = service().digest, [service(total_mnt=2), service(paid_on="2026-12-26"), service(liters=31.0),
                                      service(items=[["FLT-901", 1, 5]]), service(is_newest=False)]
    assert same == service().digest and len({same, *(o.digest for o in others)}) == 6


def named(*rows: tuple[int, str, str], known: dict[int, str] | None = None) -> dict[int, str]:
    return assign_names([{"id": i, "plate": p, "day": d} for i, p, d in rows], known or {})


def test_names() -> None:
    assert named((1, "А", "d1"), (2, "А", "d1"), (3, "А", "d1"), (4, "Б", "d1")) == {
        1: "А · d1", 2: "А · d1 · 2", 3: "А · d1 · 3", 4: "Б · d1"}
    # The first one was deleted or moved to another day: the second keeps its name, and a new one does not take the old.
    assert named((2, "А", "d1"), (5, "А", "d1"), known={1: "А · d1", 2: "А · d1 · 2"}) == {2: "А · d1 · 2", 5: "А · d1 · 3"}
    assert named((1, "А", "d2"), known={1: "А · d1"}) == {1: "А · d2"}
