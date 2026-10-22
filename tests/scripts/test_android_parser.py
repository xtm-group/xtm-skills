"""Tests for the XML reader and the Android string resources parser."""

from __future__ import annotations

from pathlib import Path
from typing import Dict

import android_parser
import xml_reader
from locale_model import ParsedFile, Unit


def by_key(parsed: ParsedFile) -> Dict[str, Unit]:
    return {unit.key: unit for unit in parsed.units}


RESOURCES = """\
<?xml version="1.0" encoding="utf-8"?>
<resources xmlns:xliff="urn:oasis:names:tc:xliff:document:1.2">
    <string name="app_name">Demo shop</string>
    <string name="hello">Hello <b>{name}</b>, <xliff:g id="n" example="3">%1$d</xliff:g> items</string>
    <string name="skip" translatable="false">Skip me</string>
    <plurals name="items">
        <item quantity="one">%d item</item>
        <item quantity="other">%d items</item>
    </plurals>
    <string-array name="colors">
        <item>Red</item>
        <item>Blue</item>
    </string-array>
</resources>
"""


def test_units_plurals_arrays_and_markup() -> None:
    parsed = android_parser.parse_text(RESOURCES)
    assert parsed.errors == [] and parsed.findings == []
    units = by_key(parsed)
    assert set(units) == {"app_name", "hello", "items", "colors[0]", "colors[1]"}
    assert units["app_name"].line == 3
    value = units["app_name"].values[0]
    assert value.text == "Demo shop"
    assert RESOURCES[value.span[0] : value.span[1]] == "Demo shop"
    assert value.line == 3 and value.col == 29
    hello = units["hello"].values[0]
    assert "<b>{name}</b>" in hello.raw and "<xliff:g" in hello.raw
    plural = units["items"]
    assert plural.kind == "plural"
    assert [v.form for v in plural.values] == ["one", "other"]
    assert [v.line for v in plural.values] == [7, 8]
    assert units["colors[1]"].values[0].text == "Blue"


def test_translatable_false_skipped_unless_source() -> None:
    assert "skip" not in by_key(android_parser.parse_text(RESOURCES))
    assert "skip" in by_key(android_parser.parse_text(RESOURCES, source=True))


def test_unescaped_quotes_are_findings_with_lines() -> None:
    text = (
        "<resources>\n"
        '  <string name="a">Don\'t</string>\n'
        '  <string name="b">Say "hi"</string>\n'
        '  <string name="c">Don\\\'t</string>\n'
        '  <string name="d">"Don\'t say \\"hi\\""</string>\n'
        '  <string name="e"><b attr="it\'s">ok</b></string>\n'
        "</resources>\n"
    )
    parsed = android_parser.parse_text(text, file="strings.xml")
    assert parsed.errors == []
    found = [(f.key, f.line, f.type, f.rule) for f in parsed.findings]
    assert found == [
        ("a", 2, "syntax", "android-escape"),
        ("b", 3, "syntax", "android-escape"),
        ("b", 3, "syntax", "android-escape"),
    ]
    assert parsed.findings[0].file == "strings.xml"
    assert parsed.findings[0].col == 23
    assert len(parsed.units) == 5


def test_quoted_value_with_unescaped_inner_quote() -> None:
    text = '<resources>\n<string name="a">"say "hi" now"</string>\n</resources>'
    parsed = android_parser.parse_text(text)
    assert [(f.line, f.rule) for f in parsed.findings] == [
        (2, "android-escape"),
        (2, "android-escape"),
    ]


def test_bad_escapes_are_findings() -> None:
    text = (
        "<resources>\n"
        '<string name="a">line\\x</string>\n'
        '<string name="b">\\u00e9 \\u12 \\n \\t \\@ \\? \\\\ end\\</string>\n'
        "</resources>"
    )
    parsed = android_parser.parse_text(text)
    assert [(f.key, f.line, f.rule) for f in parsed.findings] == [
        ("a", 2, "android-bad-escape"),
        ("b", 3, "android-bad-escape"),
        ("b", 3, "android-bad-escape"),
    ]


def test_malformed_xml_gives_file_parse_with_line() -> None:
    parsed = android_parser.parse_text(
        "<resources>\n<string name='a'>x</strng>\n</resources>"
    )
    assert not parsed.parseable
    assert parsed.errors[0].rule == "file-parse" and parsed.errors[0].line == 2


def test_empty_text_is_file_parse() -> None:
    parsed = android_parser.parse_text("")
    assert parsed.errors[0].rule == "file-parse"


def test_entity_declaration_is_refused() -> None:
    text = (
        '<?xml version="1.0"?>\n'
        '<!DOCTYPE resources [\n<!ENTITY big "lol">\n]>\n'
        '<resources><string name="a">&big;</string></resources>\n'
    )
    parsed = android_parser.parse_text(text)
    assert not parsed.parseable
    assert parsed.errors[0].rule == "xml-entities-not-supported"
    assert parsed.errors[0].line == 3


def test_external_entity_is_refused() -> None:
    parsed = android_parser.parse_text(
        '<!DOCTYPE r [<!ENTITY e SYSTEM "file:///nope">]><resources/>'
    )
    assert parsed.errors[0].rule == "xml-entities-not-supported"


def test_doctype_without_entities_is_read() -> None:
    parsed = android_parser.parse_text(
        '<!DOCTYPE resources>\n<resources><string name="a">x</string></resources>'
    )
    assert parsed.errors == [] and by_key(parsed)["a"].line == 2


def test_duplicate_name_is_duplicate_key() -> None:
    text = (
        "<resources>\n"
        '<string name="a">one</string>\n'
        '<string name="b">two</string>\n'
        '<string name="a">three</string>\n'
        "</resources>"
    )
    parsed = android_parser.parse_text(text)
    assert parsed.errors[0].rule == "duplicate-key" and parsed.errors[0].line == 4


def test_same_name_in_different_kinds_is_not_a_duplicate() -> None:
    text = (
        '<resources><string name="a">x</string>'
        '<plurals name="a"><item quantity="one">1</item></plurals></resources>'
    )
    assert android_parser.parse_text(text).errors == []


def test_iso_8859_1_file_reads_right(tmp_path: Path) -> None:
    path = tmp_path / "strings.xml"
    body = (
        '<?xml version="1.0" encoding="ISO-8859-1"?>\n'
        '<resources><string name="a">caf\xe9</string></resources>\n'
    )
    path.write_bytes(body.encode("latin-1"))
    parsed = android_parser.parse(path)
    assert parsed.errors == [] and parsed.encoding == "iso8859-1"
    assert by_key(parsed)["a"].values[0].text == "caf\xe9"


def test_bom_and_crlf_lines(tmp_path: Path) -> None:
    path = tmp_path / "strings.xml"
    body = '<resources>\r\n<string name="a">x</string>\r\n<string name="b">y</string>\r\n</resources>\r\n'
    path.write_bytes(b"\xef\xbb\xbf" + body.encode("utf-8"))
    parsed = android_parser.parse(path)
    assert parsed.errors == [] and parsed.encoding == "utf-8-sig"
    units = by_key(parsed)
    assert units["a"].line == 2 and units["b"].line == 3


def test_decode_error_is_file_parse(tmp_path: Path) -> None:
    path = tmp_path / "strings.xml"
    path.write_bytes(b'<resources>\n<string name="a">\xff</string></resources>')
    parsed = android_parser.parse(path)
    assert parsed.errors[0].rule == "file-parse" and parsed.errors[0].line == 2


def test_non_ascii_spans_use_characters() -> None:
    text = '<resources><string name="a">caf\xe9 ü</string><string name="b">z</string></resources>'
    units = by_key(android_parser.parse_text(text))
    span = units["b"].values[0].span
    assert text[span[0] : span[1]] == "z"


def test_xml_tree_positions() -> None:
    text = '<a>\n  <b x="1">hi</b>\n  <c/>\n</a>'
    document = xml_reader.parse(text)
    assert document.root is not None and document.error is None
    first, second = document.root.children
    assert (first.line, first.col) == (2, 3)
    assert document.inner(first) == "hi"
    assert document.inner(second) == "" and second.line == 3
    assert text[document.root.inner_start : document.root.inner_end].startswith(
        "\n  <b"
    )


def test_a_greater_than_inside_cdata_or_a_comment_is_not_a_tag_end() -> None:
    text = (
        "<resources>\n"
        '<string name="a"><![CDATA[a > b\' c "d"]]></string>\n'
        '<string name="b">x<!-- a > \' -->y</string>\n'
        "</resources>"
    )
    parsed = android_parser.parse_text(text)
    assert parsed.errors == [] and parsed.findings == []


def test_parsing_many_strings_is_linear() -> None:
    body = "".join(f'<string name="k{i}">v{i}</string>\n' for i in range(20000))
    parsed = android_parser.parse_text(f"<resources>\n{body}</resources>")
    assert len(parsed.units) == 20000
    assert parsed.units[-1].values[0].line == 20001


def test_columns_stay_right_after_non_ascii_text() -> None:
    text = (
        '<resources>\n<string name="a">é€😀</string><string name="b">x</string>\n'
        "</resources>"
    )
    value = by_key(android_parser.parse_text(text))["b"].values[0]
    assert (value.line, value.col) == (2, 47)
