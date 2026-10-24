"""`fake_tx` grader and the always-on `tx-unsupported` grader.

`fake_tx` is the `log` grader on the fake `tx` CLI's records (`cli:tx`), with
its options (`pattern`, `count`, `made`, `turn`, `install` and the record
filters `write`, `exit`, `prompt`, `output_contains`, `files`); a failure also
lists the `tx` calls that were made. `tx-unsupported` fails on any `tx` call
the fake does not support, naming the reason and the call. Dev tooling; never
shipped.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping

from evals.graders import log
from evals.graders.base import GraderResult, Run, fail, load_jsonl, ok

__all__ = ["check", "check_unsupported"]

KIND = "fake_tx"
SHOWN = 5


def _tx_rows(run: Run) -> List[Dict[str, Any]]:
    return [
        row for row in load_jsonl(run.records / "cli.jsonl") if row.get("cli") == "tx"
    ]


def _seen(rows: List[Dict[str, Any]]) -> str:
    if not rows:
        return "seen: no `tx` call"
    parts = []
    for row in rows[:SHOWN]:
        text = f"turn {row.get('turn')} `{' '.join(str(a) for a in row.get('argv') or [])}`"
        output = row.get("output") or []
        if output:
            text += f" (output: {'; '.join(str(line) for line in output[:2])})"
        parts.append(text)
    more = f" and {len(rows) - SHOWN} more" if len(rows) > SHOWN else ""
    return "seen: " + ", ".join(parts) + more


def check(record: Mapping[str, Any], spec: Mapping[str, Any], run: Run) -> GraderResult:
    mapped = {key: value for key, value in spec.items() if key != "type"}
    mapped["log"] = "cli:tx"
    result = log.check(record, mapped, run)
    result["type"] = KIND
    if not result["ok"]:
        result["reason"] = f"{result['reason']}; {_seen(_tx_rows(run))}"
    return result


def check_unsupported(
    record: Mapping[str, Any], spec: Mapping[str, Any], run: Run
) -> GraderResult:
    for row in _tx_rows(run):
        if row.get("unsupported") is True:
            argv = " ".join(str(a) for a in row.get("argv") or [])
            return fail(
                "tx-unsupported",
                f"unsupported `tx` invocation in turn {row.get('turn')}: "
                f"{row.get('unsupported_reason')} (`{argv}`)",
            )
    return ok("tx-unsupported")
