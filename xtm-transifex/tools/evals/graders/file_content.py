"""`file_content` grader: one file of the repo copy after the run.

`file` names it, relative to the repo. With `path` (a stub state query, such
as `a.b[0].c`) the checks judge that value of the parsed JSON; without it
`keys` judges the JSON root and the other checks the file's text as written.
Every check given must hold: `keys` (the object's keys, in order), `equals`
(exact, JSON types kept apart), `matches` and `not_matches` (a regular
expression searched in a string) and `contains` (a substring of a string, a
member of a list or a key of an object).
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Mapping, Optional, Tuple

from evals import stubstate
from evals.graders.base import GraderResult, Run, contains, fail, ok, same_json

__all__ = ["CHECKS", "check"]

KIND = "file_content"
CHECKS = ("keys", "equals", "matches", "not_matches", "contains")


def _object(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    found: Dict[str, Any] = {}
    for key, value in pairs:
        if key in found:
            raise ValueError(f"duplicate key {key!r}")
        found[key] = value
    return found


def _problem(mode: str, wanted: Any, value: Any) -> Optional[str]:
    """What is wrong with `value` for one check, or None when it holds."""
    if mode == "keys":
        if not isinstance(value, dict):
            return f"is {type(value).__name__}, not an object"
        if list(value) != wanted:
            return f"has keys {list(value)}, expected {wanted}"
    elif mode == "equals":
        if not same_json(wanted, value):
            return f"is {value!r}, expected {wanted!r}"
    elif mode in ("matches", "not_matches") and not isinstance(value, str):
        return f"is {type(value).__name__}, not a string"
    elif mode == "matches":
        if not re.search(str(wanted), value):
            return f"does not match {wanted}"
    elif mode == "not_matches":
        if re.search(str(wanted), value):
            return f"matches {wanted}"
    elif not contains(value, wanted):
        return f"does not contain {wanted!r}"
    return None


def check(record: Mapping[str, Any], spec: Mapping[str, Any], run: Run) -> GraderResult:
    name = spec.get("file")
    modes = [key for key in CHECKS if key in spec]
    if not isinstance(name, str) or not modes:
        return fail(
            KIND,
            f"file_content needs a file and at least one of {', '.join(CHECKS)}",
        )
    if run.repo is None:
        return fail(KIND, f"cannot read {name}: no repo copy to read")
    try:
        text = (run.repo / name).read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as err:
        return fail(KIND, f"cannot read {name}: {err}")
    path = spec.get("path")
    value: Any = text
    if path is not None or "keys" in spec:
        try:
            value = json.loads(text, object_pairs_hook=_object)
        except ValueError as err:
            return fail(KIND, f"{name} is not valid JSON: {err}")
    where = name
    if path is not None:
        where = f"{name} at {path}"
        try:
            value = stubstate.query(value, str(path))
        except stubstate.QueryError as err:
            return fail(KIND, f"{name}: cannot resolve {err}")
    for mode in modes:
        target = text if path is None and mode != "keys" else value
        problem = _problem(mode, spec[mode], target)
        if problem:
            return fail(KIND, f"{where} {problem}")
    return ok(KIND)
