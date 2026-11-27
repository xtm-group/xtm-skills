"""Write the generated part of `plugin/scripts/languages.py` from the Transifex API.

Dev tooling; never shipped. Run it by hand, once, from the repo root:

    uv run python tools/gen_languages.py

Only the block between the `BEGIN` and `END` marker lines is rewritten; the
hand-written helpers around it stay as they are. A file without both markers is
left untouched.

It calls `GET https://rest.api.transifex.com/languages` once. The endpoint has no
pagination, so one response holds every language; if a `links.next` ever
appears the script stops and writes nothing. Each entry's `code` is kept exactly as
the API returns it (`az@Arab`, `sr@latin`). Its `plural_rules` keys and
`plural_equation` give the plural categories and the gettext equation; a language
whose plural data is missing or odd (an unknown category, no `other`, no valid equation)
gets none and is left out of the plural tables.

The API token is read only from the `TRANSIFEX_API_TOKEN` environment variable.
There is no token argument, and the token is never printed or written to the
output file or to an error message. An HTTP error reports its status only.
The output file is written to a temporary file and then moved into place, so a
failed run leaves nothing behind.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    List,
    Mapping,
    NoReturn,
    Optional,
    Sequence,
    TextIO,
    Tuple,
)

URL = "https://rest.api.transifex.com/languages"
TOKEN_VARIABLE = "TRANSIFEX_API_TOKEN"
DEFAULT_OUTPUT = (
    Path(__file__).resolve().parents[1] / "plugin" / "scripts" / "languages.py"
)
BEGIN = "# BEGIN GENERATED: the Transifex API language list"
END = "# END GENERATED"
TIMEOUT_SECONDS = 60
PLURAL_ORDER = ("zero", "one", "two", "few", "many", "other")
# What a gettext plural equation is made of: `n`, numbers and C operators.
_EQUATION = re.compile(r"[n0-9\s%!=<>&|?:()+\-*/]+")

Plurals = Mapping[str, Tuple[Tuple[str, ...], str]]


class GeneratorError(Exception):
    """A failure whose message is safe to print (it never holds the token)."""


def parse_codes(payload: Any) -> List[str]:
    """Return the sorted, unique language codes of a `/languages` response."""
    if not isinstance(payload, dict):
        raise GeneratorError("The response is not a JSON object.")
    links = payload.get("links")
    if isinstance(links, dict) and links.get("next"):
        raise GeneratorError(
            "The response has links.next, but this endpoint is expected to return "
            "every language in one response. Nothing was written."
        )
    data = payload.get("data")
    if not isinstance(data, list) or not data:
        raise GeneratorError("The response has no `data` list of languages.")
    codes = set()
    for entry in data:
        attributes = entry.get("attributes") if isinstance(entry, dict) else None
        code = attributes.get("code") if isinstance(attributes, dict) else None
        if not isinstance(code, str) or not code:
            raise GeneratorError("A language entry has no `attributes.code` string.")
        codes.add(code)
    return sorted(codes)


def valid_equation(equation: str) -> bool:
    """True for an equation of `n`, numbers and C operators with balanced parentheses.

    The API returns a few that are not (a stray `)`, CLDR words such as `mod` and
    `in`); a language with one is left out of the plural tables.
    """
    if not _EQUATION.fullmatch(equation):
        return False
    depth = 0
    for char in equation:
        depth += (char == "(") - (char == ")")
        if depth < 0:
            return False
    return depth == 0


def parse_plurals(payload: Any) -> Dict[str, Tuple[Tuple[str, ...], str]]:
    """Return `{code: (categories, equation)}` for the languages with usable plural data.

    The categories are the keys of `plural_rules` in the fixed order `zero`, `one`,
    `two`, `few`, `many`, `other`; the equation is `plural_equation`. A language
    with a category outside those six, no `other`, or no valid equation is left out.
    """
    result: Dict[str, Tuple[Tuple[str, ...], str]] = {}
    data = payload.get("data") if isinstance(payload, dict) else None
    for entry in data if isinstance(data, list) else []:
        attributes = entry.get("attributes") if isinstance(entry, dict) else None
        if not isinstance(attributes, dict):
            continue
        code = attributes.get("code")
        rules = attributes.get("plural_rules")
        equation = attributes.get("plural_equation")
        if not (isinstance(code, str) and code and isinstance(rules, dict)):
            continue
        if not (isinstance(equation, str) and valid_equation(equation.strip())):
            continue
        if not set(rules) <= set(PLURAL_ORDER) or "other" not in rules:
            continue
        categories = tuple(name for name in PLURAL_ORDER if name in rules)
        result[code] = (categories, equation.strip())
    return dict(sorted(result.items()))


def _tuple(values: Sequence[str]) -> str:
    inner = ", ".join(json.dumps(value) for value in values)
    return "(" + inner + ("," if len(values) == 1 else "") + ")"


def render(codes: Sequence[str], date: str, plurals: Optional[Plurals] = None) -> str:
    """Return the generated block of `languages.py` for these codes and plural data."""
    plurals = plurals or {}
    lines = [
        "# Transifex language codes, exactly as the API returns them (`az@Arab` and",
        "# `sr@latin` included).",
        "# Source: the Transifex API language list (GET " + URL + ").",
        "# Generated on "
        + date
        + ". Do not edit by hand: regenerate it from the source",
        "# above (the endpoint needs an API token; it is not public).",
        "# Plural categories and equations are the API's, for the languages it gives them for.",
        "# Static data: nothing is fetched at run time.",
        "",
        "CODES: Tuple[str, ...] = (",
    ]
    for code in sorted(set(codes)):
        lines.append("    " + json.dumps(code) + ",")
    lines.append(")")
    lines.append("")
    lines.append("LANGUAGE_CODES: FrozenSet[str] = frozenset(CODES)")
    lines.append("")
    lines.append(
        "# Plural categories per language, in the order zero, one, two, few, many, other."
    )
    lines.append("PLURAL_CATEGORIES: Dict[str, Tuple[str, ...]] = {")
    for code in sorted(plurals):
        lines.append("    " + json.dumps(code) + ": " + _tuple(plurals[code][0]) + ",")
    lines.append("}")
    lines.append("")
    lines.append(
        "# The gettext plural equation per language (`plural=` of Plural-Forms)."
    )
    lines.append("PLURAL_EQUATIONS: Dict[str, str] = {")
    for code in sorted(plurals):
        lines.append(
            "    " + json.dumps(code) + ": " + json.dumps(plurals[code][1]) + ","
        )
    lines.append("}")
    return "\n".join(lines) + "\n"


def splice(text: str, block: str) -> str:
    """`text` with the lines between its `BEGIN` and `END` markers replaced by `block`."""
    start = text.find(BEGIN + "\n")
    end = text.find(END, start + 1) if start >= 0 else -1
    if start < 0 or end < 0:
        raise GeneratorError(
            "The output file has no " + BEGIN + " and " + END + " lines. "
            "Nothing was written."
        )
    return text[: start + len(BEGIN) + 1] + block + text[end:]


def fetch(token: str, opener: Callable[..., Any]) -> Any:
    """Call the endpoint once and return the parsed JSON body."""
    request = urllib.request.Request(
        URL,
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.api+json",
        },
        method="GET",
    )
    try:
        response = opener(request, timeout=TIMEOUT_SECONDS)
        try:
            body = response.read()
        finally:
            close = getattr(response, "close", None)
            if close is not None:
                close()
    except urllib.error.HTTPError as error:
        raise GeneratorError(
            "The API answered with HTTP status " + str(error.code) + "."
        ) from None
    except (urllib.error.URLError, OSError):
        raise GeneratorError("Could not reach the API.") from None
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise GeneratorError("The response is not valid JSON.") from None


def write_atomic(path: Path, text: str) -> None:
    """Write `text` to `path` through a temporary file in the same folder."""
    handle, name = tempfile.mkstemp(
        dir=str(path.parent), prefix=path.name + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.chmod(name, 0o644)  # mkstemp makes the file 0600
        os.replace(name, str(path))
    except BaseException:
        try:
            os.unlink(name)
        except OSError:
            pass
        raise


class _Parser(argparse.ArgumentParser):
    """Rejects bad arguments without echoing them (one could be a token)."""

    def __init__(self, err: TextIO, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._err = err

    def error(self, message: str) -> NoReturn:
        self._err.write("Error: invalid arguments; run with --help.\n")
        sys.exit(2)


def main(
    argv: Optional[Sequence[str]] = None,
    env: Optional[Mapping[str, str]] = None,
    opener: Optional[Callable[..., Any]] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    today: Optional[str] = None,
) -> int:
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    environment = os.environ if env is None else env
    parser = _Parser(
        err,
        description="Write the shipped language-code list from the Transifex API.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="file to write (default: plugin/scripts/languages.py)",
    )
    args = parser.parse_args(argv)
    token = environment.get(TOKEN_VARIABLE, "").strip()
    if not token:
        err.write(
            "Set the environment variable "
            + TOKEN_VARIABLE
            + " to a Transifex API token and run again.\n"
        )
        return 1
    date = today if today is not None else datetime.date.today().isoformat()
    target = Path(args.output)
    try:
        payload = fetch(token, opener if opener is not None else urllib.request.urlopen)
        codes = parse_codes(payload)
        plurals = parse_plurals(payload)
        current = target.read_text(encoding="utf-8")
        write_atomic(target, splice(current, render(codes, date, plurals)))
    except GeneratorError as error:
        err.write("Error: " + str(error) + "\n")
        return 1
    except OSError:
        err.write("Error: could not read or write " + str(target) + ".\n")
        return 1
    out.write(
        "Wrote "
        + str(len(codes))
        + " language codes and "
        + str(len(plurals))
        + " plural rules to "
        + str(target)
        + ".\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
