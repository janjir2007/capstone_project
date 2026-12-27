"""Tests for frontend/logic.py and frontend/auth.py (no Streamlit, no network).

All plates, names and phones are invented (RISK-06).
"""

from datetime import date
from pathlib import Path
from urllib.parse import unquote

import httpx
import pytest

from backend.common.input_checks import PHONE_NEEDED, PHONE_WRONG, PRICE_NEEDED
from frontend import api_client, auth, logic

SERVICE = {
    "id": 1,
    "vehicle_id": 1,
    "service_date": "2026-09-01",
    "odometer_km": 205000,
    "target_km": 220000,  # 9.5a: odometer + OIL_INTERVAL_KM, computed by the API
    "engine_hours": None,
    "oil_grade": "15W-40",
    "liters": 30.0,
    "route": "mn_china",
    "destination": {"id": 2, "name": "Zamyn-Uud (MN–CN border)", "route_category": "mn_china"},
    "destination_raw": None,
    "driver_name": "Тест Д.",
    "driver_phone": "99110001",
    "oil_changer": "A",
    "photo_ref": None,
    "created_at": "2026-09-01T10:00:00+08:00",
}
CARD = {
    "id": 1,
    "identifier_type": "plate",
    "identifier": "0001 ТЕС",
    "plate_normalized": "0001ТЕС",
    "vehicle_model": "Howo A7",
    "company": {"id": 1, "name": "Туршилт ХХК"},
    "service_count": 1,
    "segment": "new",
    "usual_liters": 30.0,
    "last_service": SERVICE,
    "history": [SERVICE],
    "prediction": None,
}


# --- labels / formatting ---------------------------------------------------------

def test_segment_labels_match_pm_list() -> None:
    assert [logic.segment_label(s) for s in ("new", "returning", "loyal", "at_risk")] == [
        "Шинэ", "Давтан", "Байнгын", "Эргэж ирээгүй"]   # 9.12: was «Эрсдэлтэй»; the API value stays at_risk
    assert logic.segment_label(None) == logic.NOT_GIVEN


def test_old_at_risk_word_is_gone_from_every_ui_file() -> None:
    """9.12: «Эрсдэлтэй» -> «Эргэж ирээгүй» in ALL UI text (home, reminders, dashboard, card chip)."""
    from pathlib import Path
    ui = Path(logic.__file__).parent
    left = [f"{f.relative_to(ui)}:{n}" for f in sorted(ui.rglob("*.py"))
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1)
            if "Эрсдэлтэй" in line and "was «Эрсдэлтэй»" not in line]
    assert left == []


def test_destination_label_prefers_name_mn() -> None:
    dest = {"id": 2, "name": "Zamyn-Uud", "route_category": "mn_china"}
    assert logic.destination_label(dest) == "Zamyn-Uud"
    assert logic.destination_label({**dest, "name_mn": "Замын-Үүд"}) == "Замын-Үүд"
    assert logic.destination_label({**dest, "name_mn": None}) == "Zamyn-Uud"
    assert logic.destination_label({**dest, "name_mn": ""}) == "Zamyn-Uud"     # D-071: empty -> name
    assert logic.destination_label({**dest, "name_mn": "   "}) == "Zamyn-Uud"
    assert logic.destination_label({**dest, "name_mn": " Замын-Үүд "}) == "Замын-Үүд"
    assert logic.destination_label(None) == logic.NOT_GIVEN


def test_service_destination_text_fallbacks() -> None:
    assert logic.service_destination_text(SERVICE) == "Zamyn-Uud (MN–CN border)"
    raw = {**SERVICE, "destination": None, "destination_raw": "Сайншанд"}
    assert logic.service_destination_text(raw) == "Сайншанд"
    only_route = {**raw, "destination_raw": None}
    assert logic.service_destination_text(only_route) == "Монгол – Хятад"


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [(205000, "км", "205 000 км"), (30.0, "л", "30 л"), (28.5, "л", "28.5 л"), (None, "л", "—")],
)
def test_format_number(value, unit, expected) -> None:
    assert logic.format_number(value, unit) == expected


def test_service_line_is_compact() -> None:
    line = logic.service_line(SERVICE)
    assert line == "2026-09-01 · 205 000 км · 15W-40 30 л · Zamyn-Uud (MN–CN border)"


def test_service_meter_text_engine_hours_only() -> None:
    mine = {**SERVICE, "odometer_km": None, "engine_hours": 1200.5}
    assert logic.service_meter_text(mine) == "1 200.5 мц"


PREDICTION = {  # shape from docs/api_contract.md v0.5
    "vehicle_id": 1, "method": "ridge", "fallback_reason": None, "model_version": "ridge-0000abcd",
    "based_on_service_id": 1, "last_service_date": "2026-09-01", "predicted_days": 50.0,
    "predicted_date": "2026-10-21", "today": "2026-10-11", "days_left": 10, "status": "due_soon",
}


def test_prediction_null_is_grey_pending() -> None:
    view = logic.prediction_view(None)
    assert view["pending"] is True
    assert view["big"] == "Таамаглал удахгүй нэмэгдэнэ"
    assert (view["fg"], view["bg"]) == logic.PENDING_COLORS


def test_prediction_due_soon() -> None:
    view = logic.prediction_view(PREDICTION)
    assert view["pending"] is False
    assert (view["big"], view["sub"]) == ("10 хоног", "үлдсэн")
    assert view["status_label"] == "Удахгүй"
    assert (view["fg"], view["bg"]) == ("#A05A00", "#FFF4E0")
    assert view["date"] == "2026-10-21"
    assert view["progress"] == 0.8  # 40 of 50 days used
    assert view["note"] == "Загварын таамаглал"
    assert view["version"] == "ridge-0000abcd"


def test_prediction_overdue_and_fallback_note() -> None:
    pred = {**PREDICTION, "days_left": -5, "status": "overdue", "method": "b0",
            "fallback_reason": "route_not_modelled", "today": "2026-10-26"}
    view = logic.prediction_view(pred)
    assert (view["big"], view["sub"], view["status_label"]) == ("5 хоног", "хоцорсон", "Хэтэрсэн")  # T9 mockup wording
    assert view["fg"] == "#B42318"
    assert view["progress"] == 1.0  # clipped
    assert view["note"] == "Дундаж хугацаа (энэ маршрутад загвар байхгүй)"


def test_prediction_ok_and_today() -> None:
    ok = logic.prediction_view({**PREDICTION, "days_left": 30, "status": "ok"})
    assert ok["status_label"] == "Хэвийн" and ok["fg"] == "#1E7A4C"
    today = logic.prediction_view({**PREDICTION, "days_left": 0, "status": "due_soon"})
    assert (today["big"], today["sub"]) == ("Өнөөдөр", "")


def test_recognize_outcome_clear_read() -> None:
    result = {"plate_raw": "0001ТЕС", "plate_normalized": "0001ТЕС", "confidence": 0.93,
              "needs_manual": False, "reason": None}
    assert logic.recognize_outcome(result) == ("0001ТЕС", False, "Дугаар уншигдлаа: 0001ТЕС")


def test_recognize_outcome_needs_manual() -> None:
    low = {"plate_raw": "0001ТЕ5", "plate_normalized": None, "needs_manual": True, "reason": "low_confidence"}
    plate, manual, msg = logic.recognize_outcome(low)
    assert (plate, manual) == ("0001ТЕ5", True)  # raw text kept for the oil changer to fix
    assert "шалгаад" in msg
    none = {"plate_raw": "", "plate_normalized": None, "needs_manual": True, "reason": "no_plate"}
    assert logic.recognize_outcome(none) == ("", True, logic.RECOGNIZE_REASONS["no_plate"])


def test_recognize_error_messages_say_type_it() -> None:
    for status in (0, 413, 422, 500, 503):
        assert "гараар" in logic.recognize_error_message(status)


# --- plate screen status (9.16a) -------------------------------------------------------

@pytest.mark.parametrize(("result", "kind", "expected"), [
    ({"match_type": "plate", "vehicles": [{"identifier_type": "plate"}]}, "plate", ("known", "Бүртгэлтэй машин")),
    ({"match_type": "plate", "vehicles": []}, "plate", ("new", "Шинэ машин")),
    # a fleet number with the same text is not this plate (D-005), and the other way round
    ({"match_type": "fleet_no", "vehicles": [{"identifier_type": "fleet_no"}]}, "plate", ("new", "Шинэ машин")),
    ({"match_type": "fleet_no", "vehicles": [{"identifier_type": "fleet_no"}] * 2}, "fleet_no",
     ("known", "Бүртгэлтэй машин")),
    ({"match_type": "phone", "vehicles": [{"identifier_type": "plate"}] * 2}, "plate",
     ("phone", "Утасны дугаар · 2 машин")),
    ({"match_type": "phone", "vehicles": []}, "plate", ("phone", "Утасны дугаар · машин олдсонгүй")),
    (None, "plate", ("error", "Бүртгэл шалгаж чадсангүй")),
])
def test_plate_status(result, kind, expected) -> None:
    assert logic.plate_status(result, kind) == expected


# --- form pre-fill -------------------------------------------------------------------

def test_prefill_from_card_keeps_fresh_fields_empty() -> None:
    form = logic.prefill_from_card(CARD)
    assert form["oil_grade"] == "15W-40"
    assert form["liters"] == 30.0
    assert form["driver_phone"] == "99110001"
    assert form["company_name"] == "Туршилт ХХК"
    # always entered fresh
    assert form["odometer_km"] is None
    assert form["engine_hours"] is None
    assert "destination_id" not in form  # 9.5a: no destination in the form


def test_prefill_liters_falls_back_to_usual() -> None:
    card = {**CARD, "last_service": {**SERVICE, "liters": None}, "usual_liters": 32.0}
    assert logic.prefill_from_card(card)["liters"] == 32.0


def test_prefill_none_is_empty_form() -> None:
    assert logic.prefill_from_card(None) == logic.empty_form()


# --- payload ---------------------------------------------------------------------------

def _filled(**overrides) -> dict:
    form = logic.empty_form()
    form.update(
        company_name="  Туршилт   ХХК ",
        vehicle_model="Howo A7",
        odometer_km=120000,
        oil_grade=" 15W-40 ",
        liters=28.54,
        driver_name="",
        driver_phone="99110001",
        paid="unpaid",
        payer="driver",
        filter_choice="none",
    )
    form.update(overrides)
    return form


def test_payload_new_vehicle() -> None:
    payload, errors = logic.build_service_payload("plate", " 0001 ТЕС ", True, _filled())
    assert errors == []
    assert payload == {
        "identifier_type": "plate",
        "identifier": "0001 ТЕС",
        "oil_grade": "15W-40",
        "liters": 28.5,
        "company_name": "Тодорхойгүй",  # T8: new plate vehicle -> default, typed value ignored
        "vehicle_model": "Howo A7",
        "odometer_km": 120000,
        "driver_phone": "99110001",
        "items": [],  # Airtable task 5: none from us
    }
    assert not {"destination_id", "destination_raw", "route"} & set(payload)  # 9.5a: not asked any more
    assert "oil_changer" not in payload  # T6: field removed (optional in the contract)
    assert "service_date" not in payload  # API uses today (Ulaanbaatar)


def test_payload_new_fleet_no_sends_typed_company() -> None:
    payload, errors = logic.build_service_payload("fleet_no", "HT-12", True, _filled())
    assert errors == []
    assert payload["company_name"] == "Туршилт   ХХК"  # inner spacing is cleaned by the API


def test_payload_new_fleet_no_requires_company() -> None:
    _, errors = logic.build_service_payload("fleet_no", "HT-12", True, _filled(company_name=" "))
    assert "Компанийн нэр (эсвэл эзэмшигч) оруулна уу." in errors


def test_payload_existing_plate_omits_company_and_model() -> None:
    payload, errors = logic.build_service_payload("plate", "0001 ТЕС", False, _filled())
    assert errors == []
    assert "company_name" not in payload
    assert "vehicle_model" not in payload


def test_payload_existing_fleet_no_keeps_company() -> None:
    payload, errors = logic.build_service_payload("fleet_no", "HT-12", False, _filled())
    assert errors == []
    assert payload["company_name"] == "Туршилт   ХХК"


def test_payload_engine_hours_only() -> None:
    form = _filled(odometer_km=None, engine_hours=1200.5)
    payload, errors = logic.build_service_payload("fleet_no", "HT-12", True, form)
    assert errors == []
    assert payload["engine_hours"] == 1200.5
    assert "odometer_km" not in payload


def test_payload_errors_for_empty_form() -> None:
    _, errors = logic.build_service_payload("plate", "  ", True, logic.empty_form())
    assert len(errors) == 6  # identifier, meter, oil, liters, filters, paid or not (plate: company is automatic, T8; 9.5a: no destination)
    _, errors = logic.build_service_payload("fleet_no", "  ", True, logic.empty_form())
    assert len(errors) == 7  # + company (fleet number)


# --- target km + odometer check (9.5a) -------------------------------------------------

def test_target_text() -> None:
    assert logic.target_text(SERVICE) == "220 000 км"
    assert logic.target_text({**SERVICE, "odometer_km": None, "target_km": None}) == "—"  # mine truck
    assert logic.target_text(None) == "—"


def test_last_odometer_skips_engine_hours_only_services() -> None:
    hours_only = {**SERVICE, "odometer_km": None, "engine_hours": 1200.0}
    older = {**SERVICE, "odometer_km": 190000}
    assert logic.last_odometer_service({"history": [hours_only, SERVICE, older]}) == SERVICE
    assert logic.last_odometer_service({"history": [hours_only]}) is None
    assert logic.last_odometer_service(None) is None


@pytest.mark.parametrize(("new_km", "day", "asked"), [
    (210000, "2026-10-20", False),   # higher: fine
    (205000, "2026-10-20", True),    # same: must be higher
    (205000, "SAME", False),         # a second service on the same day
    (20500, "2026-10-20", True),     # a digit missing
    (None, "2026-10-20", False),     # not typed yet
    (1111111, "2026-10-20", False),  # impossible: an error of its own, not a question
])
def test_odometer_question(new_km, day, asked) -> None:
    today = date.fromisoformat(SERVICE["service_date"] if day == "SAME" else day)
    question = logic.odometer_question(new_km, {"history": [SERVICE]}, today)
    assert (question is not None) == asked
    if asked:
        assert "Өмнөх км 205 000 байсан" in question


def test_odometer_question_has_nothing_to_compare() -> None:
    assert logic.odometer_question(5, None) is None                                                 # new truck
    assert logic.odometer_question(5, {"history": [{**SERVICE, "odometer_km": None}]}) is None      # mine truck


@pytest.mark.parametrize(("typed", "noted"), [("1234 УБА", False), ("1234ЗАВ", False), ("HAA", True), (" - ", True)])
def test_plate_shape_note(typed, noted) -> None:
    assert (logic.plate_shape_note(typed) is not None) == noted


# --- error messages --------------------------------------------------------------------

def test_error_messages_pydantic_list_translated() -> None:
    detail = [
        {"type": "value_error", "msg": "Value error, give odometer_km or engine_hours (at least one)"},
        {"type": "value_error", "msg": "Value error, phone must be 8 digits (Mongolian number, +976 optional)"},
    ]
    assert logic.error_messages(422, detail) == [
        "Гүйлт (км) эсвэл моторын цагийн аль нэгийг оруулна уу.",
        "Утасны дугаар 8 оронтой байх ёстой.",
    ]


def test_error_messages_string_detail() -> None:
    msg = "new vehicle: company_name is required (private owner = owner's name)"
    assert logic.error_messages(422, msg) == ["Компанийн нэр (эсвэл эзэмшигч) заавал оруулна."]
    assert logic.error_messages(422, "something new") == ["something new"]


def test_error_messages_connection_and_server() -> None:
    assert "холбогдож" in logic.error_messages(0, "refused")[0]
    assert "500" in logic.error_messages(500, None)[0]


# --- auth (8.5r, D-117: the API checks the cookie) ---------------------------------------

def _auth_api(status: int, body: dict | None = None, seen: list | None = None):
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/auth/check"
        if seen is not None:
            seen.append(request.headers.get("cookie"))
        if status == 302:
            return httpx.Response(302, headers={"location": "/auth/login"})
        return httpx.Response(status, json=body or {})
    api_client.set_transport(httpx.MockTransport(handle))


def test_auth_status_sends_cookie_and_reads_answer() -> None:
    seen: list = []
    try:
        _auth_api(200, {"login_required": True}, seen)
        assert auth.status("v1.abc.def") == {"login_required": True}
        assert auth.status(None) == {"login_required": True}
        assert seen == ["ocp_session=v1.abc.def", None]   # no cookie -> no Cookie header
    finally:
        api_client.set_transport(None)


@pytest.mark.parametrize("status", [302, 401, 403])
def test_auth_status_not_logged_in(status: int) -> None:
    try:
        _auth_api(status)
        assert auth.status("v1.old.token") is None
    finally:
        api_client.set_transport(None)


@pytest.mark.parametrize("status", [500, 503])
def test_auth_status_api_error_is_not_logged_in(status: int) -> None:
    """Fail closed: a broken API raises, it never counts as logged in."""
    try:
        _auth_api(status)
        with pytest.raises(api_client.ApiError):
            auth.status("v1.abc.def")
    finally:
        api_client.set_transport(None)


def test_login_url() -> None:
    assert auth.login_url() == "/auth/login"
    assert auth.login_url("/record") == "/auth/login?next=%2Frecord"
    assert auth.login_url("https://evil.com") == "/auth/login"


def test_ui_and_api_use_the_same_cookie_name() -> None:
    from backend.api import auth as api_auth
    assert auth.COOKIE_NAME == api_auth.COOKIE_NAME


def test_ui_no_longer_reads_the_password() -> None:
    """8.5r: UI_PASSWORD lives only in the API container now."""
    ui = Path(__file__).resolve().parent.parent / "frontend"
    for path in ui.rglob("*.py"):
        assert '"UI_PASSWORD"' not in path.read_text(encoding="utf-8"), path   # no env lookup of it


VIEWS = ("home.py", "record.py", "search.py", "dashboard.py", "card.py", "reminders.py")


def test_no_streamlit_pages_folder() -> None:
    """A folder named frontend/pages/ would let a screen URL open without app.py,
    i.e. without the login gate (Streamlit legacy multipage mode). Every screen
    must live in views/; behaviour is tested in test_ui_app.py."""
    ui = Path(__file__).resolve().parent.parent / "frontend"
    assert not (ui / "pages").exists()
    assert sorted(p.name for p in (ui / "views").glob("*.py")) == sorted(VIEWS)


def test_prev_summary_only_filled_parts() -> None:
    form = logic.prefill_from_card(CARD)
    assert logic.prev_summary(form) == "30 л · Тест Д. · 99110001"
    assert logic.prev_summary({**form, "driver_name": None, "driver_phone": ""}) == "30 л"
    assert logic.prev_summary(logic.empty_form()) == "—"


# --- reminders dashboard (5.4) ----------------------------------------------------------

def test_split_reminders_uses_api_segment() -> None:
    """D-074: the API's `segment` decides «Эрсдэлтэй»; days_left alone no longer does (no D-007 copy in the UI)."""
    reminders = [{"service_id": 1, "days_left": 3, "segment": "loyal"},
                 {"service_id": 2, "days_left": -8, "segment": "at_risk"},
                 {"service_id": 3, "days_left": -30, "segment": "returning"},
                 {"service_id": 4, "days_left": -30, "segment": "at_risk"},
                 {"service_id": 5, "days_left": -30}]
    to_send, at_risk = logic.split_reminders(reminders)
    assert [r["service_id"] for r in to_send] == [1, 3, 5]
    assert [r["service_id"] for r in at_risk] == [2, 4]   # order kept


def test_days_left_text() -> None:
    assert logic.days_left_text(5) == "5 хоног үлдсэн"
    assert logic.days_left_text(-3) == "3 хоног хэтэрсэн"
    assert logic.days_left_text(0) == "Өнөөдөр"
    assert logic.days_left_text(None) == "—"


def test_photo_content_type() -> None:
    assert logic.photo_content_type("IMG_0001.HEIC", "") == "image/heic"   # iPhone, empty browser type
    assert logic.photo_content_type("IMG_0001.heif", None) == "image/heif"
    assert logic.photo_content_type("truck.png", None) == "image/png"
    assert logic.photo_content_type("truck.jpg", "image/jpeg") == "image/jpeg"  # browser type wins
    assert logic.photo_content_type(None, None) == "image/jpeg"
    assert {"heic", "heif"} <= set(logic.UPLOAD_TYPES)


# --- T6 choice lists ----------------------------------------------------------------------

def test_vehicle_model_list_and_old_value_still_shown() -> None:
    assert len(logic.VEHICLE_MODELS) == 26 and "KAMAZ" in logic.VEHICLE_MODELS
    opts = logic.model_options()
    assert opts[-1] == "Бусад" and opts[0] == "Volvo FH"
    old = logic.model_options("Howo A7")            # free-text DB value not in the list (D-019)
    assert old[0] == "Howo A7" and old[-1] == "Бусад" and len(old) == 28


def test_oil_grade_split_and_resolve() -> None:
    assert logic.split_choice("10W-40", logic.OIL_GRADES, logic.DEFAULT_OIL_GRADE) == ("10W-40", None)
    assert logic.split_choice("5W-30", logic.OIL_GRADES, logic.DEFAULT_OIL_GRADE) == ("Бусад", "5W-30")
    assert logic.split_choice(None, logic.OIL_GRADES, logic.DEFAULT_OIL_GRADE) == ("15W-40", None)
    assert logic.resolve_choice("20W-50", None) == "20W-50"
    assert logic.resolve_choice("Бусад", " 5W-30 ") == "5W-30"
    assert logic.resolve_choice("Бусад", "  ") is None


def test_oil_pair_text_usual_liters() -> None:
    """T8: «Тос» pair shows usual liters; last liters only when there is no usual value."""
    nb = "\u00a0"
    assert logic.oil_pair_text({"oil_grade": "15W-40", "liters": 28.0}, 30.0) == f"15W-40 · ердийн{nb}30{nb}л"
    assert logic.oil_pair_text({"oil_grade": "15W-40", "liters": 28.0}, None) == f"15W-40 · 28{nb}л"
    assert logic.oil_pair_text(None, 30.0) == logic.NOT_GIVEN


def test_today_text_mongolian() -> None:
    assert logic.today_text(date(2026, 10, 11)) == "10-р сарын 11, Ням"
    assert logic.today_text(date(2026, 10, 12)) == "10-р сарын 12, Даваа"


def test_status_colors_are_readable() -> None:
    """Status text on its soft tint must pass WCAG AA (>= 4.5:1). T7 tints (Ari) are 4.75–5.76."""
    def lum(h: str) -> float:
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    for fg, bg in [*logic.STATUS_COLORS.values(), logic.PENDING_COLORS]:
        hi, lo = sorted((lum(fg), lum(bg)), reverse=True)
        assert (hi + 0.05) / (lo + 0.05) >= 4.5, (fg, bg)


# --- T9 (mockup) helpers ---------------------------------------------------------------

def test_month_day_and_phone_text() -> None:
    assert logic.month_day_text("2026-10-07") == "10-р сарын 7"
    assert logic.month_day_text(None) == "—" and logic.month_day_text("bad") == "—"
    assert logic.phone_text("99110008") == "9911 0008"
    assert logic.phone_text("+97699") == "+97699" and logic.phone_text(None) == ""
    assert logic.driver_text("Түмэн О.", "99110008") == "Түмэн О. · 9911 0008"
    assert logic.driver_text(None, None) == "—"


def test_prediction_date_line() -> None:
    late = logic.prediction_view({**PREDICTION, "days_left": -5, "status": "overdue", "predicted_date": "2026-10-07"})
    assert late["date_line"] == "Солих ёстой байсан: 10-р сарын 7"
    soon = logic.prediction_view({**PREDICTION, "days_left": 9, "predicted_date": "2026-10-21"})
    assert soon["date_line"] == "Дараагийн солилт: 10-р сарын 21"


def test_prediction_range_line() -> None:
    """Task 2.9 (contract v0.9): "≈ date" + "(low – high)" when the API sends a range."""
    view = logic.prediction_view({**PREDICTION, "range_low_date": "2026-10-03", "range_high_date": "2026-11-12"})
    assert view["date_line"] == "Дараагийн солилт: ≈ 10-р сарын 21"
    assert view["range_line"] == "(10-р сарын 3 – 11-р сарын 12)"
    old = logic.prediction_view({**PREDICTION, "range_low_date": None, "range_high_date": None})
    assert old["range_line"] == "" and "≈" not in old["date_line"]
    assert logic.prediction_view(None)["range_line"] == ""


def test_arrival_view() -> None:
    assert logic.arrival_view(None) is None
    on_time = logic.arrival_view({**PREDICTION, "days_left": 2, "predicted_date": "2026-10-14"})
    assert (on_time["label"], on_time["big"], on_time["sub"], on_time["date"]) == (
        "Цагтаа ирсэн", "2 хоног", "эрт ирсэн", "10-р сарын 14")
    assert logic.arrival_view({**PREDICTION, "days_left": 0})["sub"] == "хугацаандаа"
    assert logic.arrival_view({**PREDICTION, "days_left": 30})["label"] == "Эрт ирсэн"
    late = logic.arrival_view({**PREDICTION, "days_left": -4})
    assert (late["label"], late["big"], late["fg"]) == ("Хоцорсон", "4 хоног", logic.STATUS_COLORS["overdue"][0])


def test_prev_visit_text() -> None:
    last = {"service_date": "2026-08-19", "odometer_km": 186300,
            "destination": {"id": 2, "name": "Zamyn-Uud", "name_mn": "Замын-Үүд"}}
    assert logic.prev_visit_text(last) == "08-19 · 186 300 км · Замын-Үүд"
    assert logic.prev_visit_text(None) == "—"
    assert logic.prev_visit_text({"service_date": "2026-10-29", "odometer_km": 190000}) == "10-29 · 190 000 км"  # 9.5a


def test_reminder_counts() -> None:
    """9.5c: every due item is a message to send; queue + at risk (API segment, 150+ days)."""
    rows = [{"segment": "loyal"}, {"segment": "new"}, {"segment": "returning"}, {"segment": "at_risk"}]
    assert logic.reminder_counts(rows) == {"to_send": 4, "queue": 3, "at_risk": 1}
    assert logic.reminder_counts([]) == {"to_send": 0, "queue": 0, "at_risk": 0}


def test_reminder_pill_and_days_since() -> None:
    assert logic.reminder_pill({"segment": "loyal"}) == ("Сануулах", *logic.STATUS_COLORS["due_soon"])
    assert logic.reminder_pill({"segment": "at_risk"}) == ("Эргэж ирээгүй", *logic.STATUS_COLORS["overdue"])  # AA red
    assert logic.days_since_text(65) == "65 хоногийн өмнө" and logic.days_since_text(None) == "—"


# --- Viber link (5.5, D-091) ---------------------------------------------------------

def test_viber_forward_url_encodes_cyrillic_as_utf8() -> None:
    assert logic.viber_forward_url("Тос") == "viber://forward?text=%D0%A2%D0%BE%D1%81"


def test_viber_forward_url_round_trips_real_message_shape() -> None:
    """Spaces -> %20 (not "+"), newline and reserved URL characters encoded, text comes back exact."""
    message = "Сайн байна уу! 1234 УБА машины тос солих хугацаа 10/20.\nХолбогдох: +976 9911-0002 & #ГеоЭксперт?=1"
    url = logic.viber_forward_url(message)
    query = url.removeprefix("viber://forward?text=")
    assert url.startswith("viber://forward?text=")
    assert all(ch not in query for ch in " \n+&#?=/") and query.isascii()
    assert "%20" in query and "%0A" in query and "%2B976" in query
    assert unquote(query) == message


@pytest.mark.parametrize("message", [None, "", "   "])
def test_viber_forward_url_none_without_text(message) -> None:
    assert logic.viber_forward_url(message) is None


# --- SMS link (9.5d) --------------------------------------------------------------------

def test_sms_url_number_and_encoded_body() -> None:
    """iPhone + Android form: sms:<number>?&body=<UTF-8 percent-encoded text>, text comes back exact."""
    message = "Сайн байна уу! 1234 УБА.\nХолбогдох: +976 9911-0002 & #Гео?=1"
    url = logic.sms_url("99110002", message)
    assert url.startswith("sms:99110002?&body=")
    body = url.removeprefix("sms:99110002?&body=")
    assert all(ch not in body for ch in " \n+&#?=/") and body.isascii() and "%20" in body
    assert unquote(body) == message


def test_sms_url_keeps_plus_of_international_number() -> None:
    assert logic.sms_url(" +97699110002 ", "Тос") == "sms:+97699110002?&body=%D0%A2%D0%BE%D1%81"


@pytest.mark.parametrize(("phone", "message"), [(None, "Тос"), ("", "Тос"), ("  ", "Тос"),
                                                ("99110002", None), ("99110002", " ")])
def test_sms_url_none_without_phone_or_text(phone, message) -> None:
    assert logic.sms_url(phone, message) is None


# --- «Хяналтын самбар» search (9.1) ------------------------------------------------------

ROW = {"id": 1, "identifier_type": "plate", "identifier": "0001 ТЕС", "vehicle_model": None,
       "company": {"id": 1, "name": "Туршилт ХХК"}, "service_count": 3, "last_service": SERVICE,
       "segment": "loyal", "status": None, "days_left": None, "matched_on": ["company"]}


def test_search_summary() -> None:
    assert logic.search_summary("", 40, 40) == "Бүх машин · 40"
    assert logic.search_summary(" говь ", 2, 2) == "«говь» · 2 машин"
    assert logic.search_summary("", 250, 200) == "Бүх машин · 250 (эхний 200 харагдаж байна)"
    assert logic.search_summary("", 8, 8, filtered=True) == "Шүүсэн · 8 машин"


def test_search_table_rows_keeps_numbers() -> None:
    [row] = logic.search_table_rows([ROW])
    assert row == {"Дугаар": "0001 ТЕС", "Компани": "Туршилт ХХК", "Сүүлд солисон": "2026-09-01",
                   "Гүйлт (км)": 205000, "Дараагийн солилт (км)": 220000, "Тос": "15W-40", "Литр": 30.0,
                   "Жолооч": "Тест Д.", "Утас": "9911 0001", "Удаа": 3,  # 9.5a: target instead of «Төлөв»
                   "Төлбөр": None}  # 9.16c: a service saved before 9.16b has no payment -> empty cell


def test_search_table_rows_without_service() -> None:
    [row] = logic.search_table_rows([{**ROW, "last_service": None, "service_count": 0}])
    assert (row["Сүүлд солисон"], row["Гүйлт (км)"], row["Утас"]) == (None, None, None)


def test_filter_errors_and_count() -> None:
    from datetime import date as d
    assert logic.filter_errors({"date_from": d(2026, 10, 2), "date_to": d(2026, 10, 1)}) == [logic.FILTER_ORDER_ERROR]
    assert logic.filter_errors({"date_from": d(2026, 10, 1), "date_to": d(2026, 10, 1)}) == []
    assert logic.filter_errors({"date_to": d(2026, 10, 1)}) == []
    assert logic.active_filter_count({"date_from": None, "company_id": 3, "route": "mn_china", "oil_grade": ""}) == 2


def test_filters_text() -> None:
    from datetime import date as d
    filters = {"date_from": d(2026, 10, 1), "date_to": None, "company_id": 3, "route": "mn_china", "oil_grade": "15W-40"}
    assert logic.filters_text(" говь ", filters, {3: "Туршилт ХХК"}) == (
        "Хайлт: «говь» · Огноо: 2026-10-01 – … · Компани: Туршилт ХХК · Маршрут: Монгол – Хятад · Тос: 15W-40")
    assert logic.filters_text("", {}, {}) == "Шүүлтүүргүй — бүх машин"


def test_history_table_rows() -> None:
    mine = {**SERVICE, "odometer_km": None, "target_km": None, "engine_hours": 12980.5,
            "driver_name": None, "driver_phone": None}
    assert logic.history_table_rows([SERVICE, mine]) == [
        ("2026-09-01", "205 000 км", "220 000 км", "15W-40", "30 л", "Тест Д.", "9911 0001"),
        ("2026-09-01", "12 980.5 мц", "—", "15W-40", "30 л", "—", "—"),  # mine truck: no target
    ]
    assert len(logic.HISTORY_COLUMNS) == 7


# ---------------------------------------------------------------- task 9.6b-5: payments


from datetime import datetime as _dt  # noqa: E402

NOW = _dt.fromisoformat("2026-10-12T15:00:00+08:00")


def _run(kind: str, started: str, ok: bool | None, last_ok: str | None) -> dict:
    return {"kind": kind, "account_code": "127" if kind == "acc_txn" else None, "started_at": started,
            "ok": ok, "last_ok_at": last_ok}


@pytest.mark.parametrize(
    ("service", "expected"),
    [({"payment_status": "paid"}, ("Төлсөн", "#1E7A4C", "#E8F5EE")),
     ({"payment_status": "unpaid"}, ("Авлага", "#B42318", "#FDECEC")),       # 9.16b (was «Төлөөгүй», D-140)
     ({"payment_status": "pending"}, ("Хүлээгдэж байна", "#4B5563", "#F3F4F6")),
     ({"payment_status": "paid_later"}, ("Төлсөн (дараа)", "#1F4E9D", "#E8EEF9")),
     ({"payment_status": "unknown"}, ("Тодорхойгүй", "#4B5563", "#F3F4F6")),
     ({"payment_status": None}, None), ({}, None), (None, None), ({"payment_status": "late"}, None)],
)
def test_payment_badge(service, expected):
    assert logic.payment_badge(service) == expected


def test_payments_shown_only_when_api_sent_them():
    assert not logic.payments_shown([{"payment_status": None}, {}])
    assert logic.payments_shown([{"payment_status": None}, {"payment_status": "unknown"}])


def test_money_waiting_and_tel():
    assert (logic.money_text(60000), logic.money_text(45000.5), logic.money_text(None)) == ("60 000₮", "45 000.5₮", "—")
    assert logic.waiting_text(49) == "49 хоног хүлээж байна" and logic.waiting_text(None) == "—"
    assert logic.tel_url("88119900") == "tel:88119900"
    assert logic.tel_url("8811") is None and logic.tel_url("8811 9900") is None and logic.tel_url(None) is None


def test_unpaid_rows_linked_and_unlinked():
    linked, unlinked, bare = logic.unpaid_rows([
        {"identifier": "0002 ТЕС", "company_name": "Говь", "vehicle_id": 1, "amount_due": 60000, "days_waiting": 49,
         "bill_date": "2026-08-24", "plates": ["9999ААА"], "phones": ["88119900", "99110000"], "match_note": None},
        {"identifier": None, "company_name": None, "vehicle_id": None, "amount_due": 45000, "days_waiting": 5,
         "bill_date": "2026-10-07", "plates": ["7777ТЕС"], "phones": [], "match_note": "conflict"},
        {"amount_due": 1, "days_waiting": 0, "plates": [], "phones": [], "match_note": "none"},
    ])
    assert linked == {"title": "0002 ТЕС", "who": "Говь", "amount": "60 000₮", "waiting": "49 хоног хүлээж байна",
                      "date": "2026-08-24", "phone": "8811 9900", "tel": "tel:88119900", "linked": True,
                      "has_plate": True}
    assert (unlinked["title"], unlinked["who"], unlinked["tel"], unlinked["linked"]) == \
        ("7777ТЕС", "Дугаар, утас өөр машин заасан", None, False)
    assert (bare["title"], bare["who"], bare["date"], bare["has_plate"]) == ("Дугааргүй баримт", "Машин олдсонгүй", "—", False)
    assert unlinked["has_plate"] is True                          # a plate found in the receipt


def test_sync_view_hidden_when_not_connected():
    assert logic.sync_view(None, NOW) is None
    assert logic.sync_view({"connected": False, "runs": []}, NOW) is None


@pytest.mark.parametrize(
    ("runs", "text", "red"),
    [
        ([_run("bills", "2026-10-12T14:30:00+08:00", True, "2026-10-12T14:31:00+08:00")],
         "Сүүлд шинэчилсэн 14:31", False),
        # exactly 2 h -> still fresh; 2 h 1 min -> red
        ([_run("bills", "2026-10-12T13:00:00+08:00", True, "2026-10-12T13:00:00+08:00")], "Сүүлд шинэчилсэн 13:00", False),
        ([_run("bills", "2026-10-12T12:59:00+08:00", True, "2026-10-12T12:59:00+08:00")], "Сүүлд шинэчилсэн 12:59", True),
        # last_ok_at in UTC is shown in UB time; an earlier day adds the date
        ([_run("nightly", "2026-10-11T18:30:00+00:00", True, "2026-10-11T18:35:00+00:00")],
         "Сүүлд шинэчилсэн 02:35", True),
        ([_run("bills", "2026-10-10T21:30:00+08:00", True, "2026-10-10T21:31:00+08:00")],
         "Сүүлд шинэчилсэн 10-10 21:31", True),
        # the latest run (any kind) failed -> red even though the bills are fresh
        ([_run("bills", "2026-10-12T14:30:00+08:00", True, "2026-10-12T14:31:00+08:00"),
          _run("acc_txn", "2026-10-12T14:45:00+08:00", False, "2026-10-12T12:15:00+08:00")],
         "Сүүлд шинэчилсэн 14:31 · сүүлийн оролдлого амжилтгүй", True),
        # still running (ok null) is not a failure
        ([_run("bills", "2026-10-12T14:30:00+08:00", True, "2026-10-12T14:31:00+08:00"),
          _run("bills", "2026-10-12T14:59:00+08:00", None, "2026-10-12T14:31:00+08:00")],
         "Сүүлд шинэчилсэн 14:31", False),
        # acc-txn successes do not count as "receipts read"; never an ok bills run -> red, no time
        ([_run("acc_txn", "2026-10-12T14:15:00+08:00", True, "2026-10-12T14:16:00+08:00")],
         "Сүүлд шинэчилсэн: —", True),
    ],
)
def test_sync_view(runs, text, red):
    assert logic.sync_view({"connected": True, "runs": runs}, NOW) == {"text": text, "red": red}



@pytest.mark.parametrize(
    ("now", "ok", "red"),
    [
        ("2026-10-12T21:59:00+08:00", True, True),    # 21:59, update 18:31 (3 h 28 min old) -> red
        ("2026-10-12T22:00:00+08:00", True, False),   # quiet from 22:00: age is not red
        ("2026-10-13T03:00:00+08:00", True, False),   # night
        ("2026-10-13T06:59:00+08:00", True, False),   # still quiet
        ("2026-10-13T07:00:00+08:00", True, True),    # day again: 22:00-old update is red until a run
        ("2026-10-13T03:00:00+08:00", False, True),   # night, but the latest run failed -> red
        ("2026-10-12T19:00:00+00:00", True, False),   # 03:00 UB given in UTC: quiet hours use UB time
    ],
)
def test_sync_view_quiet_hours(now, ok, red):
    """PM 9.6b-5 review: 22:00-07:00 UB only a failed latest run is red, not the age."""
    runs = [_run("bills", "2026-10-12T18:30:00+08:00", ok, "2026-10-12T18:31:00+08:00")]
    assert logic.sync_view({"connected": True, "runs": runs}, _dt.fromisoformat(now))["red"] is red


# --- «Хяналтын самбар» 9.12: period KPIs + segment cards ----------------------------------

def test_period_tiles_and_range() -> None:
    stats = {"period": "week", "date_from": "2026-10-05", "date_to": "2026-10-08", "services": 2,
             "new_vehicles": 2, "liters": 78.0, "reminders_sent": 1200}
    assert logic.period_tiles(stats) == [("2", "", "Үйлчилгээ"), ("2", "", "Шинэ машин"), ("78", "л", "Литр"),
                                         ("1 200", "", "Сануулга илгээсэн")]
    assert logic.period_tiles({**stats, "liters": 40.5})[2] == ("40.5", "л", "Литр")
    assert logic.period_range_text(stats) == "2026-10-05 – 2026-10-08"
    assert logic.period_range_text({"date_from": "2026-10-08", "date_to": "2026-10-08"}) == "2026-10-08"
    assert list(logic.PERIOD_LABELS.values()) == ["Өнөөдөр", "Энэ 7 хоног", "Энэ сар"]


def test_segment_cards_order_counts_and_hints() -> None:
    """Approved plan: Бүгд · Байнгын · Шинэ · Эргэж ирээгүй; «Давтан» is under «Бүгд» as a hint only."""
    stats = {"as_of": "2026-10-08", "total": 40, "at_risk_days": 150,
             "counts": {"new": 9, "returning": 12, "loyal": 19, "at_risk": 0}}
    cards = logic.segment_cards(stats)
    assert [(c["segment"], c["label"], c["count"], c["hint"]) for c in cards] == [
        (None, "Бүгд", 40, "12 нь 2 удаа"), ("loyal", "Байнгын", 19, "3+ удаа"),
        ("new", "Шинэ", 9, "1 удаа"), ("at_risk", "Эргэж ирээгүй", 0, "150+ хоног")]
    assert logic.segment_cards({**stats, "at_risk_days": 120})[3]["hint"] == "120+ хоног"  # from the API


def test_segment_filter_counts_and_names_the_excel_line() -> None:
    assert "segment" in logic.FILTER_KEYS
    assert logic.active_filter_count({"segment": "loyal"}) == 1
    assert logic.filters_text("", {"segment": "at_risk"}, {}) == "Сегмент: Эргэж ирээгүй"


def test_picked_row_marker_or_any_cell() -> None:
    """9.12-3: a click on any cell opens the truck, like its row marker; nothing picked = None."""
    assert logic.picked_row([2], []) == 2
    assert logic.picked_row([], [(4, "Компани")]) == 4
    assert logic.picked_row([1], [(4, "Тос")]) == 1          # the row marker wins
    assert logic.picked_row([], []) is None


# ---------------------------------------------------------------- task 9.14a-3: km/day texts

PACE = {"unit": "km", "rate_per_day": 286.6, "source": "services", "reading_date": None, "next_due_date": "2026-10-01"}


def test_pace_title_text() -> None:
    assert logic.pace_title_text(PACE) == "287 км/өдөр"
    assert logic.pace_title_text(PACE | {"source": "reading", "rate_per_day": 350.0}) == "350 км/өдөр"
    assert logic.pace_title_text(PACE | {"rate_per_day": None}) == logic.pace_title_text(None) == "Мэдээлэл алга"
    assert logic.pace_title_text(PACE | {"unit": "hours", "rate_per_day": 8.72}) == "8.7 цаг/өдөр"
    assert (logic.pace_label(PACE), logic.pace_label({"unit": "hours"}), logic.pace_label(None)) == \
        ("Км/өдөр", "Цаг/өдөр", "Км/өдөр")


def test_next_due_text() -> None:
    card = {"last_service": {"target_km": 270500}, "pace": PACE}
    assert logic.next_due_text(card) == "~2026-10-01"
    assert logic.next_due_text(card | {"pace": PACE | {"next_due_date": None}}) is None
    assert logic.next_due_text({"last_service": {"target_km": None}, "pace": PACE}) is None   # mine truck
    assert logic.next_due_text(None) is None


@pytest.mark.parametrize(("reason", "unit", "text"), [
    (None, "km", ""),
    ("not_higher", "km", "Өмнөхөөс бага буюу тэнцүү — тооцоонд ашиглахгүй"),
    ("too_slow", "km", "Өдөрт 20 км-ээс бага — тооцоонд ашиглахгүй"),
    ("too_fast", "km", "Өдөрт 1 200 км-ээс их — тооцоонд ашиглахгүй"),
    ("too_fast", "hours", "Өдөрт 24 цагаас их — тооцоонд ашиглахгүй"),
    ("plate_mismatch", "km", "Дугаар таарахгүй — тооцоонд ашиглахгүй"),     # 9.15a-3
])
def test_flag_text(reason: str | None, unit: str, text: str) -> None:
    assert logic.flag_text(reason, unit) == text


def test_flag_reason_and_flagged_meta_text() -> None:
    """9.15a-3 «Шалгах» row: the short reason and 'km · date'."""
    assert logic.flag_reason_text("plate_mismatch") == "Дугаар таарахгүй"
    assert logic.flag_reason_text(None) == ""
    assert logic.flagged_meta_text({"unit": "km", "value": 871234.0, "reading_date": "2026-11-04"}) == \
        "871 234 км · 2026-11-04"


def test_reading_text_and_preview_rows() -> None:
    assert logic.reading_text({"unit": "km", "value": 116000.0, "reading_date": "2026-10-11", "source": "manual"}) == \
        "2026-10-11 · 116 000 км · Жолоочийн хариу"
    assert logic.reading_text({"unit": "hours", "value": 13300.5, "reading_date": "2026-10-10", "source": "service"}) == \
        "2026-10-10 · 13 300.5 мц · Тос солилт"
    ok = {"unit": "km", "status": "ok", "rate_per_day": 400.0,
          "pace": {"unit": "km", "next_due_date": "2026-10-01", "reminder_on": "2026-10-11"}}
    assert logic.preview_rows(ok) == [("Км/өдөр", "400"), ("Дараагийн солилт", "~2026-10-01"), ("Сануулга", "2026-10-11")]
    flagged = ok | {"status": "flagged", "rate_per_day": -25.0}
    assert logic.preview_rows(flagged) == [("Км/өдөр", "-25")]


def test_km_api_errors_in_mongolian() -> None:
    assert logic.error_messages(422, "reading_date must be after the latest service (2026-09-01)") == \
        ["Огноо нь сүүлийн тос солилтоос хойш байх ёстой."]
    assert logic.error_messages(422, [{"msg": "Input should be greater than 0"}]) == ["0-ээс их тоо оруулна уу."]



# ---------------------------------------------------------------- task 9.16b: manual payment


@pytest.mark.parametrize(("raw", "expected"), [
    (None, (None, None)), ("", (None, None)), ("   ", (None, None)),
    ("85000", (85000, None)), ("85 000", (85000, None)), ("85\u00a0000", (85000, None)), ("85,000₮", (85000, None)),
    ("0", (0, None)), (120000, (120000, None)), ("100 000 000", (100_000_000, None)),
    ("85.5", (None, logic.PRICE_NOT_WHOLE)), ("-5", (None, logic.PRICE_NOT_WHOLE)), ("abc", (None, logic.PRICE_NOT_WHOLE)),
    ("100000001", (None, logic.PRICE_TOO_BIG)), (-1, (None, logic.PRICE_NOT_WHOLE)),
])
def test_parse_price(raw, expected):
    assert logic.parse_price(raw) == expected


def test_price_texts():
    assert logic.price_input_text(85000) == "85 000" and logic.price_input_text(None) == ""
    assert logic.price_text(85000) == "85 000₮" and logic.price_text(0) == "0₮"
    assert logic.price_text(None) == "Үнэ оруулаагүй"


def test_build_payload_sends_price_only_when_given():
    form = {**logic.empty_form(), "odometer_km": 1000, "oil_grade": "15W-40", "liters": 30.0, "paid": "unpaid",
            "payer": "driver", "driver_phone": "99110001", "filter_choice": "none"}
    payload, errors = logic.build_service_payload("plate", "1234 УБА", True, {**form, "price_mnt": "85 000"})
    assert not errors and payload["price_mnt"] == 85000
    payload, errors = logic.build_service_payload("plate", "1234 УБА", True, form)
    assert not errors and "price_mnt" not in payload
    _, errors = logic.build_service_payload("plate", "1234 УБА", True, {**form, "price_mnt": "1.5"})
    assert errors == [logic.PRICE_NOT_WHOLE]


def test_prefill_never_copies_the_price():
    card = {"last_service": {"oil_grade": "15W-40", "liters": 30.0, "price_mnt": 85000}, "company": {"name": "x"}}
    assert logic.prefill_from_card(card)["price_mnt"] is None


def _svc(status, price=80000, **more):
    return {"id": 7, "payment_status": status, "price_mnt": price, **more}


def test_payment_view_null_shows_nothing():
    assert logic.payment_view(_svc(None)) is None and logic.payment_view(None) is None


def test_payment_view_per_status():
    pending = logic.payment_view(_svc("pending"), due_hours=24)
    assert (pending["label"], pending["price"], pending["actions"]) == ("Хүлээгдэж байна", "80 000₮", ["paid", "unpaid"])
    assert pending["note"] == "24 цагийн дараа Авлага болно"
    unpaid = logic.payment_view(_svc("unpaid", None, service_date="2026-11-10", unpaid_since="2026-11-12T18:00:00Z"))
    assert (unpaid["label"], unpaid["price"], unpaid["actions"]) == ("Авлага", "Үнэ оруулаагүй", ["paid"])
    # 9.16c: the SERVICE day + days since it (was «2026-11-13-наас», the unpaid-since day)
    assert unpaid["note"] == logic.service_age_text("2026-11-10") and unpaid["note"].startswith("11-10-ны үйлчилгээ · ")
    assert "11-13" not in unpaid["note"]
    paid = logic.payment_view(_svc("paid", paid_at="2026-11-14T07:20:00Z"))
    assert (paid["actions"], paid["note"]) == (["undo_paid"], "Төлсөн: 2026-11-14 15:20")


def test_payment_view_price_zero_has_no_buttons():
    """PM Q3: price 0 = «Төлсөн», no «Авлага» and no «Буцаах» (the API refuses both)."""
    view = logic.payment_view(_svc("paid", 0))
    assert view["actions"] == [] and view["price"] == "0₮" and "төлөх зүйлгүй" in view["note"]


def test_payment_error_text():
    assert logic.payment_error_text(409, {"code": "not_tracked"}) == logic.PAYMENT_CONFLICTS["not_tracked"]
    assert logic.payment_error_text(409, {"code": "price_zero"}).startswith("Үнэ 0₮")
    assert logic.payment_error_text(404, "x") == "Үйлчилгээ олдсонгүй. Хуудсаа шинэчилнэ үү."
    assert "бүхэл тоо" in logic.payment_error_text(422, [{"msg": "x"}])
    assert logic.payment_error_text(0, "down").startswith("Сервертэй холбогдож")


def test_unpaid_notice():
    assert logic.unpaid_notice(None) is None
    assert logic.unpaid_notice({"history": [_svc("pending"), _svc(None)]}) is None
    one = logic.unpaid_notice({"history": [{**_svc("unpaid"), "service_date": "2026-11-12"}]})
    assert one == {"text": "Өмнөх үйлчилгээ (2026-11-12) төлөгдөөгүй", "amount": "80 000₮", "service_ids": [7],
                   "need_price": []}
    two = logic.unpaid_notice({"history": [
        {"id": 9, "payment_status": "unpaid", "price_mnt": None, "service_date": "2026-11-20"},
        {"id": 7, "payment_status": "unpaid", "price_mnt": 80000, "service_date": "2026-11-12"}]})
    assert two["text"] == "Өмнөх үйлчилгээ (2026-11-12) төлөгдөөгүй" and two["service_ids"] == [7, 9]
    assert two["amount"] == "нийт 2 үйлчилгээ · 80 000₮ · Үнэ оруулаагүй: 1"
    assert two["need_price"] == []  # saved before Airtable task 3: paid without a price, as before
    new = logic.unpaid_notice({"history": [{"id": 9, "payment_status": "unpaid", "price_mnt": None, "payer": "driver",
                                            "service_date": "2026-12-28"}]})
    assert new["need_price"] == [(9, "2026-12-28", 0)]


def test_receivable_tiles_and_rows():
    body = {"total_mnt": 340000, "count": 6, "count_no_price": 1, "trucks": [
        {"vehicle_id": 3, "identifier": "1234 УБА", "company_name": "Говь", "services": 2, "amount_mnt": 160000,
         "services_no_price": 1, "oldest_service_date": "2026-11-05", "oldest_unpaid_since": "2026-11-13T10:00:00+08:00",
         "driver_phone": "99112233"}]}
    assert logic.receivable_tiles(body) == [("340 000", "₮", "Авлага"), ("6", "", "Авлагатай үйлчилгээ")]
    assert logic.receivable_tiles(None) == [("0", "₮", "Авлага"), ("0", "", "Авлагатай үйлчилгээ")]
    (row,) = logic.receivable_rows(body)
    assert row == {"vehicle_id": 3, "plate": "1234 УБА", "company": "Говь", "amount": "160 000₮",
                   "what": "2 үйлчилгээ · Үнэ оруулаагүй: 1", "service": logic.service_age_text("2026-11-05"),
                   "phone": "9911 2233", "tel": "tel:99112233", "payer": "", "approver": "", "approver_tel": None}
    assert row["service"].startswith("11-05-ны үйлчилгээ · ") and "11-13" not in row["service"]  # never unpaid_since
    (only_unpriced,) = logic.receivable_rows({"trucks": [{"identifier": "9012 УБТ", "services": 1, "amount_mnt": 0,
                                                          "services_no_price": 1}]})
    assert (only_unpriced["amount"], only_unpriced["what"]) == ("Үнэ оруулаагүй", "1 үйлчилгээ")


def test_service_age_text_counts_days_in_ulaanbaatar():
    """9.16c: «MM-DD-ны үйлчилгээ · N хоног», N = days from the service to today (UB calendar)."""
    from datetime import date as d
    assert logic.service_age_text("2026-11-13", today=d(2026, 11, 30)) == "11-13-ны үйлчилгээ · 17 хоног"
    assert logic.service_age_text("2026-11-30", today=d(2026, 11, 30)) == "11-30-ны үйлчилгээ · 0 хоног"
    assert logic.service_age_text("2025-12-31", today=d(2026, 1, 2)) == "12-31-ны үйлчилгээ · 2 хоног"
    assert logic.service_age_text(None) == logic.service_age_text("bad") == ""
    # no day given -> today in Ulaanbaatar (UTC+8), not the machine's clock
    from datetime import datetime
    ub_today = datetime.now(logic.UB).date()
    assert logic.service_age_text(ub_today.isoformat()).endswith("· 0 хоног")


def test_payment_cell_and_colors():
    """9.16c «Төлбөр» column: label + price, label only without a price, None (empty) before 9.16b;
    each text gets its status tint (the card badge colors)."""
    rows = [{"last_service": {"payment_status": "unpaid", "price_mnt": 50000}},
            {"last_service": {"payment_status": "paid", "price_mnt": None}},
            {"last_service": {"payment_status": "pending", "price_mnt": 85000}},
            {"last_service": {"payment_status": None}}, {"last_service": None},
            {"last_service": {"payment_status": "unpaid", "price_mnt": 50000}}]
    cells = [r[logic.PAYMENT_COLUMN] for r in logic.search_table_rows(rows)]
    assert cells == [["Авлага · 50 000₮"], ["Төлсөн"], ["Хүлээгдэж байна · 85 000₮"], None, None, ["Авлага · 50 000₮"]]
    options, colors = logic.payment_column_colors(rows)
    assert options == ["Авлага · 50 000₮", "Төлсөн", "Хүлээгдэж байна · 85 000₮"]          # each once
    assert colors == [logic.PAYMENT_COLORS[s][1] for s in ("unpaid", "paid", "pending")]


def test_receivables_label():
    """9.16c: the collapsed list's one line."""
    assert logic.receivables_label({"total_trucks": 3, "total_mnt": 340000}) == "Авлагатай машинууд (3) · 340 000₮"
    assert logic.receivables_label(None) == "Авлагатай машинууд (0) · 0₮"


def test_plate_display_upper_case_screen_only():
    """9.16c: upper case on screen, spaces kept (not normalize_plate: that is the DB key, backend/common/plates.py)."""
    assert logic.plate_display("1234 уба") == "1234 УБА"
    assert logic.plate_display("  өү-12 ") == "ӨҮ-12"
    assert logic.plate_display(None) == logic.plate_display("") == "—"
    assert logic.search_table_rows([{"identifier": "0007 тес"}])[0]["Дугаар"] == "0007 ТЕС"
    assert logic.receivable_rows({"trucks": [{"identifier": "0007 тес"}]})[0]["plate"] == "0007 ТЕС"


def test_saved_payment_text_and_export_columns():
    assert logic.saved_payment_text({"payment_status": "pending", "price_mnt": 85000}) == "Үнэ: 85 000₮ · Хүлээгдэж байна"
    assert logic.saved_payment_text({"payment_status": "pending", "price_mnt": None}) == "Үнэ оруулаагүй · Хүлээгдэж байна"
    assert logic.saved_payment_text({"payment_status": None}) == ""
    assert logic.EXPORT_COLUMNS[-5:] == ("Үйлчилгээний үнэ (₮)", "Фильтр", "Фильтрийн үнэ (₮)", "Нийт (₮)", "Төлбөр")
    assert logic.PAYMENT_FILTER == ("unpaid", "pending", "paid")


# --- total service price: thousands may be left out (Ari 2026-12-27) ---------------------------

@pytest.mark.parametrize(("typed", "total", "asked"), [
    (None, None, False), (0, 0, False),
    (1, 1_000, False), (555, 555_000, False), (1224, 1_224_000, False), (9_999, 9_999_000, False),
    (10_000, 10_000, True), (85_000, 85_000, True), (99_999, 99_999, True),
    (100_000, 100_000, False), (1_224_000, 1_224_000, False),
])
def test_service_total(typed, total, asked) -> None:
    assert logic.service_total(typed) == total
    assert (logic.price_question(typed) is not None) == asked


def test_payload_has_the_full_amount() -> None:
    form = {"odometer_km": 1000, "oil_grade": "15W-40", "liters": 30.0, "price_mnt": "1 224", "paid": "paid",
            "filter_choice": "none"}
    payload, errors = logic.build_service_payload("plate", "1234УБА", False, form)
    assert errors == [] and payload["price_mnt"] == 1_224_000
    assert form["price_mnt"] == "1 224"          # the field is not rewritten, so nothing converts twice


# --- Airtable task 2: broken odometer ---------------------------------------------------------

def test_meter_text_of_a_broken_odometer() -> None:
    assert logic.service_meter_text({"odometer_broken": True, "odometer_km": None}) == "Спидометр ажиллахгүй"
    assert logic.service_meter_text({"odometer_broken": True, "engine_hours": 900.0}) == \
        "Спидометр ажиллахгүй · 900 мц"


def test_last_real_km_skips_broken_and_made_up() -> None:
    history = [{"odometer_km": None, "odometer_broken": True}, {"odometer_km": 1111111}, {"odometer_km": 200000}]
    assert logic.last_odometer_service({"history": history})["odometer_km"] == 200000


# --- «Км зөв үү?»: more than 1 500 km a day since the last real km -----------------------------

def _km_card(*history: tuple[str, int | None]) -> dict:
    """Newest first; km None = broken odometer."""
    return {"history": [{"service_date": d, "odometer_km": km, "odometer_broken": km is None} for d, km in history]}


@pytest.mark.parametrize(("km", "asked"), [
    (215_000, False), (260_000, False),          # 40 days: 375 and exactly 1 500 km a day
    (260_001, True), (2_150_000, True),
    (150_000, False), (1_111_111, False), (None, False)])  # lower / impossible / empty: other rules
def test_fast_km_question(km: int | None, asked: bool) -> None:
    text = logic.fast_km_question(km, _km_card(("2026-11-17", 200_000)), today=date(2026, 12, 27))
    assert (text is not None) == asked
    assert text is None or ("Км зөв үү?" in text and "200 000" in text)


def test_fast_km_same_day_counts_as_one_day() -> None:
    card, today = _km_card(("2026-12-27", 200_000)), date(2026, 12, 27)
    assert logic.fast_km_question(201_500, card, today) is None
    assert logic.fast_km_question(201_501, card, today) is not None


def test_fast_km_not_calculated_across_a_broken_visit() -> None:
    today = date(2026, 12, 27)
    assert logic.fast_km_question(900_000, _km_card(("2026-12-20", None), ("2026-11-17", 200_000)), today) is None
    assert logic.fast_km_question(900_000, _km_card(("2026-12-20", 1_111_111), ("2026-11-17", 200_000)), today)
    assert logic.fast_km_question(900_000, None, today) is None


# --- Airtable task 3: who pays ----------------------------------------------------------------

COMPANY = {"payer": "company", "payer_company_id": 901, "approved_by_name": " Туршилт Б. ",
           "approved_by_position": "Менежер", "approved_by_phone": "99110003"}


@pytest.mark.parametrize(("form", "sent", "problems"), [
    ({"paid": None}, {}, [logic.CHOOSE_PAID]),
    ({"paid": "paid", "price_mnt": "150000"}, {"paid": True}, []),
    ({"paid": "paid", "price_mnt": "150000", "driver_phone": ""}, {"paid": True}, []),
    ({"paid": "paid"}, {"paid": True}, [PRICE_NEEDED]),
    ({"paid": None, "price_mnt": "0", "driver_phone": ""}, {}, []),          # a free job is not asked
    ({"driver_phone": " "}, {}, [PHONE_NEEDED]),
    ({"driver_phone": "12345678"}, {}, [PHONE_WRONG]),
    ({"payer": None}, {}, [logic.CHOOSE_PAYER]),
    (COMPANY, {**COMPANY, "approved_by_name": "Туршилт Б."}, []),
    ({**COMPANY, "driver_phone": ""}, {**COMPANY, "approved_by_name": "Туршилт Б."}, [PHONE_NEEDED]),
    ({**COMPANY, "paid": "paid", "price_mnt": "150000"}, {"paid": True}, []),  # left over from before: not sent
    ({**COMPANY, "price_mnt": "0"}, {}, []),
])
def test_payment_part_of_the_payload(form: dict, sent: dict, problems: list[str]) -> None:
    payload, errors = logic.build_service_payload("plate", "0001 ТЕС", True, _filled(**form))
    names = {"paid", *COMPANY}
    assert ({k: v for k, v in payload.items() if k in names}, errors) == (sent, problems)


@pytest.mark.parametrize(("form", "line"), [
    ({"price_mnt": "555"}, "Жолооч төлнө · 9911 0001 · 555 000₮"),
    ({"driver_phone": None}, "Жолооч төлнө · утас оруулаагүй · Үнэ оруулаагүй"),
    ({"paid": "paid", "price_mnt": "555"}, "Төлсөн · 555 000₮"), ({"paid": "paid"}, None),
    ({"price_mnt": "0"}, "Үнэгүй · 0₮"), ({"paid": None, "price_mnt": "555"}, None), ({"price_mnt": "abc"}, None),
    ({**COMPANY, "price_mnt": "555"}, "Тест Гэрээт ХХК төлнө · 555 000₮ · баталсан: Туршилт Б."),
    ({**COMPANY, "payer_company_id": None}, None), ({"payer": None}, None)])
def test_payment_line(form: dict, line: str | None) -> None:
    assert logic.payment_line(_filled(**form), [{"id": 901, "name": "Тест Гэрээт ХХК"}]) == line
