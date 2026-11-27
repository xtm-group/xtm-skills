"""Tests for the language counts of the two stats stub tools."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest
from evals.stubs import server, transifex_read, transifex_stats

ROOT = Path(__file__).resolve().parents[2]
LINKED = ROOT / "evals" / "stub-states" / "shop-linked.json"
# The language stats fields of the Transifex MCP server, in its order
SERVER_FIELDS = [
    "language",
    "translated_strings",
    "reviewed_strings",
    "proofread_strings",
    "total_strings",
    "untranslated_strings",
    "translated_words",
    "reviewed_words",
    "proofread_words",
    "total_words",
    "untranslated_words",
    "last_update",
    "last_translation_update",
    "last_review_update",
    "last_proofread_update",
]


def _linked() -> Dict[str, Any]:
    state: Dict[str, Any] = json.loads(LINKED.read_text(encoding="utf-8"))
    return state


def _project(state: Dict[str, Any]) -> Dict[str, Any]:
    project: Dict[str, Any] = state["organizations"][0]["projects"][0]
    return project


def _counts(rows: List[Dict[str, Any]], *fields: str) -> Dict[str, List[Any]]:
    return {row["language"]: [row[field] for field in fields] for row in rows}


# The counts


def test_linked_gives_the_fixture_counts_in_the_state_order() -> None:
    rows = transifex_stats.language_stats(_project(_linked()))
    assert [row["language"] for row in rows] == ["de", "fr"]
    assert _counts(
        rows,
        "translated_strings",
        "reviewed_strings",
        "proofread_strings",
        "total_strings",
        "untranslated_strings",
    ) == {"de": [6, 0, 0, 8, 2], "fr": [8, 2, 0, 8, 0]}


def test_words_are_the_source_text_split_on_whitespace() -> None:
    rows = transifex_stats.language_stats(_project(_linked()))
    assert _counts(
        rows,
        "translated_words",
        "reviewed_words",
        "proofread_words",
        "total_words",
        "untranslated_words",
    ) == {"de": [18, 0, 0, 21, 3], "fr": [21, 4, 0, 21, 0]}


def test_rows_hold_the_counted_fields_only() -> None:
    (row, _) = transifex_stats.language_stats(_project(_linked()))
    assert list(row) == SERVER_FIELDS[:11]


@pytest.mark.parametrize(
    ("languages", "kept"),
    [
        (["fr"], ["fr"]),
        (["fr", "de"], ["de", "fr"]),
        (["it"], []),
        ([], ["de", "fr"]),
        (None, ["de", "fr"]),
    ],
)
def test_the_languages_filter_keeps_only_those_rows(
    languages: Any, kept: List[str]
) -> None:
    rows = transifex_stats.language_stats(_project(_linked()), languages=languages)
    assert [row["language"] for row in rows] == kept


def _two_resources() -> Dict[str, Any]:
    def string(key: str, source: str, **fr: Any) -> Dict[str, Any]:
        return {"key": key, "source": source, "translations": {"fr": fr} if fr else {}}

    return {
        "slug": "app",
        "languages": ["fr"],
        "resources": [
            {
                "slug": "one",
                "strings": [
                    string("a", "One two", text="Un deux", proofread=True),
                    string("b", "Three", text="", reviewed=True),
                ],
            },
            {
                "slug": "two",
                "strings": [
                    string("c", "Four five six", text="Quatre", reviewed=True),
                    string("d", "Seven"),
                ],
            },
        ],
    }


def test_the_project_counts_add_up_every_resource() -> None:
    (row,) = transifex_stats.language_stats(_two_resources())
    assert row == {
        "language": "fr",
        "translated_strings": 2,
        "reviewed_strings": 1,
        "proofread_strings": 1,
        "total_strings": 4,
        "untranslated_strings": 2,
        "translated_words": 5,
        "reviewed_words": 3,
        "proofread_words": 2,
        "total_words": 7,
        "untranslated_words": 2,
    }


def test_reviewed_counts_as_in_the_project_list_stats() -> None:
    # string "a" is proofread but not marked reviewed
    project = _two_resources()
    (row,) = transifex_stats.language_stats(project)
    listed = transifex_read._stats(project)
    assert (row["reviewed_strings"], row["reviewed_words"]) == (
        listed["reviewed_strings"],
        listed["reviewed_words"],
    )


def test_a_project_without_resources_has_no_rows() -> None:
    assert (
        transifex_stats.language_stats({"languages": ["de", "fr"], "resources": []})
        == []
    )


def test_one_resource_counts_only_its_strings() -> None:
    (row,) = transifex_stats.language_stats(_two_resources(), resource="two")
    assert (row["translated_strings"], row["reviewed_strings"]) == (1, 1)
    assert (row["proofread_strings"], row["total_strings"]) == (0, 2)


def test_an_unknown_resource_is_not_found() -> None:
    with pytest.raises(LookupError):
        transifex_stats.language_stats(_two_resources(), resource="three")


# The stub tools


@pytest.fixture
def stub(tmp_path: Path) -> server.Server:
    state = tmp_path / "state.json"
    state.write_bytes(LINKED.read_bytes())
    return server.Server(server.default_registry(), state, tmp_path / "calls.jsonl")


def _call(stub: server.Server, name: str, **arguments: Any) -> Any:
    reply = stub.call_tool(name, {"organization": "eval-org", **arguments}, {})
    text = reply["content"][0]["text"]
    return text if reply["isError"] else json.loads(text)


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("get_project_language_stats", {}),
        ("get_resource_language_stats", {"resource": "en-json"}),
    ],
)
def test_both_tools_answer_with_the_server_fields(
    stub: server.Server, name: str, arguments: Dict[str, Any]
) -> None:
    rows = _call(stub, name, project="web-app", **arguments)
    assert [list(row) for row in rows] == [SERVER_FIELDS, SERVER_FIELDS]
    assert {row["last_update"] for row in rows} == {None}


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("get_resource_language_stats", {"project": "web-app", "resource": "nope"}),
        ("get_resource_language_stats", {"project": "nope", "resource": "en-json"}),
        ("get_project_language_stats", {"project": "nope"}),
    ],
)
def test_a_slug_not_in_the_state_gives_the_not_found_error(
    stub: server.Server, name: str, arguments: Dict[str, Any]
) -> None:
    assert _call(stub, name, **arguments) == f"Error calling tool '{name}'"
