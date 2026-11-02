"""Developer notes (`Entry.note`) in each format.

The Android, YAML and PO notes below were recorded from Transifex's open-source
parsers (openformats, commit 8b2cd1936ccabad9c741ad86b63de8f46d452cd4, as each
string's `developer_comment`; PO with polib 1.0.3 and 1.2.0). XLIFF 1.2 follows
Transifex's XLIFF handler. A PO entry with no
comment text, which Transifex gives a lone newline, has None.
"""

from __future__ import annotations

from typing import Dict, List, Optional

import android_parser
import json_parser
import po_parser
import xliff_parser
import yaml_parser
from locale_entries import Entry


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
