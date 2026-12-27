"""Checks of the service form (Airtable task 1). Synthetic plates only."""

import pytest

from backend.common.input_checks import (PHONE_WRONG, TYPED_LETTERS, clean_plate, is_debt, odometer_problem,
                                         phone_problem)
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


# ---------------------------------------------------------------- Airtable task 3: phones and debts


@pytest.mark.parametrize("raw", ["99110001", "+976 9911-0001", "88110001", "55110001", "60110001", "77110001"])
def test_callable_phone(raw: str) -> None:
    assert phone_problem(raw) is None


@pytest.mark.parametrize("raw", ["", "утасгүй", "9911000", "991100011", "11110001", "01110001", "40110001",
                                 "99999999", "88888888", "9911000a"])
def test_phone_nobody_can_call(raw: str) -> None:
    assert phone_problem(raw) == PHONE_WRONG


@pytest.mark.parametrize(("paid", "price", "debt"), [
    (True, 80000, False), (False, 80000, True), (False, None, True), (False, 0, False), (True, 0, False)])
def test_is_debt(paid: bool, price: int | None, debt: bool) -> None:
    assert is_debt(paid, price) is debt
