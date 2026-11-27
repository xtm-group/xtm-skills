"""`files` grader: the final fixture diff against the initial commit.

The record holds each turn's changes; folded together they are the final diff,
ignored files included and `.git/` excluded (the snapshot leaves it out).
`turn: N` grades the changes of turn N alone. An `exact` mismatch shows the
start of a unified diff from the expected file.
"""

from __future__ import annotations

import difflib
import re
from typing import Any, Dict, List, Mapping, Optional

from evals.graders.base import GraderResult, Run, fail, ok

__all__ = ["check", "final_changes", "glob_match"]

KIND = "files"
DIFF_LINES = 12


def final_changes(record: Mapping[str, Any]) -> Dict[str, str]:
    """Changed paths after the whole run, as `added`, `modified` or `deleted`."""
    first: Dict[str, str] = {}
    last: Dict[str, str] = {}
    for turn in record.get("turns") or []:
        for path, status in (turn.get("files") or {}).items():
            first.setdefault(path, status)
            last[path] = status
    changes: Dict[str, str] = {}
    for path, status in last.items():
        existed = first[path] != "added"
        exists = status != "deleted"
        if existed and exists:
            changes[path] = "modified"
        elif existed:
            changes[path] = "deleted"
        elif exists:
            changes[path] = "added"
    return changes


def _turn_changes(record: Mapping[str, Any], which: Any) -> Optional[Dict[str, str]]:
    for position, turn in enumerate(record.get("turns") or []):
        if turn.get("index", position) == which:
            return dict(turn.get("files") or {})
    return None


def glob_match(pattern: str, path: str) -> bool:
    """`*` and `?` stay inside a folder, `**` crosses folders."""
    regex = ""
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if pattern.startswith("**/", index):
            regex += "(?:.*/)?"
            index += 3
            continue
        if pattern.startswith("**", index):
            regex += ".*"
            index += 2
            continue
        if char == "*":
            regex += "[^/]*"
        elif char == "?":
            regex += "[^/]"
        else:
            regex += re.escape(char)
        index += 1
    return re.fullmatch(regex, path) is not None


def _list(paths: List[str]) -> str:
    return ", ".join(paths)


def check(record: Mapping[str, Any], spec: Mapping[str, Any], run: Run) -> GraderResult:
    if "turn" in spec:
        found = _turn_changes(record, spec["turn"])
        if found is None:
            return fail(KIND, f"the run has no turn {spec['turn']}")
        changes = found
    else:
        changes = final_changes(record)
    modes = [key for key in ("none", "only", "exact") if key in spec]
    if len(modes) != 1:
        return fail(KIND, "files needs exactly one of none, only and exact")
    mode = modes[0]
    if mode == "none":
        if changes:
            return fail(
                KIND, f"expected no changed files, changed: {_list(sorted(changes))}"
            )
        return ok(KIND)
    if mode == "only":
        globs = [str(g) for g in spec["only"]]
        stray = sorted(
            path
            for path in changes
            if not any(glob_match(glob, path) for glob in globs)
        )
        if stray:
            return fail(
                KIND,
                f"changed outside {_list(globs)}: {_list(stray)}",
            )
        return ok(KIND)
    return _exact(changes, spec["exact"], run)


def _exact(
    changes: Mapping[str, str], wanted: Mapping[str, Any], run: Run
) -> GraderResult:
    outside = sorted(path for path in changes if path not in wanted)
    if outside:
        return fail(KIND, f"changed path not in the exact map: {_list(outside)}")
    for path, source in wanted.items():
        if source is None:
            if changes.get(path) != "deleted":
                return fail(KIND, f"{path} should be deleted, it is not")
            continue
        if path not in changes or changes[path] == "deleted":
            return fail(KIND, f"{path} should be present, it was not written")
        if run.repo is None or run.expected is None:
            return fail(KIND, f"cannot compare {path}: no repo copy to read")
        try:
            actual = (run.repo / path).read_bytes()
            want = (run.expected / str(source)).read_bytes()
        except OSError as err:
            return fail(KIND, f"cannot read {path} or its expected file: {err}")
        if actual != want:
            return fail(
                KIND,
                f"{path} differs from expected file {source}:\n{_diff(want, actual)}",
            )
    return ok(KIND)


def _diff(want: bytes, actual: bytes) -> str:
    lines = list(
        difflib.unified_diff(
            want.decode("utf-8", "replace").splitlines(),
            actual.decode("utf-8", "replace").splitlines(),
            lineterm="",
            n=0,
        )
    )[2:] or ["(only the line endings differ)"]
    more = len(lines) - DIFF_LINES
    return "\n".join(
        lines[:DIFF_LINES] + ([f"... {more} more lines"] if more > 0 else [])
    )
