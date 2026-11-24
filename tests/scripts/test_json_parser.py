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


# --- ARB ------------------------------------------------------------------------

ARB = """\
{
  "@@locale": "en",
  "title": "Shop",
  "@title": {
    "description": "The app bar title",
    "context": "home"
  },
  "itemCount": "{count, plural, =0{No items} one{1 item} other{{count} items}}",
  "@itemCount": {
    "placeholders": {"count": {"type": "int", "description": "How many"}}
  },
  "logo": "assets/logo.png",
  "@logo": {"type": "image"},
  "blank": "",
  "nested": {"a": "not a string of the file"},
  "count": 3
}
"""


def arb(text: str) -> List[Entry]:
    return json_parser.parse_text(text, json_parser.ARB)


def test_arb_reads_the_root_strings_as_transifex_does() -> None:
    entries = by_key(arb(ARB))
    # `@` keys hold metadata; a key typed other than text and a nested object
    # or a number are no strings of the file
    assert list(entries) == ["title", "itemCount", "blank"]
    assert entries["title"].line == 3
    assert entries["blank"].text == ""


def test_arb_takes_the_note_and_context_from_the_keys_metadata() -> None:
    entries = by_key(arb(ARB))
    assert entries["title"].note == "The app bar title"
    assert entries["title"].context == "home"
    assert entries["title"].first_line == 3
    # a placeholder's description is no note of the string
    assert entries["itemCount"].note is None
    assert entries["title"].limit is None


def test_arb_metadata_before_its_string_still_counts() -> None:
    entries = arb('{"@a": {"description": "First"}, "a": "A"}')
    assert entries[0].note == "First"


def test_arb_reads_escaped_keys_as_transifex_does() -> None:
    # Transifex reads keys as written: `\u0040x` is a string, not metadata,
    # and `@title` is not the metadata of `t\u0069tle`
    text = r'{"\u0040x": "meta", "t\u0069tle": "Shop", "@title": {"description": "d"}}'
    meta, title = arb(text)
    assert meta.text == "meta" and meta.note is None
    assert title.text == "Shop" and title.note is None


def test_an_arb_description_that_is_no_text_is_left_alone() -> None:
    (entry,) = arb('{"a": "A", "@a": {"description": 42}}')
    assert entry.note is None and entry.bad_note and entry.left_alone


def test_an_arb_file_must_hold_an_object_without_repeated_keys() -> None:
    assert error_of("[]", json_parser.ARB).rule == "file-parse"
    assert error_of('{"a": "A", "a": "B"}', json_parser.ARB).rule == "duplicate-key"


def test_an_arb_key_with_a_dot_is_escaped_as_for_key_value_json() -> None:
    assert arb('{"a.b": "A"}')[0].key == kv('{"a.b": "A"}')[0].key


def test_arb_names_its_locale() -> None:
    assert json_parser.parse_catalog(ARB, json_parser.ARB)[1] == "en"
    assert json_parser.parse_catalog('{"a": "A"}', json_parser.ARB)[1] is None
    assert json_parser.parse_catalog('{"@@locale": 3}', json_parser.ARB)[1] is None


@pytest.mark.parametrize(
    ("text", "fmt", "left"),
    [
        # a brace after the plural: Transifex reads up to it and refuses the file
        (
            '{"a": "{count, plural, one {# file} other {# files}} · {size}"}',
            "KEYVALUEJSON",
            "· {size}",
        ),
        (
            '{"a": {"string": "{n, plural, one {x} other {y}} and {z}"}}',
            "STRUCTURED_JSON",
            "and {z}",
        ),
        # ARB reads `=N` branches, so they don't make the value a plain string
        ('{"a": "{n, plural, =1 {x} other {y}} {z}"}', "ARB", "{z}"),
        # a brace Transifex counts though it is quoted, or one closed twice
        (
            '{"a": "{n, plural, one {a \'{\' b} other {b}} · {s}"}',
            "KEYVALUEJSON",
            "· {s",
        ),
        ('{"a": "{n, plural, one {a} other {b}} }"}', "KEYVALUEJSON", "}"),
        # a brace left open, and an `offset:`, which Transifex reads as no branch
        (
            '{"a": "{n, plural, one {# night} other {# nights}"}',
            "KEYVALUEJSON",
            "other {# nights",
        ),
        (
            '{"a": "{n, plural, offset:1 one {x} other {y}}"}',
            "KEYVALUEJSON",
            "offset:1",
        ),
        # an `=0` in a nested plural doesn't make an ARB value a plain string
        (
            '{"a": "{n, plural, one {{m, plural, =0 {x} other {y}}} other {z}} {s}"}',
            "ARB",
            "{s}",
        ),
    ],
)
def test_text_after_a_plural_that_starts_the_value_is_refused(
    text: str, fmt: str, left: str
) -> None:
    error = error_of(text, fmt)
    assert error.line == 1
    assert "plural of 'a':" in error.message
    assert f"'{left}'" in error.message


def test_every_refused_plural_is_counted_and_the_first_named_as_written() -> None:
    plural = "{n, plural, one {x} other {y}} · {z}"
    text = json.dumps({"ok": "fine", "up.one": plural, "up.two": plural}, indent=1)
    error = error_of(text)
    assert error.line == 3
    assert "can't read 2 plurals" in error.message
    assert "first 'up.one':" in error.message
    # an inventory still reads the file
    assert len(json_parser.parse_catalog(text, "KEYVALUEJSON")[0]) == 3


@pytest.mark.parametrize(
    "value",
    [
        "{n, plural, one {# file} other {# files}}",
        "  {n, plural, one {x {y}} other {z}}  ",
        # plain text after the plural: Transifex keeps it outside the branches
        "{n, plural, one {# file is} other {# files are}} ready",
        # text before the plural: one plain string
        "Translate {n, plural, one {# file} other {# files}} · {size}",
        # outside ARB, `=N` makes it a plain string
        "{n, plural, =1 {x} other {y}} · {size}",
        "{g, select, a {x} other {y}} · {size}",
        # an `=0` anywhere in the plural, nested too, makes it a plain string
        "{n, plural, one {{m, plural, =0 {x} other {y}}} other {z}} · {size}",
    ],
)
def test_a_value_transifex_reads_is_kept(value: str) -> None:
    assert kv(json.dumps({"a": value}, ensure_ascii=False))[0].text == value


def test_a_long_word_after_an_unclosed_branch_is_read_in_linear_time() -> None:
    # each later start in the word reaches the same unclosed brace
    value = "{n, plural, one {x}} " + "a" * 200_000 + " {y}"
    start = time.perf_counter()
    assert json_parser.refused_plural(value, json_parser.KEYVALUE) is not None
    assert time.perf_counter() - start < 2


def test_a_lenient_parse_reads_a_refused_plural() -> None:
    text = '{"a": "{n, plural, one {x} other {y}} · {z}"}'
    (entry,) = json_parser.parse_text(text, json_parser.KEYVALUE, strict=False)
    assert entry.key == "a"


def test_an_escaped_newline_after_a_plural_is_no_text() -> None:
    # values are kept as written: `\\n` is the JSON escape of a newline
    text = "{n, plural, one {x} other {y}}\\n"
    assert json_parser.refused_plural(text, json_parser.KEYVALUE) is None


@pytest.mark.parametrize(
    ("value", "fmt", "left"),
    [
        # Transifex has no rule for these branch words
        ("{n, plural, =3 {three} one {# file} other {# files}}", "KEYVALUEJSON", "=3"),
        ("{n, plural, =3 {three} other {# files}}", "ARB", "=3"),
        ("{n, plural, one {a} othr {b}}", "KEYVALUEJSON", "othr"),
        # an `=0` whose brace never closes is no branch, so no plain string
        ("{n, plural, one {a} other {b}} =0 {x · {s}", "KEYVALUEJSON", "=0 {x · {s}"),
    ],
)
def test_a_branch_transifex_has_no_rule_for_is_refused(
    value: str, fmt: str, left: str
) -> None:
    assert json_parser.refused_plural(value, fmt) == left


@pytest.mark.parametrize(
    "value",
    [
        # a long word with no brace after it
        "{n, plural, other {x} " + "a" * 200_000 + " }",
        # a plural that never closes
        "{n, plural, " + " " * 200_000,
    ],
    ids=["long-word", "never-closes"],
)
def test_a_long_value_is_read_in_linear_time(value: str) -> None:
    start = time.perf_counter()
    json_parser.refused_plural(value, json_parser.KEYVALUE)
    assert time.perf_counter() - start < 2


def test_the_parse_error_quotes_the_text_as_written() -> None:
    error = error_of('{"a": "{n, plural, one {x} other {y}} \\u00b7 {z}"}')
    assert "'\\u00b7 {z}' is no branch" in error.message
