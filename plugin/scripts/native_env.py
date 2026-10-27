"""Transifex Native credentials in a repo, without reading a value.

`literals --files <path>...` checks only the files given, the ones the agent
is about to read, for a literal Native secret: a non-empty quoted string
assigned to a name ending in `TRANSIFEX_SECRET`, or given to `secret` on a
line that calls `init(`. A public token written in a file is not reported: it
ships in the app and is not a secret. It reports the file, line and key name
only: no value, no length, no hash and no slice of a value is ever kept,
printed or put in an error. Env files, files over 2 MB
and files that are not text are skipped unread.

`add-placeholders --env-file <path> --keys <key>...` appends a comment line
and an empty `KEY=` line for each key the env file doesn't hold yet. It never
rewrites a byte already there, takes no value (the developer fills every
line), and creates a new file readable by its owner only. A secret key with a
public-env prefix is refused before anything is written. Standard
library only; no network access.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path[:0] = [str(Path(__file__).resolve().parent)]

from script_result import fail, ok, run  # noqa: E402
from textfile import (  # noqa: E402
    PathRefused,
    TextDecodeError,
    guard_path,
    read_text,
)

SECRET_KEY = "TRANSIFEX_SECRET"
# Bundlers ship variables with these prefixes to the browser.
PUBLIC_ENV_PREFIXES = (
    "VITE_",
    "NEXT_PUBLIC_",
    "REACT_APP_",
    "VUE_APP_",
    "NG_APP_",
    "PUBLIC_",
    "NUXT_PUBLIC_",
    "GATSBY_",
    "EXPO_PUBLIC_",
    "STORYBOOK_",
    "SNOWPACK_PUBLIC_",
)
MAX_LITERALS = 20
MAX_FILE_BYTES = 2 * 1024 * 1024
TOKEN_COMMENT = (
    "# Transifex Native public token. It ships in the app and is not a secret."
)
SECRET_COMMENT = (
    "# Transifex Native secret, for the Native CLI only. "
    "Never commit it; in CI use the secret store."
)

# `(?!\3)`: the string is not empty; the value itself is never captured.
_ASSIGNED = re.compile(
    r"""(?<![A-Za-z0-9_])(["']?)([A-Za-z0-9_]*TRANSIFEX_SECRET)\1"""
    r"""\s*[:=]\s*(["'`])(?!\3)"""
)
_INIT_CALL = re.compile(r"(?:\.|(?<![A-Za-z0-9_$]))init\s*\(")
_INIT_SECRET = re.compile(
    r"""(?<![A-Za-z0-9_$])(["']?)secret\1\s*[:=]\s*(["'`])(?!\2)"""
)
_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
_PRESENT = re.compile(r"(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
_LINE_BREAK = re.compile(r"\r\n|\r|\n")


def find_literals(text: str) -> List[Tuple[int, str]]:
    """Each literal secret in `text` as (line, key), in file order.

    A secret in an `init(` call split over several lines is not seen: the
    browser SDK takes no secret, and Django reads it from settings, which the
    name rule covers.
    """
    found: List[Tuple[int, str]] = []
    for number, line in enumerate(_LINE_BREAK.split(text), start=1):
        hits = [(m.start(), m.group(2)) for m in _ASSIGNED.finditer(line)]
        if _INIT_CALL.search(line):
            hits += [(m.start(), "secret") for m in _INIT_SECRET.finditer(line)]
        found.extend((number, key) for _, key in sorted(hits))
    return found


def _skip_reason(target: Path) -> Optional[str]:
    """Why `target` can't be checked, without opening it; None when it can."""
    try:
        if not target.is_file():
            return "cannot-be-read"
        if target.stat().st_size > MAX_FILE_BYTES:
            return "too-large"
    except OSError:
        return "cannot-be-read"
    return None


def _guarded(root: str, paths: Sequence[str]) -> List[Tuple[str, Optional[Path]]]:
    """Each path with its target, or None for an env file; refuses the rest."""
    checked: List[Tuple[str, Optional[Path]]] = []
    seen = set()
    for given in paths:
        try:
            target = guard_path(root, given)
            guard_path(root, target, written=False)
        except PathRefused as exc:
            if exc.code != "env-file":
                fail("path refused", file=given, reason=exc.code)
            checked.append((given, None))
            continue
        if target not in seen:
            seen.add(target)
            checked.append((given, target))
    return checked


def literals(paths: Sequence[str]) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    for given, target in _guarded(os.getcwd(), paths):
        reason = "env-file" if target is None else _skip_reason(target)
        if target is not None and reason is None:
            try:
                text, _ = read_text(target)
            except TextDecodeError:
                reason = "not-text"
            except OSError:
                reason = "cannot-be-read"
            else:
                found = find_literals(text)
                rows.extend({"file": given, "line": n, "key": k} for n, k in found)
        if reason is not None:
            skipped.append({"file": given, "reason": reason})
    return {
        "literals": rows[:MAX_LITERALS],
        "literals_more": max(0, len(rows) - MAX_LITERALS),
        "skipped": skipped,
    }


def _is_secret(key: str) -> bool:
    return key.endswith(SECRET_KEY)


def _checked_keys(keys: Sequence[str], prefixes: Sequence[str]) -> List[str]:
    """The keys once each, in order; refuses a non-Transifex key or an exposed secret."""
    unique = list(dict.fromkeys(keys))
    for key in unique:
        if not _KEY.fullmatch(key):
            # not a name, so it may be a pasted value: never echoed
            fail("not a Transifex key")
        if not key.endswith(("TRANSIFEX_TOKEN", SECRET_KEY)):
            fail("not a Transifex key", key=key)
    public = tuple(PUBLIC_ENV_PREFIXES) + tuple(prefixes)
    for key in unique:
        if "SECRET" in key and key.startswith(public):
            fail("public-prefix", key=key)
    return unique


def _env_target(given: str) -> Path:
    if not os.path.basename(given.replace("\\", "/")).startswith(".env"):
        fail("not an env file", file=given)
    try:
        target = guard_path(os.getcwd(), given)
    except PathRefused as exc:
        fail("path refused", file=given, reason=exc.code)
    if (
        target.is_symlink()
        or (target.exists() and not target.is_file())
        or not target.parent.is_dir()
    ):
        fail("cannot be written", file=given)
    return target


def add_placeholders(
    env_file: str, keys: Sequence[str], prefixes: Sequence[str]
) -> Dict[str, Any]:
    wanted = _checked_keys(keys, prefixes)
    target = _env_target(env_file)
    created = not target.exists()
    # raw bytes, not `read_text`: a UTF-8 append would corrupt a UTF-16 file
    data = b"" if created else target.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        fail("env file is not UTF-8 text", file=env_file)
    present = set()
    for line in _LINE_BREAK.split(text):
        match = _PRESENT.match(line.strip())
        if match is not None:
            present.add(match.group(1))
    missing = [key for key in wanted if key not in present]
    if missing:
        newline = "\r\n" if b"\r\n" in data else "\n"
        lines: List[str] = []
        for key in missing:
            lines.append(SECRET_COMMENT if _is_secret(key) else TOKEN_COMMENT)
            lines.append(f"{key}=")
        chunk = newline.join(lines) + newline
        if data and not data.endswith((b"\n", b"\r")):
            chunk = newline + chunk
        # O_BINARY: on Windows a plain os.open is text mode and turns \n into \r\n
        flags = os.O_WRONLY | getattr(os, "O_BINARY", 0)
        flags |= os.O_CREAT | os.O_EXCL if created else os.O_APPEND
        with os.fdopen(os.open(target, flags, 0o600), "wb") as handle:
            handle.write(chunk.encode("utf-8"))
    return {
        "added": missing,
        "skipped": [key for key in wanted if key in present],
        "created": created,
    }


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Native credentials in a repo.")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("literals")
    check.add_argument("--files", nargs="+", required=True)
    place = commands.add_parser("add-placeholders")
    place.add_argument("--env-file", required=True)
    place.add_argument("--keys", nargs="+", required=True)
    place.add_argument("--env-prefix", nargs="+", default=[])
    args = parser.parse_args(argv)
    if args.command == "literals":
        ok(literals(args.files))
    ok(add_placeholders(args.env_file, args.keys, args.env_prefix))


if __name__ == "__main__":
    run(main)
