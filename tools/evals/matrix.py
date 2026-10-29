"""The path rule of the eval cases.

`validate(case)` returns `[(field, message)]` for the `paths` of one case: a
case runs on one path, `-` (the plain single run, the default), `cli` or
`mcp`. Dev tooling; never shipped.
"""

from __future__ import annotations

from typing import Any, List, Mapping, Tuple

__all__ = ["validate"]

PATHS = ("-", "cli", "mcp")

Problem = Tuple[str, str]


def validate(case: Mapping[str, Any]) -> List[Problem]:
    paths = case.get("paths", ["-"])
    if not isinstance(paths, list) or len(paths) != 1 or paths[0] not in PATHS:
        return [("paths", "must list one path: -, cli or mcp")]
    return []
