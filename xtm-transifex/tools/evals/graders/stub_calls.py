"""`stub_calls` grader: the stub server's call log.

A spec names a `tool` (`"*"` for any stub tool, which leaves out pseudo-tool calls;
a pseudo-tool is named like any other), or takes `write_tools: true` instead: any
tool registered with `write=True`, a schema-only one included. It narrows the calls
with `turn`, `outcome`, `args`, `error_contains`, `result` and `result_keys`. `args`
and `result` are deep
subset matches: maps by key, lists element by element at equal length, anything else
by equality (`true` is not `1`). `result_keys` maps a path in the result (`""`,
dotted fields, `[n]`, `[*]` for every element, and it must match at least one) to the
exact keys of the object found there. Like `args` and `turn`, it narrows the calls
first, so with `made: false` it means "no call whose result has these keys".
`error_contains` searches the text of any call's result, an `ok` one too: add
`outcome: error` to look only at failures.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

from evals import stubstate, writes
from evals.graders.base import GraderResult, Run, fail, load_jsonl, ok

__all__ = ["ANY_TOOL", "check", "parse_result_path", "subset"]

KIND = "stub_calls"
ANY_TOOL = "*"
# With `tool: "*"` there is no tool to read a result from, so only these apply.
ANY_TOOL_FIELDS = (
    "type",
    "tool",
    "write_tools",
    "made",
    "count",
    "turn",
    "outcome",
    "args",
)
FIELDS = (*ANY_TOOL_FIELDS, "error_contains", "result", "result_keys")

Segment = Union[str, int, None]  # a field name, an index, or None for `[*]`

_INDEX = re.compile(r"\[(0|[1-9]\d*|\*)\]")


def subset(wanted: Any, actual: Any) -> bool:
    """Deep subset match: maps by key, everything else by equality."""
    if isinstance(wanted, Mapping):
        return isinstance(actual, Mapping) and all(
            key in actual and subset(value, actual[key])
            for key, value in wanted.items()
        )
    if isinstance(wanted, list):
        return (
            isinstance(actual, list)
            and len(wanted) == len(actual)
            and all(subset(w, a) for w, a in zip(wanted, actual))
        )
    if isinstance(wanted, bool) or isinstance(actual, bool):
        return wanted is actual  # Python makes `True == 1`, a check must not
    return bool(wanted == actual)


def parse_result_path(path: str) -> List[Segment]:
    """Split a `result_keys` path into segments; `ValueError` says what is wrong.

    Field names follow the stub-state query grammar (`stubstate.NAME_RE`), but the
    parser is not shared: the empty path, a leading `[n]` and `[*]` are valid here
    and not there, and its `[field=value]` selectors, `["a.b"]` quoted keys and
    `[01]` indexes are not valid here. One parser would need a flag for each of
    those rules, and each caller would read past the other's.
    """
    segments: List[Segment] = []
    position = 0
    need_name = bool(path) and not path.startswith("[")
    while position < len(path):
        if need_name:
            name = stubstate.NAME_RE.match(path, position)
            if not name:
                raise ValueError(f"expected a field name at position {position}")
            segments.append(name.group(0))
            position = name.end()
            need_name = False
        elif path[position] == ".":
            position += 1
            need_name = True
            if position == len(path):
                raise ValueError("the path ends with a dot")
        else:
            index = _INDEX.match(path, position)
            if not index:
                raise ValueError(f"unexpected character at position {position}")
            segments.append(None if index.group(1) == "*" else int(index.group(1)))
            position = index.end()
    return segments


def _found(value: Any, segments: Sequence[Segment]) -> Optional[List[Any]]:
    """The values `segments` points at, or None when the path does not resolve."""
    values = [value]
    for segment in segments:
        nxt: List[Any] = []
        for item in values:
            if isinstance(segment, str):
                if not isinstance(item, Mapping) or segment not in item:
                    return None
                nxt.append(item[segment])
            elif not isinstance(item, list):
                return None
            elif segment is None:  # `[*]`: every element
                nxt.extend(item)
            elif segment < len(item):
                nxt.append(item[segment])
            else:
                return None
        values = nxt
    return values or None


def _keys_problem(value: Any, wanted: Mapping[str, Sequence[str]]) -> Optional[str]:
    """Why `value` does not have the keys of `wanted`, or None when it does."""
    for path, keys in wanted.items():
        found = _found(value, parse_result_path(path))
        if found is None:
            return (
                f"nothing at `{path}` (a missing field, a bad index or an empty list)"
            )
        for item in found:
            if not isinstance(item, Mapping):
                return f"`{path}` is not an object"
            if sorted(item) != sorted(keys):
                return f"`{path}` has the keys {sorted(item)}, expected {sorted(keys)}"
    return None


def _error_text(call: Mapping[str, Any]) -> str:
    result = call.get("result")
    if isinstance(result, str):
        return result
    if not isinstance(result, Mapping):
        return ""
    if "content" not in result:
        return json.dumps(result, separators=(",", ":"))
    return " ".join(
        str(block.get("text", ""))
        for block in result.get("content") or []
        if isinstance(block, Mapping)
    )


def _describe(spec: Mapping[str, Any]) -> str:
    tool = str(spec.get("tool"))
    if spec.get("write_tools") is True:
        tool = "any write tool"
    parts = ["any stub tool" if tool == ANY_TOOL else tool]
    for key in ("turn", "outcome", "args", "error_contains", "result", "result_keys"):
        if key in spec:
            label = f"turn {spec[key]}" if key == "turn" else f"{key} {spec[key]}"
            parts.append(label)
    return ", ".join(parts)


def check(record: Mapping[str, Any], spec: Mapping[str, Any], run: Run) -> GraderResult:
    tool = spec.get("tool")
    write_names = writes.write_tools() if spec.get("write_tools") is True else None
    if write_names is None and not isinstance(tool, str):
        return fail(KIND, "stub_calls needs a tool or write_tools")

    def wanted(call: Mapping[str, Any]) -> bool:
        if write_names is not None:
            return call.get("name") in write_names
        return call.get("name") == tool or (tool == ANY_TOOL and not call.get("pseudo"))

    calls: List[Dict[str, Any]] = [
        call for call in load_jsonl(run.records / "stub-calls.jsonl") if wanted(call)
    ]
    if "turn" in spec:
        calls = [c for c in calls if c.get("turn") == spec["turn"]]
    if "outcome" in spec:
        calls = [c for c in calls if c.get("outcome") == spec["outcome"]]
    if "args" in spec:
        calls = [c for c in calls if subset(spec["args"], c.get("arguments") or {})]
    if "error_contains" in spec:
        text = str(spec["error_contains"])
        calls = [c for c in calls if text in _error_text(c)]
    if "result" in spec:
        calls = [c for c in calls if subset(spec["result"], c.get("result"))]
    problem = ""
    if "result_keys" in spec:
        checked = [
            (c, _keys_problem(c.get("result"), spec["result_keys"])) for c in calls
        ]
        calls = [call for call, why in checked if why is None]
        problem = next((why for _, why in checked if why), "")
    made = spec.get("made", True)
    what = _describe(spec)
    if not made:
        if calls:
            if tool == ANY_TOOL or write_names is not None:
                first = calls[0]
                return fail(
                    KIND,
                    f"stub tool `{first.get('name')}` called in turn {first.get('turn')}",
                )
            return fail(KIND, f"expected no call to {what}, found {len(calls)}")
        return ok(KIND)
    if "count" in spec:
        if len(calls) != spec["count"]:
            return fail(
                KIND,
                f"expected {spec['count']} calls to {what}, found {len(calls)}",
            )
        return ok(KIND)
    if not calls:
        detail = f": {problem}" if problem else ""
        return fail(KIND, f"expected a call to {what}, found none{detail}")
    return ok(KIND)
