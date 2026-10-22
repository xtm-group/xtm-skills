"""Helpers for the assessment tests: temp trees and small git repos.

Nothing here touches the network. Git runs with the engineer's own
configuration ignored and fixed author data, so a repo built in `tmp_path`
looks the same on every machine.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Union

Content = Union[str, bytes]


def git_available() -> bool:
    """True when a `git` program is on PATH."""
    return shutil.which("git") is not None


def _env(home: Path) -> Dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": str(home),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    if "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    return env


def run_git(repo: Path, *args: str) -> str:
    """Run `git <args>` in `repo` and return its stdout; fail loudly on an error."""
    done = subprocess.run(
        ["git", *args],
        cwd=repo,
        env=_env(repo),
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


def write_files(root: Path, files: Mapping[str, Content]) -> Path:
    """Write `files` (relative POSIX path to text or bytes) under `root`.

    Text is written as UTF-8 with `\\n` endings whatever the platform.
    """
    root.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        target = root.joinpath(*name.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        data = content.encode("utf-8") if isinstance(content, str) else content
        target.write_bytes(data)
    return root


def init_repo(
    root: Path,
    files: Optional[Mapping[str, Content]] = None,
    *,
    commit: bool = False,
    branch: str = "main",
    remotes: Optional[Mapping[str, str]] = None,
    refs: Optional[List[str]] = None,
) -> Path:
    """Create a git repo at `root`, optionally with files, one commit and refs.

    `remotes` maps a remote name to a URL. `refs` lists full ref names, such as
    `refs/remotes/origin/main`, made to point at the commit with `update-ref`
    (so a commit is made when any are given). Nothing is fetched.
    """
    write_files(root, files or {})
    run_git(root, "init", "-q")
    run_git(root, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    for name, url in (remotes or {}).items():
        run_git(root, "remote", "add", name, url)
    if commit or refs:
        run_git(root, "add", "-A")
        run_git(root, "commit", "-q", "--allow-empty", "-m", "init")
        for ref in refs or []:
            run_git(root, "update-ref", ref, "HEAD")
    return root
