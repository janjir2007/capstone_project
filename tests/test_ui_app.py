"""Screen tests for the Streamlit app (tasks 5.1–5.3c, DESIGN v2) with a FAKE backend.

The app runs in Streamlit's AppTest (no browser). The network is replaced by
httpx.MockTransport + FakeApi, a tiny in-memory imitation of the endpoints in
docs/api_contract.md. No real API, no database, invented data only (RISK-06).

Skipped when Streamlit is not installed (CI installs only requirements.txt;
install frontend/requirements.txt to run these).
"""

import json
from datetime import date, datetime, timezone
from typing import Any
from urllib.parse import unquote
from pathlib import Path

import httpx
import pytest

st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from backend.common.input_checks import (APPROVER_NEEDED, NO_CONTRACT, PAID_AMOUNT_CHANGES, PAID_NEEDS_PRICE,
                                        PHONE_NEEDED, PHONE_WRONG, PRICE_NEEDED)
from frontend import api_client, common, logic  # noqa: E402

APP = str(Path(__file__).resolve().parent.parent / "frontend" / "app.py")
TODAY = "2026-10-12"

DESTINATIONS = [
    {"id": 1, "name": "Ulaanbaatar city (local work)", "route_category": "ub_city"},
    {"id": 2, "name": "Zamyn-Uud (MN–CN border)", "route_category": "mn_china", "name_mn": "Замын-Үүд"},
    {"id": 5, "name": "Altanbulag (MN–RU border)", "route_category": "mn_russia", "name_mn": None},
    {"id": 6, "name": "Kyakhta (RU side of border)", "route_category": "mn_russia", "name_mn": ""},
    {"id": 7, "name": "Other / several / unknown", "route_category": "mixed"},
]

# Airtable task 5, made up. The codes are «Дотоод код»; T901 is the maker's «Код».
FILTERS = [{"code": "FLT-901", "maker_code": "T901", "name": "Тест фильтр А", "filter_type": "Тосны"},
           {"code": "FLT-902", "maker_code": None, "name": "Тест фильтр Б", "filter_type": None}]

GOOD_TOKEN = "v1.good.token"   # the only cookie FakeApi accepts when login_required


class FakeApi:
    """In-memory imitation of the data endpoints (only what the UI uses)."""

    def __init__(self) -> None:
        self.vehicles: list[dict] = []
        self.services: list[dict] = []
        self.posts: list[tuple[dict, bool]] = []  # (body, force)
        self.prediction: dict | None = None        # returned on every card (None = model not loaded)
        self.recognize: tuple[int, dict] = (503, {"detail": "plate recognizer not loaded"})
        self.uploads: list[bytes] = []              # raw multipart bodies sent to /plates/recognize
        self.reminders: list[dict] | None = []      # None -> 503 (model not loaded)
        self.sent: dict[int, dict] = {}             # service_id -> stored "sent" row (+ the query params sent, 9.5c)
        self.stops: list[str] = []                  # phones that asked for no more messages (9.5b)
        self.hide_sent = True                       # False = stale list (another manager's open tab)
        self.destinations: list[dict] = DESTINATIONS  # GET /destinations
        self.searches: list[str] = []               # q of every GET /vehicles/search (9.1)
        self.search_params: list[dict] = []         # all params of every GET /vehicles/search (9.1 step 2)
        # 8.5r login: False = API without UI_PASSWORD (local dev). True = only GOOD_TOKEN passes.
        self.login_required = False
        self.auth_status = 200                      # 503 -> the login check itself fails
        # 9.16b: manual payment. Seeded services (add_vehicle) have no status = saved before 9.16b;
        # services saved through POST /services get "pending" (or "paid" for price 0), like the API.
        self.payments: list[tuple[int, str]] = []   # (service_id, action) of every POST /services/{id}/payment
        self.prices: list[tuple[int, int | None]] = []  # (service_id, price) of every PUT /services/{id}/price
        self.receivables_status = 200               # != 200 -> GET /payments/receivables fails
        self.periods: list[str] = []                # period of every GET /stats/period (9.12)
        # Airtable task 3: GET /companies/with-contract ([] = no company can pay; None -> 503)
        self.contracts: list[dict] | None = []
        # Airtable task 5: GET /products/filters (None -> 503) and every PUT /services/{id}/items
        self.stock: list[dict] | None = FILTERS
        self.filters_at: str | None = datetime.now(timezone.utc).isoformat()
        self.item_puts: list[tuple[int, list[dict]]] = []
        # 9.14a-3: pace per vehicle (None = the API's "no usable pace"), readings, km checks
        self.paces: dict[int, dict] = {}
        self.readings: list[dict] = []
        self.previews: list[dict] = []              # bodies of POST .../readings/preview
        self.km_checks: list[dict] = []             # GET /km-checks/due items
        self.km_sent: dict[int, dict] = {}
        self.lookups: list[str] = []                # q of every GET /vehicles/lookup (9.16a status)
        self.flagged: list[dict] | None = []        # GET /readings/flagged (9.15a-3); None -> 404 (older API)

    # -- data ---------------------------------------------------------------
    def add_vehicle(self, identifier: str, company: str, identifier_type: str = "plate", **service) -> dict:
        vehicle = {
            "id": len(self.vehicles) + 1,
            "identifier_type": identifier_type,
            "identifier": identifier,
            "vehicle_model": service.pop("vehicle_model", None),
            "company": {"id": len(self.vehicles) + 1, "name": company},
        }
        self.vehicles.append(vehicle)
        if service:
            self._add_service(vehicle["id"], service)
        return vehicle

    def _add_service(self, vehicle_id: int, body: dict) -> dict:
        dest = next((d for d in DESTINATIONS if d["id"] == body.get("destination_id")), None)
        service = {
            "id": len(self.services) + 1,
            "vehicle_id": vehicle_id,
            "service_date": body.get("service_date", TODAY),
            "odometer_km": body.get("odometer_km"),
            # 9.5a: the API adds odometer + OIL_INTERVAL_KM (default 15000); none without odometer
            "target_km": None if body.get("odometer_km") is None else body["odometer_km"] + 15000,
            "engine_hours": body.get("engine_hours"),
            "odometer_broken": body.get("odometer_broken", False),      # Airtable task 2
            "odometer_replaced": body.get("odometer_replaced", False),
            "oil_grade": body["oil_grade"],
            "liters": body["liters"],
            "route": dest["route_category"] if dest else body.get("route"),
            "destination": dest,
            "destination_raw": body.get("destination_raw"),
            "driver_name": body.get("driver_name"),
            "driver_phone": body.get("driver_phone"),
            "oil_changer": body.get("oil_changer"),
            "photo_ref": None,
            "created_at": f"{TODAY}T10:00:00+08:00",
            "payer": body.get("payer"), "payer_company": body.get("payer_company"),  # None = before task 3
            **{k: body.get(k) for k in ("approved_by_name", "approved_by_position", "approved_by_phone")},
            # Airtable task 5: None = saved before it (add_vehicle); [] = none from us
            "filters_supplied": None if body.get("items") is None else bool(body["items"]),
            "items": self._lines(body.get("items") or []),
        }
        _add_up(service)
        self.services.append(service)
        return service

    def _lines(self, items: list[dict]) -> list[dict]:
        """The API's answer for a list of filters: with name and sum."""
        names = {f["code"]: f for f in FILTERS}
        return [{"name": names[i["code"]]["name"], "maker_code": names[i["code"]]["maker_code"], **i,
                 "line_mnt": i["quantity"] * i["unit_price_mnt"]} for i in items]

    @staticmethod
    def _key(text: str) -> str:
        return "".join(text.split()).upper()

    def card(self, vehicle: dict) -> dict:
        history = sorted(
            (_add_up(s) for s in self.services if s["vehicle_id"] == vehicle["id"]),
            key=lambda s: (s["service_date"], s["id"]),
            reverse=True,
        )
        n = len(history)
        return {
            **vehicle,
            "plate_normalized": self._key(vehicle["identifier"]) if vehicle["identifier_type"] == "plate" else None,
            "service_count": n,
            "segment": None if n == 0 else "new" if n == 1 else "returning" if n == 2 else "loyal",
            "usual_liters": history[0]["liters"] if history else None,
            "last_service": history[0] if history else None,
            "history": history,
            "prediction": {**self.prediction, "vehicle_id": vehicle["id"]} if self.prediction and n else None,
            # 9.14a: like the API, a pace object whenever the truck has a service
            "pace": self.paces.get(vehicle["id"], no_pace(history[0])) if n else None,
            "readings": sorted((r for r in self.readings if r["vehicle_id"] == vehicle["id"]),
                               key=lambda r: (r["reading_date"], r["id"]), reverse=True)[:5],
        }

    def _reading(self, vid: int, body: dict) -> tuple[int, dict]:
        """POST .../readings(/preview) the way the API answers it (simplified rules, made-up dates)."""
        last = self.card(next(v for v in self.vehicles if v["id"] == vid))["last_service"]
        day = body.get("reading_date") or TODAY
        if day <= last["service_date"]:
            return 422, {"detail": f"reading_date must be after the latest service ({last['service_date']})"}
        unit = "km" if last["odometer_km"] is not None else "hours"
        base = last["odometer_km"] if unit == "km" else last["engine_hours"]
        rate = round((body["value"] - base) / (date.fromisoformat(day) - date.fromisoformat(last["service_date"])).days, 1)
        flag = "not_higher" if body["value"] <= base else None
        pace = self.paces.get(vid, no_pace(last)) if flag else {
            "unit": unit, "rate_per_day": rate, "source": "reading", "reading_value": body["value"],
            "reading_date": day, "interval_km": 15000, "next_due_date": "2026-11-20", "reminder_on": "2026-11-15",
            "basis": "pace", "km_check_on": None}
        return 200, {"unit": unit, "value": body["value"], "reading_date": day,
                     "status": "flagged" if flag else "ok", "flag_reason": flag, "rate_per_day": rate, "pace": pace}

    # -- endpoints ----------------------------------------------------------
    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/auth/check":
            if self.auth_status != 200:
                return httpx.Response(self.auth_status, json={"detail": "service unavailable"})
            if self.login_required and request.headers.get("cookie") != f"ocp_session={GOOD_TOKEN}":
                return httpx.Response(302, headers={"location": "/auth/login"})
            return httpx.Response(200, json={"login_required": self.login_required})
        if path == "/companies/with-contract":
            return (httpx.Response(200, json=self.contracts) if self.contracts is not None
                    else httpx.Response(503, json={"detail": "service unavailable"}))
        if path == "/products/filters":
            return (httpx.Response(200, json={"updated_at": self.filters_at, "filters": self.stock})
                    if self.stock is not None else httpx.Response(503, json={"detail": "service unavailable"}))
        if path.startswith("/services/") and path.endswith("/items") and request.method == "PUT":
            return self._items(int(path.split("/")[2]), **json.loads(request.content))
        if path == "/destinations":
            return httpx.Response(200, json=self.destinations)
        if path.startswith("/vehicles/") and "/readings" in path and request.method == "POST":  # 9.14a
            vid = int(path.split("/")[2])
            status, body = self._reading(vid, json.loads(request.content))
            if status != 200 or path.endswith("/preview"):
                self.previews.append(json.loads(request.content))
                return httpx.Response(status, json=body)
            reading = {"id": len(self.readings) + 100, "vehicle_id": vid, "service_id": 1, "source": "manual",
                       "created_at": f"{TODAY}T10:00:00+08:00", **{k: body[k] for k in (
                           "unit", "value", "reading_date", "status", "flag_reason", "rate_per_day")}}
            self.readings.append(reading)
            if body["status"] == "ok":
                self.paces[vid] = body["pace"]
            return httpx.Response(201, json={"reading": reading, "pace": body["pace"]})
        if path.startswith("/readings/") and request.method == "DELETE":
            rid = int(path.split("/")[-1])
            row = next((r for r in self.readings if r["id"] == rid), None)
            if row is None:
                return httpx.Response(404, json={"detail": f"reading {rid} not found"})
            if row["source"] != "manual":
                return httpx.Response(422, json={"detail": "only readings typed in by hand (source manual) can be removed"})
            self.readings.remove(row)
            self.paces.pop(row["vehicle_id"], None)
            return httpx.Response(204)
        if path == "/readings/flagged":  # 9.15a-3
            if self.flagged is None:
                return httpx.Response(404, json={"detail": "Not Found"})
            return httpx.Response(200, json={"readings": [r for r in self.flagged if not r.get("reviewed")]})
        if path.startswith("/readings/") and path.endswith("/reviewed"):
            rid = int(path.split("/")[2])
            row = next((r for r in self.flagged or [] if r["reading_id"] == rid), None)
            if row is None:
                return httpx.Response(404, json={"detail": f"reading {rid} not found"})
            row["reviewed"] = True
            return httpx.Response(200, json={"reading_id": rid, "reviewed_at": f"{TODAY}T12:00:00+08:00"})
        if path == "/km-checks/due":
            checks = [c for c in self.km_checks if c["service_id"] not in self.km_sent and c.get("phone") not in self.stops]
            return httpx.Response(200, json={"as_of": TODAY, "contact_is_placeholder": False, "checks": checks})
        if path.startswith("/km-checks/") and path.endswith("/sent"):
            sid = int(path.split("/")[2])
            if sid in self.km_sent:
                return httpx.Response(200, json={**self.km_sent[sid], "already_sent": True})
            self.km_sent[sid] = {"id": len(self.km_sent) + 1, "service_id": sid, "vehicle_id": sid, "phone": "99110003",
                                 "message_text": "x", "channel": "manual", "check_on": "2026-10-05",
                                 "sent_at": f"{TODAY}T11:00:00+08:00"}
            return httpx.Response(201, json={**self.km_sent[sid], "already_sent": False})
        if path.startswith("/vehicles/") and path.split("/")[-1].isdigit():
            vid = int(path.split("/")[-1])
            vehicle = next((v for v in self.vehicles if v["id"] == vid), None)
            return httpx.Response(200, json=self.card(vehicle)) if vehicle else httpx.Response(404, json={"detail": "unknown"})
        if path == "/stats/segments":
            return httpx.Response(200, json={"as_of": TODAY, "total": 7, "at_risk_days": 150,
                                             "counts": {"new": 2, "returning": 3, "loyal": 1, "at_risk": 1}})
        if path == "/stats/period":  # 9.12: invented numbers per period (the API's own rules: test_api_stats_period)
            period = request.url.params.get("period", "today")
            self.periods.append(period)
            start = {"today": TODAY, "week": "2026-10-12", "month": "2026-10-01"}[period]
            n = {"today": 1, "week": 4, "month": 9}[period]
            return httpx.Response(200, json={"period": period, "date_from": start, "date_to": TODAY, "services": n,
                                             "new_vehicles": n // 2, "liters": n * 30.5, "reminders_sent": n - 1})
        if path == "/reminders/stops":
            if request.method == "POST":
                phone = json.loads(request.content)["phone"].replace(" ", "")
                created = phone not in self.stops
                if created:
                    self.stops.append(phone)
                return httpx.Response(201 if created else 200, json={"phone": phone, "created_at": f"{TODAY}T10:00:00"})
            return httpx.Response(200, json=[{"phone": p, "created_at": f"{TODAY}T10:00:00"} for p in self.stops])
        if path.startswith("/reminders/stops/") and request.method == "DELETE":
            phone = path.split("/")[-1]
            self.stops = [p for p in self.stops if p != phone]
            return httpx.Response(204)
        if path == "/reminders/due":
            if self.reminders is None:
                return httpx.Response(503, json={"detail": "service unavailable"})
            due = [r for r in self.reminders if not (self.hide_sent and r["service_id"] in self.sent)
                   and r.get("phone") not in self.stops]
            return httpx.Response(200, json={"as_of": TODAY, "contact_is_placeholder": True, "reminders": due})
        if path.startswith("/reminders/") and path.endswith("/sent"):
            sid = int(path.split("/")[2])
            if sid == 999:
                return httpx.Response(409, json={"detail": {"code": "not_latest_service", "message": "newer",
                                                            "latest_service_id": 1000}})
            if sid in self.sent:
                return httpx.Response(200, json={**self.sent[sid], "already_sent": True})
            self.sent[sid] = {"id": len(self.sent) + 1, "service_id": sid, "phone": "99110002",
                              "stage": "single", "channel": "manual", "params": dict(request.url.params),
                              "sent_at": f"{TODAY}T11:00:00+08:00"}
            return httpx.Response(201, json={**self.sent[sid], "already_sent": False})
        if path == "/vehicles/search":
            self.search_params.append(dict(request.url.params))
            return self._search(request.url.params.get("q", ""), int(request.url.params.get("limit", 200)),
                                request.url.params.get("company_id"), request.url.params.get("with_services") == "true",
                                request.url.params.get("segment"))
        if path == "/vehicles/lookup":
            return self._lookup(request.url.params["q"])
        if path == "/payments/receivables":
            return self._receivables(int(request.url.params.get("limit", 200)))
        if path.startswith("/services/") and path.endswith("/payment") and request.method == "POST":
            return self._payment(int(path.split("/")[2]), **json.loads(request.content))
        if path.startswith("/services/") and path.endswith("/price") and request.method == "PUT":
            return self._price(int(path.split("/")[2]), **json.loads(request.content))
        if path == "/plates/recognize" and request.method == "POST":
            self.uploads.append(request.read())
            status, body = self.recognize
            return httpx.Response(status, json=body)
        if path == "/services" and request.method == "POST":
            return self._post(json.loads(request.content), request.url.params.get("force") == "true")
        return httpx.Response(404, json={"detail": "not found"})

    def _search(self, q: str, limit: int, company_id: str | None = None, with_services: bool = False,
                segment: str | None = None) -> httpx.Response:
        """GET /vehicles/search: plate or company contains q, + company and segment filters (enough for
        the screen tests; the other filters are only checked as sent params). Options from every truck."""
        self.searches.append(q)
        key = self._key(q)
        rows = []
        for v in self.vehicles:
            card = self.card(v)
            if key and key not in self._key(v["identifier"]) and key not in self._key(v["company"]["name"]):
                continue
            if company_id is not None and v["company"]["id"] != int(company_id):
                continue
            if segment is not None and card["segment"] != segment:
                continue
            rows.append({k: card[k] for k in ("id", "identifier_type", "identifier", "vehicle_model", "company",
                                              "service_count", "last_service", "segment")}
                        | {"status": None, "days_left": None, "matched_on": [],
                           "services": card["history"] if with_services else None})
        options = {"companies": sorted((v["company"] for v in self.vehicles), key=lambda c: c["name"]),
                   "oil_grades": sorted({s["oil_grade"] for s in self.services})}
        return httpx.Response(200, json={"query": q, "total": len(rows), "vehicles": rows[:limit], "options": options})

    def _lookup(self, q: str) -> httpx.Response:
        self.lookups.append(q)
        digits = "".join(c for c in q if c.isdigit())
        if digits.startswith("976") and len(digits) == 11:
            digits = digits[3:]
        if len(digits) == 8 and not any(c.isalpha() for c in q):
            ids = {s["vehicle_id"] for s in self.services if s["driver_phone"] == digits}
            found = [v for v in self.vehicles if v["id"] in ids]
            return httpx.Response(200, json={
                "query": q, "match_type": "phone", "normalized": digits,
                "vehicles": [self.card(v) for v in found],
            })
        found = [v for v in self.vehicles if self._key(v["identifier"]) == self._key(q)]
        match_type = "fleet_no" if found and all(v["identifier_type"] == "fleet_no" for v in found) else "plate"
        return httpx.Response(200, json={
            "query": q, "match_type": match_type, "normalized": self._key(q),
            "vehicles": [self.card(v) for v in found],
        })

    def _post(self, body: dict, force: bool) -> httpx.Response:
        self.posts.append((body, force))
        kind = body.get("identifier_type", "plate")
        vehicle = next(
            (v for v in self.vehicles
             if v["identifier_type"] == kind and self._key(v["identifier"]) == self._key(body["identifier"])
             and (kind == "plate" or v["company"]["name"] == body.get("company_name"))),
            None,
        )
        created = vehicle is None
        if created:
            if not body.get("company_name"):
                return httpx.Response(422, json={"detail": "new vehicle: company_name is required (private owner = owner's name)"})
            vehicle = self.add_vehicle(body["identifier"], body["company_name"], kind,
                                       vehicle_model=body.get("vehicle_model"))
        elif not force and any(s["vehicle_id"] == vehicle["id"] and s["service_date"] == TODAY for s in self.services):
            existing = next(s for s in self.services if s["vehicle_id"] == vehicle["id"] and s["service_date"] == TODAY)
            return httpx.Response(409, json={"detail": {
                "code": "duplicate_service", "message": "already has a service on this date",
                "existing_service_id": existing["id"],
            }})
        by_company = next((c for c in self.contracts or [] if c["id"] == body.get("payer_company_id")), None)
        if body.get("payer") == "company" and by_company is None:
            return httpx.Response(422, json={"detail": NO_CONTRACT})
        service = self._add_service(vehicle["id"], {"payer": "driver", **body, "payer_company": by_company})
        service["price_mnt"] = body.get("price_mnt")
        price = _add_up(service)["total_mnt"]  # 9.16b: a new service is tracked
        service.update(paid_at=None, marked_unpaid_at=None, unpaid_since=None,
                       amount_due=None, payment_status="paid" if price == 0 or body.get("paid") else "pending")
        return httpx.Response(201, json={
            "service": service, "vehicle_id": vehicle["id"],
            "vehicle_created": created, "company_created": created,
        })


def _add_up(service: dict) -> dict:
    """filters_mnt and total_mnt, which the database keeps right."""
    service["filters_mnt"] = sum(i["line_mnt"] for i in service.get("items") or [])
    price = service.get("price_mnt")
    service["total_mnt"] = None if price is None else price + service["filters_mnt"]
    return service


def _service_or_error(fake: "FakeApi", sid: int, action: str | None = None) -> tuple[dict | None, httpx.Response | None]:
    service = next((s for s in fake.services if s["id"] == sid), None)
    if service is None:
        return None, httpx.Response(404, json={"detail": f"service {sid} not found"})
    if service.get("payment_status") is None:
        return None, httpx.Response(409, json={"detail": {"code": "not_tracked", "message": "saved before 9.16b"}})
    if action in ("unpaid", "undo_paid") and _add_up(service)["total_mnt"] == 0:
        return None, httpx.Response(409, json={"detail": {"code": "price_zero", "message": "price 0"}})
    return service, None


def _no_phone(service: dict, debt: bool, driver_phone: str | None) -> httpx.Response | None:
    """422 phone_needed like the API (Airtable task 3); a phone sent along is kept."""
    service["driver_phone"] = service.get("driver_phone") or driver_phone
    if debt and service.get("payer") and not service["driver_phone"]:
        return httpx.Response(422, json={"detail": {"code": "phone_needed", "message": PHONE_NEEDED}})
    return None


def _no_price(service: dict, paid: bool, price: int | None, message: str) -> httpx.Response | None:
    """422 price_needed like the API: a new service is never paid without a price."""
    if paid and price is None and service.get("payer"):
        return httpx.Response(422, json={"detail": {"code": "price_needed", "message": message}})
    return None


def _fake_payment(self: "FakeApi", sid: int, action: str, driver_phone: str | None = None) -> httpx.Response:
    """POST /services/{id}/payment (simplified rule: undo -> pending)."""
    if action not in ("paid", "unpaid", "undo_paid"):
        return httpx.Response(422, json={"detail": [{"msg": "Input should be 'paid', 'unpaid' or 'undo_paid'"}]})
    service, error = _service_or_error(self, sid, action)
    if error is not None:
        return error
    if refused := _no_phone(service, action != "paid", driver_phone):
        return refused
    if refused := _no_price(service, action == "paid", service.get("price_mnt"), PRICE_NEEDED):
        return refused
    self.payments.append((sid, action))
    if action == "paid":
        service.update(payment_status="paid", paid_at=service.get("paid_at") or f"{TODAY}T15:20:00+08:00",
                       amount_due=None, unpaid_since=None)
    elif action == "unpaid":
        service.update(payment_status="unpaid", paid_at=None, marked_unpaid_at=f"{TODAY}T11:00:00+08:00",
                       unpaid_since=f"{TODAY}T11:00:00+08:00", amount_due=service["total_mnt"])
    else:
        service.update(payment_status="pending", paid_at=None, amount_due=None, unpaid_since=None)
    return httpx.Response(200, json=service)


def _fake_price(self: "FakeApi", sid: int, price_mnt: int | None, driver_phone: str | None = None) -> httpx.Response:
    price = price_mnt
    service, error = _service_or_error(self, sid)
    if error is not None:
        return error
    was = _add_up(service)["total_mnt"]
    total = None if price is None else price + service["filters_mnt"]
    if refused := _no_phone(service, total != 0 and service["payment_status"] != "paid" or (
            was == 0 and total != 0 and not service.get("paid_at")), driver_phone):
        return refused
    if refused := _no_price(service, bool(service.get("paid_at")), price, PAID_NEEDS_PRICE):
        return refused
    self.prices.append((sid, price))
    service["price_mnt"] = price
    _add_up(service)
    if total == 0:
        service.update(payment_status="paid", amount_due=None, unpaid_since=None)
    elif service["payment_status"] == "unpaid":
        service["amount_due"] = total
    return httpx.Response(200, json=service)


def _fake_items(self: "FakeApi", sid: int, items: list[dict], driver_phone: str | None = None) -> httpx.Response:
    """PUT /services/{id}/items like the API (tests/test_filters_api.py): paid money never changes silently."""
    service = next(s for s in self.services if s["id"] == sid)
    if service.get("filters_supplied") is None:
        return httpx.Response(409, json={"detail": {"code": "no_filters", "message": "saved before task 5"}})
    was, new = _add_up(service)["total_mnt"], sum(i["quantity"] * i["unit_price_mnt"] for i in items)
    total = None if service.get("price_mnt") is None else service["price_mnt"] + new
    if service.get("paid_at") and total != was:
        return httpx.Response(422, json={"detail": {"code": "paid_amount", "message": PAID_AMOUNT_CHANGES}})
    if refused := _no_phone(service, total != 0 and not service.get("paid_at"), driver_phone):
        return refused
    self.item_puts.append((sid, items))
    service.update(items=self._lines(items), filters_supplied=bool(items))
    _add_up(service)
    if not service.get("paid_at") and service["payment_status"] != "unpaid":
        service["payment_status"] = "paid" if total == 0 else "pending"
    return httpx.Response(200, json=service)


def _fake_receivables(self: "FakeApi", limit: int) -> httpx.Response:
    """GET /payments/receivables from the services' statuses (biggest amount first)."""
    if self.receivables_status != 200:
        return httpx.Response(self.receivables_status, json={"detail": "service unavailable"})
    trucks = []
    for v in self.vehicles:
        owed = [s for s in self.services if s["vehicle_id"] == v["id"] and s.get("payment_status") == "unpaid"]
        if owed:
            trucks.append({"vehicle_id": v["id"], "identifier": v["identifier"], "company_name": v["company"]["name"],
                           "services": len(owed), "amount_mnt": sum(_add_up(s)["total_mnt"] or 0 for s in owed),
                           "services_no_price": sum(1 for s in owed if s.get("price_mnt") is None),
                           "oldest_service_date": min(s["service_date"] for s in owed),
                           "oldest_unpaid_since": min(s.get("unpaid_since") or f"{TODAY}T10:00:00+08:00" for s in owed),
                           "driver_phone": owed[-1].get("driver_phone"), "service_ids": [s["id"] for s in owed],
                           "payer_companies": sorted({s["payer_company"]["name"] for s in owed if s.get("payer_company")}),
                           "approver_name": owed[-1].get("approved_by_name"),
                           "approver_phone": owed[-1].get("approved_by_phone")})
    trucks.sort(key=lambda t: -t["amount_mnt"])
    return httpx.Response(200, json={
        "due_hours": 24, "total_mnt": sum(t["amount_mnt"] for t in trucks),
        "count": sum(t["services"] for t in trucks), "count_no_price": sum(t["services_no_price"] for t in trucks),
        "total_trucks": len(trucks), "trucks": trucks[:limit]})


FakeApi._payment = _fake_payment
FakeApi._price = _fake_price
FakeApi._items = _fake_items
FakeApi._receivables = _fake_receivables


def no_pace(last: dict) -> dict:
    """The API's pace of a truck without a usable km/day (9.14a): 75 days, km check at 34."""
    return {"unit": "km" if last.get("odometer_km") is not None else "hours", "rate_per_day": None, "source": None,
            "reading_value": None, "reading_date": None, "interval_km": None if last.get("odometer_km") is None else 15000,
            "next_due_date": None, "reminder_on": None, "basis": None, "km_check_on": None}


@pytest.fixture
def fake_api(monkeypatch):
    """Fake backend behind the UI's HTTP client; login off; fresh cache; no browser cookie."""
    fake = FakeApi()
    monkeypatch.setattr(common, "session_cookie", lambda: None)
    api_client.set_transport(httpx.MockTransport(fake.handle))
    st.cache_data.clear()
    yield fake
    api_client.set_transport(None)


HOME, RECORD, SEARCH, CARD, REMINDERS, DASHBOARD = (
    "views/home.py", "views/record.py", "views/search.py", "views/card.py", "views/reminders.py", "views/dashboard.py")

PREDICTION = {
    "method": "ridge", "fallback_reason": None, "model_version": "ridge-0000abcd",
    "based_on_service_id": 1, "last_service_date": "2026-09-01", "predicted_days": 50.0,
    "predicted_date": "2026-10-21", "today": TODAY, "days_left": 9, "status": "due_soon",
}
RECOGNIZED = {"plate_raw": "0002ТЕС", "plate_normalized": "0002ТЕС", "confidence": 0.95,
              "needs_manual": False, "reason": None, "detection": None,
              "detector": "yolo26n (onnx)", "recognizer": "char_cnn (onnx)", "ms": 80.0}


def run_app(page: str | None = None) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=10).run()
    return at.switch_page(page).run() if page else at


def on(at: AppTest, page: str) -> AppTest:
    """AppTest does not remember an in-app st.switch_page for the NEXT run
    (a browser does, via the URL): select the page again before interacting."""
    return at.switch_page(page)


def click(at: AppTest, label: str) -> AppTest:
    """Click the button with this label and rerun."""
    matches = [b for b in at.button if b.label == label]
    assert matches, f"no button {label!r}; have {[b.label for b in at.button]}"
    return matches[0].click().run()


def texts(elements) -> list[str]:
    return [e.value for e in elements]


def html_blocks(at: AppTest) -> str:
    return "\n".join(texts(at.markdown))


def step(at: AppTest) -> str:
    return at.session_state["rec_step"]


def type_plate(at: AppTest, plate: str, kind: str = "plate") -> AppTest:
    """Record start: «Гараар бичих» (or «Дугааргүй машин») -> type -> «Үйлчилгээ бүртгэх» -> form
    (a fleet number found in a company -> confirm)."""
    at = click(at, "Дугааргүй машин" if kind == "fleet_no" else "Гараар бичих")
    at.text_input(key="rec_manual").set_value(plate).run()
    return click(at, "Үйлчилгээ бүртгэх")


def to_form(at: AppTest, plate: str, kind: str = "plate", paid: str | None = "unpaid",
            filters: str | None = "none") -> AppTest:
    """The open form, with «Төлөөгүй» (Airtable task 3) and «Солиогүй / өөрийнх нь» (task 5) chosen: both must be
    answered. None = as it opens."""
    at = type_plate(at, plate, kind)
    at = click(at, "Зөв, үргэлжлүүлэх") if step(at) == "confirm" else at
    if filters:
        at = at.segmented_control(key="flt_choice_rec").set_value(filters).run()
    return choose_paid(at, paid) if paid else at


def no_filters(at: AppTest) -> AppTest:
    """«Солиогүй / өөрийнх нь», for a form that was not opened with to_form."""
    return at.segmented_control(key="flt_choice_rec").set_value("none").run()


def choose_paid(at: AppTest, paid: str) -> AppTest:
    return at.segmented_control(key="f_paid").set_value(paid).run()


def fill_new_vehicle(at: AppTest, company: str | None = None) -> AppTest:
    at.number_input(key="f_odometer_km").set_value(120000)
    if company is not None:  # the field exists only in fleet-number mode (T8)
        at.text_input(key="f_company_name").set_value(company)
    at.selectbox(key="f_model_choice").set_value("Foton Auman")
    at.number_input(key="f_liters").set_value(28.5)
    at.text_input(key="f_driver_name").set_value("Тест Б.")
    at.text_input(key="f_driver_phone").set_value("99110099")
    return at.run()


def seed_existing(fake: FakeApi) -> dict:
    return fake.add_vehicle(
        "0002 ТЕС", "Говь Тест ХХК", vehicle_model="Shacman X3000",
        service_date="2026-09-01", odometer_km=200000, oil_grade="10W-40", liters=32.0,
        destination_id=2, driver_name="Жолооч Д.", driver_phone="99110002",
    )


def upload_photo(at: AppTest, key: str) -> AppTest:
    return at.file_uploader(key=key).upload("truck.jpg", b"fake-jpeg", "image/jpeg").run()


@pytest.fixture
def phone(monkeypatch):
    """Fake plate camera (task 8.4). The browser part cannot run in AppTest, so the record
    screen's camera() / gallery_button() are replaced: shoot(at, ...) makes the NEXT run get one
    photo, exactly like the component's one-shot trigger value."""
    from frontend import native_camera
    pending: dict[str, native_camera.CapturedPhoto] = {}

    def mount(source: str):
        return lambda key, max_side=native_camera.MAX_SIDE: pending.pop(source, None)

    monkeypatch.setattr(native_camera, "camera", mount("live"))
    monkeypatch.setattr(native_camera, "gallery_button", mount("gallery"))

    def shoot(at: AppTest, data: bytes = b"fake-jpeg", name: str = "photo.jpg", type_: str = "image/jpeg",
              source: str = "live", error: str | None = None) -> AppTest:
        """error="..." -> the browser could not read the photo (fail() in the component, 8.4b)."""
        pending[source] = (native_camera.PhotoFailed(error, source) if error else
                           native_camera.CapturedPhoto(data, name, type_, 1920, 2560, None, False, source, 1920, 2560))
        return at.run()

    return shoot


def tiny_jpeg() -> bytes:
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 20), (200, 200, 200)).save(buf, format="JPEG")
    return buf.getvalue()


# --- login (D-061) + home ------------------------------------------------------------

def test_no_password_env_opens_home(fake_api) -> None:
    at = run_app()
    assert not at.exception
    assert texts(at.title) == ["Сайн байна уу"]
    labels = {b.label for b in at.button}
    assert {"Үйлчилгээ бүртгэх", "Сануулга"} <= labels
    assert "Хайх" not in labels                     # 9.16a: «Хайх» is on the plate screen now
    assert "Гео-Эксперт" in html_blocks(at)


def login_on(fake_api, monkeypatch, cookie: str | None) -> None:
    """The API has a password; the browser sends this cookie (None = no cookie)."""
    fake_api.login_required = True
    monkeypatch.setattr(common, "session_cookie", lambda: cookie)


@pytest.mark.parametrize("cookie", [None, "v1.bad.token"])
def test_without_valid_cookie_only_login_link(fake_api, monkeypatch, cookie) -> None:
    """8.5r: the password form is the API's page now; Streamlit shows only a link to it."""
    login_on(fake_api, monkeypatch, cookie)
    at = run_app()
    assert not at.exception
    assert texts(at.title) == ["Нэвтрэх"]
    assert 'href="/auth/login" target="_self"' in html_blocks(at)
    assert not at.text_input and not at.button


def test_valid_cookie_opens_home_with_logout_link(fake_api, monkeypatch) -> None:
    login_on(fake_api, monkeypatch, GOOD_TOKEN)
    at = run_app()
    assert texts(at.title) == ["Сайн байна уу"]
    assert 'href="/auth/logout" target="_self">Гарах</a>' in html_blocks(at)


def test_login_off_has_no_logout_link(fake_api) -> None:
    assert "/auth/logout" not in html_blocks(run_app())


def test_login_check_failing_opens_nothing(fake_api) -> None:
    """Fail closed: the API down is never "logged in"."""
    fake_api.auth_status = 503
    at = run_app()
    assert not at.exception
    assert texts(at.title) == ["Нэвтрэх"] and at.error
    with pytest.raises(ValueError, match="Could not find a navigation page"):
        at.switch_page(HOME)


ALL_VIEWS = [HOME, RECORD, SEARCH, CARD, REMINDERS, DASHBOARD]


@pytest.mark.parametrize("view", ALL_VIEWS)
def test_logged_out_cannot_open_any_view(fake_api, monkeypatch, view) -> None:
    """Login-bypass guard: with login on and no valid cookie, no screen is a
    navigation page at all, so a direct URL only gets the login screen."""
    login_on(fake_api, monkeypatch, None)
    at = run_app()
    with pytest.raises(ValueError, match="Could not find a navigation page"):
        at.switch_page(view)
    assert texts(at.title) == ["Нэвтрэх"]


@pytest.mark.parametrize("view", ALL_VIEWS)
def test_logged_in_can_open_every_view(fake_api, view) -> None:
    """Counter-check for the test above: the same views ARE pages once allowed."""
    at = run_app(view)
    assert not at.exception
    assert texts(at.title) and texts(at.title) != ["Нэвтрэх"]


def test_home_buttons_open_screens(fake_api) -> None:
    at = click(run_app(), "Үйлчилгээ бүртгэх")
    assert texts(at.title) == ["Үйлчилгээ бүртгэх"] and step(at) == "capture"


@pytest.mark.parametrize("view", [SEARCH, DASHBOARD])
def test_back_button_goes_home(fake_api, view) -> None:
    """8.1: the manager screen's back arrow also goes home (was «Сануулга»)."""
    at = click(run_app(view), "Буцах")
    assert texts(at.title) == ["Сайн байна уу"]


# --- record flow (5.2 / DESIGN v2) ------------------------------------------------------

def test_new_vehicle_full_flow(fake_api) -> None:
    at = type_plate(run_app(RECORD), "0001 ТЕС")
    assert step(at) == "form"                                    # T9: no separate confirm step for a plate
    assert texts(at.title) == ["Үйлчилгээ бүртгэх"]
    assert '<div class="vh-id">0001ТЕС</div>' in html_blocks(at)
    assert "Шинэ машин" in html_blocks(at)
    at = click(choose_paid(no_filters(fill_new_vehicle(at)), "unpaid"), "Хадгалах")
    assert not at.exception, at.exception
    body, force = fake_api.posts[-1]
    assert force is False
    assert body == {
        "identifier_type": "plate", "identifier": "0001ТЕС", "oil_grade": "15W-40", "liters": 28.5,
        "company_name": "Тодорхойгүй", "vehicle_model": "Foton Auman", "odometer_km": 120000,
        "driver_name": "Тест Б.", "driver_phone": "99110099", "items": [],
    }  # 9.5a: no destination / route
    assert step(at) == "success"
    assert "Хадгалагдлаа" in html_blocks(at)
    assert {"Дараагийн машин", "Машины карт үзэх"} <= {b.label for b in at.button}

    at = click(at, "Дараагийн машин")
    assert step(at) == "capture"
    assert not any(w.label == "Тос солигч" for w in at.text_input)  # field removed (T6)


def test_existing_vehicle_confirm_chip_and_prefill(fake_api) -> None:
    seed_existing(fake_api)
    at = type_plate(run_app(RECORD), "0002тес")
    assert step(at) == "form" and texts(at.title) == ["Үйлчилгээ бүртгэх"]  # typed -> full form (mockup p3)
    assert "Бүртгэлтэй · 1 удаа ирсэн" in html_blocks(at)
    state = at.session_state
    assert (state["f_oil_choice"], state["f_liters"], state["f_driver_phone"]) == ("10W-40", 32.0, "99110002")
    assert state["f_odometer_km"] is None and "f_destination_id" not in state  # fresh; 9.5a: no destination
    assert not at.pills  # 9.5a: no destination pills
    assert texts(at.subheader) == ["Энэ удаа", "Жолооч"]
    assert "Өмнөх үйлчилгээнээс бөглөгдсөн" in html_blocks(at)
    assert "Өмнөх: 200 000 км" in html_blocks(at)
    assert {"Засах", "Хадгалах"} <= {b.label for b in at.button}


def test_new_vehicle_defaults_and_hidden_fields(fake_api) -> None:
    at = to_form(run_app(RECORD), "0001 ТЕС")
    assert at.session_state["f_oil_choice"] == "15W-40"                # default oil grade
    assert at.segmented_control(key="f_oil_choice").options == ["15W-40", "10W-40", "20W-50", "Бусад"]
    assert "Компани / эзэмшигч" not in [w.label for w in at.text_input]  # plate: no company field (T8)
    assert "Volvo FH" in at.selectbox(key="f_model_choice").options


def test_new_fleet_vehicle_asks_company_and_sends_it(fake_api) -> None:
    """T8: «Дугааргүй машин» mode keeps the company field (fleet numbers are unique per company)."""
    at = to_form(run_app(RECORD), "HT-99", kind="fleet_no")
    assert "Компани / эзэмшигч" in [w.label for w in at.text_input]
    at.number_input(key="f_engine_hours").set_value(500.0)
    at = click(fill_new_vehicle(at, company="Уурхай В ХХК"), "Хадгалах")
    body, _ = fake_api.posts[-1]
    assert (body["identifier_type"], body["company_name"]) == ("fleet_no", "Уурхай В ХХК")


def test_new_fleet_vehicle_without_company_is_blocked(fake_api) -> None:
    at = to_form(run_app(RECORD), "HT-99", kind="fleet_no")
    at = click(fill_new_vehicle(at, company=""), "Хадгалах")
    assert "Компанийн нэр (эсвэл эзэмшигч) оруулна уу." in texts(at.error)
    assert fake_api.posts == []


def test_existing_vehicle_hides_company_and_model(fake_api) -> None:
    seed_existing(fake_api)
    at = to_form(run_app(RECORD), "0002 ТЕС")
    labels = [w.label for w in at.text_input]
    assert "Компани / эзэмшигч" not in labels and not at.selectbox
    at.number_input(key="f_odometer_km").set_value(215000).run()
    at = click(at, "Хадгалах")
    body, _ = fake_api.posts[-1]
    assert "company_name" not in body and "vehicle_model" not in body and body["oil_grade"] == "10W-40"


def test_other_oil_grade_and_other_model_saved_as_typed(fake_api) -> None:
    at = to_form(run_app(RECORD), "0001 ТЕС")
    at.number_input(key="f_odometer_km").set_value(1000)
    at.number_input(key="f_liters").set_value(30.0)
    at.segmented_control(key="f_oil_choice").set_value("Бусад")
    at.selectbox(key="f_model_choice").set_value("Бусад").run()
    at.text_input(key="f_oil_other").set_value("5W-30")
    at.text_input(key="f_model_other").set_value("Sitrak C7H").run()
    at.text_input(key="f_driver_phone").set_value("99110099").run()
    at = click(at, "Хадгалах")
    body, _ = fake_api.posts[-1]
    assert (body["oil_grade"], body["vehicle_model"]) == ("5W-30", "Sitrak C7H")


def test_existing_fleet_truck_sends_its_company(fake_api) -> None:
    """Company is hidden for existing trucks, but a fleet number still needs it (D-042)."""
    fake_api.add_vehicle("HT-12", "Уурхай А ХХК", "fleet_no", oil_grade="15W-40", liters=40.0, engine_hours=1000.0,
                         driver_phone="99110002")
    at = to_form(run_app(RECORD), "HT-12", kind="fleet_no")
    at.number_input(key="f_engine_hours").set_value(1100.0).run()
    at = click(at, "Хадгалах")
    body, _ = fake_api.posts[-1]
    assert body["company_name"] == "Уурхай А ХХК" and body["identifier_type"] == "fleet_no"


def test_photo_preview_on_result_and_form(fake_api, phone) -> None:
    seed_existing(fake_api)
    fake_api.recognize = (200, RECOGNIZED)
    at = phone(run_app(RECORD), tiny_jpeg())
    assert step(at) == "result" and '<div class="rec-photo"><img' in html_blocks(at)  # 8.4 result screen
    at = click(at, "Үйлчилгээ бүртгэх")
    assert step(at) == "form" and texts(at.title) == ["Машин танигдлаа"]
    assert 'src="data:image/jpeg;base64,' in html_blocks(at)        # plate strip from the photo (T9)
    assert "Автоматаар уншсан" in html_blocks(at)
    assert len(fake_api.uploads) == 1                               # sent once, to /plates/recognize only
    at = click(at, "Буцах")                                        # leave; photo stays session-only


def test_unreadable_photo_shows_text_not_crash(fake_api, phone) -> None:
    fake_api.recognize = (200, RECOGNIZED)
    at = phone(run_app(RECORD), b"not-decodable", "IMG_0002.HEIC", "", source="gallery")
    assert not at.exception
    assert "урьдчилж харах боломжгүй" in html_blocks(at)


def test_wrong_plate_goes_back_to_edit(fake_api) -> None:
    at = click(type_plate(run_app(RECORD), "0001 ТЕС"), "Засах")
    assert step(at) == "result"
    assert at.text_input(key="rec_manual").value == "0001ТЕС"


def test_empty_form_shows_mongolian_errors_and_sends_nothing(fake_api) -> None:
    at = click(to_form(run_app(RECORD), "0001 ТЕС"), "Хадгалах")
    assert texts(at.error)                                                 # Mongolian messages
    assert "Компанийн нэр (эсвэл эзэмшигч) оруулна уу." not in texts(at.error)  # plate: company automatic (T8)
    assert fake_api.posts == []


def test_lower_odometer_saved_only_as_a_replaced_meter(fake_api) -> None:
    """Airtable task 1: a km not higher than the last one -> note under the field, and «Хадгалах»
    asks; «Тоолуур солисон» saves it with odometer_replaced."""
    seed_existing(fake_api)  # last odometer 200 000 km
    at = to_form(run_app(RECORD), "0002 ТЕС")
    at.number_input(key="f_odometer_km").set_value(20000).run()  # a digit missing
    assert "Өмнөх км 200 000 байсан" in html_blocks(at)
    at = click(at, "Хадгалах")
    assert any("Өмнөх км 200 000 байсан" in t for t in texts(at.warning))
    assert fake_api.posts == []                                    # nothing sent yet
    at = click(at, "Тоолуур солисон")
    body, force = fake_api.posts[-1]
    assert step(at) == "success" and (body["odometer_km"], body["odometer_replaced"]) == (20000, True)
    assert force is False                                          # not a duplicate override


def test_odometer_fix_and_save(fake_api) -> None:
    """«Гүйлтээ засах» closes the question; a corrected (higher) odometer saves with no question."""
    seed_existing(fake_api)
    at = to_form(run_app(RECORD), "0002 ТЕС")
    at.number_input(key="f_odometer_km").set_value(200000).run()   # equal is not higher
    at = click(click(at, "Хадгалах"), "Гүйлтээ засах")
    assert not texts(at.warning) and fake_api.posts == []
    at.number_input(key="f_odometer_km").set_value(201500).run()
    assert "их байх ёстой" not in html_blocks(at)
    at = click(at, "Хадгалах")
    assert step(at) == "success" and fake_api.posts[-1][0]["odometer_km"] == 201500
    assert "odometer_replaced" not in fake_api.posts[-1][0]


def test_impossible_odometer_has_no_way_past(fake_api) -> None:
    seed_existing(fake_api)
    at = to_form(run_app(RECORD), "0002 ТЕС")
    at.number_input(key="f_odometer_km").set_value(1111111).run()
    assert "бодит биш" in html_blocks(at)                          # at once, under the field
    at = click(at, "Хадгалах")
    assert any("бодит биш" in t for t in texts(at.error)) and fake_api.posts == []
    assert "Тоолуур солисон" not in [b.label for b in at.button]


def test_replaced_meter_answer_counts_for_that_km_only(fake_api) -> None:
    """Confirmed for 20 000 km, stopped by the price question, then the km is edited: asked again."""
    seed_existing(fake_api)
    at = to_form(run_app(RECORD), "0002 ТЕС")
    at.number_input(key="f_odometer_km").set_value(20000).run()
    at.text_input(key="f_price_mnt").set_value("85000").run()
    at = click(click(at, "Хадгалах"), "Тоолуур солисон")
    assert any("Үнэ 85 000₮ зөв үү?" in t for t in texts(at.warning))
    at = click(at, "Үнэ засах")
    at.number_input(key="f_odometer_km").set_value(3000).run()
    at = click(at, "Хадгалах")
    assert any("Өмнөх км" in t for t in texts(at.warning)) and fake_api.posts == []


def test_km_edited_while_the_question_is_open(fake_api) -> None:
    """The question belongs to the old km: it disappears, and «Хадгалах» checks the new one."""
    seed_existing(fake_api)
    at = to_form(run_app(RECORD), "0002 ТЕС")
    at.number_input(key="f_odometer_km").set_value(20000).run()
    at = click(at, "Хадгалах")
    at.number_input(key="f_odometer_km").set_value(210000).run()
    assert not texts(at.warning)
    at = click(at, "Хадгалах")
    assert step(at) == "success" and "odometer_replaced" not in fake_api.posts[-1][0]


def test_lower_km_and_low_price_both_asked_then_one_post(fake_api) -> None:
    seed_existing(fake_api)
    at = to_form(run_app(RECORD), "0002 ТЕС")
    at.number_input(key="f_odometer_km").set_value(20000).run()
    at.text_input(key="f_price_mnt").set_value("85000").run()
    at = click(click(click(at, "Хадгалах"), "Тоолуур солисон"), "Тийм, 85 000₮")
    assert step(at) == "success" and len(fake_api.posts) == 1
    body = fake_api.posts[0][0]
    assert (body["odometer_km"], body["odometer_replaced"], body["price_mnt"]) == (20000, True, 85_000)


def test_no_odometer_warning_for_new_or_mine_truck(fake_api) -> None:
    """Nothing to compare: a new truck, or a mine truck with engine hours only."""
    fake_api.add_vehicle("HT-12", "Уурхай А ХХК", "fleet_no", service_date="2026-09-01", oil_grade="15W-40",
                         liters=40.0, engine_hours=1000.0, driver_phone="99110002")
    at = to_form(run_app(RECORD), "HT-12", kind="fleet_no")
    at.number_input(key="f_engine_hours").set_value(1100.0)
    at.number_input(key="f_odometer_km").set_value(5).run()
    at = click(at, "Хадгалах")
    assert step(at) == "success"


SECOND_SERVICE = "Тийм, хоёр дахь үйлчилгээ"


def test_duplicate_then_force_save(fake_api) -> None:
    vehicle = seed_existing(fake_api)
    fake_api._add_service(vehicle["id"], {"oil_grade": "10W-40", "liters": 32.0, "odometer_km": 210000,
                                           "driver_phone": "99110002"})
    at = to_form(run_app(RECORD), "0002 ТЕС")
    at.number_input(key="f_odometer_km").set_value(210050).run()
    at = click(at, "Хадгалах")
    assert any("өнөөдөр аль хэдийн бүртгэсэн" in t and "Энэ хоёр дахь үйлчилгээ юу?" in t for t in texts(at.warning))
    count = len(fake_api.services)
    assert count == 2                                              # nothing saved before the answer
    at = click(at, SECOND_SERVICE)
    assert fake_api.posts[-1][1] is True
    assert len(fake_api.services) == count + 1
    assert step(at) == "success"


def test_form_edited_while_second_service_is_asked(fake_api) -> None:
    """What is saved is the form as it is now, checked again (not the values from before the question)."""
    vehicle = seed_existing(fake_api)
    fake_api._add_service(vehicle["id"], {"oil_grade": "10W-40", "liters": 32.0, "odometer_km": 210000,
                                           "driver_phone": "99110002"})
    at = to_form(run_app(RECORD), "0002 ТЕС")
    at.number_input(key="f_odometer_km").set_value(210050).run()
    at = click(at, "Хадгалах")
    at.number_input(key="f_odometer_km").set_value(210060).run()
    at.text_input(key="f_price_mnt").set_value("85000").run()
    at = click(at, SECOND_SERVICE)
    assert any("85 000₮" in t for t in texts(at.warning)) and len(fake_api.services) == 2
    at = click(at, "Тийм, 85 000₮")                                         # the price; then the second service again
    assert len(fake_api.services) == 2
    at = click(at, SECOND_SERVICE)
    body = fake_api.posts[-1][0]
    assert step(at) == "success" and (body["odometer_km"], body["price_mnt"]) == (210060, 85_000)


def test_duplicate_cancel(fake_api) -> None:
    vehicle = seed_existing(fake_api)
    fake_api._add_service(vehicle["id"], {"oil_grade": "10W-40", "liters": 32.0, "odometer_km": 210000,
                                           "driver_phone": "99110002"})
    at = to_form(run_app(RECORD), "0002 ТЕС")
    at.number_input(key="f_odometer_km").set_value(210050).run()
    at = click(click(at, "Хадгалах"), "Болих")
    assert "Хадгалах" in [b.label for b in at.button]
    assert len(fake_api.posts) == 1


def test_fleet_number_in_two_companies(fake_api) -> None:
    fake_api.add_vehicle("HT-12", "Уурхай А ХХК", "fleet_no", oil_grade="15W-40", liters=40.0, engine_hours=1000.0)
    fake_api.add_vehicle("HT-12", "Уурхай Б ХХК", "fleet_no", oil_grade="10W-30", liters=45.0, engine_hours=2000.0)
    at = type_plate(run_app(RECORD), "ht-12", kind="fleet_no")
    at.radio(key="rec_choice").set_value(1).run()
    at = click(at, "Зөв, үргэлжлүүлэх")
    assert at.session_state["f_company_name"] == "Уурхай Б ХХК"
    # 10W-30 is not one of the 3 tap options -> «Бусад» + the old value as text
    assert (at.session_state["f_oil_choice"], at.session_state["f_oil_other"]) == ("Бусад", "10W-30")
    assert at.number_input(key="f_engine_hours")  # mine trucks: engine hours shown


def test_api_down_shows_message(fake_api) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/check":   # cached login check passed; data calls then fail
            return httpx.Response(200, json={"login_required": False})
        raise httpx.ConnectError("refused", request=request)

    api_client.set_transport(httpx.MockTransport(down))
    at = type_plate(run_app(RECORD), "0001 ТЕС")
    assert not at.exception
    assert any("холбогдож" in t for t in texts(at.error))
    assert step(at) == "result"
    assert "Бүртгэл шалгаж чадсангүй" in html_blocks(at)          # 9.16a: status, no crash


# --- photo -> recognize ------------------------------------------------------------------

def test_photo_recognized_existing_truck(fake_api, phone) -> None:
    """Photo -> 8.4 result (9.16a: «Бүртгэлтэй машин», plate pre-filled) -> «Үйлчилгээ бүртгэх» -> T9 «Машин танигдлаа»:
    truck line, previous visit + target km (9.5a, instead of the arrival block), oil/driver rows."""
    seed_existing(fake_api)
    fake_api.prediction = PREDICTION
    fake_api.recognize = (200, {**RECOGNIZED, "detection": {"box": [1, 1, 30, 10], "confidence": 0.9}})
    at = phone(run_app(RECORD), tiny_jpeg())
    assert not at.exception
    assert b'name="file"' in fake_api.uploads[0]
    assert step(at) == "result" and texts(at.title) == ["Үйлчилгээ бүртгэх"]
    assert "Бүртгэлтэй машин" in html_blocks(at) and "таньлаа" not in html_blocks(at)  # 9.16a status
    assert at.text_input(key="rec_manual").value == "0002ТЕС"
    assert len(fake_api.uploads) == 1 and "rec_checked" not in at.session_state  # status only, form not opened
    at = click(at, "Үйлчилгээ бүртгэх")
    assert step(at) == "form" and texts(at.title) == ["Машин танигдлаа"]
    page = html_blocks(at)
    assert "Шинэ · 1 удаа · Говь Тест ХХК" in page
    assert "Цагтаа ирсэн" not in page and "Таамаглаж байсан огноо" not in page  # 9.5a: no predicted date
    assert "09-01 · 200 000 км · Замын-Үүд" in page                 # «Өмнөх удаа» (old record keeps its place)
    assert "Дараагийн солилт" in page and "215 000 км" in page     # 9.5a: 200 000 + 15 000
    assert "10W-40 · 32 л" in page and "Жолооч Д. · 9911 0002" in page
    assert at.expander[0].label == "Тос, жолооч өөрчлөх"
    assert not at.pills                                            # 9.5a: no destination question
    at.number_input(key="f_odometer_km").set_value(215000)
    at = click(choose_paid(no_filters(at), "unpaid"), "Хадгалах")
    assert step(at) == "success" and "destination_id" not in fake_api.posts[-1][0]
    assert "company_name" not in fake_api.posts[-1][0]             # existing plate: no company (T8)


def test_recognized_wrong_goes_back_to_edit(fake_api, phone) -> None:
    seed_existing(fake_api)
    fake_api.recognize = (200, RECOGNIZED)
    at = click(click(phone(run_app(RECORD)), "Үйлчилгээ бүртгэх"), "Буруу")
    assert step(at) == "result" and at.text_input(key="rec_manual").value == "0002ТЕС"
    assert "таньлаа" not in html_blocks(at)  # no green banner once he said it is wrong


def test_photo_needs_manual_shows_orange_and_empty_field(fake_api, phone) -> None:
    """8.4: not read -> orange message + EMPTY field (a partial read is not pre-filled)."""
    fake_api.recognize = (200, {**RECOGNIZED, "plate_normalized": None, "plate_raw": "0002ТЕ",
                                "needs_manual": True, "reason": "invalid_format"})
    at = phone(run_app(RECORD))
    assert step(at) == "result"
    assert at.text_input(key="rec_manual").value == ""
    page = html_blocks(at)
    assert "Дугаарыг уншиж чадсангүй — гараар оруулна уу" in page and "4 тоо + 3 үсэг" in page
    assert {"Үйлчилгээ бүртгэх", "Дахин зураг авах"} <= {b.label for b in at.button}


def test_edited_plate_opens_normal_form(fake_api, phone) -> None:
    """A read plate the oil changer corrected is no longer «Машин танигдлаа» (not auto-read)."""
    seed_existing(fake_api)
    fake_api.add_vehicle("0003 ТЕС", "Тест ХХК", oil_grade="15W-40", liters=30.0)
    fake_api.recognize = (200, RECOGNIZED)
    at = phone(run_app(RECORD))
    at.text_input(key="rec_manual").set_value("0003 ТЕС").run()
    at = click(at, "Үйлчилгээ бүртгэх")
    assert step(at) == "form" and texts(at.title) == ["Үйлчилгээ бүртгэх"]
    assert at.session_state["rec_checked"]["identifier"] == "0003ТЕС"


def test_retake_returns_to_camera_and_forgets_photo(fake_api, phone) -> None:
    fake_api.recognize = (200, RECOGNIZED)
    at = click(phone(run_app(RECORD), tiny_jpeg()), "Дахин зураг авах")
    assert step(at) == "capture"
    assert "rec_photo" not in at.session_state and "rec_read" not in at.session_state


def test_start_screen_mockup(fake_api, monkeypatch) -> None:
    """8.4 start: live camera component (not st.camera_input / st.file_uploader), «Гараар бичих»,
    «Дугааргүй машин», no «Гарах» here (it stays on home)."""
    login_on(fake_api, monkeypatch, GOOD_TOKEN)
    at = run_app()
    assert ">Гарах</a>" in html_blocks(at)                                # home keeps it
    at = on(click(at, "Үйлчилгээ бүртгэх"), RECORD).run()
    assert not at.exception and step(at) == "capture"
    labels = [b.label for b in at.button]
    assert {"Гараар бичих", "Дугааргүй машин"} <= set(labels) and ">Гарах</a>" not in html_blocks(at)
    assert not at.get("camera_input") and not at.get("file_uploader")
    assert "Зураг хадгалагдахгүй." in html_blocks(at)


def test_fleet_number_from_start(fake_api) -> None:
    at = click(run_app(RECORD), "Дугааргүй машин")
    assert step(at) == "result" and at.text_input(key="rec_manual").label == "Парк дугаар"
    assert "4 тоо + 3 үсэг" not in html_blocks(at)


def test_photo_size_line_only_with_diag(fake_api, phone) -> None:
    """?diag=1 on ANY page (e.g. home, where login lands) is remembered for the session and the
    record result shows what reached Python (8.4 phone check); hidden otherwise."""
    fake_api.recognize = (200, RECOGNIZED)
    at = phone(run_app(RECORD))
    assert "Зураг: 1920×2560" not in html_blocks(at)
    at = run_app()
    at.query_params["diag"] = "1"
    at = on(click(at.run(), "Үйлчилгээ бүртгэх"), RECORD).run()
    at.query_params.clear()                                   # page switch drops the URL param
    at = phone(at)
    assert "Зураг: 1920×2560 (камер 1920×2560, live, 0 KB)" in html_blocks(at)


def test_iphone_heic_upload_is_sent(fake_api, phone) -> None:
    """RISK-17: a gallery photo the browser could not decode (upper-case .HEIC, no type) is
    sent unchanged to the API as image/heic in the "file" field."""
    seed_existing(fake_api)
    fake_api.recognize = (200, RECOGNIZED)
    at = phone(run_app(RECORD), b"fake-heic", "IMG_0001.HEIC", "", source="gallery")
    assert not at.exception
    body = fake_api.uploads[0]
    assert b'name="file"; filename="IMG_0001.HEIC"' in body
    assert b"Content-Type: image/heic" in body
    at = click(at, "Үйлчилгээ бүртгэх")
    assert step(at) == "form"
    assert "Автоматаар уншсан" in html_blocks(at)                   # strip without the undecodable photo


@pytest.mark.parametrize("kind", ["heic", "jpeg"])
def test_real_format_gallery_photo_sent_unchanged(fake_api, phone, kind) -> None:
    """8.4b: a genuine HEIC (browser could not decode it) and a JPEG from «Галерей» reach the API
    byte for byte with the right content type, and the result screen opens."""
    pillow_heif = pytest.importorskip("pillow_heif")
    import io
    from PIL import Image
    pillow_heif.register_heif_opener()
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (90, 110, 130)).save(buf, format="HEIF" if kind == "heic" else "JPEG")
    name, ctype = ("IMG_0001.HEIC", "") if kind == "heic" else ("photo.jpg", "image/jpeg")
    fake_api.recognize = (200, RECOGNIZED)
    at = phone(run_app(RECORD), buf.getvalue(), name, ctype, source="gallery")
    assert not at.exception and step(at) == "result"
    body = fake_api.uploads[0]
    assert buf.getvalue() in body
    assert (b"Content-Type: image/heic" if kind == "heic" else b"Content-Type: image/jpeg") in body


def test_browser_read_failure_opens_result_with_diag_error(fake_api, phone) -> None:
    """8.4b: the browser could not read the photo -> result screen (orange, empty field, type the
    plate), nothing sent to the API; the real JS error shows only with ?diag=1."""
    error = "NotReadableError: The requested file could not be read"
    at = phone(run_app(RECORD), error=error, source="gallery")
    assert step(at) == "result" and at.text_input(key="rec_manual").value == ""
    page = html_blocks(at)
    assert "Дугаарыг уншиж чадсангүй — гараар оруулна уу" in page and error not in page
    assert fake_api.uploads == []
    at = run_app()
    at.query_params["diag"] = "1"
    at = on(click(at.run(), "Үйлчилгээ бүртгэх"), RECORD).run()
    at.query_params.clear()
    at = phone(at, error=error, source="gallery")
    assert f"Алдаа: {error} (gallery)" in html_blocks(at)
    at = phone(click(at, "Дахин зураг авах"), tiny_jpeg())       # a good photo next: error line gone
    assert "Алдаа:" not in html_blocks(at)


def test_recognizer_down_falls_back_to_manual(fake_api, phone) -> None:
    at = phone(run_app(RECORD))  # default fake answer: 503
    assert not at.exception
    assert step(at) == "result" and at.text_input(key="rec_manual").value == ""
    assert "Дугаарыг уншиж чадсангүй — гараар оруулна уу" in html_blocks(at)


# --- plate screen status + «Үйлчилгээ бүртгэх» / «Хайх» (9.16a) ---------------------------

def manual(at: AppTest, value: str) -> AppTest:
    """«Гараар бичих» -> type value (no button pressed: the field commits by itself, live)."""
    at = click(at, "Гараар бичих")
    at.text_input(key="rec_manual").set_value(value)
    return at.run()


def test_plate_screen_known_new_and_edited(fake_api) -> None:
    """Known plate -> «Бүртгэлтэй машин»; editing the field to an unknown plate -> «Шинэ машин»;
    both buttons there, «Үргэлжлүүлэх» and the old green line gone; one lookup per new value."""
    seed_existing(fake_api)
    at = manual(run_app(RECORD), "0002 ТЕС")
    page = html_blocks(at)
    assert '<div class="rec-banner known">' in page and "Бүртгэлтэй машин" in page and "Шинэ машин" not in page
    labels = [b.label for b in at.button]
    assert {"Үйлчилгээ бүртгэх", "Хайх", "Дахин зураг авах"} <= set(labels) and "Үргэлжлүүлэх" not in labels
    assert not at.button(key="btn_continue").disabled
    at.text_input(key="rec_manual").set_value("0404 ТЕС").run()
    assert "Шинэ машин" in html_blocks(at) and "Бүртгэлтэй машин" not in html_blocks(at)
    assert fake_api.lookups == ["0002 ТЕС", "0404 ТЕС"]
    at.run()                                                         # a redraw with the same value
    assert fake_api.lookups == ["0002 ТЕС", "0404 ТЕС"]              # ... does not ask the API again
    at = click(at, "Үйлчилгээ бүртгэх")
    assert step(at) == "form" and at.session_state["rec_checked"]["identifier"] == "0404ТЕС"


def test_photo_unknown_plate_is_new(fake_api, phone) -> None:
    fake_api.recognize = (200, RECOGNIZED)                           # read, but not in the database
    at = phone(run_app(RECORD), tiny_jpeg())
    assert step(at) == "result" and "Шинэ машин" in html_blocks(at)


def test_find_known_plate_opens_card(fake_api, phone) -> None:
    seed_existing(fake_api)
    fake_api.recognize = (200, RECOGNIZED)
    at = click(phone(run_app(RECORD), tiny_jpeg()), "Хайх")
    assert texts(at.title) == ["Машины карт"] and "0002 ТЕС" in html_blocks(at)


def test_find_with_empty_field_stays(fake_api) -> None:
    at = click(click(run_app(RECORD), "Гараар бичих"), "Хайх")
    assert step(at) == "result" and "Дугаар эсвэл утсаа оруулна уу." in texts(at.error)


def test_phone_in_plate_field_finds_trucks_and_cannot_record(fake_api) -> None:
    """An 8-digit phone: status names it, «Үйлчилгээ бүртгэх» is disabled, «Хайх» shows the
    driver's trucks (one -> the card, several -> the list)."""
    seed_existing(fake_api)                                          # driver phone 99110002
    at = manual(run_app(RECORD), "9911 0002")
    assert "Утасны дугаар · 1 машин" in html_blocks(at)
    assert at.button(key="btn_continue").disabled
    at = click(at, "Хайх")
    assert texts(at.title) == ["Машины карт"]
    other = fake_api.add_vehicle("0003 ТЕС", "Тест ХХК")
    fake_api._add_service(other["id"], {"oil_grade": "15W-40", "liters": 30.0, "driver_phone": "99110002"})
    at = manual(run_app(RECORD), "99110002")
    assert "Утасны дугаар · 2 машин" in html_blocks(at)
    at = click(at, "Хайх")
    assert texts(at.title) == ["Хайх"]
    labels = [b.label for b in at.button]
    assert any(lb.startswith("0002 ТЕС") for lb in labels) and any(lb.startswith("0003 ТЕС") for lb in labels)


def test_unknown_phone_status(fake_api) -> None:
    at = manual(run_app(RECORD), "99119999")
    assert "Утасны дугаар · машин олдсонгүй" in html_blocks(at) and at.button(key="btn_continue").disabled


def test_failed_read_then_typed_plate(fake_api, phone) -> None:
    """Failed read: orange line, empty field, no status yet; typing a plate -> its status."""
    fake_api.recognize = (200, {**RECOGNIZED, "plate_normalized": None, "needs_manual": True,
                                "reason": "invalid_format"})
    at = phone(run_app(RECORD))
    page = html_blocks(at)
    assert "Дугаарыг уншиж чадсангүй" in page and "Шинэ машин" not in page and "Бүртгэлтэй" not in page
    assert fake_api.lookups == []                                    # nothing to look up yet
    at.text_input(key="rec_manual").set_value("0404 ТЕС").run()
    page = html_blocks(at)
    assert "Шинэ машин" in page and "уншиж чадсангүй" not in page


def test_fleet_number_status(fake_api) -> None:
    """«Дугааргүй машин»: a known fleet number is «Бүртгэлтэй» and still asks which company."""
    fake_api.add_vehicle("HT-12", "Уурхай А ХХК", "fleet_no", oil_grade="15W-40", liters=40.0, engine_hours=1000.0)
    at = click(run_app(RECORD), "Дугааргүй машин")
    at.text_input(key="rec_manual").set_value("HT-12").run()
    assert "Бүртгэлтэй машин" in html_blocks(at)
    assert step(click(at, "Үйлчилгээ бүртгэх")) == "confirm"


# --- search + card (5.3 / DESIGN v2) ----------------------------------------------------------

def search(at: AppTest, query: str) -> AppTest:
    at.text_input(key="search_q").set_value(query).run()
    return click(at, "Хайх")


def test_single_match_opens_card(fake_api) -> None:
    seed_existing(fake_api)
    at = search(run_app(SEARCH), "0002 тес")
    assert not at.exception
    assert texts(at.title) == ["Машины карт"]
    page = html_blocks(at)
    assert '<span class="plate lg">0002 ТЕС</span>' in page
    assert "Дараагийн тос солилт" in page and "215\u00a0000\u00a0км" in page  # 9.5a: 200 000 + 15 000 (9.14a: no-break)
    assert "Сүүлд: 200 000 км · 2026-09-01 · +15 000 км" in page
    assert "Таамаглал" not in page                              # 9.5a: no prediction block
    assert "Шинэ · 1 удаа</span>" in page                       # grey segment chip next to the plate (T7)
    assert "Говь Тест ХХК" in page                             # one line company · model
    assert "Сүүлд солисон" in page and "10W-40 · ердийн\u00a032\u00a0л" in page  # usual liters back (T8)
    assert "Жолооч Д. · 9911 0002" in page and "Залгах" not in page  # driver row, no call button (T6)
    assert texts(at.subheader) == ["Км бүртгэл · Мэдээлэл алга", "Түүх"] and '<div class="tl">' in page  # history timeline (T9)


def test_card_shows_target_not_predicted_date(fake_api) -> None:
    """9.5a: even with a prediction, the card shows the target km, not the predicted date."""
    seed_existing(fake_api)
    fake_api.prediction = PREDICTION
    at = search(run_app(SEARCH), "0002 ТЕС")
    [card] = [t for t in texts(at.markdown) if 'class="pc"' in t]
    assert "Дараагийн тос солилт" in card and "215\u00a0000\u00a0км" in card
    assert "9 хоног" not in card and "10-р сарын 21" not in card


def test_card_mine_truck_has_no_target(fake_api) -> None:
    """9.5a: engine hours only -> no target block; destination row hidden when the service has none."""
    fake_api.add_vehicle("HT-12", "Уурхай А ХХК", "fleet_no", oil_grade="15W-40", liters=40.0, engine_hours=1000.0)
    at = search(run_app(SEARCH), "HT-12")
    page = html_blocks(at)
    assert texts(at.title) == ["Машины карт"] and "1 000 мц" in page
    assert "Дараагийн тос солилт" not in page and 'class="pc"' not in page
    assert "Чиглэл" not in page


def test_search_by_phone_and_recent(fake_api) -> None:
    seed_existing(fake_api)
    at = search(run_app(SEARCH), "+976 9911-0002")
    assert texts(at.title) == ["Машины карт"]
    at = click(on(at, CARD), "Буцах")
    assert texts(at.title) == ["Хайх"]
    assert "Сүүлд үзсэн" in texts(at.subheader)
    assert "0002 ТЕС · Говь Тест ХХК" in [b.label for b in at.button]


def test_several_matches_listed(fake_api) -> None:
    fake_api.add_vehicle("HT-12", "Уурхай А ХХК", "fleet_no", oil_grade="15W-40", liters=40.0, engine_hours=1000.0)
    fake_api.add_vehicle("HT-12", "Уурхай Б ХХК", "fleet_no", oil_grade="10W-30", liters=45.0, engine_hours=2000.0)
    at = search(run_app(SEARCH), "HT-12")
    assert texts(at.title) == ["Хайх"]
    labels = [b.label for b in at.button]
    assert "HT-12 · Уурхай А ХХК · Шинэ" in labels and "HT-12 · Уурхай Б ХХК · Шинэ" in labels


def test_unknown_offers_new_vehicle_form(fake_api) -> None:
    at = search(run_app(SEARCH), "0404 ТЕС")
    assert "Олдсонгүй" in html_blocks(at)
    at = click(at, "Шинэ машин бүртгэх")
    assert texts(at.title) == ["Үйлчилгээ бүртгэх"]
    assert step(at) == "form"
    assert "Шинэ машин" in html_blocks(at)


def test_unknown_phone_message_and_no_new_vehicle_button(fake_api) -> None:
    at = search(run_app(SEARCH), "99119999")
    assert "Энэ утасны дугаартай үйлчилгээ бүртгэгдээгүй" in html_blocks(at)
    assert "Шинэ машин бүртгэх" not in [b.label for b in at.button]  # a phone is not a plate


def test_search_by_camera(fake_api) -> None:
    seed_existing(fake_api)
    fake_api.recognize = (200, RECOGNIZED)
    at = click(run_app(SEARCH), "Камераар хайх")
    at = upload_photo(at, "search_upload")
    assert texts(at.title) == ["Машины карт"]


def test_card_record_button_opens_prefilled_form(fake_api) -> None:
    seed_existing(fake_api)
    at = click(on(search(run_app(SEARCH), "0002 ТЕС"), CARD), "Үйлчилгээ бүртгэх")
    assert texts(at.title) == ["Үйлчилгээ бүртгэх"]
    assert step(at) == "form"
    assert at.session_state["f_oil_choice"] == "10W-40"


def test_save_then_find_by_plate_and_phone(fake_api) -> None:
    """DONE-WHEN path: save a new truck, then find it by plate AND by phone."""
    at = click(fill_new_vehicle(to_form(run_app(RECORD), "0001 ТЕС")), "Хадгалах")
    at = click(at, "Машины карт үзэх")
    assert texts(at.title) == ["Машины карт"]
    assert '<span class="plate lg">0001ТЕС</span>' in html_blocks(at)

    at = search(run_app(SEARCH), "0001ТЕС")
    assert '<span class="plate lg">0001ТЕС</span>' in html_blocks(at)
    at = search(run_app(SEARCH), "99110099")
    assert '<span class="plate lg">0001ТЕС</span>' in html_blocks(at)
    assert "Тодорхойгүй" in html_blocks(at)  # new plate vehicle saved with the default company (T8)


# --- manager dashboard (5.4) ---------------------------------------------------------------

def reminder(service_id: int, plate: str, at_risk: bool = False, phone: str | None = "99110002") -> dict:
    """A GET /reminders/due item (contract v0.15, 9.5c: one reminder per service, no stage)."""
    return {
        "service_id": service_id, "vehicle_id": service_id, "identifier_type": "plate",
        "identifier": plate, "plate_normalized": plate.replace(" ", ""), "company": "Туршилт ХХК",
        "phone": phone, "driver_name": "Тест Д.", "last_change_date": "2026-08-10",
        "oil_grade": "15W-40", "liters": 32.0, "odometer_km": 255500, "target_km": 270500,
        "days_since": 160 if at_risk else 80, "send_on": "2026-09-25",
        # like the API: at_risk = AT_RISK_DAYS (150)+ days since the latest service
        "segment": "at_risk" if at_risk else "loyal",
        "message_mn": f"Сайн байна уу! {plate} машины тосыг 2026.08.10-нд 15W-40 тосоор сольсон.",
    }


@pytest.mark.parametrize(("key", "title"), [
    ("home_record", "Үйлчилгээ бүртгэх"), ("home_reminders", "Сануулга"),
    ("home_dashboard", "Хяналтын самбар")])
def test_home_card_navigates(fake_api, key, title) -> None:
    """5.9b: every home card is a real button that opens its screen (the «Сануулга» card was a
    page_link whose <a> covered only one text line of the card, so taps did nothing)."""
    at = run_app()
    at.button(key=key).click().run()
    assert texts(at.title) == [title]


def test_home_dashboard_button(fake_api) -> None:
    """8.1: «Хяналтын самбар» on home opens the manager screen (5.4); 9.12 sections: «Ажил», «Машинууд»."""
    at = run_app()
    assert at.button(key="home_dashboard").label == "Хяналтын самбар"
    at.button(key="home_dashboard").click().run()
    assert not at.exception
    assert texts(at.subheader) == ["Ажил", "Машинууд", "Төлбөр", "Машин хайх"]  # 9.16b: «Төлбөр»
    assert '<div class="tiles kpi">' in html_blocks(at)


def test_css_stops_iphone_tap_zoom() -> None:
    """8.1: fields are 16 px (iOS zooms on focus below 16 px) and tap targets have
    touch-action: manipulation; pinch zoom is never switched off."""
    from frontend import common
    css = common.CSS
    assert ".stApp input, .stApp textarea, .stApp select, [data-baseweb=\"select\"] > div {font-size: 16px !important;}" in css
    assert ".stApp button, .stApp a" in css and "touch-action: manipulation;" in css
    assert "maximum-scale" not in css and "user-scalable" not in css


def test_home_reminder_summary(fake_api) -> None:
    """T9: greeting line, 3 numbers and the red badge from GET /reminders/due (+ total from /stats/segments)."""
    fake_api.reminders = [reminder(1, "0001 ТЕС"), reminder(3, "0003 ТЕС", at_risk=True)]
    at = run_app()
    page = html_blocks(at)
    assert "Өнөөдөр 2 машин сануулга хүлээж байна." in page  # at-risk trucks are messages to send too
    assert 'Сануулах</div><div class="v">2</div>' in page
    assert 'Эргэж ирээгүй</div><div class="v" style="color:#B42318">1</div>' in page  # 9.5c: 150+ days (9.12 name)
    assert 'Машин</div><div class="v">7</div>' in page
    assert '<span class="badge">2</span>' in page


def test_home_without_predictions_still_works(fake_api) -> None:
    fake_api.reminders = None  # -> 503 (model not loaded)
    at = run_app()
    assert not at.exception and not at.error
    assert "Тос солилтын бүртгэл, сануулга." in html_blocks(at)
    assert '<span class="badge">' not in html_blocks(at)


def test_dashboard_tiles_and_two_groups(fake_api) -> None:
    fake_api.reminders = [reminder(1, "0001 ТЕС"), reminder(2, "0002 ТЕС"),
                          reminder(3, "0003 ТЕС", at_risk=True)]
    at = run_app(REMINDERS)
    assert not at.exception
    page = html_blocks(at)
    assert '<div class="tiles two"><div><div class="v">2</div><div class="k">Илгээх</div></div>' in page  # 9.5c
    assert '<div class="v" style="color:#B42318">1</div><div class="k">Эргэж ирээгүй</div>' in page  # 9.12 name
    assert texts(at.subheader) == ["Өнөөдрийн дараалал (2)", "Эргэж ирээгүй (1)"]
    assert ">Сануулах</span>" in page and ">Эргэж ирээгүй</span>" in page  # pill per row
    assert "80\u00a0хоногийн\u00a0өмнө" in page and "160\u00a0хоногийн\u00a0өмнө" in page  # days since
    assert "сар</span>" not in page                                     # no month stage pills left
    assert "0003 ТЕС" in page and "Тест Д." in page and "9911\u00a00002" in page
    assert links(at)["Залгах"].url == "tel:99110002"
    assert [c.value for c in at.code][0].startswith("Сайн байна уу! 0001 ТЕС")  # copyable text
    assert "CONTACT_PHONE" in page and not at.warning  # placeholder contact = one small line (T7)


def links(at: AppTest) -> dict[str, Any]:
    """st.link_button elements by label (AppTest can read them but not click them)."""
    return {b.proto.label: b.proto for b in at.get("link_button")}


def test_viber_button_opens_prefilled_message(fake_api) -> None:
    """5.5 (D-091): one Viber link per reminder, text = the exact message_mn, and the tap is a
    widget (has an id) so the app reruns and can ask «Илгээсэн үү?». Copy box stays (fallback)."""
    fake_api.reminders = [reminder(1, "0001 ТЕС"), reminder(3, "0003 ТЕС", at_risk=True)]
    at = run_app(REMINDERS)
    vibers = [b.proto for b in at.get("link_button") if b.proto.label == "Viber-ээр илгээх"]
    assert len(vibers) == 2
    url = vibers[0].url
    assert url.startswith("viber://forward?text=") and " " not in url and "ТЕС" not in url
    assert unquote(url.removeprefix("viber://forward?text=")) == reminder(1, "0001 ТЕС")["message_mn"]
    assert vibers[0].id.endswith("viber_1") and not links(at)["Залгах"].id  # tap reruns; tel: does not
    assert [c.value for c in at.code][0].startswith("Сайн байна уу! 0001 ТЕС")
    assert "Илгээсэн үү?" not in html_blocks(at)  # asked only after the tap


def tapped_viber(service_id: int) -> AppTest:
    """Reminders screen as it is after the Viber link of this row was tapped (callback state)."""
    at = run_app(REMINDERS)
    at.session_state["rem_viber_tapped"] = {service_id}
    return at.run()


def test_viber_tap_asks_then_yes_marks_sent(fake_api) -> None:
    fake_api.reminders = [reminder(1, "0001 ТЕС"), reminder(2, "0002 ТЕС")]
    at = tapped_viber(1)
    assert "Илгээсэн үү?" in html_blocks(at)
    assert [b.label for b in at.button].count("Илгээсэн") == 1  # row 2 keeps the plain button
    at = click(at, "Тийм")
    assert any("Илгээсэн гэж тэмдэглэлээ" in t for t in texts(at.success))
    assert list(fake_api.sent) == [1]                             # POST /reminders/1/sent
    assert fake_api.sent[1]["params"] == {}                        # 9.5c: no ?stage= any more
    assert "Илгээсэн үү?" not in html_blocks(at)


def test_viber_tap_no_hides_question(fake_api) -> None:
    fake_api.reminders = [reminder(1, "0001 ТЕС")]
    at = click(tapped_viber(1), "Үгүй")
    assert "Илгээсэн үү?" not in html_blocks(at) and "Илгээсэн" in [b.label for b in at.button]
    assert not fake_api.sent


def test_no_viber_button_without_message(fake_api) -> None:
    fake_api.reminders = [{**reminder(1, "0001 ТЕС"), "message_mn": ""}]
    at = run_app(REMINDERS)
    assert "Viber-ээр илгээх" not in links(at) and "Илгээсэн" in [b.label for b in at.button]


def test_sms_button_first_then_viber(fake_api) -> None:
    """9.5d: «SMS илгээх» = main button above Viber, sms: link with the driver's number and the exact
    text; no rerun on tap (no id), so the row keeps the plain «Илгээсэн» button."""
    fake_api.reminders = [reminder(1, "0001 ТЕС")]
    at = run_app(REMINDERS)
    buttons = [b.proto for b in at.get("link_button")]
    assert [b.label for b in buttons][:2] == ["SMS илгээх", "Viber-ээр илгээх"]
    sms, viber = buttons[0], buttons[1]
    assert sms.type == "primary" and viber.type == "secondary"
    assert sms.url.startswith("sms:99110002?&body=") and " " not in sms.url
    assert unquote(sms.url.removeprefix("sms:99110002?&body=")) == reminder(1, "0001 ТЕС")["message_mn"]
    assert not sms.id and "Илгээсэн" in [b.label for b in at.button]
    assert "Илгээсэн үү?" not in html_blocks(at)


def test_no_sms_button_without_phone(fake_api) -> None:
    fake_api.reminders = [{**reminder(1, "0001 ТЕС"), "phone": None}]
    at = run_app(REMINDERS)
    assert "SMS илгээх" not in links(at) and links(at)["Viber-ээр илгээх"].type == "primary"


def test_mark_sent_removes_row(fake_api) -> None:
    fake_api.reminders = [reminder(1, "0001 ТЕС")]
    at = click(run_app(REMINDERS), "Илгээсэн")
    assert any("Илгээсэн гэж тэмдэглэлээ" in t for t in texts(at.success))
    assert texts(at.subheader)[0] == "Өнөөдрийн дараалал (0)"  # gone from the due list


def test_mark_sent_twice_shows_already_sent(fake_api) -> None:
    fake_api.reminders = [reminder(1, "0001 ТЕС")]
    fake_api.hide_sent = False  # the row stays, as in a second manager's stale tab
    at = click(click(run_app(REMINDERS), "Илгээсэн"), "Илгээсэн")
    assert any("Өмнө нь илгээсэн" in t for t in texts(at.info))
    assert len(fake_api.sent) == 1  # stored once (API is idempotent)


def test_mark_sent_not_latest_service(fake_api) -> None:
    fake_api.reminders = [reminder(999, "0009 ТЕС")]
    at = click(run_app(REMINDERS), "Илгээсэн")
    assert any("шинэ үйлчилгээтэй" in t for t in texts(at.warning))


def test_overview_segment_tiles(fake_api) -> None:
    at = click(run_app(REMINDERS), "Машинуудын тойм харах")
    assert texts(at.title) == ["Хяналтын самбар"]
    page = html_blocks(at)
    # 9.12: 4 segment cards (count, dot + word, hint); «Давтан» is the hint under «Бүгд»
    for count, label, hint in ((7, "Бүгд", "3 нь 2 удаа"), (1, "Байнгын", "3+ удаа"), (2, "Шинэ", "1 удаа"),
                               (1, "Эргэж ирээгүй", "150+ хоног")):
        assert (f'<div class="segc"><div class="v">{count}</div><div class="k">' in page
                and f"{label}</div><div class=\"d\">{hint}</div>" in page), label
    # 9.12-3: «Байнгын» = ⭐, no purple dot anywhere; the other segments keep their dot
    assert '<span class="seg-ic" aria-hidden="true">⭐</span>Байнгын</div>' in page
    assert "#6D28D9" not in page


def test_segment_mark_star_for_loyal_dot_for_others() -> None:
    """9.12-3: one mark per segment, the same on every screen (cards, plate chip, record screen)."""
    assert "⭐" in common.segment_mark_html("loyal") and "dot" not in common.segment_mark_html("loyal")
    assert common.segment_mark_html("at_risk") == '<i class="dot" style="background:#B42318"></i>'
    assert common.segment_mark_html(None) == ""
    assert "⭐" in common.segment_chip_html("loyal", 3) and "Байнгын · 3 удаа" in common.segment_chip_html("loyal", 3)


def test_reminders_api_error_shown(fake_api) -> None:
    """9.5b: reminders no longer depend on the model; an API error is shown as an error."""
    fake_api.reminders = None
    at = run_app(REMINDERS)
    assert not at.exception and texts(at.error)


def test_mark_sent_at_risk_row_without_stage(fake_api) -> None:
    """9.5c: an at-risk truck stays on the list until it is marked sent; POST has no ?stage=."""
    fake_api.reminders = [reminder(3, "0003 ТЕС", at_risk=True)]
    click(run_app(REMINDERS), "Илгээсэн")
    assert fake_api.sent[3]["params"] == {} and fake_api.sent[3]["stage"] == "single"


def test_stop_phone_asks_then_stops(fake_api) -> None:
    """9.5b: «Дахиж илгээхгүй» -> question -> «Тийм» = POST /reminders/stops; the row leaves the
    list and the phone shows under «Мессеж хүсээгүй утас» with «Буцаах» (DELETE)."""
    fake_api.reminders = [reminder(1, "0001 ТЕС"), reminder(2, "0002 ТЕС", phone="99110003")]
    at = click(run_app(REMINDERS), "Дахиж илгээхгүй")
    assert "9911 0002 утсанд дахиж илгээхгүй юу?" in html_blocks(at) and fake_api.stops == []
    at = at.button(key="stop_yes_1").click().run()
    assert fake_api.stops == ["99110002"]
    assert any("дахиж мессеж илгээхгүй" in t for t in texts(at.success))
    assert texts(at.subheader)[0] == "Өнөөдрийн дараалал (1)"     # only 0002 ТЕС left
    assert at.expander[0].label == "Мессеж хүсээгүй утас (1)"
    at = at.button(key="unstop_99110002").click().run()
    assert fake_api.stops == [] and texts(at.subheader)[0] == "Өнөөдрийн дараалал (2)"


def test_stop_phone_no_keeps_it(fake_api) -> None:
    fake_api.reminders = [reminder(1, "0001 ТЕС")]
    at = click(run_app(REMINDERS), "Дахиж илгээхгүй")
    at = at.button(key="stop_no_1").click().run()
    assert fake_api.stops == [] and "Дахиж илгээхгүй" in [b.label for b in at.button]


def test_no_stop_button_without_phone(fake_api) -> None:
    fake_api.reminders = [reminder(1, "0001 ТЕС", phone=None)]
    at = run_app(REMINDERS)
    assert "Дахиж илгээхгүй" not in [b.label for b in at.button] and "утасгүй" in html_blocks(at)


# --- «Хяналтын самбар» search + history (9.1) -------------------------------------------------

def seed_two(fake: FakeApi) -> None:
    seed_existing(fake)  # 0002 ТЕС · Говь Тест ХХК
    fake.add_vehicle("0003 ТЕС", "Хан Тест ХХК", service_date="2026-09-05", odometer_km=150000,
                     oil_grade="15W-40", liters=30.0, destination_id=2, driver_name="Бат Т.", driver_phone="99110003")


def test_dashboard_lists_every_truck_then_searches(fake_api) -> None:
    seed_two(fake_api)
    at = run_app(DASHBOARD)
    assert not at.exception
    assert fake_api.searches == [""]                         # blank search = every truck
    assert len(at.dataframe[0].value) == 2
    assert "Бүх машин · 2" in html_blocks(at)
    at.text_input(key="dash_q").set_value("говь")
    at = click(on(at, DASHBOARD), "Хайх")
    assert fake_api.searches[-1] == "говь"
    table = at.dataframe[0].value
    assert list(table["Дугаар"]) == ["0002 ТЕС"]
    assert list(table.columns) == ["Дугаар", "Компани", "Сүүлд солисон", "Гүйлт (км)", "Дараагийн солилт (км)",
                                   "Тос", "Литр", "Жолооч", "Утас", "Удаа", "Төлбөр"]  # 9.5a target; 9.16c «Төлбөр»
    assert list(table["Дараагийн солилт (км)"]) == [215000]
    assert at.dataframe[0].proto.placeholder == "—"  # 9.5a: empty cells show «—», never "None"
    assert "«говь» · 1 машин" in html_blocks(at)


def test_dashboard_nothing_found(fake_api) -> None:
    seed_two(fake_api)
    at = run_app(DASHBOARD)
    at.text_input(key="dash_q").set_value("ЯЯЯ")
    at = click(on(at, DASHBOARD), "Хайх")
    assert not at.dataframe and "Олдсонгүй." in html_blocks(at)


def test_dashboard_phone_card_opens_full_history(fake_api) -> None:
    """Phone view: tapping a truck's row shows every service: date, odometer, oil, liters, driver, phone."""
    seed_two(fake_api)
    fake_api._add_service(1, {"service_date": "2026-10-01", "odometer_km": 215000, "oil_grade": "15W-40",
                              "liters": 30.0, "driver_name": "Шинэ Ж.", "driver_phone": "99110009"})
    at = run_app(DASHBOARD)
    at = on(at, DASHBOARD).button(key="dash_open_1").click().run()
    page = html_blocks(at)
    assert '<table class="hist">' in page
    for th in ("Огноо", "Гүйлт → дараагийн", "Тос", "Жолооч"):  # liters in «Тос», phone under the driver
        assert f"<th>{th}</th>" in page
    for target in ("230 000 км", "215 000 км"):  # 9.5a: each service's own target, under its odometer
        assert f"<div class=ph>→ {target}</div>" in page
    assert page.index("2026-10-01") < page.index("2026-09-01")   # newest first
    for value in ("215 000 км", "200 000 км", "10W-40 · 32 л", "15W-40 · 30 л", "Жолооч Д.", "Шинэ Ж.",
                  '<div class="ph">9911 0002</div>', '<div class="ph">9911 0009</div>'):
        assert value in page
    at = on(at, DASHBOARD).button(key="dash_close").click().run()
    assert '<table class="hist">' not in html_blocks(at) and len(at.dataframe[0].value) == 2  # back to the list


def test_dashboard_table_row_opens_history(fake_api) -> None:
    """Computer view: a table click calls on_table_select (row number -> vehicle id)."""
    seed_two(fake_api)
    at = run_app(DASHBOARD)
    assert at.session_state["dash_ids"] == [1, 2]
    at.session_state["dash_vid"] = 2   # what on_table_select stores for row 1 (AppTest cannot click a grid row)
    at = on(at, DASHBOARD).run()
    assert "Бат Т." in html_blocks(at) and '<table class="hist">' in html_blocks(at)


def test_dashboard_due_list_is_read_only(fake_api) -> None:
    fake_api.reminders = [reminder(1, "0001 ТЕС"), reminder(3, "0003 ТЕС", at_risk=True)]
    at = run_app(DASHBOARD)
    page = html_blocks(at)
    assert "Сануулах машин (2)" in page and "0001 ТЕС" in page and "0003 ТЕС" in page
    assert not {"Илгээсэн", "Тийм"} & {b.label for b in at.button} and not at.get("link_button")


def test_dashboard_writes_nothing(fake_api) -> None:
    """View only (9.1): opening, searching and opening a history never POSTs."""
    seed_two(fake_api)
    fake_api.reminders = [reminder(1, "0001 ТЕС")]
    posts_before = len(fake_api.posts)
    at = run_app(DASHBOARD)
    at.text_input(key="dash_q").set_value("ТЕС")
    at = click(on(at, DASHBOARD), "Хайх")
    on(at, DASHBOARD).button(key="dash_open_2").click().run()
    assert len(fake_api.posts) == posts_before and not fake_api.sent and not fake_api.uploads


def test_wide_layout_only_on_dashboard(fake_api) -> None:
    """9.1: the dashboard uses the full width (≥ 768 px since 9.12); every other screen keeps the 480 px column."""
    from frontend import common
    assert ".block-container {padding: 12px 20px 40px !important; max-width: 480px;}" in common.CSS
    at = run_app(DASHBOARD)
    assert "@media (min-width: 768px)" in html_blocks(at) and "max-width: 1360px" in html_blocks(at)
    for view in (HOME, SEARCH, CARD, RECORD, REMINDERS):
        assert "max-width: 1360px" not in html_blocks(run_app(view)), view


def set_filters(at: AppTest, **values) -> AppTest:
    """Fill dashboard filters (widget keys dash_f_<param>) and press «Хайх»."""
    at = on(at, DASHBOARD)
    for name, value in values.items():
        widget = at.date_input(key=f"dash_f_{name}") if name.startswith("date") else at.selectbox(key=f"dash_f_{name}")
        widget.set_value(value)
    return click(at, "Хайх")


def test_dashboard_filters_sent_with_search(fake_api) -> None:
    from datetime import date
    seed_two(fake_api)
    at = run_app(DASHBOARD)
    assert at.selectbox(key="dash_f_company_id").options == ["Говь Тест ХХК", "Хан Тест ХХК"]
    assert at.selectbox(key="dash_f_oil_grade").options == ["10W-40", "15W-40"]
    assert at.selectbox(key="dash_f_route").options[1] == "Монгол – Хятад"
    at = set_filters(at, date_from=date(2026, 9, 1), date_to=date(2026, 9, 30), company_id=2,
                     route="mn_china", oil_grade="15W-40")
    assert not at.exception
    sent = fake_api.search_params[-1]
    assert sent == {"q": "", "limit": "1000", "with_services": "true", "date_from": "2026-09-01", "date_to": "2026-09-30",
                    "company_id": "2", "route": "mn_china", "oil_grade": "15W-40"}
    assert list(at.dataframe[0].value["Дугаар"]) == ["0003 ТЕС"]
    assert at.expander[0].label == "Шүүлтүүр (5)"


def test_dashboard_filter_dates_in_wrong_order(fake_api) -> None:
    from datetime import date
    seed_two(fake_api)
    at = run_app(DASHBOARD)
    calls = len(fake_api.search_params)
    at = set_filters(at, date_from=date(2026, 10, 1), date_to=date(2026, 9, 1))
    assert any("хойш байна" in w for w in texts(at.warning))
    assert len(fake_api.search_params) == calls          # not sent (API would answer 422)
    assert at.selectbox(key="dash_f_company_id").options  # lists kept from the last good answer


def test_dashboard_clear_filters(fake_api) -> None:
    seed_two(fake_api)
    at = set_filters(run_app(DASHBOARD), company_id=1)
    assert len(at.dataframe[0].value) == 1
    at = on(at, DASHBOARD).button(key="dash_clear").click().run()
    assert fake_api.search_params[-1] == {"q": "", "limit": "1000", "with_services": "true"}
    assert len(at.dataframe[0].value) == 2 and at.expander[0].label == "Шүүлтүүр"


def test_dashboard_excel_has_filtered_list(fake_api, monkeypatch) -> None:
    """«Excel татах»: one row per service of the filtered trucks + a line saying which filters were used."""
    import io
    from openpyxl import load_workbook
    from frontend import export
    made: list[bytes] = []
    real = export.search_workbook

    def spy(vehicles, today, filters_text):
        made.append(real(vehicles, today, filters_text))
        return made[-1]

    monkeypatch.setattr(export, "search_workbook", spy)
    seed_two(fake_api)
    fake_api._add_service(1, {"service_date": "2026-10-01", "odometer_km": 215000, "oil_grade": "15W-40",
                              "liters": 30.0, "driver_name": "Шинэ Ж.", "driver_phone": "99110009"})
    at = set_filters(run_app(DASHBOARD), company_id=1)
    assert len(at.dataframe[0].value) == 1                         # the screen: one row per truck
    [button] = [b.proto for b in at.get("download_button")]
    assert button.label == "Excel татах" and button.ignore_rerun   # downloading does not rerun the page
    ws = load_workbook(io.BytesIO(made[-1])).active
    assert ws["A2"].value == "Компани: Говь Тест ХХК"
    rows = [[c.value for c in r][:3] for r in ws.iter_rows(min_row=5) if r[0].value]
    assert [(r[0].date().isoformat(), r[1], r[2]) for r in rows] == [   # the file: one row per service
        ("2026-10-01", "0002 ТЕС", "Говь Тест ХХК"), ("2026-09-01", "0002 ТЕС", "Говь Тест ХХК")]


def test_dashboard_no_excel_button_when_nothing_found(fake_api) -> None:
    at = run_app(DASHBOARD)  # empty database
    assert not [b for b in at.get("download_button")]


def test_dashboard_table_toolbar_hidden(fake_api) -> None:
    """9.1 (Ari): no CSV download/search toolbar on the table; export only via the Excel button."""
    seed_two(fake_api)
    assert ('.st-key-dash_table_wrap [data-testid="stElementToolbar"] {display: none !important;}'
            in html_blocks(run_app(DASHBOARD)))


# ==========================================================================
# Task 9.16b-3: manual payment (contract v0.22). Services saved before 9.16b (status null) show nothing.
# ==========================================================================

def set_payment(fake: FakeApi, sid: int, status: str | None, price: int | None = None, **more) -> dict:
    """Give a seeded service an API payment status (as the API would answer)."""
    service = next(s for s in fake.services if s["id"] == sid)
    service.update(payment_status=status, price_mnt=price, paid_at=None, marked_unpaid_at=None, unpaid_since=None,
                   amount_due=price if status == "unpaid" else None)
    if status == "unpaid":
        service["unpaid_since"] = "2026-10-11T10:00:00+08:00"
    if status == "paid" and price != 0:
        service["paid_at"] = "2026-10-11T15:20:00+08:00"
    service.update(more)
    return service


def open_card(vehicle_id: int = 1) -> AppTest:
    at = run_app()
    at.session_state[common.CARD_ID] = vehicle_id
    return at.switch_page(CARD).run()


def pay_buttons(at: AppTest, where: str = "card") -> list[str]:
    return [b.label for b in at.button if b.key and b.key.startswith("pay_") and b.key.endswith(f"_{where}")
            and not b.key.startswith("pay_price")]


# --- record form + success ------------------------------------------------------------------

@pytest.mark.parametrize(("typed", "shown", "sent"), [
    ("555", "555 000₮", 555_000), ("1224", "1 224 000₮", 1_224_000), ("850 000", "850 000₮", 850_000)])
def test_record_form_shows_and_sends_the_full_price(fake_api, typed, shown, sent) -> None:
    at = fill_new_vehicle(to_form(run_app(RECORD), "1234 УБА"))
    field = at.text_input(key="f_price_mnt")
    assert field.label == "Үйлчилгээний үнэ (₮)" and field.value == ""      # optional, never pre-filled
    field.set_value(typed).run()
    at.run()                                                          # another redraw changes nothing
    assert at.text_input(key="f_price_mnt").value == typed
    assert f'<div class="price-big">{shown}</div>' in html_blocks(at)  # large, before saving
    at = click(on(at, RECORD), "Хадгалах")
    assert not at.exception and fake_api.posts[-1][0]["price_mnt"] == sent
    assert f"Үнэ: {shown} · Хүлээгдэж байна" in html_blocks(at)


def test_record_form_without_price_sends_none(fake_api) -> None:
    at = fill_new_vehicle(to_form(run_app(RECORD), "1234 УБА"))
    at = click(on(at, RECORD), "Хадгалах")
    assert "price_mnt" not in fake_api.posts[-1][0]
    assert "Үнэ оруулаагүй · Хүлээгдэж байна" in html_blocks(at)


def test_record_form_price_zero_is_paid(fake_api) -> None:
    at = fill_new_vehicle(to_form(run_app(RECORD), "1234 УБА"))
    at.text_input(key="f_price_mnt").set_value("0").run()
    at = click(on(at, RECORD), "Хадгалах")
    assert fake_api.posts[-1][0]["price_mnt"] == 0 and "Үнэ: 0₮ · Төлсөн" in html_blocks(at)


@pytest.mark.parametrize("typed", ["85.5", "-100", "abc", "100000001"])
def test_record_form_bad_price_is_not_sent(fake_api, typed) -> None:
    at = fill_new_vehicle(to_form(run_app(RECORD), "1234 УБА"))
    at.text_input(key="f_price_mnt").set_value(typed).run()
    assert "warn-note" in html_blocks(at)                             # note under the field at once
    at = click(on(at, RECORD), "Хадгалах")
    assert not fake_api.posts and any("Үн" in e.value for e in at.error)


def low_price_asked(fake_api) -> AppTest:
    """A new truck with the price 85 000, after «Хадгалах»: kept as typed, but asked about."""
    at = fill_new_vehicle(to_form(run_app(RECORD), "1234 УБА"))
    at.text_input(key="f_price_mnt").set_value("85000").run()
    at = click(at, "Хадгалах")
    assert "Үнэ 85 000₮ зөв үү?" in texts(at.warning) and fake_api.posts == []
    return at


def test_low_price_saved_after_confirmation(fake_api) -> None:
    at = click(low_price_asked(fake_api), "Тийм, 85 000₮")
    assert step(at) == "success" and fake_api.posts[-1][0]["price_mnt"] == 85_000


def test_low_price_can_be_corrected(fake_api) -> None:
    at = click(low_price_asked(fake_api), "Үнэ засах")
    assert not texts(at.warning) and step(at) == "form" and fake_api.posts == []
    at.text_input(key="f_price_mnt").set_value("1300").run()
    at = click(at, "Хадгалах")
    assert fake_api.posts[-1][0]["price_mnt"] == 1_300_000


def test_price_converted_once_through_the_other_questions(fake_api) -> None:
    """1224 with a lower km and a second service today: three sends of the form, still 1 224 000."""
    vehicle = seed_existing(fake_api)
    fake_api._add_service(vehicle["id"], {"oil_grade": "10W-40", "liters": 32.0, "odometer_km": 210000,
                                           "driver_phone": "99110002"})
    at = to_form(run_app(RECORD), "0002 ТЕС")
    at.number_input(key="f_odometer_km").set_value(5000).run()
    at.text_input(key="f_price_mnt").set_value("1224").run()
    at = click(click(click(at, "Хадгалах"), "Тоолуур солисон"), SECOND_SERVICE)
    assert step(at) == "success" and {b["price_mnt"] for b, _ in fake_api.posts} == {1_224_000}


# --- plate as typed -> capital Cyrillic (Airtable task 1) ---------------------------------------

SHAPE_NOTE = "4 тоо, 3 үсэг байх ёстой"


def test_latin_plate_becomes_capital_cyrillic(fake_api) -> None:
    at = fill_new_vehicle(to_form(run_app(RECORD), "1234 yba"))
    assert '<div class="vh-id">1234УВА</div>' in html_blocks(at) and SHAPE_NOTE not in html_blocks(at)
    at = click(at, "Хадгалах")
    assert fake_api.posts[-1][0]["identifier"] == "1234УВА"
    assert '<span class="plate lg">1234УВА</span>' in html_blocks(at)


def test_odd_plate_is_warned_about_not_blocked(fake_api) -> None:
    at = manual(run_app(RECORD), "HAA")
    assert SHAPE_NOTE in html_blocks(at)                                # on the plate screen
    at = click(at, "Үйлчилгээ бүртгэх")
    assert SHAPE_NOTE in html_blocks(at) and '<div class="vh-id">НАА</div>' in html_blocks(at)
    at = click(choose_paid(no_filters(fill_new_vehicle(at)), "unpaid"), "Хадгалах")
    assert step(at) == "success" and fake_api.posts[-1][0]["identifier"] == "НАА"


def test_no_shape_note_for_known_trucks_and_fleet_numbers(fake_api) -> None:
    fake_api.add_vehicle("БӨА", "Говь Тест ХХК", service_date="2026-09-01", oil_grade="15W-40", liters=30.0,
                         odometer_km=1000)
    assert SHAPE_NOTE not in html_blocks(manual(run_app(RECORD), "БӨА"))
    at = to_form(run_app(RECORD), "HT-77", kind="fleet_no")
    assert SHAPE_NOTE not in html_blocks(at) and '<div class="vh-id">HT-77</div>' in html_blocks(at)


def test_recognized_layout_has_the_price_field_too(fake_api, phone) -> None:
    seed_existing(fake_api)
    fake_api.recognize = (200, RECOGNIZED)
    at = phone(run_app(RECORD))
    at = click(at, "Үйлчилгээ бүртгэх")
    assert at.session_state["rec_recognized"] and at.text_input(key="f_price_mnt").value == ""


# --- plate screen ---------------------------------------------------------------------------

def plate_screen(fake: FakeApi, plate: str = "0002 ТЕС") -> AppTest:
    at = click(run_app(RECORD), "Гараар бичих")
    at.text_input(key="rec_manual").set_value(plate).run()
    return at


def test_plate_screen_warns_about_an_unpaid_service_above_the_buttons(fake_api) -> None:
    seed_existing(fake_api)
    set_payment(fake_api, 1, "unpaid", 80000)
    at = plate_screen(fake_api)
    page = html_blocks(at)
    assert "Өмнөх үйлчилгээ (2026-09-01) төлөгдөөгүй" in page and "80 000₮" in page
    labels = [b.label for b in at.button]
    assert labels.index("Төлсөн") < labels.index("Үйлчилгээ бүртгэх")    # PM Q4: above the buttons
    assert labels.index("Үргэлжлүүлэх") < labels.index("Үйлчилгээ бүртгэх")
    lookups = len(fake_api.lookups)
    at = click(on(at, RECORD), "Төлсөн")
    assert fake_api.payments == [(1, "paid")]
    assert "Төлбөр бүртгэгдлээ." in texts(at.success) and "төлөгдөөгүй" not in html_blocks(at)
    assert len(fake_api.lookups) == lookups + 1                       # looked up again: fresh status


def test_plate_screen_several_unpaid_paid_together(fake_api) -> None:
    seed_existing(fake_api)
    fake_api._add_service(1, {"service_date": "2026-10-01", "odometer_km": 215000, "oil_grade": "10W-40", "liters": 32.0})
    set_payment(fake_api, 1, "unpaid", 80000)
    set_payment(fake_api, 2, "unpaid", None)
    at = plate_screen(fake_api)
    page = html_blocks(at)
    assert "Өмнөх үйлчилгээ (2026-09-01) төлөгдөөгүй" in page            # the oldest date
    assert "нийт 2 үйлчилгээ · 80 000₮ · Үнэ оруулаагүй: 1" in page
    click(on(at, RECORD), "Төлсөн")
    assert fake_api.payments == [(1, "paid"), (2, "paid")]


def test_plate_screen_continue_hides_it_without_writing(fake_api) -> None:
    seed_existing(fake_api)
    set_payment(fake_api, 1, "unpaid", 80000)
    at = click(on(plate_screen(fake_api), RECORD), "Үргэлжлүүлэх")
    assert "төлөгдөөгүй" not in html_blocks(at) and not fake_api.payments
    assert at.button(key="btn_continue").label == "Үйлчилгээ бүртгэх"


@pytest.mark.parametrize("status", [None, "pending", "paid"])
def test_plate_screen_no_warning_without_unpaid(fake_api, status) -> None:
    seed_existing(fake_api)
    if status:
        set_payment(fake_api, 1, status, 80000)
    page = html_blocks(plate_screen(fake_api))
    assert "төлөгдөөгүй" not in page and 'class="unpaid-box"' not in page


def test_plate_screen_no_warning_for_a_new_truck_or_a_phone(fake_api) -> None:
    seed_existing(fake_api)
    set_payment(fake_api, 1, "unpaid", 80000)
    assert "төлөгдөөгүй" not in html_blocks(plate_screen(fake_api, "9999 УБА"))
    assert "төлөгдөөгүй" not in html_blocks(plate_screen(fake_api, "99110002"))


def test_plate_screen_paid_error_is_friendly(fake_api) -> None:
    seed_existing(fake_api)
    set_payment(fake_api, 1, "unpaid", 80000)
    at = plate_screen(fake_api)
    fake_api.services[0]["payment_status"] = None                    # the API now says: saved before 9.16b
    at = click(on(at, RECORD), "Төлсөн")
    assert texts(at.error) == [logic.PAYMENT_CONFLICTS["not_tracked"]]


# --- truck card -----------------------------------------------------------------------------

def test_card_old_service_shows_no_payment(fake_api) -> None:
    seed_existing(fake_api)                                           # status null (saved before 9.16b)
    at = open_card()
    assert not at.exception and "Төлбөр" not in texts(at.subheader)
    assert "pill-st pay" not in html_blocks(at) and not pay_buttons(at)


def test_card_pending_shows_badge_price_and_both_buttons(fake_api) -> None:
    seed_existing(fake_api)
    set_payment(fake_api, 1, "pending", 85000)
    at = open_card()
    page = html_blocks(at)
    assert "Төлбөр" in texts(at.subheader) and "Хүлээгдэж байна" in page and "85 000₮" in page
    assert "24 цагийн дараа Авлага болно" in page
    assert pay_buttons(at) == ["Төлсөн", "Авлага"]
    at = at.button(key="pay_unpaid_card").click().run()
    assert fake_api.payments == [(1, "unpaid")] and "Авлага гэж тэмдэглэлээ." in texts(at.success)
    assert pay_buttons(at) == ["Төлсөн"]                              # Авлага can still become Төлсөн
    at = at.button(key="pay_paid_card").click().run()
    assert fake_api.payments[-1] == (1, "paid") and pay_buttons(at) == ["Буцаах"]
    assert "Төлсөн: 2026-10-12 15:20" in html_blocks(at)


def test_card_undo_paid_asks_first(fake_api) -> None:
    seed_existing(fake_api)
    set_payment(fake_api, 1, "paid", 60000)
    at = open_card().button(key="pay_undo_paid_card").click().run()
    assert "«Төлсөн» гэснээ буцаах уу?" in texts(at.warning) and not fake_api.payments
    at = at.button(key="pay_undo_no_card").click().run()
    assert not fake_api.payments and pay_buttons(at) == ["Буцаах"]
    at = at.button(key="pay_undo_paid_card").click().run().button(key="pay_undo_yes_card").click().run()
    assert fake_api.payments == [(1, "undo_paid")] and "«Төлсөн»-ийг буцаалаа." in texts(at.success)


def test_card_price_zero_has_no_unpaid_button(fake_api) -> None:
    seed_existing(fake_api)
    set_payment(fake_api, 1, "paid", 0)
    at = open_card()
    assert "Үнэ 0₮ · төлөх зүйлгүй" in html_blocks(at) and pay_buttons(at) == []


def test_card_unpaid_shows_since_and_history_pills(fake_api) -> None:
    seed_existing(fake_api)
    fake_api._add_service(1, {"service_date": "2026-10-01", "odometer_km": 215000, "oil_grade": "10W-40", "liters": 32.0})
    set_payment(fake_api, 1, "paid", 70000)
    set_payment(fake_api, 2, "unpaid", 60000)
    page = html_blocks(open_card())
    service_day = next(s for s in fake_api.services if s["id"] == 2)["service_date"]
    assert logic.service_age_text(service_day) in page                 # 9.16c: the service day + days
    assert "2026-10-11-наас" not in page                               # never the unpaid-since day
    assert "Авлага · 60\u00a0000₮" in page and "Төлсөн · 70\u00a0000₮" in page
    assert page.count('class="pill-st pay"') == 2                     # one per service
    assert "Төлөөгүй" not in page                                     # the old label is gone


def price_field(fake_api, stored: int | None) -> AppTest:
    """The truck card with the price field open; ``stored`` = the price before (None = «Үнэ оруулах»)."""
    seed_existing(fake_api)
    set_payment(fake_api, 1, "pending", stored)
    return click(open_card(), "Үнэ оруулах" if stored is None else "Үнэ засах")


def save_price(at: AppTest, typed: str | None = None) -> AppTest:
    if typed is not None:
        at.text_input(key="pay_price_card").set_value(typed).run()
    return at.button(key="pay_price_save_card").click().run()


@pytest.mark.parametrize("stored", [None, 60000])   # «Үнэ оруулах» / «Үнэ засах»
@pytest.mark.parametrize(("typed", "shown", "sent"), [("555", "555 000₮", 555_000), ("1224", "1 224 000₮", 1_224_000)])
def test_card_price_without_thousands(fake_api, stored, typed, shown, sent) -> None:
    at = price_field(fake_api, stored)
    at.text_input(key="pay_price_card").set_value(typed).run()
    assert f'<div class="price-big">{shown}</div>' in html_blocks(at)
    at = save_price(at)
    assert not at.exception and fake_api.prices == [(1, sent)] and not at.warning


@pytest.mark.parametrize("stored", [5000, 1224, 60000])
def test_card_stored_price_is_not_converted_again(fake_api, stored) -> None:
    """Typed 5 -> 5 000₮ saved. Opening the field and saving without an edit must not make it 5 000 000."""
    at = price_field(fake_api, stored)
    assert f'<div class="price-big">{logic.money_text(stored)}</div>' in html_blocks(at)
    at = save_price(at)
    assert not at.exception and not at.warning and fake_api.prices in ([], [(1, stored)])


def test_card_stored_low_price_can_be_typed_again(fake_api) -> None:
    """An old 1224 is corrected by typing 1224 again."""
    at = save_price(price_field(fake_api, 1224), "1224")
    assert fake_api.prices == [(1, 1_224_000)] and not at.exception


def test_card_low_price_is_asked(fake_api) -> None:
    at = save_price(price_field(fake_api, None), "85000")
    assert "Үнэ 85 000₮ зөв үү?" in texts(at.warning) and fake_api.prices == []
    at.text_input(key="pay_price_card").set_value("86000").run()     # edited: the old question is gone
    assert not at.warning
    at = save_price(at).button(key="pay_price_fix_card").click().run()
    assert not at.warning and fake_api.prices == []
    at = click(save_price(at), "Тийм, 86 000₮")
    assert fake_api.prices == [(1, 86_000)] and not at.warning


def test_card_price_edit(fake_api) -> None:
    seed_existing(fake_api)
    set_payment(fake_api, 1, "unpaid", None)
    at = open_card()
    assert "Үнэ оруулаагүй" in html_blocks(at)
    at = at.button(key="pay_price_open_card").click().run()
    at.text_input(key="pay_price_card").set_value("120000").run()
    at = at.button(key="pay_price_save_card").click().run()
    assert fake_api.prices == [(1, 120000)] and "Үнийг хадгаллаа." in texts(at.success)
    assert "120 000₮" in html_blocks(at)
    at = at.button(key="pay_price_open_card").click().run()
    assert at.text_input(key="pay_price_card").value == "120 000"     # opens with the current price
    at.text_input(key="pay_price_card").set_value("").run()
    at = at.button(key="pay_price_save_card").click().run()
    assert fake_api.prices[-1] == (1, None)


def test_card_price_edit_bad_value_not_sent(fake_api) -> None:
    seed_existing(fake_api)
    set_payment(fake_api, 1, "pending", 1000)
    at = open_card().button(key="pay_price_open_card").click().run()
    at.text_input(key="pay_price_card").set_value("12.5").run()
    at = at.button(key="pay_price_save_card").click().run()
    assert not fake_api.prices and texts(at.error) == [logic.PRICE_NOT_WHOLE]


@pytest.mark.parametrize(("code", "price"), [("not_tracked", 1000), ("price_zero", 0)])
def test_card_409_is_a_friendly_message(fake_api, code, price) -> None:
    seed_existing(fake_api)
    set_payment(fake_api, 1, "pending", 1000)
    at = open_card()
    if code == "not_tracked":
        fake_api.services[0]["payment_status"] = None
    else:
        fake_api.services[0]["price_mnt"] = 0                         # changed elsewhere meanwhile
    at = at.button(key="pay_unpaid_card").click().run()
    assert not at.exception and texts(at.error) == [logic.PAYMENT_CONFLICTS[code]]


# --- dashboard ------------------------------------------------------------------------------

def seed_receivables(fake: FakeApi) -> None:
    """Two trucks with «Авлага»: 0003 ТЕС 90 000₮ (service 2) and 0002 ТЕС 50 000₮ + one without a price."""
    seed_two(fake)
    fake._add_service(1, {"service_date": "2026-10-01", "odometer_km": 215000, "oil_grade": "10W-40",
                          "liters": 32.0, "driver_phone": "88119900"})
    set_payment(fake, 1, "unpaid", 50000)
    set_payment(fake, 3, "unpaid", None)
    set_payment(fake, 2, "unpaid", 90000)


def open_owed(at: AppTest) -> AppTest:
    """Open «Авлагатай машинууд» (what remember_owed stores after a tap on its line) and rerun.
    AppTest cannot click an expander, so the kept value is set."""
    at.session_state["dash_owed_keep"] = True
    return on(at, DASHBOARD).run()


def walk(node):
    """Every element of an AppTest tree, in screen order (top to bottom)."""
    yield node
    for child in getattr(node, "children", {}).values():
        yield from walk(child)


def test_dashboard_receivables_tiles_stay_on_top(fake_api) -> None:
    seed_receivables(fake_api)
    at = run_app(DASHBOARD)
    page = html_blocks(at)
    assert not at.exception and "Төлбөр" in texts(at.subheader)
    assert '<div class="v">140 000<small>₮</small></div><div class="k">Авлага</div>' in page
    assert '<div class="v">3</div><div class="k">Авлагатай үйлчилгээ</div>' in page
    assert "Үнэ оруулаагүй: 1" in page


def test_dashboard_order_tiles_then_table_then_receivables(fake_api) -> None:
    """9.16c: tiles (Машинууд + Төлбөр) -> «Бүх машин» table -> «Авлагатай машинууд» -> due list."""
    seed_receivables(fake_api)
    at = open_owed(run_app(DASHBOARD))  # even open, the list stays below the table
    order = [(type(n).__name__, getattr(n, "key", None) or getattr(n, "value", None)) for n in walk(at.main)]
    names = [name for kind, name in order if kind in ("Subheader", "Dataframe", "Expander") or
             (kind == "Markdown" and isinstance(name, str) and "Сануулах машин" in name)]
    flat = [n if not str(n).startswith("dash_table:") else "table" for n in names]
    flat = ["due" if "Сануулах машин" in str(n) else n for n in flat]
    assert [n for n in flat if n in ("Ажил", "Машинууд", "Төлбөр", "Машин хайх", "table", "dash_owed", "due")] == \
        ["Ажил", "Машинууд", "Төлбөр", "Машин хайх", "table", "dash_owed", "due"]
    # the phone cards (newest first, unchanged) also come before the list
    page = html_blocks(at)
    assert page.index('class="vrow"') < page.index('class="owed-mid"')


def test_dashboard_receivables_collapsed_with_count_and_total(fake_api) -> None:
    seed_receivables(fake_api)
    at = run_app(DASHBOARD)
    (owed,) = [e for e in at.expander if e.label.startswith("Авлагатай")]
    assert owed.label == "Авлагатай машинууд (2) · 140 000₮"
    assert not [b for b in at.button if (b.key or "").startswith("dash_owed_open_")]  # collapsed: no rows
    assert 'class="owed-mid"' not in html_blocks(at) and 'class="call"' not in html_blocks(at)


def test_dashboard_receivables_open_compact_rows(fake_api) -> None:
    """Open: one row per truck, biggest first: plate (tap = history) · amount · since-date · «Залгах».
    No big card (no company / «N үйлчилгээ» lines)."""
    seed_receivables(fake_api)
    at = open_owed(run_app(DASHBOARD))
    assert not at.exception
    rows = [b for b in at.button if (b.key or "").startswith("dash_owed_open_")]
    assert [b.label for b in rows] == ["0003 ТЕС", "0002 ТЕС"]             # biggest amount first
    page = html_blocks(at)
    service_day = next(s for s in fake_api.services if s["id"] == 2)["service_date"]
    assert ('<div class="owed-mid"><span class="amt">90 000₮</span>'
            f'<span class="since">{logic.service_age_text(service_day)}</span></div>') in page
    assert "2026-10-11" not in page                                        # never unpaid_since
    assert '<a class="call" href="tel:88119900">Залгах</a>' in page
    assert "2 үйлчилгээ" not in page and 'class="unpaid"' not in page       # no big cards
    at = at.button(key="dash_owed_open_1").click().run()                    # tap the plate = its history
    assert at.session_state["dash_vid"] == 1
    assert [b.key for b in at.button if (b.key or "").startswith("dash_owed_open_")]  # the list stays open


def test_dashboard_receivables_open_state_kept_for_the_session(fake_api) -> None:
    """Another screen and back: still open (Streamlit drops widget state, the kept copy stays)."""
    seed_receivables(fake_api)
    at = open_owed(run_app(DASHBOARD))
    at = at.switch_page("views/home.py").run()
    at = at.switch_page(DASHBOARD).run()
    assert at.session_state["dash_owed_keep"] is True
    assert [b for b in at.button if (b.key or "").startswith("dash_owed_open_")]


def test_dashboard_receivables_css_fits_a_phone() -> None:
    """390 px (checked for real in tests/test_ui_browser.py, opt-in): a row never wraps or widens the page;
    plate and «Залгах» keep their size, the middle shrinks; every tap target is 44 px."""
    css = (Path(APP).parent / "views" / "dashboard.py").read_text()
    assert '[class*="st-key-owedrow_"] {{flex-wrap: nowrap !important;' in css
    assert '[class*="st-key-owedrow_"] > div {{width: auto !important; min-width: 0;}}' in css
    assert '[class*="st-key-owedrow_"] > div:nth-child(2) {{flex: 1 1 auto;}}' in css
    assert css.count("min-height: 44px") >= 2                          # plate button + «Залгах»


def test_dashboard_table_payment_column(fake_api) -> None:
    """9.16c: «Төлбөр» = the latest service's status + price as a colored pill; empty before 9.16b."""
    seed_two(fake_api)                                   # vehicle 1 = 0002 ТЕС (service 1), 2 = 0003 ТЕС (service 2)
    set_payment(fake_api, 1, "unpaid", 50000)
    at = run_app(DASHBOARD)
    table = at.dataframe[0].value
    cells = dict(zip(table["Дугаар"], table["Төлбөр"]))
    assert list(cells["0002 ТЕС"]) == ["Авлага · 50 000₮"]
    assert cells["0003 ТЕС"] is None                     # old service: empty cell
    column = json.loads(at.dataframe[0].proto.columns)["Төлбөр"]
    assert column["type_config"] == {"type": "multiselect", "options": [   # pill in the «Авлага» badge tint
        {"value": "Авлага · 50 000₮", "color": logic.PAYMENT_COLORS["unpaid"][1]}]}


def test_plates_upper_case_on_dashboard_and_card(fake_api) -> None:
    """9.16c: a plate saved in lower case shows upper case in the table, the phone cards, the «Авлага» rows,
    the dashboard history header and the truck card header. The search sends what was typed."""
    fake_api.add_vehicle("0007 тес", "Говь Тест ХХК", service_date="2026-10-02", odometer_km=1000,
                         oil_grade="15W-40", liters=30.0, driver_phone="99110007")
    set_payment(fake_api, 1, "unpaid", 70000)
    at = run_app(DASHBOARD)
    assert at.dataframe[0].value["Дугаар"].tolist() == ["0007 ТЕС"]
    assert '<span class="plate">0007 ТЕС</span>' in html_blocks(at) and "0007 тес" not in html_blocks(at)
    at = open_owed(at)
    assert [b.label for b in at.button if (b.key or "").startswith("dash_owed_open_")] == ["0007 ТЕС"]
    at = at.button(key="dash_owed_open_1").click().run()
    assert '<span class="plate">0007 ТЕС</span>' in html_blocks(on(at, DASHBOARD).run())  # history header
    at.text_input(key="dash_q").set_value("тес")
    at = click(on(at, DASHBOARD), "Хайх")
    assert fake_api.searches[-1] == "тес" and at.dataframe[0].value["Дугаар"].tolist() == ["0007 ТЕС"]                                     # search unchanged
    assert '<span class="plate lg">0007 ТЕС</span>' in html_blocks(open_card(1))
def test_dashboard_no_receivables(fake_api) -> None:
    seed_two(fake_api)
    at = run_app(DASHBOARD)
    page = html_blocks(at)
    assert "Авлага алга." in page and '<div class="v">0<small>₮</small></div>' in page
    assert "Үнэ оруулаагүй" not in page


def test_dashboard_receivables_error_leaves_the_rest(fake_api) -> None:
    seed_two(fake_api)
    fake_api.receivables_status = 503
    at = run_app(DASHBOARD)
    assert not at.exception and at.error and len(at.dataframe[0].value) == 2


def test_dashboard_payment_filter_always_there(fake_api) -> None:
    seed_two(fake_api)
    at = run_app(DASHBOARD)
    widget = at.selectbox(key="dash_f_payment_status")
    assert widget.options == ["Авлага", "Хүлээгдэж байна", "Төлсөн"]
    at = set_filters(at, payment_status="unpaid")
    assert not at.exception and fake_api.search_params[-1]["payment_status"] == "unpaid"
    assert logic.filters_text("", {"payment_status": "unpaid"}, {}) == "Төлбөр: Авлага"


def test_dashboard_history_has_the_payment_block(fake_api) -> None:
    seed_two(fake_api)
    set_payment(fake_api, 1, "pending", 85000)
    at = on(run_app(DASHBOARD), DASHBOARD).button(key="dash_open_1").click().run()
    assert pay_buttons(at, "dash") == ["Төлсөн", "Авлага"] and "Хүлээгдэж байна · 85\u00a0000₮" in html_blocks(at)
    at = on(at, DASHBOARD).button(key="pay_paid_dash").click().run()
    assert fake_api.payments == [(1, "paid")] and not at.exception


def test_dashboard_history_old_service_no_block(fake_api) -> None:
    seed_two(fake_api)
    at = on(run_app(DASHBOARD), DASHBOARD).button(key="dash_open_1").click().run()
    assert not pay_buttons(at, "dash") and "pill-st pay" not in html_blocks(at)


def test_dashboard_excel_has_price_and_status_but_no_list_phone(fake_api) -> None:
    import io
    from datetime import date

    import openpyxl

    from frontend import export
    seed_two(fake_api)
    fake_api._add_service(1, {"service_date": "2026-10-01", "odometer_km": 215000, "oil_grade": "10W-40",
                              "liters": 32.0})
    set_payment(fake_api, 3, "unpaid", 60000)
    vehicles = fake_api._search("", 1000, None, True).json()["vehicles"]
    sheet = openpyxl.load_workbook(io.BytesIO(export.search_workbook(vehicles, date(2026, 10, 12), "x"))).active
    header = [c.value for c in sheet[export.HEADER_ROW]]
    assert header[-5:] == ["Үйлчилгээний үнэ (₮)", "Фильтр", "Фильтрийн үнэ (₮)", "Нийт (₮)", "Төлбөр"]
    rows = list(sheet.iter_rows(min_row=export.HEADER_ROW + 1, values_only=True))
    assert rows[0][-5:] == (60000, None, None, 60000, "Авлага")                       # newest service first
    assert all(r[-5:] == (None,) * 5 for r in rows[1:])             # old services: empty cells
    cells = " ".join(str(c) for r in rows for c in r if c is not None)
    assert "88119900" not in cells                                   # only the per-service «Утас» column


@pytest.mark.parametrize("width", [390])
def test_payment_rows_fit_a_phone(width) -> None:
    """390 px phone: the payment buttons stay in one row and the badge/price line does not wrap the price."""
    css = common.CSS
    assert '[class*="st-key-pay_btns_"] {flex-wrap: nowrap !important; gap: 8px !important;}' in css
    assert ".st-key-rec_unpaid_btns {flex-wrap: nowrap !important; gap: 8px !important;}" in css
    assert "white-space: nowrap;" in css.split(".payb .amt")[1].split("}")[0]


# --- «Хяналтын самбар» 9.12: period KPIs, segment cards, history below the list ----------------

def scripts(at: AppTest) -> list[str]:
    """Bodies of st.html elements (9.12: the scroll-into-view script)."""
    return [e.proto.body for e in at.get("html")]


def test_dashboard_period_switch_and_kpi_tiles(fake_api) -> None:
    """Default «Өнөөдөр»; switching asks GET /stats/period for that period and shows its 4 numbers."""
    at = run_app(DASHBOARD)
    assert not at.exception
    switch = at.get("button_group")[0]
    assert fake_api.periods == ["today"]
    page = html_blocks(at)
    assert ('<div class="tiles kpi"><div><div class="v">1</div><div class="k">Үйлчилгээ</div></div>'
            '<div><div class="v">0</div><div class="k">Шинэ машин</div></div>'
            '<div><div class="v">30.5<small>л</small></div><div class="k">Литр</div></div>'
            '<div><div class="v">0</div><div class="k">Сануулга илгээсэн</div></div></div>') in page
    assert f'<span class="muted">{TODAY}</span>' in page                     # one day: one date
    assert [o.content for o in switch.proto.options] == ["Өнөөдөр", "Энэ 7 хоног", "Энэ сар"]
    at.session_state["dash_period"] = "month"
    at = on(at, DASHBOARD).run()
    assert fake_api.periods[-1] == "month"
    page = html_blocks(at)
    assert '<div class="v">9</div><div class="k">Үйлчилгээ</div>' in page and "274.5<small>л</small>" in page
    assert f"2026-10-01 – {TODAY}" in page


def test_dashboard_segment_card_filters_the_table(fake_api) -> None:
    """A card tap sends ?segment= and outlines that card; «Бүгд» sends none; «Шүүлтүүр» stays shut."""
    seed_two(fake_api)                                                  # two trucks, 1 service each
    fake_api._add_service(1, {"service_date": "2026-10-01", "odometer_km": 215000, "oil_grade": "10W-40",
                              "liters": 32.0})                          # 0002 ТЕС -> returning
    at = run_app(DASHBOARD)
    assert "segment" not in fake_api.search_params[-1] and len(at.dataframe[0].value) == 2
    assert ".st-key-act_seg_all {outline: 2px solid var(--pri)" in html_blocks(at)   # «Бүгд» picked
    assert at.button(key="dash_seg_all").label == "Бүгд · 7 · сонгосон"
    at = on(at, DASHBOARD).button(key="dash_seg_new").click().run()
    assert fake_api.search_params[-1]["segment"] == "new"
    assert list(at.dataframe[0].value["Дугаар"]) == ["0003 ТЕС"]
    page = html_blocks(at)
    assert ".st-key-act_seg_new {outline" in page and ".st-key-act_seg_all {outline" not in page
    assert at.button(key="dash_seg_new").label.endswith("· сонгосон")
    assert at.expander[0].label == "Шүүлтүүр (1)" and not at.expander[0].proto.expanded  # shut: the card says it
    assert at.selectbox(key="dash_f_segment").value == "new"            # the filter shows the same choice
    at = on(at, DASHBOARD).button(key="dash_seg_all").click().run()
    assert "segment" not in fake_api.search_params[-1] and len(at.dataframe[0].value) == 2


def test_dashboard_returning_only_in_the_filter(fake_api) -> None:
    """«Давтан» has no card: picked in «Шүүлтүүр» it filters, no card is outlined, the panel stays open."""
    seed_two(fake_api)
    fake_api._add_service(1, {"service_date": "2026-10-01", "odometer_km": 215000, "oil_grade": "10W-40",
                              "liters": 32.0})
    at = run_app(DASHBOARD)
    assert "Давтан" in at.selectbox(key="dash_f_segment").options
    at = set_filters(at, segment="returning")
    assert fake_api.search_params[-1]["segment"] == "returning"
    assert list(at.dataframe[0].value["Дугаар"]) == ["0002 ТЕС"]
    assert "{outline: 2px" not in html_blocks(at) and at.expander[0].proto.expanded


def test_dashboard_history_below_the_list_and_scrolled_to_once(fake_api) -> None:
    """9.12: the history is drawn AFTER the list (below it at every width), with a one-time
    scroll-into-view script; the next rerun does not scroll again. A card tap closes the history."""
    seed_two(fake_api)
    at = run_app(DASHBOARD)
    assert scripts(at) == []
    at = on(at, DASHBOARD).button(key="dash_open_1").click().run()
    page = html_blocks(at)
    assert '<table class="hist">' in page and len(at.dataframe[0].value) == 2      # list still there
    assert page.index('class="vrow"') < page.index('<table class="hist">')         # list first, history below
    [script] = scripts(at)
    assert "scrollIntoView" in script and ".st-key-card_dash_history" in script
    at = on(at, DASHBOARD).run()                                                   # any other rerun
    assert '<table class="hist">' in html_blocks(at) and scripts(at) == []
    at = on(at, DASHBOARD).button(key="dash_open_2").click().run()                 # another truck
    assert len(scripts(at)) == 1 and scripts(at)[0] != script                      # a NEW script runs again
    at = on(at, DASHBOARD).button(key="dash_seg_new").click().run()
    assert '<table class="hist">' not in html_blocks(at)


def test_dashboard_segment_named_in_excel_line(fake_api, monkeypatch) -> None:
    from frontend import export
    seen = []
    monkeypatch.setattr(export, "search_workbook", lambda vehicles, today, line: seen.append(line) or b"x")
    seed_two(fake_api)
    on(run_app(DASHBOARD), DASHBOARD).button(key="dash_seg_new").click().run()
    assert seen[-1] == "Сегмент: Шинэ"


def test_dashboard_period_error_keeps_the_rest(fake_api) -> None:
    """An API without /stats/period (older than v0.17): an error in «Ажил», the rest still works."""
    seed_two(fake_api)
    handle = fake_api.handle
    fake_api.handle = lambda r: httpx.Response(404, json={"detail": "Not Found"}) if r.url.path == "/stats/period" else handle(r)
    api_client.set_transport(httpx.MockTransport(lambda r: fake_api.handle(r)))
    at = run_app(DASHBOARD)
    assert not at.exception and texts(at.error) and len(at.dataframe[0].value) == 2
    assert html_blocks(at).count('<div class="tiles kpi">') == 1   # only «Төлбөр»'s (9.16b), not «Ажил»'s


# ---------------------------------------------------------------- task 9.14a-3: km/day on the card + «Км шалгах»

def card_screen(vehicle_id: int) -> AppTest:
    """The card screen for this truck (as if opened from the search)."""
    at = AppTest.from_file(APP, default_timeout=10).run()
    at.session_state[common.CARD_ID] = vehicle_id
    return at.switch_page(CARD).run()


def km_form_screen(vehicle_id: int) -> AppTest:
    """The card with the km form open, as «Км шалгах» -> «Хариу бүртгэх» leaves it (9.14a-3b: the card
    itself has no «Км бүртгэх» button)."""
    at = AppTest.from_file(APP, default_timeout=10).run()
    at.session_state[common.CARD_ID] = vehicle_id
    at.session_state[common.KM_FORM] = vehicle_id
    return at.switch_page(CARD).run()


PACE_SERVICES = {"unit": "km", "rate_per_day": 286.6, "source": "services", "reading_value": None,
                 "reading_date": None, "interval_km": 15000, "next_due_date": "2026-10-01",
                 "reminder_on": "2026-09-26", "basis": "pace", "km_check_on": None}


def test_card_pace_in_title_and_km_big(fake_api) -> None:
    """9.14a-3b: «Км бүртгэл · 287 км/өдөр»; the target km big, «~2026-10-01» small; no «Км/өдөр» row."""
    vid = seed_existing(fake_api)["id"]
    fake_api.paces[vid] = PACE_SERVICES
    at = card_screen(vid)
    page = html_blocks(at)
    assert texts(at.subheader)[0] == "Км бүртгэл · 287 км/өдөр"
    assert '<div class="pc-big">215\u00a0000\u00a0км <span>~2026-10-01</span></div>' in page
    assert "<span class=\"k\">Км/өдөр</span>" not in page


def test_card_without_pace_no_km_button_no_route(fake_api) -> None:
    """9.14a-3b: no pace -> «· Мэдээлэл алга» and no date; no «Км бүртгэх» button; no «Чиглэл» (D-111),
    not in the fact rows nor in the history lines, even for an old record that has one."""
    vid = seed_existing(fake_api)["id"]                                 # an old record with a list destination
    where = logic.service_destination_text(fake_api.services[0])
    assert where != logic.NOT_GIVEN
    at = card_screen(vid)
    page = html_blocks(at)
    assert texts(at.subheader)[0] == "Км бүртгэл · Мэдээлэл алга"
    assert '<div class="pc-big">215\u00a0000\u00a0км</div>' in page
    assert "Км бүртгэх" not in [b.label for b in at.button] and not at.number_input
    assert "Чиглэл" not in page and where not in page


def test_mine_truck_hours_per_day_no_target(fake_api) -> None:
    vid = fake_api.add_vehicle("HT-12", "Уурхай ХХК", identifier_type="fleet_no", engine_hours=12980.5,
                               oil_grade="15W-40", liters=90.0, service_date="2026-08-25")["id"]
    fake_api.paces[vid] = {**PACE_SERVICES, "unit": "hours", "rate_per_day": 8.72, "next_due_date": None,
                           "reminder_on": None, "basis": None, "interval_km": None}
    at = card_screen(vid)
    assert texts(at.subheader)[0] == "Км бүртгэл · 8.7 цаг/өдөр"
    assert "Дараагийн тос солилт" not in html_blocks(at)


def test_readings_list_flag_reason_and_undo(fake_api) -> None:
    vid = seed_existing(fake_api)["id"]
    fake_api.readings = [
        {"id": 1, "vehicle_id": vid, "service_id": 1, "unit": "km", "value": 200000.0, "reading_date": "2026-09-01",
         "source": "service", "status": "ok", "flag_reason": None, "rate_per_day": None, "created_at": "x"},
        {"id": 2, "vehicle_id": vid, "service_id": 1, "unit": "km", "value": 900000.0, "reading_date": "2026-10-02",
         "source": "manual", "status": "flagged", "flag_reason": "too_fast", "rate_per_day": 23333.3, "created_at": "x"},
    ]
    at = card_screen(vid)
    page = html_blocks(at)
    assert "2026-10-02 · 900 000 км · Жолоочийн хариу" in page and "2026-09-01 · 200 000 км · Тос солилт" in page
    assert "Өдөрт 1 200 км-ээс их — тооцоонд ашиглахгүй" in page
    undo = [b for b in at.button if b.label == "Буцаах"]
    assert [b.key for b in undo] == ["km_undo_2"]                     # only the typed-in one
    at = undo[0].click().run()
    assert [r["id"] for r in fake_api.readings] == [1] and "Бүртгэлийг буцаалаа." in texts(at.success)


def test_km_entry_confirm_then_save(fake_api) -> None:
    """Km form -> km + date -> «Үргэлжлүүлэх» shows the API's preview, nothing stored -> «Хадгалах»."""
    vid = seed_existing(fake_api)["id"]
    at = km_form_screen(vid)
    assert at.number_input(key="km_value").label == "Одоогийн км"
    at.number_input(key="km_value").set_value(216000)
    at.date_input(key="km_date").set_value(date(2026, 10, 11))
    at = click(at.run(), "Үргэлжлүүлэх")
    assert fake_api.previews == [{"value": 216000, "reading_date": "2026-10-11"}] and fake_api.readings == []
    page = html_blocks(at)
    assert "2026-10-11 · 216 000 км" in page
    assert "<span class=\"k\">Км/өдөр</span><span class=\"v\">400</span>" in page
    assert "<span class=\"k\">Дараагийн солилт</span><span class=\"v\">~2026-11-20</span>" in page
    assert "<span class=\"k\">Сануулга</span><span class=\"v\">2026-11-15</span>" in page
    at = click(at, "Хадгалах")
    assert [(r["value"], r["reading_date"]) for r in fake_api.readings] == [(216000, "2026-10-11")]
    assert "Хадгаллаа · Км/өдөр: 400" in texts(at.success)
    assert not at.number_input                                          # form closed
    assert texts(at.subheader)[0] == "Км бүртгэл · 400 км/өдөр"


def test_km_entry_flagged_warns_and_edit_keeps_the_value(fake_api) -> None:
    vid = seed_existing(fake_api)["id"]
    at = km_form_screen(vid)
    at.number_input(key="km_value").set_value(199000)
    at.date_input(key="km_date").set_value(date(2026, 10, 11))
    at = click(at.run(), "Үргэлжлүүлэх")
    assert any("Өмнөхөөс бага буюу тэнцүү — тооцоонд ашиглахгүй" in w for w in texts(at.warning))
    at = click(at, "Засах")
    assert at.number_input(key="km_value").value == 199000 and fake_api.readings == []
    assert at.date_input(key="km_date").value == date(2026, 10, 11)
    assert texts(at.warning) == [] and not at.exception                # no session-state warning


def test_km_entry_needs_a_value_and_shows_api_errors(fake_api) -> None:
    vid = seed_existing(fake_api)["id"]
    at = click(km_form_screen(vid), "Үргэлжлүүлэх")
    assert "Одоогийн км-ийг оруулна уу." in texts(at.error) and fake_api.previews == []
    at.number_input(key="km_value").set_value(216000)
    at.date_input(key="km_date").set_value(date(2026, 9, 1))           # the service's own day
    at = click(at.run(), "Үргэлжлүүлэх")
    assert "Огноо нь сүүлийн тос солилтоос хойш байх ёстой." in texts(at.error)
    at = click(at, "Болих")
    assert not at.number_input


def km_check(service_id: int, plate: str, phone: str | None = "99110003") -> dict:
    """A GET /km-checks/due item (contract v0.18)."""
    return {"service_id": service_id, "vehicle_id": service_id, "identifier_type": "plate", "identifier": plate,
            "plate_normalized": plate.replace(" ", ""), "company": "Туршилт ХХК", "phone": phone,
            "driver_name": "Км Д.", "last_change_date": "2026-09-01", "odometer_km": 100000, "days_since": 41,
            "check_on": "2026-10-05", "reminder_on": "2026-11-15", "segment": "new",
            "message_mn": f"Сайн байна уу! {plate} машины тосыг 2026.09.01-нд солиулсан. Одоогийн км-ээ хариу бичнэ үү."}


def test_reminders_switch_counts_and_km_rows(fake_api) -> None:
    fake_api.reminders = [reminder(1, "0001 ТЕС")]
    fake_api.km_checks = [km_check(5, "0005 ТЕС"), km_check(6, "0006 ТЕС", phone=None)]
    at = run_app(REMINDERS)
    switch = at.segmented_control(key="rem_tab")
    assert [o.content for o in switch.proto.options] == ["Сануулга (1)", "Км шалгах (2)", "Шалгах (0)"]
    assert texts(at.subheader)[0] == "Өнөөдрийн дараалал (1)"         # reminders by default
    at = switch.set_value("km").run()
    assert texts(at.subheader)[0] == "Км асуух (2)"
    page = html_blocks(at)
    assert '<span class="plate">0005 ТЕС</span>' in page and "Км асуух</span>" in page
    assert "41 хоногийн өмнө · 9911 0003" in page and "утасгүй" in page
    sms = [b for b in at.get("link_button") if b.proto.label == "SMS илгээх"]
    assert len(sms) == 1 and sms[0].proto.url.startswith("sms:99110003?&body=") and "%D0%9E%D0%B4" in sms[0].proto.url
    assert "Viber-ээр илгээх" not in [b.proto.label for b in at.get("link_button")]


def flagged_reading(rid: int, plate: str, phone: str | None = "99110005") -> dict:
    """A GET /readings/flagged item (contract v0.21)."""
    return {"reading_id": rid, "vehicle_id": rid, "identifier_type": "plate", "identifier": plate,
            "company": "Туршилт ХХК", "unit": "km", "value": 112000.0, "reading_date": "2026-10-11",
            "flag_reason": "plate_mismatch", "phone": phone, "driver_name": "Мсж Д.",
            "created_at": f"{TODAY}T10:00:00+08:00"}


def test_flagged_tab_rows_call_and_checked(fake_api) -> None:
    """9.15a-3: «Шалгах (N)» lists flagged Messenger readings; «Шалгасан» hides one."""
    fake_api.flagged = [flagged_reading(41, "9988 НАА"), flagged_reading(42, "1235 УБА", phone=None)]
    at = run_app(REMINDERS)
    switch = at.segmented_control(key="rem_tab")
    assert [o.content for o in switch.proto.options][2] == "Шалгах (2)"
    at = switch.set_value("chk").run()
    assert texts(at.subheader)[0] == "Шалгах км (2)"
    page = html_blocks(at)
    assert '<span class="plate">9988 НАА</span>' in page and "Дугаар таарахгүй</span>" in page
    assert "112\u00a0000\u00a0км\u00a0·\u00a02026-10-11 · 9911\u00a00005" in page and "утасгүй" in page
    calls = [b.proto.url for b in at.get("link_button") if b.proto.label == "Залгах"]
    assert calls == ["tel:99110005"]                                     # no phone -> no «Залгах»
    at = at.button(key="chk_done_41").click().run()
    assert any("Шалгасан гэж тэмдэглэлээ" in t for t in texts(at.success))
    assert texts(at.subheader)[0] == "Шалгах км (1)" and "9988 НАА" not in html_blocks(at)


def test_flagged_tab_older_api_shows_zero(fake_api) -> None:
    fake_api.flagged = None                                              # API before 9.15a-3: 404
    at = run_app(REMINDERS)
    assert [o.content for o in at.segmented_control(key="rem_tab").proto.options][2] == "Шалгах (0)"
    assert not at.error


def test_km_check_sent_and_stop_list(fake_api) -> None:
    fake_api.km_checks = [km_check(5, "0005 ТЕС"), km_check(6, "0006 ТЕС", phone="99110004")]
    at = run_app(REMINDERS)
    at = at.segmented_control(key="rem_tab").set_value("km").run()
    at = at.button(key="km_sent_5").click().run()
    assert 5 in fake_api.km_sent and fake_api.sent == {}                # a km check, not a reminder
    assert any("Км асуусан гэж тэмдэглэлээ" in t for t in texts(at.success))
    assert texts(at.subheader)[0] == "Км асуух (1)"
    at = at.button(key="km_stop_6").click().run()
    assert "9911 0004 утсанд дахиж илгээхгүй юу?" in html_blocks(at)
    at = at.button(key="km_stop_yes_6").click().run()
    assert fake_api.stops == ["99110004"] and texts(at.subheader)[0] == "Км асуух (0)"


def test_km_check_reply_opens_the_card_form(fake_api) -> None:
    vid = seed_existing(fake_api)["id"]
    fake_api.km_checks = [km_check(vid, "0002 ТЕС")]
    at = run_app(REMINDERS)
    at = at.segmented_control(key="rem_tab").set_value("km").run()
    at = at.button(key=f"km_reply_{vid}").click().run()
    assert texts(at.title) == ["Машины карт"]
    assert at.number_input(key="km_value").label == "Одоогийн км"     # the km form already open


# --- Airtable task 2: «Спидометр ажиллахгүй» ------------------------------------------------

BROKEN = "Спидометр ажиллахгүй"


def seed_broken(fake: FakeApi, *kms: int | None) -> dict:
    """0002 ТЕС (200 000 km on 09-01), then one service per value, a month apart (None = broken odometer)."""
    vehicle = seed_existing(fake)
    for month, km in enumerate(kms, start=10):
        fake._add_service(vehicle["id"], {"oil_grade": "10W-40", "liters": 32.0, "driver_phone": "99110002", "odometer_km": km,
                                          "odometer_broken": km is None, "service_date": f"2026-{month}-01"})
    return vehicle


def test_broken_tick_saves_without_km(fake_api) -> None:
    """Also when a made-up km was typed first: it is neither sent nor in the way."""
    at = fill_new_vehicle(to_form(run_app(RECORD), "1234 УБА"))
    at.number_input(key="f_odometer_km").set_value(1111111).run()
    assert at.checkbox(key="f_odometer_broken").value is False
    at.checkbox(key="f_odometer_broken").check().run()
    assert at.number_input(key="f_odometer_km").disabled and "бодит биш" not in html_blocks(at)
    at = click(at, "Хадгалах")
    body = fake_api.posts[-1][0]
    assert step(at) == "success" and body["odometer_broken"] is True
    assert "odometer_km" not in body and "odometer_replaced" not in body


def test_no_tick_no_km_is_still_an_error(fake_api) -> None:
    seed_existing(fake_api)
    at = click(to_form(run_app(RECORD), "0002 ТЕС"), "Хадгалах")
    assert any("Гүйлт (км)" in t for t in texts(at.error)) and fake_api.posts == []


def test_broken_tick_prefilled_and_can_be_unticked(fake_api) -> None:
    """Repaired: untick, type a km; it is compared with the last REAL km (200 000), not with the broken visit."""
    seed_broken(fake_api, None)
    at = to_form(run_app(RECORD), "0002 ТЕС")
    assert at.checkbox(key="f_odometer_broken").value is True and at.number_input(key="f_odometer_km").disabled
    at.checkbox(key="f_odometer_broken").uncheck().run()
    assert not at.number_input(key="f_odometer_km").disabled
    at.number_input(key="f_odometer_km").set_value(150000).run()
    assert "Өмнөх км 200 000 байсан" in html_blocks(at)
    at = click(at, "Хадгалах")
    assert fake_api.posts == [] and any("200 000" in t for t in texts(at.warning))
    at.number_input(key="f_odometer_km").set_value(215000).run()
    at = click(at, "Хадгалах")
    body = fake_api.posts[-1][0]
    assert body["odometer_km"] == 215000 and "odometer_broken" not in body and "odometer_replaced" not in body


def test_broken_then_replaced(fake_api) -> None:
    seed_broken(fake_api, None)
    at = to_form(run_app(RECORD), "0002 ТЕС")
    at.checkbox(key="f_odometer_broken").uncheck().run()
    at.number_input(key="f_odometer_km").set_value(5000).run()
    at = click(click(at, "Хадгалах"), "Тоолуур солисон")
    body = fake_api.posts[-1][0]
    assert (body["odometer_km"], body["odometer_replaced"]) == (5000, True)


def test_km_not_compared_with_an_old_fake_km(fake_api) -> None:
    """Before the cleanup: the last service still holds 1111111 -> compared with 200 000."""
    seed_broken(fake_api, 1111111)
    at = to_form(run_app(RECORD), "0002 ТЕС")
    at.number_input(key="f_odometer_km").set_value(215000).run()
    at = click(at, "Хадгалах")
    assert step(at) == "success" and "odometer_replaced" not in fake_api.posts[-1][0]


def test_tick_closes_an_open_km_question(fake_api) -> None:
    seed_existing(fake_api)
    at = to_form(run_app(RECORD), "0002 ТЕС")
    at.number_input(key="f_odometer_km").set_value(5000).run()
    at = click(at, "Хадгалах")
    at.checkbox(key="f_odometer_broken").check().run()
    assert not texts(at.warning)
    at = click(at, "Хадгалах")
    assert step(at) == "success" and fake_api.posts[-1][0]["odometer_broken"] is True


def test_tick_not_carried_to_the_next_truck(fake_api) -> None:
    seed_broken(fake_api, None)
    at = click(to_form(run_app(RECORD), "0002 ТЕС"), "Хадгалах")
    assert fake_api.posts[-1][0]["odometer_broken"] is True
    at = to_form(click(on(at, RECORD), "Дараагийн машин"), "1234 УБА")
    assert at.checkbox(key="f_odometer_broken").value is False


def test_card_and_dashboard_of_a_broken_truck(fake_api) -> None:
    seed_broken(fake_api, None)
    at = open_card()
    assert not at.exception and html_blocks(at).count(BROKEN) >= 2     # history + the km block
    at.session_state[common.KM_FORM] = 1                               # an old link to the km form
    at = on(at, CARD).run()
    assert not at.exception and not [n for n in at.number_input if n.label == "Одоогийн км"]
    assert not run_app(DASHBOARD).exception


# --- «Км зөв үү?»: more than 1 500 km a day ---------------------------------------------------

FAST_KM = 2_900_000   # from 200 000 km on 2026-09-01: over 1 500 km a day until the year 2031


def fast_km_asked(fake: FakeApi) -> AppTest:
    seed_existing(fake)
    at = to_form(run_app(RECORD), "0002 ТЕС")
    at.number_input(key="f_odometer_km").set_value(FAST_KM).run()
    at = click(at, "Хадгалах")
    assert any("Км зөв үү?" in t for t in texts(at.warning)) and fake.posts == []
    return at


def test_fast_km_saved_only_after_confirmation(fake_api) -> None:
    at = click(fast_km_asked(fake_api), "Тийм, 2 900 000 км")
    body = fake_api.posts[-1][0]
    assert step(at) == "success" and body["odometer_km"] == FAST_KM and "odometer_replaced" not in body


def test_fast_km_corrected(fake_api) -> None:
    at = click(fast_km_asked(fake_api), "Гүйлтээ засах")
    assert not texts(at.warning) and fake_api.posts == []
    at.number_input(key="f_odometer_km").set_value(215000).run()
    at = click(at, "Хадгалах")
    assert step(at) == "success" and fake_api.posts[-1][0]["odometer_km"] == 215000


def test_fast_km_answer_counts_for_that_km_only_then_price_asked(fake_api) -> None:
    at = fast_km_asked(fake_api)
    at.text_input(key="f_price_mnt").set_value("85000").run()
    at = click(at, "Тийм, 2 900 000 км")
    assert "Үнэ 85 000₮ зөв үү?" in texts(at.warning)
    at.number_input(key="f_odometer_km").set_value(FAST_KM + 10).run()
    at = click(at, "Тийм, 85 000₮")
    assert any("Км зөв үү?" in t for t in texts(at.warning)) and fake_api.posts == []
    at = click(at, "Тийм, 2 900 010 км")
    assert len(fake_api.posts) == 1 and fake_api.posts[0][0]["price_mnt"] == 85_000


# --- Airtable task 3: who pays ----------------------------------------------------------------

CONTRACT = {"id": 901, "name": "Тест Гэрээт ХХК"}


def known_truck_form(fake: FakeApi, price: str | None = "150000", paid: str | None = None) -> AppTest:
    """The form of a known truck (last phone 99110002) with a km and a price that raise no question."""
    seed_existing(fake)
    at = to_form(run_app(RECORD), "0002 ТЕС", paid=None)
    at.number_input(key="f_odometer_km").set_value(215000)
    if price is not None:
        at.text_input(key="f_price_mnt").set_value(price)
    at.run()
    return choose_paid(at, paid) if paid else at


def keys(elements) -> set[str]:
    return {e.key for e in elements}


def fill_company(at: AppTest) -> AppTest:
    at.segmented_control(key="f_payer").set_value("company").run()
    at.selectbox(key="f_payer_company_id").set_value(901)
    at.text_input(key="f_approved_by_name").set_value("Туршилт Б.")
    at.text_input(key="f_approved_by_position").set_value("Менежер")
    at.text_input(key="f_approved_by_phone").set_value("9911 0003")
    return at.run()


def test_browser_is_told_that_the_driver_pays(fake_api) -> None:
    """A value set in an earlier run than the first draw never reaches the browser: nothing looked chosen
    and the next click answered «Хэн төлөхийг сонгоно уу.» (found in a real browser)."""
    at = known_truck_form(fake_api, paid="unpaid")
    sent = at.segmented_control(key="f_payer").proto
    assert sent.set_value and list(sent.raw_values) == ["Жолооч"]


def test_a_redraw_never_clears_a_choice_in_the_browser(fake_api) -> None:
    """Writing None on every redraw reached the browser after a quick tap and cleared it (found in a real browser)."""
    fake_api.contracts = [CONTRACT]
    at = known_truck_form(fake_api).run()
    assert not at.segmented_control(key="f_paid").proto.set_value
    at = choose_paid(at, "unpaid")
    at.segmented_control(key="f_payer").set_value("company").run()
    at.run()
    assert not at.selectbox(key="f_payer_company_id").proto.set_value
    at.segmented_control(key="f_payer").set_value(None).run()
    at.run()
    assert not at.segmented_control(key="f_payer").proto.set_value


def test_payment_must_be_chosen(fake_api) -> None:
    at = known_truck_form(fake_api)
    choice = at.segmented_control(key="f_paid")
    assert choice.value is None and choice.options == ["Төлсөн", "Төлөөгүй"]
    assert logic.PARTLY_PAID in html_blocks(at)
    at = click(at, "Хадгалах")
    assert logic.CHOOSE_PAID in texts(at.error) and fake_api.posts == []


def test_unpaid_needs_a_phone_and_keeps_the_form(fake_api) -> None:
    at = known_truck_form(fake_api, paid="unpaid")
    assert at.text_input(key="f_driver_phone").value == "99110002" and "өмнөх үйлчилгээнээс бөглөгдсөн" in html_blocks(at)
    at.text_input(key="f_driver_phone").set_value("").run()
    at = click(at, "Хадгалах")
    assert PHONE_NEEDED in texts(at.error) and fake_api.posts == []
    at.text_input(key="f_driver_phone").set_value("99999999").run()
    assert PHONE_WRONG in html_blocks(at)
    at = click(at, "Хадгалах")
    assert texts(at.error) == [PHONE_WRONG] and fake_api.posts == []
    at.text_input(key="f_driver_phone").set_value("9911 0001")  # typed and saved in one go
    at = click(at, "Хадгалах")
    body = fake_api.posts[-1][0]
    assert step(at) == "success" and (body["driver_phone"], body["price_mnt"]) == ("9911 0001", 150000)
    assert "paid" not in body and "payer" not in body
    assert "Төлөгч: Жолооч" in html_blocks(at)


def test_every_new_text_field_is_sent_while_typing(fake_api) -> None:
    fake_api.contracts = [CONTRACT]
    at = fill_company(known_truck_form(fake_api, paid="unpaid"))
    for key in ("f_driver_phone", "f_approved_by_name", "f_approved_by_position", "f_approved_by_phone"):
        assert at.text_input(key=key).proto.live_debounce_ms == 100, key


def test_paid_needs_no_phone(fake_api) -> None:
    at = known_truck_form(fake_api, paid="paid")
    assert not {"f_payer"} & keys(at.segmented_control)
    at.text_input(key="f_driver_phone").set_value("").run()
    assert "Төлсөн · 150 000₮" in html_blocks(at)
    at = click(at, "Хадгалах")
    body = fake_api.posts[-1][0]
    assert body["paid"] is True and "driver_phone" not in body
    assert "Үнэ: 150 000₮ · Төлсөн" in html_blocks(at) and "Төлөгч" not in html_blocks(at)


def test_free_job_is_not_asked(fake_api) -> None:
    at = known_truck_form(fake_api, price="0")
    assert "f_paid" not in keys(at.segmented_control) and "Үнэгүй · 0₮" in html_blocks(at)
    at.text_input(key="f_driver_phone").set_value("").run()
    at = click(at, "Хадгалах")
    assert step(at) == "success" and "paid" not in fake_api.posts[-1][0]


def test_no_price_offers_only_unpaid(fake_api) -> None:
    at = known_truck_form(fake_api, price=None)
    assert at.segmented_control(key="f_paid").options == ["Төлөөгүй"] and logic.NO_PRICE_NO_PAID in html_blocks(at)
    # «Төлсөн» chosen first, then the price is removed: the answer goes too
    at.text_input(key="f_price_mnt").set_value("150000").run()
    at = choose_paid(at, "paid")
    at.text_input(key="f_price_mnt").set_value("").run()
    assert not at.exception and at.segmented_control(key="f_paid").value is None
    at = click(at, "Хадгалах")
    assert logic.CHOOSE_PAID in texts(at.error) and fake_api.posts == []


def test_company_only_with_a_contract(fake_api) -> None:
    at = known_truck_form(fake_api, paid="unpaid")
    assert at.segmented_control(key="f_payer").options == ["Жолооч"]


def test_company_pays(fake_api) -> None:
    fake_api.contracts = [CONTRACT]
    at = known_truck_form(fake_api, paid="unpaid")
    payer = at.segmented_control(key="f_payer")
    assert (payer.value, payer.options) == ("driver", ["Жолооч", "Компани"])
    assert "Жолооч төлнө · 9911 0002 · 150 000₮" in html_blocks(at) and logic.PAYER_IS_FINAL in html_blocks(at)
    payer.set_value("company").run()
    assert at.selectbox(key="f_payer_company_id").options == ["Тест Гэрээт ХХК"]
    at = click(at, "Хадгалах")
    assert {logic.CHOOSE_PAID} & set(texts(at.error)) == set() and APPROVER_NEEDED in texts(at.error)
    at = fill_company(at)
    assert "Тест Гэрээт ХХК төлнө · 150 000₮ · баталсан: Туршилт Б." in html_blocks(at)
    at = click(at, "Хадгалах")
    body = fake_api.posts[-1][0]
    assert {k: body[k] for k in ("payer", "payer_company_id", "approved_by_name", "approved_by_position",
                                 "approved_by_phone", "driver_phone")} == {
        "payer": "company", "payer_company_id": 901, "approved_by_name": "Туршилт Б.",
        "approved_by_position": "Менежер", "approved_by_phone": "9911 0003", "driver_phone": "99110002"}
    assert "Төлөгч: Компани · Тест Гэрээт ХХК" in html_blocks(at)


@pytest.mark.parametrize("back_to", ["driver", "paid"])
def test_company_fields_not_sent_after_changing_back(fake_api, back_to: str) -> None:
    fake_api.contracts = [CONTRACT]
    at = fill_company(known_truck_form(fake_api, paid="unpaid"))
    at = choose_paid(at, "paid") if back_to == "paid" else at.segmented_control(key="f_payer").set_value("driver").run()
    at = click(at, "Хадгалах")
    body = fake_api.posts[-1][0]
    assert step(at) == "success" and not {k for k in body if k.startswith(("payer", "approved"))}


def test_contract_ends_while_the_form_is_open(fake_api) -> None:
    """The API refuses; the driver is never made the payer silently, and the typed values stay."""
    fake_api.contracts = [CONTRACT]
    at = fill_company(known_truck_form(fake_api, paid="unpaid"))
    fake_api.contracts = []
    at = click(at, "Хадгалах")
    assert NO_CONTRACT in texts(at.error) and step(at) == "form" and not at.exception
    assert at.segmented_control(key="f_payer").value is None
    at = click(at, "Хадгалах")
    assert logic.CHOOSE_PAYER in texts(at.error)
    assert at.number_input(key="f_odometer_km").value == 215000 and len(fake_api.services) == 1


def test_company_list_not_loaded(fake_api) -> None:
    fake_api.contracts = None
    at = known_truck_form(fake_api, paid="unpaid")
    assert logic.COMPANIES_NOT_LOADED in html_blocks(at)
    assert step(click(at, "Хадгалах")) == "success"  # the driver can still pay


def test_payment_answers_survive_the_other_questions(fake_api) -> None:
    fake_api.contracts = [CONTRACT]
    at = fill_company(known_truck_form(fake_api, price="85000", paid="unpaid"))
    at.number_input(key="f_odometer_km").set_value(5000).run()
    at = click(click(click(at, "Хадгалах"), "Тоолуур солисон"), "Тийм, 85 000₮")
    assert step(at) == "success" and fake_api.posts[-1][0]["payer_company_id"] == 901


def test_choice_not_carried_to_the_next_truck(fake_api) -> None:
    fake_api.contracts = [CONTRACT]
    at = click(fill_company(known_truck_form(fake_api, paid="unpaid")), "Хадгалах")
    at = to_form(click(on(at, RECORD), "Дараагийн машин"), "1234 УБА", paid=None)
    assert at.segmented_control(key="f_paid").value is None
    at = choose_paid(at, "unpaid")
    assert at.segmented_control(key="f_payer").value == "driver"


def test_photo_layout_shows_the_phone_when_unpaid(fake_api, phone) -> None:
    """«Машин танигдлаа»: the phone leaves the closed «Тос, жолооч өөрчлөх» part."""
    seed_existing(fake_api)
    fake_api.recognize = (200, RECOGNIZED)
    at = click(phone(run_app(RECORD), tiny_jpeg()), "Үйлчилгээ бүртгэх")
    assert "f_driver_phone" in keys(at.expander[0].text_input)
    at = choose_paid(at, "unpaid")
    assert "f_driver_phone" not in keys(at.expander[0].text_input)
    assert at.text_input(key="f_driver_phone").value == "99110002"


def paid_without_phone(fake: FakeApi, **extra: Any) -> dict:
    """A truck whose latest service is new, paid, and has no phone."""
    vehicle = fake.add_vehicle("0002 ТЕС", "Тест", service_date="2026-10-01", odometer_km=200000, oil_grade="10W-40",
                               liters=32.0, payer="driver")
    fake.services[-1].update({"price_mnt": 80000, "payment_status": "paid", "paid_at": f"{TODAY}T15:20:00+08:00",
                              "unpaid_since": None, "amount_due": None, **extra})
    return vehicle


def undo_button(at: AppTest) -> AppTest:
    """The payment block's «Буцаах» (the header has a button with the same words)."""
    return on(at, CARD).button(key="pay_undo_paid_card").click().run()


def test_undo_paid_asks_for_the_phone(fake_api) -> None:
    paid_without_phone(fake_api)
    at = undo_button(open_card())
    at = click(on(at, CARD), "Тийм, буцаах")
    assert PHONE_NEEDED in texts(at.error) and fake_api.payments == []
    at.text_input(key="pay_phone_card").set_value("99999999")
    at = click(on(at, CARD), "Хадгалах")
    assert PHONE_WRONG in texts(at.error) and fake_api.payments == []
    at.text_input(key="pay_phone_card").set_value("9911 0001")
    at = click(on(at, CARD), "Хадгалах")
    assert fake_api.payments == [(1, "undo_paid")] and fake_api.services[0]["driver_phone"] == "99110001"
    assert "pay_phone_card" not in keys(at.text_input)


def test_price_of_a_free_job_asks_for_the_phone(fake_api) -> None:
    paid_without_phone(fake_api, price_mnt=0, paid_at=None)
    at = open_card()
    at = click(on(at, CARD), "Үнэ засах")
    at.text_input(key="pay_price_card").set_value("555").run()
    at = click(on(at, CARD), "Хадгалах")
    assert PHONE_NEEDED in texts(at.error) and fake_api.prices == []
    at.text_input(key="pay_phone_card").set_value("99110001")
    at = click(on(at, CARD), "Хадгалах")
    assert fake_api.prices == [(1, 555_000)]  # converted once


def test_card_and_dashboard_show_the_company(fake_api) -> None:
    paid_without_phone(
        fake_api, payment_status="unpaid", paid_at=None, amount_due=80000, driver_phone="99110001", payer="company",
        payer_company=CONTRACT, approved_by_name="Туршилт Б.", approved_by_position="Менежер", approved_by_phone="99110003")
    who = "Төлөгч: Компани · Тест Гэрээт ХХК · баталсан: Туршилт Б. (Менежер) 9911 0003"
    assert html_blocks(open_card()).count(who) == 2  # the payment block and the history
    assert "80 000₮ · Төлөгч: Тест Гэрээт ХХК" in html_blocks(manual(run_app(RECORD), "0002 ТЕС"))
    page = html_blocks(open_owed(run_app(DASHBOARD)))
    assert "Төлөгч: Тест Гэрээт ХХК · баталсан: Туршилт Б." in page
    assert 'href="tel:99110001"' in page and 'href="tel:99110003"' in page


def test_old_service_shows_no_payer(fake_api) -> None:
    paid_without_phone(fake_api, payer=None)
    at = open_card()
    assert "Төлөгч" not in html_blocks(at)
    click(on(undo_button(at), CARD), "Тийм, буцаах")
    assert fake_api.payments == [(1, "undo_paid")]


# --- a new service is never «Төлсөн» without a price ------------------------------------------


def unpaid_no_price(fake: FakeApi, **extra: Any) -> dict:
    """A truck whose latest service is new, «Авлага», and has no price."""
    return paid_without_phone(fake, **{"price_mnt": None, "payment_status": "unpaid", "paid_at": None,
                                       "driver_phone": "99110001", **extra})


def test_card_paid_asks_for_the_price_first(fake_api) -> None:
    unpaid_no_price(fake_api)
    at = on(open_card(), CARD).button(key="pay_paid_card").click().run()
    assert PRICE_NEEDED in texts(at.error) and logic.PRICE_THEN_PAID in html_blocks(at)
    assert fake_api.payments == [] and pay_buttons(at) == []           # only the price is asked now
    at = save_price(on(at, CARD))                                      # still empty: nothing is cleared or paid
    assert PRICE_NEEDED in texts(at.error) and fake_api.prices == fake_api.payments == []
    at = save_price(on(at, CARD), "555")
    assert fake_api.prices == [(1, 555_000)] and fake_api.payments == [(1, "paid")]
    assert logic.PAYMENT_DONE["paid"] in texts(at.success) and pay_buttons(at) == ["Буцаах"]
    assert "pay_price_card" not in keys(at.text_input)


def test_card_price_first_keeps_the_low_price_question(fake_api) -> None:
    unpaid_no_price(fake_api)
    at = on(open_card(), CARD).button(key="pay_paid_card").click().run()
    at = save_price(on(at, CARD), "85000")
    assert fake_api.prices == fake_api.payments == [] and at.warning
    on(at, CARD).button(key="pay_price_ok_card").click().run()
    assert fake_api.prices == [(1, 85_000)] and fake_api.payments == [(1, "paid")]


def test_card_price_first_cancel_and_free_job(fake_api) -> None:
    unpaid_no_price(fake_api)
    at = on(open_card(), CARD).button(key="pay_paid_card").click().run()
    at = on(at, CARD).button(key="pay_price_cancel_card").click().run()
    assert pay_buttons(at) == ["Төлсөн"] and fake_api.prices == fake_api.payments == []
    at = on(at, CARD).button(key="pay_paid_card").click().run()
    at = save_price(on(at, CARD), "0")                                 # free: «Төлсөн» by itself
    assert fake_api.prices == [(1, 0)] and fake_api.payments == [] and not at.error


def test_card_price_of_a_paid_service_cannot_be_removed(fake_api) -> None:
    paid_without_phone(fake_api)
    at = click(on(open_card(), CARD), "Үнэ засах")
    at = save_price(on(at, CARD), "")
    assert PAID_NEEDS_PRICE in texts(at.error) and fake_api.prices == []


def test_card_old_service_without_a_price_is_paid_at_once(fake_api) -> None:
    unpaid_no_price(fake_api, payer=None)
    on(open_card(), CARD).button(key="pay_paid_card").click().run()
    assert fake_api.payments == [(1, "paid")]


def test_plate_screen_asks_every_missing_price_before_paying(fake_api) -> None:
    """Three debts, two new ones without a price: nothing is paid until both prices are known."""
    unpaid_no_price(fake_api, price_mnt=80000)
    for sid, day in ((2, "2026-10-02"), (3, "2026-10-03")):
        fake_api._add_service(1, {"service_date": day, "odometer_km": 200000 + sid, "oil_grade": "10W-40", "liters": 32.0})
        set_payment(fake_api, sid, "unpaid", None, payer="driver", driver_phone="99110001")
    at = click(on(plate_screen(fake_api), RECORD), "Төлсөн")
    assert logic.price_first_text("2026-10-02") in html_blocks(at) and fake_api.payments == []
    assert "btn_unpaid_paid" not in {b.key for b in at.button}
    at.text_input(key="pay_price_plate").set_value("555").run()
    at = on(at, RECORD).button(key="pay_price_save_plate").click().run()
    assert logic.price_first_text("2026-10-03") in html_blocks(at)
    assert at.text_input(key="pay_price_plate").value == "" and fake_api.payments == []
    at.text_input(key="pay_price_plate").set_value("0").run()
    at = on(at, RECORD).button(key="pay_price_save_plate").click().run()
    assert fake_api.prices == [(2, 555_000), (3, 0)]
    assert fake_api.payments == [(1, "paid"), (2, "paid")]             # 3 is free: nothing to pay
    assert "Төлбөр бүртгэгдлээ." in texts(at.success) and "төлөгдөөгүй" not in html_blocks(at)


def test_plate_screen_price_cancel_pays_nothing(fake_api) -> None:
    unpaid_no_price(fake_api)
    at = click(on(plate_screen(fake_api), RECORD), "Төлсөн")
    at = on(at, RECORD).button(key="pay_price_cancel_plate").click().run()
    assert at.button(key="btn_unpaid_paid").label == "Төлсөн" and fake_api.prices == fake_api.payments == []
