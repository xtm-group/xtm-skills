"""`skills` grader: which skills the session started, and in what order.

A skill starts with a `Skill` tool call or with a `Read` of its `SKILL.md`.
Names are as the host shows them (`<plugin>:<skill>`); a `Read` takes its
plugin prefix from the skills of the session's init event.

With `turn`, only the skills started in that turn count, so a skill started
again by a later request shows there; a turn the run didn't reach fails.
"""

from __future__ import annotations

import re
from typing import Any, List, Mapping, Optional

from evals.graders.base import GraderResult, Run, fail, ok, tool_uses

__all__ = ["check", "started"]

KIND = "skills"
SKILL_FILE = re.compile(r"(?:^|[/\\])skills[/\\]([^/\\]+)[/\\]SKILL\.md$")


def started(record: Mapping[str, Any], turn: Optional[int] = None) -> List[str]:
    """Skills in the order they first started, in the whole run or in one turn."""
    known = [str(n) for n in (record.get("init") or {}).get("skills") or []]
    names: List[str] = []
    for use in tool_uses(record):
        if turn is not None and use["turn"] != turn:
            continue
        name = ""
        if use["name"] == "Skill":
            name = str((use["input"] or {}).get("skill", ""))
        elif use["name"] == "Read":
            found = SKILL_FILE.search(str((use["input"] or {}).get("file_path", "")))
            if found:
                match = [n for n in known if n.endswith(":" + found.group(1))]
                name = match[0] if match else ""
        if name and ":" not in name:
            # a Skill call may name the skill without its plugin
            match = [n for n in known if n.endswith(":" + name)]
            name = match[0] if len(match) == 1 else name
        if name and name not in names:
            names.append(name)
    return names


def _in_order(wanted: List[str], seen: List[str]) -> bool:
    position = 0
    for name in seen:
        if position < len(wanted) and name == wanted[position]:
            position += 1
    return position == len(wanted)


def check(record: Mapping[str, Any], spec: Mapping[str, Any], run: Run) -> GraderResult:
    if not any(key in spec for key in ("first", "order", "not_started")):
        return fail(KIND, "skills needs first, order or not_started")
    turn = spec.get("turn")
    turns = [t.get("index", n) for n, t in enumerate(record.get("turns") or [])]
    if turn is not None and turn not in turns:
        return fail(KIND, f"the run has no turn {turn}")
    seen = started(record, turn)
    shown = ", ".join(seen) or "none"
    where = "" if turn is None else f" in turn {turn}"
    if "first" in spec:
        wanted = str(spec["first"])
        if not seen or seen[0] != wanted:
            first = seen[0] if seen else "none"
            return fail(
                KIND, f"expected {wanted} first{where}, the first skill was {first}"
            )
    if "order" in spec:
        order = [str(n) for n in spec["order"]]
        if not _in_order(order, seen):
            return fail(
                KIND,
                f"expected skills in the order {', '.join(order)}{where}; "
                f"started: {shown}",
            )
    if "not_started" in spec:
        for name in spec["not_started"]:
            if str(name) in seen:
                return fail(KIND, f"skill {name} started{where}, it should not have")
    return ok(KIND)
