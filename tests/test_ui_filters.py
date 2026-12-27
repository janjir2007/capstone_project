"""Airtable task 5 on the screens: the «Фильтр» question, prices per piece, the total everywhere, «Фильтр засах».

The fake backend and the helpers are those of tests/test_ui_app.py; every filter, truck and person is made up.
"""

from __future__ import annotations

import io
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from backend.common.input_checks import PAID_AMOUNT_CHANGES, PHONE_NEEDED, PRICE_NEEDED  # noqa: E402
from frontend import common, export, logic  # noqa: E402
from tests.test_ui_app import (CARD, DASHBOARD, FILTERS, RECORD, choose_paid, click, fake_api,  # noqa: E402, F401
                               html_blocks, on, open_card, pay_buttons, run_app, seed_existing, step, texts, to_form,
                               type_plate)

A, B = "FLT-901", "FLT-902"
KM = 215000


def pick(at: AppTest, *codes: str, where: str = "rec") -> AppTest:
    at = at.segmented_control(key=f"flt_choice_{where}").set_value("ours").run()
    return at.multiselect(key=f"flt_codes_{where}").set_value(list(codes)).run()


def priced(at: AppTest, code: str = A, quantity: int = 2, price: str = "45000", where: str = "rec") -> AppTest:
    at.selectbox(key=f"flt_qty_{where}_{code}").set_value(quantity)
    at.text_input(key=f"flt_price_{where}_{code}").set_value(price)
    return at


def form(fake: Any, price: str | None = "555", paid: str | None = "unpaid", known: bool = True) -> AppTest:
    """The form of a truck whose last phone is 99110002, with a km; the filters are not answered yet."""
    if known:
        seed_existing(fake)
    at = to_form(run_app(RECORD), "0002 ТЕС", paid=None, filters=None)
    at.number_input(key="f_odometer_km").set_value(KM)
    if price is not None:
        at.text_input(key="f_price_mnt").set_value(price)
    at.run()
    return choose_paid(at, paid) if paid else at


def saved(fake: Any, price: int | None = 555000, items: list[dict] | None = None, **more: Any) -> dict:
    """A truck whose latest service was saved with task 5."""
    fake.add_vehicle("0002 ТЕС", "Тест", service_date="2026-10-01", odometer_km=200000, oil_grade="10W-40", liters=32.0,
                     payer="driver", driver_phone="99110002",
                     items=[{"code": A, "quantity": 2, "unit_price_mnt": 45000}] if items is None else items)
    fake.services[-1].update({"price_mnt": price, "payment_status": "pending", "paid_at": None, "unpaid_since": None,
                              "amount_due": None, **more})
    return fake.services[-1]


# --- the form ---------------------------------------------------------------------------------


def test_question_must_be_answered_and_nothing_is_preselected(fake_api) -> None:
    at = form(fake_api)
    question = at.segmented_control(key="flt_choice_rec")
    assert question.value is None and [o.content for o in question.proto.options] == ["Солиогүй / өөрийнх нь", "Манайхаас"]
    at = click(at, "Хадгалах")
    assert texts(at.error) == ["Фильтр манайхаас орсон эсэхийг сонгоно уу."] and fake_api.posts == []


def test_filters_are_sent_with_the_price_as_typed(fake_api) -> None:
    at = pick(form(fake_api), A)
    assert "T901 · Тест фильтр А" in html_blocks(at)
    at = click(priced(at), "Хадгалах")                    # price typed, «Хадгалах» at once
    assert not at.exception and step(at) == "success"
    body = fake_api.posts[-1][0]
    assert body["items"] == [{"code": A, "quantity": 2, "unit_price_mnt": 45000}] and body["price_mnt"] == 555_000
    assert "Нийт: 645 000₮ (фильтр 90 000₮) · Хүлээгдэж байна · Төлөгч: Жолооч" in html_blocks(at)


def test_split_total_and_payment_line(fake_api) -> None:
    at = priced(pick(form(fake_api), A, B)).run()
    page = html_blocks(at)
    assert "2 × 45 000₮ = 90 000₮" in page
    assert "Үйлчилгээ 555 000₮ + фильтр 90 000₮" in page and "Нийт 645 000₮" in page
    assert "Жолооч төлнө · 9911 0002 · 645 000₮" in page
    page = html_blocks(priced(at, B, 1, "30000").run())
    assert "Үйлчилгээ 555 000₮ + фильтр 120 000₮" in page and "Нийт 675 000₮" in page


def test_price_label_says_without_filters(fake_api) -> None:
    at = form(fake_api)
    assert at.text_input(key="f_price_mnt").label == "Үйлчилгээний үнэ (₮)" and "Фильтр орохгүй" in html_blocks(at)


@pytest.mark.parametrize(("codes", "price", "message"), [
    ([], None, "Орсон фильтрээ сонгоно уу."),
    ([A], None, "Фильтр бүрийн нэг ширхгийн үнийг оруулна уу. Үнэгүй бол 0."),
    ([A], "12.5", logic.PRICE_NOT_WHOLE),
    ([A], "45000000", "Нэг ширхгийн үнэ хэт их байна (10 000 000₮ хүртэл).")])
def test_what_is_missing(fake_api, codes: list[str], price: str | None, message: str) -> None:
    at = pick(form(fake_api), *codes)
    at = click(priced(at, price=price) if price else at, "Хадгалах")
    assert texts(at.error) == [message] and fake_api.posts == []


def test_total_over_the_limit(fake_api) -> None:
    at = click(priced(pick(form(fake_api, "99 000 000"), A), quantity=2, price="1000000"), "Хадгалах")
    assert texts(at.error) == ["Нийт дүн хэт их байна (100 000 000₮ хүртэл)."] and fake_api.posts == []


def test_cheap_filter_is_asked_about_never_changed(fake_api) -> None:
    at = click(priced(pick(form(fake_api), A), price="45"), "Хадгалах")
    assert texts(at.warning) == ["Тест фильтр А: нэг ширхэг нь 45₮ зөв үү?"] and fake_api.posts == []
    at = click(at, "Үнэ засах")
    assert not texts(at.warning) and at.text_input(key=f"flt_price_rec_{A}").value == "45"
    at = click(click(at, "Хадгалах"), "Тийм, 45₮")
    assert step(at) == "success" and fake_api.posts[-1][0]["items"][0]["unit_price_mnt"] == 45


def test_cheap_question_goes_when_the_price_is_edited_and_asks_per_filter(fake_api) -> None:
    at = priced(priced(pick(form(fake_api), A, B), price="45"), B, 1, "45")
    at = click(at, "Хадгалах")
    at = priced(at, price="45000").run()
    assert not texts(at.warning)
    at = click(at, "Хадгалах")
    assert texts(at.warning) == ["Тест фильтр Б: нэг ширхэг нь 45₮ зөв үү?"]  # B was not confirmed by anything
    assert step(click(at, "Тийм, 45₮")) == "success"


def test_price_0_is_free_without_a_question(fake_api) -> None:
    at = click(priced(pick(form(fake_api, "0", None), A), price="0"), "Хадгалах")
    assert step(at) == "success" and "Үнэ: 0₮ · Төлсөн" in html_blocks(at)


def test_only_the_filter_is_charged(fake_api) -> None:
    """Service price 0 + a priced filter is a debt: payment and phone are asked."""
    at = priced(pick(form(fake_api, "0", None), A), quantity=1).run()
    at = click(at, "Хадгалах")
    assert texts(at.error) == [logic.CHOOSE_PAID]
    at = choose_paid(at, "unpaid")
    at.text_input(key="f_driver_phone").set_value("")
    at = click(at, "Хадгалах")
    assert texts(at.error) == [PHONE_NEEDED] and fake_api.posts == []
    at.text_input(key="f_driver_phone").set_value("99110003")
    assert step(click(at, "Хадгалах")) == "success"


def test_no_service_price_is_not_a_total(fake_api) -> None:
    at = priced(pick(form(fake_api, None), A)).run()
    page = html_blocks(at)
    assert "Жолооч төлнө · 9911 0002 · Үнэ оруулаагүй · фильтр 90 000₮" in page and "Нийт" not in page
    assert [o.content for o in at.segmented_control(key="f_paid").proto.options] == ["Төлөөгүй"]
    at = click(at, "Хадгалах")
    assert "Үнэ оруулаагүй · фильтр 90 000₮ · Хүлээгдэж байна" in html_blocks(at)


def test_changed_to_not_ours_sends_nothing(fake_api) -> None:
    at = priced(pick(form(fake_api), A)).run()
    at = at.segmented_control(key="flt_choice_rec").set_value("none").run()
    assert "Нийт 645 000₮" not in html_blocks(at) and "9911 0002 · 555 000₮" in html_blocks(at)
    click(at, "Хадгалах")
    assert fake_api.posts[-1][0]["items"] == []


def test_next_truck_starts_empty(fake_api) -> None:
    at = click(click(priced(pick(form(fake_api), A)), "Хадгалах"), "Дараагийн машин")
    at = type_plate(at, "0009 ТЕС")
    assert at.segmented_control(key="flt_choice_rec").value is None
    at = pick(at, A)
    assert at.selectbox(key=f"flt_qty_rec_{A}").value == 1 and not at.text_input(key=f"flt_price_rec_{A}").value


def test_another_plate_without_saving_starts_empty(fake_api) -> None:
    at = click(priced(pick(form(fake_api), A)).run(), "Засах")
    at.text_input(key="rec_manual").set_value("0009 ТЕС").run()
    at = click(at, "Үйлчилгээ бүртгэх")
    assert at.segmented_control(key="flt_choice_rec").value is None and "Нийт 645" not in html_blocks(at)


def test_answers_survive_the_other_questions(fake_api) -> None:
    """A km question, then the second-service question: the same filters are sent."""
    seed_existing(fake_api)
    fake_api._add_service(1, {"odometer_km": 201000, "oil_grade": "10W-40", "liters": 32.0,
                              "driver_phone": "99110002"})  # today
    at = to_form(run_app(RECORD), "0002 ТЕС", filters=None)
    at.number_input(key="f_odometer_km").set_value(190000)
    at.text_input(key="f_price_mnt").set_value("555")
    at = click(click(priced(pick(at.run(), A)), "Хадгалах"), "Тоолуур солисон")
    at = click(at, "Тийм, хоёр дахь үйлчилгээ")
    assert step(at) == "success" and fake_api.posts[-1][0]["items"][0]["unit_price_mnt"] == 45000


def test_first_values_reach_the_browser(fake_api) -> None:
    """Streamlit sends a value only in the run that sets it; quantity 1 is set when its field is first drawn."""
    at = pick(form(fake_api), A)
    assert at.selectbox(key=f"flt_qty_rec_{A}").proto.set_value
    at = at.text_input(key="f_driver_name").set_value("Тест Б.").run()
    assert not at.selectbox(key=f"flt_qty_rec_{A}").proto.set_value  # not again: that would undo a quick tap
    assert not at.segmented_control(key="flt_choice_rec").proto.set_value


@pytest.mark.parametrize(("stock", "message"), [([], "Фильтрийн жагсаалт хоосон байна."),
                                                (None, "Фильтрийн жагсаалтыг уншиж чадсангүй.")])
def test_no_list(fake_api, stock: list | None, message: str) -> None:
    fake_api.stock = stock
    at = form(fake_api).segmented_control(key="flt_choice_rec").set_value("ours").run()
    assert message in html_blocks(at) and not at.multiselect
    at = click(at, "Хадгалах")
    assert texts(at.error) == [logic.PICK_FILTER] and fake_api.posts == []
    fake_api.stock = FILTERS                                                         # copied meanwhile
    assert pick(at, A).multiselect
    at = at.segmented_control(key="flt_choice_rec").set_value("none").run()
    assert step(click(at, "Хадгалах")) == "success"


def test_old_list_shows_its_day(fake_api) -> None:
    now = datetime.now(timezone.utc)
    fake_api.filters_at = (now - timedelta(days=2)).isoformat()
    at = form(fake_api).segmented_control(key="flt_choice_rec").set_value("ours").run()
    assert "Жагсаалт" not in html_blocks(at)
    assert logic.filter_list_note("2026-12-23T23:30:00Z", datetime(2026, 12, 28, tzinfo=timezone.utc)) == (
        "Жагсаалт 2026-12-24-нийх")  # the Ulaanbaatar day
    assert logic.filter_list_note(None, now) == ""


def test_the_picker_searches_code_and_name(fake_api) -> None:
    at = form(fake_api).segmented_control(key="flt_choice_rec").set_value("ours").run()
    assert at.multiselect(key="flt_codes_rec").options == ["T901 · Тест фильтр А", "Тест фильтр Б"]


# --- card, dashboard, plate screen, Excel ---------------------------------------------------------


def test_the_same_total_everywhere(fake_api) -> None:
    saved(fake_api, payment_status="unpaid", unpaid_since="2026-10-02T10:00:00+08:00", amount_due=645000)
    card = html_blocks(open_card())
    assert '<span class="amt">645 000₮</span>' in card and "Авлага · 645\u00a0000₮" in card      # block + history
    assert "Үйлчилгээ 555 000₮ + фильтр 90 000₮" in card and "Тест фильтр А × 2" in card
    board = run_app(DASHBOARD)
    assert "645 000" in html_blocks(board)                                                        # «Авлага» tile
    assert "Авлага · 645\u00a0000₮" in html_blocks(on(board, DASHBOARD).button(key="dash_open_1").click().run())
    at = click(run_app(RECORD), "Гараар бичих")
    assert '<div class="a">645 000₮' in html_blocks(at.text_input(key="rec_manual").set_value("0002 ТЕС").run())
    rows = fake_api._search("", 100, None, True).json()["vehicles"]
    assert logic.payment_cell_text(rows[0]["last_service"]) == "Авлага · 645 000₮"                # dashboard table
    import openpyxl
    sheet = openpyxl.load_workbook(io.BytesIO(export.search_workbook(rows, date(2026, 10, 12), "x"))).active
    assert [c.value for c in sheet[export.HEADER_ROW + 1]][-5:] == [
        555000, "Тест фильтр А × 2", 90000, 645000, "Авлага"]


def test_missing_price_is_said_everywhere(fake_api) -> None:
    saved(fake_api, None, payment_status="unpaid", unpaid_since="2026-10-02T10:00:00+08:00")
    card = html_blocks(open_card())
    assert '<span class="amt">Үнэ оруулаагүй</span>' in card and "Авлага · Үнэ\u00a0оруулаагүй" in card
    assert "Үнэ оруулаагүй · фильтр 90 000₮" in card and "Авлага · 90" not in card
    at = click(run_app(RECORD), "Гараар бичих")
    at = at.text_input(key="rec_manual").set_value("0002 ТЕС").run()
    assert "Үнэ оруулаагүй · фильтр 90 000₮" in html_blocks(at)
    at = on(at, RECORD).button(key="btn_unpaid_paid").click().run()
    at = on(at, RECORD).text_input(key="pay_price_plate").set_value("555").run()
    assert "Нийт 645 000₮" in html_blocks(at)
    at = on(at, RECORD).button(key="pay_price_save_plate").click().run()
    assert fake_api.payments == [(1, "paid")] and fake_api.services[0]["total_mnt"] == 645000


def test_free_service_with_a_priced_filter_is_still_paid(fake_api) -> None:
    """«Төлсөн» without a price, then price 0: the filter is owed, so «Төлсөн» must really be sent."""
    saved(fake_api, None)
    at = click(open_card(), "Төлсөн")
    assert PRICE_NEEDED in " ".join(texts(at.error))
    at = on(at, CARD).text_input(key="pay_price_card").set_value("0").run()
    at = on(at, CARD).button(key="pay_price_save_card").click().run()
    assert fake_api.prices == [(1, 0)] and fake_api.payments == [(1, "paid")]


def edit(at: AppTest) -> AppTest:
    return on(at, CARD).button(key="pay_flt_open_card").click().run()


def save_edit(at: AppTest) -> AppTest:
    return on(at, CARD).button(key="pay_flt_save_card").click().run()


def test_correct_the_filters_on_the_card(fake_api) -> None:
    saved(fake_api)
    at = edit(open_card())
    assert at.segmented_control(key="flt_choice_card").value == "ours"
    assert at.multiselect(key="flt_codes_card").value == [A]
    assert at.selectbox(key=f"flt_qty_card_{A}").value == 2
    assert at.text_input(key=f"flt_price_card_{A}").value == "45 000"
    at.selectbox(key=f"flt_qty_card_{A}").set_value(1)
    at = on(at, CARD).run()
    assert "Нийт 600 000₮" in html_blocks(at)
    at = save_edit(at)
    assert fake_api.item_puts == [(1, [{"code": A, "quantity": 1, "unit_price_mnt": 45000}])]
    assert "Фильтрийг хадгаллаа." in texts(at.success) and '<span class="amt">600 000₮</span>' in html_blocks(at)
    assert not at.multiselect                                                        # closed


def test_take_the_filters_off(fake_api) -> None:
    saved(fake_api)
    at = edit(open_card())
    at.segmented_control(key="flt_choice_card").set_value("none")
    at = save_edit(on(at, CARD).run())
    assert fake_api.item_puts == [(1, [])] and '<span class="amt">555 000₮</span>' in html_blocks(at)


def test_edit_asks_about_a_cheap_filter_and_cancel_keeps_everything(fake_api) -> None:
    saved(fake_api)
    at = edit(open_card())
    at.text_input(key=f"flt_price_card_{A}").set_value("45")
    at = save_edit(on(at, CARD).run())
    assert texts(at.warning) == ["Тест фильтр А: нэг ширхэг нь 45₮ зөв үү?"] and fake_api.item_puts == []
    at = on(at, CARD).button(key="pay_flt_ok_card").click().run()
    assert fake_api.item_puts[0][1][0]["unit_price_mnt"] == 45
    at = on(edit(at), CARD).button(key="pay_flt_cancel_card").click().run()
    assert not at.multiselect and len(fake_api.item_puts) == 1


def test_paid_amount_is_not_changed(fake_api) -> None:
    saved(fake_api, payment_status="paid", paid_at="2026-10-02T10:00:00+08:00")
    at = edit(open_card())
    at.selectbox(key=f"flt_qty_card_{A}").set_value(3)
    at = save_edit(on(at, CARD).run())
    assert texts(at.error) == [PAID_AMOUNT_CHANGES] and fake_api.item_puts == []
    assert at.multiselect                                                            # still open


def test_edit_that_makes_a_debt_asks_for_the_phone(fake_api) -> None:
    saved(fake_api, 0, [], payment_status="paid", driver_phone=None)
    at = edit(open_card())
    assert at.segmented_control(key="flt_choice_card").value == "none"
    at = pick(at, A, where="card")
    at = save_edit(on(priced(at, quantity=1, where="card"), CARD).run())
    assert texts(at.error) == [PHONE_NEEDED]
    at = on(at, CARD).text_input(key="pay_phone_card").set_value("99110003").run()
    at = on(at, CARD).button(key="pay_phone_yes_card").click().run()
    assert fake_api.services[0]["driver_phone"] == "99110003" and fake_api.services[0]["total_mnt"] == 45000
    assert len(pay_buttons(at)) >= 1


def test_cancelled_phone_shows_the_saved_filters_again(fake_api) -> None:
    saved(fake_api, 0, [{"code": A, "quantity": 2, "unit_price_mnt": 0}], payment_status="paid", driver_phone=None)
    at = edit(open_card())
    at.text_input(key=f"flt_price_card_{A}").set_value("45000")
    at = save_edit(on(at, CARD).run())
    assert texts(at.error) == [PHONE_NEEDED]
    at = on(at, CARD).button(key="pay_phone_no_card").click().run()
    assert at.multiselect(key="flt_codes_card").value == [A] and at.text_input(key=f"flt_price_card_{A}").value == "0"
    assert fake_api.item_puts == []


def test_a_filter_that_left_the_list_can_be_kept(fake_api) -> None:
    saved(fake_api)
    fake_api.stock = [FILTERS[1]]
    at = edit(open_card())
    assert at.multiselect(key="flt_codes_card").value == [A]
    save_edit(at)
    assert fake_api.item_puts[0][1][0]["code"] == A


def test_old_service_has_no_filter_button(fake_api) -> None:
    saved(fake_api, 80000, [], filters_supplied=None)
    at = open_card()
    assert '<span class="amt">80 000₮</span>' in html_blocks(at)
    assert not [b for b in at.button if b.label == "Фильтр засах"]


def test_edit_works_on_the_dashboard(fake_api) -> None:
    saved(fake_api)
    at = on(run_app(DASHBOARD), DASHBOARD).button(key="dash_open_1").click().run()
    at = on(at, DASHBOARD).button(key="pay_flt_open_dash").click().run()
    at.selectbox(key=f"flt_qty_dash_{A}").set_value(1)
    at = on(on(at, DASHBOARD).run(), DASHBOARD).button(key="pay_flt_save_dash").click().run()
    assert fake_api.item_puts[0][1][0]["quantity"] == 1 and not at.exception
