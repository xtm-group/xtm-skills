"""Tests for the PO and POT locale parser."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Tuple

import po_parser
import pytest
from locale_entries import Entry, ParseError


def by_key(entries: List[Entry]) -> Dict[str, Entry]:
    return {entry.key: entry for entry in entries}


def parse(text: str) -> List[Entry]:
    return po_parser.parse_text(text)


def error(text: str) -> ParseError:
    with pytest.raises(ParseError) as caught:
        po_parser.parse_text(text)
    return caught.value


def errors(text: str) -> List[Tuple[str, int]]:
    caught = error(text)
    return [(caught.rule, caught.line)]


DJANGO = """\
# Sample catalog
msgid ""
msgstr ""
"Project-Id-Version: demo 1.0\\n"
"Language: fr\\n"
"MIME-Version: 1.0\\n"
"Content-Type: text/plain; charset=UTF-8\\n"
"Plural-Forms: nplurals=3; plural=(n == 0 || n == 1) ? 0 : n != 0 && n % 1000000 == 0 ? 1 : 2;\\n"

#: app/views.py:10
#, python-format
msgid "Hello %(name)s"
msgstr "Bonjour %(name)s"

msgctxt "menu"
msgid "File"
msgstr "Fichier"

#: app/views.py:20
#, python-format
msgid "%(count)d item"
msgid_plural "%(count)d items"
msgstr[0] "%(count)d article"
msgstr[1] "%(count)d articles"
msgstr[2] "%(count)d articles"

msgid "A long text "
"on two lines"
msgstr ""
"Un long texte "
"sur deux lignes"

#, fuzzy
msgid "Maybe"
msgstr "Peut-etre"

#~ msgid "Old"
#~ msgstr "Ancien"
"""


def test_entries_context_source_flags_and_lines() -> None:
    entries = by_key(parse(DJANGO))
    assert set(entries) == {
        "Hello %(name)s",
        "menu\x04File",
        "%(count)d item",
        "A long text on two lines",
        "Maybe",
    }
    hello = entries["Hello %(name)s"]
    assert (hello.text, hello.source, hello.context) == (
        "Bonjour %(name)s",
        "Hello %(name)s",
        None,
    )
    assert hello.flags == ("python-format",)
    assert hello.line == 12
    menu = entries["menu\x04File"]
    assert (menu.context, menu.source, menu.text) == ("menu", "File", "Fichier")
    assert menu.line == 15
    assert entries["A long text on two lines"].text == "Un long texte sur deux lignes"


def test_plurals_are_numbered_forms() -> None:
    plural = by_key(parse(DJANGO))["%(count)d item"]
    assert plural.text == ""
    assert plural.plurals == {
        "0": "%(count)d article",
        "1": "%(count)d articles",
        "2": "%(count)d articles",
    }


def test_header_is_not_an_entry_but_is_read() -> None:
    entries, header = po_parser.parse_catalog(DJANGO)
    assert "" not in by_key(entries)
    assert header["Language"] == "fr"
    assert po_parser.header_nplurals(header) == 3


def test_obsolete_entries_are_dropped_and_fuzzy_is_untranslated() -> None:
    entries = by_key(parse(DJANGO))
    assert "Old" not in entries
    assert entries["Maybe"].untranslated
    assert not entries["Hello %(name)s"].untranslated
    pot = parse(
        'msgid "A"\nmsgstr ""\n\nmsgid "B"\nmsgid_plural "Bs"\nmsgstr[0] ""\nmsgstr[1] ""\n'
    )
    assert len(pot) == 2 and all(entry.untranslated for entry in pot)


def test_whitespace_only_msgstr_is_a_translation() -> None:
    assert not parse('msgid "a"\nmsgstr " "\n')[0].untranslated


def test_no_header_gives_no_nplurals() -> None:
    _, header = po_parser.parse_catalog('msgid "A"\nmsgstr "B"\n')
    assert header == {} and po_parser.header_nplurals(header) is None


def test_pot_header_with_placeholder_nplurals() -> None:
    _, header = po_parser.parse_catalog(
        'msgid ""\nmsgstr ""\n"Language: \\n"\n"Plural-Forms: nplurals=INTEGER; plural=EXPRESSION;\\n"\n'
    )
    assert po_parser.header_nplurals(header) is None


def test_c_escapes_are_decoded() -> None:
    entries = parse('msgid "a\\tb\\n\\"q\\" \\\\ \\a\\b\\f\\v\\r"\nmsgstr "x"\n')
    assert entries[0].key == 'a\tb\n"q" \\ \a\b\f\v\r'


def test_octal_and_hex_escapes_are_bytes_in_the_charset() -> None:
    head = 'msgid ""\nmsgstr "Content-Type: text/plain; charset=%s\\n"\n\n'
    utf8 = head % "UTF-8"
    for raw in ("\\303\\251", "\\xc3\\xa9", "\\303\\xa9"):
        assert parse(utf8 + 'msgid "a"\nmsgstr "%s"\n' % raw)[0].text == "é"
    assert parse(utf8 + 'msgid "a"\nmsgstr "\\101\\x42"\n')[0].text == "AB"
    latin = head % "ISO-8859-1"
    assert parse(latin + 'msgid "a"\nmsgstr "\\351"\n')[0].text == "é"
    assert parse(latin + 'msgid "a"\nmsgstr "\\777"\n')[0].text == "ÿ"
    assert parse(latin + 'msgid "a"\nmsgstr "\\x141"\n')[0].text == "A"


def test_a_lone_lead_byte_in_utf8_is_a_parse_error() -> None:
    caught = error('msgid "a"\nmsgstr "x\\303"\n')
    assert (caught.rule, caught.line) == ("file-parse", 2)
    assert "not valid utf-8" in caught.message


def test_iso_8859_1_charset_is_read_from_the_header(tmp_path: Path) -> None:
    text = (
        'msgid ""\nmsgstr ""\n"Language: de\\n"\n'
        '"Content-Type: text/plain; "\n"charset=ISO-8859-1\\n"\n\n'
        'msgid "Cheese"\nmsgstr "K\u00e4se"\n'
    )
    path = tmp_path / "de.po"
    path.write_bytes(text.encode("iso-8859-1"))
    assert by_key(po_parser.parse(path))["Cheese"].text == "K\u00e4se"


def test_bom_and_crlf_keep_lines(tmp_path: Path) -> None:
    body = 'msgid "A"\r\nmsgstr "a"\r\n\r\nmsgid "B"\r\nmsgstr "b"\r\n'
    path = tmp_path / "x.po"
    path.write_bytes(b"\xef\xbb\xbf" + body.encode("utf-8"))
    entries = by_key(po_parser.parse(path))
    assert entries["B"].line == 4


def test_plural_index_must_be_the_next_one() -> None:
    head = 'msgid "a"\nmsgid_plural "as"\n'
    for forms, line in (
        ('msgstr[0] "x"\nmsgstr[2] "z"\n', 4),
        ('msgstr[0] "x"\nmsgstr[0] "y"\n', 4),
        ('msgstr[1] "y"\nmsgstr[0] "x"\nmsgstr[2] "z"\n', 3),
    ):
        caught = error(head + forms)
        assert (caught.message, caught.line) == ("plural form has wrong index", line)
    assert parse(head + 'msgstr[0] "x"\nmsgstr[1] "y"\n')[0].plurals == {
        "0": "x",
        "1": "y",
    }


def test_a_blank_line_is_whitespace() -> None:
    assert parse('msgid "a"\n\nmsgstr "b"\n')[0].text == "b"
    assert parse('msgid "a"\nmsgstr "b"\n\n"c"\n')[0].text == "bc"
    assert parse('msgid "a"\nmsgid_plural "as"\n\nmsgstr[0] "x"\n\nmsgstr[1] "y"\n')[
        0
    ].plurals == {"0": "x", "1": "y"}


def test_flags_stay_with_the_next_entry_across_a_blank_line() -> None:
    entry = parse('#, fuzzy, c-format\n\nmsgid "Hello %s"\nmsgstr "Bonjour"\n')[0]
    assert entry.flags == ("fuzzy", "c-format")
    assert entry.untranslated


def test_fuzzy_flag_of_an_obsolete_entry_does_not_reach_the_next_entry() -> None:
    text = '#, fuzzy\n#~ msgid "a"\n#~ msgstr "b"\nmsgid "c"\nmsgstr "d"\n'
    entry = by_key(parse(text))["c"]
    assert entry.flags == () and not entry.untranslated


def test_keyword_out_of_order() -> None:
    assert errors('msgstr "a"\nmsgid "b"\n') == [("file-parse", 1)]
    assert errors('msgid "a"\nmsgid "b"\nmsgstr "c"\n') == [("file-parse", 2)]
    assert errors('msgid "a"\nmsgid_plural "as"\nmsgstr "c"\n') == [("file-parse", 3)]
    assert errors('msgid_plural "as"\nmsgid "a"\n') == [("file-parse", 1)]


def test_unterminated_string() -> None:
    assert errors('msgid "a"\nmsgstr "oops\n') == [("file-parse", 2)]
    assert errors('msgid "a"\nmsgstr "ok"\n"cont\n') == [("file-parse", 3)]


def test_bad_escape() -> None:
    assert errors('msgid "a"\nmsgstr "bad \\q"\n') == [("file-parse", 2)]
    assert errors('msgid "a"\nmsgstr "bad \\x"\n') == [("file-parse", 2)]


def test_escapes_that_msgfmt_rejects_are_errors() -> None:
    assert errors('msgid "a"\nmsgstr "it\\\'s"\n') == [("file-parse", 2)]
    assert errors('msgid "a"\nmsgstr "ok\\?"\n') == [("file-parse", 2)]
    assert errors('msgid "it\\\'s"\nmsgstr "x"\n') == [("file-parse", 1)]


def test_msgstr_index_without_msgid_plural() -> None:
    assert errors('msgid "a"\nmsgstr[0] "x"\n') == [("file-parse", 2)]


def test_duplicate_entry_is_reported_at_the_second() -> None:
    text = 'msgid "a"\nmsgstr "x"\n\nmsgctxt "c"\nmsgid "a"\nmsgstr "y"\n\nmsgid "a"\nmsgstr "z"\n'
    assert errors(text) == [("duplicate-key", 8)]


def test_text_that_is_not_po_is_an_error() -> None:
    assert errors('msgid "a"\nhello\nmsgstr "x"\n') == [("file-parse", 2)]
    assert errors('msgid "a" "b"\nmsgstr "x"\n') == [("file-parse", 1)]


def test_entry_without_msgstr() -> None:
    assert errors('msgid "a"\n') == [("file-parse", 1)]


def test_undecodable_file_is_a_parse_error(tmp_path: Path) -> None:
    path = tmp_path / "bad.po"
    path.write_bytes(b'msgid "a"\nmsgstr "\xff"\n')
    with pytest.raises(ParseError) as caught:
        po_parser.parse(path)
    assert (caught.value.rule, caught.value.line) == ("file-parse", 2)


def test_empty_file_has_no_entries() -> None:
    assert parse("") == []


def test_a_comment_between_msgid_and_msgstr_is_a_parse_error() -> None:
    assert error('msgid "a"\n# comment\nmsgstr "b"\n').rule == "file-parse"


def test_huge_numbers_do_not_crash() -> None:
    digits = "9" * 5000
    assert error(f'msgid "a"\nmsgid_plural "b"\nmsgstr[{digits}] "x"\n').rule == (
        "file-parse"
    )
    _, header = po_parser.parse_catalog(
        f'msgid ""\nmsgstr "Plural-Forms: nplurals={digits};\\n"\n'
    )
    assert po_parser.header_nplurals(header) is None
    assert parse('msgid "a"\nmsgstr "\\x%s"\n' % ("1" * 5000))[0].text
