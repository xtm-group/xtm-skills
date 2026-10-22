"""Tests for the YAML subset reader."""

from __future__ import annotations

from typing import Any, List, cast

import pytest
import yaml
from yaml_reader import Doc, Map, Scalar, Seq, Unsupported, YamlError, read


def doc(text: str) -> Doc:
    result = read(text)
    assert isinstance(result, Doc), result
    return result


def root_map(text: str) -> Map:
    root = doc(text).root
    assert isinstance(root, Map)
    return root


def scalar_of(text: str) -> Scalar:
    value = root_map(text).entries[0].value
    assert isinstance(value, Scalar)
    return value


def to_py(node: Any) -> Any:
    if node is None:
        return None
    if isinstance(node, Scalar):
        return node.text
    if isinstance(node, Seq):
        return [to_py(item) for item in node.items]
    return {entry.key: to_py(entry.value) for entry in node.entries}


# --- structure and lines ---------------------------------------------------


def test_nested_mapping_and_sequence_lines() -> None:
    text = "a:\n  b: one\n  c:\n    - x\n    - y: 1\n      z: 2\nd: last\n"
    root = root_map(text)
    assert [e.key for e in root.entries] == ["a", "d"]
    assert (root.line, root.end_line) == (1, 7)
    a = root.entries[0]
    assert (a.key_line, a.key_col) == (1, 1)
    inner = a.value
    assert isinstance(inner, Map)
    assert (inner.line, inner.end_line) == (2, 6)
    seq = inner.entries[1].value
    assert isinstance(seq, Seq)
    assert (seq.line, seq.end_line) == (4, 6)
    assert len(seq.items) == 2
    item = seq.items[1]
    assert isinstance(item, Map)
    assert (item.line, item.end_line) == (5, 6)
    assert [e.key for e in item.entries] == ["y", "z"]


def test_scalar_position_and_raw_span() -> None:
    text = "key:   value here  # note\nother: 2\n"
    value = scalar_of(text)
    assert value.style == "plain"
    assert value.text == "value here"
    assert (value.line, value.col, value.end_line, value.end_col) == (1, 8, 1, 18)
    assert text[value.span[0] : value.span[1]] == "value here"
    assert value.raw == "value here"


def test_sequence_at_the_same_indent_as_its_key() -> None:
    root = root_map("list:\n- a\n- b\nnext: c\n")
    assert [e.key for e in root.entries] == ["list", "next"]
    seq = root.entries[0].value
    assert isinstance(seq, Seq)
    assert [to_py(i) for i in seq.items] == ["a", "b"]


def test_empty_value_is_an_empty_plain_scalar() -> None:
    value = scalar_of("a:\nb: x\n")
    assert value.text == ""
    assert value.style == "plain"
    assert value.span[0] == value.span[1]


def test_comments_and_blank_lines_are_skipped() -> None:
    text = "# top\n\na: 1  # c\n  # indented comment\n\nb: 2\n"
    assert to_py(doc(text).root) == {"a": "1", "b": "2"}


def test_one_leading_document_marker() -> None:
    assert to_py(doc("---\na: 1\n").root) == {"a": "1"}
    assert to_py(doc("# c\n---\na: 1\n").root) == {"a": "1"}


def test_empty_document_has_no_root() -> None:
    assert doc("").root is None
    assert doc("# only a comment\n").root is None
    assert doc("---\n").root is None


def test_crlf_lines_and_spans() -> None:
    text = "a: one\r\nb: two\r\n"
    root = root_map(text)
    value = root.entries[1].value
    assert isinstance(value, Scalar)
    assert value.line == 2
    assert text[value.span[0] : value.span[1]] == "two"


def test_top_level_sequence() -> None:
    root = doc("- a\n- b: 1\n- - c\n").root
    assert to_py(root) == ["a", {"b": "1"}, ["c"]]


# --- scalar styles ---------------------------------------------------------


def test_plain_multiline_folds() -> None:
    value = scalar_of("a: first\n  second\n\n  third\nb: x\n")
    assert value.text == "first second\nthird"
    assert (value.line, value.end_line) == (1, 4)


def test_single_quoted() -> None:
    value = scalar_of("a: 'it''s  here: # not a comment'\n")
    assert value.style == "single"
    assert value.text == "it's  here: # not a comment"
    assert value.raw == "'it''s  here: # not a comment'"


def test_double_quoted_escapes() -> None:
    value = scalar_of(r'a: "tab\t nl\n q\" bs\\ u\u00e9 x\x41 sl\/ sp\ "' + "\n")
    assert value.style == "double"
    assert value.text == 'tab\t nl\n q" bs\\ u\u00e9 xA sl/ sp '
    assert value.raw.startswith('"') and value.raw.endswith('"')


def test_double_quoted_multiline_folds() -> None:
    value = scalar_of('a: "one\n  two\n\n  three"\nb: 1\n')
    assert value.text == "one two\nthree"
    assert (value.line, value.end_line) == (1, 4)


def test_double_quoted_escaped_line_break_joins_lines() -> None:
    value = scalar_of('a: "one\\\n   two"\n')
    assert value.text == "onetwo"


def test_literal_scalar_clip_strip_keep() -> None:
    body = "  line one\n    indented\n\n  last\n\n"
    assert scalar_of("a: |\n" + body + "b: x\n").text == (
        "line one\n  indented\n\nlast\n"
    )
    assert scalar_of("a: |-\n" + body + "b: x\n").text == (
        "line one\n  indented\n\nlast"
    )
    assert scalar_of("a: |+\n" + body + "b: x\n").text == (
        "line one\n  indented\n\nlast\n\n"
    )


def test_folded_scalar() -> None:
    body = "  one\n  two\n\n  three\n    more\n  four\n"
    assert scalar_of("a: >\n" + body + "b: x\n").text == (
        "one two\nthree\n  more\nfour\n"
    )
    assert scalar_of("a: >-\n" + body + "b: x\n").text == (
        "one two\nthree\n  more\nfour"
    )


def test_block_scalar_indent_indicator() -> None:
    value = scalar_of("a: |2\n    two extra\n  base\nb: x\n")
    assert value.text == "  two extra\nbase\n"
    assert value.header == "|2"


def test_block_scalar_spans() -> None:
    text = "a: |\n  one\n  two\n\nb: x\n"
    value = scalar_of(text)
    assert value.style == "literal"
    assert (value.line, value.end_line) == (2, 3)
    assert text[value.span[0] : value.span[1]] == "  one\n  two"
    assert value.header == "|"


def test_block_scalar_in_sequence_and_empty() -> None:
    root = doc("- |\n  text\n- >-\n  more\n  words\n- |\n").root
    assert to_py(root) == ["text\n", "more words", ""]


def test_hash_without_space_is_not_a_comment() -> None:
    assert scalar_of("a: v#x\n").text == "v#x"


def test_colon_inside_plain_scalar() -> None:
    assert to_py(doc("a: http://x.test/y\nb:c: d\n").root) == {
        "a": "http://x.test/y",
        "b:c": "d",
    }


def test_quoted_keys() -> None:
    root = root_map("'a b': 1\n\"c\\td\": 2\n")
    assert [e.key for e in root.entries] == ["a b", "c\td"]


def test_no_scalar_is_typed() -> None:
    root = doc("a: yes\nb: 1\nc: null\nd: ~\ne: 1.5\nf: true\n").root
    assert to_py(root) == {
        "a": "yes",
        "b": "1",
        "c": "null",
        "d": "~",
        "e": "1.5",
        "f": "true",
    }


# --- errors ----------------------------------------------------------------


def error(text: str) -> YamlError:
    result = read(text)
    assert isinstance(result, YamlError), result
    return result


def test_tab_indent() -> None:
    result = error("a:\n\tb: 1\n")
    assert result.line == 2
    assert "tab" in result.message


def test_bad_indent() -> None:
    result = error("a:\n    b: 1\n  c: 2\n")
    assert result.line == 3
    result = error("a: 1\n  b: 2\n")
    assert result.line == 2


def test_duplicate_key() -> None:
    result = error("a: 1\nb: 2\na: 3\n")
    assert result.line == 3
    assert "duplicate" in result.message
    assert error("m:\n  x: 1\n  x: 2\n").line == 3


def test_unterminated_quotes() -> None:
    assert error('a: 1\nb: "never closed\n').line == 2
    assert error("a: 'open\nb: 2\n").line == 1


def test_bad_escape_and_after_quote_text() -> None:
    assert error('a: "bad \\q"\n').line == 1
    assert error('a: "x" y\n').line == 1


def test_mapping_value_not_allowed_in_plain_scalar() -> None:
    assert error("a: b: c\n").line == 1


def test_reserved_plain_start() -> None:
    assert error("a: %{name} here\n").line == 1


def test_item_where_key_expected() -> None:
    assert error("a: 1\n- b\n").line == 2


def unsupported(text: str) -> Unsupported:
    result = read(text)
    assert isinstance(result, Unsupported), result
    return result


@pytest.mark.parametrize(
    "text, construct, line",
    [
        ("a: &x 1\nb: 2\n", "anchor", 1),
        ("a: 1\nb:\n  <<: *x\n", "merge key", 3),
        ("a: {b: 1}\n", "flow mapping", 1),
        ("a:\n  - [1, 2]\n", "flow sequence", 2),
        ("a: !!str 1\n", "tag", 1),
        ("a: !custom x\n", "tag", 1),
        ("a: 1\n---\nb: 2\n", "second document", 2),
        ("{a: 1}\n", "flow mapping", 1),
        ("a: [x, y]\n", "flow sequence", 1),
        ("a: [x] # c\n", "flow sequence", 1),
        ("a: [x]#c\n", "flow sequence", 1),
        ("a: [x,\n  y]\n", "flow sequence", 1),
        ("a: [x\n]\n", "flow sequence", 1),
        ("a: [[x], {y: [z]}]\n", "flow sequence", 1),
        ('a: ["]", x]\n', "flow sequence", 1),
        ("a: ['x]', y]\n", "flow sequence", 1),
        ('a: ["\\"]", x]\n', "flow sequence", 1),
        ("a: ['it''s]', x]\n", "flow sequence", 1),
        ("a: [it's, x]\n", "flow sequence", 1),
        ("a: [x # ]\n  ]\n", "flow sequence", 1),
        ("[a]: b\n", "flow sequence", 1),
        ("- {a: b}: c\n", "flow mapping", 1),
        # YAML 1.2 allows `;` in an anchor name; some parsers reject it.
        ("a: &nbsp;\n", "anchor", 1),
        ("a: &nbsp; text\n", "anchor", 1),
        ("? a\n: b\n", "complex key", 1),
        ("%YAML 1.2\n---\na: 1\n", "directive", 1),
    ],
)
def test_unsupported_constructs(text: str, construct: str, line: int) -> None:
    result = unsupported(text)
    assert result.construct == construct
    assert result.line == line


INVALID_NODE_STARTS = [
    ("a: 1\nb: *x\n", "undefined alias", 2),
    ("a: *bold*\n", "undefined alias", 1),
    ("- *x\n", "undefined alias", 1),
    ("*x : b\n", "undefined alias", 1),
    ("a: {name} items\n", "after a flow collection", 1),
    ("a: [beta] feature\n", "after a flow collection", 1),
    ("a: [x]]\n", "after a flow collection", 1),
    ("a: [x],\n", "after a flow collection", 1),
    ("a:\n  [x] y\n", "after a flow collection", 2),
    ("a: [x,\n  y] z\n", "after a flow collection", 2),
    ("a: [b]: c\n", "after a flow collection", 1),
    ("a: [x\n", "never closed", 1),
    ("a: [x\nb: c\n", "never closed", 1),
    ("a: {x]\n", "unbalanced", 1),
    ("a: [x}\n", "unbalanced", 1),
]


@pytest.mark.parametrize("text, message, line", INVALID_NODE_STARTS)
def test_invalid_alias_or_flow_collection_is_an_error(
    text: str, message: str, line: int
) -> None:
    result = error(text)
    assert message in result.message
    assert result.line == line
    with pytest.raises(yaml.YAMLError):
        yaml.load(text, Loader=yaml.BaseLoader)


def test_first_problem_wins() -> None:
    assert isinstance(read("a: 1\na: 2\nb: &x 1\n"), YamlError)
    assert isinstance(read("b: &x 1\na: 1\na: 2\n"), Unsupported)


# --- PyYAML parity ---------------------------------------------------------

PARITY: List[str] = [
    "a: 1\nb: two\n",
    "en:\n  hello: Hello\n  nested:\n    deep: 'Quoted ''text'''\n",
    "list:\n  - a\n  - b\n  - c: 1\n    d: 2\n",
    'k: "line\\nbreak and \\u00e9"\n',
    "k: |\n  one\n  two\n",
    "k: |-\n  one\n  two\n\n",
    "k: |+\n  one\n\n\nnext: x\n",
    "k: >\n  folded\n  text\n\n  para\n",
    "k: >-\n  folded\n   more indented\n  back\n",
    "k: |2\n    wide\n  base\n",
    "k: plain\n  continued\n    again\nz: 1\n",
    "# c\n---\nroot:\n  - one # trailing\n  - two\n",
    "a:\n- x\n- y\nb:\n- z\n",
    "- - a\n  - b\n- - c\n",
    "'quoted key': v\n\"other key\": w\n",
    "a:\n\nb:\n  c:\n",
    'msg: "multi\n  line\n\n  quote"\n',
    "email: user@example.test\nurl: https://example.test/a?b=c#frag\n",
    "k: it's fine\nj: a - b\n",
    "empty: ''\nempty2: \"\"\n",
    "a:\n  - |\n    block in seq\n  - >\n    folded in seq\n",
    "x:\r\n  y: z\r\n",
]


@pytest.mark.parametrize("text", PARITY)
def test_parity_with_pyyaml_base_loader(text: str) -> None:
    expected = yaml.load(text, Loader=yaml.BaseLoader)
    # The base loader reads an empty value as an empty string too.
    assert to_py(doc(text).root) == cast(Any, expected)


@pytest.mark.parametrize("text", ["a: -\n", "a: - z\n", "a:   - z\n"])
def test_a_dash_after_a_key_is_not_a_scalar(text: str) -> None:
    assert isinstance(read(text), YamlError)
    with pytest.raises(yaml.YAMLError):
        yaml.safe_load(text)


def test_deep_nesting_is_an_error_not_a_crash() -> None:
    text = "".join("  " * i + "a:\n" for i in range(3000)) + "  " * 3000 + "b: x\n"
    assert isinstance(read(text), YamlError)
