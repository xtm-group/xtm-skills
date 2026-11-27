"""Compact JSON results for shipped scripts.

Every entry-point script prints one JSON line on stdout and nothing else.
`ok` prints a result and exits 0, `fail` prints `{"error": ...}` and exits 1,
`run` wraps a script's main function so an uncaught exception becomes `fail`
(unless a result was already printed), and `parse_options` reads `--name value`
arguments. Standard library only; no network access.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback
from typing import Any, Callable, Dict, List, NoReturn, Optional, Tuple

MAX_BYTES = 4096
_printed = False
_code = 0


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


def _exit(code: int) -> NoReturn:
    """Exit with `code`, remembering it for `run`."""
    global _code
    _code = code
    sys.exit(code)


def ok(
    value: Any,
    counts: Optional[Dict[str, int]] = None,
    overflow_dir: Optional[str] = None,
) -> NoReturn:
    """Print `value` and exit 0; over 4096 bytes, write it to a file and print its path.

    The limit counts the line with its newline: the output is at most 4096 bytes.
    The file holds one key or item per line, so a part of it can be read.
    """
    text = _dumps(value)
    size = len(text.encode("utf-8"))
    if size + 1 <= MAX_BYTES:
        _print(value)
    else:
        data = json.dumps(value, indent=1, ensure_ascii=False).encode("utf-8")
        fd, path = tempfile.mkstemp(suffix=".json", dir=overflow_dir)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        _print({"file": path, "bytes": len(data), "counts": counts or {}})
    _exit(0)


def fail(message: str, **details: Any) -> NoReturn:
    """Print `{"error": message, ...}` and exit 1.

    Over 4096 bytes, the details go to a file and the line holds `error`,
    `file` and `bytes`, as in `ok`.
    """
    payload = {"error": message, **details}
    text = _dumps(payload)
    size = len(text.encode("utf-8"))
    if size + 1 > MAX_BYTES:
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode("utf-8"))
        payload = {"error": message, "file": path, "bytes": size}
    _print(payload)
    _exit(1)


def load_request(raw: bytes) -> Dict[str, Any]:
    """A JSON object read from stdin's bytes; anything else is `fail("bad input")`."""
    try:
        request = json.loads(raw.decode("utf-8"))
    except ValueError:
        fail("bad input")
    if not isinstance(request, dict):
        fail("bad input")
    return request


def parse_options(args: List[str], names: Tuple[str, ...]) -> Dict[str, str]:
    """Parse `--name value` pairs; any other word, or a repeated name, is `fail("usage")`."""
    if len(args) % 2:
        fail("usage")
    found: Dict[str, str] = {}
    for option, value in zip(args[::2], args[1::2]):
        if option not in names or option in found:
            fail("usage", option=option[:40])
        found[option] = value
    return found


def run(main: Callable[[], Any]) -> None:
    """Run `main`; an uncaught exception becomes `fail`.

    The result holds only the exception class name and the file name (no
    folder) and line where it was raised. An exit with a non-zero code that
    `ok` and `fail` did not print becomes `fail("usage")`. An exception after
    `ok` or `fail` has printed goes to stderr only. Never `str(exc)` or a
    traceback: a message can carry file content or a token.
    """
    global _printed, _code
    _printed = False
    _code = 0
    try:
        main()
    except SystemExit as exc:
        if _printed:
            # keep the printed result's exit code, even if a `finally` exits
            sys.exit(_code)
        if exc.code in (0, None):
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
        if _printed:
            # a `finally` or a context manager raised while `ok` or `fail` was
            # exiting: stdout keeps its one line and the exit code stays as printed
            sys.exit(_code)
        fail(name, **details)
