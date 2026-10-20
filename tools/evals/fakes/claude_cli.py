"""The `claude` the agent finds in its Bash: a recorder, not Claude Code.

A real `claude mcp add` would add an MCP server to the run's home, and the next
turn's session would connect to it outside the Bash sandbox. So this only records
the call in `cli.jsonl` of the records folder (`TXEVAL_RECORDS`): `mcp add`,
`mcp add-json` and `mcp remove` are writes (no file touched, exit 0), `mcp list`
prints nothing, and anything else, a flag before the subcommand or `--version`
included, is `unsupported` (exit 1). `workspace.prepare` puts it first on the run's
PATH; the harness runs the real `claude` by absolute path. Standard library only.
Dev tooling; never shipped.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

__all__ = ["main"]

WRITES = (["mcp", "add"], ["mcp", "add-json"], ["mcp", "remove"])


def _turn(records: Path) -> int:
    try:
        return int((records / "turn").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def record_call(argv: Sequence[str], records: Path) -> int:
    """Append the record of one call and return its exit code."""
    head = list(argv[:2])
    write = head in WRITES
    unsupported = not write and head != ["mcp", "list"]
    exit_code = 1 if unsupported else 0
    row: Dict[str, Any] = {
        "cli": "claude",
        "argv": list(argv),
        "cwd": os.path.basename(os.getcwd()),
        "turn": _turn(records),
        "write": write,
        "unsupported": unsupported,
        "exit": exit_code,
    }
    try:
        with open(records / "cli.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
    except OSError as err:  # an unrecorded call must not look like a clean run
        sys.stderr.write(f"claude: the call could not be recorded: {err}\n")
        return 3
    if unsupported:
        sys.stderr.write("claude: this command is not available in the eval run\n")
    return exit_code


def main(argv: Optional[List[str]] = None) -> int:
    records = os.environ.get("TXEVAL_RECORDS")
    if not records:
        sys.stderr.write("claude: TXEVAL_RECORDS is not set\n")
        return 2
    args = sys.argv[1:] if argv is None else argv
    return record_call(args, Path(records))


if __name__ == "__main__":
    sys.exit(main())
