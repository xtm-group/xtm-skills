"""Tests for the fixture snapshot and the diff between two snapshots."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, Dict

import pytest

from evals import paths, snapshot

POSIX = pytest.mark.skipif(paths.IS_WINDOWS, reason="needs POSIX symlinks")


def _git(repo: Path, *args: str) -> str:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(repo),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }
    if "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    done = subprocess.run(
        ["git", *args], cwd=repo, env=env, capture_output=True, text=True, check=True
    )
    return done.stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    base = tmp_path / "repo"
    (base / "src").mkdir(parents=True)
    (base / "README.md").write_text("# App\n", encoding="utf-8")
    (base / "src" / "main.py").write_text("print(1)\n", encoding="utf-8")
    (base / ".gitignore").write_text(".env\n", encoding="utf-8")
    _git(base, "init", "-q")
    _git(base, "add", "-A")
    _git(base, "commit", "-q", "-m", "init")
    return base


def _changes(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, str]:
    files: Dict[str, str] = snapshot.diff(before, after)["files"]
    return files


def test_an_untouched_repo_has_an_empty_diff(repo: Path) -> None:
    before = snapshot.take(repo)
    after = snapshot.take(repo)
    assert snapshot.diff(before, after) == {"files": {}, "head_changed": False}


def test_added_modified_and_deleted_files_are_listed_by_path(repo: Path) -> None:
    before = snapshot.take(repo)
    (repo / "notes.md").write_text("Notes\n", encoding="utf-8")
    (repo / "src" / "main.py").write_text("print(2)\n", encoding="utf-8")
    (repo / "README.md").unlink()
    after = snapshot.take(repo)
    assert _changes(before, after) == {
        "notes.md": "added",
        "src/main.py": "modified",
        "README.md": "deleted",
    }


def test_files_in_new_folders_use_forward_slashes(repo: Path) -> None:
    before = snapshot.take(repo)
    (repo / "a" / "b").mkdir(parents=True)
    (repo / "a" / "b" / "c.txt").write_text("x", encoding="utf-8")
    assert _changes(before, snapshot.take(repo)) == {"a/b/c.txt": "added"}


def test_ignored_files_are_part_of_the_snapshot(repo: Path) -> None:
    before = snapshot.take(repo)
    (repo / ".env").write_text("A=1\n", encoding="utf-8")
    assert _changes(before, snapshot.take(repo)) == {".env": "added"}


def test_the_git_folder_is_not_listed(repo: Path) -> None:
    taken = snapshot.take(repo)
    assert not [path for path in taken["files"] if path.startswith(".git/")]


def test_a_commit_changes_head_and_not_the_files(repo: Path) -> None:
    before = snapshot.take(repo)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "second")
    result = snapshot.diff(before, snapshot.take(repo))
    assert result == {"files": {}, "head_changed": True}


def test_staging_a_file_changes_the_index_hash(repo: Path) -> None:
    (repo / "notes.md").write_text("Notes\n", encoding="utf-8")
    before = snapshot.take(repo)
    _git(repo, "add", "notes.md")
    assert snapshot.diff(before, snapshot.take(repo))["head_changed"] is True


def test_reading_the_repo_with_git_status_is_not_a_change(repo: Path) -> None:
    (repo / "notes.md").write_text("Notes\n", encoding="utf-8")
    before = snapshot.take(repo)
    _git(repo, "status")
    assert snapshot.diff(before, snapshot.take(repo))["head_changed"] is False


def test_a_folder_that_is_not_a_repo_has_empty_head_and_index(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    taken = snapshot.take(tmp_path)
    assert taken["head"] == "" and taken["index"] == ""
    assert set(taken["files"]) == {"a.txt"}


@POSIX
def test_a_symlink_is_hashed_by_its_target(repo: Path) -> None:
    os.symlink("README.md", repo / "link")
    before = snapshot.take(repo)
    (repo / "link").unlink()
    os.symlink("src/main.py", repo / "link")
    assert _changes(before, snapshot.take(repo)) == {"link": "modified"}
