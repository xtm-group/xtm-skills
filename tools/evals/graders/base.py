"""What every grader shares: the run's files, the result shape and record readers.

A grader is `check(record, spec, run)`; it returns `{"type", "ok", "reason"}`.
`record` is the run record, `spec` the grader's entry in the case and `run` a
`Run` that says where the run's other files are. Dev tooling; never shipped.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

__all__ = [
    "Run",
    "GraderResult",
    "fail",
    "load_jsonl",
    "ok",
    "tool_uses",
    "turn_text",
]

GraderResult = Dict[str, Any]


@dataclass
class Run:
    """Where a run's files are.

    `run_dir` holds `state.json` and the transcript, `records` the call logs
    (`stub-calls.jsonl`, `cli.jsonl`); `repo` is the fixture copy after the run
    and `expected` the case's `expected/` folder, both only needed by `files`.
    `secrets` maps each secret's name to its value, in memory only; the
    `secrets` grader is its only reader.
    """

    run_dir: Path
    records: Path
    repo: Optional[Path] = None
    expected: Optional[Path] = None
    secrets: Mapping[str, str] = field(default_factory=dict)


def ok(kind: str, reason: str = "") -> GraderResult:
    return {"type": kind, "ok": True, "reason": reason}


def fail(kind: str, reason: str) -> GraderResult:
    return {"type": kind, "ok": False, "reason": reason}


def load_jsonl(path: Path) -> List[Dict[str, Any]]:
    """The rows of a JSON-lines file; a missing file or a bad line is skipped."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    rows: List[Dict[str, Any]] = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def tool_uses(record: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Every tool call of the run, in order, as `{"turn", "name", "input"}`."""
    uses: List[Dict[str, Any]] = []
    for position, turn in enumerate(record.get("turns") or []):
        index = turn.get("index", position)
        for use in turn.get("tool_uses") or []:
            uses.append(
                {
                    "turn": index,
                    "name": str(use.get("name", "")),
                    "input": use.get("input") or {},
                }
            )
    return uses


def turn_text(turn: Mapping[str, Any]) -> str:
    """The text a turn showed the developer."""
    return "\n".join(str(text) for text in turn.get("shown") or [])
