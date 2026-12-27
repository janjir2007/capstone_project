"""«Фильтр» question with its picker (Airtable task 5): the same block on the service form and on the truck
card / dashboard («Фильтр засах»).

``where`` ("rec", "card", "dash") keeps the widget keys of the places apart:
- flt_choice_<where>   «Солиогүй / өөрийнх нь» or «Манайхаас»; nothing is chosen in advance
- flt_codes_<where>    the chosen filters («Дотоод код»), searched by «Код» or name
- flt_qty_ / flt_price_<where>_<code>   pieces, and the price of ONE piece as typed (never x 1 000)
- flt_list_, flt_known_, flt_ok_<where>   the list read from the API, what each code is called, prices of
  1-999₮ that were confirmed

First values are set in the run that draws the field: Streamlit sends a value to the browser only then.
The rules and texts are in frontend/logic.py; this file only draws and reads.
"""

import html
from datetime import datetime, timezone
from typing import Any

import streamlit as st

from frontend import api_client, logic


def _html(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


def reset(where: str) -> None:
    """Forget every answer, so the next truck starts empty."""
    for key in list(st.session_state):
        if str(key).startswith("flt_") and (str(key).endswith(f"_{where}") or f"_{where}_" in str(key)):
            del st.session_state[key]


def load(where: str, service: dict) -> None:
    """Start from what was saved (card: «Фильтр засах»). Also a filter that left the list since then."""
    reset(where)
    items = service.get("items") or []
    st.session_state[f"flt_choice_{where}"] = logic.FILTERS_OURS if service.get("filters_supplied") else logic.FILTERS_NONE
    st.session_state[f"flt_known_{where}"] = {i["code"]: i for i in items}
    st.session_state[f"flt_codes_{where}"] = [i["code"] for i in items]
    for i in items:
        st.session_state[f"flt_qty_{where}_{i['code']}"] = i["quantity"]
        st.session_state[f"flt_price_{where}_{i['code']}"] = logic.price_input_text(i["unit_price_mnt"])


def read(where: str) -> dict[str, Any]:
    """The answers as they are now: {filter_choice, filter_rows: [{code, name, quantity, price}]}; price = the text."""
    state, known = st.session_state, st.session_state.get(f"flt_known_{where}") or {}
    return {"filter_choice": state.get(f"flt_choice_{where}"),
            "filter_rows": [{"code": code, "name": known.get(code, {}).get("name") or code,
                             "quantity": state.get(f"flt_qty_{where}_{code}", 1),
                             "price": state.get(f"flt_price_{where}_{code}")}
                            for code in state.get(f"flt_codes_{where}") or []]}


def question(where: str) -> dict[str, Any] | None:
    """«Нэг ширхэг нь 45₮ зөв үү?» for the first price that needs it and was not confirmed."""
    return logic.unit_price_question(**read(where), confirmed=st.session_state.get(f"flt_ok_{where}") or [])


def confirm(where: str, code: str, price: int) -> None:
    st.session_state[f"flt_ok_{where}"] = [*(st.session_state.get(f"flt_ok_{where}") or []), (code, price)]


def _stock_list(where: str) -> dict[str, Any]:
    """GET /products/filters, once per form. An empty or failed answer is asked again on the next draw."""
    key = f"flt_list_{where}"
    if key in st.session_state:
        return st.session_state[key]
    try:
        answer = api_client.stock_filters()
    except api_client.ApiError:
        return {"filters": [], "failed": True}
    if answer["filters"]:
        st.session_state[key] = answer
    return answer


def _price_row(where: str, code: str, known: dict[str, dict]) -> None:
    """One chosen filter: pieces, price per piece, and what they make together."""
    _html(f'<div class="flt-name">{html.escape(logic.filter_label(known[code]))}</div>')
    st.session_state.setdefault(f"flt_qty_{where}_{code}", 1)
    with st.container(horizontal=True, key=f"flt_row_{where}_{code}", vertical_alignment="bottom"):
        quantity = st.selectbox("Тоо", range(1, logic.MAX_FILTER_QUANTITY + 1), key=f"flt_qty_{where}_{code}",
                                filter_mode=None, width=92)  # a list, not typed: nothing gets lost or misread
        st.text_input("Нэг ширхгийн үнэ (₮)", key=f"flt_price_{where}_{code}", placeholder=logic.UNIT_PRICE_HINT,
                      live="100ms")
    price, error = logic.parse_unit_price(st.session_state.get(f"flt_price_{where}_{code}"))
    if error:
        _html(f'<div class="warn-note">{html.escape(error)}</div>')
    elif price is not None:
        _html(f'<div class="flt-sum">{html.escape(logic.filter_line_text(quantity, price))}</div>')


def draw(where: str) -> None:
    """The question and, for «Манайхаас», the filters with their prices."""
    st.segmented_control("Фильтр", list(logic.FILTER_CHOICES), key=f"flt_choice_{where}",
                         format_func=logic.FILTER_CHOICES.get)
    if st.session_state.get(f"flt_choice_{where}") != logic.FILTERS_OURS:
        return
    stock = _stock_list(where)
    # What a chosen filter is called is kept, so one that leaves the list meanwhile stays chosen.
    known = {**(st.session_state.get(f"flt_known_{where}") or {}), **{f["code"]: f for f in stock["filters"]}}
    st.session_state[f"flt_known_{where}"] = known
    if not stock["filters"]:
        text = logic.FILTERS_NOT_LOADED if stock.get("failed") else logic.FILTER_LIST_EMPTY
        _html(f'<div class="warn-note">{html.escape(text)}</div>')
        if not known:
            return
    st.multiselect("Ямар фильтр", sorted(known, key=lambda c: (known[c]["name"], c)), key=f"flt_codes_{where}",
                   format_func=lambda c: logic.filter_label(known[c]) if c in known else c,
                   placeholder="Код эсвэл нэрээр хайх", max_selections=logic.MAX_FILTERS, select_all=False)
    for code in st.session_state.get(f"flt_codes_{where}") or []:
        _price_row(where, code, known)
    old = logic.filter_list_note(stock.get("updated_at"), datetime.now(timezone.utc))
    if old:
        _html(f'<div class="sub-note" style="margin-top:0">{html.escape(old)}</div>')


def total_block(price: int | None, filters_mnt: int) -> None:
    """Under the prices: the split, and the total large. Nothing without a priced filter."""
    split = logic.split_text(price, filters_mnt)
    if not split:
        return
    big = "" if price is None else f'<div class="price-big">Нийт {logic.money_text(price + filters_mnt)}</div>'
    _html(f'<div class="flt-split">{html.escape(split)}</div>{big}')
