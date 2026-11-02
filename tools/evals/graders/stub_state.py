"""`stub_state` grader: the stub state file after the run."""

from __future__ import annotations

import json
from typing import Any, Mapping

from evals import stubstate
from evals.graders.base import GraderResult, Run, fail, ok, same_json

__all__ = ["check"]

KIND = "stub_state"
CHECKS = ("equals", "count", "contains", "absent")


def _contains(value: Any, item: Any) -> bool:
    if isinstance(value, str):
        return isinstance(item, str) and item in value
    if isinstance(value, (list, dict)):
        return item in value
    return False


def check(record: Mapping[str, Any], spec: Mapping[str, Any], run: Run) -> GraderResult:
    query = spec.get("query")
    modes = [key for key in CHECKS if key in spec]
    if not isinstance(query, str) or len(modes) != 1:
        return fail(
            KIND, "stub_state needs a query and one of equals, count, contains, absent"
        )
    name = str(record.get("stub_state_after") or "state.json")
    try:
        state = json.loads((run.run_dir / name).read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        return fail(KIND, f"cannot read the stub state {name}: {err}")
    mode = modes[0]
    try:
        value = stubstate.query(state, query)
    except stubstate.QueryError as err:
        ambiguous = isinstance(err, stubstate.AmbiguousQueryError)
        if mode == "absent" and spec["absent"] and not ambiguous:
            return ok(KIND)
        return fail(KIND, f"cannot resolve {err}")
    wanted = spec[mode]
    if mode == "absent":
        if wanted:
            return fail(KIND, f"{query} exists, expected it absent")
        return ok(KIND)
    if mode == "equals":
        if not same_json(wanted, value):
            return fail(KIND, f"{query} is {value!r}, expected {wanted!r}")
    elif mode == "count":
        size = len(value) if isinstance(value, (list, dict, str)) else None
        if size != wanted:
            return fail(KIND, f"{query} has {size} items, expected {wanted}")
    elif not _contains(value, wanted):
        return fail(KIND, f"{query} does not contain {wanted!r}")
    return ok(KIND)
