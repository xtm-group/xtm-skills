"""What every grader shares: the run's files, the result shape and record readers.

A grader is `check(record, spec, run)`; it returns `{"type", "ok", "reason"}`.
`record` is the run record, `spec` the grader's entry in the case and `run` a
`Run` that says where the run's other files are. Dev tooling; never shipped.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

__all__ = [
    "Run",
    "GraderResult",
    "fail",
    "load_jsonl",
    "ok",
    "same_json",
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
    `secrets` grader is its only reader. `claude` and `env` are the command and
    environment the session ran with, so the `model` grader calls the same
    Claude Code with the same login.
    """

    run_dir: Path
    records: Path
    repo: Optional[Path] = None
    expected: Optional[Path] = None
    secrets: Mapping[str, str] = field(default_factory=dict)
    claude: Sequence[str] = ()
    env: Mapping[str, str] = field(default_factory=dict)


def ok(kind: str, reason: str = "") -> GraderResult:
    return {"type": kind, "ok": True, "reason": reason}


def fail(kind: str, reason: str) -> GraderResult:
    return {"type": kind, "ok": False, "reason": reason}


def same_json(wanted: Any, actual: Any) -> bool:
    """Equality that keeps JSON types apart: `true` is not `1`, `1` is not `1.0`."""
    if type(wanted) is not type(actual):
        return False
    if isinstance(wanted, list):
        return len(wanted) == len(actual) and all(
            same_json(w, a) for w, a in zip(wanted, actual)
        )
    if isinstance(wanted, dict):
        return wanted.keys() == actual.keys() and all(
            same_json(value, actual[key]) for key, value in wanted.items()
        )
    return bool(wanted == actual)


def contains(value: Any, item: Any) -> bool:
    """Whether `item` is a substring of a string, a member of a list or a key of an object."""
    if isinstance(value, (str, dict)):
        return isinstance(item, str) and item in value
    return isinstance(value, list) and item in value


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
    """Every tool call of the run, in order, as `{"turn", "name", "input", "refused"}`.

    `refused` is true for a call Claude Code refused before running it.
    """
    uses: List[Dict[str, Any]] = []
    for position, turn in enumerate(record.get("turns") or []):
        index = turn.get("index", position)
        for use in turn.get("tool_uses") or []:
            uses.append(
                {
                    "turn": index,
                    "name": str(use.get("name", "")),
                    "input": use.get("input") or {},
                    "refused": use.get("refused") is True,
                }
            )
    return uses


def turn_text(turn: Mapping[str, Any]) -> str:
    """The text a turn showed the developer."""
    return "\n".join(str(text) for text in turn.get("shown") or [])
