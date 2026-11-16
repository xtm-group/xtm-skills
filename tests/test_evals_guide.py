"""The evals guide and the repo skill: their commands exist and the skill is well formed."""

from __future__ import annotations

import shlex
import shutil
import subprocess
from pathlib import Path
from typing import List

import pytest
import run_evals
from checks.frontmatter import find_h2_headings, split_frontmatter

REPO = Path(__file__).resolve().parent.parent
GUIDE = REPO / "evals" / "README.md"
SKILL = REPO / ".claude" / "skills" / "run-evals" / "SKILL.md"
RUN = "uv run python tools/run_evals.py "


def _make_commands() -> List[List[str]]:
    """The words of each fenced `make` line of the guide and the skill, comments cut."""
    found: List[List[str]] = []
    for path in (GUIDE, SKILL):
        fenced = False
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("```"):
                fenced = not fenced
            elif fenced and line.strip().startswith("make "):
                found.append(shlex.split(line, comments=True))
    return found


def test_the_guide_starts_with_the_one_time_setup() -> None:
    _, body, _ = split_frontmatter(GUIDE.read_text(encoding="utf-8"))
    assert find_h2_headings(body)[0].text == "Set up once"


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
def test_every_make_command_is_a_target_and_its_run_evals_arguments_parse() -> None:
    commands = _make_commands()
    assert {c[1] for c in commands} >= {
        "evals",
        "evals-rerun-failed",
        "evals-check",
        "evals-skip-run",
        "evals-setup",
    }
    for words in commands:
        dry = subprocess.run(
            ["make", "-n", *words[1:]],
            cwd=REPO,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        for line in dry.splitlines():
            if RUN in line:
                run_evals._parser().parse_args(shlex.split(line.split(RUN)[1]))


def _dry_run(words: List[str]) -> str:
    return subprocess.run(
        ["make", "-n", *words], cwd=REPO, check=True, capture_output=True, text=True
    ).stdout


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
def test_every_variable_a_make_command_sets_changes_what_it_runs() -> None:
    for words in _make_commands():
        for word in words[2:]:
            if "=" in word:
                without = [w for w in words[1:] if w != word]
                assert _dry_run(words[1:]) != _dry_run(without), words


def test_the_skill_is_short_and_points_to_the_guide() -> None:
    meta, body, _ = split_frontmatter(SKILL.read_text(encoding="utf-8"))
    assert meta["name"] == SKILL.parent.name == "run-evals"
    assert 0 < len(meta["description"]) <= 1024
    assert len(body.splitlines()) <= 500
    assert "evals/README.md" in body
