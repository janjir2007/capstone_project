"""Checks of the service form (Airtable task 1). Synthetic plates only."""

import pytest

from backend.common.input_checks import TYPED_LETTERS, clean_plate, odometer_problem, price_suggestion
from backend.common.plates import PLATE_LETTERS


@pytest.mark.parametrize("km", [11111, 1111111, 11111111, 3_000_001])
def test_impossible_km_is_refused(km: int) -> None:
    assert odometer_problem(km) is not None


@pytest.mark.parametrize("km", [0, 5, 1111, 120000, 1111112, 3_000_000])
def test_possible_km_without_a_previous_one(km: int) -> None:
    assert odometer_problem(km) is None


@pytest.mark.parametrize(("km", "same_day", "refused"), [
    (200001, False, False),
    (200000, False, True),   # equal is not higher
    (199999, False, True),
    (200000, True, False),   # a second service on the same day: the truck did not move
    (199999, True, True),
])
def test_km_against_the_previous_one(km: int, same_day: bool, refused: bool) -> None:
    problem = odometer_problem(km, 200000, same_day=same_day)
    assert (problem is not None) == refused
    if refused:
        assert "Өмнөх км 200 000 байсан" in problem


@pytest.mark.parametrize(("price", "expected"), [
    (1224, 1_224_000), (100, 100_000), (10_000, 10_000_000),
    (None, None), (0, None), (99, None), (10_001, None), (85_000, None), (100_000, None), (1_224_000, None),
])
def test_price_suggestion(price: int | None, expected: int | None) -> None:
    assert price_suggestion(price) == expected


@pytest.mark.parametrize(("raw", "expected"), [
    ("1234 yba", ("1234УВА", True)),   # Latin -> Cyrillic capitals
    ("1234ЗАВ", ("1234ЗАВ", True)),    # З is on real plates
    ("HAA", ("НАА", False)),
    ("12345", ("12345", False)),
])
def test_clean_plate(raw: str, expected: tuple[str, bool]) -> None:
    assert clean_plate(raw) == expected


def test_blank_plate_is_an_error() -> None:
    with pytest.raises(ValueError):
        clean_plate(" - ")


def test_typed_letters_do_not_change_the_model_letters() -> None:
    assert TYPED_LETTERS - PLATE_LETTERS == frozenset("ЗИЛЯ")
    assert len(PLATE_LETTERS) == 21  # the trained recognizer has 10 digits + these 21
