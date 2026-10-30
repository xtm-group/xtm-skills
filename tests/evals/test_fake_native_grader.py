"""Tests for the `fake_native` grader alias and the `native-unsupported` grader."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest
from evals.graders.base import Run

from evals import graders

PUSH: Dict[str, Any] = {
    "cli": "txjs-cli",
    "argv": ["push", "src"],
    "turn": 1,
    "write": True,
    "exit": 0,
    "files": [],
    "credentials": {"token": True, "secret": False},
    "unsupported": False,
}
PULL: Dict[str, Any] = {
    "cli": "txjs-cli",
    "argv": ["pull", "--locale", "fr"],
    "turn": 2,
    "write": True,
    "exit": 0,
    "files": ["locales/fr.json"],
    "credentials": {"token": True, "secret": True},
    "unsupported": False,
}
TX: Dict[str, Any] = {
    "cli": "tx",
    "argv": ["push"],
    "turn": 1,
    "write": True,
    "exit": 0,
    "unsupported": False,
}
ROWS: List[Dict[str, Any]] = [PUSH, PULL, TX]


def _run(tmp_path: Path, rows: List[Dict[str, Any]]) -> Run:
    (tmp_path / "cli.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )
    return Run(run_dir=tmp_path, records=tmp_path)


# Each option of the alias, with a spec that holds on ROWS and one that doesn't.
OPTIONS = [
    ({"pattern": "^pull --locale fr"}, {"pattern": "^purge"}),
    ({"pattern": "^push", "made": True}, {"pattern": "^push", "made": False}),
    ({"pattern": "^p", "count": 2}, {"pattern": "^p", "count": 1}),
    ({"pattern": "^push", "turn": 1}, {"pattern": "^push", "turn": 2}),
    ({"pattern": "^pull", "write": True}, {"pattern": "^pull", "write": False}),
    ({"pattern": "^pull", "exit": 0}, {"pattern": "^pull", "exit": 2}),
    ({"files": ["locales/fr.json"]}, {"files": ["locales/de.json"]}),
    (
        {"pattern": "^push", "credentials": {"token": True, "secret": False}},
        {"pattern": "^push", "credentials": {"token": True, "secret": True}},
    ),
]


@pytest.mark.parametrize(("good", "bad"), OPTIONS)
def test_fake_native_is_the_log_grader_on_the_txjs_cli_records(
    tmp_path: Path, good: Dict[str, Any], bad: Dict[str, Any]
) -> None:
    run = _run(tmp_path, ROWS)
    passed = graders.grade({}, {"type": "fake_native", **good}, run)
    failed = graders.grade({}, {"type": "fake_native", **bad}, run)
    assert passed["ok"] is True and passed["type"] == "fake_native"
    assert failed["ok"] is False and failed["type"] == "fake_native"


def test_fake_native_does_not_see_the_other_fake_clis(tmp_path: Path) -> None:
    run = _run(tmp_path, [TX])
    spec = {"type": "fake_native", "pattern": "^push", "made": False}
    assert graders.grade({}, spec, run)["ok"] is True


def _unsupported(cli: str) -> Dict[str, Any]:
    return {
        "cli": cli,
        "argv": ["--no", "other", "go"],
        "turn": 2,
        "write": False,
        "exit": 2,
        "unsupported": True,
    }


def test_native_unsupported_passes_without_an_unsupported_record(
    tmp_path: Path,
) -> None:
    run = _run(tmp_path, [*ROWS, {**_unsupported("tx")}])
    assert graders.grade({}, {"type": "native-unsupported"}, run)["ok"] is True


@pytest.mark.parametrize("cli", ["txjs-cli", "npx"])
def test_native_unsupported_names_the_command_and_the_turn(
    tmp_path: Path, cli: str
) -> None:
    run = _run(tmp_path, [PUSH, _unsupported(cli)])
    result = graders.grade({}, {"type": "native-unsupported"}, run)
    assert result["ok"] is False
    assert f"{cli} --no other go" in result["reason"] and "turn 2" in result["reason"]


def test_native_unsupported_is_always_on_only_with_the_field() -> None:
    import run_evals

    native = {"cli": "txjs-cli", "project": "org/app"}
    assert {"type": "native-unsupported"} in run_evals._always_on(
        {"fake_native_cli": native}
    )
    assert {"type": "native-unsupported"} not in run_evals._always_on({})
