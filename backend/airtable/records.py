"""What one service looks like in Airtable (Airtable task 4). No network and no writing here: our rows go in,
the wanted fields come out.

One service = its customer, its truck, the service itself, its sale and its goods (oil in litres, filters in
pieces). Money: «Үнэ» is the total (service + filters); «Ажлын хөлс» of the sale is the service price alone;
the oil row has price 0, because the service price includes the oil. The sale never gets a paid amount.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple

import psycopg
from psycopg.rows import dict_row

from backend.airtable import fields as F
from backend.common.input_checks import phone_problem

QUERY = """
SELECT s.id, s.vehicle_id, v.identifier_type, v.identifier, v.plate_normalized AS plate, s.service_date::text AS day,
       s.odometer_km, s.odometer_broken, s.odometer_replaced, s.oil_grade, s.liters::float AS liters,
       NULLIF(btrim(s.driver_name), '') AS driver_name, s.driver_phone, s.price_mnt, s.total_mnt, s.payment_tracked,
       (s.paid_at AT TIME ZONE 'Asia/Ulaanbaatar')::date::text AS paid_on,
       s.payer, s.payer_company_id, c.name AS payer_company,
       s.approved_by_name, s.approved_by_position, s.approved_by_phone,
       row_number() OVER (PARTITION BY s.vehicle_id ORDER BY s.service_date, s.id) AS visit_no,
       row_number() OVER (PARTITION BY s.vehicle_id ORDER BY s.service_date DESC, s.id DESC) = 1 AS is_newest,
       row_number() OVER (PARTITION BY s.driver_phone, NULLIF(btrim(s.driver_name), '') IS NULL
                          ORDER BY s.service_date DESC, s.id DESC) = 1 AS newest_name,
       COALESCE((SELECT json_agg(json_build_array(i.product_code, i.quantity, i.unit_price_mnt) ORDER BY i.product_code)
                 FROM service_items i WHERE i.service_id = s.id), '[]') AS items
FROM service_records s
JOIN vehicles v ON v.id = s.vehicle_id
LEFT JOIN companies c ON c.id = s.payer_company_id
ORDER BY s.service_date, s.id
"""


class Ref(NamedTuple):
    """A link to a record of ours; the Airtable record ID is known only after that one is written."""

    kind: str
    app_key: str


class Known(NamedTuple):
    """A link to a product or company, whose record ID we already know."""

    record_id: str


@dataclass
class Want:
    """One Airtable record as it should be. A field that is left out is never touched."""

    kind: str
    app_key: str  # our own identity: stays the same when the plate or date changes
    name: str  # the text of the key field
    fields: dict[str, Any] = field(default_factory=dict)  # None = empty
    create_only: dict[str, Any] = field(default_factory=dict)  # written only when the record is new
    stale: bool = False  # goods that are gone in the app: set to 0 if the record exists, never created


@dataclass
class Service:
    id: int
    name: str
    wants: list[Want]
    notes: list[str]  # for the list "to look at", shown only on the screen
    price: int | None
    paid: int
    liters: float

    @property
    def digest(self) -> str:
        """Changes when anything we would send changes."""
        data = [(w.kind, w.app_key, w.name, w.fields, w.create_only) for w in self.wants]
        return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def load_rows(connection: psycopg.Connection) -> list[dict[str, Any]]:
    with connection.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(QUERY).fetchall()


def assign_names(rows: Iterable[Mapping[str, Any]], known: Mapping[int, str]) -> dict[int, str]:
    """{service id: '1234ТЕС · 2026-12-25'}; a second service on that day gets ' · 2'.

    A name that was given once stays, as long as plate and date stay: if the first of two services is deleted,
    the second one must not take over its name, because that record is still in Airtable.
    """
    names, used = {}, set(known.values())
    for row in rows:
        base = f"{row['plate']} · {row['day']}"
        old = known.get(row["id"])
        if old is not None and (old == base or old.startswith(f"{base} · ")):
            names[row["id"]] = old
            continue
        name, n = base, 1
        while name in used:
            n += 1
            name = f"{base} · {n}"
        used.add(name)
        names[row["id"]] = name
    return names


def build(row: Mapping[str, Any], name: str, companies: Mapping[int, str | None], products: Mapping[str, str]) -> Service:
    """Everything Airtable should know about one service with a plate.

    ``companies`` = {our company id: its Airtable record ID, None = not found}; ``products`` = {code: record ID}.
    """
    sid, notes, wants = str(row["id"]), [], []
    phone = row["driver_phone"]
    customer: Ref | None = None
    if phone and phone_problem(phone):
        notes.append("the phone cannot be called, so no customer is linked")
    elif phone:
        customer = Ref(F.CUSTOMER_T, phone)
        fields = {F.C_PHONE: phone}
        if row["driver_name"] and row["newest_name"]:
            fields[F.C_NAME] = row["driver_name"]
        wants.append(Want(F.CUSTOMER_T, phone, phone, fields))

    truck = Ref(F.TRUCK_T, str(row["vehicle_id"]))
    fields = {}
    if row["is_newest"]:  # only the newest service decides; a truck keeps its last known customer
        fields[F.T_BROKEN] = row["odometer_broken"]
        if customer:
            fields[F.T_CUSTOMER] = customer
    wants.append(Want(F.TRUCK_T, truck.app_key, row["plate"], fields, {F.T_SOURCE: F.APP}))

    total = row["total_mnt"]
    paid = total if row["paid_on"] is not None or total == 0 else None
    by_company = row["payer"] == "company"
    company = companies.get(row["payer_company_id"]) if by_company else None
    service = Ref(F.SERVICE_T, sid)
    oil = F.OIL_PRODUCT.get(row["oil_grade"])
    fields = {
        F.S_APP_ID: row["id"], F.S_DATE: row["day"], F.S_VISIT: row["visit_no"], F.S_LITERS: row["liters"],
        F.S_KM: None if row["odometer_broken"] else row["odometer_km"],
        F.S_BROKEN: row["odometer_broken"], F.S_REPLACED: row["odometer_replaced"],
        F.S_TOTAL: total, F.S_PAID: paid, F.S_PAID_ON: row["paid_on"], F.S_TRACKED: row["payment_tracked"],
        F.S_DRIVER: row["driver_name"], F.S_PHONE: phone, F.S_TRUCK: truck, F.S_CUSTOMER: customer}
    if oil:
        fields[F.S_OIL] = row["oil_grade"]
    else:
        notes.append(f"oil {row['oil_grade']} is not in Airtable, so «Тос» and the oil row are missing")
    if row["payer"] is not None:  # None = saved before the app asked who pays: nothing is written
        fields[F.S_PAYER] = F.COMPANY_PAYS if by_company else F.DRIVER_PAYS
        fields[F.S_APPROVER] = ", ".join(
            row[f"approved_by_{x}"] for x in ("name", "position", "phone") if row[f"approved_by_{x}"]) or None
        if not by_company or company:
            fields[F.S_COMPANY] = Known(company) if company else None
    wants.append(Want(F.SERVICE_T, sid, name, fields))

    sale = Ref(F.SALE_T, sid)
    fields = {F.B_DATE: row["day"], F.B_CUSTOMER: customer, F.B_SERVICE: service, F.B_SOURCE: F.APP,
              F.B_WORK: row["price_mnt"]}
    buyer = {F.B_BUYER: F.B2B if by_company else F.END_USER}
    if row["payer"] is None:  # we do not know who pays: what Airtable says about the buyer stays
        wants.append(Want(F.SALE_T, sid, name, fields, buyer))
    else:
        if by_company and not company:
            notes.append(f"company «{row['payer_company']}» was not found exactly once in Airtable, so it is not linked")
        else:
            fields[F.B_COMPANY] = Known(company) if company else None
        wants.append(Want(F.SALE_T, sid, name, {**fields, **buyer}))

    goods = [(code, quantity, F.PIECE, price) for code, quantity, price in row["items"]]
    if oil:
        goods.insert(0, (oil, row["liters"], F.LITRE, 0))
    for code, quantity, unit, price in goods:
        wants.append(Want(F.GOODS_T, f"{sid}:{code}", f"{name} · {code}", {
            F.G_TYPE: F.SERVICE_TYPE, F.G_DATE: row["day"], F.G_PRODUCT: Known(products[code]),
            F.G_QUANTITY: quantity, F.G_UNIT: unit, F.G_SERVICE: service, F.G_SALE: sale, F.G_PRICE: price},
            stale=quantity == 0))  # a filter taken off stays in our database as a line with quantity 0
    return Service(row["id"], name, wants, notes, total, (paid or 0), row["liters"])
