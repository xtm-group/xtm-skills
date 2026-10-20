"""`stub_calls` grader: the stub server's call log."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping

from evals.graders.base import GraderResult, Run, fail, load_jsonl, ok

__all__ = ["check", "subset"]

KIND = "stub_calls"


def subset(wanted: Any, actual: Any) -> bool:
    """Deep subset match: maps by key, everything else by equality."""
    if isinstance(wanted, Mapping):
        return isinstance(actual, Mapping) and all(
            key in actual and subset(value, actual[key])
            for key, value in wanted.items()
        )
    return bool(wanted == actual)


def _error_text(call: Mapping[str, Any]) -> str:
    result = call.get("result")
    if not isinstance(result, Mapping):
        return ""
    return " ".join(
        str(block.get("text", ""))
        for block in result.get("content") or []
        if isinstance(block, Mapping)
    )


def _describe(spec: Mapping[str, Any]) -> str:
    parts = [str(spec.get("tool"))]
    for key in ("turn", "outcome", "args", "error_contains"):
        if key in spec:
            label = f"turn {spec[key]}" if key == "turn" else f"{key} {spec[key]}"
            parts.append(label)
    return ", ".join(parts)


def check(record: Mapping[str, Any], spec: Mapping[str, Any], run: Run) -> GraderResult:
    tool = spec.get("tool")
    if not isinstance(tool, str):
        return fail(KIND, "stub_calls needs a tool")
    calls: List[Dict[str, Any]] = [
        call
        for call in load_jsonl(run.records / "stub-calls.jsonl")
        if call.get("name") == tool and not call.get("pseudo")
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
    made = spec.get("made", True)
    what = _describe(spec)
    if not made:
        if calls:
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
        return fail(KIND, f"expected a call to {what}, found none")
    return ok(KIND)
