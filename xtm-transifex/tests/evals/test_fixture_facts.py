"""Every fixture has a note, and the facts it lists hold."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List

import pytest

from evals import facts

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "evals" / "fixtures"
WITH_MANIFEST = sorted(p.parent.name for p in FIXTURES.glob("*/_fixture.json"))


@pytest.mark.parametrize("name", WITH_MANIFEST)
def test_every_fixture_has_a_note_and_its_facts_hold(name: str) -> None:
    result = facts.check(name)
    assert result["failed"] == [], f"fixture {name}: {result['failed']}"


# Temp fixtures

APP = {
    "package.json": json.dumps({"dependencies": {"react": "1", "react-intl": "1"}}),
    "src/App.jsx": 'const a = 1;\nconst title = "Hello there";\n<p>Plain text</p>\n',
    "src/locales/en.json": '{\n  "a": "A"\n}\n',
}
STATE = {
    "connection": {
        "configured": True,
        "authorized": True,
        "interactive_sign_in": True,
        "token_valid": True,
    },
    "user": {"username": "eval-user"},
    "organizations": [
        {
            "slug": "eval-org",
            "name": "Eval Org",
            "projects": [
                {"slug": "one", "name": "One"},
                {"slug": "two", "name": "Two"},
            ],
        }
    ],
}
FACTS: List[Dict[str, Any]] = [
    {
        "id": "title",
        "kind": "literal_at",
        "file": "src/App.jsx",
        "line": 2,
        "text": "Hello there",
    },
    {
        "id": "jsx",
        "kind": "literal_at",
        "file": "src/App.jsx",
        "line": 3,
        "text": "Plain text",
    },
    {
        "id": "one-locale",
        "kind": "no_files",
        "globs": ["src/locales/*.json"],
        "except": ["src/locales/en.json"],
    },
    {
        "id": "deps",
        "kind": "dependencies",
        "file": "package.json",
        "has": ["react-intl"],
        "lacks": ["i18next"],
    },
    {
        "id": "two-projects",
        "kind": "stub",
        "query": "organizations[slug=eval-org].projects",
        "count": 2,
    },
    {"id": "one-commit", "kind": "commits", "count": 1},
]


def _root(tmp_path: Path, manifest: Dict[str, Any], name: str = "app") -> Path:
    root = tmp_path / "root"
    folder = root / "evals" / "fixtures" / name
    for rel, text in APP.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_text(text, encoding="utf-8")
    (folder / "_fixture.json").write_text(json.dumps(manifest), encoding="utf-8")
    states = root / "evals" / "stub-states"
    states.mkdir(parents=True, exist_ok=True)
    (states / f"{name}.json").write_text(json.dumps(STATE), encoding="utf-8")
    return root


def test_a_temp_fixture_whose_facts_hold_passes(tmp_path: Path) -> None:
    root = _root(tmp_path, {"note": ["n"], "facts": FACTS})
    result = facts.check("app", root=root)
    assert result == {"fixture": "app", "note": True, "facts": 6, "failed": []}


@pytest.mark.parametrize("manifest", [{}, {"note": []}, {"note": ""}, {"note": ["  "]}])
def test_no_note_or_an_empty_one_fails_naming_the_fixture(
    tmp_path: Path, manifest: Dict[str, Any]
) -> None:
    result = facts.check("app", root=_root(tmp_path, manifest))
    assert result["note"] is False
    assert result["failed"][0]["message"] == "fixture app has no note"


def _break(root: Path, change: str) -> None:
    folder = root / "evals" / "fixtures" / "app"
    if change == "line":
        path = folder / "src" / "App.jsx"
        path.write_text("\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
    elif change == "locale":
        (folder / "src" / "locales" / "fr.json").write_text("{}\n", encoding="utf-8")
    elif change == "dependency":
        (folder / "package.json").write_text(
            json.dumps(
                {"dependencies": {"react": "1", "react-intl": "1", "i18next": "1"}}
            ),
            encoding="utf-8",
        )
    elif change == "project":
        state = json.loads(json.dumps(STATE))
        state["organizations"][0]["projects"].append({"slug": "three", "name": "Three"})
        (root / "evals" / "stub-states" / "app.json").write_text(
            json.dumps(state), encoding="utf-8"
        )


@pytest.mark.parametrize(
    ("change", "fact"),
    [
        ("line", "title"),
        ("locale", "one-locale"),
        ("dependency", "deps"),
        ("project", "two-projects"),
    ],
)
def test_one_targeted_change_fails_naming_the_fact(
    tmp_path: Path, change: str, fact: str
) -> None:
    root = _root(tmp_path, {"note": ["n"], "facts": FACTS})
    _break(root, change)
    result = facts.check("app", root=root)
    assert fact in [f["id"] for f in result["failed"]]
    assert all("app" in f["message"] for f in result["failed"])


def test_an_unknown_fact_kind_fails_naming_it(tmp_path: Path) -> None:
    root = _root(
        tmp_path, {"note": ["n"], "facts": [{"id": "x", "kind": "plural_broken"}]}
    )
    (failed,) = facts.check("app", root=root)["failed"]
    assert failed["id"] == "x" and "plural_broken" in failed["message"]


def test_a_fixture_on_a_base_needs_its_own_note_and_skips_the_bases_facts(
    tmp_path: Path,
) -> None:
    broken = [{"id": "base-only", "kind": "commits", "count": 5}]
    root = _root(tmp_path, {"note": ["base"], "facts": broken}, name="base")
    child = root / "evals" / "fixtures" / "child"
    child.mkdir()
    (child / "_fixture.json").write_text(json.dumps({"base": "base"}), encoding="utf-8")
    shutil.copy(
        root / "evals" / "stub-states" / "base.json",
        root / "evals" / "stub-states" / "child.json",
    )
    result = facts.check("child", root=root)
    assert result["note"] is False
    assert [f["message"] for f in result["failed"]] == ["fixture child has no note"]


def test_a_fixture_that_cant_be_built_fails_instead_of_crashing(
    tmp_path: Path,
) -> None:
    root = _root(tmp_path, {"note": ["n"], "facts": FACTS, "times": {"*": "soon"}})
    (failed,) = facts.check("app", root=root)["failed"]
    assert failed["id"] == "build"
    assert "fixture app" in failed["message"] and "soon" in failed["message"]
