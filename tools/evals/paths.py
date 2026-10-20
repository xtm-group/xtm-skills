"""Path hook: what a run's path adds to its workspace.

A path is how the run reaches Transifex: `-` is the plain single run. The
other paths (`cli`, `mcp`) are not implemented yet, so they are errors here.
The module also holds `HarnessError` and the `IS_WINDOWS` flag. Dev tooling;
never shipped.

`prepare_path(path, workspace, case)` returns `{"bin": [...], "secrets": [...]}`:
directories to put at the front of the run's `PATH`, and extra secrets to
plant, in the shape of a case's `secrets` entries.
"""

from __future__ import annotations

import sys
from typing import Any, Dict, Mapping

# Eval sessions need the Bash sandbox, so they run only where this is False. The
# process-group kill in `process.py` keeps a literal `sys.platform` check,
# because mypy narrows platform-specific `os` calls only on that form.
IS_WINDOWS = sys.platform == "win32"


class HarnessError(Exception):
    """The harness itself failed, not the plugin under test: reported as `error`."""


def prepare_path(
    path: str, workspace: Mapping[str, Any], case: Mapping[str, Any]
) -> Dict[str, Any]:
    if path == "-":
        return {"bin": [], "secrets": []}
    if path in ("cli", "mcp"):
        raise HarnessError(f"path {path!r} is not implemented yet")
    raise HarnessError(f"unknown path {path!r}")
