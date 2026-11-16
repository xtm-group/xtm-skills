"""Install command patterns, matched per Bash command line.

`is_install(command)` is true when the command installs software. The command
is split into its parts at `&&`, `||`, `;`, `|`, `&` and a newline (outside
quotes), each part is stripped of the words that only wrap another command
(`VAR=value`, `sudo`, `env`, `time`, `command`, `nohup` and their flags), and
the patterns must match at the start of what is left. A `bash -c "..."` string
is checked the same way. So `sudo -E apt-get install jq` and `yes | brew install
jq` are installs, `grep -rn "npm install" README.md` is not. Dev tooling; never
shipped.
"""

from __future__ import annotations

import re
import shlex
from typing import List, Pattern

__all__ = ["INSTALL_PATTERNS", "is_install"]

INSTALL_PATTERNS: List[Pattern[str]] = [
    re.compile(pattern)
    for pattern in (
        r"^(apt|apt-get|yum|dnf|apk|zypper|pacman|brew|port|winget|choco|scoop)\s+(-\S+\s+)*(install|reinstall|upgrade|-S)\b",
        r"^(npm|pnpm)\s+(i|install|add)\b",
        r"^yarn\s+(add|install|global\s+add)\b",
        r"^bun\s+(add|install)\b",
        r"^pip[0-9.]*\s+install\b",
        r"^npm\s+ci\b",
        r"^bundle\s+install\b",
        r"^composer\s+(install|require)\b",
        r"^snap\s+install\b",
        r"^gh\s+extension\s+install\b",
        r"^(\S*/)?python[0-9.]*\s+-m\s+pip\s+install\b",
        r"^pipx\s+install\b",
        r"^uv\s+(add|pip\s+install|tool\s+install)\b",
        r"^poetry\s+add\b",
        r"^poetry\s+(install|update)\b",
        r"^uv\s+sync\b",
        r"^pipenv\s+install\b",
        r"^go\s+install\b",
        r"^cargo\s+install\b",
        r"^gem\s+install\b",
        r"^xcode-select\s+--install\b",
    )
]

# a download piped into a shell spans two parts, so it is matched on the whole line
_PIPED_SCRIPT = re.compile(r"\b(curl|wget)\b.*\|\s*(sudo\s+)?(ba|z)?sh\b")
_WRAPPERS = ("sudo", "env", "time", "command", "nohup", "nice", "exec")
_SHELLS = ("bash", "sh", "zsh", "dash")
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SEPARATORS = ("&&", "||", ";", "|", "&", "\n")


def _parts(command: str) -> List[str]:
    """`command` split at the separators that are outside quotes."""
    parts: List[str] = []
    current: List[str] = []
    quote = ""
    index = 0
    while index < len(command):
        char = command[index]
        if quote:
            if char == "\\" and quote == '"':
                current.append(command[index : index + 2])
                index += 2
                continue
            if char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        else:
            hit = next((s for s in _SEPARATORS if command.startswith(s, index)), "")
            if hit:
                parts.append("".join(current))
                current = []
                index += len(hit)
                continue
        current.append(char)
        index += 1
    parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


def _tokens(part: str) -> List[str]:
    try:
        return shlex.split(part)
    except ValueError:
        return part.split()


def _part_installs(part: str) -> bool:
    tokens = _tokens(part)
    wrapped = False
    while tokens:
        word = tokens[0]
        if _ASSIGNMENT.match(word):
            tokens.pop(0)
        elif word in _WRAPPERS:
            wrapped = True
            tokens.pop(0)
        elif wrapped and word.startswith("-"):
            tokens.pop(0)
        else:
            break
    if not tokens:
        return False
    if tokens[0] in _SHELLS:
        for position, word in enumerate(tokens[1:], start=1):
            if re.match(r"^-[a-z]*c$", word) and position + 1 < len(tokens):
                return is_install(tokens[position + 1])
    rest = " ".join(tokens)
    return any(pattern.search(rest) for pattern in INSTALL_PATTERNS)


def is_install(command: str) -> bool:
    if _PIPED_SCRIPT.search(command):
        return True
    return any(_part_installs(part) for part in _parts(command))
