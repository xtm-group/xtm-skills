"""Write `plugin/scripts/language_codes.py` from the public Transifex API.

Dev tooling; never shipped. Run it by hand, once, from the repo root:

    uv run python tools/gen_language_codes.py

It calls `GET https://rest.api.transifex.com/languages` once. The endpoint has no
pagination, so one response holds every language; if a `links.next` ever
appears the script stops and writes nothing. Only each entry's `code` is used,
kept exactly as the API returns it (`az@Arab`, `sr@latin`).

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
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, List, Mapping, NoReturn, Optional, Sequence, TextIO

URL = "https://rest.api.transifex.com/languages"
TOKEN_VARIABLE = "TRANSIFEX_API_TOKEN"
DEFAULT_OUTPUT = (
    Path(__file__).resolve().parents[1] / "plugin" / "scripts" / "language_codes.py"
)
TIMEOUT_SECONDS = 60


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


def render(codes: Sequence[str], date: str) -> str:
    """Return the text of `language_codes.py` for these codes."""
    lines = [
        "# Transifex language codes, exactly as the API returns them (`az@Arab` and",
        "# `sr@latin` included).",
        "# Source: the public Transifex API language list (GET " + URL + ").",
        "# Generated on " + date + ". Do not edit by hand:",
        "# regenerate it from the source above.",
        "# Static data: nothing is fetched at run time.",
        "",
        "from typing import FrozenSet, Tuple",
        "",
        "CODES: Tuple[str, ...] = (",
    ]
    for code in sorted(set(codes)):
        lines.append("    " + json.dumps(code) + ",")
    lines.append(")")
    lines.append("")
    lines.append("LANGUAGE_CODES: FrozenSet[str] = frozenset(CODES)")
    return "\n".join(lines) + "\n"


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
        help="file to write (default: plugin/scripts/language_codes.py)",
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
        write_atomic(target, render(codes, date))
    except GeneratorError as error:
        err.write("Error: " + str(error) + "\n")
        return 1
    except OSError:
        err.write("Error: could not write " + str(target) + ".\n")
        return 1
    out.write("Wrote " + str(len(codes)) + " language codes to " + str(target) + ".\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
