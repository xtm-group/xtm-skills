"""Developer notes (`Entry.note`) in each format.

The Android, YAML and PO notes below were recorded from Transifex's open-source
parsers (openformats, commit 8b2cd1936ccabad9c741ad86b63de8f46d452cd4, as each
string's `developer_comment`; PO with polib 1.0.3 and 1.2.0). XLIFF 1.2 follows
Transifex's XLIFF handler. A PO entry with no
comment text, which Transifex gives a lone newline, has None.

The character limits follow Transifex's public format documentation: a
`character_limit` member in Structured JSON, `maxwidth` with `size-unit="char"`
on an XLIFF 1.2 `trans-unit`. The notes listing (`list_notes`) is tested at the end.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import android_parser
import inventory
import json_parser
import locale_check
import po_parser
import pytest
import xliff_parser
import yaml_parser
from locale_entries import MAX_LIMIT, Entry
from test_locale_check_inputs import _tree


def notes(entries: List[Entry]) -> Dict[str, Optional[str]]:
    return {entry.key: entry.note for entry in entries}


def test_structured_json_reads_developer_comment() -> None:
    text = (
        '{"a": {"string": "A", "developer_comment": "Shown on the home page"},'
        ' "b": {"string": "{n, plural, one {# b} other {# bs}}",'
        ' "developer_comment": "Count"},'
        ' "c": {"string": "C", "developer_comment": ""},'
        ' "d": {"string": "D"}}'
    )
    assert notes(json_parser.parse_text(text, json_parser.STRUCTURED)) == {
        "a": "Shown on the home page",
        "b": "Count",
        "c": None,
        "d": None,
    }


def test_po_reads_extracted_and_translator_comments() -> None:
    text = (
        'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'
        '#. Shown on the home page\n#: src/home.py:10\nmsgid "Welcome"\nmsgstr ""\n\n'
        '#.   first line\r\n#. second line\r\nmsgid "Two lines"\nmsgstr ""\n\n'
        '#  translator   only  \nmsgid "Translator"\nmsgstr ""\n\n'
        '# translator\n#. extracted\n##more\nmsgid "Both"\nmsgstr ""\n\n'
        '#. Number of apples\nmsgid "an apple"\nmsgid_plural "%d apples"\n'
        'msgstr[0] ""\nmsgstr[1] ""\n\n'
        '#.\n#\nmsgid "Empty"\nmsgstr ""\n\n'
        '#.\n#. after an empty one\nmsgid "After empty"\nmsgstr ""\n\n'
        '#\n##\n#   after bare lines\n#\nmsgid "Bare first"\nmsgstr ""\n\n'
        '#. old\n#~ msgid "Old"\n#~ msgstr ""\n\n'
        'msgid "After obsolete"\nmsgstr ""\n'
    )
    assert notes(po_parser.parse_text(text)) == {
        "Welcome": "Shown on the home page\n",
        "Two lines": "  first line\nsecond line\n",
        "Translator": "\n translator   only",
        "Both": "extracted\ntranslator\nmore",
        "an apple": "Number of apples\n",
        "Empty": None,
        "After empty": "after an empty one\n",
        "Bare first": "\n  after bare lines\n",
        "After obsolete": None,
    }


def test_po_with_no_header_entry_leaves_the_first_comments_to_the_header() -> None:
    text = '# header note\n#. extracted\n# translator\nmsgid "Pay"\nmsgstr ""\n'
    assert notes(po_parser.parse_text(text)) == {"Pay": "extracted\ntranslator"}


def test_xliff_reads_the_notes_of_a_unit_and_its_groups() -> None:
    version1 = (
        '<xliff version="1.2"><file original="f"><body>'
        '<group id="g"><note>Group</note>'
        '<trans-unit id="a"><source>A</source><note from="dev"> First </note>'
        "<note>Tom &amp; Jerry</note></trans-unit></group>"
        '<trans-unit id="b"><source>B</source><note/></trans-unit>'
        "</body></file></xliff>"
    )
    version2 = (
        '<xliff version="2.0" srcLang="en"><file id="f">'
        '<unit id="a"><notes><note>Title</note></notes>'
        "<segment><source>A</source></segment></unit></file></xliff>"
    )
    assert notes(xliff_parser.parse_text(version1)) == {
        "a": "Group\n[from:dev] First\nTom & Jerry",
        "b": None,
    }
    assert notes(xliff_parser.parse_text(version2)) == {"a": "Title"}


def test_xliff_2_copies_the_note_of_a_unit_to_each_of_its_segments() -> None:
    text = (
        '<xliff version="2.0" srcLang="en"><file id="f">'
        '<unit id="a"><notes><note>Title</note></notes>'
        "<segment><source>A</source></segment>"
        "<segment><source>B</source></segment></unit></file></xliff>"
    )
    entries = xliff_parser.parse_text(text)
    assert [entry.note for entry in entries] == ["Title", "Title"]


ANDROID = """\
<?xml version="1.0" encoding="utf-8"?>
<resources>
    <!-- Title of the home screen -->
    <string name="title">Home</string>
    <string name="plain">No note</string>
    <!-- separated by a blank line -->

    <string name="spaced">Spaced</string>
    <!-- before a color -->
    <color name="red">#f00</color>
    <string name="after_color">After color</string>
    <!-- first -->
    <!-- second -->
    <string name="two">Two</string>
    <!-- before a fixed one -->
    <string name="fixed" translatable="false">Fixed</string>
    <string name="after_fixed">After fixed</string>
    <!--
      Multi
      line
    -->
    <string name="multi">Multi</string>
    <!-- Number of apples -->
    <plurals name="apples">
        <item quantity="one">an apple</item>
        <item quantity="other">apples</item>
    </plurals>
    <!-- Days -->
    <string-array name="days">
        <item>Mon</item>
        <item>Tue</item>
    </string-array>
    <!-- before an empty one -->
    <string name="empty"></string>
    <string name="after_empty">After empty</string>
    <!-- before an empty array -->
    <string-array name="blank"><item> </item></string-array>
    <string name="after_blank">After blank</string>
    <!-- before an empty fixed one -->
    <string name="empty_fixed" translatable="false"></string>
    <string name="after_empty_fixed">After empty fixed</string>
</resources>
"""


def test_android_reads_the_last_comment_before_a_string() -> None:
    assert notes(android_parser.parse_text(ANDROID)) == {
        "title": " Title of the home screen ",
        "plain": None,
        "spaced": " separated by a blank line ",
        "after_color": " before a color ",
        "two": " second ",
        "after_fixed": None,
        "multi": "\n      Multi\n      line\n    ",
        "apples": " Number of apples ",
        "days[0]": " Days ",
        "days[1]": " Days ",
        "after_empty": " before an empty one ",
        "after_blank": " before an empty array ",
        "after_empty_fixed": None,
    }


RAILS = """\
en:
  # Greeting on the home page
  greeting: Hello
  # first line
  #   second line
  farewell: Bye

  # separated by a blank line

  title: Title
  plain: no note
  nav:
    # under nav
    home: Home
  # above a parent
  menu:
    open: Open
  body: |
    # not a comment
    text
  after_block: After
  inline: x # trailing
  next: y
  # note on plural
  apples:
    one: an apple
    other: apples
  count: 5
  # after a number
  numbered: N
  list:
    # item note
    - first
    - second
  # above the key
  split:
    # between key and value
    value
"""


def test_yaml_reads_the_comment_lines_above_a_key() -> None:
    assert notes(yaml_parser.parse_text(RAILS, yaml_parser.RAILS)) == {
        "greeting": "Greeting on the home page",
        "farewell": "first line second line",
        "title": "separated by a blank line",
        "plain": None,
        "nav.home": "under nav",
        "menu.open": None,
        "body": None,
        "after_block": None,
        "inline": None,
        "next": "trailing",
        "apples": "note on plural",
        "numbered": "after a number",
        "list.[0]": "item note",
        "list.[1]": None,
        "split": "between key and value",
    }


def limits(entries: List[Entry]) -> Dict[str, Tuple[Optional[int], bool]]:
    """Each key's limit, and whether the file holds a limit that is not valid."""
    return {entry.key: (entry.limit, entry.bad_limit is not None) for entry in entries}


# each `character_limit` value as written, with the limit read and whether it
# is held as not valid; an empty one is neither
JSON_LIMITS = {
    "20": (20, False),
    str(MAX_LIMIT): (MAX_LIMIT, False),
    str(MAX_LIMIT + 1): (None, True),
    "99999999999": (None, True),
    "0": (None, False),
    "null": (None, False),
    '""': (None, False),
    "-5": (None, True),
    "1.5": (None, True),
    "1e2": (None, True),
    '"20"': (None, True),
    "true": (None, True),
}
# each 1.2 `trans-unit`'s width attributes, read the same way
XLIFF_LIMITS = {
    'maxwidth="30" size-unit="char"': (30, False),
    'maxwidth="0" size-unit="char"': (None, False),
    'maxwidth="" size-unit="char"': (None, False),
    'maxwidth="0"': (None, False),
    "": (None, False),
    'maxwidth="30" size-unit="pixel"': (None, True),
    'maxwidth="30"': (None, True),
    'maxwidth="-3" size-unit="char"': (None, True),
    'maxwidth="wide" size-unit="char"': (None, True),
    'size-unit="char"': (None, True),
}


def test_structured_json_reads_character_limit_as_a_positive_whole_number() -> None:
    text = (
        "{"
        + ",".join(
            f'"k{n}": {{"string": "S", "character_limit": {value}}}'
            for n, value in enumerate(JSON_LIMITS)
        )
        + ', "none": {"string": "S"}}'
    )
    found = limits(json_parser.parse_text(text, json_parser.STRUCTURED))
    assert found == {
        **{f"k{n}": read for n, read in enumerate(JSON_LIMITS.values())},
        "none": (None, False),
    }


def test_xliff_1_2_reads_maxwidth_only_in_characters() -> None:
    version1 = (
        '<xliff version="1.2"><file original="f"><body>'
        + "".join(
            f'<trans-unit id="k{n}" {attrs}><source>S</source></trans-unit>'
            for n, attrs in enumerate(XLIFF_LIMITS)
        )
        + "</body></file></xliff>"
    )
    version2 = (
        '<xliff version="2.0" srcLang="en"><file id="f">'
        '<unit id="a" maxwidth="30" size-unit="char">'
        "<segment><source>A</source></segment></unit></file></xliff>"
    )
    assert limits(xliff_parser.parse_text(version1)) == {
        f"k{n}": read for n, read in enumerate(XLIFF_LIMITS.values())
    }
    assert limits(xliff_parser.parse_text(version2)) == {"a": (None, False)}


# --- the notes listing -------------------------------------------------------------

SCRIPT = Path(locale_check.__file__)
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SENTINEL = "zq7-sentinel"
PO_HEAD = 'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n'
STRUCTURED = (
    '{"signup": {"title": {"string": "T ' + SENTINEL + '", "developer_comment":'
    ' "N ' + SENTINEL + '"},\n'
    ' "email": {"string": "E", "developer_comment": "N", "character_limit": 7351},\n'
    ' "username": {"string": "U"}, "submit": {"string": "S", "character_limit": 0}},\n'
    ' "a.b": {"string": "AB", "developer_comment": ""}, "c\\\\d": {"string": "CD"},\n'
    ' "items": [{"string": "I0"}]}\n'
)
TX_STRUCTURED = (
    "[main]\nhost = https://www.transifex.com\n\n[o:org:p:proj:r:app]\n"
    "file_filter = src/locales/<lang>.json\nsource_file = src/locales/en.json\n"
    "source_lang = en\ntype = STRUCTURED_JSON\n"
)


def listing(
    repo: Path,
    files: List[str],
    keys: Optional[List[str]] = None,
    kinds: Optional[List[str]] = None,
) -> Dict[str, Any]:
    return locale_check.list_notes(repo, locale_check.inputs(repo), files, keys, kinds)


def test_the_listing_gives_the_keys_in_transifex_form_that_need_a_note_or_limit(
    tmp_path: Path,
) -> None:
    repo = _tree(
        tmp_path, {".tx/config": TX_STRUCTURED, "src/locales/en.json": STRUCTURED}
    )
    assert listing(repo, ["src/locales/en.json"]) == {
        "files": [
            {
                "file": "src/locales/en.json",
                "format": "STRUCTURED_JSON",
                "note_field": True,
                "limit_field": True,
                "strings": 7,
                "with_note": 2,
                "with_limit": 1,
                "need_note": [
                    "signup.username",
                    "signup.submit",
                    "a\\.b",
                    "c\\\\\\\\d",
                    "items..0..",
                ],
                "need_limit": [
                    "signup.title",
                    "signup.username",
                    "signup.submit",
                    "a\\.b",
                    "c\\\\\\\\d",
                    "items..0..",
                ],
                "left_alone": [],
            }
        ],
        "skipped": [],
        "over_cap": False,
        "in_scope": 6,
        "left_alone_more": 0,
        "unknown_keys": [],
        "unknown_more": 0,
    }


def test_po_keys_are_the_ones_transifex_stores_with_their_context(
    tmp_path: Path,
) -> None:
    recorded = json.loads((FIXTURES / "stored" / "po.json").read_text("utf-8"))
    po = (FIXTURES / "formats" / "po.po").read_text("utf-8")
    repo = _tree(tmp_path, {"a.po": po + '\nmsgid "a:b\\\\c"\nmsgstr ""\n'})
    (item,) = listing(repo, ["a.po"], kinds=["limit"])["files"]
    stored = [key.split("\x04") for key, _ in recorded]
    assert item["need_limit"] == [
        {"key": key[1], "context": key[0]} if len(key) == 2 else key[0]
        for key in stored
    ] + ["a\\:b\\\\c"]


@pytest.mark.parametrize(
    ("path", "text", "need", "name"),
    [
        (
            "res/values/strings.xml",
            '<resources><string-array name="days"><item>Mo</item><item>Tu</item>'
            '</string-array><string name="days">D</string></resources>',
            (["days[0]", "days"], ["days[0]", "days[1]", "days"]),
            "days",
        ),
        (
            "a.xlf",
            '<xliff version="2.0" srcLang="en"><file id="f"><unit id="u">'
            "<segment><source>A</source></segment>"
            "<segment><source>B</source></segment></unit></file></xliff>",
            (["u[0]"], ["u[0]", "u[1]"]),
            "u",
        ),
    ],
    ids=["android-array", "xliff-2.0-segments"],
)
def test_the_items_of_one_array_or_unit_share_one_note_and_its_name(
    tmp_path: Path, path: str, text: str, need: Any, name: str
) -> None:
    repo = _tree(tmp_path, {path: text})
    (item,) = listing(repo, [path])["files"]
    assert (item["need_note"], item["need_limit"]) == need
    named = listing(repo, [path], [name])
    assert named["unknown_keys"] == []
    assert (named["files"][0]["need_note"], named["files"][0]["need_limit"]) == need


@pytest.mark.parametrize(
    ("path", "text", "fields"),
    [
        ("a.po", PO_HEAD + '\nmsgid "A"\nmsgstr ""\n', (True, False)),
        ("src/locales/a.json", '{"a": "A"}', (False, False)),
        (
            "a.xlf",
            '<xliff version="1.2"><file original="f"><body>'
            '<trans-unit id="a"><source>A</source></trans-unit></body></file></xliff>',
            (True, True),
        ),
        (
            "a.xlf",
            '<xliff version="2.0" srcLang="en"><file id="f"><unit id="a">'
            "<segment><source>A</source></segment></unit></file></xliff>",
            (True, False),
        ),
        (
            "res/values/strings.xml",
            '<resources><string name="a">A</string>'
            '<string name="b" translatable="false">B</string></resources>',
            (True, False),
        ),
        ("a.yml", "en:\n  a: A\n", (True, False)),
        ("lib/l10n/app_en.arb", '{"a": "A"}', (True, False)),
    ],
    ids=["po", "json", "xliff-1.2", "xliff-2.0", "android", "yaml", "arb"],
)
def test_the_listing_names_the_fields_each_format_has(
    tmp_path: Path, path: str, text: str, fields: Any
) -> None:
    (item,) = listing(_tree(tmp_path, {path: text}), [path])["files"]
    assert (item["note_field"], item["limit_field"]) == fields
    # a field the file has no room for goes to Transifex, so its keys are listed too
    assert (len(item["need_note"]), len(item["need_limit"])) == (1, 1)


HELD_JSON = {"held": '"40"'}
EMPTY_JSON = {"empty": "null"}
HELD_XLIFF = {"held": 'maxwidth="40" size-unit="pixel"'}
EMPTY_XLIFF = {"empty": 'maxwidth="" size-unit="char"'}


@pytest.mark.parametrize(
    ("path", "text", "empty"),
    [
        (
            "src/locales/en.json",
            "{"
            + ",".join(
                f'"{key}": {{"string": "S", "character_limit": {value}}}'
                for key, value in {**HELD_JSON, **EMPTY_JSON}.items()
            )
            + "}",
            list(EMPTY_JSON),
        ),
        (
            "a.xlf",
            '<xliff version="1.2"><file original="f"><body>'
            + "".join(
                f'<trans-unit id="{key}" {attrs}><source>S</source></trans-unit>'
                for key, attrs in {**HELD_XLIFF, **EMPTY_XLIFF}.items()
            )
            + "</body></file></xliff>",
            list(EMPTY_XLIFF),
        ),
    ],
    ids=["json", "xliff-1.2"],
)
def test_a_string_holding_a_limit_that_is_not_valid_is_left_out(
    tmp_path: Path, path: str, text: str, empty: List[str]
) -> None:
    repo = _tree(tmp_path, {".tx/config": TX_STRUCTURED, path: text})
    (item,) = listing(repo, [path])["files"]
    assert (item["need_note"], item["need_limit"]) == (empty, empty)
    assert item["left_alone"] == ["held"]


def test_a_note_that_is_neither_text_nor_null_is_left_out_like_a_bad_limit(
    tmp_path: Path,
) -> None:
    notes = {"null": "null", "empty": '""', "num": "42", "list": '["x"]', "obj": "{}"}
    text = json.dumps(
        {
            key: json.loads(f'{{"string": "S", "developer_comment": {v}}}')
            for key, v in notes.items()
        }
    )
    repo = _tree(tmp_path, {".tx/config": TX_STRUCTURED, "src/locales/en.json": text})
    (item,) = listing(repo, ["src/locales/en.json"])["files"]
    assert item["need_note"] == ["null", "empty"]
    assert item["left_alone"] == ["num", "list", "obj"]


def test_left_alone_keys_are_never_unknown_and_android_fixed_strings_join_them(
    tmp_path: Path,
) -> None:
    xml = (
        '<resources><string name="a">A</string>'
        '<string name="b" translatable="false">B</string></resources>'
    )
    repo = _tree(tmp_path, {"res/values/strings.xml": xml})
    found = listing(repo, ["res/values/strings.xml"], ["a", "b", "c"])
    (item,) = found["files"]
    assert (item["need_note"], item["left_alone"]) == (["a"], ["b"])
    assert found["unknown_keys"] == ["c"]


def test_an_android_fixed_array_is_left_alone_once(tmp_path: Path) -> None:
    xml = (
        '<resources><string-array name="days" translatable="false">'
        "<item>Mo</item><item>Tu</item></string-array></resources>"
    )
    repo = _tree(tmp_path, {"res/values/strings.xml": xml})
    (item,) = listing(repo, ["res/values/strings.xml"])["files"]
    assert len(item["left_alone"]) == 1


def test_left_alone_and_unknown_keys_stop_at_200_each_and_count_the_rest(
    tmp_path: Path,
) -> None:
    held = {f"k{n}": {"string": "S", "character_limit": "40"} for n in range(120)}
    repo = _tree(
        tmp_path,
        {
            ".tx/config": TX_STRUCTURED,
            "src/locales/en.json": json.dumps(held),
            "src/locales/b.json": json.dumps(held),
        },
    )
    asked = [f"x{n}" for n in range(250)]
    found = listing(repo, ["src/locales/en.json", "src/locales/b.json"])
    first, second = found["files"]
    assert (len(first["left_alone"]), len(second["left_alone"])) == (120, 80)
    assert (found["left_alone_more"], found["in_scope"]) == (40, 0)
    found = listing(repo, ["src/locales/en.json"], asked)
    assert (len(found["unknown_keys"]), found["unknown_more"]) == (200, 50)


def test_keys_limit_the_listing_and_files_keep_the_order_given(tmp_path: Path) -> None:
    po = PO_HEAD + "".join(f'\nmsgid "k{n}"\nmsgstr ""\n' for n in range(3))
    repo = _tree(tmp_path, {"b.po": po, "a.po": po})
    found = listing(repo, ["b.po", "a.po", "./b.po"], ["k2", "k0", "nope"])
    assert [(f["file"], f["strings"], f["need_note"]) for f in found["files"]] == [
        ("b.po", 2, ["k0", "k2"]),
        ("a.po", 2, ["k0", "k2"]),
    ]
    assert found["unknown_keys"] == ["nope"]


def test_the_listing_stops_at_200_keys_and_counts_the_rest(tmp_path: Path) -> None:
    keys = [f"a-longer-key-{n}" for n in range(150)]
    po = PO_HEAD + "".join(f'\nmsgid "{key}"\nmsgstr ""\n' for key in keys)
    repo = _tree(tmp_path, {"a.po": po, "b.po": po})
    code, out = run_notes(repo, "--files", "a.po", "b.po")
    # over 4096 bytes the result goes to a file; its summary keeps the counts
    summary = json.loads(out)
    found = json.loads(Path(summary["file"]).read_text("utf-8"))
    assert summary["counts"] == {"files": 2, "in_scope": 300, "over_cap": True}
    assert (code, found["in_scope"], found["over_cap"]) == (0, 300, True)
    first, second = found["files"]
    assert (len(first["need_note"]), len(second["need_note"])) == (150, 50)
    assert (first["strings"], second["strings"]) == (150, 150)
    assert second["need_note"] == keys[:50]


def test_a_request_for_limits_alone_is_not_starved_by_the_cap(tmp_path: Path) -> None:
    strings = {f"k{n}": {"string": "S", "character_limit": 9} for n in range(200)}
    strings.update({f"k{n}": {"string": "S"} for n in range(200, 250)})
    repo = _tree(
        tmp_path,
        {".tx/config": TX_STRUCTURED, "src/locales/en.json": json.dumps(strings)},
    )
    code, out = run_notes(repo, "--files", "src/locales/en.json", "--kinds", "limit")
    result = json.loads(out)
    (item,) = result["files"]
    assert (code, result["over_cap"], item["need_note"]) == (0, False, [])
    assert item["need_limit"] == [f"k{n}" for n in range(200, 250)]


@pytest.mark.parametrize(
    ("kinds", "need"),
    [
        (["--kinds", "note", "note"], (["a"], [])),
        (["--kinds", "note", "--kinds", "limit"], (["a"], ["a"])),
    ],
    ids=["repeated-kind", "repeated-flag"],
)
def test_kinds_add_up_and_list_each_key_once(
    tmp_path: Path, kinds: List[str], need: Any
) -> None:
    repo = _tree(
        tmp_path,
        {".tx/config": TX_STRUCTURED, "src/locales/en.json": '{"a": {"string": "A"}}'},
    )
    code, out = run_notes(repo, "--files", "src/locales/en.json", *kinds)
    (item,) = json.loads(out)["files"]
    assert (code, (item["need_note"], item["need_limit"])) == (0, need)


def test_files_the_listing_cannot_read_are_skipped(tmp_path: Path) -> None:
    config = (
        "[main]\nhost = https://www.transifex.com\n\n[o:org:p:proj:r:app]\n"
        "file_filter = po/<lang>.po\nsource_file = po/en.po\nsource_lang = en\n"
        "type = PO\n"
    )
    repo = _tree(
        tmp_path,
        {
            ".tx/config": config,
            "po/en.po": PO_HEAD,
            "po/fr.po": PO_HEAD,
            "bad.po": 'msgid "A\n',
            "notes.txt": "x",
            ".env.json": "{}",
            ".ENV": "x",
            ".env.local": "x",
            "utf16.json": '{"a": {"string": "A"}}',
        },
    )
    (repo / "utf16.json").write_bytes('{"a": {"string": "A"}}'.encode("utf-16"))
    files = ["bad.po", "notes.txt", ".env.json", ".ENV", ".env.local", "utf16.json"]
    found = listing(repo, [*files, "po/fr.po", "po/en.po"])
    assert [f["file"] for f in found["files"]] == ["po/en.po"]
    assert found["skipped"] == [
        {"file": "bad.po", "reason": "unparseable", "detail": "file-parse"},
        {"file": "notes.txt", "reason": "not-checked", "detail": "format"},
        {"file": ".env.json", "reason": "not-checked", "detail": "secret"},
        {"file": ".ENV", "reason": "not-checked", "detail": "secret"},
        {"file": ".env.local", "reason": "not-checked", "detail": "secret"},
        {"file": "utf16.json", "reason": "not-checked", "detail": "encoding"},
        {"file": "po/fr.po", "reason": "not-checked", "detail": "translation"},
    ]


def test_an_unlisted_file_over_the_inventory_cap_is_skipped(tmp_path: Path) -> None:
    repo = _tree(tmp_path, {"data/big.json": "{}"})
    (repo / "data/big.json").write_bytes(b" " * (inventory.MAX_FILE_BYTES + 1))
    assert listing(repo, ["data/big.json"])["skipped"] == [
        {"file": "data/big.json", "reason": "not-checked", "detail": "too-large"}
    ]


def test_an_unlisted_json_file_is_read_in_the_format_it_holds(tmp_path: Path) -> None:
    repo = _tree(
        tmp_path,
        {
            "i18n/messages.json": '{"home": {"title": {"string": "T"}}}',
            "a.json": '{"a": "A"}',
        },
    )
    structured, plain = listing(repo, ["i18n/messages.json", "a.json"])["files"]
    assert (structured["format"], structured["note_field"]) == (
        "STRUCTURED_JSON",
        True,
    )
    assert structured["need_note"] == ["home.title"]
    assert plain["format"] == "KEYVALUEJSON"


def run_notes(repo: Path, *args: str) -> Any:
    done = subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), "notes", "--repo", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
    )
    return done.returncode, done.stdout


def test_the_command_takes_separate_arguments_and_prints_no_text_note_or_limit(
    tmp_path: Path,
) -> None:
    po = PO_HEAD + '\nmsgid "A, B"\nmsgstr ""\n'
    repo = _tree(
        tmp_path,
        {
            ".tx/config": TX_STRUCTURED,
            "src/locales/en.json": STRUCTURED,
            "a,b.po": po,
        },
    )
    code, out = run_notes(
        repo,
        "--files",
        "a,b.po",
        "src/locales/en.json",
        "--keys",
        "A, B",
        "signup.title",
    )
    result = json.loads(out)
    assert code == 0
    assert [f["file"] for f in result["files"]] == ["a,b.po", "src/locales/en.json"]
    assert result["files"][0]["need_note"] == ["A, B"]
    assert SENTINEL not in out and "7351" not in out


@pytest.mark.parametrize("name", ["missing.po", "missing.txt"])
def test_a_file_that_is_not_there_is_an_error(tmp_path: Path, name: str) -> None:
    code, out = run_notes(tmp_path, "--files", name)
    assert code == 1
    assert json.loads(out) == {"error": "file not found", "file": name}


def test_the_listing_reads_a_file_with_a_plural_transifex_refuses(
    tmp_path: Path,
) -> None:
    # notes can be added before the plural is fixed
    refused = '{"n": {"string": "{c, plural, one {#} other {#}} {size}"}}\n'
    repo = _tree(
        tmp_path, {".tx/config": TX_STRUCTURED, "src/locales/en.json": refused}
    )
    (listed,) = listing(repo, ["src/locales/en.json"])["files"]
    assert listed["need_note"] == ["n"]
