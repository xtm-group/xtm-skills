"""Tests for the plural checks."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

import android_parser
import icu_parser
import json_parser
import plural_check
import po_parser
import pytest
import yaml_parser
from locale_entries import Entry, Finding
from plural_check import check


def icu_file(value: str, key: str = "k") -> List[Entry]:
    text = '{\n  "%s": "%s"\n}\n' % (key, value)
    return json_parser.parse_text(text, json_parser.KEYVALUE, strict=False)


def check_icu(value: str, language: Optional[str] = "en") -> List[Finding]:
    return check(icu_file(value), "en.json", language, icu=True)


def rules(findings: List[Finding]) -> List[Tuple[str, List[str]]]:
    return [(f.rule, f.rules) for f in findings]


# ICU


def test_icu_valid_english_plural_has_no_finding() -> None:
    assert check_icu("{n, plural, one {# item} other {# items}}") == []


def test_icu_french_without_many_is_missing() -> None:
    found = check_icu("{n, plural, one {# a} other {# b}}", "fr")
    assert rules(found) == [("plural-category-missing", ["plural-category-missing"])]
    assert "'many'" in found[0].detail
    assert found[0].type == "plural"
    assert found[0].key == "k"
    assert found[0].file == "en.json"
    assert found[0].line == 2


def test_icu_english_with_few_is_extra() -> None:
    found = check_icu("{n, plural, one {a} few {b} other {c}}", "en")
    assert rules(found) == [("plural-category-extra", ["plural-category-extra"])]
    assert "'few'" in found[0].detail


def test_icu_catalan_with_many_is_extra() -> None:
    found = check_icu("{n, plural, one {a} many {b} other {c}}", "ca")
    assert rules(found) == [("plural-category-extra", ["plural-category-extra"])]


def test_icu_russian_and_arabic_full_sets_pass() -> None:
    ru = "{n, plural, one {a} few {b} many {c} other {d}}"
    ar = "{n, plural, zero {a} one {b} two {c} few {d} many {e} other {f}}"
    assert check_icu(ru, "ru") == []
    assert check_icu(ar, "ar") == []


def test_icu_other_missing_for_english_is_rule_two() -> None:
    found = check_icu("{n, plural, one {a} few {b}}", "en")
    assert rules(found) == [
        ("plural-other-missing", ["plural-other-missing", "plural-category-extra"])
    ]


def test_icu_othr_gives_one_finding_with_rules_one_and_two() -> None:
    found = check_icu("{n, plural, one {a} othr {b}}", "en")
    assert rules(found) == [
        ("plural-category-unknown", ["plural-category-unknown", "plural-other-missing"])
    ]
    assert "'othr' is not a plural category" in found[0].detail
    assert "'other' is missing" in found[0].detail


def test_icu_rule_four_does_not_repeat_a_name_rule_one_flags() -> None:
    found = check_icu("{n, plural, one {a} fiew {b} few {c} other {d}}", "en")
    assert len(found) == 1
    assert found[0].rules == ["plural-category-unknown", "plural-category-extra"]
    assert found[0].detail.count("'fiew'") == 1


def test_icu_explicit_values_are_allowed() -> None:
    assert check_icu("{n, plural, =0 {none} one {a} other {b}}", "en") == []


def test_icu_plural_with_explicit_value_gets_rules_one_and_two_only() -> None:
    value = "{n, plural, =1 {a} other {b}}"
    assert check_icu(value, "fr") == []
    found = check_icu("{n, plural, =1 {a} few {b}}", "fr")
    assert rules(found) == [("plural-other-missing", ["plural-other-missing"])]


def test_icu_nested_plural_gets_rules_one_and_two_only() -> None:
    value = "You have {n, plural, one {# new} other {# new}} in {place}"
    assert check_icu(value, "fr") == []
    bad = "Total {n, plural, one {a} othr {b}}"
    assert rules(check_icu(bad, "fr")) == [
        ("plural-category-unknown", ["plural-category-unknown", "plural-other-missing"])
    ]


def test_icu_plural_inside_a_branch_is_nested() -> None:
    value = "{g, select, f {{n, plural, one {a} other {b}}} other {c}}"
    assert check_icu(value, "fr") == []


def test_icu_whole_value_with_outer_plural_checks_the_outer_only_for_the_set() -> None:
    value = "{n, plural, one {{m, plural, one {a} other {b}}} other {c}}"
    found = check_icu(value, "fr")
    assert rules(found) == [("plural-category-missing", ["plural-category-missing"])]


def test_icu_selectordinal_gets_rules_one_and_two_only() -> None:
    ok = "{n, selectordinal, one {#st} two {#nd} few {#rd} other {#th}}"
    assert check_icu(ok, "en") == []
    found = check_icu("{n, selectordinal, one {#st} othr {#th}}", "en")
    assert rules(found) == [
        ("plural-category-unknown", ["plural-category-unknown", "plural-other-missing"])
    ]
    assert rules(check_icu("{n, selectordinal, one {a}}", "en")) == [
        ("plural-other-missing", ["plural-other-missing"])
    ]


def test_icu_value_with_syntax_error_is_not_checked_here() -> None:
    assert check_icu("{n, plural, one {a} othr {b}", "en") == []


def test_icu_off_skips_icu_values() -> None:
    parsed = icu_file("{n, plural, one {a} othr {b}}")
    assert check(parsed, "en.json", "en") == []


def test_icu_finding_points_at_the_entry_line_and_has_no_column() -> None:
    text = '{\n  "k": "first\\n{n, plural, one {a} othr {b}}"\n}\n'
    parsed = json_parser.parse_text(text, json_parser.KEYVALUE)
    found = check(parsed, "en.json", "en", icu=True)
    assert len(found) == 1
    assert (found[0].line, found[0].col) == (2, None)


# Language lookup


def test_language_falls_back_from_region_and_script() -> None:
    value = "{n, plural, one {a} other {b}}"
    assert rules(check_icu(value, "fr_CA")) == [
        ("plural-category-missing", ["plural-category-missing"])
    ]
    assert rules(check_icu(value, "pt-BR")) == [
        ("plural-category-missing", ["plural-category-missing"])
    ]
    assert rules(check_icu(value, "pt_BR")) == rules(check_icu(value, "pt-BR"))
    assert check_icu("{n, plural, one {a} many {b} other {c}}", "fr_CA") == []


def test_unknown_language_checks_names_and_other_only() -> None:
    assert check_icu("{n, plural, one {a} few {b} many {c} other {d}}", "xx") == []
    assert check_icu("{n, plural, one {a} other {b}}", None) == []
    found = check_icu("{n, plural, one {a} othr {b}}", "xx")
    assert found[0].rule == "plural-category-unknown"


# i18next


def i18next_file(pairs: List[Tuple[str, str]]) -> List[Entry]:
    body = ",\n".join('  "%s": "%s"' % pair for pair in pairs)
    return json_parser.parse_text("{\n%s\n}\n" % body, json_parser.KEYVALUE)


def test_i18next_group_with_the_full_set_passes() -> None:
    parsed = i18next_file(
        [("item_one", "a"), ("item_many", "b"), ("item_other", "c"), ("plain", "d")]
    )
    assert check(parsed, "fr.json", "fr", i18next=True) == []


def test_i18next_group_missing_a_category() -> None:
    parsed = i18next_file([("item_one", "a"), ("item_other", "c")])
    found = check(parsed, "fr.json", "fr", i18next=True)
    assert rules(found) == [("plural-category-missing", ["plural-category-missing"])]
    assert found[0].key == "item"
    assert found[0].line == 2


def test_i18next_group_extra_and_other_missing() -> None:
    source = i18next_file([("item_one", "a"), ("item_other", "b")])
    parsed = i18next_file([("item_one", "a"), ("item_few", "b")])
    found = check(parsed, "en.json", "en", i18next=True, source=source)
    assert rules(found) == [
        ("plural-other-missing", ["plural-other-missing", "plural-category-extra"])
    ]


def test_i18next_unknown_suffix_is_not_a_plural_name() -> None:
    parsed = i18next_file([("item_one", "a"), ("item_other", "b"), ("item_othr", "c")])
    assert check(parsed, "en.json", "en", i18next=True) == []


def test_i18next_nested_key_groups_by_full_base() -> None:
    text = '{"cart": {"item_one": "a", "item_other": "b"}}'
    parsed = json_parser.parse_text(text, json_parser.KEYVALUE)
    found = check(parsed, "fr.json", "fr", i18next=True)
    assert [f.key for f in found] == ["cart.item"]


def test_i18next_ordinals_get_rules_one_and_two_only() -> None:
    parsed = i18next_file(
        [("pos_ordinal_one", "a"), ("pos_ordinal_few", "b"), ("pos_ordinal_other", "c")]
    )
    assert check(parsed, "fr.json", "fr", i18next=True) == []
    source = i18next_file([("pos_ordinal_one", "a"), ("pos_ordinal_other", "c")])
    missing = i18next_file([("pos_ordinal_one", "a")])
    found = check(missing, "en.json", "en", i18next=True, source=source)
    assert rules(found) == [("plural-other-missing", ["plural-other-missing"])]
    assert found[0].key == "pos_ordinal"


def test_i18next_v3_forms_are_not_plurals() -> None:
    parsed = i18next_file([("item", "a"), ("item_plural", "b"), ("old_0", "c")])
    assert check(parsed, "en.json", "en", i18next=True) == []


def test_i18next_off_skips_suffix_groups() -> None:
    parsed = i18next_file([("item_one", "a")])
    assert check(parsed, "en.json", "en") == []


def test_i18next_suffixes_without_other_are_not_a_plural() -> None:
    parsed = i18next_file([("step_one", "a"), ("step_two", "b")])
    assert check(parsed, "en.json", "en", i18next=True) == []


def test_i18next_lone_one_is_not_a_plural() -> None:
    parsed = i18next_file([("item_one", "a")])
    assert check(parsed, "en.json", "en", i18next=True) == []


def test_i18next_ordinal_without_other_is_not_a_plural() -> None:
    parsed = i18next_file([("pos_ordinal_one", "a"), ("pos_ordinal_few", "b")])
    assert check(parsed, "en.json", "en", i18next=True) == []


def test_i18next_source_group_is_checked_per_the_language() -> None:
    source = i18next_file([("item_one", "a"), ("item_other", "b")])
    ok = i18next_file([("item_one", "a"), ("item_many", "b"), ("item_other", "c")])
    assert check(ok, "fr.json", "fr", i18next=True, source=source) == []
    short = i18next_file([("item_one", "a"), ("item_other", "c")])
    found = check(short, "fr.json", "fr", i18next=True, source=source)
    assert rules(found) == [("plural-category-missing", ["plural-category-missing"])]


def test_i18next_translation_missing_other_of_a_source_group_is_reported() -> None:
    source = i18next_file([("item_one", "a"), ("item_other", "b")])
    parsed = i18next_file([("item_one", "a")])
    found = check(parsed, "en.json", "en", i18next=True, source=source)
    assert rules(found) == [("plural-other-missing", ["plural-other-missing"])]
    assert found[0].key == "item"


def test_i18next_translation_base_absent_from_source_is_not_checked() -> None:
    source = i18next_file([("item_one", "a"), ("item_other", "b")])
    parsed = i18next_file([("other_one", "a"), ("other_few", "b")])
    assert check(parsed, "en.json", "en", i18next=True, source=source) == []


def test_i18next_source_decides_even_when_translation_has_other() -> None:
    source = i18next_file([("step_one", "a"), ("step_two", "b")])
    parsed = i18next_file([("step_one", "a"), ("step_few", "b")])
    assert check(parsed, "en.json", "en", i18next=True, source=source) == []


def test_i18next_ordinal_groups_follow_the_source() -> None:
    source = i18next_file([("pos_ordinal_one", "a"), ("pos_ordinal_other", "b")])
    absent = i18next_file([("rank_ordinal_one", "a")])
    assert check(absent, "en.json", "en", i18next=True, source=source) == []
    plain = i18next_file([("pos_one", "a")])
    assert check(plain, "en.json", "en", i18next=True, source=source) == []


def test_i18next_group_needs_a_member_in_the_translation() -> None:
    source = i18next_file([("item_one", "a"), ("item_other", "b")])
    parsed = i18next_file([("plain", "a")])
    assert check(parsed, "en.json", "en", i18next=True, source=source) == []


def test_source_is_ignored_without_i18next() -> None:
    source = i18next_file([("item_one", "a"), ("item_other", "b")])
    parsed = i18next_file([("item_one", "a")])
    assert check(parsed, "en.json", "en", source=source) == []
    found = check_icu("{n, plural, one {a}}")
    assert [f.rule for f in found] == ["plural-other-missing"]
    icu = icu_file("{n, plural, one {a}}")
    got = check(icu, "en.json", "en", icu=True, source=source)
    assert [f.rule for f in got] == ["plural-other-missing"]


def test_no_copy_of_the_suffix_helpers_or_of_where() -> None:
    for gone in ("_suffix_members", "_with_other", "_where", "_ORDINAL_KEY"):
        assert not hasattr(plural_check, gone)


def test_many_groups_are_checked() -> None:
    pairs = [(f"k{i}_{name}", "x") for i in range(500) for name in ("one", "other")]
    source = i18next_file(pairs)
    found = check(i18next_file(pairs), "fr.json", "fr", i18next=True, source=source)
    assert len(found) == 500


def test_gender_suffixes_are_not_a_plural_but_one_other_is() -> None:
    gender = i18next_file([("gender_male", "a"), ("gender_other", "b")])
    assert check(gender, "fr.json", "fr", i18next=True) == []
    item = i18next_file([("item_one", "a"), ("item_other", "b")])
    assert [f.key for f in check(item, "fr.json", "fr", i18next=True)] == ["item"]


def test_a_lone_other_is_a_plural_only_for_a_language_with_only_other() -> None:
    lone = i18next_file([("item_other", "a")])
    assert check(lone, "en.json", "en", i18next=True) == []
    source = i18next_file([("item_other", "a")])
    translation = i18next_file([("item_one", "b")])
    found = check(
        translation, "ja.json", "ja", i18next=True, source=source, source_language="ja"
    )
    assert rules(found) == [
        ("plural-other-missing", ["plural-other-missing", "plural-category-extra"])
    ]


def test_the_source_language_decides_which_keys_are_a_plural() -> None:
    source = i18next_file([("item_one", "a"), ("item_other", "b")])
    translation = i18next_file([("item_other", "c")])
    found = check(
        translation, "fr.json", "fr", i18next=True, source=source, source_language="en"
    )
    assert rules(found) == [("plural-category-missing", ["plural-category-missing"])]
    assert "'one' and 'many' are missing" in found[0].detail
    assert found[0].key == "item"


def test_without_a_source_language_the_files_language_decides() -> None:
    source = i18next_file([("gender_male", "a"), ("gender_other", "b")])
    translation = i18next_file([("gender_male", "c")])
    assert check(translation, "fr.json", "fr", i18next=True, source=source) == []


# PO

PO_HEADER = (
    'msgid ""\nmsgstr ""\n"Language: fr\\n"\n'
    '"Content-Type: text/plain; charset=UTF-8\\n"\n%s\n'
)
PO_ENTRY = 'msgid "a"\nmsgid_plural "as"\nmsgstr[0] "x"\nmsgstr[1] "y"\n%s\n'


def po_check(
    header_lines: str, forms: str = "", file: str = "fr.po", language: str = "fr"
) -> List[Finding]:
    text = PO_HEADER % header_lines + PO_ENTRY % forms
    entries, header = po_parser.parse_catalog(text)
    return check(
        entries,
        file,
        language,
        fmt="PO",
        nplurals=po_parser.header_nplurals(header),
    )


def test_po_count_differs_from_nplurals() -> None:
    found = po_check('"Plural-Forms: nplurals=3; plural=n;\\n"')
    assert rules(found) == [("po-plural-count", ["po-plural-count"])]
    assert "3" in found[0].detail and "2" in found[0].detail
    assert found[0].line == 6


def test_po_count_matches_nplurals() -> None:
    assert (
        po_check('"Plural-Forms: nplurals=2; plural=n != 1;\\n"', "", "en.po", "en")
        == []
    )


def test_po_extra_forms_are_flagged() -> None:
    found = po_check(
        '"Plural-Forms: nplurals=2; plural=n != 1;\\n"', 'msgstr[2] "z"', "en.po", "en"
    )
    assert rules(found) == [("po-plural-count", ["po-plural-count"])]


def test_po_without_header_plural_forms_has_no_count_check() -> None:
    assert po_check("") == []


def test_pot_has_no_count_check() -> None:
    assert (
        po_check('"Plural-Forms: nplurals=3; plural=n;\\n"', "", "messages.pot") == []
    )


def test_po_does_not_get_category_rules() -> None:
    assert po_check('"Plural-Forms: nplurals=2; plural=n != 1;\\n"') == []


def test_po_untranslated_plural_is_skipped() -> None:
    text = (
        PO_HEADER % '"Plural-Forms: nplurals=3; plural=n;\\n"'
        + 'msgid "a"\nmsgid_plural "as"\nmsgstr[0] ""\nmsgstr[1] ""\n'
    )
    entries, header = po_parser.parse_catalog(text)
    nplurals = po_parser.header_nplurals(header)
    assert check(entries, "fr.po", "fr", fmt="PO", nplurals=nplurals) == []


def test_a_fuzzy_po_plural_is_skipped() -> None:
    text = (
        PO_HEADER % '"Plural-Forms: nplurals=3; plural=n;\\n"'
        + "#, fuzzy\n"
        + 'msgid "a"\nmsgid_plural "as"\nmsgstr[0] "x"\nmsgstr[1] "y"\n'
    )
    entries, header = po_parser.parse_catalog(text)
    nplurals = po_parser.header_nplurals(header)
    assert check(entries, "fr.po", "fr", fmt="PO", nplurals=nplurals) == []


# Android and YAML


def android(quantities: List[str]) -> List[Entry]:
    items = "".join('<item quantity="%s">x</item>' % q for q in quantities)
    text = '<resources><plurals name="n">%s</plurals></resources>' % items
    return android_parser.parse_text(text)


def test_android_quantities() -> None:
    assert check(android(["one", "many", "other"]), "strings.xml", "fr") == []
    found = check(android(["one", "other"]), "strings.xml", "fr")
    assert rules(found) == [("plural-category-missing", ["plural-category-missing"])]
    assert found[0].key == "n"


def test_android_unknown_and_extra_quantities() -> None:
    found = check(android(["one", "few", "othr"]), "strings.xml", "en")
    assert rules(found) == [
        (
            "plural-category-unknown",
            [
                "plural-category-unknown",
                "plural-other-missing",
                "plural-category-extra",
            ],
        )
    ]


def yaml_plural(forms: List[str]) -> List[Entry]:
    body = "".join("    %s: x\n" % form for form in forms)
    return yaml_parser.parse_text("en:\n  item:\n%s" % body, yaml_parser.RAILS)


def test_yaml_plural_mapping() -> None:
    assert check(yaml_plural(["one", "other"]), "en.yml", "en") == []
    found = check(yaml_plural(["one", "few", "other"]), "en.yml", "en")
    assert rules(found) == [("plural-category-extra", ["plural-category-extra"])]
    assert found[0].key == "item"


def test_yaml_unknown_name_is_one_finding() -> None:
    found = check(yaml_plural(["one", "few", "othr"]), "en.yml", "en")
    assert len(found) == 1
    assert found[0].rules[:2] == ["plural-category-unknown", "plural-other-missing"]


def test_group_finding_points_at_the_entry_line() -> None:
    parsed = android(["one", "few", "other"])
    found = check(parsed, "strings.xml", "en")
    assert found[0].line == parsed[0].line


def test_yaml_plurals_come_only_from_rails_files() -> None:
    text = "item:\n  one: x\n  few: y\n  other: z\n"
    generic = yaml_parser.parse_text(text, yaml_parser.GENERIC)
    assert check(generic, "en.yml", "en") == []


def test_icu_in_a_multiline_value_points_at_the_entry_line() -> None:
    text = "en:\n  k: |\n    first\n    {n, plural, one {a} othr {b}}\n"
    parsed = yaml_parser.parse_text(text, yaml_parser.RAILS)
    found = check(parsed, "en.yml", "en", icu=True)
    assert [f.line for f in found] == [parsed[0].line]


def test_the_icu_parse_can_be_shared() -> None:
    seen: List[str] = []

    def parse(text: str) -> icu_parser.Message:
        seen.append(text)
        return icu_parser.parse(text)

    value = "{n, plural, one {# a} othr {# b}}"
    found = check(icu_file(value), "en.json", "en", icu=True, parse=parse)
    assert seen == [value]
    assert [f.rule for f in found] == ["plural-category-unknown"]


# a JSON plural with text around it


def check_json(value: str, fmt: str = json_parser.KEYVALUE) -> List[Finding]:
    text = json.dumps({"k": value}, ensure_ascii=False)
    entries = json_parser.parse_catalog(text, fmt)[0]
    return check(entries, "en.json", "en", icu=True, fmt=fmt)


@pytest.mark.parametrize(
    ("value", "says"),
    [
        ("Translate {n, plural, one {# file} other {# files}}", "as plain text"),
        # an escaped newline before the plural is text to Transifex
        ("\n{n, plural, one {# file} other {# files}}", "as plain text"),
        ("{n, plural, one {# file is} other {# files are}} ready", "untranslated"),
    ],
)
def test_a_json_plural_with_text_around_it_is_not_whole(value: str, says: str) -> None:
    [found] = check_json(value)
    assert found.rules == ["plural-not-whole"]
    assert says in found.detail


@pytest.mark.parametrize(
    "value",
    [
        # an escaped newline after the plural is no text
        "{n, plural, one {# file} other {# files}}\n",
        # outside ARB, an `=0`, `=1` or `=2` keeps the value plain text in any case
        "{n, plural, =0 {none} other {# files}} · {size}",
    ],
)
def test_a_json_plural_transifex_reads_as_it_is_has_no_finding(value: str) -> None:
    assert check_json(value) == []


def test_a_json_plural_with_another_explicit_branch_and_text_after_is_refused() -> None:
    # `=3` keeps no value plain text: Transifex refuses it, as the push does
    [found] = check_json("{n, plural, =3 {three} other {# x}} · {size}")
    assert found.rule == "plural-not-whole"
    assert "refuses the file" in found.detail


def test_a_whole_json_plural_transifex_refuses_names_what_it_cant_read() -> None:
    [found] = check_json("{n, plural, offset:1 one {# file} other {# files}}")
    assert found.rule == "plural-not-whole"
    assert "can't read 'offset:1'" in found.detail


def test_a_json_plural_transifex_refuses_says_so() -> None:
    [found] = check_json("{n, plural, one {# file} other {# files}} · {size}")
    assert found.rule == "plural-not-whole"
    assert "refuses the file" in found.detail


def test_a_value_with_two_plurals_gets_one_finding() -> None:
    plurals = (
        "{a, plural, one {# x} other {# y}} and {b, plural, one {# x} other {# y}}"
    )
    assert [f.rule for f in check_json(plurals)] == ["plural-not-whole"]


@pytest.mark.parametrize(
    ("value", "fmt"),
    [
        ("{n, plural, one {# file} other {# files}}", json_parser.KEYVALUE),
        (" {n, plural, one {# file} other {# files}} ", json_parser.STRUCTURED),
        ("Rank {n, selectordinal, one {#st} other {#th}}", json_parser.KEYVALUE),
        # outside ARB, `=N` keeps it plain text, whole or not
        ("Got {n, plural, =0 {none} other {# files}}", json_parser.KEYVALUE),
        (
            "{g, select, a {{n, plural, one {x} other {y}}} other {z}}",
            json_parser.KEYVALUE,
        ),
    ],
)
def test_a_json_value_moving_text_would_not_change_is_not_flagged(
    value: str, fmt: str
) -> None:
    assert check_json(value, fmt) == []


def test_arb_flags_a_plural_with_an_exact_branch() -> None:
    found = check_json("Got {n, plural, =0 {none} other {# files}}", json_parser.ARB)
    assert [f.rule for f in found] == ["plural-not-whole"]


def test_a_plural_with_text_around_it_outside_json_is_not_flagged() -> None:
    assert check_icu("Translate {n, plural, one {# file} other {# files}}") == []


def test_a_whole_json_plural_with_a_branch_transifex_has_no_rule_for_is_refused() -> (
    None
):
    [found] = check_json("{n, plural, =3 {three} one {# file} other {# files}}")
    assert found.rule == "plural-not-whole"
    assert "can't read '=3'" in found.detail


def test_a_mistyped_category_is_one_finding_not_also_not_whole() -> None:
    [found] = check_json("{n, plural, one {# file} othr {# files}}")
    assert found.rules == ["plural-category-unknown", "plural-other-missing"]


def test_a_value_a_later_plural_makes_plain_text_has_no_finding() -> None:
    # the `=0` in the second plural makes Transifex read the value as plain text
    value = "{n, plural, one {a} other {b}} {m, plural, =0 {z} other {y}}"
    assert check_json(value) == []


def test_the_cant_read_detail_comes_first() -> None:
    # locale-check.md's row 2 reads it, and a long detail is cut at its end
    value = "{n, plural, =5 {fünf} one {# x} othr {# y} manyy {# z}}"
    entries = json_parser.parse_catalog(json.dumps({"a": value}), json_parser.KEYVALUE)[
        0
    ]
    [found] = check(entries, "de.json", "de", icu=True, fmt=json_parser.KEYVALUE)
    assert found.detail.startswith("Transifex refuses the file: it can't read '=5'")


def test_the_not_whole_detail_comes_after_the_missing_categories() -> None:
    # the detail is cut at its end, so the categories go first
    text = json.dumps({"k": "Usun {c, plural, one {# plik} few {# pliki}}"})
    entries = json_parser.parse_catalog(text, json_parser.KEYVALUE)[0]
    [found] = check(entries, "pl.json", "pl", icu=True, fmt=json_parser.KEYVALUE)
    assert found.detail.startswith("'other' is missing; ")


# a plain source string with a plural translation, as GitApp refused it in an app
AND_MORE_SOURCE = "{name} and {count} more"
AND_MORE_FR = (
    "{count, plural, one {{name} et # autre} many {{name} et # autres}"
    " other {{name} et # autres}}"
)


def catalog(values: Dict[str, str], fmt: str) -> List[Entry]:
    data: Dict[str, Any] = dict(values)
    if fmt == json_parser.STRUCTURED:
        data = {k: {"string": v} for k, v in values.items()}
    text = json.dumps(data, ensure_ascii=False, indent=2)
    return json_parser.parse_catalog(text, fmt)[0]


@pytest.mark.parametrize("fmt", json_parser.FORMATS)
def test_a_plural_translation_of_a_plain_source_string_is_refused(fmt: str) -> None:
    key = "list.andMore"
    source = catalog({"before": "x", key: AND_MORE_SOURCE}, fmt)
    entries = catalog({"before": "y", key: AND_MORE_FR}, fmt)
    [found] = check(entries, "fr-CA.json", "fr_CA", icu=True, source=source, fmt=fmt)
    assert found.type == "plural"
    assert (found.rule, found.rules) == ("plural-source-plain", ["plural-source-plain"])
    entry = entries[1]
    assert (found.key, found.line) == (entry.key, entry.line)
    assert "andMore" in entry.key and entry.line > 1
    assert found.detail.startswith("Transifex refuses the file: the source reads")


def test_a_plain_source_is_found_without_the_icu_checks() -> None:
    # Transifex reads the JSON plural whatever the repo's framework
    source = catalog({"k": AND_MORE_SOURCE}, json_parser.KEYVALUE)
    entries = catalog({"k": AND_MORE_FR}, json_parser.KEYVALUE)
    found = check(entries, "fr.json", "fr", source=source, fmt=json_parser.KEYVALUE)
    assert rules(found) == [("plural-source-plain", ["plural-source-plain"])]


def test_without_the_icu_checks_a_plain_source_is_the_only_finding() -> None:
    source = catalog({"k": AND_MORE_SOURCE}, json_parser.KEYVALUE)
    entries = catalog({"k": "{n, plural, one {# autre}}"}, json_parser.KEYVALUE)
    found = check(entries, "fr.json", "fr", source=source, fmt=json_parser.KEYVALUE)
    assert rules(found) == [("plural-source-plain", ["plural-source-plain"])]


def test_without_the_icu_checks_a_plural_read_as_plain_text_is_no_finding() -> None:
    # text before the plural: Transifex reads the value as plain text, as its source
    source = catalog({"k": "Total plain"}, json_parser.KEYVALUE)
    entries = catalog({"k": "Total: {n, plural, one {x}}"}, json_parser.KEYVALUE)
    fmt = json_parser.KEYVALUE
    assert check(entries, "fr.json", "fr", source=source, fmt=fmt) == []


def test_a_plural_that_doesnt_parse_over_a_plain_source_is_refused() -> None:
    source = catalog({"k": "{n} more"}, json_parser.KEYVALUE)
    entries = catalog(
        {"k": "{n, plural, one {# a} other {# b} foo}"}, json_parser.KEYVALUE
    )
    found = check(
        entries, "fr.json", "fr", icu=True, source=source, fmt=json_parser.KEYVALUE
    )
    assert rules(found) == [("plural-source-plain", ["plural-source-plain"])]


def test_a_plain_source_comes_before_the_plurals_other_rules() -> None:
    source = catalog({"k": AND_MORE_SOURCE}, json_parser.KEYVALUE)
    entries = catalog(
        {"k": "{count, plural, one {# autre}} de plus"}, json_parser.KEYVALUE
    )
    [found] = check(
        entries, "fr.json", "fr", icu=True, source=source, fmt=json_parser.KEYVALUE
    )
    assert found.rules[0] == "plural-source-plain"
    assert "plural-category-missing" in found.rules
    assert found.detail.startswith("Transifex refuses the file: the source reads")


@pytest.mark.parametrize(
    ("source_value", "value"),
    [
        ("{count, plural, one {# more} other {# more}}", AND_MORE_FR),
        # with `=0` Transifex reads both as plain text
        (
            "{count, plural, =0 {none} other {# more}}",
            "{count, plural, =0 {aucun} one {# de plus} many {#} other {# de plus}}",
        ),
    ],
)
def test_a_translation_read_as_its_source_is_read_is_not_refused(
    source_value: str, value: str
) -> None:
    source = catalog({"k": source_value}, json_parser.KEYVALUE)
    entries = catalog({"k": value}, json_parser.KEYVALUE)
    fmt = json_parser.KEYVALUE
    assert check(entries, "fr.json", "fr", icu=True, source=source, fmt=fmt) == []


def test_a_key_missing_from_the_source_is_no_plain_source() -> None:
    source = catalog({"other": "x"}, json_parser.KEYVALUE)
    entries = catalog({"k": AND_MORE_FR}, json_parser.KEYVALUE)
    assert (
        check(
            entries, "fr.json", "fr", icu=True, source=source, fmt=json_parser.KEYVALUE
        )
        == []
    )


def android_strings(body: str) -> List[Entry]:
    return android_parser.parse_text("<resources>%s</resources>" % body)


def test_an_android_plural_for_a_plain_source_string_is_not_refused() -> None:
    # Transifex skips that translation on upload and keeps the rest of the file
    source = android_strings('<string name="n">{name} and %d more</string>')
    entries = android(["one", "many", "other"])
    fmt = android_parser.FORMAT
    assert check(entries, "strings.xml", "fr", source=source, fmt=fmt) == []


def test_an_android_plural_for_a_source_plural_is_not_refused() -> None:
    source = android_strings(
        '<plurals name="n"><item quantity="one">x</item>'
        '<item quantity="other">x</item></plurals>'
    )
    entries = android(["one", "many", "other"])
    assert check(entries, "strings.xml", "fr", source=source, fmt="ANDROID") == []


def test_icu_text_in_an_android_string_of_a_plain_source_is_not_refused() -> None:
    # Transifex reads ICU text in an Android <string> as plain text, as its source
    source = android_strings('<string name="n">%d more</string>')
    entries = android_strings(
        '<string name="n">{n, plural, one {#} other {#}}</string>'
    )
    assert check(entries, "strings.xml", "fr", source=source, fmt="ANDROID") == []
