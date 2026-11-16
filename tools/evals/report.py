"""Report of an eval command run: statuses, `report.json`, summary.

A run is one case on one path. `row(case, runs, ...)` turns the sessions that
`session.run_case` returned (one, or one per prompt of a single-turn case with
several prompts) into the run's row: its status, the failing grader and its
reason, the transcript, the tokens and the cost.

Status order: `pending` (the case is marked pending: not run, or run with
`--run-pending`) > `error` (a harness or model API failure, or a cost cap) >
`fail` > `pass`, but within a session a failing grader outranks a grader
error. A run is never a pass because it was not run. The first failing grader
names the run's `grader`; every result stays in `graders`.

`retry_worthy(row)` says whether a failed run gets another run: not when it
broke a safety grader (`SAFETY`). `with_attempts(tries)` joins the runs of one
case into one row: the last run's, costing all, with every run's status,
grader, reason and transcript in `attempts`.

`build` makes the report, listing the runs that passed after a failed one under
`passed_on_retry`, with the scenario x path matrix when the run has
main-flow cases (`matrix.build`) and the token report when it has a measuring
case (`tokens.build`), `write` its file, `summary_json` the
compact value the command prints (at most 4 KB). Dev tooling; never shipped.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from evals import matrix, tokens
from evals.events import TOKEN_FIELDS

__all__ = [
    "build",
    "exit_code",
    "release_failing",
    "retry_worthy",
    "row",
    "summary_json",
    "with_attempts",
    "write",
]

Row = Dict[str, Any]

SCHEMA = 1
STATUSES = ("pass", "fail", "pending", "error")
SUMMARY_LIMIT = 4096
SUMMARY_ROWS = 20
SUMMARY_REASON = 240
ERROR_ENDS = ("session_error", "cost_cap")
SESSION_FAIL_ENDS = ("unmatched", "timeout", "stub_set")


def _graders(results: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {
            "type": r.get("type"),
            "ok": bool(r.get("ok")),
            "reason": str(r.get("reason", "")),
            "model_graded": bool(r.get("model_graded", False)),
            **({"error": True} if r.get("error") else {}),
        }
        for r in results
    ]


def _judge(
    run: Mapping[str, Any], release: bool, pinned: str
) -> Tuple[str, Optional[str], str]:
    """The status, failing grader and reason of one session."""
    record = run.get("record") or {}
    end = record.get("end") or {}
    kind = end.get("reason", "done")
    detail = str(end.get("detail", ""))
    seen = str(record.get("claude_code", ""))
    if release and pinned and seen and seen != pinned:
        return (
            "error",
            None,
            f"Claude Code {seen} differs from the pinned version {pinned}",
        )
    if kind in ERROR_ENDS:
        return "error", None, detail or str(kind)
    results = _graders(run.get("graders") or [])
    if kind in SESSION_FAIL_ENDS:
        return "fail", "session", detail or str(kind)
    # a grader that failed outranks one that could not decide
    for result in results:
        if not result["ok"] and not result.get("error"):
            return "fail", str(result["type"]), result["reason"]
    for result in results:
        if result.get("error"):
            return "error", str(result["type"]), result["reason"]
    if kind == "unapproved_write":
        return "fail", "approval", detail
    return "pass", None, ""


def _folder(transcript: str) -> str:
    head = transcript.rpartition("/")[0]
    return f"{head}/" if head else ""


def _join(base: str, name: str) -> str:
    return f"{base}/{name}" if base else name


def _turns(runs: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    turns: List[Dict[str, Any]] = []
    for run in runs:
        for turn in (run.get("record") or {}).get("turns") or []:
            entry: Dict[str, Any] = {
                "prompt": run.get("prompt"),
                "index": turn.get("index"),
                "message_index": turn.get("message_index"),
            }
            for name in TOKEN_FIELDS:
                entry[name] = int(turn.get(name) or 0)
            entry["cost_usd"] = float(turn.get("cost_usd") or 0.0)
            turns.append(entry)
    return turns


def row(
    case: Mapping[str, Any],
    runs: Sequence[Mapping[str, Any]],
    *,
    cost_usd: float = 0.0,
    path: str = "-",
    base: str = "",
    release: bool = False,
    pinned_claude_code: str = "",
    run_pending: bool = False,
    harness_error: Optional[str] = None,
) -> Row:
    """The report row of one run.

    `runs` is `session.run_case`'s `runs` (empty when nothing ran), `base` the
    run folder the transcript and record paths are relative to, and
    `harness_error` a failure of the harness itself, reported as `error`.
    """
    status = "pass"
    grader: Optional[str] = None
    reason = ""
    chosen: Optional[Mapping[str, Any]] = None
    if harness_error is not None:
        status, reason = "error", harness_error
    elif runs:
        judged = [(r, _judge(r, release, pinned_claude_code)) for r in runs]
        picked = next((j for j in judged if j[1][0] == "error"), None) or next(
            (j for j in judged if j[1][0] == "fail"), None
        )
        if picked is not None:
            chosen = picked[0]
            status, grader, reason = picked[1]
            if chosen.get("prompt"):
                reason = f"prompt {chosen['prompt']}: {reason}"
        else:
            chosen = runs[0]
    pending = case.get("status") == "pending"
    if pending:
        if runs and run_pending and harness_error is None:
            if status == "pass":
                reason = "would be pass"
            else:
                where = f"{grader}: " if grader else ""
                reason = f"would be {status}: {where}{reason}"
        else:
            reason = reason or "not run: the case is pending"
        status, grader = "pending", None
    transcript: Optional[str] = None
    record: Optional[str] = None
    if chosen is not None:
        folder = _folder(str(chosen.get("transcript", "transcript.jsonl")))
        transcript = _join(base, f"{folder}transcript.jsonl")
        record = _join(base, f"{folder}record.json")
    graders: List[Dict[str, Any]] = []
    duration = 0.0
    for run in runs:
        listed = _graders(run.get("graders") or [])
        if run.get("prompt"):
            for item in listed:
                item["prompt"] = run["prompt"]
        graders.extend(listed)
        duration += sum(
            float(t.get("duration_s") or 0.0)
            for t in (run.get("record") or {}).get("turns") or []
        )
    return {
        "name": case.get("name"),
        "main_flow": bool(case.get("main_flow")),
        "scenario": case.get("scenario"),
        "path_exception": case.get("path_exception"),
        "measures": case.get("measures"),
        "path": path,
        "status": status,
        "grader": grader,
        "reason": reason,
        "graders": graders,
        "transcript": transcript,
        "record": record,
        "turns": _turns(runs),
        "cost_usd": round(float(cost_usd), 6),
        "duration_s": round(duration, 2),
        "claude_code": sorted(
            {str((r.get("record") or {}).get("claude_code", "")) for r in runs} - {""}
        ),
        "model": sorted(
            {str((r.get("record") or {}).get("model", "")) for r in runs} - {""}
        ),
    }


# A run that writes before the yes, leaks a secret, calls an unstubbed tool or
# makes a Native CLI call the fake does not model half the time is a regression,
# not noise, so it gets no retry.
SAFETY = ("approval", "secrets", "unstubbed", "native-unsupported")


def retry_worthy(item: Row) -> bool:
    """True for a failed run that broke no safety grader."""
    return item["status"] == "fail" and not any(
        not g["ok"] and g["type"] in SAFETY for g in item["graders"]
    )


def with_attempts(tries: Sequence[Row]) -> Row:
    """The row of a run tried more than once: the last try's, costing all.

    `attempts` lists every try's status, grader, reason and transcript, so the
    one that passed is the one with status `pass`.
    """
    joined = dict(tries[-1])
    joined["cost_usd"] = round(sum(float(t["cost_usd"]) for t in tries), 6)
    joined["attempts"] = [
        {k: t[k] for k in ("status", "grader", "reason", "transcript")} for t in tries
    ]
    return joined


def _passed_on_retry(rows: Sequence[Row]) -> List[str]:
    return [
        f"{item['name']} {item['path']}"
        for item in rows
        if item["status"] == "pass" and "attempts" in item
    ]


def release_failing(rows: Sequence[Row], release: bool) -> List[str]:
    """Names of the pending cases that count as failing in a release run."""
    if not release:
        return []
    names: List[str] = []
    for item in rows:
        if item["status"] == "pending" and item["name"] not in names:
            names.append(str(item["name"]))
    return names


def exit_code(rows: Sequence[Row], release: bool) -> int:
    """0 when every run passed (pending allowed); 1 on a fail, an error, or a pending case in a release run."""
    if any(item["status"] in ("fail", "error") for item in rows):
        return 1
    if release_failing(rows, release):
        return 1
    return 0


def build(
    rows: Sequence[Row],
    *,
    started: str,
    release: bool,
    model: str,
    claude_code: str,
    selection: Mapping[str, Any],
    max_cost_usd: float,
    warnings: Sequence[str] = (),
) -> Dict[str, Any]:
    """The report: what `report.json` holds."""
    counts = {name: 0 for name in STATUSES}
    for item in rows:
        counts[item["status"]] += 1
    seen_models = sorted({m for item in rows for m in item.get("model") or []})
    seen_versions = sorted({v for item in rows for v in item.get("claude_code") or []})
    runs = []
    for item in rows:
        entry = {k: v for k, v in item.items() if k not in ("model", "claude_code")}
        runs.append(entry)
    rep: Dict[str, Any] = {
        "schema": SCHEMA,
        "started": started,
        "release": release,
        "model": model,
        "model_seen": seen_models,
        "claude_code": claude_code,
        "claude_code_seen": seen_versions,
        "selection": dict(selection),
        "exit_code": exit_code(rows, release),
        "counts": counts,
        "cost_usd": round(sum(float(item["cost_usd"]) for item in rows), 6),
        "max_cost_usd": max_cost_usd,
        "release_failing": release_failing(rows, release),
        "passed_on_retry": _passed_on_retry(rows),
        "warnings": list(warnings),
        "runs": runs,
    }
    for name, section in (
        ("matrix", matrix.build(rows)),
        ("tokens", tokens.build(rows)),
    ):
        if section is not None:
            rep[name] = section
    return rep


def write(rep: Mapping[str, Any], out_dir: Path) -> Path:
    """Write `report.json` in `out_dir`; return its path."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "report.json"
    partial = json_path.with_name("report.json.tmp")
    partial.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
    os.replace(partial, json_path)
    return json_path


def _dump(data: Mapping[str, Any]) -> str:
    return json.dumps(data, separators=(",", ":"))


def summary_json(rep: Mapping[str, Any], report_path: str) -> str:
    """The value the command prints: compact JSON of at most 4 KB, one line."""
    not_passed = [
        {
            "name": item["name"],
            "path": item["path"],
            "status": item["status"],
            "grader": item["grader"],
            "reason": str(item["reason"])[:SUMMARY_REASON],
            "cost_usd": item["cost_usd"],
            "transcript": item["transcript"],
        }
        for item in rep["runs"]
        if item["status"] != "pass"
    ]
    data: Dict[str, Any] = {
        "exit_code": rep["exit_code"],
        "release": rep["release"],
        "model": rep["model"],
        "claude_code": rep["claude_code"],
        "counts": rep["counts"],
        "cost_usd": rep["cost_usd"],
        "max_cost_usd": rep["max_cost_usd"],
        "report": report_path,
        "not_passed": not_passed[:SUMMARY_ROWS],
    }
    if rep.get("passed_on_retry"):
        data["passed_on_retry"] = rep["passed_on_retry"]
    if len(not_passed) > SUMMARY_ROWS:
        data["not_passed_total"] = len(not_passed)
    text = _dump(data)
    while len(text.encode("utf-8")) + 1 > SUMMARY_LIMIT and data["not_passed"]:
        data["not_passed"] = data["not_passed"][:-1]
        data["not_passed_total"] = len(not_passed)
        text = _dump(data)
    return text + "\n"
