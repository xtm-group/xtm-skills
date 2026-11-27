"""The CLI and MCP-only path rules of the eval cases.

`validate(case)` returns `[(field, message)]` for the path fields of one case:
`paths`, `main_flow`, `scenario`, `path_exception` and `measures` (the operation
a case measures, as a range of developer messages). A main-flow case covers
the main flow of a scenario and runs on both paths unless it names one of the
declared exceptions; a scenario listed in `mcp_only_scenarios` of
`evals/harness.json` runs MCP-only. Every other case runs once.
`default_paths(case)` gives the paths of a case that lists none; `build(rows)`
the scenario x path matrix of a run. Dev tooling; never shipped.
"""

from __future__ import annotations

import functools
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

__all__ = ["EXCEPTIONS", "OPERATIONS", "build", "default_paths", "validate"]

ROOT = Path(__file__).resolve().parents[2]
PATHS = ("-", "cli", "mcp")
# worst first: a failing case is never hidden behind a pending one
WORST_FIRST = ("error", "fail", "pending", "pass")
# `path-independent`: the case checks nothing that differs between the paths
EXCEPTIONS = ("mcp-only-scenario", "mcp-size-limit", "path-independent")
SCENARIO_RE = re.compile(r"^US-\d+$")
OPERATIONS = ("push_source", "push_translations", "pull_source", "pull_translations")
ONE_PATH = (
    "a main-flow case runs on both paths unless it names an allowed exception "
    f"({', '.join(EXCEPTIONS)})"
)

Problem = Tuple[str, str]


def default_paths(case: Mapping[str, Any]) -> List[str]:
    return ["cli", "mcp"] if case.get("main_flow") is True else ["-"]


@functools.lru_cache(maxsize=None)
def _mcp_only_scenarios() -> Tuple[str, ...]:
    harness = json.loads((ROOT / "evals" / "harness.json").read_text(encoding="utf-8"))
    return tuple(harness["mcp_only_scenarios"])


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
    elif exception is not None and paths != ["mcp"]:
        out.append(("path_exception", f"{exception} needs paths: [mcp]"))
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


def build(rows: Sequence[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """The scenario x path matrix of the main-flow rows, or None without any.

    A row is a report row: `name`, `path`, `status` and the case's `scenario`,
    `main_flow` and `path_exception`. Each scenario needs `cli` and `mcp`,
    but `mcp` only when it is MCP-only or its cases all name a path exception.
    A path's status is the worst of its cases (error, fail, pending, pass), with
    `error` shown as `fail`; a required path with no case is `missing`.
    """
    main = [r for r in rows if r["main_flow"]]
    if not main:
        return None
    mcp_only = _mcp_only_scenarios()
    out: List[Dict[str, Any]] = []
    missing: List[str] = []
    for scenario in dict.fromkeys(r["scenario"] for r in main):
        mine = [r for r in main if r["scenario"] == scenario]
        one_path = all(r["path_exception"] for r in mine)  # each needs paths: [mcp]
        for path in ("mcp",) if scenario in mcp_only or one_path else ("cli", "mcp"):
            found = [r for r in mine if r["path"] == path]
            if not found:
                status = "missing"
                missing.append(f"{scenario} {path}")
            else:
                status = min((r["status"] for r in found), key=WORST_FIRST.index)
            out.append(
                {
                    "scenario": scenario,
                    "path": path,
                    "status": "fail" if status == "error" else status,
                    "cases": [r["name"] for r in found],
                    "not_passed": [r["name"] for r in found if r["status"] != "pass"],
                }
            )
    return {"rows": out, "missing": missing}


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
    return out
