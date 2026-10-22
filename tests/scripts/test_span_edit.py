"""Tests for the shared span edits: re-encoding in a file's style, byte-keeping writes."""

from __future__ import annotations

import ast
import os
import stat
import sys
from pathlib import Path
from typing import Set, Tuple

import android_parser
import json_parser
import po_parser
import pytest
import yaml
import yaml_parser
from checks.layout import check_layout
from locale_model import ParsedFile, Value
from span_edit import Edit, EditError, StaleEdit, apply_edits, apply_file, encode_value
from textfile import read_text

REPO = Path(__file__).resolve().parents[2]


def first(parsed: ParsedFile) -> Value:
    return parsed.units[0].values[0]


def edit_for(text: str, value: Value, fmt: str, new_text: str) -> Edit:
    new_raw = encode_value(fmt, value.style, value.raw, new_text)
    return Edit(value.span, value.raw, new_raw)


# --- JSON ---------------------------------------------------------------


def test_json_keeps_non_ascii_and_old_escapes_of_untouched_characters() -> None:
    text = '{"a": "caf\\u00e9 \\"x\\" olé old"}'
    value = first(json_parser.parse_text(text, "KEYVALUEJSON"))
    new = encode_value("json", value.style, value.raw, value.text + " new")
    assert new == '"caf\\u00e9 \\"x\\" olé old new"'
    changed = encode_value("json", value.style, value.raw, 'café "x" olé OLD')
    assert changed == '"caf\\u00e9 \\"x\\" olé OLD"'


def test_json_encodes_new_characters_without_ensure_ascii() -> None:
    raw = '"plain"'
    assert encode_value("json", "double", raw, "naïve €") == '"naïve €"'
    assert encode_value("json", "double", raw, 'a"b\\c\nd\te\x01') == (
        '"a\\"b\\\\c\\nd\\te\\u0001"'
    )


def test_json_surrogate_pair_escape_is_kept_when_untouched() -> None:
    raw = '"\\ud83d\\ude00 hi"'
    assert encode_value("json", "double", raw, "\U0001f600 ho") == '"\\ud83d\\ude00 ho"'


def test_json_edit_keeps_every_other_byte() -> None:
    text = '﻿{\r\n  "a": "été {nmae}",\r\n  "b": "x"\r\n}\r\n'
    parsed = json_parser.parse_text(text.lstrip("﻿"), "KEYVALUEJSON")
    body = text.lstrip("﻿")
    value = first(parsed)
    edit = edit_for(body, value, "json", "été {name}")
    out = apply_edits(body, [edit])
    assert out == body.replace("{nmae}", "{name}")


# --- YAML ---------------------------------------------------------------

YAML = """\
en:
  dq: "Hello %{nmae}"
  sq: 'It''s %{nmae}'
  pl: Hello there
  lit: |
    first
    second
  fol: >
    one two
    three
  last: end
"""


def yaml_values() -> dict:  # type: ignore[type-arg]
    parsed = yaml_parser.parse_text(YAML, "YML")
    assert parsed.errors == []
    return {unit.key: unit.values[0] for unit in parsed.units}


def test_yaml_double_and_single_stay_in_their_style() -> None:
    values = yaml_values()
    dq = values["dq"]
    assert encode_value("yaml", dq.style, dq.raw, "Hello %{name}") == '"Hello %{name}"'
    sq = values["sq"]
    assert encode_value("yaml", sq.style, sq.raw, "It's %{name}") == "'It''s %{name}'"


def test_yaml_single_falls_to_double_when_it_cannot_hold_the_value() -> None:
    sq = yaml_values()["sq"]
    assert encode_value("yaml", sq.style, sq.raw, "a\nb") == '"a\\nb"'


def test_yaml_plain_stays_plain_when_it_can_hold_the_value() -> None:
    pl = yaml_values()["pl"]
    assert pl.style == "plain"
    assert encode_value("yaml", "plain", pl.raw, "Hello world") == "Hello world"


@pytest.mark.parametrize(
    "new_text, expected",
    [
        ("a: b", '"a: b"'),
        ("x #y", '"x #y"'),
        ("- x", '"- x"'),
        ("yes", '"yes"'),
        ("12", '"12"'),
        (" lead", '" lead"'),
        ("two\nlines", '"two\\nlines"'),
        ("", '""'),
        ("a, b", '"a, b"'),
    ],
)
def test_yaml_plain_falls_to_double_quoted(new_text: str, expected: str) -> None:
    assert encode_value("yaml", "plain", "Hello", new_text) == expected


def test_yaml_double_keeps_untouched_escapes() -> None:
    raw = '"caf\\u00e9 \\t {x}"'
    assert encode_value("yaml", "double", raw, "café \t {y}") == '"caf\\u00e9 \\t {y}"'
    assert encode_value("yaml", "double", '"a"', 'q"\\\x01') == '"q\\"\\\\\\x01"'


def test_yaml_literal_block_keeps_indent_and_lines() -> None:
    lit = yaml_values()["lit"]
    assert lit.style == "literal"
    new = encode_value("yaml", "literal", lit.raw, "first\nsecond one\nthird\n")
    assert new == "    first\n    second one\n    third"


def test_yaml_folded_block_single_line_and_refused_breaks() -> None:
    fol = yaml_values()["fol"]
    assert fol.style == "folded"
    assert (
        encode_value("yaml", "folded", fol.raw, "one two three\n")
        == "    one two three"
    )
    with pytest.raises(EditError):
        encode_value("yaml", "folded", fol.raw, "one\ntwo\n")


def test_yaml_block_refuses_a_value_it_cannot_hold() -> None:
    lit = yaml_values()["lit"]
    with pytest.raises(EditError):
        encode_value("yaml", "literal", lit.raw, " starts with space\n")
    with pytest.raises(EditError):
        encode_value("yaml", "literal", "", "x\n")


def test_yaml_edits_apply_and_reparse() -> None:
    values = yaml_values()
    edits = [
        edit_for(YAML, values["dq"], "yaml", "Hello %{name}"),
        edit_for(YAML, values["sq"], "yaml", "It's %{name}"),
        edit_for(YAML, values["lit"], "yaml", "first\nsecond\nthird\n"),
    ]
    out = apply_edits(YAML, edits)
    expected = YAML.replace("%{nmae}", "%{name}").replace(
        "    second\n  fol", "    second\n    third\n  fol"
    )
    assert out == expected
    assert yaml_parser.parse_text(out, "YML").errors == []


def yaml_round_trip(source: str, key: str, new_text: str) -> Tuple[str, str]:
    """Edit `key` to `new_text`; the value read back by our parser and by PyYAML."""
    parsed = yaml_parser.parse_text(source, "YML")
    assert parsed.errors == []
    value = {unit.key: unit.values[0] for unit in parsed.units}[key]
    out = apply_edits(source, [edit_for(source, value, "yaml", new_text)])
    ours = {
        unit.key: unit.values[0].text
        for unit in yaml_parser.parse_text(out, "YML").units
    }
    return ours[key], yaml.safe_load(out)["en"][key]


@pytest.mark.parametrize(
    "source, new_text",
    [
        ('en:\n  a: "line1\n\n    line2"\n  b: z\n', "line1\nline2 changed"),
        ('en:\n  a: "hello\n    world"\n  b: z\n', "hello\nworld"),
        ('en:\n  a: "hello\n    world"\n  b: z\n', "hello world!"),
    ],
)
def test_yaml_double_with_raw_line_breaks_is_written_fresh(
    source: str, new_text: str
) -> None:
    assert yaml_round_trip(source, "a", new_text) == (new_text, new_text)


def test_yaml_keep_block_identity_is_a_no_op() -> None:
    source = "en:\n  a: |+\n    one\n\n  b: z\n"
    value = yaml_parser.parse_text(source, "YML").units[0].values[0]
    assert value.text == "one\n\n"
    assert encode_value("yaml", value.style, value.raw, value.text) == value.raw
    assert yaml_round_trip(source, "a", "two\n\n") == ("two\n\n", "two\n\n")


def test_yaml_explicit_indent_block_is_refused() -> None:
    source = "en:\n  a: |2\n      indented\n    one\n  b: z\n"
    value = yaml_parser.parse_text(source, "YML").units[0].values[0]
    assert yaml.safe_load(source)["en"]["a"] == value.text == "  indented\none\n"
    with pytest.raises(EditError):
        encode_value("yaml", value.style, value.raw, "plain\n")


@pytest.mark.parametrize("new_text", [" \nx\n", "\t\n", "x\n \n", "a\n\t\nb\n"])
def test_yaml_block_refuses_whitespace_only_lines(new_text: str) -> None:
    lit = yaml_values()["lit"]
    with pytest.raises(EditError):
        encode_value("yaml", "literal", lit.raw, new_text)


@pytest.mark.parametrize("new_text", ["\nx\n", "a\n\tb\n", "a\n\nb\n"])
def test_yaml_block_edits_read_back_the_same(new_text: str) -> None:
    source = "en:\n  a: |\n    one\n  b: z\n"
    assert yaml_round_trip(source, "a", new_text) == (new_text, new_text)


# --- PO -----------------------------------------------------------------

PO = (
    'msgid ""\n'
    'msgstr ""\n'
    '"Content-Type: text/plain; charset=UTF-8\\n"\n'
    '"Language: fr\\n"\n'
    "\n"
    'msgid "one"\n'
    'msgstr "Un \\"x\\""\n'
    "\n"
    'msgid "two"\n'
    'msgstr ""\n'
    '"ligne un\\n"\n'
    '"ligne deux\\n"\n'
    '"fin"\n'
)


def po_values() -> dict:  # type: ignore[type-arg]
    parsed = po_parser.parse_text(PO)
    assert parsed.errors == []
    return {unit.key: unit.values[0] for unit in parsed.units}


def test_po_single_line_value_is_escaped() -> None:
    value = po_values()["one"]
    assert encode_value("po", value.style, value.raw, 'Un "y"\ttab') == (
        '"Un \\"y\\"\\ttab"'
    )
    assert encode_value("po", "double", '"a"', "x\x01\\") == '"x\\001\\\\"'


def test_po_continuation_lines_follow_one_line_per_newline() -> None:
    value = po_values()["two"]
    assert value.raw == '""\n"ligne un\\n"\n"ligne deux\\n"\n"fin"'
    new = encode_value("po", value.style, value.raw, "ligne un\nligne 2\nfin!")
    assert new == '""\n"ligne un\\n"\n"ligne 2\\n"\n"fin!"'
    assert encode_value("po", value.style, value.raw, "tout") == '"tout"'


def test_po_a_single_line_old_value_stays_one_line() -> None:
    assert encode_value("po", "double", '"a\\nb"', "x\ny") == '"x\\ny"'
    assert encode_value("po", "double", '"a"\n"b"', "xy\nz") == '"xy\\nz"'


def test_po_edit_keeps_the_rest_and_reparses() -> None:
    values = po_values()
    edit = edit_for(PO, values["two"], "po", "ligne un\nligne 2\nfin")
    out = apply_edits(PO, [edit])
    assert out.startswith(PO[: values["two"].span[0]])
    assert po_parser.parse_text(out).units[1].values[0].text == "ligne un\nligne 2\nfin"


# --- XML ----------------------------------------------------------------

ANDROID = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    "<resources>\n"
    '    <string name="a">Tom &amp; <b>Jerry</b> it\\\'s</string>\n'
    '    <string name="b">Plain</string>\n'
    "</resources>\n"
)


def test_xml_keeps_markup_and_escapes_a_bare_ampersand() -> None:
    assert encode_value("xml", "", "x", "Tom &amp; <b>J</b>") == "Tom &amp; <b>J</b>"
    assert encode_value("xml", "", "x", "Tom & Jerry &#233; &lt;") == (
        "Tom &amp; Jerry &#233; &lt;"
    )


def test_xml_edit_keeps_entities_outside_the_span() -> None:
    parsed = android_parser.parse_text(ANDROID)
    assert parsed.errors == []
    value = parsed.units[1].values[0]
    edit = edit_for(ANDROID, value, "xml", "Simple & easy")
    out = apply_edits(ANDROID, [edit])
    assert out == ANDROID.replace(">Plain<", ">Simple &amp; easy<")


@pytest.mark.parametrize(
    "inner", ["<![CDATA[Tom & Jerry <b>]]>", "a <!-- x & y --> b", "&lt;b&gt; &#169;"]
)
def test_xml_identity_re_encode_is_a_no_op(inner: str) -> None:
    assert encode_value("xml", "", inner, inner) == inner


def test_xml_escapes_a_bare_ampersand_only_outside_cdata_and_comments() -> None:
    new = "A & <![CDATA[B & C]]> & <!-- D & E --> F & G"
    assert encode_value("xml", "", "x", new) == (
        "A &amp; <![CDATA[B & C]]> &amp; <!-- D & E --> F &amp; G"
    )


def test_unknown_format_or_style_is_refused() -> None:
    with pytest.raises(EditError):
        encode_value("toml", "double", '"a"', "b")
    with pytest.raises(EditError):
        encode_value("yaml", "weird", "a", "b")


# --- apply_edits --------------------------------------------------------


def test_edits_apply_from_the_end_and_keep_other_text() -> None:
    text = "aaa bbb ccc"
    out = apply_edits(text, [Edit((0, 3), "aaa", "XX"), Edit((8, 11), "ccc", "Y")])
    assert out == "XX bbb Y"
    out = apply_edits(text, [Edit((8, 11), "ccc", "Y"), Edit((0, 3), "aaa", "XX")])
    assert out == "XX bbb Y"


def test_an_old_raw_no_longer_at_its_span_is_refused() -> None:
    with pytest.raises(StaleEdit):
        apply_edits("aaa bbb", [Edit((4, 7), "ccc", "x")])
    with pytest.raises(StaleEdit):
        apply_edits("aaa", [Edit((2, 9), "a", "x")])


def test_overlapping_edits_are_refused() -> None:
    with pytest.raises(EditError):
        apply_edits("abcdef", [Edit((0, 4), "abcd", "x"), Edit((2, 6), "cdef", "y")])


def test_a_newline_in_new_raw_becomes_the_file_ending() -> None:
    text = "a\r\nb\r\nc\r\n"
    assert apply_edits(text, [Edit((0, 1), "a", "x\ny")]) == "x\r\ny\r\nb\r\nc\r\n"
    assert apply_edits("a\nb\n", [Edit((0, 1), "a", "x\ny")]) == "x\ny\nb\n"


def test_mixed_endings_refuse_only_an_edit_that_adds_a_newline() -> None:
    text = "a\r\nb\nc"
    assert apply_edits(text, [Edit((0, 1), "a", "x")]) == "x\r\nb\nc"
    with pytest.raises(EditError):
        apply_edits(text, [Edit((0, 1), "a", "x\ny")])


# --- apply_file ---------------------------------------------------------


def test_apply_file_keeps_bom_crlf_and_non_ascii_bytes(tmp_path: Path) -> None:
    body = '{\r\n  "a": "été {nmae}",\r\n  "b": "€"\r\n}\r\n'
    path = tmp_path / "f.json"
    path.write_bytes(b"\xef\xbb\xbf" + body.encode("utf-8"))
    text, _ = read_text(path)
    value = first(json_parser.parse_text(text, "KEYVALUEJSON"))
    apply_file(path, [edit_for(text, value, "json", "été {name}")])
    assert path.read_bytes() == b"\xef\xbb\xbf" + body.replace("nmae", "name").encode(
        "utf-8"
    )


def test_apply_file_writes_back_in_the_files_encoding(tmp_path: Path) -> None:
    body = '{"a": "café {nmae}", "b": "ü"}'
    path = tmp_path / "f.json"
    path.write_bytes(body.encode("latin-1"))
    raw_before = path.read_bytes()
    # the reader decodes it as UTF-8 only when valid; read it as latin-1 by hand
    text = raw_before.decode("latin-1")
    value = first(json_parser.parse_text(text, "KEYVALUEJSON"))
    edit = edit_for(text, value, "json", "café {name}")
    apply_file(path, [edit], encoding="iso-8859-1")
    assert path.read_bytes() == body.replace("nmae", "name").encode("latin-1")


def test_apply_file_po_uses_the_declared_charset(tmp_path: Path) -> None:
    po = (
        'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=ISO-8859-1\\n"\n'
        '\nmsgid "a"\nmsgstr "café %(nmae)s"\n'
    )
    path = tmp_path / "f.po"
    path.write_bytes(po.encode("latin-1"))
    text, encoding = read_text(path, "po")
    assert encoding == "iso8859-1"
    unit = [u for u in po_parser.parse_text(text, encoding).units][0]
    value = unit.values[0]
    apply_file(path, [edit_for(text, value, "po", "café %(name)s")], declared="po")
    assert path.read_bytes() == po.replace("nmae", "name").encode("latin-1")


def test_apply_file_refuses_what_the_encoding_cannot_hold(tmp_path: Path) -> None:
    path = tmp_path / "f.json"
    path.write_bytes('{"a": "x"}'.encode("latin-1"))
    before = path.read_bytes()
    text = before.decode("latin-1")
    value = first(json_parser.parse_text(text, "KEYVALUEJSON"))
    with pytest.raises(EditError):
        apply_file(path, [edit_for(text, value, "json", "€")], encoding="iso-8859-1")
    assert path.read_bytes() == before


def test_apply_file_refuses_a_stale_edit_and_writes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "f.json"
    path.write_bytes(b'{"a": "x", "b": "y"}')
    before = path.read_bytes()
    edits = [Edit((6, 9), '"x"', '"z"'), Edit((17, 20), '"q"', '"w"')]
    with pytest.raises(StaleEdit):
        apply_file(path, edits)
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["f.json"]


def test_apply_file_keeps_the_file_mode(tmp_path: Path) -> None:
    path = tmp_path / "f.json"
    path.write_bytes(b'{"a": "x"}')
    path.chmod(0o640)
    mode_before = stat.S_IMODE(path.stat().st_mode)
    apply_file(path, [Edit((6, 9), '"x"', '"y"')])
    assert path.read_bytes() == b'{"a": "y"}'
    assert stat.S_IMODE(path.stat().st_mode) == mode_before
    assert [p.name for p in tmp_path.iterdir()] == ["f.json"]


def test_apply_file_writes_through_a_symlink(tmp_path: Path) -> None:
    real = tmp_path / "real" / "f.json"
    real.parent.mkdir()
    real.write_bytes(b'{"a": "x"}')
    real.chmod(0o640)
    mode_before = stat.S_IMODE(real.stat().st_mode)
    link = tmp_path / "link.json"
    try:
        link.symlink_to(real)
    except (OSError, NotImplementedError) as error:  # pragma: no cover
        pytest.skip(f"cannot create symlinks here: {type(error).__name__}")
    apply_file(link, [Edit((6, 9), '"x"', '"y"')])
    assert link.is_symlink()
    assert real.read_bytes() == b'{"a": "y"}'
    assert stat.S_IMODE(real.stat().st_mode) == mode_before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["link.json", "real"]
    assert [p.name for p in real.parent.iterdir()] == ["f.json"]


def test_apply_file_refuses_a_hard_linked_file(tmp_path: Path) -> None:
    path = tmp_path / "f.json"
    path.write_bytes(b'{"a": "x"}')
    other = tmp_path / "g.json"
    try:
        os.link(path, other)
    except (OSError, NotImplementedError) as error:  # pragma: no cover
        pytest.skip(f"cannot create hard links here: {type(error).__name__}")
    with pytest.raises(EditError):
        apply_file(path, [Edit((6, 9), '"x"', '"y"')])
    assert path.read_bytes() == other.read_bytes() == b'{"a": "x"}'
    assert sorted(p.name for p in tmp_path.iterdir()) == ["f.json", "g.json"]


# --- shape of the module ------------------------------------------------


def test_module_imports_only_the_standard_library() -> None:
    scripts = REPO / "plugin" / "scripts"
    source = (scripts / "span_edit.py").read_text("utf-8")
    names: Set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    local = {path.stem for path in scripts.glob("*.py")}
    stdlib = getattr(sys, "stdlib_module_names", None)
    allowed = set(stdlib) if stdlib else {
        "__future__", "codecs", "dataclasses", "json", "os", "pathlib", "re",
        "shutil", "tempfile", "typing",
    }  # fmt: skip
    assert names <= allowed | local
    assert not names & {"urllib", "http", "socket", "ssl", "subprocess"}


def test_layout_check_passes_on_the_plugin() -> None:
    assert check_layout(REPO / "plugin") == {"findings": []}
