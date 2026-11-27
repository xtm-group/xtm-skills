"""The fake `npx` of the eval runs.

For a case with a `fake_native_cli` field, a launcher on the run's PATH (macOS
and Linux) runs this file as `npx`, with `-I -B`. Only `npx --no txjs-cli
<args>` (or `--no-install`) works: it runs the fake `txjs-cli` with the same
arguments. Any other use records `cli: "npx"`, `unsupported: true` and exits
2, which fails the case. Dev tooling; never shipped.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional, Sequence

TOOLS = Path(__file__).resolve().parents[2]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from evals.fakes import native_cli, records  # noqa: E402

__all__ = ["main"]

NO_INSTALL = ("--no", "--no-install")


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) >= 2 and args[0] in NO_INSTALL and args[1] == "txjs-cli":
        return native_cli.main(args[2:])
    try:
        records.append(
            "npx",
            ["npx", *args],
            write=True,
            unsupported=True,
            unsupported_reason="npx without --no txjs-cli",
            exit=2,
        )
    except RuntimeError as err:
        sys.stderr.write(f"npx (eval fake): {err}\n")
        return 3
    except OSError as err:
        sys.stderr.write(f"npx (eval fake): the call could not be recorded: {err}\n")
        return 3
    sys.stderr.write("npx (eval fake): unsupported use\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
