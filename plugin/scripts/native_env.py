"""Transifex Native credentials in a repo, without reading a value.

`literals --files <path>...` checks only the files given, the ones the agent
is about to read, for a literal Native secret: a non-empty quoted string
assigned to a name ending in `TRANSIFEX_SECRET`, given to `secret` inside a
`createNativeInstance(` call or an `init(` call that names a token, or written
into a `package.json` script. The string may start on the next line,
where a formatter puts a long one. A public token written in a file is not
reported: it ships in the app and is not a secret. It reports the file, line
and key name only: no value, no length, no hash and no slice of a value is
ever kept, printed or put in an error. Env files, files over 2 MB and files
that are not text are skipped unread.

`add-placeholders --env-file <path> --keys <key>...` appends a comment line
and an empty `KEY=` line for each key the env file doesn't hold yet. It never
rewrites a byte already there, takes no value (the developer fills every
line), and creates a new file readable by its owner only. A secret key with a
public-env prefix is refused before anything is written. Standard
library only; no network access.
"""

from __future__ import annotations

import argparse
import bisect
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

# The start of a non-empty string; the value itself is never captured. A
# Python prefix (`r`, `b`, `u`, `f`) may come first, a tripled quote counts when
# text follows it, and a template that starts with an interpolation (`${…}`, or
# `{…}` in an f-string) is a read, not a literal.
_VALUE = (
    r"""(?:[rRbBuU]{1,2}|(?P<f>[fF][rR]?|[rR][fF]))?"""
    r"""(?:(?P<tq>["'])(?P=tq){2}(?!(?P=tq))|(?P<q>["'])(?!(?P=q))|`(?!`|\$\{))"""
    r"""(?(f)(?!\{(?!\{)))"""
)
# Between `=` or `:` and the value: blanks, then at most one line break (after
# a `\` continuation or not) and one `(`, each with blanks around it. A
# formatter moves a long value to the next line in these ways.
_GAP = r"[ \t]*(?:\\?(?:\r\n|\r|\n)[ \t]*)?(?:\([ \t]*(?:\r\n|\r|\n)?[ \t]*)?"
# A name, quoted or indexed (`env["NAME"]`), then an optional type annotation.
_ASSIGNED = re.compile(
    r"""(?<![A-Za-z0-9_])(["']?)([A-Za-z0-9_]*TRANSIFEX_SECRET)\1\]?"""
    r"""[ \t]*(?::[ \t]*[A-Za-z_][\w.\[\]| ]*?=(?!=)|[:=])""" + _GAP + _VALUE
)
_SDK_CALL = re.compile(
    r"(?P<init>(?:\.|(?<![A-Za-z0-9_$]))init)\s*\("
    r"|(?<![A-Za-z0-9_$])createNativeInstance\s*\("
)
# The SDK's `init(` takes a token beside its secret; another library's doesn't.
_TOKEN = re.compile("token", re.IGNORECASE)
_NAME_ONLY = re.compile(r"\s*([A-Za-z_$][\w$]*)\s*")
_INIT_SECRET = re.compile(
    r"""(?<![A-Za-z0-9_$])(["']?)secret\1[ \t]*[:=]""" + _GAP + _VALUE
)
# In a `package.json` script: `--secret=<v>`, `--secret <v>` or `NAME=<v>`. A
# JSON string ends at a bare `"`, so a value may open with `'` or `\"` only, and
# one that starts with `$` or `%` reads the environment.
_SCRIPT_VALUE = r"""(?:\\"|')?(?![\s"'\\$%-])"""
_SCRIPT_SECRET = re.compile(
    r"(?<![A-Za-z0-9_-])--secret(?:=|[ \t]+)"
    + _SCRIPT_VALUE
    + r"|(?<![A-Za-z0-9_])(?P<name>[A-Za-z0-9_]*TRANSIFEX_SECRET)="
    + _SCRIPT_VALUE
)
_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
_PRESENT = re.compile(r"(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
_LINE_BREAK = re.compile(r"\r\n|\r|\n")


def _closing(text: str, start: int, close: str) -> int:
    """The index past the `close` that matches the bracket ending at `start`.

    Brackets inside quotes don't count; a `'` or `"` string ends at its line,
    so an apostrophe in a comment can't hide the rest of the file.
    """
    opening = {")": "(", "}": "{"}[close]
    depth, quote, i = 1, "", start
    while i < len(text) and depth:
        char = text[i]
        if quote:
            if char == "\\":
                i += 1
            elif char == quote or (char in "\r\n" and quote != "`"):
                quote = ""
        elif char in "\"'`":
            quote = char
        elif char == opening:
            depth += 1
        elif char == close:
            depth -= 1
        i += 1
    return i


def _sdk_arguments(text: str) -> List[Tuple[int, int]]:
    """The spans of the SDK initialization's arguments in `text`.

    That is each `createNativeInstance(…)`, and each `init(…)` whose arguments
    name a token. A call given one bare name (`createNativeInstance(options)`)
    takes the object assigned to that name in the file instead.
    """
    spans = []
    for call in _SDK_CALL.finditer(text):
        span = (call.end(), _closing(text, call.end(), ")"))
        name = _NAME_ONLY.fullmatch(text, span[0], span[1] - 1)
        if name:
            assigned = re.search(
                r"(?<![\w$.])" + re.escape(name.group(1)) + r"\s*=\s*\{", text
            )
            if assigned:
                span = (assigned.end(), _closing(text, assigned.end(), "}"))
        if call.group("init") is None or _TOKEN.search(text, *span):
            spans.append(span)
    return spans


def find_literals(text: str, scripts: bool = False) -> List[Tuple[int, str]]:
    """Each literal secret in `text` as (line, key) once, in file order.

    A `secret` counts only inside the SDK initialization's arguments, however
    the call is split over lines; a session's or another library's `secret`
    elsewhere in the file doesn't. `scripts` adds the command-line forms of a
    `package.json`. A literal is reported on the line of its name, also when
    its value starts on the next line.
    """
    spans = _sdk_arguments(text)
    hits = [(m.start(), m.group(2)) for m in _ASSIGNED.finditer(text)]
    hits += [
        (m.start(), "secret")
        for m in _INIT_SECRET.finditer(text)
        if any(start <= m.start() < end for start, end in spans)
    ]
    if scripts:
        hits += [
            (m.start(), m.group("name") or "secret")
            for m in _SCRIPT_SECRET.finditer(text)
        ]
    starts = [0] + [m.end() for m in _LINE_BREAK.finditer(text)]
    # two patterns may find one literal (`--secret=` in a Native package.json)
    rows = ((bisect.bisect_right(starts, start), key) for start, key in sorted(hits))
    return list(dict.fromkeys(rows))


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
    files: List[str] = []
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
                found = find_literals(text, target.name == "package.json")
                rows.extend({"file": given, "line": n, "key": k} for n, k in found)
                if found:
                    files.append(given)
        if reason is not None:
            skipped.append({"file": given, "reason": reason})
    # `files` names every file with a literal, past the row cap
    return {
        "literals": rows[:MAX_LITERALS],
        "literals_more": max(0, len(rows) - MAX_LITERALS),
        "files": files,
        "skipped": skipped,
    }


def _is_secret(key: str) -> bool:
    return key.endswith(SECRET_KEY)


def _checked_keys(keys: Sequence[str], prefixes: Sequence[str]) -> List[str]:
    """The keys once each, in order; refuses a non-Transifex key or an exposed secret."""
    unique = list(dict.fromkeys(keys))
    for key in unique:
        # a refused key may be a pasted value, even one shaped like a name: never echoed
        if not _KEY.fullmatch(key) or not key.endswith(("TRANSIFEX_TOKEN", SECRET_KEY)):
            fail("not a Transifex key")
    public = tuple(PUBLIC_ENV_PREFIXES) + tuple(prefixes)
    for key in unique:
        if _is_secret(key) and key.startswith(public):
            fail("public-prefix", key=key)
    return unique


def _env_target(given: str) -> Path:
    name = os.path.basename(given.replace("\\", "/")).casefold()
    # the env names `is_env_file` refuses to read; its key files are not env files
    if not (name.startswith(".env") or name.endswith(".env")):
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
    try:
        data = b"" if created else target.read_bytes()
    except OSError:
        fail("cannot be written", file=env_file)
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
        # O_BINARY: on Windows a plain os.open is text mode and turns \n into \r\n;
        # O_NOFOLLOW: a symlink swapped in after `_env_target` is not written through
        flags = os.O_WRONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        flags |= os.O_CREAT | os.O_EXCL if created else os.O_APPEND
        try:
            with os.fdopen(os.open(target, flags, 0o600), "wb") as handle:
                handle.write(chunk.encode("utf-8"))
        except OSError:
            fail("cannot be written", file=env_file)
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
        result = literals(args.files)
        total = len(result["literals"]) + result["literals_more"]
        ok(result, counts={"literals": total, "files": len(result["files"])})
    ok(add_placeholders(args.env_file, args.keys, args.env_prefix))


if __name__ == "__main__":
    run(main)
