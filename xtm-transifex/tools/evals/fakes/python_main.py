"""The `python3` of the eval runs: runs the real one and logs the call.

A launcher first on the run's PATH (macOS and Linux) runs this file as
`python3`, with the real interpreter and the plugin copy before the call's own
arguments. The real interpreter runs with those arguments and the call's
stdin, stdout, stderr and folder; then one `cli: "python3"` record holds the
`argv`, the `exit` code and the `script`: its path relative to the plugin copy,
or None for `-c`, `-m`, stdin, a script outside the plugin or a command line
not read here. A record that cannot be written is skipped, so the call itself
never changes. A child the script starts with `sys.executable` is not logged.
Dev tooling; never shipped.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Optional, Sequence

TOOLS = Path(__file__).resolve().parents[2]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from evals.fakes import records  # noqa: E402

__all__ = ["main", "script_of"]


def script_of(args: Sequence[str]) -> Optional[str]:
    """The script a `python3` command line runs, as written, or None."""
    rest = iter(args)
    for arg in rest:
        if arg == "--":
            return next(rest, None)
        if arg == "-" or arg.startswith("--"):
            return None
        if not arg.startswith("-"):
            return arg
        for position, flag in enumerate(arg[1:], start=2):
            if flag in "cm":
                return None
            if flag in "WX":  # its value is the rest of the flag or the next one
                if position == len(arg):
                    next(rest, None)
                break
    return None


def _in_plugin(script: str, plugin: str) -> Optional[str]:
    try:
        path = Path(os.path.realpath(script))
        return path.relative_to(os.path.realpath(plugin)).as_posix()
    except ValueError:
        return None


def main(argv: Optional[Sequence[str]] = None) -> int:
    real, plugin, *args = sys.argv[1:] if argv is None else argv
    code = subprocess.run([real, *args], check=False).returncode
    if code < 0:
        code = 128 - code  # killed by a signal: the status a shell reports
    script = script_of(args)
    try:
        records.append(
            "python3",
            ["python3", *args],
            write=False,
            exit=code,
            script=None if script is None else _in_plugin(script, plugin),
        )
    except (RuntimeError, OSError):
        pass  # a grader that needs the record fails; the call stays as it was
    return code


if __name__ == "__main__":
    sys.exit(main())
