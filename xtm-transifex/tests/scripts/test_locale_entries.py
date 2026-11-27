"""Unit tests for the flat locale model and its shared helpers."""

from __future__ import annotations

import random
from typing import List

import pytest
from locale_entries import Entry, Finding, LineIndex, ParseError, suffix_groups

# Entry


@pytest.mark.parametrize(
    "entry",
    [
        Entry(key="a", text=""),
        Entry(key="a", plurals={"one": "", "other": ""}),
        Entry(key="a", text="x", flags=("fuzzy",)),
        Entry(key="a", text="x", flags=("c-format", "new")),
        Entry(key="a", text="x", flags=("needs-translation",)),
        Entry(key="a", text="x", flags=("initial",)),
        Entry(key="a", plurals={"one": "x", "other": "y"}, flags=("fuzzy",)),
    ],
)
def test_entry_untranslated(entry: Entry) -> None:
    assert entry.untranslated


@pytest.mark.parametrize(
    "entry",
    [
        Entry(key="a", text="x"),
        Entry(key="a", plurals={"one": "", "other": "y"}),
        Entry(key="a", text="x", flags=("c-format",)),
    ],
)
def test_entry_translated(entry: Entry) -> None:
    assert not entry.untranslated


def test_entry_defaults() -> None:
    entry = Entry(key="a")
    assert (entry.text, entry.plurals, entry.line) == ("", {}, 1)
    assert (entry.context, entry.flags, entry.source) == (None, (), None)


# ParseError


def test_parse_error_finding() -> None:
    error = ParseError("Expecting value", 3, 7)
    assert isinstance(error, Exception)
    assert error.rule == "file-parse"
    assert error.finding("a.json") == Finding(
        file="a.json",
        line=3,
        type="syntax",
        rule="file-parse",
        detail="Expecting value",
        col=7,
    )


def test_parse_error_keeps_its_rule() -> None:
    finding = ParseError("twice", 9, rule="duplicate-key").finding("a.po")
    assert (finding.rule, finding.line, finding.col) == ("duplicate-key", 9, None)


# LineIndex


def _naive(text: str, offset: int) -> "tuple[int, int]":
    head = text[:offset]
    line = head.count("\n") + 1
    return line, offset - (head.rfind("\n") + 1) + 1


def test_line_index_agrees_with_a_naive_count() -> None:
    rng = random.Random(7)
    for _ in range(300):
        text = "".join(rng.choice("ab\n\r é") for _ in range(rng.randint(0, 40)))
        index = LineIndex(text)
        for offset in range(len(text) + 1):
            line, col = _naive(text, offset)
            assert index.line(offset) == line
            assert index.line_col(offset) == (line, col)


def test_line_index_only_newline_ends_a_line() -> None:
    index = LineIndex("a\rb\r\nc")
    assert index.line_col(2) == (1, 3)
    assert index.line_col(4) == (1, 5)
    assert index.line_col(5) == (2, 1)


def test_line_index_clamps_a_negative_offset() -> None:
    assert LineIndex("a\nb").line_col(-4) == (1, 1)


# suffix_groups


def _keys(*keys: str) -> List[Entry]:
    return [Entry(key=k, text="x", line=i + 1) for i, k in enumerate(keys)]


def test_suffix_groups_by_base_and_ordinal() -> None:
    entries = _keys(
        "item_one", "other", "item_other", "rank_ordinal_one", "rank_ordinal_other"
    )
    groups = suffix_groups(entries)
    assert list(groups) == [("item", False), ("rank", True)]
    assert [(c, e.key) for c, e in groups[("item", False)]] == [
        ("one", "item_one"),
        ("other", "item_other"),
    ]
    assert [c for c, _ in groups[("rank", True)]] == ["one", "other"]


def test_suffix_groups_need_other() -> None:
    entries = _keys("a_one", "a_two", "b_other")
    assert list(suffix_groups(entries)) == [("b", False)]
    assert list(suffix_groups(entries, need_other=False)) == [
        ("a", False),
        ("b", False),
    ]


def test_suffix_groups_order_follows_the_file() -> None:
    entries = _keys("a_other", "a_one", "a_few")
    assert [c for c, _ in suffix_groups(entries)[("a", False)]] == [
        "other",
        "one",
        "few",
    ]


def test_suffix_groups_skip_plural_entries_and_other_keys() -> None:
    entries = [Entry(key="a_one", plurals={"one": "x"}), *_keys("a_other", "plain")]
    groups = suffix_groups(entries, need_other=False)
    assert [e.key for _, e in groups[("a", False)]] == ["a_other"]
    assert ("plain", False) not in groups
