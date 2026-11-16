"""Tests for the token report."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from evals import tokens

PULL = {"operation": "pull_translations", "first": 1, "last": 2}


def turn(
    message: int, uncached: int, written: int, read: int, out: int
) -> Dict[str, Any]:
    """A report row turn with its token fields."""
    return {
        "message_index": message,
        "input_tokens": uncached,
        "cache_creation_input_tokens": written,
        "cache_read_input_tokens": read,
        "output_tokens": out,
    }


def run(
    path: str,
    turns: List[Dict[str, Any]],
    status: str = "pass",
    measures: Optional[Dict[str, Any]] = PULL,
) -> Dict[str, Any]:
    """A report row of a case on a path, joined with the case's `measures`."""
    return {
        "name": "sync/pulls",
        "path": path,
        "status": status,
        "measures": measures,
        "turns": turns,
    }


def _rows(built: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    assert built is not None
    return {r["path"]: r for r in built["rows"]}


def test_the_range_sums_input_as_uncached_plus_cache_writes_plus_cache_reads() -> None:
    sent = [
        turn(0, 900, 900, 900, 900),  # before the range
        turn(1, 100, 20, 3, 7),
        turn(2, 40, 5, 600, 8),
        turn(3, 900, 900, 900, 900),  # after the range
    ]
    rows = _rows(tokens.build([run("cli", sent), run("mcp", sent[1:3])]))
    assert rows["cli"] == {
        "operation": "pull_translations",
        "path": "cli",
        "case": "sync/pulls",
        "input_tokens": 100 + 20 + 3 + 40 + 5 + 600,
        "output_tokens": 15,
    }
    assert rows["mcp"] == {**rows["cli"], "path": "mcp"}


def test_a_message_in_the_range_that_was_not_sent_adds_nothing() -> None:
    built = tokens.build([run("cli", [turn(0, 1, 0, 0, 1), turn(2, 40, 5, 600, 8)])])
    assert _rows(built)["cli"]["input_tokens"] == 645


def test_a_range_with_no_turn_in_it_is_missing_not_zero() -> None:
    built = tokens.build([run("cli", [turn(0, 1, 0, 0, 1), turn(9, 1, 0, 0, 1)])])
    assert "missing" in _rows(built)["cli"]


def test_a_path_that_gave_no_numbers_says_why() -> None:
    reached = [turn(2, 1, 1, 1, 1)]
    rows = _rows(tokens.build([run("cli", reached), run("mcp", reached, "fail")]))
    assert rows["mcp"] == {
        "operation": "pull_translations",
        "path": "mcp",
        "case": "sync/pulls",
        "missing": "status fail",
    }
    assert _rows(tokens.build([run("cli", reached)]))["mcp"]["missing"] == "not run"
    stopped = tokens.build([run("cli", [turn(1, 1, 1, 1, 1)])])
    assert _rows(stopped)["cli"]["missing"] == "stopped before message 2"


def test_there_is_no_report_without_a_measuring_case() -> None:
    assert tokens.build([run("cli", [turn(1, 1, 1, 1, 1)], measures=None)]) is None
