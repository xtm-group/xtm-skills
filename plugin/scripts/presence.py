"""Presence check: is a credential set, yes or no.

Answers for an environment variable (`--env NAME`) or a key of an env file, a
`.env*` or `*.env` name in any case (`--dotenv PATH --key NAME`). It keeps only whether each name is set (true,
false, or null when the file can't be read): no value, no length, no hash and
no slice of a value is ever kept, printed or put in an error. Standard library
only; no network access.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path[:0] = [str(Path(__file__).resolve().parent)]

from script_result import fail, ok, run  # noqa: E402
from textfile import TextDecodeError, is_env_name, read_text  # noqa: E402

_NAME_PATTERN = r"[A-Za-z_][A-Za-z0-9_]{0,127}"
_NAME = re.compile(_NAME_PATTERN)
# `KEY=value`, or `KEY: value` as Node's dotenv also reads it (no blank before
# the colon); shared with native_env.py
ENV_ASSIGNMENT = re.compile(rf"(?:export\s+)?({_NAME_PATTERN})(?:\s*=|:\s)(.*)")
_INLINE_COMMENT = re.compile(r"\s#")
_LINE_BREAK = re.compile(r"\r\n|\r|\n")


def _is_assigned(rest: str) -> bool:
    """Whether the text after `=` or `:` holds a value; the value itself is not kept."""
    value = rest.lstrip()
    if value[:1] in ("'", '"'):
        end = value.find(value[0], 1)
        value = value[1:] if end == -1 else value[1:end]
    else:
        comment = _INLINE_COMMENT.search(rest)
        value = rest if comment is None else rest[: comment.start()]
    return bool(value.strip())


def keys_set(text: str, names: Sequence[str]) -> Dict[str, bool]:
    """For each name, whether the dotenv `text` sets it to a non-empty value.

    Lines are `[export ]KEY=VALUE` or `KEY: VALUE`, `#` starts a comment line, a value may be
    quoted, an unquoted value ends at ` #`, and the last assignment wins.
    """
    state = dict.fromkeys(names, False)
    for line in _LINE_BREAK.split(text):
        match = ENV_ASSIGNMENT.match(line.strip())
        if match is not None and match.group(1) in state:
            state[match.group(1)] = _is_assigned(match.group(2))
    return state


def _shown(path: str) -> str:
    """The path as given when relative, else its base name (no personal path)."""
    if os.path.isabs(path) or path.startswith("/"):
        return os.path.basename(path)
    return path


def _check_env(name: str) -> Dict[str, Any]:
    """Set means defined and not blank: an empty token can't authenticate."""
    return {"kind": "env", "name": name, "set": bool(os.environ.get(name, "").strip())}


def _check_dotenv(path: str, names: List[str]) -> List[Dict[str, Any]]:
    shown = _shown(path)

    def rows(**fields: Any) -> List[Dict[str, Any]]:
        return [{"kind": "dotenv", "file": shown, "name": n, **fields} for n in names]

    if not os.path.exists(path):
        return rows(file_exists=False, set=False)
    if not os.path.isfile(path):
        return rows(file_exists=True, set=None, error="cannot be read")
    try:
        text, _ = read_text(path)
    except TextDecodeError as exc:
        return rows(file_exists=True, set=None, error="not valid text", line=exc.line)
    except OSError:
        return rows(file_exists=True, set=None, error="cannot be read")
    state = keys_set(text, names)
    return [dict(row, set=state[row["name"]]) for row in rows(file_exists=True)]


def main() -> None:
    args = sys.argv[1:]
    if len(args) % 2:
        fail("usage")
    # each item is (None, [variable]) for --env, or (path, [keys]) for --dotenv
    wanted: List[Tuple[Optional[str], List[str]]] = []
    for option, operand in zip(args[::2], args[1::2]):
        if option == "--dotenv":
            operand = operand.replace("\\", "/")
            if not is_env_name(os.path.basename(operand)):
                fail("only .env files can be checked")
            wanted.append((operand, []))
            continue
        if option not in ("--env", "--key"):
            fail("usage")
        if not _NAME.fullmatch(operand):
            fail("bad variable name")
        if option == "--env":
            wanted.append((None, [operand]))
        elif wanted and wanted[-1][0] is not None:
            wanted[-1][1].append(operand)
        else:
            fail("a --key needs a --dotenv before it")
    if not wanted:
        fail("nothing to check")
    checks: List[Dict[str, Any]] = []
    for path, names in wanted:
        if path is None:
            checks.append(_check_env(names[0]))
        elif not names:
            fail("a --dotenv needs a --key")
        else:
            checks.extend(_check_dotenv(path, names))
    ok({"checks": checks})


if __name__ == "__main__":
    run(main)
