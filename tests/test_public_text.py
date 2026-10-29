"""The repo is public: its tracked files hold no personal path, ticket, plan
reference or secret.

Eval case data and the tests that build it name case, spec and user-story ids,
which the harness reads, so ids are checked only outside `tests/` and
`evals/`. Tests plant fake secrets to check redaction, so secrets are checked
outside `tests/`.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import List

REPO = Path(__file__).resolve().parent.parent
EVERYWHERE = {
    "personal path": re.compile(r"/Users/[A-Za-z]|/home/[a-z][a-z0-9_-]*/"),
    "ticket": re.compile(r"\bTX-\d+"),
    "plan reference": re.compile(r"\bspecs/\d{3}"),
}
OUTSIDE_TESTS = {
    "secret": re.compile(
        r"\bghp_[A-Za-z0-9]{20,}|\bsk-ant-[\w-]{10,}|\bAKIA[0-9A-Z]{16}"
    ),
}
OUTSIDE_DATA = {
    "plan id": re.compile(r"\b(?:FR|NFR|CAP|EV|US|TE)-\d"),
}


def _found(path: str, text: str) -> List[str]:
    checks = dict(EVERYWHERE)
    if not path.startswith("tests/"):
        checks.update(OUTSIDE_TESTS)
        if not path.startswith("evals/"):
            checks.update(OUTSIDE_DATA)
    return [
        f"{path}:{number}: {name}"
        for number, line in enumerate(text.split("\n"), start=1)
        for name, pattern in checks.items()
        if pattern.search(line)
    ]


def test_tracked_files_hold_nothing_internal() -> None:
    listed = subprocess.run(
        ["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True
    )
    found: List[str] = []
    for path in listed.stdout.splitlines():
        try:
            text = (REPO / path).read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue  # binary, or deleted in the working tree
        found += _found(path, text)
    assert found == []


def test_each_rule_finds_what_it_names() -> None:
    # built from parts, so this file passes its own scan
    assert _found("README.md", "see /" + "Users/someone/work") == [
        "README.md:1: personal path"
    ]
    assert _found("tools/x.py", "# TX" + "-1, specs" + "/001-x") == [
        "tools/x.py:1: ticket",
        "tools/x.py:1: plan reference",
    ]
    assert _found("plugin/a.md", "token ghp_" + "a" * 24) == ["plugin/a.md:1: secret"]
    assert _found("tools/m.py", 'if scenario == "US-7":') == ["tools/m.py:1: plan id"]
    assert _found("evals/cases/001/a.yaml", "user_story: US-7") == []
    assert _found("tests/t.py", 'KEY = "sk-ant-planted-key-0123456789"') == []
