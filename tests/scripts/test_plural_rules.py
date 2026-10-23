"""Unit tests for the Transifex plural table."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, Optional, Tuple

import plural_rules
import pytest
from checks.layout import check_layout
from plural_rules import PLURAL_FORMS, PLURALS, categories, plural_forms

REPO = Path(__file__).resolve().parents[2]
MODULE = REPO / "plugin" / "scripts" / "plural_rules.py"
ORDER = ("zero", "one", "two", "few", "many", "other")

ONE_MANY_OTHER = ("one", "many", "other")


def _top_level(text: str, char: str) -> Optional[int]:
    depth = 0
    for index, current in enumerate(text):
        if current == "(":
            depth += 1
        elif current == ")":
            depth -= 1
        elif current == char and depth == 0:
            return index
    return None


def _wrapped(text: str) -> bool:
    depth = 0
    for index, current in enumerate(text):
        depth += (current == "(") - (current == ")")
        if depth == 0:
            return index == len(text) - 1
    return False


def plural_index(equation: str, n: int) -> int:
    """Evaluate a gettext plural expression (C operators) for `n`."""
    text = equation.strip()
    while text.startswith("(") and _wrapped(text):
        text = text[1:-1].strip()
    question = _top_level(text, "?")
    if question is None:
        python = text.replace("&&", " and ").replace("||", " or ")
        return int(eval(python, {"__builtins__": {}}, {"n": n}))
    rest = text[question + 1 :]
    pending = 0
    depth = 0
    for index, current in enumerate(rest):
        depth += (current == "(") - (current == ")")
        if depth:
            continue
        if current == "?":
            pending += 1
        elif current == ":":
            if pending == 0:
                condition = text[:question].replace("&&", " and ").replace("||", " or ")
                test = eval(condition, {"__builtins__": {}}, {"n": n})
                return plural_index(rest[:index] if test else rest[index + 1 :], n)
            pending -= 1
    raise AssertionError(equation)


def equation_of(lang: str) -> str:
    formula = plural_forms(lang)
    assert formula is not None, lang
    return formula.split("plural=", 1)[1].rstrip(";")


# n -> index of the form, from the rules Transifex publishes for each language.
SAMPLES: Dict[str, Dict[int, int]] = {
    "ja": {0: 0, 1: 0, 5: 0},
    "uz": {0: 0, 1: 0, 2: 0},
    "ky": {0: 0, 1: 0, 2: 0},
    "en": {0: 1, 1: 0, 2: 1},
    "fa": {0: 0, 1: 0, 2: 1},
    "tr": {0: 0, 1: 0, 2: 1},
    "kn": {0: 0, 1: 0, 2: 1},
    "pt": {0: 0, 1: 0, 2: 2, 1000000: 1},
    "pt_BR": {0: 0, 1: 0, 2: 2, 1000000: 1},
    "fr": {0: 0, 1: 0, 2: 2, 1000000: 1},
    "es": {0: 2, 1: 0, 2: 2, 1000000: 1},
    "it": {0: 2, 1: 0, 2: 2, 1000000: 1},
    "ru": {1: 0, 2: 1, 5: 2, 11: 2, 12: 2, 21: 0, 22: 1, 25: 2, 111: 2},
    "be": {1: 0, 2: 1, 5: 2, 11: 2, 21: 0, 24: 1},
    "uk": {1: 0, 2: 1, 5: 2, 11: 2, 21: 0, 22: 1},
    "pl": {1: 0, 2: 1, 5: 2, 12: 2, 22: 1, 100: 2},
    "cs": {1: 0, 2: 1, 4: 1, 5: 3, 0: 3},
    "sk": {1: 0, 3: 1, 5: 3, 0: 3},
    "lt": {1: 0, 2: 1, 9: 1, 10: 3, 11: 3, 21: 0},
    "ro": {0: 1, 1: 0, 2: 1, 19: 1, 20: 2, 100: 2},
    "hr": {1: 0, 2: 1, 5: 2, 11: 2, 21: 0},
    "sr": {1: 0, 3: 1, 10: 2, 21: 0, 24: 1},
    "lv": {0: 2, 1: 0, 2: 1, 11: 1, 21: 0},
    "sl": {1: 0, 2: 1, 3: 2, 4: 2, 5: 3, 101: 0},
    "he": {1: 0, 2: 1, 3: 2, 0: 2},
    "ga": {1: 0, 2: 1, 3: 2, 7: 3, 11: 4},
    "mk": {1: 0, 2: 1, 11: 1, 21: 0},
    "is": {1: 0, 2: 1, 11: 1, 21: 0},
    "cy": {0: 2, 1: 0, 2: 1, 3: 2, 8: 3, 11: 3, 12: 2},
    "ar": {0: 0, 1: 1, 2: 2, 3: 3, 10: 3, 11: 4, 99: 4, 100: 5, 101: 5},
}


@pytest.mark.parametrize("lang", ["fr", "es", "it", "pt", "pt_BR", "pt_PT"])
def test_romance_languages_have_one_many_other(lang: str) -> None:
    assert categories(lang) == ONE_MANY_OTHER


@pytest.mark.parametrize(
    ("lang", "expected"),
    [
        ("ca", ("one", "other")),
        ("ru", ("one", "few", "many", "other")),
        ("ar", ORDER),
        ("en", ("one", "other")),
        ("ja", ("other",)),
    ],
)
def test_other_languages(lang: str, expected: Tuple[str, ...]) -> None:
    assert categories(lang) == expected


def test_every_value_is_in_the_fixed_order_with_only_the_six_names() -> None:
    assert PLURALS
    for lang, cats in PLURALS.items():
        assert cats, lang
        assert set(cats) <= set(ORDER), lang
        assert len(set(cats)) == len(cats), lang
        assert list(cats) == sorted(cats, key=ORDER.index), lang
        assert "other" in cats, lang


def test_a_dash_is_read_as_an_underscore() -> None:
    assert categories("pt-BR") == categories("pt_BR") == ONE_MANY_OTHER


def test_a_region_falls_back_to_the_language() -> None:
    assert categories("fr_CA") == categories("fr")
    assert categories("fr-CA") == categories("fr")


def test_unknown_language_is_none() -> None:
    assert categories("xx") is None
    assert categories("xx_YY") is None
    assert categories("") is None


def test_forms_nplurals_matches_the_category_count() -> None:
    assert PLURAL_FORMS
    for lang, formula in PLURAL_FORMS.items():
        match = re.match(r"nplurals=(\d+); plural=.+;$", formula)
        assert match, lang
        assert lang in PLURALS, lang
        assert int(match.group(1)) == len(PLURALS[lang]), lang


@pytest.mark.parametrize("lang", sorted(SAMPLES))
def test_each_formula_gives_the_documented_form(lang: str) -> None:
    for n, expected in SAMPLES[lang].items():
        assert plural_index(equation_of(lang), n) == expected, (lang, n)


def test_every_formula_stays_within_its_forms() -> None:
    for lang in PLURAL_FORMS:
        forms = len(PLURALS[lang])
        for n in list(range(0, 130)) + [1000, 1000000]:
            assert 0 <= plural_index(equation_of(lang), n) < forms, (lang, n)


@pytest.mark.parametrize(
    ("lang", "expected"),
    [
        ("uz", ("other",)),
        ("ky", ("other",)),
        ("cy", ("one", "two", "many", "other")),
        ("he", ("one", "two", "other")),
        ("ga", ("one", "two", "few", "many", "other")),
        ("pl", ("one", "few", "many", "other")),
    ],
)
def test_categories_that_differ_from_cldr(lang: str, expected: Tuple[str, ...]) -> None:
    assert categories(lang) == expected


def test_plural_forms_lookup_and_fallback() -> None:
    assert plural_forms("ja") == "nplurals=1; plural=0;"
    assert plural_forms("en") == "nplurals=2; plural=(n != 1);"
    assert plural_forms("pt-BR") == plural_forms("pt_BR")
    assert plural_forms("fr_CA") == plural_forms("fr")


def test_a_language_without_a_formula_or_table_entry_is_none() -> None:
    assert plural_forms("xx") is None
    missing = [lang for lang in PLURALS if lang not in PLURAL_FORMS]
    if missing:
        assert plural_forms(missing[0]) is None


def test_layout_check_passes_on_the_plugin() -> None:
    assert check_layout(REPO / "plugin") == {"findings": []}


def test_module_exposes_the_documented_names() -> None:
    for name in ("PLURALS", "PLURAL_FORMS", "categories", "plural_forms"):
        assert hasattr(plural_rules, name)


# the generated table and its lookup


def test_lookup_falls_back_on_the_variant_then_the_language() -> None:
    assert categories("sr@latin") == categories("sr") == ("one", "few", "other")
    assert categories("ca@valencia") == categories("ca") == ("one", "other")
    assert categories("sr_RS@latin") == categories("sr")
    assert plural_forms("sr@latin") == plural_forms("sr")
    assert plural_forms("ca-ES@valencia") == plural_forms("ca")


def test_an_exact_code_wins_over_its_fallback() -> None:
    assert categories("pt_BR") is PLURALS["pt_BR"]
    assert plural_rules._lookup(PLURALS, "pt-BR") is PLURALS["pt_BR"]
    assert plural_rules._lookup(PLURALS, "xx@yy") is None


def test_categories_and_plural_forms_share_one_lookup() -> None:
    source = MODULE.read_text(encoding="utf-8")
    assert source.count("def _lookup") == 1
    assert "_lookup(PLURALS" in source and "_lookup(PLURAL_FORMS" in source


def test_the_generated_block_is_marked_and_dated() -> None:
    source = MODULE.read_text(encoding="utf-8")
    assert source.count("# BEGIN plural table") == 1
    assert source.count("# END plural table") == 1
    assert re.search(
        r"# Written by tools/plural_table\.py on \d{4}-\d{2}-\d{2}\.", source
    )


@pytest.mark.parametrize(
    "lang, same_as",
    [
        ("EN", "en"),
        ("Fr", "fr"),
        ("PT_BR", "pt_BR"),
        ("pt-br", "pt_BR"),
        ("pt-BR", "pt_BR"),
        ("ZH-cn", "zh_CN"),
        ("SR@latin", "sr"),
        ("Sr_RS@Latin", "sr"),
        ("fr_ca", "fr"),
    ],
)
def test_the_language_part_is_case_insensitive(lang: str, same_as: str) -> None:
    assert categories(lang) == categories(same_as) is not None
    assert plural_forms(lang) == plural_forms(same_as)
