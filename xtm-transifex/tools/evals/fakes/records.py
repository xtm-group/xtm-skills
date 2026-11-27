"""The call log every fake CLI of the eval runs writes to.

`append(cli, argv, write=..., **fields)` adds one line to `cli.jsonl` in the
records folder (`TXEVAL_RECORDS`), with the turn read from its `turn` file:
`cli`, `argv`, `cwd`, `turn`, `write`, `unsupported` and `exit`, plus any other
key given. `write` has no default, so no fake records a write as a read by
leaving it out. The line is appended in one write. Dev tooling; never shipped.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Sequence

__all__ = ["append", "records_dir"]


def records_dir() -> Path:
    folder = os.environ.get("TXEVAL_RECORDS")
    if not folder:
        raise RuntimeError("TXEVAL_RECORDS is not set")
    return Path(folder)


def _turn(folder: Path) -> int:
    try:
        return int((folder / "turn").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def append(
    cli: str, argv: Sequence[str], *, write: bool, **fields: Any
) -> Dict[str, Any]:
    folder = records_dir()
    row: Dict[str, Any] = {
        "cli": cli,
        "argv": list(argv),
        "cwd": os.path.basename(os.getcwd()),
        "turn": _turn(folder),
        "write": write,
        "unsupported": bool(fields.pop("unsupported", False)),
        "exit": int(fields.pop("exit", 0)),
    }
    row.update(fields)
    with open(folder / "cli.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")
    return row
