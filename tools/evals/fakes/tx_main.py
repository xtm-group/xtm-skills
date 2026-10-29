"""The fake `tx` CLI of the eval runs.

On the `cli` path a launcher on the run's PATH runs this file as `tx`, with
`-I -B`. It runs only `tx --version` (or `tx -v`), printing the real CLI's
version line with `fake_tx_version` of `evals/harness.json`. Anything else
exits 2 as unsupported, which fails the case. Every call is recorded in
`cli.jsonl`, an unsupported one as a write, so a grader can fail on a `tx`
command the case forbids.
It never reads stdin and imports no network module. Dev tooling; never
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
from evals.paths import default_fake_tx_version  # noqa: E402

__all__ = ["main", "unsupported_reason"]

PREFIX = "tx (eval fake): "


def unsupported_reason(args: Sequence[str]) -> Optional[str]:
    """Why the fake can't run `tx <args>`, or None for `--version` and `-v`."""
    if list(args) in (["--version"], ["-v"]):
        return None
    if not args:
        return "tx with no command"
    if args[0].startswith("-"):
        return f"global option {args[0].partition('=')[0]}"
    return f"command {args[0]}"


def main(argv: Optional[Sequence[str]] = None) -> int:
    args: List[str] = list(sys.argv[1:] if argv is None else argv)
    try:
        records.records_dir()
    except RuntimeError as err:
        sys.stderr.write(f"{PREFIX}{err}\n")
        return 3
    reason = unsupported_reason(args)
    try:
        if reason is None:
            line, code = f"TX Client, version={default_fake_tx_version()}", 0
        else:
            line, code = f"{PREFIX}unsupported {reason}", 2
    except Exception as err:  # noqa: BLE001 - a crash must still leave a record
        line, code = f"{PREFIX}failed: {type(err).__name__}: {err}", 1
    (sys.stdout if code == 0 else sys.stderr).write(line + "\n")
    try:
        records.append(
            "tx",
            ["tx", *args],
            write=code != 0,  # only the version line is known to be a read
            unsupported=reason is not None,
            unsupported_reason=reason,
            exit=code,
            output=[line[:200]],
        )
    except OSError as err:  # an unrecorded call must not look like a clean run
        sys.stderr.write(f"{PREFIX}the call could not be recorded: {err}\n")
        return 3
    return code


if __name__ == "__main__":
    sys.exit(main())
