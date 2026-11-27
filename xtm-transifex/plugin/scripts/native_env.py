"""Transifex Native credentials in a repo, without reading a value.

`literals --files <path>...` checks only the files given, the ones the agent
is about to read, for a literal Native secret: a non-empty quoted string
assigned to a name ending in `TRANSIFEX_SECRET`, given to `secret` inside a
`createNativeInstance(` call or an `init(` call that names a token, or written
into a `package.json` script. The string may start on the next line,
where a formatter puts a long one. A public token written in a file is not
reported: it ships in the app and is not a secret. It reports the file, line
and key name only: no value, no length, no hash and no slice of a value is
ever kept, printed or put in an error. Env files and files over 2 MB are
skipped unread, and a file holding a NUL byte is skipped as binary; `files`
names every file the agent must not read, those with a literal and those it
couldn't check.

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
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

sys.path[:0] = [str(Path(__file__).resolve().parent)]

from presence import ENV_ASSIGNMENT  # noqa: E402
from script_result import fail, ok, run  # noqa: E402
from textfile import (  # noqa: E402
    PathRefused,
    TextDecodeError,
    guard_path,
    is_env_name,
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
# A word of its own, after `_` (`TRANSIFEX_TOKEN_PROD`) or in camel case
# (`transifexToken`, `nativeTokens`), so `tokenizer` and `tokenUrl` aren't one.
_TOKEN = re.compile(r"(?i:(?:\b|_)tokens?(?=\b|_|\d))|(?<=[a-z0-9])Tokens?(?![a-z])")
# `name = {`, or `name: Type = {` with no `,`, `;`, `=` or `:` in the type; a
# type that ran past `:` made a long line of `a:` quadratic
_ASSIGNED_OBJECT = re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*(?::[^=\n,;:]+)?=\s*\{")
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
_LINE_BREAK = re.compile(r"\r\n|\r|\n")


_OPENING = {")": "(", "}": "{"}


def _bracket_ends(
    text: str, comment: str
) -> Tuple[Dict[int, int], List[Tuple[int, int]]]:
    """Each `(` and `{` in code, mapped to the index past its match (the end of
    the file when it never closes), and the spans of the comments.

    One pass over the file. Brackets inside quotes or comments don't count:
    `comment` runs to the line's end, and with `//` a `/* */` is one too, but a
    `//` or `/*` right after `\\` is a regex's (`\\//`, `\\/*`). A `'` or `"`
    string ends at its line, so an apostrophe in a comment can't hide the rest
    of the file; with `#` (Python), a tripled quote runs to its closing one.
    """
    ends: Dict[int, int] = {}
    comments: List[Tuple[int, int]] = []
    open_at: Dict[str, List[int]] = {"(": [], "{": []}
    quote, i = "", 0
    last_close = text.rfind("*/")
    while i < len(text):
        char = text[i]
        if quote:
            if char == "\\":
                i += 1
            elif len(quote) == 3:
                if text.startswith(quote, i):
                    quote, i = "", i + 3
                    continue
            elif char == quote or (char in "\r\n" and quote != "`"):
                quote = ""
        elif text.startswith(comment, i) and not (
            comment == "//" and text[i - 1 : i] == "\\"
        ):
            newline = text.find("\n", i)
            end = len(text) if newline < 0 else newline
            comments.append((i, end))
            i = end
            continue
        elif (
            comment == "//"
            and text.startswith("/*", i)
            and text[i - 1 : i] != "\\"
            and i + 2 <= last_close
        ):
            # an unclosed `/*`, or one after `\`, is a regex's (`/a/*`, `/\/*/`)
            end = text.index("*/", i + 2) + 2
            comments.append((i, end))
            i = end
            continue
        elif comment == "#" and text.startswith(('"""', "'''"), i):
            quote, i = text[i : i + 3], i + 3
            continue
        elif char in "\"'`":
            quote = char
        elif char in "({":
            open_at[char].append(i)
        elif char in ")}" and open_at[_OPENING[char]]:
            ends[open_at[_OPENING[char]].pop()] = i + 1
        i += 1
    for opened in open_at.values():
        ends.update((pos, len(text)) for pos in opened)
    return ends, comments


def _sdk_arguments(text: str, comment: str) -> List[Tuple[int, int]]:
    """The spans of the SDK initialization's arguments in `text`.

    That is each `createNativeInstance(…)`, and each `init(…)` whose arguments
    name a token. A call given one bare name (`createNativeInstance(options)`)
    takes each object assigned to that name in the file instead, a type
    annotation allowed (`options: NativeOptions = {`). A call or an object in a
    comment doesn't count; `comment` is as in `_bracket_ends`.
    """
    ends, comments = _bracket_ends(text, comment)
    comment_starts = [start for start, _ in comments]

    def end_of(bracket: int) -> Optional[int]:
        """The index past the bracket's match; None for one in a comment, the
        end of the file for one in a string, where the call may still run."""
        if bracket in ends:
            return ends[bracket]
        index = bisect.bisect_right(comment_starts, bracket) - 1
        if index >= 0 and bracket < comments[index][1]:
            return None
        return len(text)

    tokens = [m.start() for m in _TOKEN.finditer(text)]
    # one pass: a lookup per call made the check quadratic
    assigned: Dict[str, List[int]] = {}
    for found in _ASSIGNED_OBJECT.finditer(text):
        assigned.setdefault(found.group(1), []).append(found.end())
    spans = []
    done: Set[Tuple[str, bool]] = set()
    for call in _SDK_CALL.finditer(text):
        end = end_of(call.end() - 1)
        if end is None:
            continue
        candidates = [(call.end(), end)]
        name = _NAME_ONLY.fullmatch(text, call.end(), end - 1)
        if name and name.group(1) in assigned:
            # every call given this name gets the same objects: add them once
            key = (name.group(1), call.group("init") is None)
            if key in done:
                continue
            done.add(key)
            objects = [(start, end_of(start - 1)) for start in assigned[name.group(1)]]
            candidates = [(s, e) for s, e in objects if e is not None] or candidates
        for span in candidates:
            first = bisect.bisect_left(tokens, span[0])
            if call.group("init") is None or (
                first < len(tokens) and tokens[first] < span[1]
            ):
                spans.append(span)
    return spans


def _merged(spans: List[Tuple[int, int]]) -> List[Tuple[int, int]]:
    """`spans` sorted, with overlapping ones joined."""
    merged: List[Tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def find_literals(
    text: str, scripts: bool = False, comment: str = "//"
) -> List[Tuple[int, str]]:
    """Each literal secret in `text` as (line, key) once, in file order.

    A `secret` counts only inside the SDK initialization's arguments, however
    the call is split over lines; a session's or another library's `secret`
    elsewhere in the file doesn't. `scripts` adds the command-line forms of a
    `package.json`; `comment` starts a line comment (`#` in Python). A literal
    is reported on the line of its name, also when its value starts on the
    next line.
    """
    spans = _merged(_sdk_arguments(text, comment))
    span_starts = [start for start, _ in spans]

    def inside(pos: int) -> bool:
        index = bisect.bisect_right(span_starts, pos) - 1
        return index >= 0 and pos < spans[index][1]

    hits = [(m.start(), m.group(2)) for m in _ASSIGNED.finditer(text)]
    hits += [
        (m.start(), "secret") for m in _INIT_SECRET.finditer(text) if inside(m.start())
    ]
    if scripts:
        hits += [
            (m.start(), m.group("name") or "secret")
            for m in _SCRIPT_SECRET.finditer(text)
        ]
    starts = [0] + [m.end() for m in _LINE_BREAK.finditer(text)]
    # two patterns may find one literal (`APP_TRANSIFEX_SECRET='…'` in a script)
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


def _decoded(target: Path) -> Optional[str]:
    """The file's text, or None for a binary file: a stray byte never hides a
    literal. No text of the file is ever printed."""
    try:
        text = read_text(target)[0]
    except TextDecodeError:
        text = target.read_bytes().decode("utf-8", "replace")
    # UTF-16 with no BOM also decodes as UTF-8, with a NUL in every character
    return None if "\x00" in text else text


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
                text = _decoded(target)
            except OSError:
                reason = "cannot-be-read"
            else:
                if text is None:
                    reason = "not-text"
                else:
                    comment = "#" if target.suffix.lower() == ".py" else "//"
                    found = find_literals(text, target.name == "package.json", comment)
                    rows.extend({"file": given, "line": n, "key": k} for n, k in found)
                    if found:
                        files.append(given)
        if reason is not None:
            skipped.append({"file": given, "reason": reason})
            # an env file by name is never opened by anyone; any other skipped
            # file, a code file under a `.env*` folder too, may hold a literal
            # no one checked
            name = os.path.basename(given.replace("\\", "/"))
            if reason != "env-file" or not is_env_name(name):
                files.append(given)
    # `files` names every file the agent must not read, past the row cap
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
    # the env names `is_env_file` refuses to read; its key files are not env files
    if not is_env_name(os.path.basename(given.replace("\\", "/"))):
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
        match = ENV_ASSIGNMENT.match(line.strip())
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
