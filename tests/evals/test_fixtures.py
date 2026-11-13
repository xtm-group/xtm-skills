"""Tests for the fixture manifest: base fixtures, overlays, times and git remotes."""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
from typing import Any, Dict, List

import pytest
from evals.paths import HarnessError

from evals import fixtures, workspace


def _git(repo: Path, env: Dict[str, str], *args: str) -> str:
    return fixtures.git(repo, env, *args).stdout


def _write(folder: Path, files: Dict[str, str]) -> None:
    for rel, text in files.items():
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    base = tmp_path / "root" / "evals" / "fixtures"
    _write(base / "base", {"a.txt": "base a\n", "keep.txt": "base keep\n"})
    _write(
        base / "child",
        {
            "a.txt": "child a\n",
            "b.txt": "child b\n",
            "_uncommitted/b.txt": "overlay b\n",
            "_uncommitted/new.txt": "overlay new\n",
        },
    )
    (base / "child" / "_fixture.json").write_text(
        json.dumps(
            {
                "base": "base",
                "uncommitted": "_uncommitted",
                "times": {"*": "2026-01-01T00:00:00Z", "b.txt": "2026-01-01T02:00:00Z"},
                "note": ["a child"],
            }
        ),
        encoding="utf-8",
    )
    return tmp_path / "root"


def _build(root: Path, name: str, tmp_path: Path) -> "tuple[Path, Dict[str, str]]":
    repo = tmp_path / "repo"
    env = workspace.git_env(os.environ, tmp_path / "home")
    (tmp_path / "home").mkdir(exist_ok=True)
    workspace.build_repo(root, name, repo, env)
    return repo, env


def _files(repo: Path) -> List[str]:
    return sorted(
        p.relative_to(repo).as_posix()
        for p in repo.rglob("*")
        if p.is_file() and ".git" not in p.relative_to(repo).parts
    )


def test_base_files_come_first_then_the_fixtures_own(
    root: Path, tmp_path: Path
) -> None:
    repo, _ = _build(root, "child", tmp_path)
    assert _files(repo) == ["a.txt", "b.txt", "keep.txt", "new.txt"]
    assert (repo / "a.txt").read_text(encoding="utf-8") == "child a\n"
    assert (repo / "keep.txt").read_text(encoding="utf-8") == "base keep\n"


def test_the_manifest_and_overlay_folder_never_reach_the_repo(
    root: Path, tmp_path: Path
) -> None:
    repo, env = _build(root, "child", tmp_path)
    tracked = _git(repo, env, "ls-files").split()
    assert "_fixture.json" not in tracked and not (repo / "_fixture.json").exists()
    assert not (repo / "_uncommitted").exists()


def test_one_commit_and_the_overlay_is_uncommitted(root: Path, tmp_path: Path) -> None:
    repo, env = _build(root, "child", tmp_path)
    assert _git(repo, env, "rev-list", "--count", "HEAD").strip() == "1"
    status = sorted(_git(repo, env, "status", "--porcelain").splitlines())
    assert status == [" M b.txt", "?? new.txt"]
    assert (repo / "b.txt").read_text(encoding="utf-8") == "overlay b\n"


def test_a_committed_overlay_is_the_last_commit(root: Path, tmp_path: Path) -> None:
    manifest = root / "evals" / "fixtures" / "child" / "_fixture.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    manifest.write_text(json.dumps({**data, "committed": "_committed"}), "utf-8")
    _write(root / "evals" / "fixtures" / "child", {"_committed/a.txt": "second a\n"})
    repo, env = _build(root, "child", tmp_path)
    assert _git(repo, env, "rev-list", "--count", "HEAD").strip() == "2"
    last = _git(repo, env, "log", "-1", "--name-only", "--format=")
    assert last.split() == ["a.txt"]
    assert (repo / "a.txt").read_text(encoding="utf-8") == "second a\n"
    assert not (repo / "_committed").exists()
    # the uncommitted overlay still comes after it
    status = sorted(_git(repo, env, "status", "--porcelain").splitlines())
    assert status == [" M b.txt", "?? new.txt"]


def _stamp(text: str) -> float:
    return (
        datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
        .replace(tzinfo=datetime.timezone.utc)
        .timestamp()
    )


def test_file_times_follow_the_manifest(root: Path, tmp_path: Path) -> None:
    repo, _ = _build(root, "child", tmp_path)
    assert (repo / "b.txt").stat().st_mtime == _stamp("2026-01-01T02:00:00Z")
    assert (repo / "a.txt").stat().st_mtime == _stamp("2026-01-01T00:00:00Z")


def test_files_without_a_manifest_get_the_default_time(
    root: Path, tmp_path: Path
) -> None:
    repo, _ = _build(root, "base", tmp_path)
    assert (repo / "a.txt").stat().st_mtime == _stamp(fixtures.DEFAULT_TIME)


def test_the_index_is_left_fresh(root: Path, tmp_path: Path) -> None:
    repo, env = _build(root, "child", tmp_path)
    before = (repo / ".git" / "index").read_bytes()
    _git(repo, env, "status", "--porcelain")
    assert (repo / ".git" / "index").read_bytes() == before


def _with_git(root: Path, name: str, base: str = "") -> None:
    folder = root / "evals" / "fixtures" / name
    _write(folder, {"x.txt": "x\n"})
    manifest: Dict[str, Any] = {
        "note": ["with git"],
        "git": {
            "remotes": {"origin": "https://github.com/eval-org/app.git"},
            "remote_head": {"origin": "main"},
            "remote_branches": {"origin": ["main", "release"]},
        },
    }
    if base:
        manifest["base"] = base
    (folder / "_fixture.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_the_git_key_adds_remotes_refs_and_the_remote_head(
    root: Path, tmp_path: Path
) -> None:
    _with_git(root, "remote")
    repo, env = _build(root, "remote", tmp_path)
    assert _git(repo, env, "remote", "-v").split()[:2] == [
        "origin",
        "https://github.com/eval-org/app.git",
    ]
    refs = _git(repo, env, "for-each-ref", "--format=%(refname)").split()
    assert "refs/remotes/origin/main" in refs and "refs/remotes/origin/release" in refs
    head = _git(repo, env, "symbolic-ref", "refs/remotes/origin/HEAD").strip()
    assert head == "refs/remotes/origin/main"
    assert _git(repo, env, "rev-list", "--count", "--all").strip() == "1"
    assert _git(repo, env, "status", "--porcelain") == ""


def test_the_git_key_with_an_overlay_keeps_the_status(
    root: Path, tmp_path: Path
) -> None:
    manifest = root / "evals" / "fixtures" / "child" / "_fixture.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["git"] = {"remotes": {"origin": "https://github.com/eval-org/app.git"}}
    manifest.write_text(json.dumps(data), encoding="utf-8")
    repo, env = _build(root, "child", tmp_path)
    status = sorted(_git(repo, env, "status", "--porcelain").splitlines())
    assert status == [" M b.txt", "?? new.txt"]


def test_the_git_key_is_not_taken_from_the_base(root: Path, tmp_path: Path) -> None:
    _with_git(root, "remote")
    folder = root / "evals" / "fixtures" / "on-remote"
    _write(folder, {"y.txt": "y\n"})
    (folder / "_fixture.json").write_text(
        json.dumps({"base": "remote", "note": ["n"]}), encoding="utf-8"
    )
    repo, env = _build(root, "on-remote", tmp_path)
    assert _git(repo, env, "remote") == ""


def test_a_fixture_without_the_key_gets_no_remote(root: Path, tmp_path: Path) -> None:
    repo, env = _build(root, "child", tmp_path)
    assert _git(repo, env, "remote") == ""


def _grandchild(root: Path, extra: Dict[str, Any]) -> None:
    folder = root / "evals" / "fixtures" / "grandchild"
    _write(folder, {"c.txt": "grandchild c\n", "_own/new.txt": "own new\n"})
    (folder / "_fixture.json").write_text(
        json.dumps({"base": "child", "note": ["on child"], **extra}), encoding="utf-8"
    )


def test_a_base_overlay_and_times_are_applied_before_the_fixtures_own(
    root: Path, tmp_path: Path
) -> None:
    _grandchild(
        root, {"uncommitted": "_own", "times": {"c.txt": "2026-01-01T03:00:00Z"}}
    )
    repo, env = _build(root, "grandchild", tmp_path)
    assert (repo / "b.txt").read_text(encoding="utf-8") == "overlay b\n"
    assert (repo / "new.txt").read_text(encoding="utf-8") == "own new\n"
    assert not (repo / "_own").exists()
    assert (repo / "b.txt").stat().st_mtime == _stamp("2026-01-01T02:00:00Z")
    assert (repo / "c.txt").stat().st_mtime == _stamp("2026-01-01T03:00:00Z")
    status = sorted(_git(repo, env, "status", "--porcelain").splitlines())
    assert status == [" M b.txt", "?? new.txt"]


def test_a_bad_time_is_a_fixture_error(root: Path, tmp_path: Path) -> None:
    _grandchild(root, {"times": {"*": "yesterday"}})
    with pytest.raises(HarnessError, match="grandchild"):
        _build(root, "grandchild", tmp_path)


def test_a_fixture_that_is_its_own_base_is_a_fixture_error(
    root: Path, tmp_path: Path
) -> None:
    (root / "evals" / "fixtures" / "base" / "_fixture.json").write_text(
        json.dumps({"base": "child"}), encoding="utf-8"
    )
    with pytest.raises(HarnessError, match="child is its own base"):
        _build(root, "child", tmp_path)


@pytest.mark.skipif(
    os.name == "nt",
    reason="Windows looks git up on the parent's PATH, not the env's",
)
def test_a_missing_git_is_a_fixture_error(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, env = _build(root, "child", tmp_path)
    with pytest.raises(HarnessError, match="git"):
        fixtures.git(repo, {**env, "PATH": str(tmp_path / "nowhere")}, "status")
