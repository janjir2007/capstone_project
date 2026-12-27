"""Record screen (task 5.2, DESIGN v5 / T9 mockup; start + result rebuilt in 8.4): camera -> form -> saved.

Steps (st.session_state["rec_step"]):
- capture (8.4 mockup): square live view of the rear camera + round shutter (native_camera.camera;
  camera blocked/missing -> the phone's own camera button instead), then «Галерей» | «Гараар бичих»,
  then «Дугааргүй машин» (fleet-number mode, D-005). A photo -> POST /plates/recognize -> result.
- result (8.4, 9.16a): photo + status line + big editable plate field (empty when not read; also
  reached by «Гараар бичих», «Дугааргүй машин» and «Буруу»/«Засах»). Status (9.16a) = GET
  /vehicles/lookup of what is in the field: «Бүртгэлтэй машин» / «Шинэ машин» / «Утасны дугаар · N
  машин»; the field commits after a typing pause (live), and each value is looked up once. Empty
  field after a failed read -> orange «…гараар оруулна уу». «Үйлчилгээ бүртгэх» -> lookup -> form
  (disabled for a phone); «Хайх» -> the search screen with that value (one truck -> its card);
  «Дахин зураг авах» -> capture. A hidden «rec_unpaid» box at the bottom is kept for 9.16b.
- confirm: only for a fleet number that exists in one or more companies (D-005): «Аль компанийн
  машин бэ?» -> «Зөв, үргэлжлүүлэх». A plate goes straight to the form (T9: the form header
  shows the plate + «Бүртгэлтэй / Шинэ машин» + «Буруу»/«Засах» back to typing).
- form, two layouts (mockup):
  * «Машин танигдлаа» — an EXISTING truck read from a photo: plate strip, truck line,
    «Өмнөх удаа» + «Дараагийн солилт» (target km, 9.5a), then odometer and oil/driver rows from
    the last service with «Тос, жолооч өөрчлөх».
  * «Үйлчилгээ бүртгэх» — everything else (typed plate, from the card/search, new truck): header
    card, [new truck: company only for fleet numbers (T8, D-042) + model], «Энэ удаа» = odometer,
    oil grade (15W-40 · 10W-40 · 20W-50 · «Бусад»; default = last service, else 15W-40), liters
    stepper; «Жолооч» = name + phone.
  9.5a: no destination question any more (the DB columns and old values stay). Odometer not higher
  than the last one -> orange note under the field and a question on «Хадгалах» (below).
  «Хадгалах» -> POST /services; 409 (this truck already has a service today, nothing
  saved) -> «Энэ хоёр дахь үйлчилгээ юу?»: «Тийм, хоёр дахь үйлчилгээ» sends the form again with force=true.
  Airtable task 5 (frontend/filters.py): «Фильтр» must be answered; filters from us have their own price per
  piece, typed in full (1-999₮ is asked about). Service price + filters = the total used for the payment.
  9.16b: optional «Үйлчилгээний үнэ (₮)» in «Энэ удаа» (both layouts): typed as text, sent as price_mnt; never
  pre-filled. The amount is shown large under the field while typing.
  Airtable task 1 (rules: backend/common/input_checks.py): «Хадгалах» may first ask (rec_ask), one question
  at a time: a km not higher than the last one -> «Тоолуур солисон» / «Гүйлтээ засах»; a total price
  of 10 000-99 999 -> «Тийм, 85 000₮» / «Үнэ засах». Below 10 000 the thousands were left out: 1224 is sent
  as 1 224 000 (logic.service_total) and shown so under the field. An answer counts only for the value it
  was given for (rec_km_ok, rec_price_ok).
  More than 1 500 km a day since the last real km -> «Км зөв үү?» (rec_fast_ok).
  Airtable task 2: «Спидометр ажиллахгүй» under the km: no km is sent (odometer_broken); ticked beforehand
  when the last service had it. An impossible km is an error. A plate is shown as it is saved
  (capital Cyrillic); a new one of another shape than 4 digits + 3 letters gets a note.
- success: «Хадгалагдлаа» (+ 9.16b «Үнэ: 85 000₮ · Хүлээгдэж байна») -> «Дараагийн машин» / «Машины карт үзэх».
- 9.16b plate screen: a known truck with an «Авлага» service gets a warning ABOVE the buttons:
  «Өмнөх үйлчилгээ ({date}) төлөгдөөгүй» + amount, «Төлсөн» (POST /services/{id}/payment paid for each
  of its «Авлага» services) and «Үргэлжлүүлэх» (hides it for this plate; nothing is written). The data
  comes from the lookup the status line already made (no extra call).

The photo is kept only in this browser session (st.session_state) for the preview; it is
never stored and never sent anywhere except POST /plates/recognize (D-070).
Buttons use on_click callbacks: a callback runs BEFORE the screen is redrawn,
so it may change widget values (pre-fill, reset) and the step.
"""

import html
from functools import partial

import streamlit as st

from backend.common.input_checks import PHONE_WRONG, odometer_problem, phone_problem, total_amount
from frontend import api_client, common, filters, logic, native_camera

# the open question + the values already confirmed + the contract companies read for this form
ANSWERS = ("rec_ask", "rec_km_ok", "rec_fast_ok", "rec_price_ok", "rec_companies", "rec_companies_failed")
REC = "rec"  # the filters of this form (frontend/filters.py)
PLATE = "plate"  # keeps the price field of the plate screen apart from the card and the dashboard
NEW_VEHICLE = -1  # option in the "which company?" radio for fleet numbers
STEP = "rec_step"
# Fields typed/kept as they are; oil grade and model go through a choice widget (T6).
PLAIN_FIELDS = tuple(f for f in logic.FORM_FIELDS if f not in ("oil_grade", "vehicle_model"))


# --- state helpers -------------------------------------------------------------------

def _say(level: str, text: str) -> None:
    """Queue a message (success/info/warning/error) for the next draw."""
    st.session_state.setdefault("rec_msgs", []).append((level, text))


def _goto(step: str) -> None:
    st.session_state[STEP] = step


def _apply_form(values: dict) -> None:
    """Write form values into the widget keys (f_<field>, oil/model choice widgets)."""
    for name in PLAIN_FIELDS:
        st.session_state[f"f_{name}"] = values.get(name)
    st.session_state["f_odometer_broken"] = bool(values.get("odometer_broken"))  # a checkbox: never None
    st.session_state["f_price_mnt"] = logic.price_input_text(values.get("price_mnt"))  # 9.16b: a text field
    filters.reset(REC)  # never pre-filled: asked every time
    st.session_state.pop("f_payer", None)  # set when it is drawn, see _payment_inputs
    oil_choice, oil_other = logic.split_choice(values.get("oil_grade"), logic.OIL_GRADES, logic.DEFAULT_OIL_GRADE)
    st.session_state["f_oil_choice"], st.session_state["f_oil_other"] = oil_choice, oil_other
    model = (values.get("vehicle_model") or "").strip() or None
    st.session_state["rec_model_seed"] = model  # an old value not in the list still shows
    st.session_state["f_model_choice"], st.session_state["f_model_other"] = model, None


def _form_values() -> dict:
    """Current form values, with oil grade and model resolved from their choice widgets."""
    form = {name: st.session_state.get(f"f_{name}") for name in PLAIN_FIELDS}
    form["oil_grade"] = logic.resolve_choice(st.session_state.get("f_oil_choice"), st.session_state.get("f_oil_other"))
    form["vehicle_model"] = logic.resolve_choice(st.session_state.get("f_model_choice"),
                                                 st.session_state.get("f_model_other"))
    return form | filters.read(REC)


def _reset() -> None:
    """Forget the current truck (and its photo); start again at the camera."""
    for key in ("rec_checked", "rec_choice", "rec_dup", *ANSWERS, "rec_saved", "rec_manual", "rec_photo", "rec_photo_name",
                "rec_box", "rec_recognized", "rec_read", "rec_read_plate", "rec_photo_size", "rec_photo_error",
                "rec_status", "rec_unpaid_dismissed", "rec_unpaid_msg"):
        st.session_state.pop(key, None)
    st.session_state["rec_type"] = "plate"
    _apply_form(logic.empty_form())
    _goto("capture")


def _selected_card() -> dict | None:
    """The existing vehicle chosen for this service, or None (new vehicle)."""
    checked = st.session_state.get("rec_checked")
    if not checked or not checked["matches"]:
        return None
    choice = st.session_state.get("rec_choice", 0)
    if choice is None or choice == NEW_VEHICLE or choice >= len(checked["matches"]):
        return None
    return checked["matches"][choice]


def _set_checked(identifier_type: str, identifier: str, matches: list[dict]) -> None:
    st.session_state["rec_checked"] = {"identifier_type": identifier_type, "matches": matches,
                                       "identifier": logic.shown_identifier(identifier_type, identifier)}
    st.session_state["rec_choice"] = 0 if matches else NEW_VEHICLE
    for key in ("rec_dup", *ANSWERS):
        st.session_state.pop(key, None)


def _lookup(identifier_type: str, identifier: str, from_photo: bool = False) -> None:
    """GET /vehicles/lookup -> form (fleet number found in a company -> confirm), or a message and stay."""
    identifier = identifier.strip()
    if not identifier:
        _say("error", "Дугаараа оруулна уу.")
        return
    try:
        result = api_client.lookup(identifier)
    except api_client.ApiError as exc:
        for message in logic.error_messages(exc.status, exc.detail):
            _say("error", message)
        return
    if result.get("match_type") == "phone":
        _say("warning", "Энэ утасны дугаар байна. Машины дугаараа оруулна уу (утсаар хайх бол «Хайх»).")
        return
    matches = [v for v in result.get("vehicles", []) if v.get("identifier_type") == identifier_type]
    _set_checked(identifier_type, identifier, matches)
    if identifier_type == "fleet_no" and matches:
        _goto("confirm")  # which company's truck? (fleet numbers are unique per company, D-005)
        return
    _open_form(recognized=from_photo and bool(matches))


def _open_form(recognized: bool = False) -> None:
    """Pre-fill from the chosen truck's last service and show the form («Машин танигдлаа» layout
    for an existing truck read from a photo)."""
    _apply_form(logic.prefill_from_card(_selected_card()))
    st.session_state["rec_recognized"] = recognized
    _goto("form")


def _photo_preview() -> None:
    """The photo just taken/uploaded (session memory only, D-070)."""
    common.photo_preview(st.session_state.get("rec_photo"), st.session_state.get("rec_photo_name"))


def _take_photo(photo: native_camera.CapturedPhoto) -> None:
    """New photo -> recognize -> result screen (8.4: the plate is checked there, no auto lookup).

    Read -> the plate in the field; not read / recognizer down -> empty field. The widget key
    rec_manual may be set here because the result screen's field is not drawn in this run.
    """
    st.session_state["rec_photo"] = photo.getvalue()  # preview only; never stored or re-sent
    st.session_state["rec_photo_name"] = photo.name
    st.session_state["rec_photo_size"] = native_camera.size_text(photo)
    st.session_state.pop("rec_photo_error", None)
    with st.spinner("Дугаар таньж байна…"):
        plate, needs_manual, _message, box = common.recognize_photo_box(photo)
    st.session_state["rec_box"] = box
    st.session_state["rec_type"] = "plate"
    st.session_state["rec_read"] = "unread" if needs_manual else "read"
    st.session_state["rec_read_plate"] = None if needs_manual else plate
    st.session_state["rec_manual"] = "" if needs_manual else plate
    _goto("result")


def _photo_failed(failed: native_camera.PhotoFailed) -> None:
    """8.4b: the browser could not read the photo -> result screen, orange, empty field (type the
    plate). The JS error text is kept for the ?diag=1 line."""
    for key in ("rec_photo", "rec_box", "rec_read_plate", "rec_photo_size"):
        st.session_state.pop(key, None)
    st.session_state["rec_photo_error"] = f"{failed.error} ({failed.source or '?'})"
    st.session_state["rec_type"] = "plate"
    st.session_state["rec_read"] = "unread"
    st.session_state["rec_manual"] = ""
    _goto("result")


# --- callbacks -------------------------------------------------------------------------

def on_manual_open(identifier_type: str = "plate") -> None:
    """«Гараар бичих» / «Дугааргүй машин»: result screen without a photo, empty field."""
    for key in ("rec_photo", "rec_box", "rec_read", "rec_read_plate", "rec_photo_error"):
        st.session_state.pop(key, None)
    st.session_state["rec_manual"] = ""
    st.session_state["rec_type"] = identifier_type
    _goto("result")


def _plate_status(identifier_type: str, typed: str) -> tuple[str, str] | None:
    """9.16a: (kind, text) of what is in the plate field, or None for an empty field.

    Looked up once per value (kept in rec_status), so a redraw for another reason (a button,
    a photo-size line) does not call the API again; only a new value in the field does.
    """
    if not typed:
        return None
    cached = st.session_state.get("rec_status")
    if cached and cached["q"] == (identifier_type, typed):
        return cached["status"]
    try:
        result = api_client.lookup(typed)
    except api_client.ApiError:
        result = None  # status says «шалгаж чадсангүй»; «Үйлчилгээ бүртгэх» still shows the real error
    status = logic.plate_status(result, identifier_type)
    # 9.16b: the one truck of this type (if exactly one) is kept for the unpaid notice
    same = [v for v in (result or {}).get("vehicles") or [] if v.get("identifier_type") == identifier_type]
    card = same[0] if status[0] == "known" and len(same) == 1 else None
    st.session_state["rec_status"] = {"q": (identifier_type, typed), "status": status, "card": card}
    return status


def _status_card() -> dict | None:
    """The looked-up truck of the plate screen (9.16b), from the cache _plate_status filled."""
    return (st.session_state.get("rec_status") or {}).get("card")


def on_unpaid_paid(service_ids: list[int], need_price: list[tuple[int, str, int]]) -> None:
    """Plate screen «Төлсөн»: mark every «Авлага» service of this truck paid, then look it up again.
    Missing prices are asked first, one by one, so it never stops with only some of them paid."""
    if need_price:
        common.on_price_first(need_price[0][0], PLATE)
        return
    for sid in service_ids:
        try:
            api_client.set_payment(sid, "paid")
        except api_client.ApiError as exc:
            st.session_state["rec_unpaid_msg"] = ("error", logic.payment_error_text(exc.status, exc.detail))
            break
    else:
        st.session_state["rec_unpaid_msg"] = ("success", "Төлбөр бүртгэгдлээ.")
    st.session_state.pop("rec_status", None)  # the next draw asks the API again (fresh statuses)


def on_unpaid_price(service_ids: list[int], need_price: list[tuple[int, str, int]], sid: int, where: str,
                    kept: int | None = None) -> None:
    """The price of the first one in ``need_price`` was typed: save it, then the next one or «Төлсөн»."""
    price = common.save_first_price(sid, where, kept)
    if price is None:
        return
    st.session_state.pop("rec_status", None)  # the box shows the new amount
    st.session_state.pop(common.PAY_MSG, None)  # «Үнийг хадгаллаа.»: the last message says it all
    on_unpaid_paid([i for i in service_ids if i != sid or price > 0], need_price[1:])  # 0 = «Төлсөн» already


def on_unpaid_continue(q: tuple[str, str]) -> None:
    """«Үргэлжлүүлэх»: hide the warning for this plate (nothing is written; it stays «Авлага»)."""
    st.session_state["rec_unpaid_dismissed"] = q


def unpaid_box(identifier_type: str, typed: str) -> None:
    """9.16b: «Өмнөх үйлчилгээ (…) төлөгдөөгүй» + «Төлсөн» / «Үргэлжлүүлэх», above the buttons."""
    msg = st.session_state.pop("rec_unpaid_msg", None)
    if msg:
        getattr(st, msg[0])(msg[1])
    q = (identifier_type, typed)
    notice = logic.unpaid_notice(_status_card())
    if notice is None or st.session_state.get("rec_unpaid_dismissed") == q:
        return
    with st.container(key="rec_unpaid"):
        common.html_block(f'<div class="unpaid-box"><div class="t">{html.escape(notice["text"])}</div>'
                          f'<div class="a">{html.escape(notice["amount"])}</div></div>')
        need = notice["need_price"]
        if need and st.session_state.get(common.PAY_FIRST) == need[0][0]:
            common.show_pay_message(PLATE)
            common.html_block(f'<div class="pay-line">{html.escape(logic.price_first_text(need[0][1]))}</div>')
            common.price_field(need[0][0], PLATE, partial(on_unpaid_price, notice["service_ids"], need),
                               first=True, filters_mnt=need[0][2])
            return
        with st.container(horizontal=True, key="rec_unpaid_btns"):
            st.button("Төлсөн", key="btn_unpaid_paid", type="primary", width="stretch",
                      on_click=on_unpaid_paid, args=(notice["service_ids"], notice["need_price"]))
            st.button("Үргэлжлүүлэх", key="btn_unpaid_continue", width="stretch",
                      on_click=on_unpaid_continue, args=(q,))


def on_continue() -> None:
    """«Үйлчилгээ бүртгэх»: lookup -> form. «Машин танигдлаа» layout only if the read plate was kept as is."""
    typed = (st.session_state.get("rec_manual") or "").strip()
    from_photo = st.session_state.get("rec_read") == "read" and typed == st.session_state.get("rec_read_plate")
    _lookup(st.session_state.get("rec_type", "plate"), typed, from_photo=from_photo)


def on_confirm() -> None:
    """«Зөв, үргэлжлүүлэх» (fleet number): pre-fill from the chosen truck's last service."""
    _open_form()


def on_wrong() -> None:
    """«Буруу» / «Засах»: back to the result screen, plate kept for editing, no «таньлаа» banner."""
    checked = st.session_state.get("rec_checked") or {}
    st.session_state["rec_manual"] = checked.get("identifier", "")
    st.session_state["rec_type"] = checked.get("identifier_type", "plate")
    st.session_state.pop("rec_read", None)
    _goto("result")


def _send(payload: dict, force: bool) -> None:
    """POST /services and turn the answer into state + messages."""
    try:
        result = api_client.create_service(payload, force=force)
    except api_client.DuplicateService as exc:
        st.session_state["rec_dup"] = {"existing_id": exc.existing_service_id}
        return
    except api_client.ApiError as exc:
        st.session_state.pop("rec_companies", None)  # a contract may have ended: read the list again
        for message in logic.error_messages(exc.status, exc.detail):
            _say("error", message)
        return
    service = result.get("service") or {}
    saved = {"identifier": payload["identifier"], "vehicle_id": result.get("vehicle_id"),
             "vehicle_created": result.get("vehicle_created", False),
             "payment": logic.saved_payment_text(service)}  # 9.16b
    _reset()
    st.session_state["rec_saved"] = saved
    _goto("success")


def _typed_price() -> int | None:
    """The number in the price field as typed (not the full amount); None = empty or not a number."""
    return logic.parse_price(st.session_state.get("f_price_mnt"))[0]


def _question(payload: dict, card: dict | None) -> dict | None:
    """What to ask before saving, or None: {kind, value, text}. A value already confirmed is not asked again."""
    km, price = payload.get("odometer_km"), _typed_price()
    km_text = logic.odometer_question(km, card)
    if km_text and st.session_state.get("rec_km_ok") != km:
        return {"kind": "km", "value": km, "text": km_text}
    fast_text = logic.fast_km_question(km, card)
    if fast_text and st.session_state.get("rec_fast_ok") != km:
        return {"kind": "fast", "value": km, "text": fast_text}
    low = logic.price_question(price)
    if low and st.session_state.get("rec_price_ok") != price:
        return {"kind": "price", **low}
    piece = filters.question(REC)
    return {"kind": "unit", **piece} if piece else None


def on_save(second_service: bool = False) -> None:
    """«Хадгалах»: check the form, ask if something looks wrong, then POST. The answers call this again,
    so the form is always read as it is now. second_service = «Тийм, хоёр дахь үйлчилгээ» was pressed."""
    for key in ("rec_ask", "rec_dup"):
        st.session_state.pop(key, None)
    checked = st.session_state.get("rec_checked") or {}
    card = _selected_card()
    form = _form_values()
    if card:  # company is hidden for existing trucks; a fleet number still needs it (D-042)
        form["company_name"] = (card.get("company") or {}).get("name")
    payload, errors = logic.build_service_payload(
        identifier_type=checked.get("identifier_type", "plate"),
        identifier=checked.get("identifier"),
        is_new_vehicle=card is None,
        form=form,
    )
    if errors:
        for message in errors:
            _say("error", message)
        return
    question = _question(payload, card)
    if question:  # _save_buttons shows it; nothing sent yet
        st.session_state["rec_ask"] = question
        return
    if logic.odometer_question(payload.get("odometer_km"), card):  # confirmed: the meter was replaced
        payload["odometer_replaced"] = True
    _send(payload, force=second_service)


def on_value_ok(kind: str, value: int) -> None:
    """«Тоолуур солисон» / «Тийм, 85 000₮»: this km / price is right as typed."""
    st.session_state[f"rec_{kind}_ok"] = value
    on_save()


def on_unit_ok(code: str, price: int) -> None:
    """«Тийм, 45₮»: one piece of this filter really costs that."""
    filters.confirm(REC, code, price)
    on_save()


def on_cancel_ask() -> None:
    st.session_state.pop("rec_ask", None)


def on_cancel_dup() -> None:
    st.session_state.pop("rec_dup", None)


# --- arrival -----------------------------------------------------------------------------

if st.session_state.pop(common.REC_RESET, False):
    _reset()

# From the card («Тос солилт бүртгэх») or search («Шинэ машин бүртгэх»): straight to the form.
pending = st.session_state.pop(common.REC_PENDING, None)
if pending:
    card = pending["card"]
    _set_checked(pending["identifier_type"], pending["identifier"], [card] if card else [])
    _apply_form(logic.prefill_from_card(card))
    for key in ("rec_saved", "rec_photo", "rec_box"):
        st.session_state.pop(key, None)
    st.session_state["rec_recognized"] = False
    _goto("form")

step = st.session_state.get(STEP, "capture")
# Widget values are dropped when the user visits another screen mid-form; restore them.
if step == "form" and "f_oil_choice" not in st.session_state:
    _apply_form(logic.prefill_from_card(_selected_card()))

recognized = step == "form" and bool(st.session_state.get("rec_recognized")) and _selected_card() is not None
common.header("Машин танигдлаа" if recognized else "Үйлчилгээ бүртгэх", back=common.HOME_PAGE)
for level, text in st.session_state.pop("rec_msgs", []):
    getattr(st, level)(text)

checked = st.session_state.get("rec_checked")


# --- form parts (shared widget keys, so both layouts save the same way) ------------------

def _meter_inputs(is_fleet: bool, card: dict | None, label: str, show_prev: bool) -> None:
    last = (card or {}).get("last_service") or {}
    broken = bool(st.session_state.get("f_odometer_broken"))
    st.number_input(label, min_value=0, step=1000, key="f_odometer_km", placeholder="Одоогийн км", disabled=broken)
    real = logic.last_odometer_service(card)
    if show_prev and real:
        common.html_block(f'<div class="sub-note">Өмнөх: {logic.format_number(real["odometer_km"], "км")}</div>')
    st.checkbox(logic.ODOMETER_BROKEN, key="f_odometer_broken")
    km = None if broken else st.session_state.get("f_odometer_km")
    warning = None if km is None else (odometer_problem(int(km)) or logic.odometer_question(km, card)
                                         or logic.fast_km_question(km, card))
    if warning:  # shown as soon as the field is left; «Хадгалах» refuses or asks
        common.html_block(f'<div class="warn-note">{html.escape(warning)}</div>')
    if is_fleet or last.get("engine_hours") is not None:
        st.number_input("Моторын цаг", min_value=0.0, step=0.1, format="%.1f", key="f_engine_hours",
                        placeholder="мото цаг")


def _shape_note(plate: str) -> None:
    """Orange note under a NEW plate that is not 4 digits + 3 letters."""
    note = logic.plate_shape_note(plate)
    if note:
        common.html_block(f'<div class="warn-note">{note}</div>')


def _oil_inputs() -> None:
    st.segmented_control("Тос", options=[*logic.OIL_GRADES, logic.OTHER_CHOICE], key="f_oil_choice")
    if st.session_state.get("f_oil_choice") == logic.OTHER_CHOICE:
        st.text_input("Тосны төрөл (бичих)", key="f_oil_other", placeholder="5W-30")


def _liters_input(card: dict | None) -> None:
    """«Литр» left (+ «Ердийн: 30 л»), stepper right."""
    usual = (card or {}).get("usual_liters")
    sub = f'<div class="s">Ердийн: {logic.format_number(usual, "л")}</div>' if usual else ""
    with st.container(key="liters_row", horizontal=True, vertical_alignment="center",
                      horizontal_alignment="distribute"):
        common.html_block(f'<div><div class="k">Литр</div>{sub}</div>')
        st.number_input("Литр", min_value=0.0, step=1.0, format="%g", key="f_liters",
                        label_visibility="collapsed", width=170)


def _price_input() -> None:
    """9.16b: «Үйлчилгээний үнэ (₮)» without filters, optional; whole tugrik. The full amount that will be saved is shown large
    below. The field itself is never rewritten: 1224 stays 1224 there, so it cannot be converted twice.
    live: sent 0.1 s after the last key, so a quick «Хадгалах» (an iPhone may keep the field focused)
    does not save without the price."""
    st.text_input(logic.SERVICE_PRICE_LABEL, key="f_price_mnt", placeholder=logic.PRICE_HINT, live="100ms",
                  help="Заавал биш. Нийт дүн 0 бол «Төлсөн» болно.")
    common.html_block(f'<div class="sub-note">{logic.SERVICE_PRICE_NOTE}</div>')
    value, error = logic.parse_price(st.session_state.get("f_price_mnt"))
    if error:
        common.html_block(f'<div class="warn-note">{html.escape(error)}</div>')
    elif value is not None:
        common.html_block(f'<div class="price-big">{logic.money_text(logic.service_total(value))}</div>')
    if not error:
        filters.total_block(_full_price(), _filters_mnt())


def _full_price() -> int | None:
    """The amount that will be saved; None = empty or not a number."""
    return logic.service_total(_typed_price())


def _filters_mnt() -> int:
    answers = filters.read(REC)
    return logic.filters_sum(answers["filter_choice"], answers["filter_rows"])


def _total() -> int | None:
    """Service price + filters; None = the service price is missing. The payment questions follow this."""
    return total_amount(_full_price(), _filters_mnt())


def _unpaid() -> bool:
    """«Төлөөгүй» is chosen and something is owed: the phone moves into the payment part."""
    return st.session_state.get("f_paid") == logic.UNPAID and _total() != 0


def _phone_note(key: str) -> None:
    typed = (st.session_state.get(key) or "").strip()
    if typed and phone_problem(typed):
        common.html_block(f'<div class="warn-note">{html.escape(PHONE_WRONG)}</div>')


def _phone_input() -> None:
    """The driver's phone, drawn once: with the driver, or in the payment part when unpaid.
    live: like the price, it must not get lost when «Хадгалах» is pressed at once."""
    st.text_input("Утас", key="f_driver_phone", placeholder="9911 2233", live="100ms")
    _phone_note("f_driver_phone")


def _driver_inputs() -> None:
    st.text_input("Нэр", key="f_driver_name", live="100ms")
    if not _unpaid():
        _phone_input()


def _contract_companies() -> list[dict]:
    """Companies that can pay, read once per form (and again after a refused save)."""
    if "rec_companies" not in st.session_state:
        st.session_state.pop("rec_companies_failed", None)
        try:
            st.session_state["rec_companies"] = api_client.contract_companies()
        except api_client.ApiError:
            st.session_state["rec_companies"], st.session_state["rec_companies_failed"] = [], True
    return st.session_state["rec_companies"]


def _payment_inputs(card: dict | None) -> None:
    """Airtable task 3: «Төлсөн» / «Төлөөгүй» (nothing chosen in advance), then the phone and who pays.
    A free job (total 0) is not asked; without a price «Төлсөн» is not offered."""
    price = _full_price()
    if _total() == 0:
        return
    options = [logic.UNPAID] if price is None else [logic.PAID, logic.UNPAID]
    # Only reset a choice that is no longer possible. Writing None while nothing is chosen would send "empty"
    # to the browser on every redraw, and clear a quick tap. The same for the payer and the company below.
    if st.session_state.get("f_paid") not in (None, *options):
        st.session_state["f_paid"] = None  # the price was removed after «Төлсөн»
    st.segmented_control("Төлбөр", options, key="f_paid", format_func=logic.PAID_LABELS.get)
    note = logic.NO_PRICE_NO_PAID if price is None else logic.PARTLY_PAID
    common.html_block(f'<div class="sub-note" style="margin-top:0">{html.escape(note)}</div>')
    if not _unpaid():
        return
    _phone_input()
    before = ((card or {}).get("last_service") or {}).get("driver_phone")
    if before and before == logic.clean_phone(st.session_state.get("f_driver_phone")):
        common.html_block('<div class="sub-note" style="margin-top:0">Утас өмнөх үйлчилгээнээс бөглөгдсөн. '
                          'Өөр жолооч бол засна уу.</div>')
    companies = _contract_companies()
    payers = ["driver", "company"] if companies else ["driver"]
    # The driver pays unless «Компани» is chosen. Set here and not in _apply_form: Streamlit sends a value to
    # the browser only in the run that sets it, and this field is first drawn some runs later.
    if st.session_state.setdefault("f_payer", "driver") not in (None, *payers):
        st.session_state["f_payer"] = None  # no contract left: chosen again, never changed silently
    st.segmented_control("Төлөгч", payers, key="f_payer", format_func=logic.PAYER_LABELS.get)
    if st.session_state.get("rec_companies_failed"):
        common.html_block(f'<div class="warn-note">{logic.COMPANIES_NOT_LOADED}</div>')
    if st.session_state.get("f_payer") != "company":
        return
    names = {c["id"]: c["name"] for c in companies}
    if st.session_state.get("f_payer_company_id") not in (None, *names):
        st.session_state["f_payer_company_id"] = None
    st.selectbox("Төлөх компани", list(names), key="f_payer_company_id", index=None, format_func=names.get,
                 placeholder="Гэрээт компани сонгох")
    st.text_input("Баталсан хүний нэр", key="f_approved_by_name", live="100ms")
    st.text_input("Албан тушаал", key="f_approved_by_position", live="100ms")
    st.text_input("Баталсан хүний утас", key="f_approved_by_phone", placeholder="9911 2233", live="100ms")
    _phone_note("f_approved_by_phone")


def _payment_line() -> None:
    """Who pays and how much, right above «Хадгалах»: the payer cannot be changed in the app later."""
    form = _form_values()
    line = logic.payment_line(form, st.session_state.get("rec_companies") or [])
    if line is None:
        return
    final = f'<div class="sub-note" style="margin-top:0">{logic.PAYER_IS_FINAL}</div>' if _unpaid() else ""
    common.html_block(f'<div class="pay-line">{html.escape(line)}</div>{final}')


def _open_question() -> dict | None:
    """The question to show, or None; dropped when its km / price was edited after it was asked."""
    ask = st.session_state.get("rec_ask")
    if ask is None:
        return None
    if ask["kind"] == "unit":
        if ask == {"kind": "unit", **(filters.question(REC) or {})}:
            return ask
        on_cancel_ask()
        return None
    about_km = ask["kind"] in ("km", "fast")
    now = st.session_state.get("f_odometer_km") if about_km else _typed_price()
    broken = about_km and st.session_state.get("f_odometer_broken")
    if broken or now != ask["value"]:
        on_cancel_ask()
        return None
    return ask


def _save_buttons() -> None:
    _payment_line()
    dup = st.session_state.get("rec_dup")
    ask = _open_question()
    if ask and ask["kind"] == "km":
        st.warning(ask["text"])
        st.button("Тоолуур солисон", key="btn_km_ok", on_click=on_value_ok, args=("km", ask["value"]), width="stretch")
        st.button("Гүйлтээ засах", key="btn_km_fix", on_click=on_cancel_ask, type="primary", width="stretch")
    elif ask and ask["kind"] == "fast":
        st.warning(ask["text"])
        st.button("Гүйлтээ засах", key="btn_km_fix", on_click=on_cancel_ask, type="primary", width="stretch")
        st.button(f"Тийм, {logic.format_number(ask['value'], 'км')}", key="btn_fast_ok", on_click=on_value_ok,
                  args=("fast", ask["value"]), width="stretch")
    elif ask:
        st.warning(ask["text"])
        st.button("Үнэ засах", key="btn_price_fix", on_click=on_cancel_ask, type="primary", width="stretch")
        ok, args = ((on_unit_ok, (ask["code"], ask["value"])) if ask["kind"] == "unit"
                    else (on_value_ok, ("price", ask["value"])))
        st.button(ask["yes"], key="btn_price_ok", on_click=ok, args=args, width="stretch")
    elif dup:
        ref = f" (№{dup['existing_id']})" if dup.get("existing_id") else ""
        st.warning(f"Энэ машиныг өнөөдөр аль хэдийн бүртгэсэн{ref}. Энэ хоёр дахь үйлчилгээ юу?")
        st.button("Тийм, хоёр дахь үйлчилгээ", key="btn_save_force", on_click=on_save, args=(True,), width="stretch")
        st.button("Болих", on_click=on_cancel_dup, width="stretch")
    else:
        st.button("Хадгалах", key="btn_save", on_click=on_save, type="primary", width="stretch")


def form_recognized(card: dict, checked: dict) -> None:
    """Mockup «Машин танигдлаа»: existing truck read from a photo."""
    last = card.get("last_service") or {}
    common.plate_strip(st.session_state.get("rec_photo"), st.session_state.get("rec_box"))
    with st.container(key="card_truck"):
        seg = card.get("segment")
        sub = " · ".join(p for p in (logic.segment_label(seg) if seg else None,
                                     f"{card.get('service_count', 0)} удаа",
                                     (card.get("company") or {}).get("name")) if p)
        with st.container(key="vh_row", horizontal=True, vertical_alignment="center",
                          horizontal_alignment="distribute"):
            common.html_block(
                f'<div><div class="vh-big">{html.escape(checked["identifier"])}</div>'
                f'<div class="vh-sub" style="color:#4B5563">{common.segment_mark_html(seg)}'
                f'{html.escape(sub)}</div></div>')
            st.button("Буруу", key="btn_wrong", on_click=on_wrong, type="tertiary")
        rows = [("Өмнөх удаа", logic.prev_visit_text(last))]
        if last.get("target_km") is not None:  # 9.5a: target km instead of the predicted date; none for mine trucks
            rows.append(("Дараагийн солилт", logic.target_text(last)))
        common.html_block(common.kv_rows(rows, "sm"))

    common.section("Энэ удаагийн мэдээлэл")
    with st.container(key="card_fresh"):
        _meter_inputs(checked["identifier_type"] == "fleet_no", card, "Одоогийн гүйлт (км)", show_prev=False)
        filters.draw(REC)
        _price_input()
        _payment_inputs(card)
        form = _form_values()
        oil = f"{form['oil_grade'] or logic.NOT_GIVEN} · {logic.format_number(form['liters'], 'л')}"
        common.html_block(common.kv_rows([("Тос", oil),
                                          ("Жолооч", logic.driver_text(form["driver_name"], form["driver_phone"]))],
                                         "sm top"))
        with st.expander("Тос, жолооч өөрчлөх"):
            _oil_inputs()
            _liters_input(card)
            _driver_inputs()
    _save_buttons()
    if st.button("Машины карт бүтэн харах", key="link_card", type="tertiary", width="stretch"):
        common.go_card(card["id"])


def form_full(card: dict | None, checked: dict) -> None:
    """Mockup «Үйлчилгээ бүртгэх»: header card, [new truck], «Энэ удаа», «Жолооч»."""
    is_new = card is None
    is_fleet = checked["identifier_type"] == "fleet_no"
    last = (card or {}).get("last_service") or {}
    if is_new:
        status = f'<span style="color:#1F4E9D">{common._dot("#1F4E9D")}Шинэ машин</span>'
    else:
        status = (f'<span style="color:#1E7A4C">{common._dot("#1E7A4C")}'
                  f'Бүртгэлтэй · {card.get("service_count", 0)} удаа ирсэн</span>')
    with st.container(key="card_truck"):
        with st.container(key="vh_row", horizontal=True, vertical_alignment="center",
                          horizontal_alignment="distribute"):
            common.html_block(
                f'<div class="vh"><span class="vh-tile"><i></i></span><div>'
                f'<div class="vh-id">{html.escape(checked["identifier"])}</div>'
                f'<div class="vh-sub">{status}</div></div></div>')
            st.button("Засах", key="btn_wrong", on_click=on_wrong, type="tertiary")
        if is_new and not is_fleet:
            _shape_note(checked["identifier"])
    _photo_preview()

    if is_new:
        st.subheader("Машин")
        with st.container(key="card_vehicle_new"):
            if is_fleet:  # T8: only fleet numbers need a company (unique per company); plates get the default
                st.text_input("Компани / эзэмшигч", key="f_company_name", help="Хувь хүн бол эзэмшигчийн нэр")
            st.selectbox("Машины загвар", options=logic.model_options(st.session_state.get("rec_model_seed")),
                         index=None, placeholder="Хайх эсвэл сонгох", key="f_model_choice")
            if st.session_state.get("f_model_choice") == logic.OTHER_CHOICE:
                st.text_input("Машины загвар (бичих)", key="f_model_other")

    st.subheader("Энэ удаа")
    with st.container(key="card_fresh"):
        _meter_inputs(is_fleet, card, "Гүйлт (км)", show_prev=True)
        _oil_inputs()
        _liters_input(card)
        filters.draw(REC)
        _price_input()
        _payment_inputs(card)

    st.subheader("Жолооч")
    with st.container(key="card_driver"):
        _driver_inputs()
        if not is_new and (last.get("driver_name") or (last.get("driver_phone") and not _unpaid())):
            common.html_block('<div class="sub-note" style="margin-top:0">Өмнөх үйлчилгээнээс бөглөгдсөн. '
                              'Өөрчлөгдсөн бол засна уу.</div>')
    _save_buttons()


# --- steps ------------------------------------------------------------------------------

if step == "capture":
    photo = native_camera.camera("rec_cam")
    with st.container(key="rec_alt", horizontal=True):
        photo = native_camera.gallery_button("rec_gallery") or photo
        st.button("Гараар бичих", key="btn_manual", on_click=on_manual_open, width="stretch",
                  icon=":material/keyboard:")
    st.button("Дугааргүй машин", key="link_fleet_capture", on_click=on_manual_open, args=("fleet_no",),
              type="tertiary")
    common.html_block('<div class="muted" style="text-align:center">Зураг хадгалагдахгүй.</div>')
    if isinstance(photo, native_camera.PhotoFailed):
        _photo_failed(photo)
        st.rerun()
    elif photo is not None:
        _take_photo(photo)
        st.rerun()

elif step == "result":
    rec_type = st.session_state.get("rec_type", "plate")
    is_fleet = rec_type == "fleet_no"
    read = st.session_state.get("rec_read")
    common.photo_view(st.session_state.get("rec_photo"), st.session_state.get("rec_box"),
                      st.session_state.get("rec_photo_name"))
    # The field is drawn below, but its value is already in session_state (set by _take_photo,
    # on_manual_open, on_wrong, or the browser's last commit), so the status can come first.
    plate_status = _plate_status(rec_type, (st.session_state.get("rec_manual") or "").strip())
    if plate_status is None:
        if read == "unread":
            common.html_block('<div class="rec-banner warn">Дугаарыг уншиж чадсангүй — гараар оруулна уу</div>')
    else:
        kind, text = plate_status
        mark = common.icon("check") if kind == "known" else ""
        common.html_block(f'<div class="rec-banner {kind}">{mark}{html.escape(text)}</div>')
    with st.container(key="plate_field_read" if read == "read" else "plate_field"):
        # live: commits after a 400 ms typing pause (Streamlit's own debounce), so the status
        # follows the typing; 300–500 ms is Streamlit's advice when each commit calls an API.
        st.text_input("Парк дугаар" if is_fleet else "Улсын дугаар", key="rec_manual", live="400ms",
                      placeholder="HT-12" if is_fleet else "1234 УБА")
        if not is_fleet and plate_status is not None and plate_status[0] == "new":
            _shape_note(st.session_state["rec_manual"])
        elif not is_fleet and read != "read":
            common.html_block('<div class="sub-note" style="margin-top:0">4 тоо + 3 үсэг</div>')
    if st.session_state.get(common.DIAG):  # 8.4 / 8.4b phone check: size, or the browser's error
        for label, key in (("Зураг", "rec_photo_size"), ("Алдаа", "rec_photo_error")):
            if st.session_state.get(key):
                common.html_block(f'<div class="sub-note" style="margin-top:0">{label}: '
                                  f'{html.escape(st.session_state[key])}</div>')
    is_phone = plate_status is not None and plate_status[0] == "phone"
    unpaid_box(rec_type, (st.session_state.get("rec_manual") or "").strip())  # 9.16b: above the buttons (PM Q4)
    st.button("Үйлчилгээ бүртгэх", key="btn_continue", on_click=on_continue, type="primary", width="stretch",
              disabled=is_phone)  # a phone finds trucks; it cannot be the truck being serviced
    if st.button("Хайх", key="btn_find", width="stretch", icon=":material/search:"):
        typed = (st.session_state.get("rec_manual") or "").strip()
        if typed:
            st.session_state[common.SEARCH_PENDING] = typed  # search screen: one truck -> its card
            st.switch_page(common.SEARCH_PAGE)
        st.error("Дугаар эсвэл утсаа оруулна уу.")
    st.button("Дахин зураг авах", key="btn_retake", on_click=_reset, width="stretch", icon=":material/refresh:")

elif step == "confirm" and checked:
    matches = checked["matches"]
    _photo_preview()
    with st.container(key="card_confirm"):
        st.radio(
            "Аль компанийн машин бэ?",
            options=list(range(len(matches))) + [NEW_VEHICLE],
            format_func=lambda i: "Өөр компанийн шинэ машин" if i == NEW_VEHICLE
            else (matches[i].get("company") or {}).get("name", "?"),
            key="rec_choice",
        )
        card = _selected_card()
        common.plate_box(checked["identifier"], common.known_chip_html(card))
        if card:
            facts = [(card.get("company") or {}).get("name"), card.get("vehicle_model")]
            common.html_block(f'<div class="muted">{html.escape(" · ".join(f for f in facts if f))}</div>')
    st.button("Зөв, үргэлжлүүлэх", on_click=on_confirm, type="primary", width="stretch")
    st.button("Буруу байна — засах", on_click=on_wrong, width="stretch")

elif step == "form" and checked:
    if recognized:
        form_recognized(_selected_card(), checked)
    else:
        form_full(_selected_card(), checked)

elif step == "success" and st.session_state.get("rec_saved"):
    saved = st.session_state["rec_saved"]
    with st.container(key="card_success"):
        common.html_block('<div class="done">✓</div><div class="done-title">Хадгалагдлаа</div>')
        common.html_block(f'<div class="center"><span class="plate lg">{html.escape(saved["identifier"])}</span></div>')
        if saved["vehicle_created"]:
            common.html_block('<div class="muted" style="text-align:center">Шинэ машин бүртгэгдлээ</div>')
        if saved.get("payment"):  # 9.16b
            common.html_block(f'<div class="muted" style="text-align:center">{html.escape(saved["payment"])}</div>')
    st.button("Дараагийн машин", on_click=_reset, type="primary", width="stretch", icon=":material/photo_camera:")
    if saved.get("vehicle_id") and st.button("Машины карт үзэх", width="stretch"):
        common.go_card(saved["vehicle_id"])

else:  # unknown/stale step (e.g. state lost) -> start over
    _reset()
    st.rerun()
# 8.4: no «Гарах» on this screen (it stays on home and the other screens).
