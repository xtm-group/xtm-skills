"""Tests for the translation-against-source comparison."""

from __future__ import annotations

import json
import time
from typing import Dict, List, Tuple

import android_parser
import icu_parser
import json_parser
import plural_check
import po_parser
import pytest
import translation_check
import xliff_parser
import yaml_parser
from locale_entries import Entry, Finding
from placeholders import Cache
from translation_check import NotCompared, Result, check


def js(pairs: Dict[str, str]) -> List[Entry]:
    # read as the full check does: a plural Transifex refuses is still compared
    return json_parser.parse_text(
        json.dumps(pairs, indent=2) + "\n", json_parser.KEYVALUE, strict=False
    )


def compare(
    translation: Dict[str, str],
    source: Dict[str, str],
    syntax: str = "generic",
    i18next: bool = False,
) -> Result:
    return check(
        js(translation),
        "ru.json",
        role="translation",
        source=js(source),
        syntax=syntax,
        i18next=i18next,
        language="ru",
    )


def rules(result: Result) -> List[Tuple[str, str]]:
    return [(f.type, f.rule) for f in result.findings]


def one(result: Result) -> Finding:
    assert len(result.findings) == 1, result.findings
    return result.findings[0]


# variables


def test_equal_variables_have_no_finding() -> None:
    result = compare({"g": "Hola {b} y {a}"}, {"g": "Hello {a} and {b}"})
    assert result.findings == []
    assert result.not_compared == []


def test_missing_variable() -> None:
    finding = one(compare({"g": "Hola"}, {"g": "Hello {name}"}))
    assert (finding.type, finding.rule) == ("variable", "variable-missing")
    assert finding.key == "g"
    assert finding.line == 2
    assert finding.file == "ru.json"
    assert "name" in finding.detail
    assert not finding.in_source_text


def test_extra_variable() -> None:
    finding = one(compare({"g": "Hola {user}"}, {"g": "Hello"}))
    assert finding.rule == "variable-not-in-source"
    assert "user" in finding.detail


def test_missing_and_extra_is_one_finding_listing_both() -> None:
    finding = one(compare({"g": "Hola {nmae}"}, {"g": "Hello {name}"}))
    assert finding.rule == "variable-not-in-source"
    assert finding.rules == ["variable-not-in-source", "variable-missing"]
    assert "nmae" in finding.detail and "name" in finding.detail


def test_empty_translation_is_not_compared() -> None:
    result = compare({"g": ""}, {"g": "Hello {name}"})
    assert result.findings == []
    assert result.not_compared == []


def test_i18next_double_brace_variables() -> None:
    result = compare({"g": "Hola"}, {"g": "Hello {{name}}"}, "i18next")
    assert rules(result) == [("variable", "variable-missing")]


# plurals (ICU)

ICU_SOURCE = "{count, plural, one {# item} other {# items}}"


def test_icu_russian_one_and_few_may_drop_the_number() -> None:
    translation = (
        "{count, plural, one {Один товар} few {# товара} "
        "many {# товаров} other {# товара}}"
    )
    assert compare({"k": translation}, {"k": ICU_SOURCE}, "icu").findings == []


def test_icu_other_form_without_the_number_is_missing() -> None:
    translation = "{count, plural, one {Один товар} other {товаров}}"
    finding = one(compare({"k": translation}, {"k": ICU_SOURCE}, "icu"))
    assert finding.rule == "variable-missing"
    assert "count" in finding.detail
    assert finding.plural_form == "other"


def test_icu_token_no_source_form_holds_is_extra_in_any_form() -> None:
    translation = "{count, plural, one {{total} товар} other {# товара}}"
    finding = one(compare({"k": translation}, {"k": ICU_SOURCE}, "icu"))
    assert finding.rule == "variable-not-in-source"
    assert "total" in finding.detail
    assert finding.plural_form == "one"


def test_icu_token_held_by_another_source_form_is_not_extra() -> None:
    source = "{count, plural, one {{name} has one} other {{name} has #}}"
    translation = "{count, plural, one {один} other {{name}: #}}"
    assert compare({"k": translation}, {"k": source}, "icu").findings == []


def test_icu_pound_counts_as_the_plural_argument() -> None:
    source = "{count, plural, one {{count} item} other {# items}}"
    translation = "{count, plural, one {# товар} other {{count} товара}}"
    assert compare({"k": translation}, {"k": source}, "icu").findings == []


def test_icu_pound_of_a_positional_plural_is_the_positional_placeholder() -> None:
    pound = "{0, plural, one {# file} other {# files}}"
    braces = "{0, plural, one {{0} Datei} other {{0} Dateien}}"
    assert compare({"k": braces}, {"k": pound}, "icu").findings == []
    assert compare({"k": pound}, {"k": braces}, "icu").findings == []
    other_index = "{0, plural, one {{1} Datei} other {{1} Dateien}}"
    finding = one(compare({"k": other_index}, {"k": pound}, "icu"))
    assert finding.rule == "placeholder-type"


def test_icu_plural_argument_renamed_is_extra() -> None:
    translation = "{n, plural, one {# товар} other {# товара}}"
    finding = one(compare({"k": translation}, {"k": ICU_SOURCE}, "icu"))
    assert finding.rule == "variable-not-in-source"
    assert finding.rules == ["variable-not-in-source", "variable-missing"]


def test_icu_flat_translation_of_a_plural_source() -> None:
    assert compare({"k": "{count} 個"}, {"k": ICU_SOURCE}, "icu").findings == []


def test_icu_select_argument_is_kept() -> None:
    source = "{g, select, male {He} other {They}} left"
    finding = one(compare({"k": "Они ушли"}, {"k": source}, "icu"))
    assert finding.rule == "variable-missing"


def test_icu_syntax_error_in_translation_is_reported_and_not_compared() -> None:
    result = compare({"k": "{count, plural, one {x}"}, {"k": ICU_SOURCE}, "icu")
    assert rules(result) == [("syntax", "icu-parse")]
    assert result.findings[0].key == "k"


def test_icu_syntax_error_in_source_is_not_compared() -> None:
    source = "{n, plural, one {{name} has a file} other {Files: #}"
    translation = "{n, plural, one {{name} hat eine Datei} other {Dateien: #}}"
    assert compare({"k": translation}, {"k": source}, "icu").findings == []


# plurals (i18next, Android, PO)

I18NEXT_SOURCE = {"cart_one": "{{count}} item", "cart_other": "{{count}} items"}


def test_i18next_few_without_count_gives_no_finding() -> None:
    translation = {
        "cart_one": "товар",
        "cart_few": "товара",
        "cart_many": "{{count}} товаров",
        "cart_other": "{{count}} товара",
    }
    result = compare(translation, I18NEXT_SOURCE, "i18next", True)
    assert result.findings == []
    assert result.not_compared == []


def test_i18next_other_without_count_is_missing_once_per_group() -> None:
    translation = {"cart_one": "{{count}} товар", "cart_other": "товаров"}
    finding = one(compare(translation, I18NEXT_SOURCE, "i18next", True))
    assert finding.rule == "variable-missing"
    assert finding.key == "cart"
    assert finding.plural_form == "other"
    assert finding.line == 3


def test_i18next_extra_token_in_a_form() -> None:
    translation = {
        "cart_few": "{{total}}",
        "cart_other": "{{count}} товара",
    }
    finding = one(compare(translation, I18NEXT_SOURCE, "i18next", True))
    assert finding.rule == "variable-not-in-source"
    assert finding.plural_form == "few"


def test_i18next_key_without_a_source_group_is_not_compared() -> None:
    result = compare({"cart_one": "{{x}}"}, {"other_one": "a"}, "i18next", True)
    assert result.findings == []
    assert result.not_compared == [NotCompared("ru.json", "cart_one", "no-source-key")]


def test_i18next_base_absent_from_the_source_is_no_source_key() -> None:
    translation = {"cart_one": "x", "cart_other": "y", "item": "{{a}}"}
    source = {"item": "{{a}}"}
    result = compare(translation, source, "i18next", True)
    assert result.findings == []
    assert result.not_compared == [
        NotCompared("ru.json", "cart_one", "no-source-key"),
        NotCompared("ru.json", "cart_other", "no-source-key"),
    ]


def test_i18next_steps_are_not_a_group() -> None:
    source = {"step_one": "First {{a}}", "step_two": "Second {{b}}"}
    translation = {"step_one": "Primero", "step_two": "Segundo {{b}}"}
    result = compare(translation, source, "i18next", True)
    assert [(f.key, f.type, f.rule) for f in result.findings] == [
        ("step_one", "variable", "variable-missing")
    ]
    assert result.not_compared == []


def test_i18next_lone_one_is_not_a_group() -> None:
    source = {"item_one": "{{count}} item"}
    result = compare({"item_one": "{{count}} cosa"}, source, "i18next", True)
    assert result.findings == []
    assert result.not_compared == []
    result = compare({"item_one": "cosa"}, source, "i18next", True)
    assert [(f.key, f.plural_form) for f in result.findings] == [("item_one", None)]


def test_i18next_translation_missing_other_of_a_source_group() -> None:
    translation = {"cart_one": "{{count}} товар"}
    result = compare(translation, I18NEXT_SOURCE, "i18next", True)
    assert result.findings == []
    assert result.not_compared == []


def test_i18next_ordinal_base_absent_from_the_source() -> None:
    source = {"p_other": "{{n}} places"}
    translation = {"p_ordinal_one": "{{n}}", "p_ordinal_other": "{{n}}"}
    result = compare(translation, source, "i18next", True)
    assert result.findings == []
    assert [n.key for n in result.not_compared] == ["p_ordinal_one", "p_ordinal_other"]


def test_i18next_ordinal_group_compares_its_forms() -> None:
    source = {"p_ordinal_other": "{{n}}th"}
    translation = {"p_ordinal_other": "{{m}}-й"}
    finding = one(compare(translation, source, "i18next", True))
    assert finding.key == "p_ordinal"
    assert finding.rule == "variable-not-in-source"


def test_i18next_ordinals_pair_with_their_own_group() -> None:
    source = {"p_ordinal_other": "{{n}}th", "p_other": "{{n}} places"}
    translation = {"p_ordinal_other": "{{n}}-й", "p_other": "{{n}} мест"}
    assert compare(translation, source, "i18next", True).findings == []


def test_android_plural_other_form_keeps_the_placeholder() -> None:
    def plurals(one_text: str, other_text: str) -> List[Entry]:
        xml = (
            '<resources>\n<plurals name="n">\n'
            f'<item quantity="one">{one_text}</item>\n'
            f'<item quantity="other">{other_text}</item>\n'
            "</plurals>\n</resources>\n"
        )
        return android_parser.parse_text(xml)

    source = plurals("%d file", "%d files")
    good = check(
        plurals("файл", "%d файла"),
        "values-ru/strings.xml",
        role="translation",
        source=source,
        syntax="printf",
        language="ru",
    )
    assert good.findings == []
    bad = check(
        plurals("файл", "файла"),
        "values-ru/strings.xml",
        role="translation",
        source=source,
        syntax="printf",
        language="ru",
    )
    finding = one(bad)
    assert (finding.type, finding.rule) == ("placeholder", "placeholder-count")
    assert finding.plural_form == "other"


PO_HEAD = 'msgid ""\nmsgstr ""\n"Language: ru\\n"\n\n'


def po(body: str) -> List[Entry]:
    return po_parser.parse_text(PO_HEAD + body)


def test_po_plural_forms_only_the_last_must_keep_the_placeholder() -> None:
    body = (
        '#, c-format\nmsgid "%d file"\nmsgid_plural "%d files"\n'
        'msgstr[0] "{0}"\nmsgstr[1] "{1}"\nmsgstr[2] "{2}"\n'
    )
    good = body.format("файл", "%d файла", "%d файлов")
    assert (
        check(po(good), "ru.po", fmt="PO", role="translation", language="ru").findings
        == []
    )
    bad = body.format("файл", "%d файла", "файлов")
    finding = one(check(po(bad), "ru.po", fmt="PO", role="translation", language="ru"))
    assert finding.rule == "placeholder-count"
    assert finding.plural_form == "2"


def test_po_plural_extra_placeholder_is_flagged() -> None:
    body = (
        '#, c-format\nmsgid "%d file"\nmsgid_plural "%d files"\n'
        'msgstr[0] "%d %s"\nmsgstr[1] "%d файлов"\n'
    )
    finding = one(check(po(body), "ru.po", fmt="PO", role="translation", language="ru"))
    assert finding.rule == "placeholder-count"
    assert finding.plural_form == "0"


# placeholders


def test_placeholder_count_differs() -> None:
    finding = one(compare({"k": "%s tiene"}, {"k": "%s has %d"}))
    assert (finding.type, finding.rule) == ("placeholder", "placeholder-count")
    assert "%d" in finding.detail


def test_placeholder_conversion_differs() -> None:
    finding = one(compare({"k": "%s tiene %s"}, {"k": "%s has %d"}))
    assert finding.rule == "placeholder-type"


def test_named_placeholder_with_another_conversion_is_type() -> None:
    finding = one(compare({"k": "Hallo %(name)d"}, {"k": "Hello %(name)s"}))
    assert (finding.type, finding.rule) == ("placeholder", "placeholder-type")
    assert "'%(name)s'" in finding.detail and "'%(name)d'" in finding.detail


def test_named_placeholders_may_be_reordered() -> None:
    assert compare({"k": "%(b)d %(a)s"}, {"k": "%(a)s %(b)d"}).findings == []


def test_a_named_placeholder_missing_is_a_variable_finding_only() -> None:
    finding = one(compare({"k": "Hallo"}, {"k": "Hello %(name)s"}))
    assert finding.rule == "variable-missing"


def test_unnumbered_placeholders_are_compared_in_order() -> None:
    finding = one(compare({"k": "%d y %s"}, {"k": "%s and %d"}))
    assert finding.rule == "placeholder-type"


def test_numbered_placeholders_may_be_reordered() -> None:
    assert compare({"k": "%2$s %1$d"}, {"k": "%1$d %2$s"}).findings == []


def test_numbered_placeholder_with_another_index_is_count() -> None:
    finding = one(compare({"k": "%1$s %3$s"}, {"k": "%1$s %2$s"}))
    assert finding.rule == "placeholder-count"


def test_numbered_placeholder_with_another_conversion_is_type() -> None:
    finding = one(compare({"k": "%1$d %2$s"}, {"k": "%1$s %2$s"}))
    assert finding.rule == "placeholder-type"


def test_icu_positional_placeholder_missing() -> None:
    finding = one(compare({"k": "Hola"}, {"k": "Hello {0}"}, "icu"))
    assert finding.rule == "placeholder-count"


def test_variable_and_placeholder_findings_are_separate() -> None:
    result = compare({"k": "x"}, {"k": "%s {name}"})
    assert rules(result) == [
        ("variable", "variable-missing"),
        ("placeholder", "placeholder-count"),
    ]


# markup


def test_markup_missing_tag() -> None:
    finding = one(compare({"k": "Pulse aqui"}, {"k": "Click <b>here</b>"}))
    assert (finding.type, finding.rule) == ("html_xml", "markup-differs")


def test_markup_extra_attribute_name() -> None:
    source = {"k": '<a href="x">go</a>'}
    finding = one(compare({"k": '<a href="x" target="y">ir</a>'}, source))
    assert finding.rule == "markup-differs"


def test_markup_attribute_values_may_differ() -> None:
    source = {"k": '<a href="/en" title="Go">go</a>'}
    assert compare({"k": '<a href="/es" title="Ir">ir</a>'}, source).findings == []


def test_markup_order_may_differ_but_count_may_not() -> None:
    source = {"k": "<b>a</b> <i>b</i>"}
    assert compare({"k": "<i>b</i> <b>a</b>"}, source).findings == []
    finding = one(compare({"k": "<b>a</b> <b>b</b> <i>c</i>"}, source))
    assert finding.rule == "markup-differs"


def test_markup_with_a_slash_escaped_as_in_json_text() -> None:
    raw = '{"k": "<b>Hi<\\/b> <br\\/>"}\n'
    source = json_parser.parse_text(raw, json_parser.KEYVALUE)
    alone = check(source, "en.json", role="source", syntax="generic", language="en")
    assert alone.findings == []
    result = check(
        js({"k": "<b>Hallo</b> <br/>"}),
        "de.json",
        role="translation",
        source=source,
        syntax="generic",
        language="de",
    )
    assert result.findings == []


# well-formedness and roles


def test_source_file_is_checked_for_well_formed_tokens_only() -> None:
    result = check(
        js({"k": "Hello {name", "m": "Hi {{x}}"}),
        "en.json",
        role="source",
        syntax="generic",
        language="en",
    )
    assert rules(result) == [("variable", "variable-malformed")]
    assert result.findings[0].key == "k"
    assert result.not_compared == []


def test_translation_is_also_checked_for_well_formed_tokens() -> None:
    result = compare({"k": "Hola {name"}, {"k": "Hello {name}"})
    assert ("variable", "variable-malformed") in rules(result)


def test_icu_syntax_error_in_a_source_file() -> None:
    result = check(
        js({"k": "{count, plural, one {x}"}),
        "en.json",
        role="source",
        syntax="icu",
        language="en",
    )
    assert rules(result) == [("syntax", "icu-parse")]


def test_unknown_language_file_is_not_compared() -> None:
    result = check(
        js({"k": "Hello {name"}),
        "x.json",
        role="unknown",
        syntax="generic",
    )
    assert result.not_compared == [NotCompared("x.json", None, "language-unknown")]
    assert rules(result) == [("variable", "variable-malformed")]


def test_unknown_role_with_a_language_has_no_source_file() -> None:
    result = check(js({"k": "Hi"}), "fr.json", role="unknown", language="fr")
    assert result.not_compared == [NotCompared("fr.json", None, "no-source-file")]
    assert result.findings == []


def test_translation_without_a_source_file() -> None:
    result = check(
        js({"k": "Hola {x}", "m": "Adios {y"}),
        "es.json",
        role="translation",
        language="es",
    )
    assert result.not_compared == [NotCompared("es.json", None, "no-source-file")]
    assert rules(result) == [("variable", "variable-malformed")]


def test_key_missing_from_the_source_is_not_compared() -> None:
    result = compare({"k": "Hola {x}", "n": "Hi"}, {"n": "Hi"})
    assert result.findings == []
    assert result.not_compared == [NotCompared("ru.json", "k", "no-source-key")]


def test_yaml_translation_is_paired_by_key() -> None:
    def yml(text: str) -> List[Entry]:
        return yaml_parser.parse_text(text, yaml_parser.RAILS)

    result = check(
        yml("es:\n  hello: Hola\n"),
        "es.yml",
        role="translation",
        source=yml("en:\n  hello: Hello %{name}\n"),
        syntax="rails",
        language="es",
    )
    assert rules(result) == [("variable", "variable-missing")]


# bilingual files


def test_po_msgid_is_the_source_even_without_a_source_file() -> None:
    body = '#, python-brace-format\nmsgid "Hello {name}"\nmsgstr "Hola"\n'
    finding = one(check(po(body), "es.po", fmt="PO", role="translation", language="es"))
    assert finding.rule == "variable-missing"
    assert finding.line == 6


def test_po_untranslated_entry_is_not_compared() -> None:
    body = '#, python-brace-format\nmsgid "Hello {name}"\nmsgstr ""\n'
    result = check(po(body), "es.po", fmt="PO", role="translation", language="es")
    assert result.findings == []
    assert result.not_compared == []


def test_po_fuzzy_entry_is_not_compared() -> None:
    body = '#, {}c-format\nmsgid "%d files"\nmsgstr "%s archivos"\n'
    fuzzy = check(po(body.format("fuzzy, ")), "es.po", fmt="PO", role="translation")
    assert fuzzy.findings == []
    plain = check(po(body.format("")), "es.po", fmt="PO", role="translation")
    assert one(plain).rule == "placeholder-type"


def test_po_fuzzy_plural_entry_is_not_compared() -> None:
    body = (
        '#, {}c-format\nmsgid "%d file"\nmsgid_plural "%d files"\n'
        'msgstr[0] "%s файл"\nmsgstr[1] "файлов"\n'
    )
    fuzzy = check(po(body.format("fuzzy, ")), "ru.po", fmt="PO", role="translation")
    assert fuzzy.findings == []
    assert (
        check(po(body.format("")), "ru.po", fmt="PO", role="translation").findings != []
    )


def test_po_malformed_msgid_is_flagged_in_source_text() -> None:
    body = '#, python-brace-format\nmsgid "Hello {name"\nmsgstr "Hola"\n'
    result = check(po(body), "es.po", fmt="PO", role="translation", language="es")
    finding = one(result)
    assert finding.rule == "variable-malformed"
    assert finding.in_source_text is True
    assert finding.line == 6
    assert finding.key == "Hello {name"


def test_po_malformed_msgstr_is_not_in_source_text() -> None:
    body = '#, python-brace-format\nmsgid "Hello {name}"\nmsgstr "Hola {name"\n'
    result = check(po(body), "es.po", fmt="PO", role="translation", language="es")
    assert [f.in_source_text for f in result.findings] == [False, False]
    assert {f.rule for f in result.findings} == {
        "variable-malformed",
        "variable-missing",
    }


def test_po_template_is_checked_on_its_own_msgid() -> None:
    body = '#, python-brace-format\nmsgid "Hello {name"\nmsgstr ""\n'
    result = check(po(body), "app.pot", fmt="PO", role="source")
    finding = one(result)
    assert finding.rule == "variable-malformed"
    assert finding.in_source_text is False


def test_po_flags_pick_the_grammar() -> None:
    body = 'msgid "100% {x}"\nmsgstr "100% {y}"\n'
    assert (
        check(po(body), "es.po", fmt="PO", role="translation", language="es").findings
        != []
    )
    flagged = '#, c-format\nmsgid "%s {x}"\nmsgstr "%s {y}"\n'
    assert (
        check(
            po(flagged), "es.po", fmt="PO", role="translation", language="es"
        ).findings
        == []
    )


XLIFF = """\
<?xml version="1.0" encoding="utf-8"?>
<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">
  <file original="app.txt" source-language="en" target-language="fr" datatype="plaintext">
    <body>
      <trans-unit id="a">
        <source>Press <g id="1">here</g> {name}</source>
        <target>%s</target>
      </trans-unit>
    </body>
  </file>
</xliff>
"""


def test_xliff_source_is_the_unit_source() -> None:
    parsed = xliff_parser.parse_text(XLIFF % "Pulse aqui")
    result = check(parsed, "fr.xlf", fmt="XLIFF", role="translation", language="fr")
    assert [(f.type, f.rule) for f in result.findings] == [
        ("variable", "variable-missing"),
        ("html_xml", "markup-differs"),
    ]
    ok = xliff_parser.parse_text(XLIFF % 'Pulse <g id="1">aqui</g> {name}')
    assert (
        check(ok, "fr.xlf", fmt="XLIFF", role="translation", language="fr").findings
        == []
    )


def test_markup_may_be_dropped_in_a_non_other_plural_form() -> None:
    source = "{n, plural, one {<b>#</b> item} other {<b>#</b> items}}"
    good = "{n, plural, one {товар} other {<b>#</b> товара}}"
    assert compare({"k": good}, {"k": source}, "icu").findings == []
    bad = "{n, plural, one {<b>#</b> товар} other {# товара}}"
    assert one(compare({"k": bad}, {"k": source}, "icu")).rule == "markup-differs"


def test_a_whitespace_only_po_msgstr_is_compared() -> None:
    body = '#, python-brace-format\nmsgid "Hello {name}"\nmsgstr " "\n'
    finding = one(check(po(body), "es.po", fmt="PO", role="translation", language="es"))
    assert finding.rule == "variable-missing"


def test_a_whitespace_only_xliff_target_and_a_state_are_not_compared() -> None:
    blank = check(
        xliff_parser.parse_text(XLIFF % "  "),
        "fr.xlf",
        fmt="XLIFF",
        role="translation",
        language="fr",
    )
    assert blank.findings == []
    stated = XLIFF.replace("<target>", '<target state="needs-translation">')
    skipped = check(
        xliff_parser.parse_text(stated % "Pulse aqui"),
        "fr.xlf",
        fmt="XLIFF",
        role="translation",
        language="fr",
    )
    assert skipped.findings == []


def test_android_string_and_plural_of_one_name_are_paired_by_kind() -> None:
    def res(items: str) -> List[Entry]:
        return android_parser.parse_text(
            '<resources><string name="items">%s</string>'
            '<plurals name="items"><item quantity="one">%%d item</item>'
            '<item quantity="other">%%d items</item></plurals></resources>' % items
        )

    result = check(
        res("Items: %1$s"),
        "values-fr/strings.xml",
        role="translation",
        source=res("Items: %1$s"),
        syntax="java",
        language="fr",
    )
    assert result.findings == [] and result.not_compared == []


def test_a_string_turned_into_a_plural_is_paired_by_key() -> None:
    src = android_parser.parse_text(
        '<resources><string name="n">%d files</string></resources>'
    )
    tr = android_parser.parse_text(
        '<resources><plurals name="n"><item quantity="other">archivos</item></plurals></resources>'
    )
    result = check(
        tr, "s.xml", role="translation", source=src, syntax="java", language="es"
    )
    assert [f.rule for f in result.findings] == ["placeholder-count"]


def test_the_shared_helpers_replace_the_per_check_ones() -> None:
    for name in ("_diff", "_detail", "_culprit"):
        assert hasattr(translation_check, name)
    for gone in (
        "_plural_placeholders",
        "_where",
        "_group_id",
        "_groups",
        "_suffix",
        "_ORDINAL_KEY",
    ):
        assert not hasattr(translation_check, gone)


def _parses(monkeypatch: pytest.MonkeyPatch) -> List[str]:
    """Record the text of every ICU parse from now on."""
    seen: List[str] = []
    real = icu_parser.parse

    def parse(text: str) -> icu_parser.Message:
        seen.append(text)
        return real(text)

    monkeypatch.setattr(icu_parser, "parse", parse)
    return seen


def test_each_value_is_tokenized_and_parsed_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _parses(monkeypatch)
    source_text = "{n, plural, one {# x {u}} other {# xs {u}}}"
    text = "{n, plural, one {# y {u}} other {# ys {u}}}"
    source = js({"a": source_text})
    source_cache = Cache()
    for name in ("de.json", "fr.json", "es.json"):
        cache = Cache()
        entries = js({"a": text})
        plural_check.check(entries, name, "de", icu=True, parse=cache.message)
        check(
            entries,
            name,
            role="translation",
            source=source,
            syntax="icu",
            language="de",
            cache=cache,
            source_cache=source_cache,
        )
    # the source text once for its three translations, each translation once
    assert seen == [text, source_text, text, text]


def test_many_distinct_icu_plurals_check_quickly() -> None:
    count = 20000
    src = {
        f"k{i}": "{n, plural, one {# item %d {u}} other {# items %d {u}}}" % (i, i)
        for i in range(count)
    }
    tr = {
        f"k{i}": "{n, plural, one {# ding %d {u}} other {# dinge %d {u}}}" % (i, i)
        for i in range(count)
    }
    start = time.perf_counter()
    result = check(
        js(tr),
        "de.json",
        role="translation",
        source=js(src),
        syntax="icu",
        language="de",
    )
    assert result.findings == []
    assert time.perf_counter() - start < 20


# reordered placeholders


def test_reordered_printf_placeholders_are_no_finding() -> None:
    result = compare({"k": "%2$s и %1$s"}, {"k": "%s and %s"})
    assert result.findings == []


def test_reordered_brace_placeholders_are_no_finding() -> None:
    result = check(
        js({"k": "{1}: {0}"}),
        "ru.json",
        role="translation",
        source=js({"k": "{} of {}"}),
        syntax="python-brace",
        language="ru",
    )
    assert result.findings == []


def test_a_swap_that_changes_a_conversion_is_a_type_difference() -> None:
    finding = one(compare({"k": "%2$s и %1$d"}, {"k": "%s and %d"}))
    assert finding.rule == "placeholder-type"


def test_a_repeated_index_is_a_count_difference() -> None:
    result = check(
        js({"k": "{1}: {1}"}),
        "ru.json",
        role="translation",
        source=js({"k": "{} of {}"}),
        syntax="python-brace",
        language="ru",
    )
    assert [f.rule for f in result.findings] == ["placeholder-count"]


def test_po_plural_forms_may_each_reorder_their_placeholders() -> None:
    body = (
        '#, c-format\nmsgid "%d file in %s"\nmsgid_plural "%d files in %s"\n'
        'msgstr[0] "%2$s: %1$d файл"\nmsgstr[1] "%2$s: %1$d файла"\n'
        'msgstr[2] "%2$s: %1$d файлов"\n'
    )
    result = check(po(body), "ru.po", fmt="PO", role="translation", language="ru")
    assert result.findings == []


# select arms

SELECT = "{g, select, male {<b>Il</b>} other {<b>Ils</b>}}"


@pytest.mark.parametrize(
    "translation",
    [
        "{g, select, male {<b>Il</b>} female {<b>Elle</b>} other {<b>Ils</b>}}",
        "{g, select, other {<b>Ils</b>}}",
    ],
)
def test_select_arms_may_be_added_or_merged(translation: str) -> None:
    assert compare({"k": translation}, {"k": SELECT}, "icu").findings == []


def test_dropping_the_tags_from_every_arm_is_missing() -> None:
    finding = one(
        compare({"k": "{g, select, male {Il} other {Ils}}"}, {"k": SELECT}, "icu")
    )
    assert finding.rule == "markup-differs"
    assert "missing from the translation" in finding.detail


def test_changing_a_tag_in_one_arm_is_not_in_the_source() -> None:
    translation = "{g, select, male {<b>Il</b>} other {<i>Ils</i>}}"
    finding = one(compare({"k": translation}, {"k": SELECT}, "icu"))
    assert finding.rule == "markup-differs"
    assert "'<i>', '</i>' not in the source" in finding.detail


# other per plural

GENDER_PLURAL = (
    "{g, select, female {{n, plural, one {# Datei} other {# Dateien}}} "
    "other {{n, plural, one {# Datei} other {# Dateien}}}}"
)


def test_one_other_form_cannot_hide_another_ones_missing_token() -> None:
    translation = (
        "{g, select, female {{n, plural, one {# Datei} other {Sie hat Dateien}}} "
        "other {{n, plural, one {# Datei} other {# Dateien}}}}"
    )
    finding = one(compare({"k": translation}, {"k": GENDER_PLURAL}, "icu"))
    assert finding.rule == "variable-missing"
    assert "'n'" in finding.detail
    assert finding.plural_form == "other"


def test_each_other_form_that_keeps_its_token_is_fine() -> None:
    assert compare({"k": GENDER_PLURAL}, {"k": GENDER_PLURAL}, "icu").findings == []


def test_a_translation_with_no_plural_at_that_path_falls_back_on_the_union() -> None:
    translation = (
        "{g, select, female {{n, plural, one {# Datei} other {# Dateien}}} "
        "other {Er hat Dateien}}"
    )
    assert compare({"k": translation}, {"k": GENDER_PLURAL}, "icu").findings == []


def test_a_long_value_is_parsed_once_per_check_and_not_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _parses(monkeypatch)
    long_text = "{n, plural, one {# x} other {# xs}} " * 200
    entries = [Entry("k", long_text, line=1)]
    for _ in range(2):
        check(entries, "f", role="translation", source=entries, syntax="icu")
    # with no cache passed, each check has its own: nothing outlives it
    assert len(seen) == 2


@pytest.mark.parametrize(
    "source, translation",
    [
        ("%(n)d files", "%(n)i Dateien"),
        ("%d files", "%i Dateien"),
        ("%1$d of %2$s", "%1$i von %2$s"),
        ("%i files", "%d Dateien"),
        ("%(n)i files", "%(n)d Dateien"),
    ],
)
def test_printf_i_and_d_are_the_same_type(source: str, translation: str) -> None:
    assert compare({"k": translation}, {"k": source}).findings == []


def test_printf_u_is_still_another_type_than_d() -> None:
    finding = one(compare({"k": "%u Dateien"}, {"k": "%d files"}))
    assert finding.rule == "placeholder-type"


def test_ruby_named_placeholder_with_another_conversion_is_type() -> None:
    finding = one(compare({"k": "%<n>s Dateien"}, {"k": "%<n>d files"}))
    assert finding.rule == "placeholder-type"


@pytest.mark.parametrize("syntax", ["generic", "rails"])
def test_ruby_named_float_read_as_an_integer_is_type(syntax: str) -> None:
    result = compare({"k": "%<n>d EUR"}, {"k": "%<n>.2f EUR"}, syntax)
    assert one(result).rule == "placeholder-type"


def test_ruby_named_placeholder_with_the_same_conversion_passes() -> None:
    assert compare({"k": "%<n>d Dateien"}, {"k": "%<n>d files"}).findings == []


@pytest.mark.parametrize("syntax", ["generic", "rails"])
@pytest.mark.parametrize(
    "source, translation",
    [
        ("%<n>s files", "%{n} Dateien"),
        ("%{n} files", "%<n>s Dateien"),
        ("%<n>d files", "%{n} Dateien"),
        ("%{n} files", "%<n>d Dateien"),
    ],
)
def test_a_ruby_braced_name_matches_any_letter(
    syntax: str, source: str, translation: str
) -> None:
    assert compare({"k": translation}, {"k": source}, syntax).findings == []


@pytest.mark.parametrize(
    "source, translation",
    [("%(n)d files", "%{n} Dateien"), ("%{n} files", "%(n)d Dateien")],
)
def test_a_ruby_braced_name_against_a_python_integer_is_type(
    source: str, translation: str
) -> None:
    assert one(compare({"k": translation}, {"k": source})).rule == "placeholder-type"


def test_a_brace_variable_in_the_source_sets_no_letter() -> None:
    assert compare({"k": "%(n)d Dateien"}, {"k": "{n} files"}).findings == []


def test_python_named_string_read_as_a_brace_variable_is_still_type() -> None:
    finding = one(compare({"k": "{n} Dateien"}, {"k": "%(n)s files"}))
    assert finding.rule == "placeholder-type"
