"""Tests for the path rule of the eval cases."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest
import yaml

from evals import cases

ROOT = Path(__file__).resolve().parents[2]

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


BAD: Dict[str, Tuple[Dict[str, Any], str, str]] = {
    "dash-and-cli": ({"paths": ["-", "cli"]}, "paths", "one path"),
    "two-paths": ({"paths": ["cli", "mcp"]}, "paths", "one path"),
    "no-path": ({"paths": []}, "paths", "one path"),
    "unknown-path": ({"paths": ["native"]}, "paths", "one path"),
    # options no case uses are unknown, not silently ignored
    "main-flow": ({"main_flow": True}, "main_flow", "unknown field"),
    "scenario": ({"scenario": "US-2"}, "scenario", "unknown field"),
    "path-exception": (
        {"paths": ["mcp"], "path_exception": "mcp-size-limit"},
        "path_exception",
        "unknown field",
    ),
    "measures": (
        {"paths": ["cli"], "measures": {"operation": "push_source"}},
        "measures",
        "unknown field",
    ),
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
}


@pytest.mark.parametrize("name", sorted(GOOD))
def test_a_good_path_case_loads_with_its_paths(tmp_path: Path, name: str) -> None:
    change, paths = GOOD[name]
    result = _load(tmp_path, change)
    assert result["problems"] == []
    (case,) = result["cases"]
    assert case["paths"] == paths


def test_the_repo_cases_load_and_the_first_spec_runs_once() -> None:
    result = cases.load({})
    assert result["problems"] == []
    first = [c for c in result["cases"] if c["spec"] == "001"]
    assert first and all(c["paths"] == ["-"] for c in first)
