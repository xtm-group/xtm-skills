"""Tests for the JSON locale parser (`KEYVALUEJSON` and `STRUCTURED_JSON`)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Dict, List

import json_parser
import pytest
from locale_entries import Entry, ParseError


def by_key(entries: List[Entry]) -> Dict[str, Entry]:
    return {entry.key: entry for entry in entries}


def kv(text: str) -> List[Entry]:
    return json_parser.parse_text(text, "KEYVALUEJSON")


def error_of(text: str, fmt: str = "KEYVALUEJSON") -> ParseError:
    with pytest.raises(ParseError) as caught:
        json_parser.parse_text(text, fmt)
    return caught.value


NESTED = """\
{
  "greeting": "Hello {name}",
  "cart": {
    "title": "Your cart",
    "count": 3,
    "empty": null,
    "tags": ["alpha", "beta"]
  }
}
"""


def test_nested_keys_arrays_and_lines() -> None:
    entries = by_key(kv(NESTED))
    assert set(entries) == {
        "greeting",
        "cart.title",
        "cart.tags..0..",
        "cart.tags..1..",
    }
    greeting = entries["greeting"]
    assert (greeting.text, greeting.line) == ("Hello {name}", 2)
    assert greeting.plurals == {} and greeting.context is None
    assert entries["cart.tags..1.."].line == 7


def test_strings_and_keys_are_kept_as_written_like_transifex() -> None:
    text = '{"a": "line\\nbreak \\u00e9 \\"q\\" \\/ \\ud83d\\ude00", "b\\u00e9": "x"}'
    entries = by_key(kv(text))
    # Transifex stores the text between the quotes, escapes as written
    assert entries["a"].text == 'line\\nbreak \\u00e9 \\"q\\" \\/ \\ud83d\\ude00'
    # and the key as written, with `\\` doubled
    assert "b\\\\u00e9" in entries


def test_a_structured_context_is_decoded() -> None:
    text = '{"a": {"string": "x \\"y\\"", "context": "c\\"x"}}'
    entries = json_parser.parse_text(text, json_parser.STRUCTURED)
    assert (entries[0].text, entries[0].context) == ('x \\"y\\"', 'c"x')


def test_flat_dotted_key_is_kept_apart_from_nested() -> None:
    entries = by_key(kv('{"a.b": "flat", "a": {"b": "nested"}, "c\\\\d": "slash"}'))
    assert set(entries) == {"a\\.b", "a.b", "c\\\\\\\\d"}
    assert entries["a\\.b"].text == "flat"
    assert entries["a.b"].text == "nested"


def test_structured_json_takes_string_leaves_only() -> None:
    text = """\
{
  "hello": {"string": "Hello", "context": "greeting", "character_limit": 10},
  "group": {
    "bye": {"string": "Bye", "developer_comment": "farewell"},
    "count": {"context": "no string here"},
    "num": {"string": 5}
  },
  "plain": "not a structured entry"
}
"""
    entries = by_key(json_parser.parse_text(text, "STRUCTURED_JSON"))
    assert set(entries) == {"hello", "group.bye"}
    assert (entries["hello"].text, entries["hello"].line) == ("Hello", 2)
    assert entries["hello"].context == "greeting"
    assert entries["group.bye"].context is None


def test_bom_and_crlf_keep_lines(tmp_path: Path) -> None:
    body = '{\r\n  "a": "one",\r\n  "b": "two"\r\n}\r\n'
    path = tmp_path / "en.json"
    path.write_bytes(b"\xef\xbb\xbf" + body.encode("utf-8"))
    entries = by_key(json_parser.parse(path, "KEYVALUEJSON"))
    assert entries["a"].line == 2
    assert entries["b"].line == 3


def _json_error(text: str) -> "tuple[str, int, int]":
    try:
        json.loads(text)
    except json.JSONDecodeError as exc:
        return exc.msg, exc.lineno, exc.colno
    raise AssertionError("expected a JSON error")


@pytest.mark.parametrize(
    "text",
    [
        '{\n  "a": "x",\n  "b": "y",\n}\n',
        '{\n  "a": ["x",\n    "y",\n  ]\n}\n',
        '{"a": 1,}',
        '{"a": ["x",]}',
        '{\r\n  "a": "x",\r\n}\r\n',
        '{"a": 1,,}',
        "{,}",
        "[1,,]",
        "[,]",
        '{\n  "a": 1,\n  ,\n}',
        '{"a": 1},}',
        '{\n  "a": "x"\n  "b": "y"\n}\n',
        '{\n  "a": "x",\n  "b": "oops\n}\n',
        "{",
    ],
)
def test_syntax_errors_carry_the_json_modules_message_line_and_column(
    text: str,
) -> None:
    error = error_of(text)
    assert (error.message, error.line, error.col) == _json_error(text)
    assert error.rule == "file-parse"


def test_duplicate_key_is_one_error_at_the_second_occurrence() -> None:
    error = error_of('{\n  "a": "x",\n  "b": "y",\n  "a": "z"\n}\n')
    assert (error.rule, error.line, error.col) == ("duplicate-key", 4, 3)


def test_duplicate_key_is_literal_not_decoded_twice() -> None:
    error = error_of('{"a": "x",\n "\\u0061": "y"}')
    assert (error.rule, error.line) == ("duplicate-key", 2)


def test_same_key_at_different_levels_is_not_a_duplicate() -> None:
    entries = by_key(kv('{"a": {"a": "x"}, "b": {"a": "y"}}'))
    assert set(entries) == {"a.a", "b.a"}


def test_root_must_be_an_object() -> None:
    error = error_of('["a", "b"]')
    assert (error.rule, error.line) == ("file-parse", 1)


def test_empty_file_is_a_parse_error() -> None:
    assert error_of("").line == 1


def test_an_object_with_no_strings_is_valid() -> None:
    assert kv('{"a": 1, "b": {}}') == []


def test_undecodable_file_is_a_parse_error(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_bytes(b'{\n  "a": "\xff"\n}\n')
    with pytest.raises(ParseError) as caught:
        json_parser.parse(path, "KEYVALUEJSON")
    assert (caught.value.message, caught.value.line) == (
        "the file is not valid utf-8",
        2,
    )


def test_deep_nesting_is_a_parse_error_not_a_crash() -> None:
    text = '{"a":' * 5000 + '"x"' + "}" * 5000
    assert error_of(text).rule == "file-parse"


def test_unknown_format_is_refused() -> None:
    with pytest.raises(ValueError):
        json_parser.parse_text("{}", "PO")


def test_a_huge_number_does_not_crash() -> None:
    # Newer Pythons refuse to read more than 4300 digits as an integer.
    try:
        kv('{"a": ' + "9" * 5000 + "}")
    except ParseError as error:
        assert error.rule == "file-parse"


def test_a_large_file_parses_in_linear_time() -> None:
    body = ",\n".join('  "key%d": "Value number %d"' % (i, i) for i in range(150000))
    text = "{\n" + body + "\n}\n"
    assert len(text) > 5_000_000
    start = time.perf_counter()
    entries = kv(text)
    assert time.perf_counter() - start < 20
    assert len(entries) == 150000
    assert entries[-1].line == 150001


@pytest.mark.parametrize(
    "text, line",
    [
        ('{"a": "\\ud800"}', 1),
        ('{\n  "a": "x",\n  "b": "ok \\udfff"\n}', 3),
        ('{"\\ud800": "x"}', 1),
        ('{"a": {"b": ["\\udc00"]}}', 1),
    ],
)
def test_a_string_that_decodes_to_a_lone_surrogate_is_a_parse_error(
    text: str, line: int
) -> None:
    caught = error_of(text)
    assert (caught.rule, caught.line) == ("file-parse", line)
    assert "not a character" in caught.message


def test_a_surrogate_pair_is_kept_as_written() -> None:
    assert kv('{"a": "\\ud83d\\ude00"}')[0].text == "\\ud83d\\ude00"
