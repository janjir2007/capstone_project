"""HTTP client for the FastAPI backend (contract: docs/api_contract.md).

The UI talks to the backend ONLY through these functions (D-052): no import of
backend/api, no database access. This module does not import Streamlit, so it can
be tested without it (CI installs only requirements.txt, which has httpx).

Base URL comes from the env var API_URL (default http://localhost:8000).
Tests replace the network with `httpx.MockTransport` via `set_transport()`.
"""

import os
from datetime import date
from typing import Any

import httpx

DEFAULT_API_URL = "http://localhost:8000"
TIMEOUT_SECONDS = 10.0

# None = real network. Tests set an httpx.MockTransport here.
_transport: httpx.BaseTransport | None = None


class ApiError(Exception):
    """The API answered with an error, or could not be reached.

    `status` is the HTTP status code (0 = no connection), `detail` the
    FastAPI `detail` field (string, list of pydantic errors, or dict).
    """

    def __init__(self, status: int, detail: Any) -> None:
        super().__init__(f"API error {status}: {detail}")
        self.status = status
        self.detail = detail


class DuplicateService(ApiError):
    """409 duplicate_service: the vehicle already has a service on that date.

    Nothing was saved. Send again with force=True to save anyway.
    """

    @property
    def existing_service_id(self) -> int | None:
        return self.detail.get("existing_service_id") if isinstance(self.detail, dict) else None


class NotLatestService(ApiError):
    """409 not_latest_service on POST /reminders/{id}/sent: the truck has a newer
    service, so this reminder is outdated (reload the due list)."""


def api_url() -> str:
    """Base URL of the API, without a trailing slash."""
    return (os.environ.get("API_URL") or DEFAULT_API_URL).rstrip("/")


def set_transport(transport: httpx.BaseTransport | None) -> None:
    """Replace the network layer (tests only). None restores the real network."""
    global _transport
    _transport = transport


def _request(method: str, path: str, **kwargs: Any) -> Any:
    """Send one request and return the decoded JSON body.

    Raises DuplicateService for 409 duplicate_service, ApiError for any other
    non-2xx status or a connection failure (status 0).
    """
    try:
        with httpx.Client(base_url=api_url(), timeout=TIMEOUT_SECONDS, transport=_transport) as client:
            response = client.request(method, path, **kwargs)
    except httpx.HTTPError as exc:
        raise ApiError(0, str(exc)) from exc

    if response.is_success:
        return None if response.status_code == 204 else response.json()  # 204: DELETE, no body

    try:
        detail = response.json().get("detail")
    except ValueError:  # body is not JSON (e.g. a proxy error page)
        detail = response.text
    if response.status_code == 409 and isinstance(detail, dict) and detail.get("code") == "duplicate_service":
        raise DuplicateService(409, detail)
    if response.status_code == 409 and isinstance(detail, dict) and detail.get("code") == "not_latest_service":
        raise NotLatestService(409, detail)
    raise ApiError(response.status_code, detail)


def auth_check(token: str | None) -> dict | None:
    """GET /auth/check with the browser's session cookie (task 8.5r).

    200 -> {"login_required": bool}. 302/401/403 -> None (not logged in). A connection or
    server error raises ApiError, so a broken API never counts as "logged in".
    """
    # The token is base64url + "." only, so it is safe as a raw header value.
    headers = {"Cookie": f"ocp_session={token}"} if token else {}
    try:
        with httpx.Client(base_url=api_url(), timeout=TIMEOUT_SECONDS, transport=_transport) as client:
            response = client.get("/auth/check", headers=headers)   # httpx does not follow the 302
    except httpx.HTTPError as exc:
        raise ApiError(0, str(exc)) from exc
    if response.status_code == 200:
        return response.json()
    if response.status_code in (302, 303, 401, 403):
        return None
    raise ApiError(response.status_code, response.text)


def lookup(query: str) -> dict:
    """GET /vehicles/lookup?q= -> {query, match_type, normalized, vehicles: [VehicleCard]}.

    Unknown plate/phone is NOT an error: 200 with an empty `vehicles` list.
    """
    return _request("GET", "/vehicles/lookup", params={"q": query})


def search_vehicles(query: str = "", limit: int = 200, filters: dict | None = None,
                    with_services: bool = False) -> dict:
    """GET /vehicles/search -> {query, total, vehicles: [VehicleRow], options} (task 9.1, read only).

    Any part of a plate, fleet number, company or driver phone; blank = every truck, newest first.
    ``filters``: date_from / date_to (date or ISO text), company_id, route, oil_grade; None values
    are not sent. ``with_services``: each row also lists its services that pass the filters (Excel).
    """
    params: dict = {"q": query, "limit": limit}
    if with_services:
        params["with_services"] = "true"
    for name, value in (filters or {}).items():
        if value is not None:
            params[name] = value.isoformat() if isinstance(value, date) else value
    return _request("GET", "/vehicles/search", params=params)


def get_vehicle(vehicle_id: int) -> dict:
    """GET /vehicles/{id} -> VehicleCard (ApiError 404 if unknown)."""
    return _request("GET", f"/vehicles/{vehicle_id}")


def destinations() -> list[dict]:
    """GET /destinations -> [{id, name, route_category, name_mn?}] in seeded order."""
    return _request("GET", "/destinations")


def create_service(payload: dict, force: bool = False) -> dict:
    """POST /services -> {service, vehicle_id, vehicle_created, company_created}.

    force=True saves a second service on the same date (after a 409 duplicate).
    """
    params = {"force": "true"} if force else None
    return _request("POST", "/services", json=payload, params=params)


def recognize_plate(image: bytes, filename: str, content_type: str = "image/jpeg") -> dict:
    """POST /plates/recognize (multipart field "file", contract v0.5).

    -> {plate_raw, plate_normalized, confidence, needs_manual, reason, detection, ...}.
    200 also when no plate is found (needs_manual=true). 413 > 15 MB, 503 recognizer not loaded.
    """
    return _request("POST", "/plates/recognize", files={"file": (filename, image, content_type)})


def segment_stats(as_of: str | None = None) -> dict:
    """GET /stats/segments -> {as_of, total, counts: {new, returning, loyal, at_risk}, at_risk_days}."""
    return _request("GET", "/stats/segments", params={"as_of": as_of} if as_of else None)


def period_stats(period: str = "today") -> dict:
    """GET /stats/period -> {period, date_from, date_to, services, new_vehicles, liters, reminders_sent}
    (contract v0.17, task 9.12; the API picks the dates from its Ulaanbaatar today)."""
    return _request("GET", "/stats/period", params={"period": period})


def reminders_due(as_of: str | None = None) -> dict:
    """GET /reminders/due -> {as_of, contact_is_placeholder, reminders: [DueReminder]} (9.5c: one per service)."""
    return _request("GET", "/reminders/due", params={"as_of": as_of} if as_of else None)


def mark_reminder_sent(service_id: int) -> dict:
    """POST /reminders/{service_id}/sent -> stored row with already_sent (201 new / 200 before), contract v0.15.

    Raises NotLatestService (409) when the truck has a newer service. No SMS is sent.
    """
    return _request("POST", f"/reminders/{service_id}/sent")


def reminder_stops() -> list[dict]:
    """GET /reminders/stops -> [{phone, created_at}]: phones that get no reminders (9.5b)."""
    return _request("GET", "/reminders/stops")


def stop_phone(phone: str) -> dict:
    """POST /reminders/stops: the driver asked for no more messages (idempotent)."""
    return _request("POST", "/reminders/stops", json={"phone": phone})


def unstop_phone(phone: str) -> None:
    """DELETE /reminders/stops/{phone}: send reminders to this phone again."""
    _request("DELETE", f"/reminders/stops/{phone}")


def _reading_body(value: float, reading_date: str | None) -> dict:
    return {"value": value} | ({"reading_date": reading_date} if reading_date else {})


def preview_reading(vehicle_id: int, value: float, reading_date: str | None = None) -> dict:
    """POST /vehicles/{id}/readings/preview -> {unit, value, reading_date, status, flag_reason, rate_per_day,
    pace}: what saving WOULD give (contract v0.19, task 9.14a-3); nothing is stored."""
    return _request("POST", f"/vehicles/{vehicle_id}/readings/preview", json=_reading_body(value, reading_date))


def add_reading(vehicle_id: int, value: float, reading_date: str | None = None) -> dict:
    """POST /vehicles/{id}/readings -> {reading, pace}: the driver's km, typed in (contract v0.18)."""
    return _request("POST", f"/vehicles/{vehicle_id}/readings", json=_reading_body(value, reading_date))


def delete_reading(reading_id: int) -> None:
    """DELETE /readings/{id}: remove a typed-in reading (a typo)."""
    _request("DELETE", f"/readings/{reading_id}")


def flagged_readings() -> list[dict]:
    """GET /readings/flagged -> flagged Messenger readings not checked yet, newest first (task 9.15a-3)."""
    return (_request("GET", "/readings/flagged") or {}).get("readings") or []


def mark_reading_reviewed(reading_id: int) -> dict:
    """POST /readings/{id}/reviewed -> {reading_id, reviewed_at}: «Шалгасан» (idempotent)."""
    return _request("POST", f"/readings/{reading_id}/reviewed")


def km_checks_due(as_of: str | None = None) -> dict:
    """GET /km-checks/due -> {as_of, contact_is_placeholder, checks: [KmCheck]} (contract v0.18)."""
    return _request("GET", "/km-checks/due", params={"as_of": as_of} if as_of else None)


def mark_km_check_sent(service_id: int) -> dict:
    """POST /km-checks/{service_id}/sent -> stored row with already_sent. Raises NotLatestService (409)."""
    return _request("POST", f"/km-checks/{service_id}/sent")


def payments_unpaid(limit: int = 200) -> dict:
    """GET /payments/unpaid -> {connected, total, total_due, items} (task 9.6b-5, read only)."""
    return _request("GET", "/payments/unpaid", params={"limit": limit})


def payments_sync_status() -> dict:
    """GET /payments/sync-status -> {connected, runs} (task 9.6b-5, read only)."""
    return _request("GET", "/payments/sync-status")


# ---------------------------------------------------------------- task 9.16b: manual payment (contract v0.22)


def contract_companies() -> list[dict]:
    """GET /companies/with-contract -> [{id, name}] that can be chosen as the payer (Airtable task 3)."""
    return _request("GET", "/companies/with-contract")


def stock_filters() -> dict:
    """GET /products/filters -> {updated_at, filters: [{code, maker_code, name, filter_type}]} (Airtable task 5)."""
    return _request("GET", "/products/filters")


def set_filters(service_id: int, items: list[dict], driver_phone: str | None = None) -> dict:
    """PUT /services/{id}/items -> the updated service. items = [{code, quantity, unit_price_mnt}], [] = none ours.
    422 detail.code paid_amount (press «Буцаах» first) · phone_needed; 409 no_filters (an old service)."""
    return _request("PUT", f"/services/{service_id}/items", json=_with_phone({"items": items}, driver_phone))


def _with_phone(body: dict, driver_phone: str | None) -> dict:
    return body if driver_phone is None else {**body, "driver_phone": driver_phone}


def set_payment(service_id: int, action: str, driver_phone: str | None = None) -> dict:
    """POST /services/{id}/payment -> the updated service. action: paid «Төлсөн» · unpaid «Авлага» ·
    undo_paid «Буцаах». 409 detail.code: not_tracked (saved before 9.16b) · price_zero (price 0).
    422 detail.code phone_needed: send it again with ``driver_phone`` (v0.25)."""
    return _request("POST", f"/services/{service_id}/payment", json=_with_phone({"action": action}, driver_phone))


def set_price(service_id: int, price_mnt: int | None, driver_phone: str | None = None) -> dict:
    """PUT /services/{id}/price -> the updated service. None clears the price."""
    return _request("PUT", f"/services/{service_id}/price", json=_with_phone({"price_mnt": price_mnt}, driver_phone))


def receivables(limit: int = 200) -> dict:
    """GET /payments/receivables -> {due_hours, total_mnt, count, count_no_price, total_trucks, trucks}."""
    return _request("GET", "/payments/receivables", params={"limit": limit})
