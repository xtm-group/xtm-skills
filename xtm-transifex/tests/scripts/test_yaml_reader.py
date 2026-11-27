"""Tests for the YAML reader."""

from __future__ import annotations

from typing import Any, List, cast

import pytest
import yaml
import yaml_reader
from locale_entries import ParseError
from yaml_reader import Doc, Map, Scalar, Seq


def doc(text: str) -> Doc:
    return Doc(yaml_reader.read(text))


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


def error(text: str) -> ParseError:
    with pytest.raises(ParseError) as caught:
        yaml_reader.read(text)
    assert caught.value.rule == "file-parse"
    return caught.value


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
    assert error("a: 1\na: 2\nb: *x\n").line == 2
    assert error("b: *x\na: 1\na: 2\n").line == 1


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
    error(text)
    with pytest.raises(yaml.YAMLError):
        yaml.safe_load(text)


def test_deep_nesting_is_an_error_not_a_crash() -> None:
    text = "".join("  " * i + "a:\n" for i in range(3000)) + "  " * 3000 + "b: x\n"
    error(text)


# --- flow collections, anchors, aliases, merges and tags --------------------


class _Strings(yaml.SafeLoader):
    """PyYAML with every plain scalar a string, merges and tags kept."""


_Strings.yaml_implicit_resolvers = {
    "<": list(yaml.SafeLoader.yaml_implicit_resolvers["<"])
}


def _any_tag(loader: Any, suffix: str, node: Any) -> Any:
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_mapping(node, deep=True)


def _any_tag_str(loader: Any, node: Any) -> Any:
    return loader.construct_scalar(node)


_Strings.add_multi_constructor("", _any_tag)  # type: ignore[no-untyped-call]
_Strings.add_constructor("tag:yaml.org,2002:str", _any_tag_str)


def pyyaml(text: str) -> Any:
    return yaml.load(text, Loader=_Strings)


def read_root(text: str) -> Any:
    return yaml_reader.read(text)


def check(text: str, expected: Any) -> None:
    assert to_py(read_root(text)) == expected
    assert pyyaml(text) == expected


FLOW_CASES = [
    ("a: {a: 1, b: [x, y]}\n", {"a": {"a": "1", "b": ["x", "y"]}}),
    ("days: [Sun, Mon]\n", {"days": ["Sun", "Mon"]}),
    ("days: [Sun,\n  Mon,\n  Tue]\n", {"days": ["Sun", "Mon", "Tue"]}),
    ("m: {a: 1,\n  b: 2}\n", {"m": {"a": "1", "b": "2"}}),
    ("a: [[1, 2], {b: [c]}]\n", {"a": [["1", "2"], {"b": ["c"]}]}),
    (
        "a: ['it''s', \"x, y\", plain text, \"q\\n\"]\n",
        {"a": ["it's", "x, y", "plain text", "q\n"]},
    ),
    ("a: [a: 1, b]\n", {"a": [{"a": "1"}, "b"]}),
    ("[Sun, Mon]\n", ["Sun", "Mon"]),
    ("{a: 1, b: two}\n", {"a": "1", "b": "two"}),
    ("o: {one, two, three}\n", {"o": {"one": "", "two": "", "three": ""}}),
    ("a: []\nb: {}\n", {"a": [], "b": {}}),
    ("a: [x, # c\n  y]\n", {"a": ["x", "y"]}),
    ("a: {\"k\":v, 'j': w}\n", {"a": {"k": "v", "j": "w"}}),
    ("a: [x]\nb: tail\n", {"a": ["x"], "b": "tail"}),
    ("- [a, b]\n- {c: d}\n", [["a", "b"], {"c": "d"}]),
    ("a: [it's, x:y, -z]\n", {"a": ["it's", "x:y", "-z"]}),
]


@pytest.mark.parametrize("text, expected", FLOW_CASES)
def test_flow_collections_are_read_like_pyyaml(text: str, expected: Any) -> None:
    check(text, expected)


def test_flow_nodes_keep_their_lines() -> None:
    text = "days: [Sun,\n  Mon]\nnext: {a: 1}\n"
    root = read_root(text)
    assert isinstance(root, Map)
    days = root.entries[0].value
    assert isinstance(days, Seq)
    assert (days.line, days.end_line) == (1, 2)
    assert [(i.line, i.col) for i in days.items if isinstance(i, Scalar)] == [
        (1, 8),
        (2, 3),
    ]
    assert text[days.span[0] : days.span[1]] == "[Sun,\n  Mon]"
    nxt = root.entries[1].value
    assert isinstance(nxt, Map) and nxt.line == 3
    assert (nxt.entries[0].key_line, nxt.entries[0].key_col) == (3, 8)


ANCHOR_CASES = [
    ("a: &x one\nb: *x\n", {"a": "one", "b": "one"}),
    ("base: &b\n  k: v\nother: *b\n", {"base": {"k": "v"}, "other": {"k": "v"}}),
    ("- &x a\n- *x\n", ["a", "a"]),
    ("a: &x 1\nb: [*x, two]\n", {"a": "1", "b": ["1", "two"]}),
    ("a: &x !!str 1\nb: *x\n", {"a": "1", "b": "1"}),
    ("a: &x [p, q]\nb: *x\n", {"a": ["p", "q"], "b": ["p", "q"]}),
    ("a: &x\n  - p\nb: *x\n", {"a": ["p"], "b": ["p"]}),
]


@pytest.mark.parametrize("text, expected", ANCHOR_CASES)
def test_anchors_and_aliases_are_read_like_pyyaml(text: str, expected: Any) -> None:
    check(text, expected)


def test_an_alias_is_marked_aliased_on_the_copy_only() -> None:
    root = read_root("a: &x\n  k: v\nb: *x\n")
    assert isinstance(root, Map)
    first, second = root.entries[0].value, root.entries[1].value
    assert isinstance(first, Map) and isinstance(second, Map)
    assert not first.aliased and not first.entries[0].value.aliased
    assert second.aliased and second.entries[0].value.aliased
    assert second.entries[0].value.line == first.entries[0].value.line == 2
    assert not read_root("a: x\n").entries[0].value.aliased


def test_a_merge_with_one_alias() -> None:
    text = "b: &b\n  x: 1\n  y: 2\nd:\n  <<: *b\n  y: 3\n"
    root = read_root(text)
    assert isinstance(root, Map)
    merged = root.entries[1].value
    assert isinstance(merged, Map)
    assert to_py(merged) == {"x": "1", "y": "3"} == pyyaml(text)["d"]
    flags = {e.key: e.value.aliased for e in merged.entries}
    assert flags == {"x": True, "y": False}


def test_a_merge_with_a_list_of_aliases_earlier_wins() -> None:
    text = "a: &a\n  k: 1\nb: &b\n  k: 2\n  m: 3\nd:\n  <<: [*a, *b]\n"
    merged = to_py(read_root(text))["d"]
    assert merged == {"k": "1", "m": "3"} == pyyaml(text)["d"]


def test_a_merge_of_a_flow_mapping_and_in_a_flow_mapping() -> None:
    text = "a: &a {k: 1}\nd: {<<: *a, j: 2}\n"
    assert to_py(read_root(text))["d"] == {"k": "1", "j": "2"} == pyyaml(text)["d"]


def test_a_merge_of_something_that_is_not_a_mapping_is_an_error() -> None:
    with pytest.raises(ParseError) as caught:
        yaml_reader.read("a: 1\nd:\n  <<: *x\n")
    assert caught.value.line == 3
    with pytest.raises(ParseError):
        yaml_reader.read("a: &a one\nd:\n  <<: *a\n")


TAG_CASES = [
    ("a: !!str 12\n", {"a": "12"}),
    ("a: !custom x\nb: ! y\n", {"a": "x", "b": "y"}),
    ("a: !<tag:x> y\n", {"a": "y"}),
    ("d: !!map\n  e: f\n", {"d": {"e": "f"}}),
    ("e: !!seq\n  - g\n", {"e": ["g"]}),
    ("a: !!str [x]\n", {"a": ["x"]}),
    ("- !!str a\n- &x !!str b\n- *x\n", ["a", "b", "b"]),
]


@pytest.mark.parametrize("text, expected", TAG_CASES)
def test_tags_are_read_like_pyyaml(text: str, expected: Any) -> None:
    if text.startswith("a: !!str [x]"):
        assert to_py(read_root(text)) == expected
    else:
        check(text, expected)


BAD_CASES = [
    ("a: *x\n", "undefined alias", 1),
    ("a: 1\nb: [*x]\n", "undefined alias", 2),
    ("a: [x\n", "never closed", 1),
    ("a: {x: 1\n", "never closed", 1),
    ("a: [x] y\n", "after a flow collection", 1),
    ("a: [x,\n  y] z\n", "after a flow collection", 2),
    ("a: {x]\n", "unbalanced", 1),
    ("a: [x}\n", "unbalanced", 1),
    ("a: [,]\n", "flow sequence", 1),
    ("a: *x y\n&x: 1\n", "undefined alias", 1),
]


@pytest.mark.parametrize("text, message, line", BAD_CASES)
def test_bad_alias_or_flow_collection_is_a_parse_error(
    text: str, message: str, line: int
) -> None:
    with pytest.raises(ParseError) as caught:
        yaml_reader.read(text)
    assert message in caught.value.message
    assert (caught.value.line, caught.value.rule) == (line, "file-parse")
    with pytest.raises(yaml.YAMLError):
        pyyaml(text)


@pytest.mark.parametrize(
    "text, construct, line",
    [
        ("a: 1\n---\nb: 2\n", "second document", 2),
        ("a: 1\n...\n---\nb: 2\n", "second document", 3),
        ("? a\n: b\n", "complex key", 1),
        ("a: 1\n? b\n: c\n", "complex key", 2),
        ("[a]: b\n", "complex key", 1),
        ("{a: 1}: b\n", "complex key", 1),
        ("%YAML 1.2\n---\na: 1\n", "directive", 1),
    ],
)
def test_valid_yaml_it_cannot_read_is_yaml_unsupported(
    text: str, construct: str, line: int
) -> None:
    with pytest.raises(ParseError) as caught:
        yaml_reader.read(text)
    assert caught.value.rule == "yaml-unsupported"
    assert construct in caught.value.message
    assert caught.value.line == line


def test_read_returns_none_for_an_empty_document() -> None:
    assert yaml_reader.read("") is None
    assert yaml_reader.read("# only a comment\n---\n") is None


def test_plain_block_files_read_as_before() -> None:
    assert to_py(yaml_reader.read("a:\n  b: one\n  c:\n    - x\n")) == {
        "a": {"b": "one", "c": ["x"]}
    }


def test_aliases_that_expand_without_bound_are_refused() -> None:
    lines = ['a0: &a0 ["x", "x"]']
    for i in range(1, 40):
        lines.append(f"a{i}: &a{i} [*a{i - 1}, *a{i - 1}]")
    with pytest.raises(ParseError):
        yaml_reader.read("\n".join(lines) + "\n")


def test_deeply_nested_flow_is_an_error_not_a_crash() -> None:
    with pytest.raises(ParseError):
        yaml_reader.read("a: " + "[" * 20000 + "]" * 20000 + "\n")


# --- the reader's details ---------------------------------------------------


def parse_error(text: str) -> ParseError:
    with pytest.raises(ParseError) as caught:
        yaml_reader.read(text)
    return caught.value


@pytest.mark.parametrize(
    "text",
    [
        "a: &copy; 2024\n",
        "copyright: &copy; 2024 Acme\n",
        "a: &nbsp;\n",
        "a: &nbsp; text\n",
        "a: & more\n",
        "a: &\n",
        "a: [&copy; x]\n",
    ],
)
def test_an_anchor_needs_a_plain_name(text: str) -> None:
    error = parse_error(text)
    assert (error.line, error.rule) == (1, "file-parse")
    with pytest.raises(yaml.YAMLError):
        pyyaml(text)


def test_a_real_anchor_still_reads() -> None:
    check("a: &x value\nb: *x\n", {"a": "value", "b": "value"})
    check("a: [&y 1, *y]\n", {"a": ["1", "1"]})


@pytest.mark.parametrize(
    "text, line",
    [
        ("delimiter: ,\n", 1),
        ("a: ]\n", 1),
        ("a: }x\n", 1),
        ("- ,\n", 1),
        ("@x: y\n", 1),
        ("`x: y\n", 1),
        ("a: 1\n@x: y\n", 2),
        ("a: @x\n", 1),
        ("a: `x\n", 1),
    ],
)
def test_a_reserved_indicator_cannot_start_a_plain_scalar_or_key(
    text: str, line: int
) -> None:
    assert parse_error(text).line == line
    with pytest.raises(yaml.YAMLError):
        pyyaml(text)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("a: x,y\n", {"a": "x,y"}),
        ("a: :x\n", {"a": ":x"}),
        ("a: -x\n", {"a": "-x"}),
        ('"@x": y\n', {"@x": "y"}),
        ('a: "@x"\n', {"a": "@x"}),
        ("a: '`x'\n", {"a": "`x"}),
    ],
)
def test_text_that_only_looks_reserved_is_text(text: str, expected: Any) -> None:
    check(text, expected)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("a: |\n  Hello\n  World", {"a": "Hello\nWorld"}),
        ("a: |\n  Hello\n  World\n", {"a": "Hello\nWorld\n"}),
        ("a: |-\n  Hello", {"a": "Hello"}),
        ("a: |+\n  Hello", {"a": "Hello"}),
        ("a: >\n  Hello\n  World", {"a": "Hello World"}),
        ("a: |\n  x\n    \n", {"a": "x\n  \n"}),
        ("a: |\n  x\n  y\n   \nb: 1\n", {"a": "x\ny\n \n", "b": "1"}),
    ],
)
def test_block_scalar_line_breaks_and_whitespace_lines(
    text: str, expected: Any
) -> None:
    check(text, expected)


@pytest.mark.parametrize(
    "text, line",
    [("a: b\n\t\nc: d\n", 2), ("a: b\n\t# note\nc: d\n", 2)],
)
def test_a_blank_or_comment_line_starting_with_a_tab_is_an_error(
    text: str, line: int
) -> None:
    assert parse_error(text).line == line
    with pytest.raises(yaml.YAMLError):
        pyyaml(text)


def test_a_comment_right_after_a_closing_quote_is_read() -> None:
    check('a: "x"# note\n', {"a": "x"})
    check("a: 'x'# note\nb: \"y\" # c\n", {"a": "x", "b": "y"})


def _block_cases() -> List[str]:
    import random

    rng = random.Random(23)
    headers = ["|", "|-", "|+", ">", ">-", ">+"]
    pieces = ["Hello", "two words", "x", "", "", "  more", "   ", " "]
    cases = []
    for _ in range(600):
        body = [rng.choice(pieces) for _ in range(rng.randint(1, 5))]
        if not any(line.strip() for line in body):
            continue
        indent = "  "
        text = "a: " + rng.choice(headers) + "\n"
        text += "\n".join(indent + line if line else "" for line in body)
        text += rng.choice(["", "\n", "\n\n", "\nb: 1\n", "\n\nb: 1\n"])
        cases.append(text)
    return cases


def test_generated_block_scalars_agree_with_pyyaml() -> None:
    checked = 0
    for text in _block_cases():
        try:
            expected = pyyaml(text)
        except yaml.YAMLError:
            continue
        assert to_py(yaml_reader.read(text)) == expected, text
        checked += 1
    assert checked > 300


def test_a_scalar_keeps_the_tag_it_was_written_with() -> None:
    root = read_root("a: !!str 12\nb: !custom x\nc: y\nd: [!tag z]\ne: &k !!int 5\n")
    assert isinstance(root, Map)
    tags = {e.key: e.value.tag for e in root.entries if isinstance(e.value, Scalar)}
    assert tags == {"a": "!!str", "b": "!custom", "c": "", "e": "!!int"}
    flow = root.entries[3].value
    assert isinstance(flow, Seq) and flow.items[0].tag == "!tag"  # type: ignore[union-attr]
