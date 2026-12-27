"""Checks for the service form (Airtable task 1). Pure functions: no database, no Streamlit.

Used by the form (frontend, asks the oil changer) and by POST /services (refuses a wrong km), so both
follow the same rules. The UI image copies this file and plates.py (frontend/Dockerfile): keep the
imports here to the standard library and backend/common/plates.py.
"""

from __future__ import annotations

from backend.common.plates import PLATE_LETTERS, is_valid_plate, normalize_plate

MAX_REAL_KM = 3_000_000  # above this = not a real odometer
# З И Л Я are on real plates. Do NOT add them to PLATE_LETTERS itself: ml/vision/char_cnn.py builds
# its 31 classes from it and the trained model would break.
TYPED_LETTERS: frozenset[str] = PLATE_LETTERS | frozenset("ЗИЛЯ")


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
