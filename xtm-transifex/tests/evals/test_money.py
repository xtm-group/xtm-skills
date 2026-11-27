"""Tests for the spend arithmetic of the eval command."""

from __future__ import annotations

import pytest

from evals import money


@pytest.mark.parametrize(
    ("amount", "expected"),
    [(0.0, False), (0.00009, False), (0.0001, True), (1.5, True)],
)
def test_a_session_can_start_with_at_least_a_ten_thousandth_of_a_dollar(
    amount: float, expected: bool
) -> None:
    assert money.can_start(amount) is expected


def test_the_budget_flag_rounds_down_to_four_decimals() -> None:
    assert money.budget_flag(0.12349) == "0.1234"
    assert money.budget_flag(2.0) == "2.0000"


def test_what_is_left_of_a_cap_is_never_negative() -> None:
    assert money.left(10.0, 4.0) == 6.0
    assert money.left(1.0, 3.0) == 0.0
