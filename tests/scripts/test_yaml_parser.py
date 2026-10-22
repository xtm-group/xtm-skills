"""Tests for the YAML locale parser (Rails `YML` and `YAML_GENERIC`)."""

from __future__ import annotations

from pathlib import Path
from typing import Dict

import yaml_parser
from locale_model import ParsedFile, Unit


def by_key(parsed: ParsedFile) -> Dict[str, Unit]:
    return {unit.key: unit for unit in parsed.units}


RAILS = """\
en:
  greeting: "Hello %{name}"
  cart:
    items:
      one: "%{count} item"
      other: "%{count} items"
    note: 'It''s fine'
  long: |
    first
    second
  tags:
    - alpha
    - beta
"""


def test_rails_root_language_is_dropped() -> None:
    parsed = yaml_parser.parse_text(RAILS, "YML")
    assert parsed.errors == [] and parsed.not_checked is None
    assert parsed.language == "en"
    units = by_key(parsed)
    assert set(units) == {
        "greeting",
        "cart.items",
        "cart.note",
        "long",
        "tags..0..",
        "tags..1..",
    }
    greeting = units["greeting"]
    assert greeting.kind == "string"
    value = greeting.values[0]
    assert value.text == "Hello %{name}"
    assert value.raw == '"Hello %{name}"'
    assert (value.line, value.end_line) == (2, 2)
    assert RAILS[value.span[0] : value.span[1]] == value.raw
    assert value.style == "double"
    assert units["cart.note"].values[0].text == "It's fine"
    long = units["long"].values[0]
    assert long.text == "first\nsecond\n"
    assert (long.line, long.end_line) == (9, 10)
    assert long.style == "literal"


def test_rails_plural_mapping_is_one_plural_unit() -> None:
    units = by_key(yaml_parser.parse_text(RAILS, "YML"))
    plural = units["cart.items"]
    assert plural.kind == "plural"
    assert [v.form for v in plural.values] == ["one", "other"]
    assert [v.text for v in plural.values] == ["%{count} item", "%{count} items"]
    assert plural.line == 5
    assert [v.line for v in plural.values] == [5, 6]


def test_generic_yaml_keys_start_at_the_root() -> None:
    text = "en:\n  hello: Hi\nfr:\n  hello: Salut\n"
    parsed = yaml_parser.parse_text(text, "YAML_GENERIC")
    assert parsed.errors == []
    assert set(by_key(parsed)) == {"en.hello", "fr.hello"}
    assert parsed.language is None


def test_generic_yaml_root_list() -> None:
    parsed = yaml_parser.parse_text("- one\n- name: x\n", "YAML_GENERIC")
    assert set(by_key(parsed)) == {"..0..", "..1...name"}


def test_key_segments_are_escaped() -> None:
    parsed = yaml_parser.parse_text("a.b: x\nc:\n  d: y\n", "YAML_GENERIC")
    assert set(by_key(parsed)) == {"a\\.b", "c.d"}


def test_rails_needs_a_single_language_root() -> None:
    two = yaml_parser.parse_text("en:\n  a: x\nfr:\n  a: y\n", "YML")
    assert two.units == []
    assert [(e.rule, e.line) for e in two.errors] == [("file-parse", 3)]
    not_lang = yaml_parser.parse_text("translations:\n  a: x\n", "YML")
    assert [(e.rule, e.line) for e in not_lang.errors] == [("file-parse", 1)]
    scalar = yaml_parser.parse_text("just text\n", "YML")
    assert len(scalar.errors) == 1
    listing = yaml_parser.parse_text("- a\n- b\n", "YML")
    assert len(listing.errors) == 1


def test_rails_empty_file_has_no_units_and_no_error() -> None:
    parsed = yaml_parser.parse_text("# nothing\n", "YML")
    assert parsed.units == [] and parsed.errors == []
    assert parsed.parseable


def test_plural_detection_rules() -> None:
    text = (
        "all:\n  one: a\n  other: b\n"
        "unknown:\n  one: a\n  few: b\n  othr: c\n"
        "single:\n  other: x\n"
        "mixed:\n  one: a\n  few: b\n  title: t\n"
        "not_plural:\n  one: a\n  title: t\n"
        "nested:\n  one: a\n  other:\n    deep: x\n"
    )
    units = by_key(yaml_parser.parse_text(text, "YAML_GENERIC"))
    assert units["all"].kind == "plural"
    assert units["unknown"].kind == "plural"
    assert [v.form for v in units["unknown"].values] == ["one", "few", "othr"]
    assert units["single"].kind == "plural"
    assert units["mixed"].kind == "plural"
    assert [v.form for v in units["mixed"].values] == ["one", "few", "title"]
    assert "not_plural.one" in units and "not_plural.title" in units
    assert "nested.one" in units and "nested.other.deep" in units


def test_scalar_spans_per_style() -> None:
    text = (
        "plain: a b\n"
        "single: 'x'\n"
        'double: "y"\n'
        "lit: |-\n  l1\n  l2\n"
        "fold: >\n  f1\n  f2\n"
    )
    units = by_key(yaml_parser.parse_text(text, "YAML_GENERIC"))
    expected = {
        "plain": ("plain", "a b"),
        "single": ("single", "'x'"),
        "double": ("double", '"y"'),
        "lit": ("literal", "  l1\n  l2"),
        "fold": ("folded", "  f1\n  f2"),
    }
    for key, (style, raw) in expected.items():
        value = units[key].values[0]
        assert value.style == style
        assert text[value.span[0] : value.span[1]] == raw
        assert value.raw == raw


def test_plain_null_is_no_unit_and_quoted_null_is_text() -> None:
    text = (
        "fr:\n  a: ~\n  b: null\n  c: Null\n  d: NULL\n  e:\n"
        "  f: '~'\n  g: \"null\"\n  h: nil\n  i: ~ x\n"
    )
    parsed = yaml_parser.parse_text(text, "YML")
    assert parsed.errors == []
    units = by_key(parsed)
    assert set(units) == {"f", "g", "h", "i"}
    assert units["f"].values[0].text == "~"
    assert units["g"].values[0].text == "null"


def test_yaml_error_is_a_file_parse_finding() -> None:
    parsed = yaml_parser.parse_text("a: 1\nb: 2\na: 3\n", "YAML_GENERIC")
    assert parsed.units == []
    assert parsed.not_checked is None
    assert [(e.rule, e.line) for e in parsed.errors] == [("file-parse", 3)]
    assert not parsed.parseable


def test_unsupported_yaml_is_not_checked_not_unparseable() -> None:
    parsed = yaml_parser.parse_text("a: &x 1\nb: *x\n", "YML")
    assert parsed.errors == []
    assert parsed.not_checked is not None
    assert parsed.not_checked.reason == "yaml-unsupported"
    assert parsed.not_checked.construct == "anchor"
    assert parsed.not_checked.line == 1
    assert parsed.units == []


def test_parse_reads_a_file_with_bom_and_crlf(tmp_path: Path) -> None:
    path = tmp_path / "en.yml"
    path.write_bytes(b"\xef\xbb\xbfen:\r\n  hi: Hello\r\n  bye: Bye\r\n")
    parsed = yaml_parser.parse(path, "YML")
    assert parsed.encoding == "utf-8-sig"
    assert parsed.errors == []
    units = by_key(parsed)
    assert units["bye"].values[0].line == 3
    text = path.read_bytes().decode("utf-8-sig")
    value = units["hi"].values[0]
    assert text[value.span[0] : value.span[1]] == "Hello"


def test_undecodable_file_is_a_file_parse_finding(tmp_path: Path) -> None:
    path = tmp_path / "bad.yml"
    path.write_bytes(b"en:\n  a: ok\n  b: \xff\xfe\n")
    parsed = yaml_parser.parse(path, "YML")
    assert parsed.units == []
    assert [(e.rule, e.line) for e in parsed.errors] == [("file-parse", 3)]
