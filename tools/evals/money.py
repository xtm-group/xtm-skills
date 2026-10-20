"""Spend arithmetic shared by the eval command and the session runner.

A budget is passed to Claude Code with four decimals, so less than 0.0001 USD
left means nothing can start. Dev tooling; never shipped.
"""

from __future__ import annotations

import math

__all__ = ["budget_flag", "can_start", "left", "usd"]

PRECISION = 10000


def can_start(amount: float) -> bool:
    """Whether `amount` USD is enough to start a session or a turn."""
    return math.floor(amount * PRECISION) >= 1


def budget_flag(amount: float) -> str:
    """`amount` as the `--max-budget-usd` value, rounded down to four decimals."""
    return f"{math.floor(amount * PRECISION) / PRECISION:.4f}"


def left(cap: float, spent: float) -> float:
    """What is left of `cap` after `spent`, never negative."""
    return max(cap - spent, 0.0)


def usd(amount: float) -> str:
    """`amount` for a message: two decimals, four for less than a cent."""
    return f"{amount:.2f}" if amount >= 0.01 or amount == 0 else f"{amount:.4f}"
