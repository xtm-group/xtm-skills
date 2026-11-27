"""Each note, instruction or limit a context-notes case grades as added is a key
the notes listing offers for its fixture, so the case can pass."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterator, Tuple

import locale_check
import pytest
import yaml

from evals import stubstate

ROOT = Path(__file__).resolve().parents[2]
CASES = sorted(
    path
    for path in (ROOT / "evals" / "cases" / "localization-context").glob("*.yaml")
    if not path.stem.startswith("screenshots-")
)
KINDS = {"developer_comment": "need_note", "instructions": "need_note"}
STRING = re.compile(r"strings\[key=([^\]]+)\]\.(instructions|character_limit)")


def added(case: Dict[str, Any], fixture: Path) -> Iterator[Tuple[str, str]]:
    """The (list, key) pairs the graders expect to gain a value."""
    for grader in case["graders"]:
        found = STRING.search(grader.get("query", ""))
        if found:
            yield KINDS.get(found[2], "need_limit"), found[1]
        elif grader["type"] == "file_content" and "path" in grader:
            key, _, field = grader["path"].rpartition(".")
            if field in ("developer_comment", "character_limit"):
                data = json.loads((fixture / grader["file"]).read_text("utf-8"))
                try:
                    stubstate.query(data, grader["path"])
                except stubstate.QueryError:
                    yield KINDS.get(field, "need_limit"), key


@pytest.mark.parametrize("path", CASES, ids=lambda path: path.stem)
def test_a_case_grades_only_keys_the_listing_offers(path: Path) -> None:
    case = yaml.safe_load(path.read_text("utf-8"))
    fixture = ROOT / "evals" / "fixtures" / case["fixture"]
    found = locale_check.inputs(fixture)
    files = [f.path for f in found.files if f.role == locale_check.SOURCE]
    listing = locale_check.list_notes(fixture, found, files)["files"][0]
    missing = [
        (name, key) for name, key in added(case, fixture) if key not in listing[name]
    ]
    assert missing == []
