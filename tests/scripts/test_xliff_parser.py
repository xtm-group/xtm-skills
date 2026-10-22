"""Tests for the XLIFF 1.2 and 2.0 parser."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Tuple

import xliff_parser
from locale_model import ParsedFile, Unit


def by_key(parsed: ParsedFile) -> Dict[str, Unit]:
    return {unit.key: unit for unit in parsed.units}


V12 = """\
<?xml version="1.0" encoding="utf-8"?>
<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">
  <file original="app.txt" source-language="en" target-language="fr" datatype="plaintext">
    <body>
      <trans-unit id="greet">
        <source>Hello <g id="1">{name}</g><x id="2"/></source>
        <target>Bonjour <g id="1">{name}</g><x id="2"/></target>
      </trans-unit>
      <trans-unit id="empty">
        <source>Empty</source>
        <target></target>
      </trans-unit>
      <trans-unit id="missing">
        <source>Missing</source>
      </trans-unit>
    </body>
  </file>
</xliff>
"""

V20 = """\
<?xml version="1.0" encoding="utf-8"?>
<xliff version="2.0" xmlns="urn:oasis:names:tc:xliff:document:2.0" srcLang="en" trgLang="de">
  <file id="f1">
    <unit id="u1">
      <segment>
        <source>Press <pc id="1">OK</pc> <ph id="2"/></source>
        <target>Druecken Sie <pc id="1">OK</pc> <ph id="2"/></target>
      </segment>
    </unit>
    <unit id="u2">
      <segment>
        <source>Nothing yet</source>
        <target/>
      </segment>
    </unit>
  </file>
</xliff>
"""


def test_xliff_12_units_markup_and_untranslated() -> None:
    parsed = xliff_parser.parse_text(V12)
    assert parsed.errors == []
    assert parsed.format == "XLIFF"
    assert parsed.language == "fr"
    units = by_key(parsed)
    assert list(units) == ["greet", "empty", "missing"]
    greet = units["greet"]
    assert greet.source_text == 'Hello <g id="1">{name}</g><x id="2"/>'
    value = greet.values[0]
    assert value.raw == 'Bonjour <g id="1">{name}</g><x id="2"/>'
    assert V12[value.span[0] : value.span[1]] == value.raw
    assert value.line == 7
    assert greet.line == 5
    assert not xliff_parser.is_untranslated(greet)
    assert xliff_parser.is_untranslated(units["empty"])
    assert xliff_parser.is_untranslated(units["missing"])
    assert units["missing"].values[0].text == ""


def test_xliff_20_units_and_empty_target() -> None:
    parsed = xliff_parser.parse_text(V20)
    assert parsed.errors == []
    assert parsed.language == "de"
    units = by_key(parsed)
    assert list(units) == ["u1", "u2"]
    assert units["u1"].source_text == 'Press <pc id="1">OK</pc> <ph id="2"/>'
    assert units["u1"].values[0].raw.startswith("Druecken Sie <pc")
    assert units["u1"].values[0].line == 7
    assert xliff_parser.is_untranslated(units["u2"])
    assert not xliff_parser.is_untranslated(units["u1"])


def test_several_files_prefix_the_key() -> None:
    text = """\
<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">
  <file original="a.txt"><body>
    <trans-unit id="1"><source>A</source><target>a</target></trans-unit>
  </body></file>
  <file original="b.txt"><body>
    <trans-unit id="1"><source>B</source><target>b</target></trans-unit>
  </body></file>
</xliff>
"""
    parsed = xliff_parser.parse_text(text)
    assert parsed.errors == []
    assert list(by_key(parsed)) == ["a.txt:1", "b.txt:1"]


def test_malformed_xml_gives_file_parse_with_line() -> None:
    text = V12.replace(
        "</source>\n        <target>Bonjour", "</sourc>\n        <target>Bonjour"
    )
    parsed = xliff_parser.parse_text(text)
    assert not parsed.parseable
    assert parsed.errors[0].rule == "file-parse"
    assert parsed.errors[0].line == 6


def test_doctype_with_entity_is_refused() -> None:
    text = (
        '<?xml version="1.0"?>\n'
        '<!DOCTYPE xliff [\n<!ENTITY boom "x">\n]>\n'
        '<xliff version="1.2"><file original="a"><body>'
        '<trans-unit id="1"><source>&boom;</source></trans-unit>'
        "</body></file></xliff>\n"
    )
    parsed = xliff_parser.parse_text(text)
    assert parsed.units == []
    assert parsed.errors[0].rule == "xml-entities-not-supported"
    assert parsed.errors[0].line == 3


def test_repeated_unit_id_in_one_file_is_duplicate_key() -> None:
    text = V12.replace('id="empty"', 'id="greet"')
    parsed = xliff_parser.parse_text(text)
    assert parsed.errors[0].rule == "duplicate-key"
    assert parsed.errors[0].line == 9
    text20 = V20.replace('id="u2"', 'id="u1"')
    assert xliff_parser.parse_text(text20).errors[0].rule == "duplicate-key"


def test_same_id_in_different_files_is_not_a_duplicate() -> None:
    text = V12.replace(
        "</file>",
        "</file><file original='b'><body>"
        '<trans-unit id="greet"><source>S</source></trans-unit></body></file>',
    )
    parsed = xliff_parser.parse_text(text)
    assert parsed.errors == []
    assert "app.txt:greet" in by_key(parsed)


def test_not_xliff_root_is_a_parse_error() -> None:
    parsed = xliff_parser.parse_text("<resources/>")
    assert parsed.errors and parsed.errors[0].rule == "file-parse"


def test_parse_reads_a_file_and_reports_bad_encoding(tmp_path: Path) -> None:
    good = tmp_path / "a.xlf"
    good.write_text(V12, encoding="utf-8")
    assert xliff_parser.parse(good).errors == []
    bad = tmp_path / "b.xlf"
    bad.write_bytes(b'<?xml version="1.0" encoding="utf-8"?>\n<xliff>\xff</xliff>')
    assert xliff_parser.parse(bad).errors


def test_a_prefixed_namespace_is_read() -> None:
    text = (
        '<x:xliff xmlns:x="urn:oasis:names:tc:xliff:document:2.0" version="2.0" '
        'trgLang="fr"><x:file id="1"><x:unit id="u"><x:segment>'
        "<x:source>a</x:source><x:target>b</x:target></x:segment></x:unit>"
        "</x:file></x:xliff>"
    )
    parsed = xliff_parser.parse_text(text)
    assert parsed.errors == []
    assert [unit.key for unit in parsed.units] == ["u"]
    assert parsed.language == "fr"


def test_deep_nesting_is_not_a_crash() -> None:
    text = (
        '<xliff version="1.2"><file>' + "<g>" * 3000 + "</g>" * 3000 + "</file></xliff>"
    )
    parsed = xliff_parser.parse_text(text)
    assert parsed.units == []


class _CountingText(str):
    """A text that counts backward line searches, the per-value cost of a scan."""

    calls: List[Tuple[object, ...]] = []

    def rfind(self, *args: object) -> int:
        self.calls.append(args)
        return str.rfind(self, *args)  # type: ignore[arg-type]


def test_columns_on_one_long_line_do_not_rescan_the_line() -> None:
    units = "".join(
        f'<trans-unit id="{i}"><source>s</source><target>t{i}</target></trans-unit>'
        for i in range(2000)
    )
    text = _CountingText(
        f'<xliff version="1.2"><file><body>{units}</body></file></xliff>'
    )
    _CountingText.calls = []
    parsed = xliff_parser.parse_text(text)
    assert _CountingText.calls == []
    last = parsed.units[-1].values[0]
    assert (last.line, last.col) == (1, text.rindex("<target>") + 9)
