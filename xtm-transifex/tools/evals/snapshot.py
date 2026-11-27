"""Fixture snapshot and the diff between two snapshots.

`take(repo)` returns `{"files": {path: sha256}, "head": ..., "index": ...}`:

- `files` holds every file of the working tree, ignored ones included, except
  the `.git` folder; paths use `/`, and a symlink is hashed by its target;
- `head` is the commit `HEAD` points to;
- `index` is a hash of the staged content (modes, blob ids and stages), not of
  the index file, so a plain `git status` refreshing it is no change.

`head` and `index` are empty when the folder is not a git repo.
`diff(before, after)` returns `{"files": {path: "added"|"modified"|"deleted"},
"head_changed": bool}`. Dev tooling; never shipped.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

__all__ = ["diff", "hash_file", "take"]

GIT_FOLDER = ".git"


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        if path.is_symlink():
            digest.update(
                b"link:" + os.readlink(path).encode("utf-8", "surrogateescape")
            )
        else:
            with open(path, "rb") as handle:
                for block in iter(lambda: handle.read(1 << 16), b""):
                    digest.update(block)
    except OSError:
        digest.update(b"unreadable")
    return digest.hexdigest()


def _files(repo: Path) -> Dict[str, str]:
    found: Dict[str, str] = {}
    for folder, dirs, names in os.walk(repo):
        if Path(folder) == repo and GIT_FOLDER in dirs:
            dirs.remove(GIT_FOLDER)
        dirs.sort()
        for name in sorted(names):
            path = Path(folder) / name
            found[path.relative_to(repo).as_posix()] = hash_file(path)
        for name in dirs:
            path = Path(folder) / name
            if path.is_symlink():
                found[path.relative_to(repo).as_posix()] = hash_file(path)
    return found


def _git(repo: Path, args: List[str], env: Mapping[str, str]) -> Optional[bytes]:
    try:
        done = subprocess.run(
            ["git", *args], cwd=repo, env=dict(env), capture_output=True, check=False
        )
    except OSError:
        return None
    return done.stdout if done.returncode == 0 else None


def take(repo: Path, env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Snapshot `repo`; `env` is the environment git runs in (default: this one)."""
    repo = Path(repo)
    run_env = dict(os.environ) if env is None else dict(env)
    run_env.setdefault("GIT_OPTIONAL_LOCKS", "0")
    head = _git(repo, ["rev-parse", "--verify", "-q", "HEAD"], run_env)
    staged = _git(repo, ["ls-files", "--stage", "-z"], run_env)
    return {
        "files": _files(repo),
        "head": head.decode("utf-8", "replace").strip() if head else "",
        "index": hashlib.sha256(staged).hexdigest() if staged is not None else "",
    }


def diff(before: Mapping[str, Any], after: Mapping[str, Any]) -> Dict[str, Any]:
    """What changed between two snapshots, by path."""
    old: Mapping[str, str] = before["files"]
    new: Mapping[str, str] = after["files"]
    changes: Dict[str, str] = {}
    for path in new:
        if path not in old:
            changes[path] = "added"
        elif new[path] != old[path]:
            changes[path] = "modified"
    for path in old:
        if path not in new:
            changes[path] = "deleted"
    head_changed = before["head"] != after["head"] or before["index"] != after["index"]
    return {"files": changes, "head_changed": head_changed}
