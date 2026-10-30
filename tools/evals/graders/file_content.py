"""`file_content` grader: one file of the repo copy after the run.

`json` checks the parsed file: each entry has a `query` (stub-state syntax, `""` is
the root) and one of `equals`, `absent`, `matches`, `not_matches` and `keys` (the
exact ordered keys of an object). `matches` and `not_matches` use `re.search` with
no flags; a pattern that needs one starts with it, like `(?i)`. `contains` and
`not_contains` look for raw text in the file.
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping, Optional

from evals import stubstate
from evals.graders.base import GraderResult, Run, fail, ok, same_json

__all__ = ["FIELDS", "JSON_CHECKS", "check"]

KIND = "file_content"
FIELDS = ("path", "json", "contains", "not_contains")
JSON_CHECKS = ("equals", "absent", "matches", "not_matches", "keys")


def _check_json(document: Any, entry: Mapping[str, Any]) -> Optional[str]:
    """Why the entry fails on the document, or `None`."""
    query = entry["query"]
    where = query or "the root"
    try:
        value = stubstate.query(document, query) if query else document
    except stubstate.QueryError as err:
        if "absent" in entry and not isinstance(err, stubstate.AmbiguousQueryError):
            return None
        return f"cannot resolve {err}"
    if "absent" in entry:
        return f"{where} exists, expected it absent"
    if "equals" in entry:
        if not same_json(entry["equals"], value):
            return f"{where} is {value!r}, expected {entry['equals']!r}"
    elif "keys" in entry:
        if not isinstance(value, dict):
            return f"{where} is not an object"
        if list(value) != entry["keys"]:
            return f"{where} has keys {list(value)}, expected {entry['keys']}"
    else:
        mode = "matches" if "matches" in entry else "not_matches"
        if not isinstance(value, str):
            return f"{where} is not a string, so {mode} cannot apply"
        if bool(re.search(entry[mode], value)) != (mode == "matches"):
            verb = "does not match" if mode == "matches" else "matches"
            return f"{where} {verb} {entry[mode]}"
    return None


def check(record: Mapping[str, Any], spec: Mapping[str, Any], run: Run) -> GraderResult:
    path = spec["path"]
    if run.repo is None:
        return fail(KIND, f"cannot read {path}: no repo copy")
    try:
        text = (run.repo / path).read_bytes().decode("utf-8-sig")
    except (OSError, ValueError) as err:
        return fail(KIND, f"cannot read {path}: {err}")
    if "json" in spec:
        try:
            document = json.loads(text)
        except ValueError as err:
            return fail(KIND, f"{path} is not valid JSON: {err}")
        for entry in spec["json"]:
            reason = _check_json(document, entry)
            if reason:
                return fail(KIND, f"{path}: {reason}")
    if "contains" in spec and spec["contains"] not in text:
        return fail(KIND, f"{path} does not contain {spec['contains']!r}")
    if "not_contains" in spec and spec["not_contains"] in text:
        return fail(KIND, f"{path} contains {spec['not_contains']!r}")
    return ok(KIND)
