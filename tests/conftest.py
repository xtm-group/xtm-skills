"""Shared pytest setup.

Puts the plugin's script folders on `sys.path` once, so tests import shipped
modules by file name, as the scripts themselves do.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from evals import workspace

PLUGIN = Path(__file__).resolve().parent.parent / "plugin"

for folder in [PLUGIN / "scripts", *sorted((PLUGIN / "skills").glob("*/scripts"))]:
    if folder.is_dir() and str(folder) not in sys.path:
        sys.path.append(str(folder))


@pytest.fixture(autouse=True)
def _no_outer_git(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep `GIT_DIR` and its kin from the caller out of the tests' git calls.

    A pre-commit hook in a linked worktree sets an absolute `GIT_DIR`, which
    would win over `cwd=` and send a test's commits to another repo.
    """
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def _temporary_folder_in_the_run_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep each eval workspace's temporary folder inside its run folder.

    On Linux the harness makes it under `/tmp`, removed only after a case, so
    tests that build workspaces would leave folders behind. The tests of the
    Linux folder turn it back on.
    """
    monkeypatch.setattr(workspace, "IS_LINUX", False)
