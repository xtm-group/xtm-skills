"""`text` grader: the text shown to the developer (assistant text blocks).

`contains` and `not_contains` compare both sides normalised: no `*` or
backticks, straight quotes, one space for each run of white space; so a fixed
line passes in bold or code style, and a word wrapped onto a new line still
counts.
"""

from __future__ import annotations

import re
from typing import Any, List, Mapping

from evals.graders.base import GraderResult, Run, fail, ok, turn_text

__all__ = ["check", "texts"]

KIND = "text"
QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})


def normalised(text: str) -> str:
    return " ".join(re.sub(r"[*`]", "", text).translate(QUOTES).split())


def texts(record: Mapping[str, Any], which: Any) -> List[str]:
    turns = list(record.get("turns") or [])
    if which == "last":
        turns = turns[-1:]
    elif isinstance(which, int) and not isinstance(which, bool):
        turns = turns[which : which + 1] if 0 <= which < len(turns) else []
    return [turn_text(t) for t in turns]


def check(record: Mapping[str, Any], spec: Mapping[str, Any], run: Run) -> GraderResult:
    modes = [key for key in ("contains", "not_contains", "matches") if key in spec]
    if len(modes) != 1:
        return fail(KIND, "text needs one of contains, not_contains and matches")
    which = spec.get("turn", "any")
    text = "\n".join(texts(record, which))
    scope = "the text shown" if which == "any" else f"the text of turn {which}"
    mode = modes[0]
    wanted = str(spec[mode])
    found = mode != "matches" and normalised(wanted) in normalised(text)
    if mode == "contains":
        if not found:
            return fail(KIND, f"{scope} does not contain {wanted!r}")
    elif mode == "not_contains":
        if found:
            return fail(KIND, f"{scope} contains {wanted!r}")
    else:
        try:
            matched = re.search(wanted, text)
        except re.error as err:
            return fail(KIND, f"pattern {wanted} does not compile: {err}")
        if not matched:
            return fail(KIND, f"{scope} does not match {wanted}")
    return ok(KIND)
