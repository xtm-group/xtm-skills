"""Safety check of the text the plugin ships.

Dev tooling; never shipped. `check_shipped_text` reads every text file under
the plugin folder and returns `{"files": <count>, "findings": [...]}`: every
URL must be on `ALLOWED_URLS`, and a `claude mcp add` command that sends
`TX_TOKEN` must keep it in single quotes, so the shell never expands it onto
the command line. The CLI follows the shipped script contract: it prints that
value as one compact JSON line, or `{"error": "findings", ...}` and exit 1
when it has findings.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_SCRIPTS = Path(__file__).resolve().parents[2] / "plugin" / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from script_result import fail, ok, run  # noqa: E402

# Every URL the shipped text may hold, exactly. A change that ships a new
# public URL adds it here; nothing internal goes on this list.
ALLOWED_URLS = (
    "https://mcp.transifex.ai/mcp",
    "https://app.transifex.com",
    "https://app.transifex.com/",
    "https://app.transifex.com/user/settings/api/",
    "https://app.transifex.com/signup/",
    "https://help.transifex.com/",
    "https://www.transifex.com",
    "https://github.com/transifex/cli/releases",
    # bump with the version and SHA-256 in both jobs of plugin/skills/sync/references/ci.md
    "https://github.com/transifex/cli/releases/download/v1.6.17/tx-linux-amd64.tar.gz",
    "https://github.com/xtm-group/transifex-localization-skills/issues/new",
    "https://raw.githubusercontent.com/transifex/cli/master/install.sh",
    "https://rest.api.transifex.com",
    "https://rest.api.transifex.com/languages",
)

# a URL names a host; `https://[user@]host/...` in a docstring is a pattern
_URL = re.compile(r"(?:https?|wss?)://[A-Za-z0-9.-]+[^\s`'\"<>()\[\]{}]*", re.I)
_URL_END = ".,;:!?"
_ADD_COMMAND = "claude mcp add"
_TOKEN = ("$TX_TOKEN", "${TX_TOKEN}")


def _token_outside_single_quotes(command: str) -> bool:
    """Whether the shell would expand `TX_TOKEN` anywhere in `command`."""
    quote = ""
    index = 0
    while index < len(command):
        char = command[index]
        if quote == "'":
            if char == "'":
                quote = ""
        elif char == "\\":
            index += 1  # the next character is taken as written
        elif char in "'\"" and quote in ("", char):
            quote = "" if quote else char
        elif command.startswith(_TOKEN, index):
            return True
        index += 1
    return False


def check_shipped_text(root: Path) -> Dict[str, Any]:
    """Check every text file under `root` for URLs and the token header."""
    root = Path(root)
    findings: List[Dict[str, Any]] = []
    files = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file() or "__pycache__" in path.relative_to(root).parts:
            continue
        try:
            text = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue  # not text the plugin shows or runs as written
        files += 1
        shown = f"{root.name}/{path.relative_to(root).as_posix()}"
        for number, line in enumerate(text.split("\n"), start=1):
            for found in _URL.finditer(line):
                url = found.group().rstrip(_URL_END)
                if url not in ALLOWED_URLS:
                    findings.append(
                        {
                            "rule": "url-not-allowed",
                            "path": shown,
                            "line": number,
                            "message": f"URL not on the allowlist: {url}",
                        }
                    )
            start = line.find(_ADD_COMMAND)
            while start != -1:
                # a command in a code span ends at its closing backtick
                command = line[start:].split("`", 1)[0]
                if _token_outside_single_quotes(command):
                    findings.append(
                        {
                            "rule": "mcp-header-quoting",
                            "path": shown,
                            "line": number,
                            "message": "claude mcp add sends TX_TOKEN outside "
                            "single quotes",
                        }
                    )
                start = line.find(_ADD_COMMAND, start + len(_ADD_COMMAND))
    return {"files": files, "findings": findings}


def main(argv: Optional[List[str]] = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    result = check_shipped_text(Path(args[0] if args else "plugin"))
    if result["findings"]:
        fail("findings", **result)
    ok(result)


if __name__ == "__main__":
    run(main)
