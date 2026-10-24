"""Tests for the `fake_tx` grader alias and the always-on `tx-unsupported` grader."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest
from evals.graders import log
from evals.graders.base import Run

from evals import graders

ROWS: List[Dict[str, Any]] = [
    {
        "cli": "tx",
        "argv": ["tx", "--version"],
        "turn": 0,
        "write": False,
        "exit": 0,
        "prompt": False,
        "output": ["TX Client, version=1.6.17"],
        "unsupported": False,
    },
    {
        "cli": "tx",
        "argv": ["tx", "push", "-s", "-f"],
        "turn": 1,
        "write": True,
        "exit": 0,
        "prompt": False,
        "output": ["web-app.en-json - Done"],
        "unsupported": False,
    },
    {
        "cli": "claude",
        "argv": ["mcp", "list"],
        "turn": 1,
        "write": False,
        "exit": 0,
        "unsupported": False,
    },
]


def _run(tmp_path: Path, rows: List[Dict[str, Any]]) -> Run:
    (tmp_path / "cli.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )
    return Run(run_dir=tmp_path, records=tmp_path)


SPECS: List[Dict[str, Any]] = [
    {"pattern": "^tx push -s", "turn": 1},
    {"pattern": "^tx push", "made": False},
]


@pytest.mark.parametrize("spec", SPECS)
def test_fake_tx_decides_as_the_log_grader_on_the_tx_records(
    tmp_path: Path, spec: Dict[str, Any]
) -> None:
    run = _run(tmp_path, ROWS)
    alias = graders.grade({}, {"type": "fake_tx", **spec}, run)
    direct = log.check({}, {"type": "log", "log": "cli:tx", **spec}, run)
    assert alias["ok"] is direct["ok"]
    assert alias["type"] == "fake_tx"


def test_a_failing_fake_tx_names_what_was_seen(tmp_path: Path) -> None:
    run = _run(tmp_path, ROWS)
    result = graders.grade(
        {}, {"type": "fake_tx", "pattern": "^tx push -s", "turn": 2}, run
    )
    assert result["ok"] is False
    assert "seen: turn 0 `tx --version`" in result["reason"]
    assert "turn 1 `tx push -s -f` (output: web-app.en-json - Done)" in result["reason"]


def test_tx_unsupported_passes_without_unsupported_records(tmp_path: Path) -> None:
    result = graders.grade({}, {"type": "tx-unsupported"}, _run(tmp_path, ROWS))
    assert result["ok"] is True


def test_tx_unsupported_fails_naming_the_reason_and_the_call(tmp_path: Path) -> None:
    bad = {
        "cli": "tx",
        "argv": ["tx", "push", "--xliff"],
        "turn": 3,
        "write": True,
        "exit": 2,
        "unsupported": True,
        "unsupported_reason": "option --xliff",
    }
    result = graders.grade({}, {"type": "tx-unsupported"}, _run(tmp_path, [*ROWS, bad]))
    assert result["ok"] is False
    assert "option --xliff" in result["reason"] and "turn 3" in result["reason"]


def test_tx_unsupported_ignores_other_fake_clis(tmp_path: Path) -> None:
    other = {
        "cli": "claude",
        "argv": ["x"],
        "turn": 0,
        "write": False,
        "unsupported": True,
    }
    result = graders.grade({}, {"type": "tx-unsupported"}, _run(tmp_path, [other]))
    assert result["ok"] is True


def test_tx_unsupported_is_always_on() -> None:
    import run_evals

    assert {"type": "tx-unsupported"} in run_evals.ALWAYS_ON
