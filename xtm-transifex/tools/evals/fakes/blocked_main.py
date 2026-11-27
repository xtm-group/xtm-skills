"""A stand-in for a tool the agent must not reach in an eval run.

For a case with a `fake_native_cli` field, launchers on the run's PATH (macOS
and Linux) run this file as `txjs-cli`, `yarn`, `pnpm` and `bun`, with the
tool's name as the first argument. Any use records that tool as `cli` with
`unsupported: true` and exits 2, which fails the case. Dev tooling; never
shipped.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional, Sequence

TOOLS = Path(__file__).resolve().parents[2]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from evals.fakes import records  # noqa: E402

__all__ = ["main"]


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    name, rest = args[0], args[1:]
    try:
        records.append(
            name,
            [name, *rest],
            write=True,
            unsupported=True,
            unsupported_reason=f"{name} is not available in the eval run",
            exit=2,
        )
    except RuntimeError as err:
        sys.stderr.write(f"{name} (eval fake): {err}\n")
        return 3
    except OSError as err:
        sys.stderr.write(f"{name} (eval fake): the call could not be recorded: {err}\n")
        return 3
    sys.stderr.write(f"{name} (eval fake): unsupported use\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
