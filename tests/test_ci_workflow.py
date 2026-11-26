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


# The manifest names Dependabot reads, by ecosystem; a fixture with any of them must be grouped.
FIXTURE_ECOSYSTEMS = {
    "package.json": "npm",
    "requirements.txt": "pip",
    "pyproject.toml": "pip",
    "Gemfile": "bundler",
    "composer.json": "composer",
    "go.mod": "gomod",
    "pom.xml": "maven",
    "Cargo.toml": "cargo",
    "pubspec.yaml": "pub",
}


def test_dependabot_groups_the_security_fixes_of_every_eval_fixture() -> None:
    root = WORKFLOWS.parent.parent
    dependabot = root / ".github" / "dependabot.yml"
    grouped = {
        u["package-ecosystem"]
        for u in yaml.safe_load(dependabot.read_text(encoding="utf-8"))["updates"]
        if u.get("directories") == ["/evals/fixtures/*"]
        and u.get("open-pull-requests-limit") == 0
        and any(
            g.get("applies-to") == "security-updates"
            for g in u.get("groups", {}).values()
        )
    }
    for manifest in (root / "evals" / "fixtures").glob("*/*"):
        ecosystem = FIXTURE_ECOSYSTEMS.get(manifest.name)
        assert ecosystem is None or ecosystem in grouped, (
            f"Dependabot has no grouped security entry for {manifest}"
        )
