"""The evals job runs no model, so it holds no key, no Claude Code and no sandbox."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import yaml

CI = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "ci.yml"


def _jobs() -> Dict[str, Any]:
    jobs: Dict[str, Any] = yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]
    return jobs


def test_the_evals_job_only_checks_the_committed_results() -> None:
    job = yaml.safe_dump(_jobs()["evals"]).lower()
    for word in ("secrets.", "anthropic", "claude", "bwrap", "apt-get"):
        assert word not in job
    assert "tools/run_evals.py check" in job


def test_the_evals_job_checks_the_head_commit_of_the_pull_request() -> None:
    checkout = _jobs()["evals"]["steps"][0]
    assert checkout["with"]["ref"] == "${{ github.event.pull_request.head.sha }}"
