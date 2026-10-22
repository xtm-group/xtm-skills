"""Tests for the JSON locale parser (`KEYVALUEJSON` and `STRUCTURED_JSON`)."""

from __future__ import annotations

from pathlib import Path
from typing import Dict

import json_parser
import pytest
from locale_model import ParsedFile, Unit
from textfile import read_text


def by_key(parsed: ParsedFile) -> Dict[str, Unit]:
    return {unit.key: unit for unit in parsed.units}


def kv(text: str) -> ParsedFile:
    return json_parser.parse_text(text, "KEYVALUEJSON")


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


def test_nested_keys_arrays_lines_and_spans() -> None:
    parsed = kv(NESTED)
    assert parsed.errors == [] and parsed.not_checked is None
    units = by_key(parsed)
    assert set(units) == {"greeting", "cart.title", "cart.tags..0..", "cart.tags..1.."}
    greeting = units["greeting"]
    assert greeting.kind == "string" and greeting.line == 2
    value = greeting.values[0]
    assert value.text == "Hello {name}"
    assert value.raw == '"Hello {name}"'
    assert (value.line, value.end_line, value.col) == (2, 2, 15)
    assert NESTED[value.span[0] : value.span[1]] == value.raw
    assert value.style == "double"
    beta = units["cart.tags..1.."].values[0]
    assert (beta.line, NESTED[beta.span[0] : beta.span[1]]) == (7, '"beta"')


def test_escapes_are_decoded_but_raw_is_kept() -> None:
    text = '{"a": "line\\nbreak \\u00e9 \\"q\\""}'
    value = kv(text).units[0].values[0]
    assert value.text == 'line\nbreak é "q"'
    assert value.raw == '"line\\nbreak \\u00e9 \\"q\\""'


def test_flat_dotted_key_is_kept_apart_from_nested() -> None:
    parsed = kv('{"a.b": "flat", "a": {"b": "nested"}, "c\\\\d": "slash"}')
    assert parsed.errors == []
    units = by_key(parsed)
    assert set(units) == {"a\\.b", "a.b", "c\\\\d"}
    assert units["a\\.b"].values[0].text == "flat"
    assert units["a.b"].values[0].text == "nested"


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
    parsed = json_parser.parse_text(text, "STRUCTURED_JSON")
    assert parsed.errors == []
    units = by_key(parsed)
    assert set(units) == {"hello", "group.bye"}
    value = units["hello"].values[0]
    assert value.text == "Hello"
    assert text[value.span[0] : value.span[1]] == '"Hello"'
    assert value.line == 2


def test_bom_and_crlf_keep_lines(tmp_path: Path) -> None:
    body = '{\r\n  "a": "one",\r\n  "b": "two"\r\n}\r\n'
    path = tmp_path / "en.json"
    path.write_bytes(b"\xef\xbb\xbf" + body.encode("utf-8"))
    parsed = json_parser.parse(path, "KEYVALUEJSON")
    assert parsed.errors == []
    assert parsed.encoding == "utf-8-sig"
    units = by_key(parsed)
    assert units["a"].values[0].line == 2
    assert units["b"].values[0].line == 3
    value = units["b"].values[0]
    text, _ = read_text(path)
    assert text[value.span[0] : value.span[1]] == '"two"'


def test_trailing_comma_is_one_parse_error_with_its_line() -> None:
    parsed = kv('{\n  "a": "x",\n  "b": "y",\n}\n')
    assert parsed.units == []
    assert [(e.rule, e.line) for e in parsed.errors] == [("file-parse", 3)]


@pytest.mark.parametrize(
    "text, line",
    [
        ('{\n  "a": "x",\n  "b": "y",\n}\n', 3),
        ('{\n  "a": ["x",\n    "y",\n  ]\n}\n', 3),
        ('{"a": 1,}', 1),
        ('{"a": ["x",]}', 1),
        ('{\n  "a": "x",   \n\n\n}\n', 2),
        ('{\n  "a": "x"\n,\n\n  }\n', 3),
        ('{\n  "a": {\n    "b": "y",\n    "c": "z",\n  },\n  "d": "w"\n}\n', 4),
        ('{\r\n  "a": "x",\r\n}\r\n', 2),
        ('{\n  "a": "x, ]",\n  "b": "y",\n}\n', 3),
    ],
)
def test_trailing_comma_is_reported_on_the_comma_line(text: str, line: int) -> None:
    parsed = kv(text)
    assert [(e.rule, e.line) for e in parsed.errors] == [("file-parse", line)]


TRAILING = "trailing comma before the closing bracket"


@pytest.mark.parametrize(
    "text, line",
    [
        ('{"a": 1,,}', 1),
        ("{,}", 1),
        ("[1,,]", 1),
        ("[,]", 1),
        ('{"a": 1,,\n}', 1),
        ('{\n  "a": 1,\n  ,\n}', 3),
        ('{\n  "a": [1,\n  ,\n  ]\n}', 3),
        ('{"a": 1},}', 1),
        ('{"a": 1}\n,\n}', 2),
    ],
)
def test_double_or_bare_comma_is_a_syntax_error_not_a_trailing_comma(
    text: str, line: int
) -> None:
    parsed = kv(text)
    assert parsed.units == []
    assert [(e.rule, e.line) for e in parsed.errors] == [("file-parse", line)]
    assert parsed.errors[0].message != TRAILING


def test_a_true_trailing_comma_keeps_its_fixed_message() -> None:
    for text in ('{"a": 1,}', '{"a": [1,]}', '{"a": [1,\n]\n}'):
        parsed = kv(text)
        assert [e.message for e in parsed.errors] == [TRAILING]


def test_missing_comma_is_one_parse_error_with_its_line() -> None:
    parsed = kv('{\n  "a": "x"\n  "b": "y"\n}\n')
    assert [(e.rule, e.line) for e in parsed.errors] == [("file-parse", 3)]


def test_unterminated_string_is_one_parse_error_with_its_line() -> None:
    parsed = kv('{\n  "a": "x",\n  "b": "oops\n}\n')
    assert [(e.rule, e.line) for e in parsed.errors] == [("file-parse", 3)]


def test_duplicate_key_is_one_error_at_the_second_occurrence() -> None:
    parsed = kv('{\n  "a": "x",\n  "b": "y",\n  "a": "z"\n}\n')
    assert len(parsed.errors) == 1
    error = parsed.errors[0]
    assert (error.rule, error.line, error.col) == ("duplicate-key", 4, 3)
    assert parsed.units == []


def test_same_key_at_different_levels_is_not_a_duplicate() -> None:
    parsed = kv('{"a": {"a": "x"}, "b": {"a": "y"}}')
    assert parsed.errors == []
    assert set(by_key(parsed)) == {"a.a", "b.a"}


def test_root_must_be_an_object() -> None:
    parsed = kv('["a", "b"]')
    assert [(e.rule, e.line) for e in parsed.errors] == [("file-parse", 1)]


def test_empty_file_is_a_parse_error() -> None:
    parsed = kv("")
    assert [(e.rule, e.line) for e in parsed.errors] == [("file-parse", 1)]


def test_undecodable_file_is_a_parse_error(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_bytes(b'{\n  "a": "\xff"\n}\n')
    parsed = json_parser.parse(path, "KEYVALUEJSON")
    assert [(e.rule, e.line) for e in parsed.errors] == [("file-parse", 2)]


def test_deep_nesting_is_a_parse_error_not_a_crash() -> None:
    text = '{"a":' * 5000 + '"x"' + "}" * 5000
    parsed = kv(text)
    assert len(parsed.errors) == 1


def test_unknown_format_is_refused() -> None:
    try:
        json_parser.parse_text("{}", "PO")
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_a_huge_number_does_not_crash() -> None:
    # Newer Pythons refuse to read more than 4300 digits as an integer.
    parsed = kv('{"a": ' + "9" * 5000 + "}")
    assert [e.rule for e in parsed.errors] in ([], ["file-parse"])
