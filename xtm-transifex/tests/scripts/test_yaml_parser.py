"""Tests for the YAML locale parser (Rails `YML` and `YAML_GENERIC`)."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List

import pytest
import yaml_parser
from locale_entries import Entry, ParseError


def by_key(entries: List[Entry]) -> Dict[str, Entry]:
    return {entry.key: entry for entry in entries}


def rails(text: str) -> List[Entry]:
    return yaml_parser.parse_text(text, "YML")


def generic(text: str) -> List[Entry]:
    return yaml_parser.parse_text(text, "YAML_GENERIC")


def error(text: str, fmt: str = "YML") -> ParseError:
    with pytest.raises(ParseError) as caught:
        yaml_parser.parse_text(text, fmt)
    return caught.value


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


def test_rails_root_language_is_dropped_and_keys_are_in_transifex_form() -> None:
    entries, language = yaml_parser.parse_catalog(RAILS, "YML")
    assert language == "en"
    found = by_key(entries)
    assert set(found) == {
        "greeting",
        "cart.items",
        "cart.note",
        "long",
        "tags.[0]",
        "tags.[1]",
    }
    assert (found["greeting"].text, found["greeting"].line) == ("Hello %{name}", 2)
    assert found["cart.note"].text == "It's fine"
    assert (found["long"].text, found["long"].line) == ("first\nsecond\n", 8)
    assert found["greeting"].plurals == {} and found["greeting"].flags == ()


def test_a_rails_plural_mapping_is_one_entry() -> None:
    plural = by_key(rails(RAILS))["cart.items"]
    assert plural.plurals == {"one": "%{count} item", "other": "%{count} items"}
    assert (plural.text, plural.line) == ("", 4)


def test_plurals_only_in_rails() -> None:
    text = "cart:\n  one: x\n  other: y\n"
    assert set(by_key(generic(text))) == {"cart.one", "cart.other"}
    assert by_key(rails("en:\n" + "  cart:\n    one: x\n    other: y\n"))[
        "cart"
    ].plurals == {"one": "x", "other": "y"}


def test_ordinary_nested_keys_are_not_a_plural() -> None:
    text = "en:\n  options:\n    one: A\n    two: B\n    three: C\n"
    assert set(by_key(rails(text))) == {"options.one", "options.two", "options.three"}


def test_one_edit_from_a_category_still_makes_a_plural() -> None:
    entry = by_key(rails("en:\n  cart:\n    one: x\n    othr: y\n"))["cart"]
    assert entry.plurals == {"one": "x", "othr": "y"}
    nested = by_key(rails("en:\n  cart:\n    one: x\n    title: y\n"))
    assert set(nested) == {"cart.one", "cart.title"}


def test_plural_detection_rules() -> None:
    text = (
        "en:\n"
        "  all:\n    one: a\n    other: b\n"
        "  no_other:\n    one: a\n    few: b\n"
        "  single:\n    other: x\n"
        "  not_plural:\n    one: a\n    title: t\n"
        "  nested:\n    one: a\n    other:\n      deep: x\n"
    )
    found = by_key(rails(text))
    assert found["all"].plurals and found["single"].plurals
    assert "no_other.one" in found and "no_other.few" in found
    assert "not_plural.one" in found and "nested.other.deep" in found


def test_language_variants_and_the_known_limit() -> None:
    for root in ("sr@latin", "ca@valencia", "pt_BR", "zh-Hans"):
        _, language = yaml_parser.parse_catalog(f"{root}:\n  a: x\n", "YML")
        assert language == root
    assert yaml_parser.parse_catalog("app:\n  a: x\n", "YML")[1] == "app"


def test_the_language_key_must_hold_a_mapping() -> None:
    caught = error("en: hello\n")
    assert (caught.rule, caught.line) == ("file-parse", 1)
    assert "must hold a mapping" in caught.message
    assert error("en:\n  - a\n").line == 1


def test_a_null_language_key_is_an_empty_file() -> None:
    assert rails("en:\n") == []
    assert rails("en: ~\n") == []
    assert rails("# nothing\n") == []


def test_rails_needs_one_language_root() -> None:
    caught = error("en:\n  a: x\nfr:\n  a: y\n")
    assert (caught.rule, caught.line) == ("file-parse", 3)
    assert error("translations_x1:\n  a: x\n").line == 1
    assert error("just text\n").rule == "file-parse"
    assert error("- a\n- b\n").rule == "file-parse"


def test_generic_yaml_keys_start_at_the_root() -> None:
    entries = generic("en:\n  hello: Hi\nfr:\n  hello: Salut\n")
    assert set(by_key(entries)) == {"en.hello", "fr.hello"}


def test_generic_yaml_root_list_and_list_keys() -> None:
    assert set(by_key(generic("- one\n- name: x\n"))) == {"[0]", "[1].name"}
    assert set(by_key(generic("days:\n  - a\n  - b\n"))) == {"days.[0]", "days.[1]"}


def test_a_dot_in_a_key_is_escaped_the_way_transifex_does() -> None:
    assert set(by_key(generic("a.b: x\nc:\n  d.e: y\n"))) == {
        "a<TX_DOT>b",
        "c.d<TX_DOT>e",
    }


@pytest.mark.parametrize(
    "value",
    [
        "yes", "no", "on", "off", "true", "False", "12", "1.0", ".inf",
        "2001-12-14", "~", "null", "Null", "NULL", "0x1F", "1_000", "-3",
    ],
)  # fmt: skip
def test_typed_and_null_plain_values_are_not_entries(value: str) -> None:
    assert generic(f"a: {value}\nb: keep\n")[0].key == "b"
    assert len(generic(f"a: {value}\nb: keep\n")) == 1


def test_empty_values_are_not_entries_and_quoted_ones_are_text() -> None:
    text = (
        "a:\nb: ''\nc: \"\"\nd: 'yes'\ne: \"12\"\nf: '~'\ng: \"null\"\nh: nil\ni: ~ x\n"
    )
    found = by_key(generic(text))
    assert set(found) == {"d", "e", "f", "g", "h", "i"}
    assert found["d"].text == "yes" and found["f"].text == "~"


def test_text_that_only_looks_typed_is_text() -> None:
    found = by_key(generic("a: 1.2.3\nb: 12abc\nc: yes please\nd: 2001-12\n"))
    assert set(found) == {"a", "b", "c", "d"}


def test_null_plural_forms_are_dropped_and_an_empty_plural_is_no_entry() -> None:
    text = "fr:\n  items:\n    one: ~\n    other: '%{count} articles'\n  none:\n    one: ~\n    other: ~\n"
    found = by_key(rails(text))
    assert found["items"].plurals == {"other": "%{count} articles"}
    assert "none" not in found


def test_entries_through_an_alias_or_a_merge_are_not_entries() -> None:
    text = (
        "base: &b\n  x: one\n  y: two\n"
        "copy: *b\n"
        "merged:\n  <<: *b\n  y: own\n"
        "plain: &p text\n"
        "again: *p\n"
        "list:\n  - *p\n  - own item\n"
    )
    found = by_key(generic(text))
    assert set(found) == {"base.x", "base.y", "merged.y", "plain", "list.[1]"}
    assert all(entry.flags == () for entry in found.values())
    assert found["merged.y"].text == "own"


def test_a_plural_through_an_alias_or_a_merge_is_not_an_entry() -> None:
    text = (
        "en:\n"
        "  items: &i\n    one: a\n    other: b\n"
        "  copy: *i\n"
        "  partly:\n    <<: *i\n    other: own\n"
    )
    found = by_key(rails(text))
    assert set(found) == {"items", "partly"}
    assert found["partly"].plurals == {"other": "own"}


def test_flow_lists_anchors_and_tags_give_their_entries() -> None:
    text = "en:\n  days: [Sun, Mon]\n  a: &x one\n  b: !!str two\n  c: {k: v}\n"
    assert set(by_key(rails(text))) == {
        "days.[0]",
        "days.[1]",
        "a",
        "b",
        "c.k",
    }


def test_unsupported_yaml_is_a_parse_error_with_its_own_rule() -> None:
    caught = error("a: 1\n---\nb: 2\n", "YAML_GENERIC")
    assert (caught.rule, caught.line) == ("yaml-unsupported", 2)
    assert "second document" in caught.message
    assert error("? a\n: b\n", "YAML_GENERIC").rule == "yaml-unsupported"
    finding = caught.finding("a.yml")
    assert (finding.type, finding.rule) == ("syntax", "yaml-unsupported")


def test_a_yaml_error_is_a_file_parse_error() -> None:
    caught = error("a: 1\nb: 2\na: 3\n", "YAML_GENERIC")
    assert (caught.rule, caught.line) == ("file-parse", 3)


def test_a_scalar_root_of_generic_yaml_is_a_parse_error() -> None:
    assert error("just text\n", "YAML_GENERIC").rule == "file-parse"


def test_unknown_format_is_refused() -> None:
    with pytest.raises(ValueError):
        yaml_parser.parse_text("a: b\n", "PO")


def test_parse_reads_a_file_with_bom_and_crlf(tmp_path: Path) -> None:
    path = tmp_path / "en.yml"
    path.write_bytes(b"\xef\xbb\xbfen:\r\n  hi: Hello\r\n  bye: Bye\r\n")
    found = by_key(yaml_parser.parse(path, "YML"))
    assert found["bye"].line == 3


def test_undecodable_file_is_a_parse_error(tmp_path: Path) -> None:
    path = tmp_path / "bad.yml"
    path.write_bytes(b"en:\n  a: ok\n  b: \xff\xfe\n")
    with pytest.raises(ParseError) as caught:
        yaml_parser.parse(path, "YML")
    assert (caught.value.rule, caught.value.line) == ("file-parse", 3)


def test_a_str_tag_makes_a_typed_looking_value_text() -> None:
    found = by_key(generic("a: !!str 12\nb: !!int 12\nc: !!str yes\nd: 12\n"))
    assert set(found) == {"a", "c"}
    assert found["a"].text == "12"


def test_a_custom_tag_is_the_context_and_part_of_the_key() -> None:
    found = by_key(
        rails("en:\n  title: !html Hello\n  other: !x.y-z 12\n  plain: text\n")
    )
    assert set(found) == {"html\x04title", "x.y-z\x04other", "plain"}
    assert found["html\x04title"].context == "html"
    assert found["html\x04title"].text == "Hello"
    assert found["plain"].context is None


def test_a_bare_or_odd_tag_is_not_a_context() -> None:
    found = by_key(generic("a: ! x\nb: !<t> y\n"))
    assert set(found) == {"a", "b"}


@pytest.mark.parametrize("escape", ["\\ud800", "\\udfff", "\\ud83d\\ude00"])
def test_a_surrogate_escape_in_a_double_quoted_value_is_a_parse_error(
    escape: str,
) -> None:
    caught = error(f'a: 1\nb: "x {escape}"\n', "YAML_GENERIC")
    assert (caught.rule, caught.line) == ("file-parse", 2)
    assert "not a character" in caught.message


def test_a_four_digit_escape_for_a_real_character_still_reads() -> None:
    assert generic('a: "caf\\u00e9 \\U0001F600"\n')[0].text == "caf\u00e9 \U0001f600"


def test_list_positions_skip_items_that_are_null_or_typed() -> None:
    text = (
        "a:\n  - 1\n  - two\n  - three\n"
        "b: [2, four, ~, five]\n"
        "c:\n  - ~\n  - ''\n  - six\n"
        "d:\n  -\n  - seven\n"
        "e:\n  - yes\n  - [x, 3, y]\n"
    )
    found = by_key(generic(text))
    assert {k: v.text for k, v in found.items()} == {
        "a.[0]": "two",
        "a.[1]": "three",
        "b.[0]": "four",
        "b.[1]": "five",
        "c.[1]": "six",
        "d.[0]": "seven",
        "e.[0].[0]": "x",
        "e.[0].[1]": "y",
    }


def test_typed_values_follow_pyyamls_resolver_edges() -> None:
    text = (
        "t1: 08:00\nt2: 0:12\nt3: -.5\nt4: +.5\nt5: 1.5e3\nt6: 12 monkeys\n"
        "s1: 17:30\ns2: .5\ns3: 1:2:3\ns4: 1_0\ns5: 012\ns6: 1.5e+3\ns7: 1.\n"
        "s8: 0x1F\ns9: +12\ns10: -0b101\n"
    )
    found = by_key(generic(text))
    assert set(found) == {"t1", "t2", "t3", "t4", "t5", "t6"}


def test_the_typed_rule_agrees_with_pyyaml_on_generated_scalars() -> None:
    yaml = pytest.importorskip("yaml")
    import random

    resolver = yaml.resolver.Resolver()
    str_tag = "tag:yaml.org,2002:str"
    rng = random.Random(9)
    pieces = list("0123456789") + [
        "_",
        ".",
        ":",
        "-",
        "+",
        "e",
        "E",
        "x",
        "b",
        "T",
        " ",
    ]
    pieces += ["yes", "No", "true", "OFF", "inf", "nan", "~", "null", "2001-12-14"]
    checked = 0
    for _ in range(3000):
        value = "".join(rng.choice(pieces) for _ in range(rng.randint(1, 6)))
        if value != value.strip() or "<<" in value or value == "=" or not value:
            continue
        typed = resolver.resolve(yaml.ScalarNode, value, (True, False)) != str_tag
        try:
            entries = generic(f"k: {value}\n")
        except ParseError:  # not a plain scalar at all (`x:`, `- `, `: `)
            continue
        assert (entries == []) == typed, value
        checked += 1
    assert checked > 1000


@pytest.mark.parametrize(
    "tag", ["!!int", "!!float", "!!bool", "!!null", "!!binary", "!!timestamp"]
)
def test_a_core_tag_other_than_str_makes_the_value_typed(tag: str) -> None:
    assert generic(f"a: {tag} abc\nb: {tag} 'x'\n") == []


def test_only_str_and_custom_tags_make_text() -> None:
    found = by_key(generic("a: !!str 12\nb: !custom 12\nc: !!int 12\n"))
    assert set(found) == {"a", "custom\x04b"}
