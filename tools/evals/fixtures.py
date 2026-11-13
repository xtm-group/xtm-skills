"""Fixture manifests: base fixtures, overlays, file times, git remotes.

A fixture folder may hold `_fixture.json`:
`{"base": "shop-linked", "committed": "_committed", "uncommitted": "_uncommitted",
"times": {"*": "...",
"<path>": "..."}, "note": [...], "facts": [...], "git": {"remotes": {...},
"remote_head": {...}, "remote_branches": {...}}, "native_strings": [{"key": "...",
"text": "..."}]}`. Every key is optional.
`workspace.prepare` calls `copy_tree` before its first commit and
`after_commit` after it. The `committed` overlays go in a second commit, so the
last commit holds only them, after the `git` key: its remote branches point at
the first commit. The `uncommitted` overlays stay uncommitted. A base's
files, overlays and times come first and the
fixture's own after them; the `git` and `native_strings` keys are the fixture's
own only. Neither the manifest nor an overlay folder ever reaches the repo. `git` runs one git
command for the whole harness. Dev tooling; never shipped.
"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from evals.paths import HarnessError

__all__ = [
    "DEFAULT_TIME",
    "after_commit",
    "commit",
    "copy_tree",
    "files",
    "git",
    "manifest",
    "native_strings",
]

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = "_fixture.json"
DEFAULT_TIME = "2026-01-01T00:00:00Z"
OVERLAYS = ("committed", "uncommitted")


def _folder(name: str, root: Path) -> Path:
    folder = root / "evals" / "fixtures" / name
    if not folder.is_dir():
        raise HarnessError(f"fixture {name} does not exist: {folder}")
    return folder


def manifest(name: str, root: Optional[Path] = None) -> Dict[str, Any]:
    """The fixture's own manifest, or `{}` when it has none."""
    path = _folder(name, root or ROOT) / MANIFEST
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as err:
        raise HarnessError(f"fixture {name}: {MANIFEST} is not JSON: {err}") from err
    if not isinstance(data, dict):
        raise HarnessError(f"fixture {name}: {MANIFEST} must hold an object")
    return data


def native_strings(name: str, root: Optional[Path] = None) -> List[Dict[str, str]]:
    """The fixture's own `native_strings`: the `{key, text}` strings its code marks."""
    value = manifest(name, root).get("native_strings", [])
    if (
        not isinstance(value, list)
        or not all(
            isinstance(item, dict)
            and set(item) == {"key", "text"}
            and isinstance(item["key"], str)
            and isinstance(item["text"], str)
            for item in value
        )
        or len({item["key"] for item in value}) != len(value)
    ):
        raise HarnessError(
            f"fixture {name}: native_strings must be a list of {{key, text}} strings with unique keys"
        )
    return [{"key": item["key"], "text": item["text"]} for item in value]


def _chain(name: str, root: Path) -> List[Tuple[str, Dict[str, Any]]]:
    """The fixture and its bases with their manifests, the deepest base first."""
    chain: List[Tuple[str, Dict[str, Any]]] = []
    current: Optional[str] = name
    while current:
        if any(seen == current for seen, _ in chain):
            raise HarnessError(f"fixture {current} is its own base")
        data = manifest(current, root)
        chain.append((current, data))
        current = str(data["base"]) if data.get("base") else None
    return chain[::-1]


def copy_tree(name: str, dest: Path, root: Optional[Path] = None) -> None:
    """Copy the base fixture's files, then this fixture's own."""
    root = root or ROOT
    for current, data in _chain(name, root):
        folder = _folder(current, root)
        skip = {MANIFEST, ".git"}
        skip.update(str(data[k]) for k in OVERLAYS if data.get(k))
        try:
            shutil.copytree(
                folder,
                dest,
                dirs_exist_ok=True,
                ignore=lambda where, names, top=folder, skip=skip: (
                    [n for n in names if n in skip]
                    if Path(where) == top
                    else [n for n in names if n == ".git"]
                ),
            )
        except (OSError, shutil.Error) as err:
            raise HarnessError(f"could not copy fixture {current}: {err}") from err


def git(
    repo: Path, env: Mapping[str, str], *args: str, check: bool = True
) -> "subprocess.CompletedProcess[str]":
    """Run one git command; a failure, or no git at all, is a `HarnessError`."""
    try:
        done = subprocess.run(
            ["git", *args], cwd=repo, env=dict(env), capture_output=True, text=True
        )
    except OSError as err:
        raise HarnessError(f"git {args[0]} could not run: {err}") from err
    if check and done.returncode != 0:
        raise HarnessError(f"git {args[0]} failed: {done.stderr.strip()}")
    return done


def commit(repo: Path, env: Mapping[str, str], message: str) -> None:
    """Commit everything in the repo, even nothing, unsigned and with no hooks."""
    git(repo, env, "add", "-A")
    git(repo, env, "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty",
        "--no-verify", "-m", message)  # fmt: skip


def _apply_git(repo: Path, spec: Mapping[str, Any], env: Mapping[str, str]) -> None:
    for remote, url in (spec.get("remotes") or {}).items():
        git(repo, env, "remote", "add", str(remote), str(url))
    for remote, branches in (spec.get("remote_branches") or {}).items():
        for branch in branches:
            git(repo, env, "update-ref", f"refs/remotes/{remote}/{branch}", "HEAD")
    for remote, head in (spec.get("remote_head") or {}).items():
        git(
            repo,
            env,
            "symbolic-ref",
            f"refs/remotes/{remote}/HEAD",
            f"refs/remotes/{remote}/{head}",
        )


def _stamp(text: str) -> float:
    try:
        moment = datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as err:
        raise HarnessError(f"time {text!r} is not YYYY-MM-DDTHH:MM:SSZ") from err
    return moment.replace(tzinfo=datetime.timezone.utc).timestamp()


def files(repo: Path) -> List[str]:
    """The repo's files as relative POSIX paths, `.git` left out."""
    return [
        path.relative_to(repo).as_posix()
        for path in repo.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(repo).parts
    ]


def _set_times(repo: Path, times: Mapping[str, str]) -> None:
    default = _stamp(str(times.get("*", DEFAULT_TIME)))
    for rel in files(repo):
        stamp = _stamp(str(times[rel])) if rel in times else default
        os.utime(repo / rel, (stamp, stamp))


def after_commit(
    name: str, dest: Path, env: Mapping[str, str], root: Optional[Path] = None
) -> None:
    """Apply the git key, the overlays and the file times; refresh the index."""
    root = root or ROOT
    chain = _chain(name, root)
    own = chain[-1][1]
    try:
        if own.get("git"):
            _apply_git(dest, own["git"], env)
        if _copy_overlays(chain, "committed", dest, root):
            commit(dest, env, "Fixture change")
        _copy_overlays(chain, "uncommitted", dest, root)
        times: Dict[str, str] = {}
        for _, data in chain:
            times.update(data.get("times") or {})
        _set_times(dest, times)
        git(dest, env, "update-index", "-q", "--refresh")
    except (HarnessError, OSError, shutil.Error) as err:
        raise HarnessError(f"fixture {name}: {err}") from err


def _copy_overlays(
    chain: List[Tuple[str, Dict[str, Any]]], key: str, dest: Path, root: Path
) -> bool:
    """Copy the chain's `key` overlays into `dest`; whether there was one."""
    copied = False
    for current, data in chain:
        if data.get(key):
            overlay = _folder(current, root) / str(data[key])
            if not overlay.is_dir():
                raise HarnessError(f"overlay {overlay.name} does not exist")
            shutil.copytree(overlay, dest, dirs_exist_ok=True)
            copied = True
    return copied
