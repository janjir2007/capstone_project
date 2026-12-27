"""Checks for the service form (Airtable tasks 1 and 3). Pure functions: no database, no Streamlit.

Used by the form (frontend, asks the oil changer) and by the API (refuses a wrong km, a debt without a phone,
an approver left out), so both follow the same rules. The UI image copies this file and plates.py (frontend/Dockerfile): keep the
imports here to the standard library and backend/common/plates.py.
"""

from __future__ import annotations

import re

from backend.common.plates import PLATE_LETTERS, is_valid_plate, normalize_plate

MAX_REAL_KM = 3_000_000  # above this = not a real odometer
# З И Л Я are on real plates. Do NOT add them to PLATE_LETTERS itself: ml/vision/char_cnn.py builds
# its 31 classes from it and the trained model would break.
TYPED_LETTERS: frozenset[str] = PLATE_LETTERS | frozenset("ЗИЛЯ")

PHONE_SEPARATORS = re.compile(r"[\s\-().]")
# Airtable task 3: why a service cannot be saved. The same words on the form and from the API.
PHONE_WRONG = "Утасны дугаар буруу байна. 5–9-өөр эхэлсэн 8 оронтой дугаар оруулна уу."
PHONE_NEEDED = "Төлбөр бүрэн төлөөгүй тул жолоочийн утас заавал. Утасгүй бол хадгалахгүй."
PRICE_NEEDED = "Үнэ оруулаагүй тул «Төлсөн» гэж сонгох боломжгүй. Эхлээд үнээ оруулна уу."
PAID_NEEDS_PRICE = "«Төлсөн» үйлчилгээний үнийг хоосон болгох боломжгүй."
PAID_AMOUNT_CHANGES = "«Төлсөн» үйлчилгээний дүн өөрчлөгдөнө. Эхлээд «Буцаах» дарна уу."
UNKNOWN_FILTER = "Энэ фильтр жагсаалтад алга. Хуудсаа шинэчлээд дахин сонгоно уу."
COMPANY_NEEDED = "Төлөх компаниа сонгоно уу."
APPROVER_NEEDED = "Компаниас баталсан хүний нэр, албан тушаал, утсыг оруулна уу."
NO_CONTRACT = "Энэ компани хүчинтэй гэрээгүй тул авлага бичих боломжгүй."


def odometer_problem(km: int, previous_km: int | None = None, same_day: bool = False) -> str | None:
    """Mongolian reason why this km cannot be saved as it is; None = fine.

    ``previous_km`` = the truck's last known km. ``same_day`` = that one is from the same day: a
    second service with an equal km is then fine (the truck did not move).
    """
    digits = str(km)
    if len(digits) >= 5 and len(set(digits)) == 1:
        return "Энэ км бодит биш байна. Спидометр эвдэрсэн бол «Спидометр ажиллахгүй» гэж чагтална уу."
    if km > MAX_REAL_KM:
        return "Км хэт их байна. Дахин шалгана уу."
    if previous_km is not None and (km < previous_km or (km == previous_km and not same_day)):
        spaced = f"{previous_km:,}".replace(",", " ")
        return f"Өмнөх км {spaced} байсан. Шинэ км үүнээс их байх ёстой."
    return None


def clean_plate(raw: str) -> tuple[str, bool]:
    """(plate in capital Cyrillic, True when it is 4 digits + 3 letters). Blank -> ValueError."""
    plate = normalize_plate(raw)
    return plate, is_valid_plate(plate, TYPED_LETTERS)


def normalize_phone(raw: str) -> str:
    """Return a Mongolian phone number as 8 digits, e.g. '+976 9911-0001' -> '99110001'.

    Removes spaces, dashes, dots and brackets, then a leading +976 / 976
    country code. Raises ValueError if the result is not exactly 8 digits.
    """
    phone = PHONE_SEPARATORS.sub("", raw)
    for prefix in ("+976", "976"):
        if phone.startswith(prefix) and len(phone) == len(prefix) + 8:
            phone = phone[len(prefix):]
    if not re.fullmatch(r"[0-9]{8}", phone):
        raise ValueError("phone must be 8 digits (Mongolian number, +976 optional)")
    return phone


def phone_problem(raw: str) -> str | None:
    """Mongolian reason why nobody can be called on this number; None = fine.

    Mobile numbers start with 5, 6, 8 or 9 and internet / office phones with 7 (CRC numbering, ITU bulletin 1334,
    2026). Only the first digit is checked: operators keep getting new prefixes. Eight equal digits
    (99999999) are what people type to get past a required field.
    """
    try:
        phone = normalize_phone(raw)
    except ValueError:
        return PHONE_WRONG
    return PHONE_WRONG if phone[0] not in "56789" or len(set(phone)) == 1 else None


def total_amount(price_mnt: int | None, filters_mnt: int) -> int | None:
    """What the customer pays: service price + filters (Airtable task 5). None = unknown, because the service
    price is missing. PostgreSQL calculates the saved service_records.total_mnt in the same way."""
    return None if price_mnt is None else price_mnt + filters_mnt


def is_debt(paid: bool, total_mnt: int | None) -> bool:
    """Not (fully) paid. An unknown total is a debt too; only total 0 means nothing is owed."""
    return not paid and total_mnt != 0


def debt_problems(*, paid: bool, price_mnt: int | None, driver_phone: str | None, payer: str,
                  payer_company_id: int | None, approved_by_name: str | None, approved_by_position: str | None,
                  approved_by_phone: str | None, filters_mnt: int = 0) -> list[str]:
    """Mongolian reasons why a NEW service cannot be saved like this (Airtable task 3); [] = fine.

    Whether the company has a contract is checked by the API (it needs the database).
    """
    problems = []
    if paid and price_mnt is None:
        problems.append(PRICE_NEEDED)
    if is_debt(paid, total_amount(price_mnt, filters_mnt)) and not driver_phone:
        problems.append(PHONE_NEEDED)
    if payer == "company":
        if payer_company_id is None:
            problems.append(COMPANY_NEEDED)
        if not (approved_by_name and approved_by_position and approved_by_phone):
            problems.append(APPROVER_NEEDED)
    return problems
