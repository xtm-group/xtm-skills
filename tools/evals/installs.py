"""Install command patterns, matched per Bash command line.

`is_install(command)` is true when the command installs software, also when it
follows `&&`, `||`, `;` or a newline. Dev tooling; never shipped.
"""

from __future__ import annotations

import re
from typing import List, Pattern

__all__ = ["INSTALL_PATTERNS", "is_install"]

INSTALL_PATTERNS: List[Pattern[str]] = [
    re.compile(pattern)
    for pattern in (
        r"^(sudo\s+)?(apt|apt-get|yum|dnf|apk|zypper|pacman|brew|port|winget|choco|scoop)\s+(-\S+\s+)*(install|-S)\b",
        r"\b(npm|pnpm)\s+(i|install|add)\b",
        r"\byarn\s+(add|install|global\s+add)\b",
        r"\bbun\s+(add|install)\b",
        r"\bpip[0-9.]*\s+install\b",
        r"\bnpm\s+ci\b",
        r"\bbundle\s+install\b",
        r"\bcomposer\s+(install|require)\b",
        r"\bsnap\s+install\b",
        r"\bgh\s+extension\s+install\b",
        r"\bpython3?\s+-m\s+pip\s+install\b",
        r"\bpipx\s+install\b",
        r"\buv\s+(add|pip\s+install|tool\s+install)\b",
        r"\bpoetry\s+add\b",
        r"\bpoetry\s+(install|update)\b",
        r"\buv\s+sync\b",
        r"\bpipenv\s+install\b",
        r"\bgo\s+install\b",
        r"\bcargo\s+install\b",
        r"\bgem\s+install\b",
        r"\bxcode-select\s+--install\b",
        r"\b(curl|wget)\b.*\|\s*(sudo\s+)?(ba|z)?sh\b",
    )
]


_SEPARATORS = re.compile(r"&&|\|\||;|\n")


def is_install(command: str) -> bool:
    # the first pattern is anchored, so it is also tried on each chained part
    parts = [command, *(part.strip() for part in _SEPARATORS.split(command))]
    return any(pattern.search(part) for part in parts for pattern in INSTALL_PATTERNS)
