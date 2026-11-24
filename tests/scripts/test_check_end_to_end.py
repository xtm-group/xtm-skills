"""Parse, check, write the fixes as a diff, check it, edit, verify, check again.

The path the plugin runs: findings point at lines, the agent writes the fixes
as one diff, `verify_changes.check` accepts it, the host edits the file,
`verify_changes.verify` confirms that the file equals the diff, and the second
check finds nothing. One fixture each for JSON, PO and XLIFF, with a broken
plural and a mistyped placeholder.
"""

from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import json_parser
import plural_check
import po_parser
import translation_check
import xliff_parser
from locale_entries import Entry, Finding
from verify_changes import check, parse_request, verify

# (1-based line, old text, new text): one fix on one line
Change = Tuple[int, str, str]


def apply(text: str, approved: Sequence[Change]) -> str:
    """The host's edit: replace the old text once on each approved line."""
    lines = text.split("\n")
    for number, old, new in approved:
        assert old in lines[number - 1], (number, old)
        lines[number - 1] = lines[number - 1].replace(old, new, 1)
    return "\n".join(lines)


def diff_of(name: str, before: str, after: str) -> str:
    """The agent's diff, written without the file's own line endings."""
    old = before.replace("\r\n", "\n").splitlines()
    new = after.replace("\r\n", "\n").splitlines()
    lines = difflib.unified_diff(old, new, f"a/{name}", f"b/{name}", lineterm="")
    return "\n".join(lines) + "\n"


def edit(
    repo: Path, name: str, fmt: str, syntax: str, before: bytes, after: bytes
) -> Tuple[Any, str]:
    """Check the diff on `before`, write `after`, and return the request and digest."""
    (repo / name).write_bytes(before)
    raw: Dict[str, Any] = {
        "diff": diff_of(name, before.decode("utf-8-sig"), after.decode("utf-8-sig")),
        "files": [name],
        "locale_files": [{"path": name, "format": fmt, "syntax": syntax}],
        "entries": "fix",
    }
    request = parse_request(raw)
    result = check(request, repo)
    assert result["ok"] is True, result
    (repo / name).write_bytes(after)
    return request, result["digest"]


def verified(repo: Path, request: Any, digest: str) -> List[Tuple[str, Any]]:
    result = verify(request, digest, repo)
    if result["ok"]:
        return []
    return [(f["rule"], f["line"]) for f in result["failures"]]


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
    # the plural is the whole value: Transifex refuses text after it
    "files": "{n, plural, one {# file for {name}} other {# files for {name}}}",
}
BROKEN = {
    "title": "Dateien",
    "files": "{n, plural, one {# Datei für {name}} othr {# Dateien für {nmae}}}",
}
JSON_FIX: List[Change] = [(3, "othr", "other"), (3, "{nmae}", "{name}")]


def dump(pairs: dict) -> str:  # type: ignore[type-arg]
    return json.dumps(pairs, indent=2, ensure_ascii=False) + "\n"


def json_findings(text: str) -> List[Finding]:
    source = json_parser.parse_text(dump(SOURCE), json_parser.KEYVALUE)
    # read as the full check does: a plural Transifex refuses is still checked
    parsed = json_parser.parse_text(text, json_parser.KEYVALUE, strict=False)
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


def json_edit(repo: Path, before: bytes, after: bytes) -> Tuple[Any, str]:
    return edit(repo, "de.json", json_parser.KEYVALUE, "icu", before, after)


def test_json_findings_edit_verify_and_check_again(tmp_path: Path) -> None:
    before = dump(BROKEN)
    found = json_findings(before)
    assert rules_by_line(found) == [
        (3, "plural-category-unknown"),
        (3, "variable-not-in-source"),
    ]
    after = apply(before, JSON_FIX)
    request, digest = json_edit(tmp_path, before.encode(), after.encode())
    assert verified(tmp_path, request, digest) == []
    assert json_findings(after) == []
    assert changed_lines(before, after) == [3]
    untouched_bytes_are_identical(before, after, [3])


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


def test_po_findings_edit_verify_and_check_again(tmp_path: Path) -> None:
    found = po_findings(PO_BROKEN)
    # a finding points at its entry; the edit is on the entry's `msgstr` line
    assert rules_by_line(found) == [
        (8, "variable-not-in-source"),
        (12, "placeholder-count"),
    ]
    after = apply(PO_BROKEN, PO_FIX)
    request, digest = edit(
        tmp_path, "de.po", "PO", "generic", PO_BROKEN.encode(), after.encode()
    )
    assert verified(tmp_path, request, digest) == []
    assert po_findings(after) == []
    assert changed_lines(PO_BROKEN, after) == [9, 15]
    untouched_bytes_are_identical(PO_BROKEN, after, [9, 15])
    stray = after.replace("Hello {name}", "Hello {name}!", 1)
    (tmp_path / "de.po").write_text(stray, "utf-8")
    assert verified(tmp_path, request, digest) == [("applied", 8)]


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
        <target>{n, plural, one {# Datei} othr {# Dateien}}</target>
      </trans-unit>
      <trans-unit id="later">
        <source>Later {name}</source>
      </trans-unit>
    </body>
  </file>
</xliff>
"""
XLIFF_FIX: List[Change] = [(7, "{nmae}", "{name}"), (11, "othr", "other")]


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


def xliff_edit(repo: Path, after: str) -> Tuple[Any, str]:
    before = XLIFF_BROKEN.encode()
    return edit(repo, "de.xlf", "XLIFF", "icu", before, after.encode())


def test_xliff_findings_edit_verify_and_check_again(tmp_path: Path) -> None:
    found, entries = xliff_findings(XLIFF_BROKEN)
    assert rules_by_line(found) == [
        (5, "variable-not-in-source"),
        (9, "plural-category-unknown"),
    ]
    later = [e for e in entries if e.key == "later"]
    assert later and later[0].untranslated
    after = apply(XLIFF_BROKEN, XLIFF_FIX)
    request, digest = xliff_edit(tmp_path, after)
    assert verified(tmp_path, request, digest) == []
    assert xliff_findings(after)[0] == []
    assert changed_lines(XLIFF_BROKEN, after) == [7, 11]
    untouched_bytes_are_identical(XLIFF_BROKEN, after, [7, 11])
    # the unit with no target stays as it was: no finding, no fix
    assert '<trans-unit id="later">\n        <source>Later {name}</source>\n' in after
    assert all(f.key != "later" for f in found)
