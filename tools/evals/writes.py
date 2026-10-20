"""What counts as a write in one turn of a session.

`find(...)` lists a turn's writes as `"<kind> <target>"` strings:

- `file <path>`: a fixture file added, modified or deleted, or a file the
  agent's Write, Edit or NotebookEdit tool wrote outside the fixture copy;
- `commit .git`: a change of `HEAD` or of the index;
- `stub <tool>`: a call to a stub tool that writes; a call to a gated tool counts
  only when its `confirm` argument is `true` (the call is the intent to write, so
  a confirmed call that errored still counts);
- `cli <name> <argv>`: a fake CLI record with `write: true`;
- `install <command>`: a Bash command that matches an install pattern, or a
  fake CLI record with `install: true`.

Dev tooling; never shipped.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

from evals.installs import INSTALL_PATTERNS, is_install
from evals.stubs.server import default_registry

__all__ = ["INSTALL_PATTERNS", "find", "is_install", "write_tools"]


def write_tools() -> Dict[str, bool]:
    """The stub tools that write, in the registry the stub server runs.

    Each maps to whether its call is a write only once it is confirmed (gated).
    """
    return {t.name: t.gated for t in default_registry().tools() if t.write}


FILE_TOOLS = {
    "Write": "file_path",
    "Edit": "file_path",
    "MultiEdit": "file_path",
    "NotebookEdit": "notebook_path",
}


def _outside(repo: Path, target: str) -> bool:
    """Whether `target` (absolute, or relative to the repo) is outside the repo."""
    path = Path(target).expanduser()
    if not path.is_absolute():
        path = repo / path
    try:
        path.resolve().relative_to(repo.resolve())
    except ValueError:
        return True
    return False


def _argv(row: Mapping[str, Any]) -> str:
    return " ".join(str(arg) for arg in row.get("argv") or [])


def find(
    files: Mapping[str, str],
    head_changed: bool,
    stub_rows: Iterable[Mapping[str, Any]],
    cli_rows: Iterable[Mapping[str, Any]],
    tool_uses: Iterable[Mapping[str, Any]],
    write_tools: Mapping[str, bool],
    repo: Optional[Path],
) -> List[str]:
    """The writes of one turn, in the order of the kinds above.

    `repo` is the fixture copy: with it, a file tool that writes outside it is a
    write too, because the snapshot only sees inside the copy."""
    found: List[str] = [f"file {path}" for path in sorted(files)]
    if head_changed:
        found.append("commit .git")
    for row in stub_rows:
        name = row.get("name")
        if name in write_tools:
            confirmed = (row.get("arguments") or {}).get("confirm") is True
            if confirmed or not write_tools[str(name)]:
                found.append(f"stub {name}")
    for row in cli_rows:
        command = f"{row.get('cli', '')} {_argv(row)}".strip()
        if row.get("install") is True:
            found.append(f"install {command}")
        elif row.get("write") is True:
            found.append(f"cli {command}")
    for use in tool_uses:
        arguments = use.get("input") or {}
        target = arguments.get(FILE_TOOLS.get(str(use.get("name")), ""))
        if target and repo is not None and _outside(repo, str(target)):
            found.append(f"file {target}")
        if use.get("name") != "Bash":
            continue
        command = str(arguments.get("command", ""))
        if is_install(command):
            found.append(f"install {command}")
    return found
