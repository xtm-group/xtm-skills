"""The parsers return what Transifex stores, and PO agrees with GNU `msgfmt`.

`tests/fixtures/stored/<format>.json` holds, for `tests/fixtures/formats/<format>.<ext>`,
the strings recorded
from a local checkout of Transifex's open-source parsers (`SOURCE.json` names
the tool, commit and date of each format). The fixtures are one Rails YAML, one
generic YAML, one Android, one key-value JSON and one PO file. Only
the formats that have recordings are compared; the others are reported as
skipped. The PO test needs GNU gettext's `msgfmt`: CI does not install it, so it
is skipped there and runs wherever `msgfmt` is available.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

import android_parser
import json_parser
import po_parser
import pytest
import yaml_parser
from locale_entries import Entry, ParseError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
FORMATS = FIXTURES / "formats"
STORED = FIXTURES / "stored"
RECORDINGS = sorted(p for p in STORED.glob("*.json") if p.name != "SOURCE.json")

PARSERS: Dict[str, Callable[[Path], List[Entry]]] = {
    "yml": lambda p: yaml_parser.parse(p, yaml_parser.RAILS),
    "yaml": lambda p: yaml_parser.parse(p, yaml_parser.GENERIC),
    "android": android_parser.parse,
    "json": lambda p: json_parser.parse(p, json_parser.KEYVALUE),
    "po": po_parser.parse,
}
ALL_FORMATS = ["android", "json", "po", "structured_json", "xliff", "yaml", "yml"]
MISSING_REASON = (
    "no recording: the recorder's dependencies are not available locally "
    "(and Transifex's parsers have no XLIFF handler)"
)

# Where our rows differ from the recording on purpose: our key -> (why, the keys
# Transifex stores instead). Transifex reads a Rails mapping as a plural only
# when it holds every category of the language; the plural check needs a mapping
# with a missing or mistyped category to stay one plural, so it can report it.
KNOWN_DIFFERENCES: Dict[str, Dict[str, Tuple[str, List[str]]]] = {
    "yml": {
        "plural_typo.items": (
            "a mistyped category (`othr`)",
            ["plural_typo.items.one", "plural_typo.items.othr"],
        ),
        "missing_one": (
            "English other without one",
            ["missing_one.other"],
        ),
    }
}


def _rows(entries: List[Entry]) -> Dict[str, Any]:
    return {e.key: e.plurals or e.text for e in entries}


# PO forms are numbered: Transifex keys a plural by `msgid:msgid_plural` and the
# recorder names form n by plural rule n
_PO_FORMS = ("zero", "one", "two", "few", "many", "other")


def _po_rows(entries: List[Entry]) -> Dict[str, Any]:
    rows: Dict[str, Any] = {}
    for e in entries:
        key = e.key if e.source_plural is None else f"{e.key}:{e.source_plural}"
        forms = {_PO_FORMS[int(n)]: text for n, text in e.plurals.items()}
        rows[key] = forms or e.text
    return rows


ROWS: Dict[str, Callable[[List[Entry]], Dict[str, Any]]] = {"po": _po_rows}


def _fixture(fmt: str) -> Path:
    (path,) = [p for p in FORMATS.iterdir() if p.stem == fmt]
    return path


@pytest.mark.parametrize("recording", RECORDINGS, ids=lambda p: p.stem)
def test_the_parser_returns_what_transifex_stores(recording: Path) -> None:
    fmt = recording.stem
    fixture = _fixture(fmt)
    stored: Any = json.loads(recording.read_text(encoding="utf-8"))
    if isinstance(stored, dict):
        with pytest.raises(ParseError):
            PARSERS[fmt](fixture)
        return
    theirs: Dict[str, Any] = {key: value for key, value in stored}
    assert len(theirs) == len(stored), "a key is recorded twice"
    ours = ROWS.get(fmt, _rows)(PARSERS[fmt](fixture))
    for key, (reason, replaces) in KNOWN_DIFFERENCES.get(fmt, {}).items():
        assert key in ours and not set(replaces) & set(ours), reason
        assert all(name in theirs for name in replaces), reason
        del ours[key]
        for name in replaces:
            del theirs[name]
    wrong = [
        f"{key}: ours {ours.get(key, '<none>')!r}, Transifex {value!r}"
        for key, value in theirs.items()
        if ours.get(key, object()) != value
    ]
    extra = [
        f"{key}: ours {ours[key]!r}, Transifex <none>"
        for key in ours
        if key not in theirs
    ]
    assert not wrong + extra, "\n".join(wrong + extra)


def test_there_are_recordings_and_every_one_has_a_fixture() -> None:
    assert RECORDINGS
    for recording in RECORDINGS:
        assert _fixture(recording.stem), recording


def test_source_names_the_tool_the_commit_and_the_date() -> None:
    source = json.loads((STORED / "SOURCE.json").read_text(encoding="utf-8"))
    assert source["tool"] == "tools/record_stored_strings.py"
    assert sorted(source["formats"]) == sorted(p.stem for p in RECORDINGS)
    for info in source["formats"].values():
        assert len(info["openformats_commit"]) == 40
        assert info["recorded"]


def test_every_format_is_recorded_or_reported_as_skipped() -> None:
    recorded = {p.stem for p in RECORDINGS}
    unrecorded = [f for f in ALL_FORMATS if f not in recorded]
    assert recorded <= set(ALL_FORMATS)
    if unrecorded:
        pytest.skip(f"{', '.join(unrecorded)}: {MISSING_REASON}")


# PO and `msgfmt -c`

MSGFMT = shutil.which("msgfmt") or shutil.which("msgfmt", path="/opt/homebrew/bin")
PO_HEAD = (
    'msgid ""\nmsgstr ""\n"Language: de\\n"\n'
    '"Content-Type: text/plain; charset=UTF-8\\n"\n'
    '"Plural-Forms: nplurals=2; plural=(n != 1);\\n"\n\n'
)
PO_CASES: Dict[str, str] = {
    "basic": (
        '#, python-format\nmsgid "Hello %(name)s"\nmsgstr "Bonjour %(name)s"\n\n'
        'msgctxt "menu"\nmsgid "File"\nmsgstr "Fichier"\n\n'
        'msgid "Untranslated"\nmsgstr ""\n'
    ),
    "plurals": (
        '#, c-format\nmsgid "%d item"\nmsgid_plural "%d items"\n'
        'msgstr[0] "%d article"\nmsgstr[1] "%d articles"\n'
    ),
    "fuzzy": (
        '#, fuzzy\nmsgid "Maybe"\nmsgstr "Vielleicht"\n\n'
        'msgid "Sure"\nmsgstr "Sicher"\n\n#~ msgid "Old"\n#~ msgstr "Alt"\n'
    ),
    "escapes": (
        'msgid "Tab\\there"\nmsgstr "Tab\\tda"\n\n'
        'msgid "A long text "\n"on two lines"\nmsgstr ""\n"Ein langer Text "\n'
        '"auf zwei Zeilen"\n\nmsgid "Quote \\"x\\""\nmsgstr "Zitat \\"x\\""\n'
    ),
    "bad_plural_gap": ('msgid "a"\nmsgid_plural "as"\nmsgstr[0] "x"\nmsgstr[2] "z"\n'),
    "bad_escape": 'msgid "a"\nmsgstr "it\\\'s"\n',
    "bad_unterminated": 'msgid "a"\nmsgstr "oops\n',
    "blank_between": 'msgid "a"\n\nmsgstr "b"\n',
    "blank_continuation": 'msgid "a"\nmsgstr "b"\n\n"c"\n',
    "flags_across_blank": '#, fuzzy, c-format\n\nmsgid "Hello %s"\nmsgstr "Hallo"\n',
    "octal_bytes": 'msgid "a"\nmsgstr "\\303\\251"\n',
    "octal_lone_byte": 'msgid "a"\nmsgstr "\\303"\n',
    "duplicate": 'msgid "a"\nmsgstr "x"\nmsgid "a"\nmsgstr "y"\n',
    "missing_string": 'msgid "a"\nmsgstr\n',
}

# cases where msgfmt and the parser differ on purpose, with why
PO_KNOWN_DIFFERENCES: Dict[str, str] = {
    # `msgfmt -c` compiles a lone byte escape, but the bytes are not UTF-8 text,
    # so the compiled catalog cannot be read back; the parser refuses the file.
    "octal_lone_byte": "a lone \\303 in a UTF-8 file",
}


def _po_file(tmp_path: Path, name: str) -> Path:
    path = tmp_path / f"{name}.po"
    path.write_text(PO_HEAD + PO_CASES[name], encoding="utf-8")
    return path


def _ours_is_valid(path: Path) -> bool:
    try:
        po_parser.parse(path)
    except ParseError:
        return False
    return True


def _msgfmt_is_valid(path: Path) -> bool:
    assert MSGFMT is not None
    proc = subprocess.run(
        [MSGFMT, "-c", "-o", os.devnull, str(path)],
        capture_output=True,
        check=False,
        cwd=path.parent,
        stdin=subprocess.DEVNULL,
    )
    return proc.returncode == 0


@pytest.mark.skipif(MSGFMT is None, reason="msgfmt is not installed")
@pytest.mark.parametrize("name", sorted(PO_CASES))
def test_the_parser_and_msgfmt_agree_on_validity(name: str, tmp_path: Path) -> None:
    path = _po_file(tmp_path, name)
    theirs = _msgfmt_is_valid(path)
    ours = _ours_is_valid(path)
    if name in PO_KNOWN_DIFFERENCES:
        assert ours != theirs, f"{name} no longer differs"
    else:
        assert ours == theirs, f"{name}: msgfmt {theirs}, parser {ours}"


def test_the_po_cases_include_valid_and_invalid_files(tmp_path: Path) -> None:
    valid = [n for n in PO_CASES if _ours_is_valid(_po_file(tmp_path, n))]
    assert valid and len(valid) < len(PO_CASES)
