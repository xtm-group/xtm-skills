"""Unit tests for the shared language-name matching."""

from __future__ import annotations

import language_match
import plural_rules

CODES = frozenset(
    {"en", "fr", "pt_BR", "zh-Hans", "zh-Hant", "az", "az@Arab", "sr@latin"}
)


def test_an_exact_code_wins_then_a_unique_blind_one() -> None:
    assert language_match.match("pt_BR", CODES) == "pt_BR"
    assert language_match.match("pt-br", CODES) == "pt_BR"
    assert language_match.match("az@arab", CODES) == "az@Arab"
    assert language_match.match("de", CODES) is None


def test_two_blind_matches_give_no_match_but_the_exact_code_matches() -> None:
    codes = frozenset({"xx_YY", "xx_Yy"})
    assert language_match.match("xx_yy", codes) is None
    assert language_match.match("xx_YY", codes) == "xx_YY"


def test_a_region_or_script_is_split_off() -> None:
    assert language_match.split("fr-CA", CODES) == "fr"
    assert language_match.split("sr-Latn", CODES) == "sr@latin"
    assert language_match.split("az_Arab", CODES) == "az@Arab"
    assert language_match.split("zh-Hant-TW", CODES) == "zh-Hant"
    assert language_match.split("fr-Xyz1", CODES) is None


def test_language_tries_the_whole_name_before_a_split() -> None:
    assert language_match.language("zh-Hans", CODES) == "zh-Hans"
    assert language_match.language("fr-CA", CODES) == "fr"
    assert language_match.language("nothing", CODES) is None


def test_plural_rules_use_the_same_names() -> None:
    assert plural_rules.categories("pt-br") == plural_rules.categories("pt_BR")
    assert plural_rules.categories("fr-CA") == plural_rules.categories("fr")
    assert plural_rules.plural_forms("sr-Latn") == plural_rules.plural_forms("sr")
