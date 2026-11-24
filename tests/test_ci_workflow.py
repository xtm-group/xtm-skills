"""CI workflow rules: the evals job runs no model, and every action in every workflow is pinned to a commit."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict

import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
CI = WORKFLOWS / "ci.yml"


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


def test_every_action_is_pinned_to_a_commit() -> None:
    uses = [
        s["uses"]
        for path in sorted(WORKFLOWS.glob("*.yml"))
        for job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].values()
        for s in job.get("steps", [])
        if "uses" in s
    ]
    assert uses
    for ref in uses:
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref), ref
