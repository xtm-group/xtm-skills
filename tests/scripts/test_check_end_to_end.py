"""Parse, check, edit the approved lines, verify, and check again.

The path the plugin runs: findings point at lines, the host edits those lines,
`verify` confirms that only the approved text changed, and the second check
finds nothing. One fixture each for JSON, PO and XLIFF, with a broken plural and
a mistyped placeholder.
"""

from __future__ import annotations

import json
from typing import List, Sequence, Tuple

import json_parser
import plural_check
import po_parser
import translation_check
import xliff_parser
from locale_entries import Entry, Finding
from locale_verify import Change, verify


def apply(text: str, approved: Sequence[Change]) -> str:
    """The host's edit: replace the old text once on each approved line."""
    lines = text.split("\n")
    for number, old, new in approved:
        assert old in lines[number - 1], (number, old)
        lines[number - 1] = lines[number - 1].replace(old, new, 1)
    return "\n".join(lines)


def changed_lines(before: str, after: str) -> List[int]:
    old, new = before.split("\n"), after.split("\n")
    assert len(old) == len(new)
    return [i + 1 for i, (a, b) in enumerate(zip(old, new)) if a != b]


def untouched_bytes_are_identical(before: str, after: str, edited: List[int]) -> None:
    old, new = before.split("\n"), after.split("\n")
    for number, (a, b) in enumerate(zip(old, new), 1):
        if number not in edited:
            assert a.encode("utf-8") == b.encode("utf-8"), number


def rules_by_line(found: List[Finding]) -> List[Tuple[int, str]]:
    return sorted({(f.line, f.rule) for f in found})


# JSON

SOURCE = {
    "title": "Files",
    "files": "{n, plural, one {# file} other {# files}} for {name}",
}
BROKEN = {"title": "Dateien", "files": "{n, plural, one {# Datei}} für {nmae}"}
JSON_FIX: List[Change] = [
    (3, "one {# Datei}}", "one {# Datei} other {# Dateien}}"),
    (3, "{nmae}", "{name}"),
]


def dump(pairs: dict) -> str:  # type: ignore[type-arg]
    return json.dumps(pairs, indent=2, ensure_ascii=False) + "\n"


def json_findings(text: str) -> List[Finding]:
    source = json_parser.parse_text(dump(SOURCE), json_parser.KEYVALUE)
    parsed = json_parser.parse_text(text, json_parser.KEYVALUE)
    found = plural_check.check(parsed, "de.json", "de", icu=True)
    result = translation_check.check(
        parsed,
        "de.json",
        role="translation",
        source=source,
        syntax="icu",
        language="de",
    )
    return found + result.findings


def test_json_findings_edit_verify_and_check_again() -> None:
    before = dump(BROKEN)
    found = json_findings(before)
    assert rules_by_line(found) == [
        (3, "plural-other-missing"),
        (3, "variable-not-in-source"),
    ]
    after = apply(before, JSON_FIX)
    assert verify(before.encode(), after.encode(), JSON_FIX) == []
    assert json_findings(after) == []
    assert changed_lines(before, after) == [3]
    untouched_bytes_are_identical(before, after, [3])


def test_an_extra_change_on_another_line_is_named() -> None:
    before = dump(BROKEN)
    after = apply(before, JSON_FIX).replace('Dateien",\n', 'Datei",\n', 1)
    assert verify(before.encode(), after.encode(), JSON_FIX) == [
        "line 2: changed, but not as approved"
    ]


def test_a_crlf_line_turned_into_lf_is_named() -> None:
    before = dump(BROKEN).replace("\n", "\r\n")
    edited = apply(before, JSON_FIX).split("\n")
    edited[0] = edited[0].rstrip("\r")  # the first line lost its CR
    after = "\n".join(edited)
    assert verify(before.encode(), after.encode(), JSON_FIX) == [
        "line 1: the line ending changed"
    ]


def test_a_removed_byte_order_mark_is_named() -> None:
    before = b"\xef\xbb\xbf" + dump(BROKEN).encode("utf-8")
    after = apply(dump(BROKEN), JSON_FIX).encode("utf-8")
    assert verify(before, after, JSON_FIX) == [
        "the byte-order mark was added or removed"
    ]


def test_a_crlf_file_with_a_bom_passes_when_only_the_approved_text_changes() -> None:
    plain = dump(BROKEN).replace("\n", "\r\n")
    before = b"\xef\xbb\xbf" + plain.encode("utf-8")
    after = b"\xef\xbb\xbf" + apply(plain, JSON_FIX).encode("utf-8")
    assert verify(before, after, JSON_FIX) == []
    text = after[3:].decode("utf-8").replace("\r\n", "\n")
    assert json_findings(text) == []


# PO

PO_HEAD = (
    'msgid ""\nmsgstr ""\n"Language: de\\n"\n'
    '"Content-Type: text/plain; charset=UTF-8\\n"\n'
    '"Plural-Forms: nplurals=2; plural=(n != 1);\\n"\n\n'
)
PO_BROKEN = (
    PO_HEAD
    + '#, python-brace-format\nmsgid "Hello {name}"\nmsgstr "Hallo {nmae}"\n\n'
    + '#, c-format\nmsgid "%d file"\nmsgid_plural "%d files"\n'
    + 'msgstr[0] "%d Datei"\nmsgstr[1] "Dateien"\n'
)
PO_FIX: List[Change] = [(9, "{nmae}", "{name}"), (15, '"Dateien"', '"%d Dateien"')]


def po_findings(text: str) -> List[Finding]:
    entries, header = po_parser.parse_catalog(text)
    nplurals = po_parser.header_nplurals(header)
    found = plural_check.check(entries, "de.po", "de", fmt="PO", nplurals=nplurals)
    result = translation_check.check(
        entries, "de.po", role="translation", language="de", fmt="PO"
    )
    return found + result.findings


def test_po_findings_edit_verify_and_check_again() -> None:
    found = po_findings(PO_BROKEN)
    # a finding points at its entry; the edit is on the entry's `msgstr` line
    assert rules_by_line(found) == [
        (8, "variable-not-in-source"),
        (12, "placeholder-count"),
    ]
    after = apply(PO_BROKEN, PO_FIX)
    assert verify(PO_BROKEN.encode(), after.encode(), PO_FIX) == []
    assert po_findings(after) == []
    assert changed_lines(PO_BROKEN, after) == [9, 15]
    untouched_bytes_are_identical(PO_BROKEN, after, [9, 15])
    stray = after.replace("Hello {name}", "Hello {name}!", 1)
    assert verify(PO_BROKEN.encode(), stray.encode(), PO_FIX) == [
        "line 8: changed, but not as approved"
    ]


# XLIFF

XLIFF_BROKEN = """\
<?xml version="1.0" encoding="utf-8"?>
<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">
  <file original="app.txt" source-language="en" target-language="de" datatype="plaintext">
    <body>
      <trans-unit id="greet">
        <source>Press <g id="1">here</g> {name}</source>
        <target>Drücken <g id="1">hier</g> {nmae}</target>
      </trans-unit>
      <trans-unit id="files">
        <source>{n, plural, one {# file} other {# files}}</source>
        <target>{n, plural, one {# Datei}}</target>
      </trans-unit>
      <trans-unit id="later">
        <source>Later {name}</source>
      </trans-unit>
    </body>
  </file>
</xliff>
"""
XLIFF_FIX: List[Change] = [
    (7, "{nmae}", "{name}"),
    (11, "one {# Datei}}", "one {# Datei} other {# Dateien}}"),
]


def xliff_findings(text: str) -> Tuple[List[Finding], List[Entry]]:
    entries = xliff_parser.parse_text(text)
    found = plural_check.check(entries, "de.xlf", "de", icu=True)
    result = translation_check.check(
        entries,
        "de.xlf",
        role="translation",
        syntax="icu",
        language="de",
        fmt="XLIFF",
    )
    return found + result.findings, entries


def test_xliff_findings_edit_verify_and_check_again() -> None:
    found, entries = xliff_findings(XLIFF_BROKEN)
    assert rules_by_line(found) == [
        (5, "variable-not-in-source"),
        (9, "plural-other-missing"),
    ]
    later = [e for e in entries if e.key == "later"]
    assert later and later[0].untranslated
    after = apply(XLIFF_BROKEN, XLIFF_FIX)
    assert verify(XLIFF_BROKEN.encode(), after.encode(), XLIFF_FIX) == []
    assert xliff_findings(after)[0] == []
    assert changed_lines(XLIFF_BROKEN, after) == [7, 11]
    untouched_bytes_are_identical(XLIFF_BROKEN, after, [7, 11])
    # the unit with no target stays as it was: no finding, no fix
    assert '<trans-unit id="later">\n        <source>Later {name}</source>\n' in after
    assert all(f.key != "later" for f in found)


def test_filling_the_missing_target_is_not_an_approved_change() -> None:
    after = apply(XLIFF_BROKEN, XLIFF_FIX).replace(
        "Later {name}</source>", "Later {name}</source><target>Später</target>"
    )
    assert verify(XLIFF_BROKEN.encode(), after.encode(), XLIFF_FIX) == [
        "line 14: changed, but not as approved"
    ]
