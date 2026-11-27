"""The token report: what each measured operation cost, per path.

`build(rows)` reads report rows joined with their case's `measures` and the
`turns` the row carries. Dev tooling; never shipped.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence

__all__ = ["build"]

PATHS = ("cli", "mcp")


def _sum(
    run: Optional[Mapping[str, Any]], measures: Mapping[str, Any]
) -> Dict[str, Any]:
    """The tokens of the turns from message `first` to `last`, or why there are none."""
    if run is None:
        return {"missing": "not run"}
    if run["status"] != "pass":
        return {"missing": f"status {run['status']}"}
    turns = run["turns"]
    if not any(t["message_index"] >= measures["last"] for t in turns):
        return {"missing": f"stopped before message {measures['last']}"}
    inside = [
        t for t in turns if measures["first"] <= t["message_index"] <= measures["last"]
    ]
    if not inside:
        return {
            "missing": f"no turn in messages {measures['first']} to {measures['last']}"
        }
    return {
        "input_tokens": sum(
            t["input_tokens"]
            + t["cache_creation_input_tokens"]
            + t["cache_read_input_tokens"]
            for t in inside
        ),
        "output_tokens": sum(t["output_tokens"] for t in inside),
    }


def build(rows: Sequence[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """The tokens per measured operation and path, or None without a measuring case.

    A row is a report row: `name`, `path`, `status`, `turns` and the case's
    `measures`. Each measuring case gives a row for `cli` and for `mcp`: the
    input (uncached, cache writes and cache reads) and the output tokens of its
    turns in the measured messages, or `missing` with the reason.
    """
    measuring = [r for r in rows if r["measures"]]
    out: List[Dict[str, Any]] = []
    for case in dict.fromkeys(r["name"] for r in measuring):
        mine = [r for r in measuring if r["name"] == case]
        measures = mine[0]["measures"]
        for path in PATHS:
            run = next((r for r in mine if r["path"] == path), None)
            out.append(
                {
                    "operation": measures["operation"],
                    "path": path,
                    "case": case,
                    **_sum(run, measures),
                }
            )
    return {"rows": out} if out else None
