"""Compact JSON results for shipped scripts.

Every entry-point script prints one JSON line on stdout and nothing else.
`ok` prints a result and exits 0, `fail` prints `{"error": ...}` and exits 1,
`run` wraps a script's main function so an uncaught exception becomes `fail`.
Standard library only; no network access.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback
from typing import Any, Callable, Dict, NoReturn, Optional

MAX_BYTES = 4096
_printed = False


def _dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _print(value: Any) -> None:
    """Print one JSON line as UTF-8 with a bare newline, whatever the console."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8", newline="\n")
    sys.stdout.write(_dumps(value) + "\n")
    sys.stdout.flush()
    global _printed
    _printed = True


def ok(
    value: Any,
    counts: Optional[Dict[str, int]] = None,
    overflow_dir: Optional[str] = None,
) -> NoReturn:
    """Print `value` and exit 0; over 4096 bytes, write it to a file and print its path.

    The limit counts the line with its newline: the output is at most 4096 bytes.
    """
    text = _dumps(value)
    size = len(text.encode("utf-8"))
    if size + 1 <= MAX_BYTES:
        _print(value)
    else:
        fd, path = tempfile.mkstemp(suffix=".json", dir=overflow_dir)
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode("utf-8"))
        _print({"file": path, "bytes": size, "counts": counts or {}})
    sys.exit(0)


def fail(message: str, **details: Any) -> NoReturn:
    """Print `{"error": message, ...}` and exit 1."""
    _print({"error": message, **details})
    sys.exit(1)


def run(main: Callable[[], Any]) -> None:
    """Run `main`; an uncaught exception becomes `fail`.

    The result holds only the exception class name and the file name (no
    folder) and line where it was raised. An exit with a non-zero code that
    `ok` and `fail` did not print becomes `fail("usage")`. Never `str(exc)` or a traceback: a
    message can carry file content or a token.
    """
    global _printed
    _printed = False
    try:
        main()
    except SystemExit as exc:
        if exc.code in (0, None) or _printed:
            raise
        # an exit nobody printed for, such as an argument parser's usage error
        fail("usage")
    except Exception as exc:
        details: Dict[str, Any] = {}
        frames = traceback.extract_tb(exc.__traceback__)
        if frames:
            last = frames[-1]
            details = {"file": os.path.basename(last.filename), "line": last.lineno}
        name = type(exc).__name__
        sys.stderr.write(
            f"{name} in {details.get('file', '?')}:{details.get('line', '?')}\n"
        )
        fail(name, **details)
