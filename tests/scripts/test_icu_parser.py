"""Tests for the ICU MessageFormat parser."""

from __future__ import annotations

import sys
from typing import List, Tuple

import icu_parser
import pytest
from icu_parser import (
    MAX_NESTING,
    Argument,
    Branch,
    Message,
    Pound,
    Text,
    arguments,
    is_index,
    parse,
)


def only_arg(text: str) -> Argument:
    message = parse(text)
    assert message.errors == []
    assert len(message.nodes) == 1
    node = message.nodes[0]
    assert isinstance(node, Argument)
    return node


def errs(text: str) -> List[Tuple[str, int]]:
    return [(e.kind, e.offset) for e in parse(text).errors]


def selectors(arg: Argument) -> List[str]:
    return [b.selector for b in arg.branches]


# --- constructs ----------------------------------------------------------


def test_plain_text_is_one_text_node() -> None:
    message = parse("Hello world")
    assert message.errors == []
    assert message.nodes == [Text(0, 11, "Hello world")]


def test_empty_text_has_no_nodes() -> None:
    message = parse("")
    assert message.nodes == [] and message.errors == []


def test_simple_named_argument() -> None:
    message = parse("Hi {name}!")
    assert message.errors == []
    arg = message.nodes[1]
    assert isinstance(arg, Argument)
    assert (arg.name, arg.start, arg.end, arg.name_start) == ("name", 3, 9, 4)
    assert arg.type == ""
    assert message.nodes[0] == Text(0, 3, "Hi ")
    assert message.nodes[2] == Text(9, 10, "!")


def test_positional_argument_and_spaces_around_the_name() -> None:
    arg = only_arg("{ 0 }")
    assert arg.name == "0" and is_index(arg.name)
    assert arg.name_start == 2


@pytest.mark.parametrize("kind", ["number", "date", "time"])
def test_typed_arguments_with_and_without_style(kind: str) -> None:
    plain = only_arg("{x, %s}" % kind)
    assert (plain.name, plain.type, plain.style) == ("x", kind, "")
    styled = only_arg("{x, %s, short}" % kind)
    assert (styled.type, styled.style) == (kind, "short")


@pytest.mark.parametrize("kind", ["spellout", "ordinal", "duration"])
def test_spellout_ordinal_and_duration_take_any_style_or_none(kind: str) -> None:
    plain = only_arg("{x, %s}" % kind)
    assert (plain.type, plain.style, plain.branches) == (kind, "", [])
    for style in ("%spellout-ordinal", "short", "a, b"):
        styled = only_arg("{x, %s, %s}" % (kind, style))
        assert (styled.type, styled.style, styled.branches) == (kind, style, [])
        assert parse("{x, %s, %s}" % (kind, style)).errors == []


def test_spellout_ordinal_and_duration_nested_in_branches() -> None:
    text = (
        "{n, plural, one {{n, spellout, %spellout-ordinal} # {d, duration, short}} "
        "other {{g, select, a {{n, ordinal}} other {{d, duration}}}}}"
    )
    message = parse(text)
    assert message.errors == []
    assert [(a.name, a.type) for a in arguments(message)] == [
        ("n", "plural"),
        ("n", "spellout"),
        ("d", "duration"),
        ("g", "select"),
        ("n", "ordinal"),
        ("d", "duration"),
    ]


def test_a_typed_style_with_braces_is_not_a_branch_map() -> None:
    arg = only_arg("{n, ordinal, one {x} other {y}}")
    assert arg.branches == [] and arg.style == "one {x} other {y}"


def test_number_style_may_hold_a_quoted_brace_and_a_skeleton() -> None:
    assert only_arg("{n, number, ::currency/USD}").style == "::currency/USD"
    assert only_arg("{n, number, '{'#}").style == "'{'#"


def test_plural_with_exact_values_keywords_and_pound() -> None:
    arg = only_arg("{count, plural, =0 {none} one {# item} other {# items}}")
    assert (arg.name, arg.type, arg.offset) == ("count", "plural", 0)
    assert selectors(arg) == ["=0", "one", "other"]
    assert [b.explicit for b in arg.branches] == [True, False, False]
    one = arg.branches[1]
    assert [type(n) for n in one.nodes] == [Pound, Text]
    assert one.nodes[0] == Pound(31, 32)
    assert one.nodes[1] == Text(32, 37, " item")


def test_branch_spans_cover_the_braces_of_the_body() -> None:
    text = "{n, plural, one {a} other {bb}}"
    arg = only_arg(text)
    one, other = arg.branches
    assert text[one.body_start : one.body_end] == "a"
    assert text[other.body_start : other.body_end] == "bb"
    assert one.start == text.index("one")


def test_plural_offset() -> None:
    arg = only_arg("{n, plural, offset:1 =0 {no one} other {# others}}")
    assert arg.offset == 1
    assert selectors(arg) == ["=0", "other"]


def test_offset_with_a_space_after_the_colon() -> None:
    arg = only_arg("{n, plural, offset: 2 other {x}}")
    assert arg.offset == 2 and selectors(arg) == ["other"]


def test_offset_of_nine_digits_is_read() -> None:
    arg = only_arg("{n, plural, offset:123456789 other {x}}")
    assert arg.offset == 123456789


@pytest.mark.parametrize("sep", ["", " "])
def test_offset_with_too_many_digits_is_a_bad_offset(sep: str) -> None:
    for digits in ("1234567890", "9" * 5000):
        text = "{n, plural, offset:" + sep + digits + " other {x}}"
        assert ("bad-offset", 12) in errs(text)


def test_selectordinal() -> None:
    arg = only_arg("{n, selectordinal, one {#st} two {#nd} few {#rd} other {#th}}")
    assert arg.type == "selectordinal"
    assert selectors(arg) == ["one", "two", "few", "other"]
    assert isinstance(arg.branches[0].nodes[0], Pound)


def test_select() -> None:
    arg = only_arg("{g, select, male {He} female {She} other {They}}")
    assert arg.type == "select"
    assert selectors(arg) == ["male", "female", "other"]


def test_unknown_plural_category_names_still_parse() -> None:
    arg = only_arg("{n, plural, one {a} othr {b}}")
    assert selectors(arg) == ["one", "othr"]


def test_branches_without_spaces_around_braces() -> None:
    arg = only_arg("{n,plural,=1{a}other{b}}")
    assert selectors(arg) == ["=1", "other"]


def test_nesting_and_arguments_walk_in_text_order() -> None:
    text = (
        "{g, select, female {{n, plural, one {{name} has # cat} "
        "other {{name} has # cats}}} other {{n, number}}}"
    )
    message = parse(text)
    assert message.errors == []
    assert [a.name for a in arguments(message)] == [
        "g",
        "n",
        "name",
        "name",
        "n",
    ]


def nested_selects(depth: int) -> str:
    return "{a, select, other {" * depth + "y" + "}}" * depth


def test_nesting_up_to_the_limit_parses() -> None:
    message = parse(nested_selects(MAX_NESTING))
    assert message.errors == []
    assert len(list(arguments(message))) == MAX_NESTING


def test_nesting_past_the_limit_is_an_error_and_keeps_the_outer_levels() -> None:
    message = parse(nested_selects(1000) + " {z}")
    level = len("{a, select, other {")
    assert [(e.kind, e.offset) for e in message.errors] == [
        ("nested-too-deep", level * MAX_NESTING)
    ]
    assert [a.name for a in arguments(message)] == ["a"] * MAX_NESTING + ["z"]


def test_recursion_error_is_a_syntax_error_not_a_crash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(icu_parser, "MAX_NESTING", 10**9)
    message = parse("{x} " + nested_selects(sys.getrecursionlimit()))
    assert [(e.kind, e.offset) for e in message.errors] == [("nested-too-deep", 0)]
    assert message.nodes == []


def test_arguments_walks_a_deep_tree_without_recursion() -> None:
    depth = 5000
    root = inner = Argument("n0", 0, 1, type="select")
    for k in range(1, depth):
        child = Argument("n%d" % k, 0, 1, type="select")
        inner.branches.append(Branch("x", 0, 0, 0, [child]))
        inner = child
    names = [a.name for a in arguments(Message([root, Argument("last", 0, 1)]))]
    assert names == ["n%d" % k for k in range(depth)] + ["last"]


def test_pound_is_a_node_only_directly_inside_a_plural_branch() -> None:
    plural = only_arg("{n, plural, other {# x}}")
    assert isinstance(plural.branches[0].nodes[0], Pound)
    select = only_arg("{g, select, other {# x}}")
    assert select.branches[0].nodes == [Text(19, 22, "# x")]
    nested = only_arg("{n, plural, other {{g, select, other {#}}}}")
    inner = nested.branches[0].nodes[0]
    assert isinstance(inner, Argument)
    assert inner.branches[0].nodes == [Text(38, 39, "#")]
    assert parse("a # b").nodes == [Text(0, 5, "a # b")]


# --- apostrophes ---------------------------------------------------------


def test_doubled_apostrophe_is_a_literal_apostrophe() -> None:
    message = parse("it''s {x}")
    assert message.errors == []
    assert message.nodes[0] == Text(0, 6, "it's ")


def test_lone_apostrophe_is_text() -> None:
    message = parse("don't {x}")
    assert message.nodes[0] == Text(0, 6, "don't ")
    assert [a.name for a in arguments(message)] == ["x"]


def test_quoted_braces_are_text_not_an_argument() -> None:
    message = parse("a '{x}' b")
    assert message.errors == []
    assert list(arguments(message)) == []
    assert message.nodes == [Text(0, 9, "a {x} b")]


def test_quoted_brace_alone_does_not_unbalance() -> None:
    assert parse("'{'").errors == []
    assert parse("'}' and '{'").errors == []


def test_doubled_apostrophe_inside_a_quote_is_one_apostrophe() -> None:
    message = parse("'{it''s}'")
    assert message.errors == []
    assert message.nodes == [Text(0, 9, "{it's}")]


def test_unterminated_quote_runs_to_the_end() -> None:
    message = parse("a '{x} b")
    assert message.errors == []
    assert list(arguments(message)) == []


def test_pound_quoted_in_plural_is_text() -> None:
    arg = only_arg("{n, plural, other {'#' is # }}")
    nodes = arg.branches[0].nodes
    assert nodes[0] == Text(19, 26, "# is ")
    assert isinstance(nodes[1], Pound)


def test_apostrophe_before_a_brace_quotes_to_the_end_even_after_a_letter() -> None:
    message = parse("l'{x}")
    assert message.errors == []
    assert message.nodes == [Text(0, 5, "l{x}")]


# --- errors --------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Hello {name", [("unbalanced-brace", 6)]),
        ("Hello name}", [("unbalanced-brace", 10)]),
        ("a } b", [("unbalanced-brace", 2)]),
        ("{count, plural, one {a} other {b}", [("unbalanced-brace", 0)]),
        ("{n, plural, one {a", [("unbalanced-brace", 16)]),
        ("{n, plural, one", [("unbalanced-brace", 0)]),
        ("{a, number, short", [("unbalanced-brace", 0)]),
        ("{a {b}", [("unbalanced-brace", 0)]),
        ("'{' {x", [("unbalanced-brace", 4)]),
        ("{, number}", [("missing-argument-name", 0)]),
        ("{  }", [("missing-argument-name", 0)]),
        ("{}", [("missing-argument-name", 0)]),
        ("{x, bogus}", [("unknown-argument-type", 4)]),
        ("{x, }", [("unknown-argument-type", 4)]),
        ("{x, foo}", [("unknown-argument-type", 4)]),
        ("{x, foo, a {b}}", [("unknown-argument-type", 4)]),
        ("{x, bogus, a {b}}", [("unknown-argument-type", 4)]),
        ("{n, plural, }", [("no-branches", 0)]),
        ("{n, plural}", [("no-branches", 0)]),
        ("{g, select, }", [("no-branches", 0)]),
        ("{n, plural, offset:1}", [("no-branches", 0)]),
        ("{n, plural, one }", [("branch-without-braces", 12)]),
        ("{n, plural, one other {b}}", [("branch-without-braces", 12)]),
        ("{g, select, male other {x}}", [("branch-without-braces", 12)]),
        ("{n, plural, offset:x other {b}}", [("bad-offset", 12)]),
        ("{n, plural, offset: other {b}}", [("bad-offset", 12)]),
        ("{n, plural, offset:-1 other {b}}", [("bad-offset", 12)]),
        ("{n, plural, offset:1.5 other {b}}", [("bad-offset", 12)]),
        ("{n, plural, =x {a} other {b}}", [("bad-selector", 12)]),
        ("{n, plural, = {a} other {b}}", [("bad-selector", 12)]),
        ("{n, plural, {a} other {b}}", [("bad-selector", 12)]),
        pytest.param(
            nested_selects(MAX_NESTING + 1),
            [("nested-too-deep", 19 * MAX_NESTING)],
            id="nested-too-deep",
        ),
    ],
)
def test_each_error_kind_with_its_offset(
    text: str, expected: List[Tuple[str, int]]
) -> None:
    assert errs(text) == expected


def test_error_inside_a_nested_branch_has_its_absolute_offset() -> None:
    text = "{g, select, a {{n, plural, one }} other {x}}"
    assert errs(text) == [("branch-without-braces", 27)]
    assert text[27:30] == "one"


def test_each_error_is_a_syntax_error_of_the_icu_rule_with_a_message() -> None:
    for text in ["{x", "}", "{}", "{x, y}", "{n, plural}", "{n, plural, a}"]:
        for error in parse(text).errors:
            assert (error.type, error.rule) == ("syntax", "icu-parse")
            assert error.message


def test_errors_carry_an_offset_and_no_line_or_column() -> None:
    (error,) = parse("line one\nline {two").errors
    assert error.offset == 14
    assert not hasattr(error, "line") and not hasattr(error, "col")
    assert not hasattr(only_arg("{x}"), "positional")


def test_several_errors_are_reported_in_text_order() -> None:
    kinds = errs("{x, bogus} and } and {y, plural}")
    assert kinds == [
        ("unknown-argument-type", 4),
        ("unbalanced-brace", 15),
        ("no-branches", 21),
    ]


def test_a_branch_error_does_not_hide_later_branches() -> None:
    message = parse("{n, plural, one other {b}}")
    (arg,) = list(arguments(message))
    assert selectors(arg) == ["other"]


def test_is_index_is_the_only_index_test() -> None:
    for name in ("0", "7", "123456789"):
        assert is_index(name)
    for name in ("", "x", "1x", "1234567890", "\u0661", "-1", "1.5"):
        assert not is_index(name)
    assert not hasattr(icu_parser, "line_at")


@pytest.mark.parametrize(
    "text, offset",
    [
        ("{n, plural, one {x} other {y} other {z}}", 30),
        ("{n, selectordinal, one {x} one {y} other {z}}", 27),
        ("{g, select, a {x} a {y} other {z}}", 18),
        ("{n, plural, =1 {x} =1 {y} other {z}}", 19),
    ],
)
def test_a_repeated_selector_is_a_bad_selector(text: str, offset: int) -> None:
    assert errs(text) == [("bad-selector", offset)]


def test_a_select_without_other_is_a_bad_selector_and_a_plural_is_not() -> None:
    assert errs("{g, select, a {x}}") == [("bad-selector", 0)]
    assert errs("{n, plural, one {x}}") == []
    assert errs("{g, select, a {x} other {y}}") == []


@pytest.mark.parametrize(
    "text, offset",
    [
        ("{user.name}", 1),
        ("{user-name}", 1),
        ("{first name}", 1),
        ("{a$b, number}", 1),
        ("Hi { a@b } there", 5),
        ("{n, plural, one {{x:y}} other {#}}", 18),
    ],
)
def test_a_bad_argument_name_is_reported_at_the_name(text: str, offset: int) -> None:
    assert ("bad-argument-name", offset) in errs(text)


@pytest.mark.parametrize("text", ["{café}", "{0}", "{ user }", "{user_name}", "{名前}"])
def test_valid_argument_names_are_clean(text: str) -> None:
    assert errs(text) == []


def test_a_quoted_literal_in_a_date_or_time_style() -> None:
    arg = only_arg("{t, time, HH:mm 'Uhr'}")
    assert (arg.type, arg.style) == ("time", "HH:mm 'Uhr'")
    assert errs("Termin um {t, time, HH:mm 'Uhr'} mit {name}") == []
    assert only_arg("{n, number, ''yy}").style == "''yy"
    assert only_arg("{n, number, '{'#}").style == "'{'#"


def test_an_unclosed_quote_in_a_style_is_an_error() -> None:
    assert [kind for kind, _ in errs("{n, number, it's}")] == ["unbalanced-brace"]


def test_many_stray_braces_are_linear() -> None:
    import time

    start = time.perf_counter()
    message = parse("}" * 100000)
    assert len(message.errors) == 100000
    assert time.perf_counter() - start < 1
