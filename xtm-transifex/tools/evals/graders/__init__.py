"""Deterministic graders of the eval harness.

`grade(record, spec, run)` applies the grader named by `spec["type"]` and
returns `{"type", "ok", "reason"}` (`reason` names the file, tool, query,
pattern, skill or text behind a failure). Dev tooling; never shipped.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Mapping

from evals.graders import (
    approval,
    fake_tx,
    file_content,
    files,
    log,
    model,
    plugins,
    secrets,
    shell_reads,
    skills,
    stub_calls,
    stub_state,
    text,
    wording,
)
from evals.graders.base import GraderResult, Run, fail

__all__ = ["GRADERS", "GraderResult", "Run", "grade"]

Check = Callable[[Mapping[str, Any], Mapping[str, Any], Run], GraderResult]

GRADERS: Dict[str, Check] = {
    "files": files.check,
    "file_content": file_content.check,
    "stub_calls": stub_calls.check,
    "stub_state": stub_state.check,
    "log": log.check,
    "commands": log.check_commands,
    "skills": skills.check,
    "text": text.check,
    "model": model.check,
    "wording": wording.check,
    "plugins": plugins.check,
    "unstubbed": plugins.check_unstubbed,
    "plugin-tree": plugins.check_plugin_tree,
    "claude-unsupported": log.check_claude_unsupported,
    "approval": approval.check,
    "secrets": secrets.check,
    "fake_tx": fake_tx.check,
    "tx-unsupported": fake_tx.check_unsupported,
    "fake_native": log.check_fake_native,
    "native-unsupported": log.check_native_unsupported,
    "shell-reads": shell_reads.check,
}


def grade(record: Mapping[str, Any], spec: Mapping[str, Any], run: Run) -> GraderResult:
    kind = str(spec.get("type", ""))
    check = GRADERS.get(kind)
    if check is None:
        return fail(kind, f"unknown grader type {kind!r}")
    return check(record, spec, run)
