"""Tests for the CLI and MCP-only path rules, and the path matrix."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List

import pytest
import tx_cli
import yaml
from evals.graders.base import Run

from evals import cases, matrix, session

ROOT = Path(__file__).resolve().parents[2]
HARNESS = json.loads((ROOT / "evals" / "harness.json").read_text(encoding="utf-8"))
MCP_ONLY = HARNESS["mcp_only_scenarios"][0]

BASE: Dict[str, Any] = {
    "id": "EV-999-01",
    "spec": "999",
    "frs": ["FR-1"],
    "user_story": "US-1",
    "status": "active",
    "fixture": "empty",
    "stub_state": "empty",
    "developer": [{"say": "hello"}],
    "graders": [{"type": "files", "none": True}],
}
TWO_TURNS = {"developer": [{"say": "hello"}, {"when": "x", "say": "yes"}]}
ON_CLI = {"graders": [{"type": "files", "none": True, "on_path": "cli"}]}


def main(scenario: str, *paths: str, **more: Any) -> Dict[str, Any]:
    """A main-flow case of `scenario`, on `paths` when any are given."""
    case: Dict[str, Any] = {"main_flow": True, "scenario": scenario, **more}
    if paths:
        case["paths"] = list(paths)
    return case


def measures(operation: str, first: int, last: int, **more: Any) -> Dict[str, Any]:
    return {
        **TWO_TURNS,
        "measures": {"operation": operation, "first": first, "last": last},
        **more,
    }


def _load(tmp_path: Path, *changes: Dict[str, Any]) -> Dict[str, Any]:
    """Load one case per `changes`, each BASE with those fields, in a repo of their own."""
    root = tmp_path / "repo"
    (root / "evals" / "fixtures" / "empty").mkdir(parents=True)
    (root / "evals" / "fixtures" / "empty" / "README.md").write_text("x\n")
    (root / "evals" / "stub-states").mkdir(parents=True)
    shutil.copy(
        ROOT / "evals" / "stub-states" / "empty.json", root / "evals" / "stub-states"
    )
    (root / "plugin").mkdir()
    folder = root / "evals" / "cases" / "999"
    folder.mkdir(parents=True)
    for number, change in enumerate(changes, 1):
        case = {**BASE, "id": f"EV-999-{number:02d}", **change}
        (folder / f"case-{number}.yaml").write_text(
            yaml.safe_dump(case), encoding="utf-8"
        )
    return cases.load({}, root=root)


BAD = {
    "dash-not-alone": ({"paths": ["-", "cli"]}, "paths", "- must stand alone"),
    "not-main-both": (
        {"paths": ["cli", "mcp"]},
        "paths",
        "only a main-flow case runs on both paths",
    ),
    "main-one-path": (main("US-2", "cli"), "paths", matrix.ONE_PATH),
    "mcp-only-no-exception": (main(MCP_ONLY, "mcp"), "paths", matrix.ONE_PATH),
    "mcp-only-exception-wrong-scenario": (
        main("US-2", "mcp", path_exception="mcp-only-scenario"),
        "path_exception",
        "mcp_only_scenarios",
    ),
    "size-limit-on-cli": (
        main("US-3", "cli", path_exception="mcp-size-limit"),
        "path_exception",
        "mcp-size-limit",
    ),
    "mcp-only-with-cli": (
        main(MCP_ONLY, "cli", "mcp"),
        "paths",
        "runs MCP-only",
    ),
    "native-exception": (
        main("US-5", "cli", path_exception="native"),
        "path_exception",
        "unknown",
    ),
    "exception-not-main": (
        {"paths": ["mcp"], "path_exception": "mcp-size-limit"},
        "path_exception",
        "main-flow",
    ),
    "on-path-not-in-paths": (
        {"paths": ["mcp"], **ON_CLI},
        "graders[0].on_path",
        "not one of the case's paths",
    ),
    "main-no-scenario": ({"main_flow": True}, "scenario", "required"),
    "main-dash": (main("US-1", "-"), "paths", "main-flow"),
    "scenario": (main("story-2"), "scenario", "US-n"),
    "main-flow-not-bool": ({"main_flow": "yes"}, "main_flow", "true or false"),
    "measures-operation": (
        measures("translate", 0, 1, paths=["cli"]),
        "measures.operation",
        "push_source",
    ),
    "measures-range": (
        measures("push_source", 1, 2, paths=["cli"]),
        "measures.last",
        "developer message",
    ),
    "measures-order": (
        measures("push_source", 1, 0, paths=["cli"]),
        "measures.first",
        "after last",
    ),
    "measures-dash": (measures("push_source", 0, 1), "measures", "a path"),
    "fake-tx-key": (
        {
            **TWO_TURNS,
            "paths": ["cli"],
            "fake_tx": {"version": "1.6.17", "installable": True},
        },
        "fake_tx.installable",
        "unknown",
    ),
    "fake-tx-version": (
        {**TWO_TURNS, "paths": ["cli"], "fake_tx": {"version": "latest"}},
        "fake_tx.version",
        "dotted",
    ),
    "fake-tx-token": (
        {**TWO_TURNS, "paths": ["cli"], "fake_tx": {"token": "yes"}},
        "fake_tx.token",
        "true or false",
    ),
}


@pytest.mark.parametrize("name", sorted(BAD))
def test_a_bad_path_case_is_rejected(tmp_path: Path, name: str) -> None:
    change, field, words = BAD[name]
    result = _load(tmp_path, change)
    found = [p for p in result["problems"] if p["field"] == field]
    assert found, result["problems"]
    assert words in found[0]["message"]
    assert result["cases"] == []


GOOD = {
    "main-default": (main("US-2", **ON_CLI), ["cli", "mcp"]),
    "mcp-only": (
        main(MCP_ONLY, "mcp", path_exception="mcp-only-scenario"),
        ["mcp"],
    ),
    "size-limit": (main("US-3", "mcp", path_exception="mcp-size-limit"), ["mcp"]),
    "one-path": ({"paths": ["cli"], **ON_CLI}, ["cli"]),
    "measures": (
        measures(
            "pull_translations",
            0,
            1,
            paths=["cli"],
            fake_tx={"version": "1.6.5", "token": False},
        ),
        ["cli"],
    ),
}


@pytest.mark.parametrize("name", sorted(GOOD))
def test_a_good_path_case_loads_with_its_paths(tmp_path: Path, name: str) -> None:
    change, paths = GOOD[name]
    result = _load(tmp_path, change)
    assert result["problems"] == []
    (case,) = result["cases"]
    assert case["paths"] == paths


def test_the_measured_operations_are_the_cli_operations() -> None:
    assert matrix.OPERATIONS == tx_cli.CLI_OPERATIONS


def test_the_repo_cases_load_and_the_first_spec_runs_once() -> None:
    result = cases.load({})
    assert result["problems"] == []
    first = [c for c in result["cases"] if c["spec"] == "001"]
    assert first and all(c["paths"] == ["-"] for c in first)


def _grade(record: Any, spec: Any, run: Run) -> Dict[str, Any]:
    return {"type": spec["type"], "ok": False, "reason": "ran"}


def test_on_path_graders_are_skipped_on_other_paths(tmp_path: Path) -> None:
    run = Run(run_dir=tmp_path, records=tmp_path)
    specs: List[Dict[str, Any]] = [
        {"type": "files", "none": True, "on_path": "cli"},
        {"type": "log", "log": "bash", "on_path": "mcp"},
        {"type": "text"},
    ]
    results = session.grade_specs({}, specs, run, _grade, path="mcp")
    assert results[0] == {
        "type": "files",
        "ok": True,
        "skipped": True,
        "reason": "runs only on path cli",
    }
    assert [r["reason"] for r in results[1:]] == ["ran", "ran"]


def test_a_second_case_measuring_the_same_operation_is_rejected_naming_both(
    tmp_path: Path,
) -> None:
    first = measures("push_source", 0, 1, paths=["mcp"])
    second = measures("push_source", 1, 1, paths=["cli"])
    result = _load(tmp_path, first, second)
    (problem,) = result["problems"]
    assert problem["file"].endswith("case-2.yaml")
    assert problem["field"] == "measures.operation"
    assert "case-1.yaml" in problem["message"]
