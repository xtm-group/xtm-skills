"""Tests for the XML reader and the Android string resources parser."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Dict, List, Tuple

import android_parser
import pytest
import xml_reader
from locale_entries import Entry, Finding, ParseError


def by_key(entries: List[Entry]) -> Dict[str, Entry]:
    return {entry.key: entry for entry in entries}


def error(text: str) -> ParseError:
    with pytest.raises(ParseError) as caught:
        android_parser.parse_text(text)
    return caught.value


def check(body: str) -> List[Finding]:
    text = f"<resources>\n{body}\n</resources>"
    return android_parser.format_findings(android_parser.parse_text(text), "s.xml")


def errors_of(raw: str) -> List[Tuple[str, str, str]]:
    """`(written text, rule, detail head)` of each format error in `raw`."""
    return [
        (raw[offset : offset + length], rule, detail.split(" ")[0])
        for offset, length, rule, detail in android_parser._format_errors(raw)
    ]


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


def test_entries_plurals_arrays_and_lines() -> None:
    entries = android_parser.parse_text(RESOURCES)
    found = by_key(entries)
    assert set(found) == {"app_name", "hello", "items", "colors[0]", "colors[1]"}
    assert (found["app_name"].text, found["app_name"].line) == ("Demo shop", 3)
    assert "<b>{name}</b>" in found["hello"].text
    assert "<xliff:g" in found["hello"].text
    assert found["items"].text == ""
    assert found["items"].plurals == {"one": "%d item", "other": "%d items"}
    assert found["items"].line == 6
    assert found["colors[1]"].text == "Blue"
    assert found["colors[1]"].line == 12
    assert all(entry.context is None for entry in entries)


def test_translatable_false_skipped_unless_source() -> None:
    assert "skip" not in by_key(android_parser.parse_text(RESOURCES))
    assert "skip" in by_key(android_parser.parse_text(RESOURCES, source=True))


def test_product_is_a_context_and_part_of_the_key() -> None:
    text = (
        "<resources>\n"
        '<string name="title" product="default">Home</string>\n'
        '<string name="title" product="tablet">Tablet home</string>\n'
        '<string name="title">Plain</string>\n'
        '<string-array name="a" product="tablet"><item>x</item></string-array>\n'
        "</resources>"
    )
    found = by_key(android_parser.parse_text(text))
    assert set(found) == {
        "default\x04title",
        "tablet\x04title",
        "title",
        "tablet\x04a[0]",
    }
    assert found["tablet\x04title"].context == "tablet"
    assert found["title"].context is None


def test_same_name_and_product_twice_is_one_duplicate_error() -> None:
    text = (
        "<resources>\n"
        '<string name="a" product="x">one</string>\n'
        '<string name="b">two</string>\n'
        '<string name="a" product="x">three</string>\n'
        "</resources>"
    )
    caught = error(text)
    assert (caught.rule, caught.line) == ("duplicate-key", 4)


def test_same_name_in_different_kinds_is_not_a_duplicate() -> None:
    text = (
        '<resources><string name="a">x</string>'
        '<plurals name="a"><item quantity="one">1</item></plurals></resources>'
    )
    assert len(android_parser.parse_text(text)) == 2


def test_plural_item_without_quantity_is_a_parse_error() -> None:
    text = (
        "<resources>\n"
        '<plurals name="p">\n'
        '<item quantity="one">a</item>\n'
        "<item>b</item>\n"
        "</plurals>\n"
        "</resources>"
    )
    caught = error(text)
    assert (caught.rule, caught.line, caught.col) == ("file-parse", 4, 1)
    assert "'p'" in caught.message and "quantity" in caught.message


def test_repeated_plural_quantity_is_duplicate_key() -> None:
    text = (
        "<resources>\n"
        '<plurals name="p">\n'
        '<item quantity="one">a</item>\n'
        '<item quantity="other">b</item>\n'
        '<item quantity="other">c</item>\n'
        "</plurals>\n"
        "</resources>"
    )
    caught = error(text)
    assert (caught.rule, caught.line) == ("duplicate-key", 5)
    assert "'other'" in caught.message and "'p'" in caught.message


def test_a_skipped_plural_is_still_checked_for_quantities() -> None:
    text = (
        '<resources><plurals name="p" translatable="false">'
        "<item>b</item></plurals></resources>"
    )
    assert error(text).rule == "file-parse"


def test_an_error_leaves_no_entries_even_after_good_ones() -> None:
    text = (
        '<resources><string name="a">x</string><string name="a">y</string></resources>'
    )
    with pytest.raises(ParseError):
        android_parser.parse_text(text)


def test_malformed_xml_gives_file_parse_with_line() -> None:
    caught = error("<resources>\n<string name='a'>x</strng>\n</resources>")
    assert (caught.rule, caught.line) == ("file-parse", 2)


def test_empty_text_is_file_parse() -> None:
    assert error("").rule == "file-parse"


def test_iso_8859_1_file_reads_right(tmp_path: Path) -> None:
    path = tmp_path / "strings.xml"
    body = (
        '<?xml version="1.0" encoding="ISO-8859-1"?>\n'
        '<resources><string name="a">caf\xe9</string></resources>\n'
    )
    path.write_bytes(body.encode("latin-1"))
    assert by_key(android_parser.parse(path))["a"].text == "caf\xe9"


@pytest.mark.parametrize("codec", ["utf-16", "utf-32"])
def test_utf16_and_utf32_with_a_mark_parse(tmp_path: Path, codec: str) -> None:
    path = tmp_path / "strings.xml"
    body = f'<?xml version="1.0" encoding="{codec.upper()}"?>\n<resources><string name="a">x</string></resources>\n'
    path.write_bytes(body.encode(codec))
    assert list(by_key(android_parser.parse(path))) == ["a"]


def test_bom_and_crlf_lines(tmp_path: Path) -> None:
    path = tmp_path / "strings.xml"
    body = '<resources>\r\n<string name="a">x</string>\r\n<string name="b">y</string>\r\n</resources>\r\n'
    path.write_bytes(b"\xef\xbb\xbf" + body.encode("utf-8"))
    found = by_key(android_parser.parse(path))
    assert found["a"].line == 2 and found["b"].line == 3


def test_decode_error_is_file_parse(tmp_path: Path) -> None:
    path = tmp_path / "strings.xml"
    path.write_bytes(b'<resources>\n<string name="a">\xff</string></resources>')
    with pytest.raises(ParseError) as caught:
        android_parser.parse(path)
    assert (caught.value.rule, caught.value.line) == ("file-parse", 2)


def test_utf7_surrogate_is_a_parse_error_not_a_crash(tmp_path: Path) -> None:
    path = tmp_path / "strings.xml"
    path.write_bytes(
        b'<?xml version="1.0" encoding="UTF-7"?>\n'
        b'<resources><string name="a">+2AA-</string></resources>'
    )
    with pytest.raises(ParseError) as caught:
        android_parser.parse(path)
    assert caught.value.line == 2


# xml reader


def test_xml_tree_positions() -> None:
    text = '<a>\n  <b x="1">hi</b>\n  <c/>\n</a>'
    document = xml_reader.parse(text)
    assert document.root is not None
    first, second = document.root.children
    assert (first.line, first.col) == (2, 3)
    assert document.inner(first) == "hi"
    assert document.inner(second) == "" and second.line == 3
    assert text[document.root.inner_start : document.root.inner_end].startswith(
        "\n  <b"
    )


def test_columns_stay_right_after_non_ascii_text() -> None:
    text = '<resources>\n<string name="a">é€😀</string><string name="b">x</string>\n</resources>'
    root = xml_reader.parse(text).root
    assert root is not None
    assert (root.children[1].line, root.children[1].col) == (2, 30)


@pytest.mark.parametrize(
    "text, line",
    [
        ('<?xml version="1.0"?>\n<!DOCTYPE r [\n<!ENTITY big "lol">\n]>\n<r/>', 2),
        ('<!DOCTYPE r [<!ENTITY e SYSTEM "file:///nope">]><r/>', 1),
        (
            '<?xml version="1.0"?>\n<!DOCTYPE r SYSTEM "http://x.test/x.dtd">\n<r>&e;</r>',
            2,
        ),
        ("<!DOCTYPE resources>\n<resources/>", 1),
    ],
)
def test_any_doctype_is_refused_at_its_line(text: str, line: int) -> None:
    with pytest.raises(ParseError) as caught:
        xml_reader.parse(text)
    assert (caught.value.rule, caught.value.line) == (
        "xml-entities-not-supported",
        line,
    )


def test_xml_reader_raises_one_error_type() -> None:
    for text in ("", "<a>", "<a></b>", "no xml"):
        with pytest.raises(ParseError) as caught:
            xml_reader.parse(text)
        assert caught.value.rule == "file-parse"


def test_deeply_nested_xml_is_read_or_refused_never_a_crash() -> None:
    text = "<a>" * 20000 + "</a>" * 20000
    try:
        document = xml_reader.parse(text)
    except ParseError as exc:
        assert exc.rule == "file-parse"
    else:
        assert document.root is not None
        assert len(document.root.iter("a")) == 19999


# format findings


def test_quotes_and_apostrophes_are_findings_on_the_entry_line() -> None:
    found = check(
        '  <string name="a">Don\'t</string>\n'
        '  <string name="b">Say "hi"</string>\n'
        '  <string name="c">Don\\\'t</string>\n'
        '  <string name="d">"Don\'t say \\"hi\\""</string>\n'
        '  <string name="e"><b attr="it\'s">ok</b></string>'
    )
    assert [(f.key, f.line, f.type, f.rule) for f in found] == [
        ("a", 2, "syntax", "android-escape"),
        ("b", 3, "syntax", "android-escape"),
        ("b", 3, "syntax", "android-escape"),
    ]
    assert found[0].file == "s.xml" and found[0].col is None


def test_plural_forms_are_checked_and_named() -> None:
    found = check(
        '<plurals name="p"><item quantity="one">it\'s</item>'
        '<item quantity="other">ok</item></plurals>'
    )
    assert [(f.key, f.plural_form) for f in found] == [("p", "one")]


def test_a_partly_quoted_value_gives_only_the_two_quote_findings() -> None:
    assert errors_of('Say "it\'s" ok') == [
        ('"', "android-escape", "an"),
        ('"', "android-escape", "an"),
    ]


def test_a_gt_inside_an_attribute_is_not_the_end_of_the_tag() -> None:
    assert errors_of('<xliff:g id="x" example=">">%s</xliff:g>') == []


def test_an_apostrophe_outside_quotes_after_a_quote_is_found() -> None:
    assert [(w, r) for w, r, _ in errors_of('"say "it\'s" now"')] == [
        ('"', "android-escape"),
        ("'", "android-escape"),
        ('"', "android-escape"),
    ]


def test_a_whole_value_in_quotes_allows_apostrophes() -> None:
    assert errors_of('"Don\'t say \\"hi\\""') == []


def test_bad_escapes() -> None:
    assert errors_of("line\\x") == [("\\", "android-bad-escape", "\\x")]
    assert errors_of("\\u00e9 \\n \\t \\@ \\? \\\\ \\' \\\"") == []
    assert [w for w, *_ in errors_of("\\u12 end\\")] == ["\\", "\\"]


def test_cdata_is_text_and_a_comment_is_skipped() -> None:
    assert errors_of("<![CDATA[a > b' c]]>") == [("'", "android-escape", "an")]
    assert errors_of("x<!-- a > ' -->y") == []
    assert errors_of("<![CDATA[<b>Don\\'t</b>]]>") == []


def test_references_count_as_the_character_and_span_what_is_written() -> None:
    raw = "it&apos;s &#39; &#x27; say &quot;hi&#34; &#x22;"
    assert [w for w, *_ in errors_of(raw)] == [
        "&apos;",
        "&#39;",
        "&#x27;",
        "&quot;",
        "&#34;",
        "&#x22;",
    ]
    assert errors_of("it\\&apos;s \\&#x22;") == []


def test_an_escape_does_not_reach_past_an_inline_tag() -> None:
    assert errors_of("a\\<b>'</b>") == [
        ("\\", "android-bad-escape", "\\"),
        ("'", "android-escape", "an"),
    ]
    assert errors_of("a\\<![CDATA[']]>") == []


def test_a_backslash_before_each_finding_clears_it() -> None:
    raw = '<![CDATA[<b>Don\'t</b> say "hi"]]> it&apos;s &#39; &quot;x&#34;'
    found = android_parser._format_errors(raw)
    assert len(found) == 7
    for offset, _, _, _ in sorted(found, reverse=True):
        raw = raw[:offset] + "\\" + raw[offset:]
    assert android_parser._format_errors(raw) == []


def test_parsing_and_checking_40000_strings_is_fast() -> None:
    body = "".join(
        f'<string name="k{i}">v\\\'{i} <b>x</b> &quot;q&quot;</string>\n'
        for i in range(40000)
    )
    text = f"<resources>\n{body}</resources>"
    start = time.perf_counter()
    entries = android_parser.parse_text(text)
    android_parser.format_findings(entries, "s.xml")
    assert time.perf_counter() - start < 20
    assert len(entries) == 40000 and entries[-1].line == 40001


def test_a_string_or_array_item_with_no_text_is_not_a_string() -> None:
    text = (
        "<resources>\n"
        '<string name="empty"></string><string name="blank">  </string>\n'
        '<string name="kept">Kept</string>\n'
        '<string-array name="list"><item>A</item><item></item><item>C</item>'
        "</string-array>\n</resources>"
    )
    assert list(by_key(android_parser.parse_text(text))) == [
        "kept",
        "list[0]",
        "list[2]",
    ]


def test_a_plural_with_some_empty_items_is_a_parse_error() -> None:
    some = (
        '<resources><plurals name="p"><item quantity="one"> </item>'
        '<item quantity="other">%d</item></plurals></resources>'
    )
    assert error(some).rule == "file-parse"


def test_a_plural_with_only_empty_items_is_no_string() -> None:
    none = (
        '<resources><plurals name="p"><item quantity="one"></item>'
        '<item quantity="other"> </item></plurals><string name="k">K</string>'
        "</resources>"
    )
    assert list(by_key(android_parser.parse_text(none))) == ["k"]


def test_a_string_and_a_plural_of_one_name_get_the_tag_in_the_context() -> None:
    text = (
        "<resources>\n"
        '<string name="a">A</string>\n'
        '<plurals name="a"><item quantity="other">%d a</item></plurals>\n'
        '<plurals name="b"><item quantity="other">%d b</item></plurals>\n'
        '<string name="b">B</string>\n'
        '<string name="c" product="tablet">C</string>\n'
        '<plurals name="c" product="tablet"><item quantity="other">%d c</item></plurals>\n'
        "</resources>"
    )
    found = by_key(android_parser.parse_text(text))
    assert list(found) == [
        "a",
        "plurals\x04a",
        "b",
        "string\x04b",
        "tablet\x04c",
        "tabletplurals\x04c",
    ]
    assert found["plurals\x04a"].context == "plurals"
    assert found["a"].context is None
    assert found["tabletplurals\x04c"].context == "tabletplurals"
