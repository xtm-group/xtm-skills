"""Tests for the path rule of the eval cases."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest
import tx_cli
import yaml

from evals import cases, matrix

ROOT = Path(__file__).resolve().parents[2]
HARNESS = json.loads((ROOT / "evals" / "harness.json").read_text(encoding="utf-8"))
MCP_ONLY = HARNESS["mcp_only_scenarios"][0]

BASE: Dict[str, Any] = {
    "status": "active",
    "fixture": "empty",
    "stub_state": "empty",
    "developer": [{"say": "hello"}],
    "graders": [{"type": "files", "none": True}],
}
TWO_MESSAGES = {"developer": [{"say": "a"}, {"say": "b", "when": "a"}]}


def main(scenario: str, *paths: str, **more: Any) -> Dict[str, Any]:
    """A main-flow case of `scenario`, on `paths` when any are given."""
    case: Dict[str, Any] = {"main_flow": True, "scenario": scenario, **more}
    if paths:
        case["paths"] = list(paths)
    return case


def measures(operation: str, first: int, last: int, **more: Any) -> Dict[str, Any]:
    """A case on `cli` measuring `operation` over messages `first` to `last`."""
    return {
        **TWO_MESSAGES,
        "paths": ["cli"],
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
    folder = root / "evals" / "cases" / "sync"
    folder.mkdir(parents=True)
    for number, change in enumerate(changes, 1):
        case = {**BASE, **change}
        (folder / f"case-{number}.yaml").write_text(
            yaml.safe_dump(case), encoding="utf-8"
        )
    return cases.load({}, root=root)


BAD: Dict[str, Tuple[Dict[str, Any], str, str]] = {
    "dash-not-alone": ({"paths": ["-", "cli"]}, "paths", "- must stand alone"),
    "not-main-both": (
        {"paths": ["cli", "mcp"]},
        "paths",
        "only a main-flow case runs on both paths",
    ),
    "no-path": ({"paths": []}, "paths", "non-empty list"),
    "unknown-path": ({"paths": ["native"]}, "paths", "non-empty list"),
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
    "path-independent-on-cli": (
        main("US-3", "cli", path_exception="path-independent"),
        "path_exception",
        "path-independent",
    ),
    "mcp-only-with-cli": (main(MCP_ONLY, "cli", "mcp"), "paths", "runs MCP-only"),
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
    "main-no-scenario": ({"main_flow": True}, "scenario", "required"),
    "main-dash": (main("US-1", "-"), "paths", "main-flow"),
    "scenario": (main("story-2"), "scenario", "US-n"),
    "main-flow-not-bool": ({"main_flow": "yes"}, "main_flow", "true or false"),
    "measures-operation": (
        measures("translate", 0, 1),
        "measures.operation",
        "push_source",
    ),
    "measures-last": (
        measures("push_source", 1, 2),
        "measures.last",
        "developer message",
    ),
    "measures-first-after-last": (
        measures("push_source", 1, 0),
        "measures.first",
        "after last",
    ),
    "measures-negative-first": (
        measures("push_source", -1, 1),
        "measures.first",
        "at least 0",
    ),
    "measures-not-indexes": (
        {**measures("push_source", 0, 1), "measures": {"operation": "push_source"}},
        "measures",
        "message indexes",
    ),
    "measures-unknown-key": (
        {
            **measures("push_source", 0, 1),
            "measures": {"operation": "push_source", "first": 0, "last": 1, "x": 1},
        },
        "measures.x",
        "unknown field",
    ),
    "measures-not-a-map": (
        {**measures("push_source", 0, 1), "measures": ["push_source"]},
        "measures",
        "must be a map",
    ),
    "measures-no-path": (
        {**measures("push_source", 0, 1), "paths": ["-"]},
        "measures",
        "a path",
    ),
    # options no case uses are unknown, not silently ignored
    "fake-tx": (
        {"paths": ["cli"], "fake_tx": {"version": "1.6.17", "token": False}},
        "fake_tx",
        "unknown field",
    ),
    "on-path": (
        {
            "paths": ["cli"],
            "graders": [{"type": "files", "none": True, "on_path": "cli"}],
        },
        "graders[0].on_path",
        "unknown option",
    ),
    "message-on-another-path": (
        {
            "paths": ["cli"],
            "developer": [{"say": "a"}, {"say": "b", "when": "a", "on_path": "mcp"}],
        },
        "developer[1].on_path",
        "paths",
    ),
    "single-turn-on-path": (
        {
            "paths": ["cli"],
            "single_turn": True,
            "developer": [{"say": "a"}, {"say": "b", "on_path": "cli"}],
        },
        "developer[1].on_path",
        "single-turn",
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


GOOD: Dict[str, Tuple[Dict[str, Any], List[str]]] = {
    "cli": ({"paths": ["cli"]}, ["cli"]),
    "mcp": ({"paths": ["mcp"]}, ["mcp"]),
    "message-on-the-cases-path": (
        {
            "paths": ["cli"],
            "developer": [{"say": "a"}, {"say": "b", "when": "a", "on_path": "cli"}],
        },
        ["cli"],
    ),
    "measures": (measures("pull_translations", 0, 1), ["cli"]),
    "main-default": (main("US-2"), ["cli", "mcp"]),
    "message-on-a-default-path": (
        main(
            "US-2",
            developer=[{"say": "a"}, {"say": "b", "when": "a", "on_path": "cli"}],
        ),
        ["cli", "mcp"],
    ),
    "mcp-only": (main(MCP_ONLY, "mcp", path_exception="mcp-only-scenario"), ["mcp"]),
    "size-limit": (main("US-3", "mcp", path_exception="mcp-size-limit"), ["mcp"]),
    "path-independent": (
        main("US-3", "mcp", path_exception="path-independent"),
        ["mcp"],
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


def test_a_second_case_measuring_the_same_operation_is_rejected_naming_both(
    tmp_path: Path,
) -> None:
    result = _load(
        tmp_path,
        measures("push_source", 0, 1),
        measures("push_source", 1, 1, paths=["mcp"]),
    )
    (problem,) = result["problems"]
    assert problem["file"].endswith("case-2.yaml")
    assert problem["field"] == "measures.operation"
    assert "case-1.yaml" in problem["message"]


def test_the_repo_cases_load_and_the_plugin_case_runs_once() -> None:
    result = cases.load({})
    assert result["problems"] == []
    first = [c for c in result["cases"] if c["name"].startswith("plugin/")]
    assert first and all(c["paths"] == ["-"] for c in first)


def run(
    case: str, scenario: str, path: str, status: str = "pass", **more: Any
) -> Dict[str, Any]:
    """A report row of a main-flow case."""
    return {
        "name": case,
        "scenario": scenario,
        "main_flow": True,
        "path_exception": None,
        "path": path,
        "status": status,
        **more,
    }


def _statuses(built: Optional[Dict[str, Any]]) -> Dict[Tuple[str, str], str]:
    assert built is not None
    return {(r["scenario"], r["path"]): r["status"] for r in built["rows"]}


def test_the_matrix_has_a_status_per_scenario_and_required_path() -> None:
    built = matrix.build(
        [
            run("A", "US-1", "cli"),
            run("A", "US-1", "mcp"),
            run("B", "US-2", "cli", "fail"),
            run("B", "US-2", "mcp", "pending"),
            run("C", "US-3", "cli", "error"),
        ]
    )
    assert _statuses(built) == {
        ("US-1", "cli"): "pass",
        ("US-1", "mcp"): "pass",
        ("US-2", "cli"): "fail",
        ("US-2", "mcp"): "pending",
        ("US-3", "cli"): "fail",
        ("US-3", "mcp"): "missing",
    }
    assert built is not None
    assert built["missing"] == ["US-3 mcp"]
    failed = [r for r in built["rows"] if r["status"] == "fail"]
    assert [(r["cases"], r["not_passed"]) for r in failed] == [
        (["B"], ["B"]),
        (["C"], ["C"]),
    ]


@pytest.mark.parametrize(
    ("statuses", "worst"),
    [
        (["pass", "fail"], "fail"),
        (["fail", "error"], "fail"),
        (["fail", "pending"], "fail"),
        (["pass", "pass"], "pass"),
    ],
)
def test_the_worst_status_of_the_cases_on_a_path_is_shown(
    statuses: List[str], worst: str
) -> None:
    rows = [run(f"C{n}", "US-1", "mcp", s) for n, s in enumerate(statuses)]
    assert _statuses(matrix.build(rows))[("US-1", "mcp")] == worst


def test_an_mcp_only_scenario_needs_only_the_mcp_path() -> None:
    built = matrix.build([run("A", MCP_ONLY, "mcp")])
    assert _statuses(built) == {(MCP_ONLY, "mcp"): "pass"}


def test_a_scenario_of_size_limit_cases_needs_only_the_mcp_path() -> None:
    limit = run("A", "US-3", "mcp", path_exception="mcp-size-limit")
    assert _statuses(matrix.build([limit])) == {("US-3", "mcp"): "pass"}
    mixed = [limit, run("B", "US-3", "cli"), run("B", "US-3", "mcp", "fail")]
    assert _statuses(matrix.build(mixed)) == {
        ("US-3", "cli"): "pass",
        ("US-3", "mcp"): "fail",
    }


@pytest.mark.parametrize("exception", matrix.EXCEPTIONS)
def test_a_path_exception_needs_no_path_its_validator_forbids(exception: str) -> None:
    scenario = MCP_ONLY if exception == "mcp-only-scenario" else "US-3"
    assert matrix.validate(main(scenario, "mcp", path_exception=exception)) == []
    built = matrix.build([run("A", scenario, "mcp", path_exception=exception)])
    assert built is not None and built["missing"] == []


def test_a_case_that_is_not_main_flow_never_enters_the_matrix() -> None:
    other = run("A", "US-1", "cli", "fail", main_flow=False)
    assert matrix.build([other]) is None
    built = matrix.build([run("B", "US-1", "cli"), run("B", "US-1", "mcp"), other])
    assert _statuses(built) == {("US-1", "cli"): "pass", ("US-1", "mcp"): "pass"}
