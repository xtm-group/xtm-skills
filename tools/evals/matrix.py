"""The CLI and MCP-only path rules of the eval cases.

`validate(case)` returns `[(field, message)]` for the path fields of one case:
`paths`, `main_flow`, `scenario`, `path_exception`, each grader's `on_path`,
`measures` (the operation a case measures, as a range of developer messages)
and `fake_tx` (the fake `tx` CLI's `version` and `token`). A main-flow case
covers the main flow of a scenario and runs on both paths unless it names one
of the declared exceptions; a scenario listed in `mcp_only_scenarios` of
`evals/harness.json` runs MCP-only. Every other case runs once.
`default_paths(case)` gives the paths of a case that lists none. Dev tooling;
never shipped.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, List, Mapping, Tuple

__all__ = ["EXCEPTIONS", "OPERATIONS", "default_paths", "validate"]

ROOT = Path(__file__).resolve().parents[2]
PATHS = ("-", "cli", "mcp")
EXCEPTIONS = ("mcp-only-scenario", "mcp-size-limit")
SCENARIO_RE = re.compile(r"^US-\d+$")
OPERATIONS = ("push_source", "push_translations", "pull_source", "pull_translations")
VERSION_RE = re.compile(r"^\d+(\.\d+)*$")
FAKE_TX_KEYS = ("version", "token")
ONE_PATH = (
    "a main-flow case runs on both paths unless it names an allowed exception "
    f"({', '.join(EXCEPTIONS)})"
)

Problem = Tuple[str, str]


def default_paths(case: Mapping[str, Any]) -> List[str]:
    return ["cli", "mcp"] if case.get("main_flow") is True else ["-"]


def _graders(case: Mapping[str, Any]) -> List[Tuple[str, Mapping[str, Any]]]:
    found: List[Tuple[str, Mapping[str, Any]]] = []
    for index, grader in enumerate(case.get("graders") or []):
        if isinstance(grader, dict):
            found.append((f"graders[{index}]", grader))
    for number, message in enumerate(case.get("developer") or []):
        if isinstance(message, dict):
            for index, grader in enumerate(message.get("graders") or []):
                if isinstance(grader, dict):
                    found.append((f"developer[{number}].graders[{index}]", grader))
    return found


def _mcp_only_scenarios() -> List[str]:
    harness = json.loads((ROOT / "evals" / "harness.json").read_text(encoding="utf-8"))
    return list(harness["mcp_only_scenarios"])


def _main_flow(case: Mapping[str, Any], paths: List[str]) -> List[Problem]:
    out: List[Problem] = []
    scenario = case.get("scenario")
    exception = case.get("path_exception")
    mcp_only = scenario in _mcp_only_scenarios()
    if scenario is None:
        out.append(("scenario", "required for a main-flow case"))
    if "-" in paths:
        out.append(("paths", "a main-flow case runs on cli and mcp, never on -"))
    if mcp_only and "cli" in paths:
        out.append(("paths", "this scenario's main flow runs MCP-only: no cli path"))
    if exception is not None and exception not in EXCEPTIONS:
        out.append(
            (
                "path_exception",
                f"unknown exception {exception!r}: use {', '.join(EXCEPTIONS)}",
            )
        )
    elif exception == "mcp-only-scenario" and (not mcp_only or paths != ["mcp"]):
        out.append(
            (
                "path_exception",
                "mcp-only-scenario needs a scenario from mcp_only_scenarios in "
                "evals/harness.json and paths: [mcp]",
            )
        )
    elif exception == "mcp-size-limit" and paths != ["mcp"]:
        out.append(("path_exception", "mcp-size-limit needs paths: [mcp]"))
    elif len(paths) == 1 and paths != ["-"] and exception is None:
        out.append(("paths", ONE_PATH))
    return out


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _measures(case: Mapping[str, Any], paths: List[str]) -> List[Problem]:
    measures = case.get("measures")
    if measures is None:
        return []
    if not isinstance(measures, dict):
        return [("measures", "must be a map with operation, first and last")]
    out: List[Problem] = []
    for key in measures:
        if key not in ("operation", "first", "last"):
            out.append((f"measures.{key}", "unknown field"))
    if measures.get("operation") not in OPERATIONS:
        out.append(("measures.operation", f"must be one of {', '.join(OPERATIONS)}"))
    first: Any = measures.get("first")
    last: Any = measures.get("last")
    count = len(case.get("developer") or [])
    if not (_is_int(first) and _is_int(last)):
        out.append(("measures", "first and last must be message indexes"))
    else:
        if first < 0 or first > last:
            out.append(("measures.first", "must be at least 0 and not after last"))
        if last >= count:
            out.append(
                (
                    "measures.last",
                    f"must be the index of a developer message (0 to {count - 1})",
                )
            )
    if paths == ["-"]:
        out.append(("measures", "a measuring case needs a path: cli or mcp"))
    return out


def _fake_tx(value: Any) -> List[Problem]:
    if value is None:
        return []
    if not isinstance(value, dict):
        return [("fake_tx", "must be a map with version and token")]
    out: List[Problem] = []
    for key in value:
        if key not in FAKE_TX_KEYS:
            out.append((f"fake_tx.{key}", "unknown field: use version or token"))
    version = value.get("version")
    if "version" in value and not (
        isinstance(version, str) and VERSION_RE.match(version)
    ):
        out.append(
            ("fake_tx.version", "must be a dotted version string such as 1.6.17")
        )
    if "token" in value and not isinstance(value["token"], bool):
        out.append(("fake_tx.token", "must be true or false"))
    return out


def validate(case: Mapping[str, Any]) -> List[Problem]:
    out: List[Problem] = []
    main = case.get("main_flow", False)
    if not isinstance(main, bool):
        out.append(("main_flow", "must be true or false"))
        main = False
    scenario = case.get("scenario")
    if scenario is not None and (
        not isinstance(scenario, str) or not SCENARIO_RE.match(scenario)
    ):
        out.append(("scenario", "must look like US-n"))
    paths = case.get("paths", default_paths({"main_flow": main}))
    if not isinstance(paths, list) or not paths or not all(p in PATHS for p in paths):
        return out + [("paths", "must be a non-empty list drawn from -, cli and mcp")]
    if len(set(paths)) != len(paths):
        out.append(("paths", "must not repeat a path"))
    if "-" in paths and len(paths) > 1:
        out.append(("paths", "- must stand alone"))
    if main:
        out.extend(_main_flow(case, paths))
    else:
        if len(set(paths)) > 1:
            out.append(("paths", "only a main-flow case runs on both paths"))
        if case.get("path_exception") is not None:
            out.append(
                ("path_exception", "only a main-flow case takes a path exception")
            )
    out.extend(_measures(case, paths))
    out.extend(_fake_tx(case.get("fake_tx")))
    for field, grader in _graders(case):
        if "on_path" in grader and grader["on_path"] not in paths:
            out.append(
                (
                    f"{field}.on_path",
                    f"{grader['on_path']!r} is not one of the case's paths",
                )
            )
    return out
