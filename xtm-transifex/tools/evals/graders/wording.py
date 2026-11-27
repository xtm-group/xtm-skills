"""`wording` grader, always on: each scripted reply answered a message its `when` matches.

The session still sends a reply that does not approve to a reworded question
(`question`), so a reworded line fails this one check and the rest of the case
runs. An approving reply goes only to the message its `when` matches.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

from checks.frontmatter import lines_outside_fences

from evals.graders.base import GraderResult, Run, fail, ok

__all__ = ["check", "question"]

KIND = "wording"
LINK = re.compile(r"https?://\S+")


def question(message: str) -> str:
    """The message's last line outside code blocks when it asks (`?` or `yes / no`), else empty."""
    lines = [line.strip() for _, line in lines_outside_fences(message)]
    lines = [line for line in lines if line]
    last = lines[-1] if lines else ""
    asks = "?" in LINK.sub("", last) or "yes / no" in last
    return last if asks else ""


def check(record: Mapping[str, Any], spec: Mapping[str, Any], run: Run) -> GraderResult:
    turns = list(record.get("turns") or [])
    missed = [
        f"message {turn.get('message_index')} '{turn['when']}' answered "
        f"{question(str(before.get('last_message', '')))!r}"
        for before, turn in zip(turns, turns[1:])
        if not re.search(str(turn.get("when", "")), str(before.get("last_message", "")))
    ]
    if missed:
        return fail(KIND, "; ".join(missed))
    return ok(KIND)
