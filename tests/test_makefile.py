"""The eval targets of the Makefile: what they run, and the `.env` setup."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import List

import pytest

REPO = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(shutil.which("make") is None, reason="needs make")


@pytest.fixture
def work(tmp_path: Path) -> Path:
    for name in ("Makefile", ".env.example"):
        shutil.copy(REPO / name, tmp_path / name)
    return tmp_path


def _make(work: Path, *args: str) -> str:
    done = subprocess.run(
        ["make", *args], cwd=work, capture_output=True, text=True, check=True
    )
    return done.stdout


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["evals"], ["run_evals.py"]),
        (["evals", "CASE=a"], ["run_evals.py --case a"]),
        (["evals", "CASE=a b"], ["--case a --case b"]),
        (["evals", "SKILL=sync"], ["--skill sync"]),
        (["evals-rerun-failed"], ["run_evals.py --rerun-failed"]),
        (["evals-check"], ["run_evals.py check"]),
        (["evals-check", "BASE=main"], ["run_evals.py check --base main"]),
    ],
)
def test_the_targets_run_the_command_with_the_selection(
    work: Path, args: List[str], expected: List[str]
) -> None:
    out = _make(work, "-n", *args)
    for text in expected:
        assert text in out


def test_every_target_that_checks_what_is_due_passes_the_base(work: Path) -> None:
    for target in ("evals", "evals-check"):
        assert "--base main" in _make(work, "-n", target, "BASE=main"), target


@pytest.mark.skipif(os.name != "posix", reason="a shell script stands in for uv")
def test_only_the_targets_that_start_a_session_get_the_login(work: Path) -> None:
    (work / ".env").write_text("CLAUDE_CODE_OAUTH_TOKEN=abc\n")
    fake = work / "bin" / "uv"
    fake.parent.mkdir()
    fake.write_text('#!/bin/sh\necho "login=[$CLAUDE_CODE_OAUTH_TOKEN]"\n')
    fake.chmod(0o755)
    env = {"PATH": f"{fake.parent}{os.pathsep}{os.environ['PATH']}"}
    for target, login in [
        ("evals", "abc"),
        ("evals-rerun-failed", "abc"),
        ("evals-check", ""),
    ]:
        done = subprocess.run(
            ["make", target], cwd=work, env=env, capture_output=True, text=True
        )
        assert f"login=[{login}]" in done.stdout, target


def test_setup_copies_the_example_once_and_says_what_to_fill_in(work: Path) -> None:
    out = _make(work, "evals-setup")
    assert (work / ".env").read_text() == (work / ".env.example").read_text()
    assert "claude setup-token" in out
    (work / ".env").write_text("CLAUDE_CODE_OAUTH_TOKEN=abc\n")
    out = _make(work, "evals-setup")
    assert (work / ".env").read_text() == "CLAUDE_CODE_OAUTH_TOKEN=abc\n"
    assert "claude setup-token" not in out and "abc" not in out


@pytest.mark.parametrize(
    ("env", "says"),
    [
        ("ANTHROPIC_API_KEY=k\n", "API key"),
        ("CLAUDE_CODE_OAUTH_TOKEN=t\n", "Claude account"),
        ("ANTHROPIC_API_KEY=k\nCLAUDE_CODE_OAUTH_TOKEN=t\n", "API key is used"),
    ],
)
def test_setup_names_what_the_runs_will_bill(work: Path, env: str, says: str) -> None:
    (work / ".env").write_text(env)
    assert says in _make(work, "evals-setup")


def test_the_example_holds_both_names_and_no_value() -> None:
    lines = (REPO / ".env.example").read_text().splitlines()
    assert "ANTHROPIC_API_KEY=" in lines and "CLAUDE_CODE_OAUTH_TOKEN=" in lines
    assert "claude setup-token" in "\n".join(lines)


def test_the_example_is_not_ignored_and_the_real_file_is() -> None:
    def ignored(name: str) -> bool:
        return (
            subprocess.run(
                ["git", "check-ignore", "-q", name], cwd=REPO, check=False
            ).returncode
            == 0
        )

    assert not ignored(".env.example") and ignored(".env")
