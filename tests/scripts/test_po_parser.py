"""Tests for the PO and POT locale parser."""

from __future__ import annotations

from pathlib import Path
from typing import Dict

import po_parser
from locale_model import ParsedFile, Unit


def by_key(parsed: ParsedFile) -> Dict[str, Unit]:
    return {unit.key: unit for unit in parsed.units}


def parse(text: str) -> ParsedFile:
    return po_parser.parse_text(text)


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


def test_header_entries_and_spans() -> None:
    parsed = parse(DJANGO)
    assert parsed.errors == [] and parsed.not_checked is None
    assert parsed.format == "PO"
    assert parsed.language == "fr"
    assert parsed.header["Language"] == "fr"
    assert po_parser.nplurals(parsed) == 3
    units = by_key(parsed)
    assert set(units) == {
        "Hello %(name)s",
        "menu\x04File",
        "%(count)d item",
        "A long text on two lines",
        "Maybe",
    }
    hello = units["Hello %(name)s"]
    assert hello.kind == "string"
    assert hello.source_text == "Hello %(name)s"
    assert hello.flags == ("python-format",)
    value = hello.values[0]
    assert value.text == "Bonjour %(name)s"
    assert value.raw == '"Bonjour %(name)s"'
    assert DJANGO[value.span[0] : value.span[1]] == value.raw
    assert (value.line, value.end_line, value.col) == (13, 13, 8)
    assert hello.line == 12


def test_msgctxt_plural_and_continuation_lines() -> None:
    units = by_key(parse(DJANGO))
    plural = units["%(count)d item"]
    assert plural.kind == "plural"
    assert plural.source_text == "%(count)d item"
    assert plural.source_plural == "%(count)d items"
    assert [(v.form, v.text) for v in plural.values] == [
        ("0", "%(count)d article"),
        ("1", "%(count)d articles"),
        ("2", "%(count)d articles"),
    ]
    long = units["A long text on two lines"]
    value = long.values[0]
    assert value.text == "Un long texte sur deux lignes"
    assert (value.line, value.end_line) == (29, 31)
    assert value.raw == '""\n"Un long texte "\n"sur deux lignes"'
    assert DJANGO[value.span[0] : value.span[1]] == value.raw


def test_fuzzy_and_empty_entries_are_untranslated_and_obsolete_are_skipped() -> None:
    units = by_key(parse(DJANGO))
    assert "Old" not in units
    assert "fuzzy" in units["Maybe"].flags
    assert po_parser.is_untranslated(units["Maybe"])
    assert not po_parser.is_untranslated(units["Hello %(name)s"])
    pot = parse(
        'msgid "A"\nmsgstr ""\n\nmsgid "B"\nmsgid_plural "Bs"\nmsgstr[0] ""\nmsgstr[1] ""\n'
    )
    assert all(po_parser.is_untranslated(unit) for unit in pot.units)


def test_no_header_gives_no_language_or_nplurals() -> None:
    parsed = parse('msgid "A"\nmsgstr "B"\n')
    assert parsed.language is None and parsed.header == {}
    assert po_parser.nplurals(parsed) is None


def test_pot_header_with_empty_language() -> None:
    parsed = parse(
        'msgid ""\nmsgstr ""\n"Language: \\n"\n"Plural-Forms: nplurals=INTEGER; plural=EXPRESSION;\\n"\n'
    )
    assert parsed.language is None
    assert po_parser.nplurals(parsed) is None


def test_escapes_are_decoded() -> None:
    parsed = parse('msgid "a\\tb\\n\\"q\\" \\\\ \\x41 \\101"\nmsgstr "x"\n')
    assert parsed.errors == []
    assert parsed.units[0].key == 'a\tb\n"q" \\ A A'
    assert parsed.units[0].values[0].text == "x"


def test_iso_8859_1_charset_is_read_from_the_header(tmp_path: Path) -> None:
    text = (
        'msgid ""\nmsgstr ""\n"Language: de\\n"\n'
        '"Content-Type: text/plain; charset=ISO-8859-1\\n"\n\n'
        'msgid "Cheese"\nmsgstr "K\u00e4se"\n'
    )
    path = tmp_path / "de.po"
    path.write_bytes(text.encode("iso-8859-1"))
    parsed = po_parser.parse(path)
    assert parsed.errors == []
    assert parsed.encoding == "iso8859-1"
    assert "ISO-8859-1" in parsed.header["Content-Type"]
    assert by_key(parsed)["Cheese"].values[0].text == "K\u00e4se"


def test_bom_and_crlf_keep_lines(tmp_path: Path) -> None:
    body = 'msgid "A"\r\nmsgstr "a"\r\n\r\nmsgid "B"\r\nmsgstr "b"\r\n'
    path = tmp_path / "x.po"
    path.write_bytes(b"\xef\xbb\xbf" + body.encode("utf-8"))
    parsed = po_parser.parse(path)
    assert parsed.errors == []
    units = by_key(parsed)
    assert units["B"].line == 4 and units["B"].values[0].line == 5
    value = units["B"].values[0]
    assert body[value.span[0] : value.span[1]] == '"b"'


def errors(text: str) -> list:  # type: ignore[type-arg]
    return [(e.rule, e.line) for e in parse(text).errors]


def test_keyword_out_of_order() -> None:
    assert errors('msgstr "a"\nmsgid "b"\n') == [("file-parse", 1)]
    assert errors('msgid "a"\nmsgid "b"\nmsgstr "c"\n') == [("file-parse", 2)]
    assert errors('msgid "a"\nmsgid_plural "as"\nmsgstr "c"\n') == [("file-parse", 3)]
    assert errors('msgid_plural "as"\nmsgid "a"\n') == [("file-parse", 1)]
    assert errors('msgid "a"\n\nmsgstr "c"\n') == [("file-parse", 1)]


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
    assert errors(text) == [("file-parse", 8)]


def test_text_that_is_not_po_is_an_error() -> None:
    assert errors('msgid "a"\nhello\nmsgstr "x"\n') == [("file-parse", 2)]
    assert errors('msgid "a" "b"\nmsgstr "x"\n') == [("file-parse", 1)]


def test_entry_without_msgstr() -> None:
    assert errors('msgid "a"\n') == [("file-parse", 1)]


def test_undecodable_file_is_a_parse_error(tmp_path: Path) -> None:
    path = tmp_path / "bad.po"
    path.write_bytes(b'msgid "a"\nmsgstr "\xff"\n')
    parsed = po_parser.parse(path)
    assert [(e.rule, e.line) for e in parsed.errors] == [("file-parse", 2)]
    assert parsed.units == []


def test_empty_file_has_no_units() -> None:
    parsed = parse("")
    assert parsed.errors == [] and parsed.units == []


def test_fuzzy_flag_of_an_obsolete_entry_does_not_reach_the_next_entry() -> None:
    text = '#, fuzzy\n#~ msgid "a"\n#~ msgstr "b"\nmsgid "c"\nmsgstr "d"\n'
    units = by_key(parse(text))
    assert units["c"].flags == ()
    assert not po_parser.is_untranslated(units["c"])


def test_a_comment_between_msgid_and_msgstr_is_a_parse_error() -> None:
    parsed = parse('msgid "a"\n# comment\nmsgstr "b"\n')
    assert [e.rule for e in parsed.errors] == ["file-parse"]


def test_huge_numbers_do_not_crash() -> None:
    digits = "9" * 5000
    parsed = parse(f'msgid "a"\nmsgid_plural "b"\nmsgstr[{digits}] "x"\n')
    assert [e.rule for e in parsed.errors] == ["file-parse"]
    header = parse(f'msgid ""\nmsgstr "Plural-Forms: nplurals={digits};\\n"\n')
    assert po_parser.nplurals(header) is None
