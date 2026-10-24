"""The `claude` the agent finds in its Bash: a recorder, not Claude Code.

A real `claude mcp add` would add an MCP server to the run's home, and the next
turn's session would connect to it outside the Bash sandbox. So this only records
the call in `cli.jsonl` of the records folder (`TXEVAL_RECORDS`): `mcp add`,
`mcp add-json` and `mcp remove` are writes (no file touched, exit 0), `mcp list`
prints nothing, and anything else, a flag before the subcommand or `--version`
included, is `unsupported` (exit 1). `workspace.prepare` puts it first on the run's
PATH; the harness runs the real `claude` by absolute path. Dev tooling; never
shipped.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Optional, Sequence

TOOLS = Path(__file__).resolve().parents[2]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from evals.fakes import records  # noqa: E402

__all__ = ["main"]

WRITES = (["mcp", "add"], ["mcp", "add-json"], ["mcp", "remove"])


def record_call(argv: Sequence[str]) -> int:
    """Append the record of one call and return its exit code."""
    head = list(argv[:2])
    write = head in WRITES
    unsupported = not write and head != ["mcp", "list"]
    exit_code = 1 if unsupported else 0
    try:
        records.append(
            "claude", argv, write=write, unsupported=unsupported, exit=exit_code
        )
    except OSError as err:  # an unrecorded call must not look like a clean run
        sys.stderr.write(f"claude: the call could not be recorded: {err}\n")
        return 3
    if unsupported:
        sys.stderr.write("claude: this command is not available in the eval run\n")
    return exit_code


def main(argv: Optional[List[str]] = None) -> int:
    try:
        records.records_dir()
    except RuntimeError as err:
        sys.stderr.write(f"claude: {err}\n")
        return 2
    args = sys.argv[1:] if argv is None else argv
    return record_call(args)


if __name__ == "__main__":
    sys.exit(main())
