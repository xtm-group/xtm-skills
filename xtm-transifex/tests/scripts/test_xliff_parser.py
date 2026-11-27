"""Tests for the XLIFF 1.2 and 2.0 parser."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List

import pytest
import xliff_parser
from locale_entries import Entry, ParseError


def by_key(entries: List[Entry]) -> Dict[str, Entry]:
    return {entry.key: entry for entry in entries}


def error(text: str) -> ParseError:
    with pytest.raises(ParseError) as caught:
        xliff_parser.parse_text(text)
    return caught.value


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


def test_xliff_12_entries_markup_and_untranslated() -> None:
    entries = xliff_parser.parse_text(V12)
    found = by_key(entries)
    assert list(found) == ["greet", "empty", "missing"]
    greet = found["greet"]
    assert greet.source == 'Hello <g id="1">{name}</g><x id="2"/>'
    assert greet.text == 'Bonjour <g id="1">{name}</g><x id="2"/>'
    assert (greet.line, greet.context, greet.plurals) == (5, None, {})
    assert not greet.untranslated
    assert found["empty"].untranslated and found["missing"].untranslated
    assert found["missing"].text == "" and found["missing"].source == "Missing"


def test_language_is_read_with_the_catalog() -> None:
    assert xliff_parser.parse_catalog(V12)[1] == "fr"
    assert xliff_parser.parse_catalog(V20)[1] == "de"


def test_xliff_20_entries_and_empty_target() -> None:
    found = by_key(xliff_parser.parse_text(V20))
    assert list(found) == ["u1", "u2"]
    assert found["u1"].source == 'Press <pc id="1">OK</pc> <ph id="2"/>'
    assert found["u1"].text.startswith("Druecken Sie <pc")
    assert found["u2"].untranslated and not found["u1"].untranslated


def test_a_unit_with_several_segments_is_keyed_by_index() -> None:
    text = V20.replace(
        '</segment>\n    </unit>\n    <unit id="u2">',
        "</segment><segment><source>B</source><target>b</target></segment>\n"
        '    </unit>\n    <unit id="u2">',
        1,
    )
    assert list(by_key(xliff_parser.parse_text(text))) == ["u1[0]", "u1[1]", "u2"]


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
    assert list(by_key(xliff_parser.parse_text(text))) == ["a.txt:1", "b.txt:1"]


def test_a_key_repeated_across_files_with_the_same_original_is_a_duplicate() -> None:
    text = """\
<xliff version="1.2">
  <file original="a"><body><trans-unit id="1"><source>x</source></trans-unit></body></file>
  <file original="a"><body><trans-unit id="1"><source>y</source></trans-unit></body></file>
</xliff>
"""
    caught = error(text)
    assert (caught.rule, caught.line) == ("duplicate-key", 3)


def test_the_same_id_under_different_originals_is_fine() -> None:
    text = V12.replace(
        "</file>",
        "</file><file original='b'><body>"
        '<trans-unit id="greet"><source>S</source></trans-unit></body></file>',
    )
    assert "app.txt:greet" in by_key(xliff_parser.parse_text(text))


def test_repeated_unit_id_in_one_file_is_duplicate_key() -> None:
    caught = error(V12.replace('id="empty"', 'id="greet"'))
    assert (caught.rule, caught.line) == ("duplicate-key", 9)
    assert error(V20.replace('id="u2"', 'id="u1"')).rule == "duplicate-key"


def test_state_is_a_flag_and_decides_untranslated() -> None:
    def unit(state: str, target: str = "<target%s>t</target>") -> Entry:
        text = (
            '<xliff version="1.2"><file original="a"><body><trans-unit id="1">'
            "<source>s</source>"
            + target % state
            + "</trans-unit></body></file></xliff>"
        )
        return xliff_parser.parse_text(text)[0]

    for state in ("new", "needs-translation", "initial"):
        entry = unit(f' state="{state}"')
        assert entry.flags == (state,) and entry.untranslated
    final = unit(' state="final"')
    assert final.flags == ("final",) and not final.untranslated
    assert unit("").flags == ()


def test_state_of_a_20_segment_is_a_flag() -> None:
    text = V20.replace("<segment>", '<segment state="initial">', 1)
    found = by_key(xliff_parser.parse_text(text))
    assert found["u1"].flags == ("initial",) and found["u1"].untranslated
    assert found["u2"].flags == ()


def test_a_whitespace_only_target_is_untranslated() -> None:
    text = V12.replace("<target></target>", "<target>  \n </target>")
    assert by_key(xliff_parser.parse_text(text))["empty"].untranslated


def test_a_self_closed_target_is_untranslated() -> None:
    text = V12.replace("<target></target>", "<target/>")
    assert by_key(xliff_parser.parse_text(text))["empty"].untranslated


def test_translate_no_gives_no_entry() -> None:
    text = V12.replace('id="empty"', 'id="empty" translate="no"')
    assert list(by_key(xliff_parser.parse_text(text))) == ["greet", "missing"]
    text20 = V20.replace('<unit id="u2">', '<unit id="u2" translate="no">')
    assert list(by_key(xliff_parser.parse_text(text20))) == ["u1"]


def test_an_error_leaves_no_entries() -> None:
    text = V12.replace('id="empty"', 'id="greet"')
    with pytest.raises(ParseError):
        xliff_parser.parse_text(text)


def test_malformed_xml_gives_file_parse_with_line() -> None:
    text = V12.replace(
        "</source>\n        <target>Bonjour", "</sourc>\n        <target>Bonjour"
    )
    caught = error(text)
    assert (caught.rule, caught.line) == ("file-parse", 6)


def test_doctype_with_entity_is_refused() -> None:
    text = (
        '<?xml version="1.0"?>\n'
        '<!DOCTYPE xliff [\n<!ENTITY boom "x">\n]>\n'
        '<xliff version="1.2"><file original="a"><body>'
        '<trans-unit id="1"><source>&boom;</source></trans-unit>'
        "</body></file></xliff>\n"
    )
    caught = error(text)
    assert (caught.rule, caught.line) == ("xml-entities-not-supported", 2)


def test_not_xliff_root_is_a_parse_error() -> None:
    assert error("<resources/>").rule == "file-parse"


def test_parse_reads_a_file_and_reports_bad_encoding(tmp_path: Path) -> None:
    good = tmp_path / "a.xlf"
    good.write_text(V12, encoding="utf-8")
    assert len(xliff_parser.parse(good)) == 3
    bad = tmp_path / "b.xlf"
    bad.write_bytes(b'<?xml version="1.0" encoding="utf-8"?>\n<xliff>\xff</xliff>')
    with pytest.raises(ParseError) as caught:
        xliff_parser.parse(bad)
    assert caught.value.rule == "file-parse"


@pytest.mark.parametrize(
    "codec, order",
    [("utf-16", "le"), ("utf-16", "be"), ("utf-32", "le"), ("utf-32", "be")],
)
def test_utf16_and_utf32_with_a_mark_parse(
    tmp_path: Path, codec: str, order: str
) -> None:
    body = V12.replace('encoding="utf-8"', f'encoding="{codec.upper()}"')
    bom = {
        ("utf-16", "le"): b"\xff\xfe",
        ("utf-16", "be"): b"\xfe\xff",
        ("utf-32", "le"): b"\xff\xfe\x00\x00",
        ("utf-32", "be"): b"\x00\x00\xfe\xff",
    }[(codec, order)]
    path = tmp_path / "a.xlf"
    path.write_bytes(bom + body.encode(f"{codec}-{order}"))
    assert list(by_key(xliff_parser.parse(path))) == ["greet", "empty", "missing"]


def test_a_prefixed_namespace_is_read() -> None:
    text = (
        '<x:xliff xmlns:x="urn:oasis:names:tc:xliff:document:2.0" version="2.0" '
        'trgLang="fr"><x:file id="1"><x:unit id="u"><x:segment>'
        "<x:source>a</x:source><x:target>b</x:target></x:segment></x:unit>"
        "</x:file></x:xliff>"
    )
    assert [e.key for e in xliff_parser.parse_text(text)] == ["u"]


def test_deep_nesting_is_not_a_crash() -> None:
    text = (
        '<xliff version="1.2"><file>' + "<g>" * 3000 + "</g>" * 3000 + "</file></xliff>"
    )
    assert xliff_parser.parse_text(text) == []


def _twelve(units: str, wrapper: str = "%s", unit_attrs: str = "") -> str:
    return (
        '<xliff version="1.2"><file original="a"><body>'
        + wrapper
        % f'<trans-unit id="u"{unit_attrs}><source>s</source>'
        "<target>t</target></trans-unit>" + "</body></file></xliff>"
    )


def test_translate_no_on_a_group_covers_its_units_in_1_2() -> None:
    group = '<group translate="no">%s</group>'
    assert xliff_parser.parse_text(_twelve("", group)) == []
    assert len(xliff_parser.parse_text(_twelve("", "<group>%s</group>"))) == 1


def test_the_nearest_translate_attribute_wins() -> None:
    group = '<group translate="no">%s</group>'
    yes = _twelve("", group, ' translate="yes"')
    assert [e.key for e in xliff_parser.parse_text(yes)] == ["u"]
    nested = '<group translate="no"><group translate="yes">%s</group></group>'
    assert len(xliff_parser.parse_text(_twelve("", nested))) == 1
    inner_no = '<group translate="yes"><group translate="no">%s</group></group>'
    assert xliff_parser.parse_text(_twelve("", inner_no)) == []


def _twenty(file_attrs: str = "", group_attrs: str = "", unit_attrs: str = "") -> str:
    return (
        '<xliff version="2.0" srcLang="en" trgLang="de">'
        f'<file id="f"{file_attrs}><group id="g"{group_attrs}>'
        f'<unit id="u"{unit_attrs}><segment><source>s</source><target>t</target>'
        "</segment></unit></group></file></xliff>"
    )


def test_translate_no_on_a_file_or_group_covers_its_units_in_2_0() -> None:
    assert xliff_parser.parse_text(_twenty(file_attrs=' translate="no"')) == []
    assert xliff_parser.parse_text(_twenty(group_attrs=' translate="no"')) == []
    assert len(xliff_parser.parse_text(_twenty())) == 1
    both = _twenty(' translate="no"', ' translate="yes"')
    assert len(xliff_parser.parse_text(both)) == 1
    unit_yes = _twenty(group_attrs=' translate="no"', unit_attrs=' translate="yes"')
    assert len(xliff_parser.parse_text(unit_yes)) == 1
