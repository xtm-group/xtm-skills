"""PreToolUse hook of an eval run: refuse file tools outside the run's folders.

The Bash sandbox does not cover the Write, Edit, MultiEdit and NotebookEdit
tools, and `bypassPermissions` skips the permission rules, so the run's
settings route those tools through this hook. It reads the hook payload from
stdin, and exits 2 (the call is refused, stderr goes to the agent) when the
target is outside the folders given as arguments. Standard library only.
Dev tooling; never shipped.
"""

from __future__ import annotations

import json
import os
import sys
from typing import List, Optional, Sequence

__all__ = ["main"]

PATH_KEYS = ("file_path", "notebook_path")


def _inside(path: str, folder: str) -> bool:
    folder = os.path.realpath(folder)
    return os.path.commonpath([path, folder]) == folder


def main(argv: Optional[Sequence[str]] = None) -> int:
    allowed: List[str] = list(sys.argv[1:] if argv is None else argv)
    try:
        payload = json.load(sys.stdin)
        arguments = payload.get("tool_input") or {}
        cwd = str(payload.get("cwd") or os.getcwd())
    except (ValueError, AttributeError):
        sys.stderr.write("eval guard: unreadable hook payload\n")
        return 2
    for key in PATH_KEYS:
        target = arguments.get(key)
        if not target:
            continue
        path = os.path.realpath(os.path.join(cwd, os.path.expanduser(str(target))))
        if not any(_inside(path, folder) for folder in allowed):
            sys.stderr.write(f"eval guard: {target} is outside the run's folders\n")
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
