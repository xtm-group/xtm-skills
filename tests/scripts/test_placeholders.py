"""Tests for token and markup extraction and the malformed forms of each."""

from __future__ import annotations

import time
from typing import List, Tuple

import icu_parser
import placeholders
import pytest
from icu_parser import MAX_NESTING
from placeholders import (
    MARKUP,
    PLACEHOLDER,
    VARIABLE,
    Token,
    Tokens,
    extract,
    po_syntax,
    syntax_for_framework,
)


def names(result: Tokens, kind: str) -> List[str]:
    return [t.name for t in result.tokens if t.kind == kind]


def errors(result: Tokens) -> List[Tuple[str, str]]:
    return [(e.type, e.rule) for e in result.errors]


def placeholder_kinds(result: Tokens) -> List[Tuple[object, str]]:
    return [(t.index, t.conversion) for t in result.tokens if t.kind == PLACEHOLDER]


# --- ICU ---------------------------------------------------------------


def test_icu_simple_and_positional_arguments() -> None:
    r = extract("Hi {name}, you have {0} and {1}", "icu")
    assert names(r, VARIABLE) == ["name"]
    assert placeholder_kinds(r) == [(0, ""), (1, "")]
    assert not r.errors


def test_icu_typed_plural_and_nested_arguments() -> None:
    text = "{count, plural, one {# item for {user}} other {# items for {user}}} on {d, date, short}"
    r = extract(text, "icu")
    assert names(r, VARIABLE) == ["count", "user", "user", "d"]
    assert not r.errors


def test_icu_select_and_offset() -> None:
    text = "{g, select, male {{host} invites} other {{host} and {n, plural, offset:1 =0 {nobody} other {# others}}}}"
    r = extract(text, "icu")
    assert names(r, VARIABLE) == ["g", "host", "host", "n"]


def test_icu_apostrophe_quoting() -> None:
    r = extract("It''s '{literal}' and {real}", "icu")
    assert names(r, VARIABLE) == ["real"]
    r = extract("don't {x}", "icu")
    assert names(r, VARIABLE) == ["x"]


def test_icu_ignores_percent_and_double_braces_are_nested_arguments() -> None:
    r = extract("100%s {x}", "icu")
    assert names(r, VARIABLE) == ["x"]
    assert not placeholder_kinds(r)


def test_icu_brace_errors_are_left_to_the_icu_parser() -> None:
    r = extract("Hello {name", "icu")
    assert not r.errors


def test_icu_nesting_past_the_limit_gives_no_tokens_and_no_error() -> None:
    depth = 1000
    text = "{a, select, other {" * depth + "{y}" + "}}" * depth + " {z}"
    r = extract(text, "icu")
    assert not r.tokens and not r.errors


def test_icu_nesting_at_the_limit_gives_its_tokens() -> None:
    text = "{a, select, other {" * MAX_NESTING + "{y}" + "}}" * MAX_NESTING
    assert names(extract(text, "icu"), VARIABLE) == ["a"] * MAX_NESTING + ["y"]


def test_icu_tokens_come_from_the_icu_parser() -> None:
    r = extract("{n, plural, one {'#'{x}} other {# {x}}}", "icu")
    assert names(r, VARIABLE) == ["n", "x", "x"]
    assert not r.errors
    for gone in ("_icu_message", "_icu_argument", "_icu_word", "_icu_branches"):
        assert not hasattr(placeholders, gone)
    assert not hasattr(placeholders, "_PLURAL_TYPES")


@pytest.mark.parametrize(
    "text",
    [
        "{x, select, a {y}} {z}",
        "{a.b} {z}",
        "{t, time, it's} {z}",
        "{n, plural, one {x}",
    ],
)
def test_icu_message_with_errors_gives_no_tokens(text: str) -> None:
    r = extract(text, "icu")
    assert not [t for t in r.tokens if t.kind != MARKUP]
    assert not r.errors


@pytest.mark.parametrize("kind", ["spellout", "ordinal", "duration"])
def test_icu_spellout_ordinal_and_duration_are_variables(kind: str) -> None:
    r = extract("{n, %s} {m, %s, extra}" % (kind, kind), "icu")
    assert names(r, VARIABLE) == ["n", "m"]
    assert not r.errors


def test_icu_typed_argument_token_covers_its_head() -> None:
    text = "{count, plural, one {x} other {y}}"
    token = extract(text, "icu").tokens[0]
    assert (token.raw, token.start, token.end) == ("{count", 0, 6)


# --- digit names -------------------------------------------------------


@pytest.mark.parametrize("syntax", ["generic", "icu", "vue", "python-brace"])
@pytest.mark.parametrize(
    "name",
    ["\u00b2", "\u2460", "1234567890", "9" * 5000],
    ids=["superscript", "circled", "10-digits", "5000-digits"],
)
def test_a_name_that_is_not_a_short_ascii_number_is_a_variable(
    syntax: str, name: str
) -> None:
    r = extract("Area {" + name + "}", syntax)
    assert names(r, VARIABLE) == [name]
    assert not placeholder_kinds(r)


@pytest.mark.parametrize("syntax", ["generic", "icu", "vue", "python-brace"])
def test_a_nine_digit_name_is_a_positional_index(syntax: str) -> None:
    assert placeholder_kinds(extract("{123456789}", syntax)) == [(123456789, "")]


@pytest.mark.parametrize("syntax", ["printf", "generic"])
def test_printf_index_of_nine_digits_is_read(syntax: str) -> None:
    assert placeholder_kinds(extract("a %123456789$s", syntax)) == [(123456789, "s")]


@pytest.mark.parametrize("syntax", ["printf", "generic"])
@pytest.mark.parametrize(
    "digits", ["1234567890", "9" * 5000], ids=["10-digits", "5000-digits"]
)
def test_printf_index_with_too_many_digits_is_not_a_placeholder(
    syntax: str, digits: str
) -> None:
    for text in ("a %" + digits + "$s", "5%" + digits + "$s"):
        r = extract(text, syntax)
        assert not placeholder_kinds(r)
        assert not r.errors


# --- i18next -----------------------------------------------------------


def test_i18next_double_braces_are_variables_never_icu() -> None:
    r = extract("Hello {{name}}, {{count, number}} {{- raw}}", "i18next")
    assert names(r, VARIABLE) == ["name", "count", "raw"]
    assert not r.errors


def test_i18next_double_brace_is_not_parsed_as_icu() -> None:
    icu = extract("{{x}}", "icu")
    i18 = extract("{{x}}", "i18next")
    assert [t.raw for t in i18.tokens] == ["{{x}}"]
    assert not i18.errors
    assert "{{x}}" not in [t.raw for t in icu.tokens]


def test_i18next_single_braces_and_nesting_are_text() -> None:
    r = extract("a {b} $t(other.key)", "i18next")
    assert not r.tokens
    assert not r.errors


def test_i18next_component_tags_are_markup() -> None:
    r = extract("Click <0>here</0> or <1/>", "i18next")
    assert names(r, MARKUP) == ["0", "0", "1"]
    assert not r.errors


@pytest.mark.parametrize(
    "text",
    ["Hi {{name", "Hi {{name}", "Hi name}}", "Hi {{}}", "Hi {{  }}"],
)
def test_i18next_malformed_variables(text: str) -> None:
    assert errors(extract(text, "i18next")) == [("variable", "variable-malformed")]


# --- vue ---------------------------------------------------------------


def test_vue_named_and_list_interpolation() -> None:
    r = extract("Hi {name}, {0} and {1} {'@'}", "vue")
    assert names(r, VARIABLE) == ["name"]
    assert placeholder_kinds(r) == [(0, ""), (1, "")]
    assert not r.errors


@pytest.mark.parametrize("text", ["Hi {name", "Hi name}", "Hi {}", "a {b {c}"])
def test_vue_malformed_variables(text: str) -> None:
    assert ("variable", "variable-malformed") in errors(extract(text, "vue"))


# --- Rails -------------------------------------------------------------


def test_rails_variables() -> None:
    r = extract("Hi %{name}, %<count>d left, 100% done", "rails")
    assert names(r, VARIABLE) == ["name", "count"]
    assert not placeholder_kinds(r)
    assert not r.errors


@pytest.mark.parametrize("text", ["Hi %{name", "Hi %{}"])
def test_rails_malformed(text: str) -> None:
    assert errors(extract(text, "rails")) == [("variable", "variable-malformed")]


def test_rails_lone_closing_brace_is_text() -> None:
    assert not extract("a } b", "rails").errors


# --- printf ------------------------------------------------------------


def test_printf_unnumbered_and_numbered() -> None:
    r = extract("%s has %d items, %1$s %2$d %@ %5.2f %ld", "printf")
    assert placeholder_kinds(r) == [
        (None, "s"),
        (None, "d"),
        (1, "s"),
        (2, "d"),
        (None, "@"),
        (None, "f"),
        (None, "d"),
    ]
    assert not r.errors


def test_printf_named_variable() -> None:
    r = extract("Hi %(name)s and %(n)d", "printf")
    assert names(r, VARIABLE) == ["name", "n"]
    assert not r.errors


def test_percent_followed_by_space_is_not_a_token() -> None:
    for syntax in ("printf", "generic"):
        r = extract("100% sure, 50 % off, done 5 %", syntax)
        assert not r.tokens
        assert not r.errors


def test_double_percent_is_literal() -> None:
    r = extract("100%% of %s", "printf")
    assert placeholder_kinds(r) == [(None, "s")]
    r = extract("%%s", "printf")
    assert not r.tokens


@pytest.mark.parametrize("text", ["a %1$", "a %1$ b", "a %1$y", "a %0$s", "a %2y"])
def test_printf_malformed_placeholders(text: str) -> None:
    assert errors(extract(text, "printf")) == [("placeholder", "placeholder-malformed")]


@pytest.mark.parametrize("text", ["a %(name", "a %()s"])
def test_printf_malformed_variables(text: str) -> None:
    assert errors(extract(text, "printf")) == [("variable", "variable-malformed")]


# --- python-brace-format ----------------------------------------------


def test_python_brace_format() -> None:
    r = extract("Hi {name!r}, {0} {1:>5} {} {} {{literal}} {n:d}", "python-brace")
    assert names(r, VARIABLE) == ["name", "n"]
    assert placeholder_kinds(r) == [(0, ""), (1, ""), (None, ""), (None, "")]
    assert not r.errors


@pytest.mark.parametrize("text", ["a {name", "a name}", "a {x {y}"])
def test_python_brace_malformed(text: str) -> None:
    assert ("variable", "variable-malformed") in errors(extract(text, "python-brace"))


# --- generic -----------------------------------------------------------


def test_generic_set() -> None:
    r = extract("{{a}} {b} {0} %s %(c)s %{d} 100% x", "generic")
    assert names(r, VARIABLE) == ["a", "b", "c", "d"]
    assert placeholder_kinds(r) == [(0, ""), (None, "s")]
    assert not r.errors


@pytest.mark.parametrize(
    "text",
    [
        "20%off",
        "100%",
        "20% off",
        "3%s",
        "20%d",
        "20%s",
        "5%%",
        "5%2x",
        "5%%1$s",
        "%5%s",
        "3.5%o",
    ],
)
def test_generic_percent_after_digit_is_not_a_placeholder(text: str) -> None:
    r = extract(text, "generic")
    assert not r.tokens
    assert not r.errors


@pytest.mark.parametrize(
    "text, expected",
    [
        ("5%1$s", [(1, "s")]),
        ("50%1$d", [(1, "d")]),
        ("%1$s", [(1, "s")]),
        ("20%off, then %1$s and 5%2$d", [(1, "s"), (2, "d")]),
        ("%1$s5%2$s", [(1, "s"), (2, "s")]),
    ],
)
def test_generic_percent_after_digit_with_index_is_a_placeholder(
    text: str, expected: List[Tuple[object, str]]
) -> None:
    r = extract(text, "generic")
    assert placeholder_kinds(r) == expected
    assert not r.errors


def test_generic_has_no_malformed_printf() -> None:
    for text in ("5%1$", "a %1$y", "a %0$s", "a %2y", "/a%20b/c%20y"):
        r = extract(text, "generic")
        assert not errors(r)
        assert not placeholder_kinds(r) or text == "a %0$s"


def test_generic_percent_after_digit_keeps_named_variables() -> None:
    r = extract("5%(n)s 5%{n} 5%<n>s", "generic")
    assert names(r, VARIABLE) == ["n", "n", "n"]
    assert not r.errors


@pytest.mark.parametrize(
    "text, expected",
    [("20%o", [(None, "o")]), ("20%d", [(None, "d")]), ("5%1$s", [(1, "s")])],
)
def test_printf_percent_after_digit_is_a_placeholder(
    text: str, expected: List[Tuple[object, str]]
) -> None:
    assert placeholder_kinds(extract(text, "printf")) == expected


def test_generic_double_brace_mismatch() -> None:
    assert errors(extract("{{x}", "generic")) == [("variable", "variable-malformed")]


def test_generic_empty_name() -> None:
    assert errors(extract("a {} b", "generic")) == [("variable", "variable-malformed")]


# --- syntax choice -----------------------------------------------------


def test_po_flags_pick_the_syntax() -> None:
    assert po_syntax(("c-format",)) == "printf"
    assert po_syntax(("fuzzy", "python-format")) == "printf"
    assert po_syntax(("python-brace-format",)) == "python-brace"
    assert po_syntax(("c-format", "python-brace-format")) == "generic"
    assert po_syntax(("no-c-format",)) == "generic"
    assert po_syntax(()) == "generic"


def test_framework_syntax() -> None:
    assert syntax_for_framework("i18next") == "i18next"
    assert syntax_for_framework("vue-i18n") == "vue"
    assert syntax_for_framework("rails-i18n") == "rails"
    assert syntax_for_framework("android-resources") == "java"
    assert syntax_for_framework("react-intl") == "icu"
    assert syntax_for_framework("django-gettext") == "generic"
    assert syntax_for_framework(None) == "generic"


def test_a_percent_escape_in_a_url_is_an_error_only_in_printf() -> None:
    text = "https://x.test/a%20b/c%20y"
    assert not extract(text, "generic").errors
    assert (
        errors(extract(text, "printf"))
        == [("placeholder", "placeholder-malformed")] * 2
    )


# --- java (Android) ------------------------------------------------------


def test_java_conversions_are_placeholders() -> None:
    r = extract("%1$b %1$S %1$tY %2$h %b %s %3$d %.2f %,d", "java")
    assert [(t.index, t.conversion) for t in r.tokens] == [
        (1, "b"),
        (1, "S"),
        (1, "tY"),
        (2, "h"),
        (None, "b"),
        (None, "s"),
        (3, "d"),
        (None, "f"),
        (None, "d"),
    ]
    assert not r.errors


def test_java_percent_n_and_double_percent_are_text() -> None:
    r = extract("line%n100%% done 50% off %n", "java")
    assert not r.tokens and not r.errors


@pytest.mark.parametrize("text", ["a %1$q", "a %1$", "a %0$s", "a %2y"])
def test_java_malformed_placeholders(text: str) -> None:
    assert errors(extract(text, "java")) == [("placeholder", "placeholder-malformed")]


def test_java_does_not_read_c_only_conversions() -> None:
    assert not extract("%@ %i %p", "java").errors
    assert not extract("%@ %i %p", "java").tokens


def test_unknown_syntax_is_refused() -> None:
    with pytest.raises(ValueError):
        extract("x", "nope")


# --- markup ------------------------------------------------------------


def markup(result: Tokens) -> List[Tuple[str, Tuple[str, ...], bool, bool]]:
    return [
        (t.name, t.attrs, t.closing, t.self_closing)
        for t in result.tokens
        if t.kind == MARKUP
    ]


def test_markup_tags_and_attribute_names() -> None:
    r = extract(
        '<b>x</b> <a href="u" title=\'t\'>y</a><br/><br> <img src="a">', "generic"
    )
    assert markup(r) == [
        ("b", (), False, False),
        ("b", (), True, False),
        ("a", ("href", "title"), False, False),
        ("a", (), True, False),
        ("br", (), False, True),
        ("br", (), False, False),
        ("img", ("src",), False, False),
    ]
    assert not r.errors


def test_markup_attributes_are_sorted_and_values_ignored() -> None:
    r = extract('<a title="x" href="y">z</a>', "generic")
    tok = next(t for t in r.tokens if t.kind == MARKUP)
    assert tok.attrs == ("href", "title")


def test_markup_inline_xml_elements() -> None:
    r = extract('Total <xliff:g id="n" example="5">%d</xliff:g> <x id="1"/>', "printf")
    assert names(r, MARKUP) == ["xliff:g", "xliff:g", "x"]
    assert placeholder_kinds(r) == [(None, "d")]
    assert not r.errors


def test_markup_boolean_attribute_is_fine() -> None:
    assert not extract("<input disabled>", "generic").errors


def test_markup_less_than_is_text() -> None:
    r = extract("a < b, 3<4, x <- y, a <b", "generic")
    assert not r.tokens
    assert not r.errors


def test_markup_unbalanced_open_and_close() -> None:
    assert errors(extract("<b>bold", "generic")) == [("html_xml", "markup-malformed")]
    assert errors(extract("bold</b>", "generic")) == [("html_xml", "markup-malformed")]


def test_markup_wrong_order() -> None:
    r = extract("<b><i>x</b></i>", "generic")
    assert errors(r)
    assert all(e == ("html_xml", "markup-malformed") for e in errors(r))
    assert "order" in r.errors[0].detail


def test_markup_unquoted_duplicate_and_nameless_attributes() -> None:
    assert errors(extract("<a href=x>y</a>", "generic")) == [
        ("html_xml", "markup-malformed")
    ]
    assert errors(extract('<a href="x" href="y">z</a>', "generic")) == [
        ("html_xml", "markup-malformed")
    ]
    assert errors(extract('<a ="x">z</a>', "generic")) == [
        ("html_xml", "markup-malformed")
    ]


def test_markup_attribute_quoted_with_escaped_quotes() -> None:
    # JSON text as Transifex stores it keeps the backslash before each quote
    r = extract("<a href=\\\"/x\\\" title=\\'y z\\'>go</a>", "generic")
    assert errors(r) == []
    assert r.tokens[0].attrs == ("href", "title")


def test_markup_slash_escaped_as_in_json_text() -> None:
    # JSON text as PHP's json_encode writes it escapes every `/`
    r = extract('<b>x<\\/b> <a href=\\"y\\">z<\\/a><br\\/>', "generic")
    assert markup(r) == [
        ("b", (), False, False),
        ("b", (), True, False),
        ("a", ("href",), False, False),
        ("a", (), True, False),
        ("br", (), False, True),
    ]
    assert errors(r) == []
    assert errors(extract("x<\\/b>", "generic")) == [("html_xml", "markup-malformed")]


def test_markup_token_positions() -> None:
    text = "a <b>x</b>"
    r = extract(text, "generic")
    first = r.tokens[0]
    assert text[first.start : first.end] == "<b>" == first.raw


def test_markup_inside_icu_branches_is_balanced_per_text() -> None:
    r = extract("{n, plural, one {<b>one</b>} other {<b>many</b>}}", "icu")
    assert not r.errors


def test_tokens_are_in_text_order() -> None:
    r = extract("%s <b>{x}</b>", "generic")
    assert [t.start for t in r.tokens] == sorted(t.start for t in r.tokens)


def test_token_type_is_exported() -> None:
    assert Token("variable", "x", "{x}", 0, 3).index is None


def test_unclosed_non_html_words_are_text_outside_icu() -> None:
    for text in (
        "Press <Enter> to continue",
        "Usage: app <command> [options]",
        "Write to <support@example.com>",
        "<b>Press <Enter></b>",
    ):
        for syntax in ("generic", "i18next", "rails"):
            r = extract(text, syntax)
            assert not [
                e
                for e in r.errors
                if "Enter" in e.detail or "command" in e.detail or "support" in e.detail
            ], text
    r = extract("Press <Enter> to continue", "generic")
    assert not r.tokens and not r.errors
    assert not extract("<b>Press <Enter></b>", "generic").errors


def test_unclosed_non_html_words_are_errors_inside_icu() -> None:
    assert errors(extract("Press <Enter> to continue", "icu")) == [
        ("html_xml", "markup-malformed")
    ]


def test_tag_names_compare_case_insensitively_outside_icu() -> None:
    assert not extract("<b>bold</B>", "generic").errors
    assert not extract("<B>bold</b>", "i18next").errors
    assert errors(extract("<b>bold</B>", "icu"))


def test_numbered_and_html_tags_that_never_close_are_errors_everywhere() -> None:
    for syntax in ("generic", "icu", "i18next", "printf", "java"):
        assert errors(extract("<0>x", syntax)) == [("html_xml", "markup-malformed")]
        assert errors(extract("<b>x", syntax)) == [("html_xml", "markup-malformed")]


def test_markup_scan_is_linear() -> None:
    cases = [
        ("%s<b>" * 8000, "generic"),
        ("<b>" * 10000 + "</i>" * 10000, "generic"),
        ("<b>" * 5000 + "<i></i>" * 5000, "generic"),
        ("<Enter>" * 10000, "generic"),
    ]
    for text, syntax in cases:
        start = time.perf_counter()
        extract(text, syntax)
        assert time.perf_counter() - start < 5, text[:12]


def test_one_error_helper_and_a_rule_per_type() -> None:
    assert hasattr(placeholders, "_bad")
    assert not hasattr(placeholders, "_error")
    r = extract("{{x} <b>", "generic")
    assert {e.type: e.rule for e in r.errors} == {
        "variable": "variable-malformed",
        "html_xml": "markup-malformed",
    }


def test_a_tag_open_with_a_long_word_is_linear() -> None:
    size = 30000
    for text in ("<" + "a" * size, "x <" + "a" * size + " b", "<" + "1" * size):
        start = time.perf_counter()
        extract(text, "generic")
        assert time.perf_counter() - start < 5, text[:8]


def test_only_ascii_digits_make_a_numbered_tag() -> None:
    assert not extract("<٣>x", "generic").errors  # an Arabic-Indic digit
    assert not extract("<12345678901>x", "generic").errors
    assert errors(extract("<0>x", "generic")) == [("html_xml", "markup-malformed")]


# --- XLIFF inline elements and the cache --------------------------------------


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ('Hi <x id="INTERPOLATION" equiv-text="{{ name }}"/>!', "Hi !"),
        ('Hi <ph id="0" equiv="INTERPOLATION" disp="{{ name }}"/>!', "Hi !"),
        ('Hi <ph id="1">{{ name }}</ph>!', "Hi !"),
        ('<bpt id="1">{</bpt>bold<ept id="1">}</ept>', "bold"),
        ('<g id="1" ctype="x-{b}">bold {name}</g>', "bold {name}"),
        (
            '<mrk mtype="x">{n, plural, one {#} other {#}}</mrk>',
            "{n, plural, one {#} other {#}}",
        ),
        ("<b>{x}</b> <xy/> <exa/>", "<b>{x}</b> <xy/> <exa/>"),
    ],
)
def test_xliff_inline_elements_are_blanked_for_the_icu_parse(
    text: str, kept: str
) -> None:
    masked = placeholders.mask_xliff_inline(text)
    assert len(masked) == len(text)
    assert " ".join(masked.split()) == kept
    assert icu_parser.parse(masked).errors == []


def test_extract_takes_the_icu_parse_it_is_given() -> None:
    text = 'Hi {name} <x id="INTERPOLATION" equiv-text="{{ n }}"/>'
    # the braces in the attribute break the parse, and with it the arguments
    assert names(extract(text, "icu"), VARIABLE) == []
    message = icu_parser.parse(placeholders.mask_xliff_inline(text))
    given = extract(text, "icu", message)
    assert names(given, VARIABLE) == ["name"]
    assert names(given, MARKUP) == ["x"]
    assert given.errors == []


def test_a_cache_parses_and_tokenizes_each_text_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parsed: List[str] = []
    real = icu_parser.parse

    def parse(text: str) -> icu_parser.Message:
        parsed.append(text)
        return real(text)

    monkeypatch.setattr(icu_parser, "parse", parse)
    cache = placeholders.Cache()
    long_text = "{n, plural, one {# x} other {# xs}} " * 200
    for _ in range(3):
        for text in ("Hi {name}", long_text):
            assert cache.message(text) is cache.message(text)
            assert cache.tokens(text, "icu") is cache.tokens(text, "icu")
            assert cache.tokens(text, "generic") is cache.tokens(text, "generic")
    assert parsed == ["Hi {name}", long_text]


def test_an_xliff_cache_reads_icu_without_the_inline_elements() -> None:
    text = 'Hi {name} <x id="INTERPOLATION" equiv-text="{{ n }}"/>'
    assert placeholders.Cache().message(text).errors
    cache = placeholders.Cache(xliff=True)
    assert cache.message(text).errors == []
    tokens = cache.tokens(text, "icu")
    assert names(tokens, VARIABLE) == ["name"]
    assert names(tokens, MARKUP) == ["x"]
