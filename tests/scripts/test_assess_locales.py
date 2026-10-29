"""Unit tests for locale files: language codes in paths and format detection."""

from __future__ import annotations

import ast
import importlib
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import android_parser
import assess_example
import assess_files
import assess_locales
import assess_stacks
import json_parser
import po_parser
import pytest
import verify_changes
import xliff_parser
import yaml_parser
from assess_helpers import Content, write_files


def use_codes(monkeypatch: pytest.MonkeyPatch, codes: Iterable[str]) -> None:
    """Make the language list a small fake one."""
    monkeypatch.setattr(assess_stacks, "LANGUAGE_CODES", frozenset(codes))


# -- language codes in a path ------------------------------------------------


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("locales/fr.json", "fr"),
        ("src/i18n/messages.fr.json", "fr"),
        ("src/i18n/messages_fr.json", "fr"),
        ("src/i18n/messages_pt_BR.json", "pt_BR"),
        ("src/i18n/pt-BR.json", "pt_BR"),
        ("src/i18n/en-US.json", "en_US"),
        ("src/i18n/es-419.json", "es_419"),
        ("src/i18n/zh-Hans.json", "zh-Hans"),
        ("src/i18n/zh_Hans.json", "zh-Hans"),
        ("src/i18n/messages.zh_CN.GB2312.po", "zh_CN.GB2312"),
        ("src/i18n/messages.az@Arab.po", "az@Arab"),
        ("src/i18n/az@arab.json", "az@Arab"),
        ("src/i18n/az.json", "az"),
        ("src/i18n/sr@latin.json", "sr@latin"),
        ("src/i18n/sr_RS@latin.json", "sr_RS@latin"),
        ("src/i18n/FR.json", "fr"),
    ],
)
def test_the_language_comes_from_the_file_name(path: str, expected: str) -> None:
    assert assess_locales.language_of(path) == expected


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("locales/fr/messages.json", "fr"),
        ("locales/pt_BR/messages.json", "pt_BR"),
        ("locales/pt-BR/messages.json", "pt_BR"),
        ("_locales/zh_CN/messages.json", "zh_CN"),
        ("locale/de/LC_MESSAGES/django.po", "de"),
        ("config/locales/it/views/home.yml", "it"),
    ],
)
def test_the_language_comes_from_the_nearest_folder(path: str, expected: str) -> None:
    assert assess_locales.language_of(path) == expected


def test_the_file_name_wins_over_a_folder_and_the_nearest_folder_wins() -> None:
    assert assess_locales.language_of("locales/de/messages.fr.json") == "fr"
    assert assess_locales.language_of("de/locales/es/messages.json") == "es"


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("app/src/main/res/values-fr/strings.xml", "fr"),
        ("app/src/main/res/values-fr-rCA/strings.xml", "fr_CA"),
        ("app/src/main/res/values-es-r419/strings.xml", "es_419"),
        ("app/src/main/res/values-zh-rTW/strings.xml", "zh_TW"),
        ("app/src/main/res/values-pt-rBR/strings.xml", "pt_BR"),
        ("app/src/main/res/values-b+sr+Latn/strings.xml", "sr@latin"),
        ("app/src/main/res/values-b+zh+Hant+TW/strings.xml", "zh-Hant"),
        ("app/src/main/res/values-iw/strings.xml", "he"),
        ("app/src/main/res/values-in/strings.xml", "id"),
        ("app/src/main/res/values-iw-rIL/strings.xml", "he_IL"),
        ("app/src/main/res/values-b+es+419/strings.xml", "es_419"),
        ("app/src/main/res/values-de-land/strings.xml", "de"),
    ],
)
def test_android_qualifiers_give_the_language(path: str, expected: str) -> None:
    assert assess_locales.language_of(path) == expected


@pytest.mark.parametrize(
    "path",
    [
        "app/src/main/res/values/strings.xml",
        "app/src/main/res/values-night/strings.xml",
        "app/src/main/res/values-land/strings.xml",
        "app/src/main/res/values-v21/strings.xml",
        "app/src/main/res/values-sw600dp/strings.xml",
    ],
)
def test_android_folders_without_a_language_give_none(path: str) -> None:
    assert assess_locales.language_of(path) is None


def test_a_script_qualifier_gives_the_list_code_when_the_list_has_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_codes(monkeypatch, ["sr", "sr-Latn", "es_419"])
    path = "app/src/main/res/values-b+sr+Latn/strings.xml"
    assert assess_locales.language_of(path) == "sr-Latn"


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("ios/App/fr.lproj/Localizable.strings", "fr"),
        ("ios/App/pt-BR.lproj/Localizable.strings", "pt_BR"),
        ("ios/App/zh-Hans.lproj/Localizable.strings", "zh-Hans"),
        ("ios/App/en.lproj/Localizable.stringsdict", "en"),
        ("ios/App/Base.lproj/Localizable.strings", None),
        ("ios/App/Localizable.strings", None),
    ],
)
def test_lproj_folders_give_the_language_and_base_gives_none(
    path: str, expected: Optional[str]
) -> None:
    assert assess_locales.language_of(path) == expected


def test_a_base_lproj_file_is_a_locale_file_without_a_language(
    tmp_path: Path,
) -> None:
    for name in ("Localizable.strings", "Localizable.stringsdict"):
        path = f"ios/App/Base.lproj/{name}"
        assert detect(tmp_path, path, "") == "STRINGS"
        assert assess_locales.language_of(path) is None
    assert detect(tmp_path, "ios/App/Base.lproj/Main.storyboard", "") is None


@pytest.mark.parametrize(
    "path",
    [
        "app.json",
        "src/app/main.json",
        "src/messages.json",
        "locales/messages.json",
        "i18n/config.yml",
        "translations/index.json",
    ],
)
def test_app_main_and_messages_are_not_language_codes(path: str) -> None:
    assert assess_locales.language_of(path) is None


def test_a_language_with_an_unlisted_region_or_script_gives_the_language() -> None:
    assert assess_locales.language_of("i18n/fr-XX.json") == "fr"
    assert assess_locales.language_of("i18n/sr-Latn.json") == "sr@latin"
    assert assess_locales.language_of("i18n/fr-Latn.json") == "fr"
    assert assess_locales.language_of("i18n/de_DE_x.json") is None
    assert assess_locales.language_of("i18n/nothing-XX.json") is None
    assert assess_locales.language_of("i18n/fr-Xyz1.json") is None


def test_a_three_digit_region_the_list_lacks_gives_the_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_codes(monkeypatch, ["fr", "es_419"])
    assert assess_locales.language_of("i18n/fr-419.json") == "fr"
    assert assess_locales.language_of("i18n/messages_fr_419.json") == "fr"
    assert assess_locales.language_of("i18n/es-419.json") == "es_419"


def test_a_name_is_read_whole_or_split() -> None:
    assert assess_locales.name_language("pt-BR") == "pt_BR"
    assert assess_locales.name_language("fr-XX") == "fr"
    assert assess_locales.name_language("fr") == "fr"
    assert assess_locales.name_language("main") is None
    assert assess_locales.name_language("") is None


# -- matching a name against the list (fake lists) ---------------------------


def test_zh_hans_and_zh_underscore_hans_give_the_lists_spelling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_codes(monkeypatch, ["zh", "zh-Hans"])
    assert assess_locales.language_of("i18n/zh-Hans.json") == "zh-Hans"
    assert assess_locales.language_of("i18n/zh_Hans.json") == "zh-Hans"
    assert assess_locales.language_of("i18n/zh-hans.json") == "zh-Hans"


def test_pt_br_gives_pt_underscore_br(monkeypatch: pytest.MonkeyPatch) -> None:
    use_codes(monkeypatch, ["pt", "pt_BR"])
    assert assess_locales.language_of("i18n/pt-BR.json") == "pt_BR"
    assert assess_locales.language_of("i18n/messages.pt-br.json") == "pt_BR"


def test_az_arab_in_any_case_gives_the_lists_spelling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_codes(monkeypatch, ["az", "az@Arab"])
    assert assess_locales.language_of("i18n/az@arab.json") == "az@Arab"
    assert assess_locales.language_of("i18n/az@Arab.json") == "az@Arab"
    assert assess_locales.language_of("i18n/messages.az@Arab.po") == "az@Arab"
    assert assess_locales.language_of("i18n/messages.az.po") == "az"


def test_a_single_blind_match_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    use_codes(monkeypatch, ["de", "de_DE"])
    assert assess_locales.language_of("i18n/de_de.json") == "de_DE"
    assert assess_locales.language_of("i18n/DE-de.json") == "de_DE"


def test_two_blind_matches_give_no_match_but_the_exact_code_still_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_codes(monkeypatch, ["xx_YY", "xx_Yy"])
    assert assess_locales.name_language("xx_yy") is None
    assert assess_locales.name_language("xx_YY") == "xx_YY"
    assert assess_locales.name_language("xx_Yy") == "xx_Yy"
    use_codes(monkeypatch, ["xx_YY", "xx-YY"])
    assert assess_locales.name_language("xx_yy") is None
    assert assess_locales.name_language("xx-YY") == "xx-YY"
    assert assess_locales.name_language("xx_YY") == "xx_YY"


def test_an_exact_match_wins_over_a_blind_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_codes(monkeypatch, ["xx_YY", "xx-yy"])
    assert assess_locales.language_of("i18n/xx_YY.json") == "xx_YY"
    assert assess_locales.language_of("i18n/xx-yy.json") == "xx-yy"


def test_the_longest_whole_segment_wins_over_a_split(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_codes(monkeypatch, ["pt", "pt_BR", "az", "az@Arab"])
    assert assess_locales.language_of("i18n/messages_pt_BR.json") == "pt_BR"
    assert assess_locales.language_of("i18n/messages.az@Arab.po") == "az@Arab"
    # Nothing matches whole, so the name is split into language and region.
    assert assess_locales.language_of("i18n/messages_pt_XX.json") == "pt"
    assert assess_locales.language_of("i18n/pt-XX.json") == "pt"


def test_a_name_that_is_not_in_the_fake_list_is_not_a_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_codes(monkeypatch, ["aa"])
    assert assess_locales.language_of("i18n/fr.json") is None
    assert assess_locales.language_of("i18n/aa.json") == "aa"


# -- format detection ---------------------------------------------------------


def detect(
    tmp_path: Path, path: str, content: Content = "", declared: bool = False
) -> Optional[str]:
    write_files(tmp_path, {path: content})
    return assess_locales.detect_format(tmp_path, path, declared=declared)


KVJSON = json.dumps(
    {
        "welcome": "Hello",
        "nav": {"home": "Home", "items": ["One", "Two"]},
        "item_one": "{{count}} item",
        "item_other": "{{count}} items",
        "limit": 3,
        "enabled": True,
    }
)

STRUCTURED = json.dumps(
    {
        "hello": {"string": "Hello", "developer_comment": "greeting"},
        "items": {"string": {"one": "{n} item", "other": "{n} items"}},
        "nested": {"deep": {"string": "Deep"}},
    }
)


def test_a_json_of_strings_is_keyvaluejson(tmp_path: Path) -> None:
    assert detect(tmp_path, "public/locales/en/translation.json", KVJSON) == (
        "KEYVALUEJSON"
    )


def test_numbers_and_booleans_beside_strings_are_allowed(tmp_path: Path) -> None:
    content = json.dumps({"a": "text", "b": 2, "c": 1.5, "d": False})
    assert detect(tmp_path, "locales/en.json", content) == "KEYVALUEJSON"


def test_a_json_with_a_string_key_in_every_leaf_object_is_structured_json(
    tmp_path: Path,
) -> None:
    assert detect(tmp_path, "locales/en.json", STRUCTURED) == "STRUCTURED_JSON"


def test_structured_json_is_told_from_keyvaluejson(tmp_path: Path) -> None:
    nested = json.dumps({"nav": {"home": "Home", "away": "Away"}})
    assert detect(tmp_path / "a", "locales/en.json", nested) == "KEYVALUEJSON"
    stray = json.dumps({"hello": {"string": "Hello"}, "bye": "Bye"})
    assert detect(tmp_path / "b", "locales/en.json", stray) == "KEYVALUEJSON"
    missing = json.dumps(
        {"hello": {"string": "Hello"}, "bye": {"text": "Bye", "other": "x"}}
    )
    assert detect(tmp_path / "c", "locales/en.json", missing) == "KEYVALUEJSON"
    not_text = json.dumps({"a": {"string": 5}})
    assert detect(tmp_path / "d", "locales/en.json", not_text) is None


def test_the_chrome_messages_file_is_chrome(tmp_path: Path) -> None:
    content = json.dumps({"appName": {"message": "My app", "description": "Name"}})
    assert detect(tmp_path, "extension/_locales/en/messages.json", content) == "CHROME"
    assert detect(tmp_path / "b", "_locales/pt_BR/messages.json", content) == "CHROME"


def test_chrome_needs_the_folder_layout_and_a_language(tmp_path: Path) -> None:
    content = json.dumps({"appName": {"message": "My app"}})
    other = detect(tmp_path / "a", "extension/_locales/en/other.json", content)
    assert other != "CHROME"
    nolang = detect(tmp_path / "b", "extension/_locales/zzzz/messages.json", content)
    assert nolang != "CHROME"
    assert detect(tmp_path / "c", "extension/locales/en/messages.json", content) != (
        "CHROME"
    )


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        "[]",
        '["a", "b"]',
        '"text"',
        "{}",
        '{"a": 1, "b": true}',
        '{"a": null, "b": "text"}',
        '{"a": {}}',
        '{"a": "x",}',
    ],
    ids=[
        "invalid",
        "empty-array",
        "array",
        "scalar",
        "empty",
        "no-strings",
        "null",
        "empty-nested",
        "trailing-comma",
    ],
)
def test_a_json_that_is_no_locale_file_is_none(tmp_path: Path, content: str) -> None:
    assert detect(tmp_path, "locales/en.json", content) is None


@pytest.mark.parametrize(
    "path",
    [
        "tsconfig.json",
        "locales/tsconfig.json",
        "tsconfig.app.json",
        "jsconfig.json",
        "package.json",
        "package-lock.json",
        "npm-shrinkwrap.json",
        "composer.json",
        "angular.json",
        "nx.json",
        "lerna.json",
        "turbo.json",
    ],
)
def test_tooling_json_is_not_a_locale_file(tmp_path: Path, path: str) -> None:
    content = json.dumps({"name": "demo", "extends": "./base", "target": "es5"})
    assert detect(tmp_path, path, content) is None


def test_a_json_that_is_too_deep_or_not_utf8_is_none(tmp_path: Path) -> None:
    deep = "[" * 5000 + "]" * 5000
    assert detect(tmp_path / "a", "locales/en.json", '{"a": ' + deep + "}") is None
    assert detect(tmp_path / "b", "locales/en.json", b'{"a": "caf\xe9"}') is None


def test_a_missing_file_is_none(tmp_path: Path) -> None:
    assert assess_locales.detect_format(tmp_path, "locales/en.json") is None


RAILS = "en:\n  hello: Hello\n  nav:\n    home: Home\n"


def test_a_yaml_rooted_at_a_language_is_yml(tmp_path: Path) -> None:
    assert detect(tmp_path / "a", "config/locales/en.yml", RAILS) == "YML"
    assert detect(tmp_path / "b", "config/locales/pt-BR.yaml", "pt-BR:\n  a: b\n") == (
        "YML"
    )
    assert detect(
        tmp_path / "c", "config/locales/zh-Hans.yml", "zh-Hans:\n  a: b\n"
    ) == ("YML")


def test_any_other_yaml_mapping_or_list_is_yaml_generic(tmp_path: Path) -> None:
    assert detect(tmp_path / "a", "i18n/en.yml", "messages:\n  hello: Hello\n") == (
        "YAML_GENERIC"
    )
    assert detect(tmp_path / "b", "i18n/en.yml", "en:\n  a: b\nfr:\n  a: c\n") == (
        "YAML_GENERIC"
    )
    assert detect(tmp_path / "c", "i18n/en.yml", "- one\n- two\n") == "YAML_GENERIC"
    assert detect(tmp_path / "d", "i18n/en.yml", "hello: Hello\nbye: Bye\n") == (
        "YAML_GENERIC"
    )


def test_a_yaml_outside_the_readers_subset_is_told_by_its_top_level_keys(
    tmp_path: Path,
) -> None:
    anchored = "en:\n  hello: &a Hello\n  bye: *a\n"
    assert detect(tmp_path / "a", "config/locales/en.yml", anchored) == "YML"
    flow = "pt-BR:\n  tags: [a, b]\n"
    assert detect(tmp_path / "b", "config/locales/pt.yml", flow) == "YML"
    generic = "app: &x\n  a: b\nother: *x\n"
    assert detect(tmp_path / "c", "i18n/app.yml", generic) == "YAML_GENERIC"
    two = "en:\n  a: &x b\nfr:\n  a: *x\n"
    assert detect(tmp_path / "d", "i18n/app.yml", two) == "YAML_GENERIC"
    quoted = '"en":\n  a: &x b\n  c: *x\n'
    assert detect(tmp_path / "e", "i18n/app.yml", quoted) == "YML"
    flow_root = "{a: b}\n"
    assert detect(tmp_path / "f", "i18n/app.yml", flow_root) == "YAML_GENERIC"
    items = "- a: &x b\n- c: *x\n"
    assert detect(tmp_path / "g", "i18n/app.yml", items) == "YAML_GENERIC"


@pytest.mark.parametrize("content", ["", "# only a comment\n", "just text\n"])
def test_a_yaml_that_is_empty_or_a_scalar_is_none(tmp_path: Path, content: str) -> None:
    assert detect(tmp_path, "i18n/en.yml", content) is None


def test_a_yaml_with_a_syntax_error_is_told_by_its_top_level_keys(
    tmp_path: Path,
) -> None:
    bad_indent = "en:\n  hello: Hello\n bye: Bye\n"
    assert detect(tmp_path / "a", "config/locales/en.yml", bad_indent) == "YML"
    tab = "pt-BR:\n\thello: Hello\n"
    assert detect(tmp_path / "b", "config/locales/pt.yml", tab) == "YML"
    duplicate = "app:\n  hello: Hello\n  hello: Bye\n"
    assert detect(tmp_path / "c", "i18n/app.yml", duplicate) == "YAML_GENERIC"
    unterminated = "app:\n  hello: 'Hello\n"
    assert detect(tmp_path / "d", "i18n/app.yml", unterminated) == "YAML_GENERIC"
    mixed = "- a\nb: c\n"
    assert detect(tmp_path / "e", "i18n/app.yml", mixed) == "YAML_GENERIC"


def test_a_json_with_a_syntax_error_is_none(tmp_path: Path) -> None:
    assert detect(tmp_path, "locales/en.json", '{"hello": "Hello",}') is None
    assert detect(tmp_path, "locales/fr.json", '{"hello": "Hello"') is None


GITAPP = (
    "git:\n"
    "  filters:\n"
    "    - filter_type: file\n"
    "      file_format: KEYVALUEJSON\n"
    "      source_file: src/locales/en.json\n"
    "      translation_files_expression: src/locales/<lang>.json\n"
)
GITAPP_TOP = (
    "filters:\n"
    "  - filter_type: file\n"
    "    file_format: KEYVALUEJSON\n"
    "    source_file: src/locales/en.json\n"
    "    translation_files_expression: src/locales/<lang>.json\n"
)


def test_gitapp_configs_are_not_locale_files(tmp_path: Path) -> None:
    assert detect(tmp_path / "a", "transifex.yml", GITAPP) is None
    assert detect(tmp_path / "b", "config/sync.yaml", GITAPP) is None
    assert detect(tmp_path / "c", "locales/sync.yml", GITAPP_TOP) is None
    anchored = GITAPP + "settings:\n  base: &x main\n  other: *x\n"
    assert detect(tmp_path / "d", "locales/sync.yml", anchored) is None


def test_an_incomplete_root_list_before_a_complete_git_list_is_not_a_locale_file(
    tmp_path: Path,
) -> None:
    text = "filters:\n  - plain\n" + GITAPP
    assert detect(tmp_path, "locales/sync.yml", text) is None


def test_transifex_yml_is_never_a_locale_file_by_name(tmp_path: Path) -> None:
    assert detect(tmp_path / "a", "transifex.yml", RAILS) is None
    assert detect(tmp_path / "b", "locales/transifex.yaml", RAILS) is None


def test_a_yaml_with_a_filters_key_that_is_not_gitapp_is_still_read(
    tmp_path: Path,
) -> None:
    content = "filters:\n  - name: a\n  - name: b\n"
    assert detect(tmp_path, "i18n/app.yml", content) == "YAML_GENERIC"


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/ci.yml",
        ".github/dependabot.yaml",
        "docker-compose.yml",
        "docker-compose.override.yaml",
        "deploy/docker-compose.prod.yml",
        "pnpm-lock.yaml",
        "yarn-lock.yaml",
        ".gitlab-ci.yml",
        ".gitlab-ci.yaml",
        "pnpm-workspace.yaml",
        "crowdin.yml",
        "crowdin.yaml",
        ".phrase.yml",
    ],
)
def test_ci_and_tooling_yaml_is_not_a_locale_file(tmp_path: Path, path: str) -> None:
    assert detect(tmp_path, path, "en:\n  hello: Hello\n") is None


def test_po_and_pot_files_are_po(tmp_path: Path) -> None:
    assert detect(tmp_path / "a", "locale/de/LC_MESSAGES/django.po", "") == "PO"
    assert detect(tmp_path / "b", "locale/django.pot", "") == "PO"
    assert detect(tmp_path / "c", "i18n/messages.az@Arab.po", "") == "PO"


def test_a_latin1_po_is_po_without_being_read(tmp_path: Path) -> None:
    po = b'msgid ""\nmsgstr "Content-Type: text/plain; charset=ISO-8859-1\\n"\n\xe9\n'
    assert detect(tmp_path, "locale/fr/LC_MESSAGES/django.po", po) == "PO"


ANDROID = '<resources>\n  <string name="app_name">App</string>\n</resources>\n'


def test_android_string_resources_are_android(tmp_path: Path) -> None:
    assert detect(tmp_path / "a", "app/src/main/res/values/strings.xml", ANDROID) == (
        "ANDROID"
    )
    assert detect(tmp_path / "b", "res/values-fr/strings.xml", ANDROID) == "ANDROID"
    assert detect(tmp_path / "c", "res/values-b+sr+Latn/strings.xml", ANDROID) == (
        "ANDROID"
    )
    plurals = '<resources><plurals name="n"><item quantity="one">x</item></plurals></resources>'
    assert detect(tmp_path / "d", "res/values/plurals.xml", plurals) == "ANDROID"
    array = (
        '<resources><string-array name="a"><item>x</item></string-array></resources>'
    )
    assert detect(tmp_path / "e", "res/values/arrays.xml", array) == "ANDROID"
    other = "res/values/other.xml"
    assert detect(tmp_path / "f", other, ANDROID) == "ANDROID"


@pytest.mark.parametrize(
    ("path", "content"),
    [
        (
            "res/values/colors.xml",
            '<resources><color name="c">#fff</color></resources>',
        ),
        ("res/values/styles.xml", '<resources><style name="s"/></resources>'),
        ("res/values/strings.xml", "<resources></resources>"),
        (
            "res/layout/main.xml",
            '<LinearLayout><TextView text="<string"/></LinearLayout>',
        ),
        ("src/strings.xml", ANDROID),
        ("res/values/strings.txt", ANDROID),
    ],
    ids=["colors", "styles", "no-strings", "layout", "outside-res", "not-xml"],
)
def test_other_android_files_are_not_locale_files(
    tmp_path: Path, path: str, content: str
) -> None:
    assert detect(tmp_path, path, content) is None


def test_xliff_files_are_xliff(tmp_path: Path) -> None:
    assert detect(tmp_path / "a", "i18n/messages.fr.xlf", "") == "XLIFF"
    assert detect(tmp_path / "b", "i18n/messages.xliff", "") == "XLIFF"


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("ios/App/fr.lproj/Localizable.strings", "STRINGS"),
        ("ios/App/fr.lproj/Localizable.stringsdict", "STRINGS"),
        ("ios/App/Localizable.xcstrings", "XCSTRINGS"),
        ("lib/l10n/app_en.arb", "ARB"),
        ("src/Resources/Strings.resx", "RESX"),
        ("src/Resources/Strings.fr.resx", "RESX"),
        ("src/main/resources/messages_fr.properties", "PROPERTIES"),
        ("src/main/resources/messages_pt_BR.properties", "PROPERTIES"),
        ("src/main/resources/messages_fr.PROPERTIES", "PROPERTIES"),
    ],
)
def test_reported_only_formats_are_named(
    tmp_path: Path, path: str, expected: str
) -> None:
    assert detect(tmp_path, path, "") == expected


@pytest.mark.parametrize(
    "path",
    [
        "src/main/resources/application.properties",
        "gradle.properties",
        "local.properties",
        "src/main/resources/messages.properties",
        # The stem alone is a code, but a `.properties` file needs `_<lang>`.
        "src/main/resources/fr.properties",
        "README.md",
        "src/app.js",
        "locales/en.txt",
        "ios/App/Info.plist",
    ],
)
def test_other_files_are_not_locale_files(tmp_path: Path, path: str) -> None:
    assert detect(tmp_path, path, "key=value\n") is None


def test_the_format_names_match_what_the_parsers_use() -> None:
    assert assess_locales.KEYVALUEJSON == json_parser.KEYVALUE
    assert assess_locales.STRUCTURED_JSON == json_parser.STRUCTURED
    assert assess_locales.YML == yaml_parser.RAILS
    assert assess_locales.YAML_GENERIC == yaml_parser.GENERIC


def test_an_upper_case_extension_is_still_detected(tmp_path: Path) -> None:
    assert detect(tmp_path / "a", "locales/en.JSON", KVJSON) == "KEYVALUEJSON"
    assert detect(tmp_path / "b", "config/locales/en.YML", RAILS) == "YML"
    assert detect(tmp_path / "c", "locale/django.PO", "") == "PO"
    assert detect(tmp_path / "d", "locales/Package.JSON", KVJSON) is None


def test_a_string_key_at_the_json_root_is_not_an_entry(tmp_path: Path) -> None:
    content = json.dumps({"string": "Hello"})
    assert detect(tmp_path / "a", "locales/en.json", content) == "KEYVALUEJSON"
    plural = json.dumps({"string": {"one": "{n} item", "other": "{n} items"}})
    assert detect(tmp_path / "b", "locales/en.json", plural) == "KEYVALUEJSON"


# -- the size cap -------------------------------------------------------------

TWO_MIB = 2 * 1024 * 1024


def sized_json(size: int) -> str:
    head, tail = '{"a": "', '"}'
    return head + "x" * (size - len(head) - len(tail)) + tail


def sized_yaml(size: int) -> str:
    head = "a: "
    return head + "x" * (size - len(head) - 1) + "\n"


def test_a_file_over_two_mebibytes_is_not_read(tmp_path: Path) -> None:
    assert assess_locales.MAX_FILE_BYTES == TWO_MIB
    over_json = sized_json(TWO_MIB + 1)
    assert detect(tmp_path / "a", "locales/en.json", over_json) is None
    over_yaml = sized_yaml(TWO_MIB + 1)
    assert detect(tmp_path / "b", "i18n/en.yml", over_yaml) is None
    over_xml = ANDROID + " " * TWO_MIB
    assert detect(tmp_path / "c", "res/values/strings.xml", over_xml) is None


def test_a_file_of_exactly_two_mebibytes_is_read(tmp_path: Path) -> None:
    exact_json = sized_json(TWO_MIB)
    assert detect(tmp_path / "a", "locales/en.json", exact_json) == "KEYVALUEJSON"
    exact_yaml = sized_yaml(TWO_MIB)
    assert detect(tmp_path / "b", "i18n/en.yml", exact_yaml) == "YAML_GENERIC"
    under = sized_json(TWO_MIB - 1)
    assert detect(tmp_path / "c", "locales/en.json", under) == "KEYVALUEJSON"


def test_the_cap_has_the_same_value_as_the_file_listing_cap() -> None:
    assert assess_locales.MAX_FILE_BYTES == assess_files.MAX_FILE_BYTES


def test_the_cap_is_taken_from_the_file_listing_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(assess_files, "MAX_FILE_BYTES", 1234)
    try:
        importlib.reload(assess_locales)
        assert assess_locales.MAX_FILE_BYTES == 1234
    finally:
        monkeypatch.undo()
        importlib.reload(assess_locales)
    assert assess_locales.MAX_FILE_BYTES == assess_files.MAX_FILE_BYTES


def test_the_cap_is_the_module_constant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(assess_locales, "MAX_FILE_BYTES", 50)
    small = '{"a": "b"}'
    assert detect(tmp_path / "a", "locales/en.json", small) == "KEYVALUEJSON"
    assert detect(tmp_path / "b", "locales/en.json", sized_json(51)) is None
    assert detect(tmp_path / "c", "locales/en.json", sized_json(50)) == "KEYVALUEJSON"
    assert detect(tmp_path / "d", "i18n/en.yml", sized_yaml(51)) is None
    assert detect(tmp_path / "e", "i18n/en.yml", sized_yaml(50)) == "YAML_GENERIC"


# -- what makes a GitApp config -----------------------------------------------


def gitapp(filters: str, under_git: bool) -> str:
    """A config whose `filters` list is `filters` (lines at list level), at the
    root or under `git:`."""
    if under_git:
        body = "".join("  " + line + "\n" for line in filters.splitlines())
        return "git:\n" + body
    return filters


FILTER_OK = (
    "filters:\n"
    "  - filter_type: file\n"
    "    source_file: src/en.json\n"
    "    translation_files_expression: src/<lang>.json\n"
)
FILTER_NO_TYPE = (
    "filters:\n"
    "  - source_file: src/en.json\n"
    "    translation_files_expression: src/<lang>.json\n"
)
FILTER_NO_EXPRESSION = "filters:\n  - filter_type: file\n    source_file: src/en.json\n"
FILTER_MIXED = (
    "filters:\n"
    "  - filter_type: file\n"
    "    translation_files_expression: src/<lang>.json\n"
    "  - filter_type: file\n"
    "    source_file: src/other.json\n"
)
FILTER_MIXED_REVERSED = (
    "filters:\n"
    "  - filter_type: file\n"
    "    source_file: src/other.json\n"
    "  - filter_type: file\n"
    "    translation_files_expression: src/<lang>.json\n"
)


@pytest.mark.parametrize("under_git", [False, True], ids=["root", "git"])
def test_a_complete_filters_list_is_a_gitapp_config(
    tmp_path: Path, under_git: bool
) -> None:
    content = gitapp(FILTER_OK, under_git)
    assert detect(tmp_path, "locales/sync.yml", content) is None


@pytest.mark.parametrize("under_git", [False, True], ids=["root", "git"])
@pytest.mark.parametrize(
    "filters",
    [
        FILTER_NO_TYPE,
        FILTER_NO_EXPRESSION,
        FILTER_MIXED,
        FILTER_MIXED_REVERSED,
        "filters: []\n",
        "filters:\n  - plain\n",
    ],
    ids=["no-type", "no-expression", "mixed", "mixed-reversed", "empty", "scalars"],
)
def test_an_incomplete_filters_list_is_not_a_gitapp_config(
    tmp_path: Path, filters: str, under_git: bool
) -> None:
    content = gitapp(filters, under_git)
    assert detect(tmp_path, "locales/sync.yml", content) == "YAML_GENERIC"


@pytest.mark.parametrize(
    "path, text",
    [
        (".eslintrc.json", '{"extends": "x"}'),
        ("manifest.json", '{"name": "App", "short_name": "A"}'),
        ("renovate.json", '{"extends": ["config:base"]}'),
        (".claude/settings.json", '{"model": "opus"}'),
        ("theme.json", '{"title": "Theme"}'),
        ("mkdocs.yml", "site_name: Docs\nnav:\n  - Home: index.md\n"),
        (".pre-commit-config.yaml", "repos:\n  - repo: x\n"),
        (".circleci/config.yml", "version: 2\njobs:\n  build: {}\n"),
    ],
)
def test_a_json_or_yaml_file_with_no_locale_signal_in_its_path_is_not_a_locale_file(
    tmp_path: Path, path: str, text: str
) -> None:
    assert detect(tmp_path, path, text) is None
    assert detect(tmp_path, path, text, declared=True) is not None


def test_a_declared_properties_base_file_needs_no_language_in_its_name(
    tmp_path: Path,
) -> None:
    assert detect(tmp_path, "messages.properties", "a=b\n") is None
    assert (
        detect(tmp_path, "messages.properties", "a=b\n", declared=True) == "PROPERTIES"
    )


def test_a_stringsdict_group_agrees_with_the_strings_format() -> None:
    assert assess_locales._agrees("STRINGSDICT", "STRINGS")
    assert assess_locales._agrees("UNICODEPROPERTIES", "PROPERTIES")
    assert not assess_locales._agrees("STRINGS", "PROPERTIES")


def test_the_line_reading_of_a_gitapp_config_needs_both_markers(
    tmp_path: Path,
) -> None:
    # A tab is a syntax error for the reader, so the lines are read instead.
    both = "\tx: 1\n" + FILTER_OK
    assert detect(tmp_path / "a", "locales/sync.yml", both) is None
    no_expression = "\tx: 1\n" + FILTER_NO_EXPRESSION
    assert detect(tmp_path / "b", "locales/sync.yml", no_expression) == "YAML_GENERIC"
    no_filters = "\tx: 1\ntranslation_files_expression: a\n"
    assert detect(tmp_path / "c", "locales/sync.yml", no_filters) == "YAML_GENERIC"


# -- the one parser dispatch --------------------------------------------------

PARSER_MODULES = (
    "json_parser",
    "yaml_parser",
    "po_parser",
    "android_parser",
    "xliff_parser",
)


def spy_parsers(
    monkeypatch: pytest.MonkeyPatch, function: str
) -> List[Tuple[str, Tuple[Any, ...]]]:
    """Replace each parser's `function` with a recorder that returns its own name."""
    calls: List[Tuple[str, Tuple[Any, ...]]] = []
    modules = {
        "json_parser": json_parser,
        "yaml_parser": yaml_parser,
        "po_parser": po_parser,
        "android_parser": android_parser,
        "xliff_parser": xliff_parser,
    }
    for name, module in modules.items():

        def fake(*args: Any, _name: str = name, **kwargs: Any) -> str:
            calls.append((_name, args + tuple(sorted(kwargs.items()))))
            return _name

        monkeypatch.setattr(module, function, fake)
    return calls


# each format, the parser it goes to, and what the parser gets besides the file
PARSER_CALLS = [
    ("KEYVALUEJSON", "json_parser", (("fmt", "KEYVALUEJSON"),)),
    ("STRUCTURED_JSON", "json_parser", (("fmt", "STRUCTURED_JSON"),)),
    ("YML", "yaml_parser", (("fmt", "YML"),)),
    ("YAML_GENERIC", "yaml_parser", (("fmt", "YAML_GENERIC"),)),
    ("PO", "po_parser", ()),
    ("ANDROID", "android_parser", (("source", True),)),
    ("XLIFF", "xliff_parser", ()),
]


@pytest.mark.parametrize(("fmt", "parser", "extra"), PARSER_CALLS)
def test_parse_file_sends_each_format_to_its_parser(
    monkeypatch: pytest.MonkeyPatch, fmt: str, parser: str, extra: Tuple[Any, ...]
) -> None:
    calls = spy_parsers(monkeypatch, "parse")
    result: Any = assess_locales.parse_file("some/file", fmt)
    assert result == parser
    assert calls == [(parser, ("some/file",) + extra)]


@pytest.mark.parametrize(("fmt", "parser", "extra"), PARSER_CALLS)
def test_parse_text_sends_each_format_to_its_parser(
    monkeypatch: pytest.MonkeyPatch, fmt: str, parser: str, extra: Tuple[Any, ...]
) -> None:
    calls = spy_parsers(monkeypatch, "parse_text")
    result: Any = assess_locales.parse_text("some text", fmt)
    assert result == parser
    assert calls == [(parser, ("some text",) + extra)]


@pytest.mark.parametrize(
    ("fmt", "parser", "extra"),
    [
        ("keyvaluejson", "json_parser", (("fmt", "KEYVALUEJSON"),)),
        ("Yaml_Generic", "yaml_parser", (("fmt", "YAML_GENERIC"),)),
        ("po", "po_parser", ()),
    ],
)
def test_parse_file_reads_a_format_written_in_any_case(
    monkeypatch: pytest.MonkeyPatch, fmt: str, parser: str, extra: Tuple[Any, ...]
) -> None:
    calls = spy_parsers(monkeypatch, "parse")
    result: Any = assess_locales.parse_file("some/file", fmt)
    assert result == parser
    assert calls == [(parser, ("some/file",) + extra)]


@pytest.mark.parametrize(
    "fmt",
    ["CHROME", "STRINGS", "XCSTRINGS", "ARB", "RESX", "PROPERTIES", "HTML", ""],
)
def test_parse_file_gives_none_for_a_format_with_no_parser(
    monkeypatch: pytest.MonkeyPatch, fmt: str
) -> None:
    calls = spy_parsers(monkeypatch, "parse")
    assert assess_locales.parse_file("some/file", fmt) is None
    assert calls == []


def test_parse_file_reads_android_source_strings(tmp_path: Path) -> None:
    write_files(
        tmp_path,
        {
            "strings.xml": "<resources>"
            '<string name="a">Hello</string>'
            '<string name="b" translatable="false">Brand</string>'
            "</resources>"
        },
    )
    parsed = assess_locales.parse_file(str(tmp_path / "strings.xml"), "ANDROID")
    assert parsed is not None
    assert [entry.key for entry in parsed] == ["a", "b"]


def imported(module: Any) -> Set[str]:
    """The names of the modules `module` imports."""
    source = Path(module.__file__).read_text(encoding="utf-8")
    return {
        alias.name
        for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in (
            node.names
            if isinstance(node, ast.Import)
            else [ast.alias(name=node.module or "")]
        )
    }


def test_verify_changes_has_no_parser_dispatch_of_its_own() -> None:
    assert imported(verify_changes).isdisjoint(PARSER_MODULES)
    assert not hasattr(verify_changes, "_FORMATS")


def test_parse_file_is_the_single_parser_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # assess_example has no dispatch of its own and imports no parser module
    assert not hasattr(assess_example, "_parse")
    assert imported(assess_example).isdisjoint(PARSER_MODULES)

    # a source file is read through assess_locales.parse_file, and only through it
    write_files(tmp_path, {"en.json": json.dumps({"greeting": "Welcome back"})})
    seen: List[Tuple[str, str]] = []
    real = assess_locales.parse_file

    def recording(path: str, fmt: str) -> Any:
        seen.append((os.path.basename(path), fmt))
        return real(path, fmt)

    monkeypatch.setattr(assess_locales, "parse_file", recording)
    found = assess_example.find_example(tmp_path, [("en.json", "KEYVALUEJSON")], [])
    assert seen == [("en.json", "KEYVALUEJSON")]
    example: Dict[str, Any] = found["example"]
    assert example["text"] == "Welcome back"
    assert example["origin"] == "locale"


# -- declared groups ----------------------------------------------------------

JSON_TEXT = json.dumps({"hello": "Hello"})
MEMBER_KEYS = ["path", "format", "language", "role", "group", "strings", "words"]
PLACEHOLDER: Dict[str, Any] = {
    "code": None,
    "status": "unknown",
    "evidence": [],
    "candidates": [],
}
SMALL_LIST = ["en", "fr", "de", "pt_BR", "zh-Hans"]


def app_entry(app_id: str = "root", path: str = ".") -> Dict[str, Any]:
    return {"id": app_id, "path": path}


def tx_group(**fields: Any) -> Dict[str, Any]:
    """A declared `.tx/config` section with every field the setups reader gives."""
    entry: Dict[str, Any] = {
        "kind": "file-based",
        "file": ".tx/config",
        "base": "",
        "section": "o:org:p:proj:r:res",
        "line": 1,
        "project": {"organization": "org", "project": "proj"},
        "file_filter": None,
        "source_file": None,
        "type": None,
        "source_lang": None,
        "lang_map": {},
        "overrides": {},
        "config_error": None,
    }
    entry.update(fields)
    return entry


def git_group(**fields: Any) -> Dict[str, Any]:
    """A declared GitApp filter with every field the setups reader gives."""
    entry: Dict[str, Any] = {
        "kind": "gitapp",
        "file": "transifex.yml",
        "index": 0,
        "filter_type": "file",
        "file_format": None,
        "source_language": None,
        "source_file": None,
        "translation_files_expression": None,
        "source_file_dir": None,
        "source_file_extension": None,
        "source_files_expression": None,
        "lang_map": {},
    }
    entry.update(fields)
    return entry


def build(
    root: Path,
    files: Iterable[str],
    configs: List[Dict[str, Any]],
    apps: Optional[List[Dict[str, Any]]] = None,
    skipped: Optional[List[Dict[str, Any]]] = None,
    generated: Optional[List[Dict[str, Any]]] = None,
    contents: Optional[Dict[str, Content]] = None,
) -> Dict[str, Any]:
    """Write `files` (JSON by default) and run `build_groups` on them."""
    names = sorted(files)
    written: Dict[str, Content] = {name: JSON_TEXT for name in names}
    written.update(contents or {})
    write_files(root, written)
    result: Dict[str, Any] = assess_locales.build_groups(
        root,
        apps if apps is not None else [app_entry()],
        names,
        {"configs": configs},
        skipped or [],
        generated or [],
    )
    return result


def only_group(result: Dict[str, Any], app_id: str = "root") -> Dict[str, Any]:
    groups: List[Dict[str, Any]] = result[app_id]["locale_groups"]
    assert len(groups) == 1
    return groups[0]


def member_rows(result: Dict[str, Any], app_id: str = "root") -> List[Tuple[Any, ...]]:
    return [
        (item["path"], item["language"], item["role"])
        for item in result[app_id]["locale_files"]
    ]


def test_declared_group_matches_file_filter(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["locales/en.json", "locales/fr.json", "locales/de.json", "src/app.js"],
        [
            tx_group(
                file_filter="locales/<lang>.json",
                source_file="locales/en.json",
                type="KEYVALUEJSON",
                source_lang="en",
            )
        ],
    )
    assert only_group(result) == {
        "pattern": "locales/<lang>.json",
        "format": "KEYVALUEJSON",
        "declared_by": {"file": ".tx/config", "section": "o:org:p:proj:r:res"},
        "lang_map": {},
        "source_language": PLACEHOLDER,
        "source_files": ["locales/en.json"],
        "targets": ["de", "fr"],
        "duplicate_languages": [],
        "missing": [],
        "strings": None,
        "words": None,
        "unparsed": False,
    }
    assert member_rows(result) == [
        ("locales/de.json", "de", "translation"),
        ("locales/en.json", "en", "source"),
        ("locales/fr.json", "fr", "translation"),
    ]
    assert result["root"]["flags"] == []
    assert result["root"]["source_language"] == PLACEHOLDER


def test_lang_map_maps_local_to_transifex_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_codes(monkeypatch, SMALL_LIST)
    mapping = {"pt_BR": "pt-br", "zh-Hans": "zh"}
    result = build(
        tmp_path,
        ["locales/en.json", "locales/pt-br.json", "locales/zh.json"],
        [
            tx_group(
                file_filter="locales/<lang>.json",
                source_file="locales/en.json",
                lang_map=mapping,
            )
        ],
    )
    group = only_group(result)
    assert group["lang_map"] == mapping
    assert group["targets"] == ["pt_BR", "zh-Hans"]
    assert member_rows(result)[1:] == [
        ("locales/pt-br.json", "pt_BR", "translation"),
        ("locales/zh.json", "zh-Hans", "translation"),
    ]


def test_lang_placeholder_stays_in_one_segment(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["locales/fr.json", "locales/sub/de.json", "locales/en/x.json"],
        [tx_group(file_filter="locales/<lang>.json")],
    )
    assert [row[0] for row in member_rows(result)] == ["locales/fr.json"]
    assert result["root"]["unmatched_locale_files"] == []

    other = build(
        tmp_path / "two",
        ["fr/messages.json", "a/fr/messages.json", "frx/messages.json"],
        [tx_group(file_filter="<lang>/messages.json")],
    )
    assert [row[0] for row in member_rows(other)] == ["fr/messages.json"]
    assert [i["path"] for i in other["root"]["unmatched_locale_files"]] == [
        "frx/messages.json"
    ]


def test_the_text_around_lang_is_literal(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["a.b/fr.json", "axb/fr.json", "a.b/fr_json"],
        [tx_group(file_filter="a.b/<lang>.json")],
    )
    assert [row[0] for row in member_rows(result)] == ["a.b/fr.json"]


def test_repeated_lang_must_agree(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["locales/fr/app_fr.json", "locales/fr/app_de.json", "locales/de/app_de.json"],
        [tx_group(file_filter="locales/<lang>/app_<lang>.json")],
    )
    assert member_rows(result) == [
        ("locales/de/app_de.json", "de", "translation"),
        ("locales/fr/app_fr.json", "fr", "translation"),
    ]
    assert result["root"]["unmatched_locale_files"] == []


def test_no_lang_is_a_single_file_group(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["i18n/fr.json", "i18n/de.json", "data/messages.json"],
        [tx_group(file_filter="i18n/fr.json")],
    )
    assert only_group(result)["pattern"] == "i18n/fr.json"
    assert member_rows(result) == [("i18n/fr.json", "fr", "translation")]

    nameless = build(
        tmp_path / "two",
        ["data/messages.json", "data/other.json"],
        [tx_group(file_filter="data/messages.json")],
    )
    assert member_rows(nameless) == [("data/messages.json", None, "unknown")]


@pytest.mark.parametrize(
    ("written", "pattern"),
    [
        ("locales\\<lang>.json", "locales/<lang>.json"),
        (".\\locales\\<lang>.json", "locales/<lang>.json"),
        ("./locales/<lang>.json", "locales/<lang>.json"),
    ],
)
def test_backslash_filter_normalised(
    tmp_path: Path, written: str, pattern: str
) -> None:
    result = build(
        tmp_path,
        ["locales/fr.json"],
        [tx_group(file_filter=written)],
    )
    assert only_group(result)["pattern"] == pattern
    assert member_rows(result) == [("locales/fr.json", "fr", "translation")]


def test_a_backslash_is_literal_when_the_filter_has_a_slash(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["locales/fr.json"],
        [tx_group(file_filter="locales/x\\<lang>.json")],
    )
    assert only_group(result)["pattern"] == "locales/x\\<lang>.json"
    assert member_rows(result) == []


def test_the_filter_resolves_from_the_config_base(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["web/locales/fr.json", "locales/de.json"],
        [
            tx_group(
                file="web/.tx/config",
                base="web",
                file_filter="./locales/<lang>.json",
            )
        ],
    )
    assert only_group(result)["pattern"] == "web/locales/<lang>.json"
    assert member_rows(result) == [("web/locales/fr.json", "fr", "translation")]


@pytest.mark.parametrize(
    "written",
    [
        "../shared/<lang>.json",
        "/abs/<lang>.json",
        "C:\\x\\<lang>.json",
        "locales/../../x/<lang>.json",
        "locales/../<lang>.json",
    ],
)
def test_dot_dot_and_absolute_filters_refused(tmp_path: Path, written: str) -> None:
    result = build(
        tmp_path / "repo",
        ["shared/fr.json", "abs/fr.json", "x/fr.json", "fr.json"],
        [tx_group(file_filter=written)],
    )
    group = only_group(result)
    assert group["pattern"] == written
    assert group["targets"] == []
    assert member_rows(result) == []
    assert result["root"]["unmatched_locale_files"] == []


def test_unknown_capture_goes_to_unmatched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_codes(monkeypatch, SMALL_LIST)
    result = build(
        tmp_path,
        ["locales/fr.json", "locales/index.json"],
        [tx_group(file_filter="locales/<lang>.json")],
    )
    assert member_rows(result) == [("locales/fr.json", "fr", "translation")]
    assert result["root"]["unmatched_locale_files"] == [
        {"path": "locales/index.json", "format": "KEYVALUEJSON", "language": None}
    ]
    assert result["root"]["flags"] == ["needs-lang-map"]


def test_a_captured_code_that_is_not_exactly_a_transifex_code_needs_a_lang_map(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_codes(monkeypatch, SMALL_LIST)
    group = tx_group(file_filter="locale/<lang>.json")
    result = build(tmp_path, ["locale/pt-br.json", "locale/pt_BR.json"], [group])
    assert member_rows(result) == [("locale/pt_BR.json", "pt_BR", "translation")]
    assert [f["path"] for f in result["root"]["unmatched_locale_files"]] == [
        "locale/pt-br.json"
    ]
    assert result["root"]["flags"] == ["needs-lang-map"]
    mapped = tx_group(file_filter="locale/<lang>.json", lang_map={"pt_BR": "pt-br"})
    result = build(tmp_path, ["locale/pt-br.json"], [mapped])
    assert member_rows(result) == [("locale/pt-br.json", "pt_BR", "translation")]
    assert result["root"]["flags"] == []


def test_the_source_language_is_never_a_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_codes(monkeypatch, SMALL_LIST)
    result = build(
        tmp_path,
        [
            "locale/django.pot",
            "locale/en/LC_MESSAGES/django.po",
            "locale/fr/LC_MESSAGES/django.po",
        ],
        [
            tx_group(
                file_filter="locale/<lang>/LC_MESSAGES/django.po",
                source_file="locale/django.pot",
                source_lang="en",
            )
        ],
        contents={
            "locale/django.pot": PO_TEXT,
            "locale/en/LC_MESSAGES/django.po": PO_TEXT,
            "locale/fr/LC_MESSAGES/django.po": PO_TEXT,
        },
    )
    assert only_group(result)["targets"] == ["fr"]


def test_override_outside_filter_is_a_member(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["locales/en.json", "custom/french.json"],
        [
            tx_group(
                file_filter="locales/<lang>.json",
                source_file="locales/en.json",
                overrides={"fr": "custom/french.json"},
            )
        ],
    )
    assert member_rows(result) == [
        ("custom/french.json", "fr", "translation"),
        ("locales/en.json", "en", "source"),
    ]
    assert only_group(result)["targets"] == ["fr"]


def test_an_override_beats_the_capture_of_the_same_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_codes(monkeypatch, SMALL_LIST)
    result = build(
        tmp_path,
        ["locales/de.json"],
        [
            tx_group(
                file_filter="locales/<lang>.json", overrides={"fr": "locales/de.json"}
            )
        ],
    )
    assert member_rows(result) == [("locales/de.json", "fr", "translation")]


def test_capture_language_lookup_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_codes(monkeypatch, SMALL_LIST)
    # 1: a lang_map local value wins over the language check ("fr" is also a code)
    # 2: an unmapped Transifex code is still a language (pt_BR next to pt_BR: pt-br)
    # 3: lookups are case-exact among the local values ("AB" is not "ab")
    result = build(
        tmp_path,
        ["l/fr.json", "l/pt_BR.json", "l/ab.json", "l/AB.json", "l/de.json"],
        [
            tx_group(
                file_filter="l/<lang>.json",
                lang_map={"zh-Hans": "fr", "pt_BR": "pt-br", "de": "ab"},
            )
        ],
    )
    assert member_rows(result) == [
        ("l/ab.json", "de", "translation"),
        ("l/de.json", "de", "translation"),
        ("l/fr.json", "zh-Hans", "translation"),
        ("l/pt_BR.json", "pt_BR", "translation"),
    ]
    assert [i["path"] for i in result["root"]["unmatched_locale_files"]] == [
        "l/AB.json"
    ]


def test_lang_map_first_key_wins(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["l/xx.json"],
        [tx_group(file_filter="l/<lang>.json", lang_map={"de": "xx", "fr": "xx"})],
    )
    assert member_rows(result) == [("l/xx.json", "de", "translation")]


def test_transifex_key_outside_list_kept_raw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_codes(monkeypatch, SMALL_LIST)
    result = build(
        tmp_path,
        ["l/loc.json"],
        [tx_group(file_filter="l/<lang>.json", lang_map={"qq": "loc"})],
    )
    assert member_rows(result) == [("l/loc.json", "qq", "translation")]
    assert only_group(result)["targets"] == ["qq"]


def test_section_without_file_filter_pattern_null(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["en.json", "fr.json", "de.json"],
        [
            tx_group(
                source_file="en.json",
                overrides={"fr": "fr.json"},
            )
        ],
    )
    group = only_group(result)
    assert group["pattern"] is None
    assert member_rows(result) == [
        ("en.json", "en", "source"),
        ("fr.json", "fr", "translation"),
    ]


def test_empty_app_list_gives_empty_result(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["locales/fr.json"],
        [tx_group(file_filter="locales/<lang>.json")],
        apps=[],
    )
    assert result == {}


def test_every_app_has_an_entry(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["web/locales/fr.json"],
        [tx_group(file_filter="web/locales/<lang>.json")],
        apps=[app_entry("web", "web"), app_entry("mobile", "mobile")],
    )
    assert set(result) == {"web", "mobile"}
    assert result["mobile"] == {
        "locale_groups": [],
        "locale_files": [],
        "unmatched_locale_files": [],
        "flags": [],
        "source_language": PLACEHOLDER,
    }


def test_group_with_no_files_owner(tmp_path: Path) -> None:
    apps = [app_entry("root", "."), app_entry("web", "web")]
    result = build(
        tmp_path,
        ["README.md"],
        [
            tx_group(
                file="web/.tx/config",
                base="web",
                file_filter="locales/<lang>.json",
            )
        ],
        apps=apps,
    )
    assert result["root"]["locale_groups"] == []
    assert len(result["web"]["locale_groups"]) == 1

    # GitApp: the root app, even when it is not the first app, else the first app
    gitapp = [git_group(translation_files_expression="locales/<lang>.json")]
    with_root = build(
        tmp_path / "two",
        ["README.md"],
        gitapp,
        apps=[app_entry("web", "web"), app_entry("root", ".")],
    )
    assert len(with_root["root"]["locale_groups"]) == 1
    assert with_root["web"]["locale_groups"] == []
    without_root = build(
        tmp_path / "three",
        ["README.md"],
        gitapp,
        apps=[app_entry("web", "web"), app_entry("mobile", "mobile")],
    )
    assert len(without_root["web"]["locale_groups"]) == 1
    assert without_root["mobile"]["locale_groups"] == []


def test_unparsed_always_present(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["a/fr.json", "b/fr.json", "c/fr.json"],
        [
            tx_group(section="r:a", file_filter="a/<lang>.json", type="KEYVALUEJSON"),
            tx_group(section="r:b", file_filter="b/<lang>.json", type="PO"),
            tx_group(section="r:c", file_filter="c/<lang>.json"),
        ],
    )
    groups = result["root"]["locale_groups"]
    assert [g["unparsed"] for g in groups] == [False, True, False]
    assert all(isinstance(g["unparsed"], bool) for g in groups)


def test_member_shape_and_order(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["l/fr.json", "l/de.json", "m/fr.json"],
        [
            tx_group(section="r:1", file_filter="m/<lang>.json", type="KEYVALUEJSON"),
            tx_group(section="r:2", file_filter="l/<lang>.json"),
        ],
    )
    items = result["root"]["locale_files"]
    assert [list(item) for item in items] == [MEMBER_KEYS] * 3
    assert [(i["path"], i["group"], i["format"]) for i in items] == [
        ("l/de.json", 1, "KEYVALUEJSON"),
        ("l/fr.json", 1, "KEYVALUEJSON"),
        ("m/fr.json", 0, "KEYVALUEJSON"),
    ]
    assert all(i["strings"] is None and i["words"] is None for i in items)


def test_format_is_the_declared_type_as_written(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["l/fr.json"],
        [tx_group(file_filter="l/<lang>.json", type="keyvaluejson")],
    )
    group = only_group(result)
    assert group["format"] == "keyvaluejson"
    assert group["unparsed"] is False
    assert result["root"]["locale_files"][0]["format"] == "keyvaluejson"


def test_format_comes_from_the_source_file_then_the_first_member(
    tmp_path: Path,
) -> None:
    po = 'msgid ""\nmsgstr ""\n\nmsgid "a"\nmsgstr "b"\n'
    result = build(
        tmp_path,
        ["po/en.po", "l/fr.json", "l/de.json", "n/x.json"],
        [
            tx_group(section="r:1", file_filter="po/<lang>.po", source_file="po/en.po"),
            tx_group(section="r:2", file_filter="l/<lang>.json"),
            tx_group(section="r:3", file_filter="empty/<lang>.json"),
        ],
        contents={"po/en.po": po},
    )
    assert [g["format"] for g in result["root"]["locale_groups"]] == [
        "PO",
        "KEYVALUEJSON",
        None,
    ]
    assert [g["unparsed"] for g in result["root"]["locale_groups"]] == [
        False,
        False,
        False,
    ]


def test_missing_order_and_gitignored_limit(tmp_path: Path) -> None:
    write_files(tmp_path, {"on_disk_ignored.json": JSON_TEXT})
    result = build(
        tmp_path,
        ["l/en.json", "l/fr.json"],
        [
            tx_group(
                file_filter="l/<lang>.json",
                source_file="l/gone-source.json",
                overrides={
                    "de": "l/gone-de.json",
                    "fr": "l/fr.json",
                    "es": "on_disk_ignored.json",
                },
            )
        ],
    )
    assert only_group(result)["missing"] == [
        "l/gone-source.json",
        "l/gone-de.json",
        "on_disk_ignored.json",
    ]


def test_missing_declared_file_listed(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["l/fr.json"],
        [tx_group(file_filter="l/<lang>.json", source_file="l/en.json")],
    )
    group = only_group(result)
    assert group["missing"] == ["l/en.json"]
    assert group["source_files"] == []
    assert member_rows(result) == [("l/fr.json", "fr", "translation")]


def test_declared_file_in_generated_excluded_is_not_missing(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["l/fr.json", "distro/de.json"],
        [
            tx_group(
                file_filter="l/<lang>.json",
                source_file="dist/sub/en.json",
                overrides={
                    "es": "dist/es.json",
                    "it": ".env",
                    "pt": "link.json",
                    "de": "distro/gone.json",
                    "nl": "build/nl.json",
                },
            )
        ],
        skipped=[
            {"path": ".env", "reason": "env-file"},
            {"path": "link.json", "reason": "symlink"},
            {"path": "build", "reason": "symlink"},
        ],
        generated=[{"path": "dist/", "reason": "build-dir", "folder": True}],
    )
    group = only_group(result)
    # a folder entry matches by prefix (`dist/` holds `dist/sub/en.json`), a
    # sibling that only shares the start of the name does not (`distro/`)
    assert group["missing"] == ["distro/gone.json", "build/nl.json"]
    assert group["source_files"] == []
    assert member_rows(result) == [("l/fr.json", "fr", "translation")]


def test_a_skipped_file_is_never_a_member(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["l/fr.json", "l/de.json"],
        [tx_group(file_filter="l/<lang>.json")],
        skipped=[{"path": "l/de.json", "reason": "symlink"}],
    )
    assert member_rows(result) == [("l/fr.json", "fr", "translation")]


def test_a_declared_env_file_is_never_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_files(tmp_path, {".env.local": "SECRET=1"})
    opened: List[str] = []
    real = Path.read_bytes

    def spy(self: Path) -> bytes:
        opened.append(str(self))
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", spy)
    result = build(
        tmp_path,
        ["l/fr.json", ".env.local"],
        [tx_group(file_filter="l/<lang>.json", source_file=".env.local")],
    )
    assert not any(".env" in name for name in opened)
    assert only_group(result)["source_files"] == []
    assert [row[0] for row in member_rows(result)] == ["l/fr.json"]


def test_refused_declared_paths_are_listed_unresolved_and_never_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    write_files(tmp_path, {"shared/en.json": JSON_TEXT, "etc/x.json": JSON_TEXT})
    opened: List[str] = []
    real_bytes = Path.read_bytes
    real_size = os.path.getsize

    def spy_bytes(self: Path) -> bytes:
        opened.append(str(self))
        return real_bytes(self)

    def spy_size(path: Any) -> int:
        opened.append(str(path))
        return real_size(path)

    monkeypatch.setattr(Path, "read_bytes", spy_bytes)
    monkeypatch.setattr(os.path, "getsize", spy_size)
    result = build(
        repo,
        ["l/fr.json"],
        [
            tx_group(
                file_filter="l/<lang>.json",
                source_file="../shared/en.json",
                overrides={
                    "de": "/etc/x.json",
                    "es": "l/absent.json",
                    "it": "C:\\x\\it.json",
                    "nl": "l/../../shared/en.json",
                },
            )
        ],
    )
    group = only_group(result)
    # the refused paths come last, as written, after the other missing ones
    assert group["missing"] == [
        "l/absent.json",
        "../shared/en.json",
        "/etc/x.json",
        "C:\\x\\it.json",
        "l/../../shared/en.json",
    ]
    assert group["source_files"] == []
    assert member_rows(result) == [("l/fr.json", "fr", "translation")]
    root = str(repo.resolve())
    assert all(str(Path(name).resolve()).startswith(root) for name in opened), opened


def test_refused_gitapp_paths_are_listed_unresolved(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["l/fr.json"],
        [
            git_group(
                translation_files_expression="l/<lang>.json",
                source_file="./../shared/en.json",
            ),
            git_group(
                index=1,
                translation_files_expression="./m/../<lang>.json",
                source_file="a/../../en.json",
            ),
        ],
    )
    first, second = result["root"]["locale_groups"]
    assert first["missing"] == ["./../shared/en.json"]
    assert first["source_files"] == []
    assert second["pattern"] == "./m/../<lang>.json"
    assert second["missing"] == ["a/../../en.json"]
    assert member_rows(result) == [("l/fr.json", "fr", "translation")]


def test_declared_paths_follow_the_config_path_rules(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["web/l/en.json", "web/l/fr.json", "web/l/de.json"],
        [
            tx_group(
                file="web/.tx/config",
                base="web",
                source_file=".\\l\\en.json",
                overrides={"fr": "./l/fr.json", "de": "l\\de.json"},
            )
        ],
    )
    group = only_group(result)
    assert group["missing"] == []
    assert group["source_files"] == ["web/l/en.json"]
    assert member_rows(result) == [
        ("web/l/de.json", "de", "translation"),
        ("web/l/en.json", "en", "source"),
        ("web/l/fr.json", "fr", "translation"),
    ]


def test_gitapp_paths_strip_leading_dot_slash_and_slash(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["l/en.json", "l/fr.json", ".github/fr.json", "n/de.json"],
        [
            git_group(
                index=0,
                translation_files_expression="./l/<lang>.json",
                source_file="/l/en.json",
            ),
            git_group(
                index=1,
                translation_files_expression="/n/<lang>.json",
                source_file="./n/en.json",
            ),
            git_group(index=2, translation_files_expression=".github/<lang>.json"),
        ],
    )
    first, second, third = result["root"]["locale_groups"]
    assert first["pattern"] == "l/<lang>.json"
    assert first["source_files"] == ["l/en.json"]
    assert second["pattern"] == "n/<lang>.json"
    assert second["missing"] == ["n/en.json"]
    assert third["pattern"] == ".github/<lang>.json"
    assert [row[0] for row in member_rows(result)] == [
        ".github/fr.json",
        "l/en.json",
        "l/fr.json",
        "n/de.json",
    ]


def test_gitapp_filter_group(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    use_codes(monkeypatch, SMALL_LIST)
    mapping = {"pt_BR": "pt-br"}
    result = build(
        tmp_path,
        ["l/en.json", "l/pt-br.json", "l/de.json"],
        [
            git_group(
                index=2,
                file_format="KEYVALUEJSON",
                source_language="en",
                source_file="l/en.json",
                translation_files_expression="l/<lang>.json",
                lang_map=mapping,
            )
        ],
    )
    group = only_group(result)
    assert group["pattern"] == "l/<lang>.json"
    assert group["format"] == "KEYVALUEJSON"
    assert group["declared_by"] == {"file": "transifex.yml", "filter": 2}
    assert group["lang_map"] == mapping
    assert group["source_files"] == ["l/en.json"]
    assert group["targets"] == ["de", "pt_BR"]


def test_dir_and_dynamic_filters_declare_a_group_without_matching(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["l/fr/x.json", "l/de/x.json", "l/other.json"],
        [
            git_group(
                index=0,
                filter_type="dir",
                translation_files_expression="l/<lang>/x.json",
            ),
            git_group(
                index=1,
                filter_type="dynamic",
                translation_files_expression="l/<lang>/",
            ),
            git_group(
                index=2,
                filter_type="dir",
                translation_files_expression="l/other.json",
            ),
            git_group(
                index=3,
                filter_type="dynamic",
                translation_files_expression="l/",
            ),
        ],
    )
    groups = result["root"]["locale_groups"]
    assert [g["pattern"] for g in groups] == [
        "l/<lang>/x.json",
        "l/<lang>/",
        "l/other.json",
        "l/",
    ]
    assert [g["targets"] for g in groups] == [["de", "fr"], [], [], []]
    assert [row[0] for row in member_rows(result)] == ["l/de/x.json", "l/fr/x.json"]


def test_a_gitapp_file_filter_without_lang_is_a_single_file_group(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["l/fr.json", "l/de.json"],
        [git_group(translation_files_expression="l/fr.json")],
    )
    assert member_rows(result) == [("l/fr.json", "fr", "translation")]


def test_gitapp_filter_with_no_expression_is_a_pattern_free_group(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["l/en.json", "l/fr.json"],
        [git_group(source_file="l/en.json", source_language="en")],
    )
    group = only_group(result)
    assert group["pattern"] is None
    assert member_rows(result) == [("l/en.json", "en", "source")]


def test_malformed_config_declares_no_groups(tmp_path: Path) -> None:
    import assess_setups

    files = {".tx/config": "[main\nthis is not a config", "l/fr.json": JSON_TEXT}
    write_files(tmp_path, files)
    names = sorted(files)
    found = assess_setups.find_setups(tmp_path, names, [app_entry()], {"root": {}})
    declared = assess_setups.declared_sources(tmp_path, found["setups"])
    result = assess_locales.build_groups(
        tmp_path, [app_entry()], names, declared, [], []
    )
    assert declared == {"configs": []}
    assert result["root"]["locale_groups"] == []
    assert result["root"]["locale_files"] == []
    assert result["root"]["flags"] == []


def test_a_real_config_flows_through_the_setups_reader(tmp_path: Path) -> None:
    import assess_setups

    config = (
        "[main]\nhost = https://app.transifex.com\n\n"
        "[o:acme:p:web:r:ui]\n"
        "file_filter = locales/<lang>.json\n"
        "source_file = locales/en.json\n"
        "source_lang = en\n"
        "type = KEYVALUEJSON\n"
        "lang_map = pt_BR: pt-br\n"
        "trans.de = custom/de.json\n"
    )
    files = {
        "web/.tx/config": config,
        "web/locales/en.json": JSON_TEXT,
        "web/locales/pt-br.json": JSON_TEXT,
        "web/custom/de.json": JSON_TEXT,
    }
    write_files(tmp_path, files)
    names = sorted(files)
    apps = [app_entry("web", "web")]
    found = assess_setups.find_setups(tmp_path, names, apps, {"web": {}})
    declared = assess_setups.declared_sources(tmp_path, found["setups"])
    result = assess_locales.build_groups(tmp_path, apps, names, declared, [], [])
    group = only_group(result, "web")
    assert group["pattern"] == "web/locales/<lang>.json"
    assert group["lang_map"] == {"pt_BR": "pt-br"}
    assert group["source_files"] == ["web/locales/en.json"]
    assert group["targets"] == ["de", "pt_BR"]
    assert group["missing"] == []
    assert group["declared_by"] == {
        "file": "web/.tx/config",
        "section": "o:acme:p:web:r:ui",
    }


@pytest.mark.parametrize(
    ("declared_type", "file_name", "unparsed"),
    [
        ("KEYVALUEJSON", "l/fr.json", False),
        ("keyvaluejson", "l/fr.json", False),
        ("STRUCTURED_JSON", "l/fr.json", True),
        ("PO", "l/fr.json", True),
        ("HTML", "l/fr.json", True),
        ("YML", "l/fr.yml", False),
        ("yml", "l/fr.yml", False),
        ("YAML_GENERIC", "l/fr.yml", False),
    ],
)
def test_declared_type_kept_and_unparsed(
    tmp_path: Path, declared_type: str, file_name: str, unparsed: bool
) -> None:
    ext = file_name.rsplit(".", 1)[1]
    text = "fr:\n  a: b\n" if ext == "yml" else JSON_TEXT
    result = build(
        tmp_path,
        [file_name],
        [tx_group(file_filter=f"l/<lang>.{ext}", type=declared_type)],
        contents={file_name: text},
    )
    group = only_group(result)
    assert group["format"] == declared_type
    assert group["unparsed"] is unparsed


def test_yaml_generic_declared_over_a_rails_file_agrees(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["l/fr.yml"],
        [tx_group(file_filter="l/<lang>.yml", type="YAML_GENERIC")],
        contents={"l/fr.yml": "fr:\n  a: b\n"},
    )
    assert only_group(result)["unparsed"] is False
    other = build(
        tmp_path / "two",
        ["l/fr.yml"],
        [tx_group(file_filter="l/<lang>.yml", type="YML")],
        contents={"l/fr.yml": "a: b\nc: d\n"},
    )
    assert only_group(other)["unparsed"] is False


def test_unparsed_is_true_when_there_is_nothing_to_compare(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["README.md"],
        [
            tx_group(section="r:1", file_filter="l/<lang>.json", type="KEYVALUEJSON"),
            tx_group(section="r:2", file_filter="l/<lang>.json"),
            tx_group(section="r:3", file_filter="m/<lang>.txt", type="PO"),
        ],
    )
    groups = result["root"]["locale_groups"]
    assert [g["unparsed"] for g in groups] == [True, False, True]
    assert [g["format"] for g in groups] == ["KEYVALUEJSON", None, "PO"]


def test_unparsed_is_true_when_the_file_is_no_locale_file(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["l/fr.json"],
        [tx_group(file_filter="l/<lang>.json", type="KEYVALUEJSON")],
        contents={"l/fr.json": "{ not json"},
    )
    assert only_group(result)["unparsed"] is True


def test_declared_source_file_with_unknown_capture_stays_a_member(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_codes(monkeypatch, SMALL_LIST)
    result = build(
        tmp_path,
        ["l/index.json", "l/fr.json", "i18n/de/base.json"],
        [
            tx_group(
                section="r:1",
                file_filter="l/<lang>.json",
                source_file="l/index.json",
                source_lang="en",
            ),
            tx_group(
                section="r:2",
                file_filter="other/<lang>.json",
                source_file="i18n/de/base.json",
                source_lang="zz",
            ),
        ],
    )
    first, second = result["root"]["locale_groups"]
    assert first["source_files"] == ["l/index.json"]
    assert second["source_files"] == ["i18n/de/base.json"]
    assert member_rows(result) == [
        ("i18n/de/base.json", "de", "source"),
        ("l/fr.json", "fr", "translation"),
        ("l/index.json", "en", "source"),
    ]
    assert result["root"]["unmatched_locale_files"] == []


def test_a_source_file_takes_a_valid_capture_before_source_lang(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_codes(monkeypatch, SMALL_LIST)
    result = build(
        tmp_path,
        ["l/de.json"],
        [
            tx_group(
                file_filter="l/<lang>.json",
                source_file="l/de.json",
                source_lang="en",
            )
        ],
    )
    assert member_rows(result) == [("l/de.json", "de", "source")]


def test_a_source_file_without_any_language_stays_a_source_member(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["data/base.json"],
        [tx_group(source_file="data/base.json")],
    )
    assert member_rows(result) == [("data/base.json", None, "source")]


def test_override_with_a_key_that_is_no_transifex_code_needs_a_lang_map(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_codes(monkeypatch, SMALL_LIST)
    result = build(
        tmp_path,
        ["o/a.json", "o/b.json", "o/c.json", "o/d.json"],
        [
            tx_group(
                overrides={
                    "zz": "o/a.json",
                    "pt-br": "o/b.json",
                    "fr": "o/c.json",
                    "FR-CA": "o/d.json",
                },
                lang_map={"pt_BR": "pt-br"},
            )
        ],
    )
    assert member_rows(result) == [
        ("o/b.json", "pt_BR", "translation"),
        ("o/c.json", "fr", "translation"),
    ]
    assert [f["path"] for f in result["root"]["unmatched_locale_files"]] == [
        "o/a.json",
        "o/d.json",
    ]
    assert result["root"]["flags"] == ["needs-lang-map"]


def test_a_gitapp_file_filter_with_a_folder_expression_puts_the_source_name_in_it(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["locale/en/app.json", "locale/fr/app.json", "locale/de/other.json"],
        [
            git_group(
                source_file="locale/en/app.json",
                source_language="en",
                translation_files_expression="locale/<lang>/",
            )
        ],
    )
    assert member_rows(result) == [
        ("locale/en/app.json", "en", "source"),
        ("locale/fr/app.json", "fr", "translation"),
    ]
    assert only_group(result)["targets"] == ["fr"]


def test_a_gitapp_dir_filter_builds_each_translation_from_its_source(
    tmp_path: Path,
) -> None:
    files = [
        "locale/en/a.json",
        "locale/en/sub/b.json",
        "locale/fr/a.json",
        "locale/fr/sub/b.json",
        "locale/de/sub/b.json",
        "locale/de/unrelated.json",
        "locale/en/notes.txt",
    ]
    result = build(
        tmp_path,
        files,
        [
            git_group(
                filter_type="dir",
                source_language="en",
                source_file_dir="locale/en/",
                source_file_extension="json",
                translation_files_expression="locale/<lang>/",
            )
        ],
    )
    assert member_rows(result) == [
        ("locale/de/sub/b.json", "de", "translation"),
        ("locale/en/a.json", "en", "source"),
        ("locale/en/sub/b.json", "en", "source"),
        ("locale/fr/a.json", "fr", "translation"),
        ("locale/fr/sub/b.json", "fr", "translation"),
    ]
    assert only_group(result)["targets"] == ["de", "fr"]


def test_a_gitapp_po_dir_filter_turns_a_pot_source_into_a_po_translation(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["po/en/messages.pot", "po/fr/messages.po"],
        [
            git_group(
                filter_type="dir",
                file_format="PO",
                source_language="en",
                source_file_dir="po/en",
                source_file_extension="po",
                translation_files_expression="po/<lang>",
            )
        ],
        contents={"po/en/messages.pot": PO_TEXT, "po/fr/messages.po": PO_TEXT},
    )
    assert member_rows(result) == [
        ("po/en/messages.pot", "en", "source"),
        ("po/fr/messages.po", "fr", "translation"),
    ]


def test_a_gitapp_dynamic_filter_carries_dir_and_file_to_the_translation(
    tmp_path: Path,
) -> None:
    files = [
        "pages/en/home/strings.json",
        "pages/en/about/strings.json",
        "pages/fr/home/strings.json",
        "pages/fr/other/strings.json",
    ]
    result = build(
        tmp_path,
        files,
        [
            git_group(
                filter_type="dynamic",
                source_language="en",
                source_files_expression="pages/en/<dir>/<file>.json",
                translation_files_expression="pages/<lang>/<dir>/<file>.json",
            )
        ],
    )
    assert member_rows(result) == [
        ("pages/en/about/strings.json", "en", "source"),
        ("pages/en/home/strings.json", "en", "source"),
        ("pages/fr/home/strings.json", "fr", "translation"),
    ]
    assert only_group(result)["targets"] == ["fr"]


def test_a_file_with_an_unknown_capture_is_claimed_by_its_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_codes(monkeypatch, SMALL_LIST)
    result = build(
        tmp_path,
        ["l/fr.json", "l/index.json"],
        [
            tx_group(section="r:1", file_filter="l/<lang>.json"),
            tx_group(section="r:2", file_filter="l/index.json"),
        ],
    )
    first, second = result["root"]["locale_groups"]
    assert second["targets"] == []
    assert member_rows(result) == [("l/fr.json", "fr", "translation")]
    assert result["root"]["unmatched_locale_files"] == [
        {"path": "l/index.json", "format": "KEYVALUEJSON", "language": None}
    ]


def test_first_declaration_wins_an_overlap(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["l/fr.json", "l/de.json", "l/it.json"],
        [
            tx_group(section="r:one", file_filter="l/<lang>.json"),
            tx_group(section="r:two", file_filter="l/<lang>.json"),
            tx_group(section="r:three", file_filter="l/it.json"),
        ],
    )
    groups = result["root"]["locale_groups"]
    assert [g["targets"] for g in groups] == [["de", "fr", "it"], [], []]
    assert {item["group"] for item in result["root"]["locale_files"]} == {0}


def test_a_declared_file_belongs_to_the_first_group_that_holds_it(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["l/en.json", "l/fr.json"],
        [
            tx_group(section="r:one", file_filter="l/<lang>.json"),
            tx_group(section="r:two", source_file="l/en.json"),
        ],
    )
    first, second = result["root"]["locale_groups"]
    assert first["targets"] == ["en", "fr"]
    assert second["source_files"] == []
    assert second["missing"] == []


def test_groups_are_sorted_tx_config_before_gitapp(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["a/fr.json", "b/fr.json", "c/fr.json", "d/fr.json", "e/fr.json"],
        [
            git_group(file="b.yml", translation_files_expression="e/<lang>.json"),
            git_group(file="a.yml", translation_files_expression="d/<lang>.json"),
            tx_group(
                file="z/.tx/config",
                base="z",
                section="r:z",
                file_filter="../c/<lang>.json",
            ),
            tx_group(section="r:2", file_filter="b/<lang>.json"),
            tx_group(section="r:1", file_filter="a/<lang>.json"),
        ],
    )
    groups = result["root"]["locale_groups"]
    assert [(g["declared_by"]["file"], g["pattern"]) for g in groups] == [
        (".tx/config", "b/<lang>.json"),
        (".tx/config", "a/<lang>.json"),
        ("z/.tx/config", "../c/<lang>.json"),
        ("a.yml", "d/<lang>.json"),
        ("b.yml", "e/<lang>.json"),
    ]
    assert [i["group"] for i in result["root"]["locale_files"]] == [1, 0, 3, 4]


def test_group_attaches_to_app_of_source_file(tmp_path: Path) -> None:
    apps = [app_entry("root", "."), app_entry("web", "web"), app_entry("m", "m")]
    result = build(
        tmp_path,
        ["web/l/fr.json", "m/l/fr.json"],
        [
            tx_group(
                file_filter="<x>",
                source_file="web/l/en.json",
                overrides={"fr": "m/l/fr.json"},
            )
        ],
        apps=apps,
    )
    # the source file is missing on disk, but its path alone names the owner
    assert result["root"]["locale_groups"] == []
    assert result["m"]["locale_groups"] == []
    group = only_group(result, "web")
    assert group["missing"] == ["web/l/en.json"]
    # the group keeps the files of other apps, listed with the owner
    assert [row[0] for row in member_rows(result, "web")] == ["m/l/fr.json"]


def test_group_attaches_to_app_of_its_first_member(tmp_path: Path) -> None:
    apps = [app_entry("root", "."), app_entry("web", "web"), app_entry("m", "m")]
    result = build(
        tmp_path,
        ["web/l/fr.json", "m/l/de.json", "m/l/es.json"],
        [
            tx_group(section="r:1", file_filter="m/l/<lang>.json"),
            tx_group(
                section="r:2",
                overrides={"fr": "web/l/fr.json", "de": "m/l/de2.json"},
            ),
            tx_group(
                section="r:3",
                file_filter="web/<lang>.json",
                overrides={"it": "m/zz.json", "pt": "web/l/pt.json"},
            ),
        ],
        apps=apps,
    )
    assert len(result["m"]["locale_groups"]) == 1
    # the first member in path order decides: "web/l/fr.json"
    assert len(result["web"]["locale_groups"]) == 1
    assert result["web"]["locale_groups"][0]["declared_by"]["section"] == "r:2"
    # r:3 has no existing member and no source file: the app owning the config
    assert [g["declared_by"]["section"] for g in result["root"]["locale_groups"]] == [
        "r:3"
    ]


def test_first_member_in_path_order_includes_overrides(tmp_path: Path) -> None:
    apps = [app_entry("root", "."), app_entry("web", "web"), app_entry("a", "a")]
    result = build(
        tmp_path,
        ["web/l/fr.json", "a/x.json"],
        [
            tx_group(
                file_filter="web/l/<lang>.json",
                overrides={"de": "a/x.json"},
            )
        ],
        apps=apps,
    )
    assert only_group(result, "a")["declared_by"]["section"] == "o:org:p:proj:r:res"


def test_file_under_no_app_goes_to_root_app_else_first_app(tmp_path: Path) -> None:
    group = tx_group(source_file="docs/en.json")
    without_root = build(
        tmp_path / "one",
        ["docs/en.json"],
        [group],
        apps=[app_entry("web", "web"), app_entry("m", "m")],
    )
    assert len(without_root["web"]["locale_groups"]) == 1
    assert without_root["m"]["locale_groups"] == []
    with_root = build(
        tmp_path / "two",
        ["docs/en.json"],
        [group],
        apps=[app_entry("web", "web"), app_entry("root", ".")],
    )
    assert len(with_root["root"]["locale_groups"]) == 1
    assert with_root["web"]["locale_groups"] == []
    member_only = build(
        tmp_path / "three",
        ["docs/fr.json"],
        [tx_group(file_filter="docs/<lang>.json")],
        apps=[app_entry("web", "web"), app_entry("m", "m")],
    )
    assert len(member_only["web"]["locale_groups"]) == 1


def test_app_level_lists_are_sorted_and_the_unmatched_item_shape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_codes(monkeypatch, SMALL_LIST)
    result = build(
        tmp_path,
        [
            "b/fr.json",
            "b/zz.json",
            "a/fr.json",
            "a/yy.json",
            "c/fr.json",
        ],
        [
            tx_group(section="r:1", file_filter="b/<lang>.json"),
            tx_group(section="r:2", file_filter="a/<lang>.json", type="keyvaluejson"),
        ],
    )
    root = result["root"]
    assert [i["path"] for i in root["locale_files"]] == ["a/fr.json", "b/fr.json"]
    assert [(i["path"], i["group"]) for i in root["locale_files"]] == [
        ("a/fr.json", 1),
        ("b/fr.json", 0),
    ]
    assert root["unmatched_locale_files"] == [
        {"path": "a/yy.json", "format": "keyvaluejson", "language": None},
        {"path": "b/zz.json", "format": "KEYVALUEJSON", "language": None},
    ]
    assert [list(i) for i in root["unmatched_locale_files"]] == [
        ["path", "format", "language"]
    ] * 2


def test_source_files_and_targets(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["po/fr.pot", "po/en.pot", "x/a.json", "x/b.json", "x/c.json", "x/d.json"],
        [
            tx_group(section="r:1", file_filter="po/<lang>.pot"),
            tx_group(
                section="r:2",
                lang_map={"de": "aa", "fr": "bb"},
                overrides={"aa": "x/a.json", "bb": "x/b.json", "de": "x/d.json"},
                source_file="x/c.json",
            ),
        ],
    )
    first, second = result["root"]["locale_groups"]
    assert first["source_files"] == ["po/en.pot", "po/fr.pot"]
    assert first["targets"] == []
    assert second["source_files"] == ["x/c.json"]
    # two local codes may map to one Transifex code: the language shows once
    assert second["targets"] == ["de", "fr"]
    assert member_rows(result) == [
        ("po/en.pot", "en", "source"),
        ("po/fr.pot", "fr", "source"),
        ("x/a.json", "de", "translation"),
        ("x/b.json", "fr", "translation"),
        ("x/c.json", None, "source"),
        ("x/d.json", "de", "translation"),
    ]


def test_targets_list_a_shared_language_once(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["x/a.json", "x/b.json"],
        [
            tx_group(
                lang_map={"de": "aa"},
                overrides={"aa": "x/a.json", "de": "x/b.json"},
            )
        ],
    )
    assert only_group(result)["targets"] == ["de"]
    assert [i["language"] for i in result["root"]["locale_files"]] == ["de", "de"]


def test_all_declared_groups_raise_only_the_lang_map_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_codes(monkeypatch, SMALL_LIST)
    result = build(
        tmp_path,
        ["a/fr.json", "a/oops.json", "b/fr.po", "c/fr.json", "c/x.json"],
        [
            tx_group(section="r:1", file_filter="a/<lang>.json"),
            tx_group(section="r:2", file_filter="b/<lang>.po"),
            tx_group(section="r:3", file_filter="c/<lang>.json"),
        ],
        contents={"b/fr.po": 'msgid ""\nmsgstr ""\n'},
    )
    assert result["root"]["flags"] == ["needs-lang-map"]
    assert len(result["root"]["unmatched_locale_files"]) == 2


# -- declared type reference and the format of a group without a type --------

PO_TEXT = 'msgid ""\nmsgstr ""\n\nmsgid "a"\nmsgstr "b"\n'


def mixed_formats(
    root: Path, declared_type: Optional[str], source: bool = True
) -> Dict[str, Any]:
    """A group whose source file (a .po) differs in format from the first member.

    In path order the members are `l/de.json` (key-value JSON), `l/fr.json` and,
    when there is a source, `z/en.po` (PO), so the first member is not the source.
    """
    paths = ["l/de.json", "l/fr.json"] + (["z/en.po"] if source else [])
    return build(
        root,
        paths,
        [
            tx_group(
                file_filter="l/<lang>.json",
                source_file="z/en.po" if source else None,
                type=declared_type,
            )
        ],
        contents={"z/en.po": PO_TEXT},
    )


def test_a_declared_type_is_compared_with_the_source_file(tmp_path: Path) -> None:
    group = only_group(mixed_formats(tmp_path, "PO"))
    assert group["unparsed"] is False
    assert group["format"] == "PO"


def test_a_declared_type_the_first_member_alone_matches_is_unparsed(
    tmp_path: Path,
) -> None:
    group = only_group(mixed_formats(tmp_path, "keyvaluejson"))
    assert group["unparsed"] is True
    assert group["format"] == "keyvaluejson"


def test_a_declared_type_with_an_undetectable_source_is_unparsed(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["l/de.json", "l/fr.json", "z/en.txt"],
        [
            tx_group(
                file_filter="l/<lang>.json",
                source_file="z/en.txt",
                type="KEYVALUEJSON",
            )
        ],
        contents={"z/en.txt": "plain words"},
    )
    assert only_group(result)["unparsed"] is True


def test_a_declared_type_without_a_source_is_compared_with_the_first_member(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["a/de.po", "l/fr.json"],
        [
            tx_group(
                section="r:1",
                file_filter="l/<lang>.json",
                overrides={"de": "a/de.po"},
                type="PO",
            ),
        ],
        contents={"a/de.po": PO_TEXT},
    )
    assert only_group(result)["unparsed"] is False
    other = build(
        tmp_path / "two",
        ["a/de.po", "l/fr.json"],
        [
            tx_group(
                file_filter="l/<lang>.json",
                overrides={"de": "a/de.po"},
                type="KEYVALUEJSON",
            ),
        ],
        contents={"a/de.po": PO_TEXT},
    )
    assert only_group(other)["unparsed"] is True


def test_without_a_type_the_format_is_the_source_files(tmp_path: Path) -> None:
    group = only_group(mixed_formats(tmp_path, None))
    assert group["format"] == "PO"
    assert group["unparsed"] is False


def test_without_a_type_or_source_the_format_is_the_first_members(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["a/de.po", "l/fr.json"],
        [tx_group(file_filter="l/<lang>.json", overrides={"de": "a/de.po"})],
        contents={"a/de.po": PO_TEXT},
    )
    group = only_group(result)
    assert group["format"] == "PO"
    assert group["unparsed"] is False


def test_without_a_type_only_the_first_member_is_tried(tmp_path: Path) -> None:
    result = build(
        tmp_path,
        ["a/de.txt", "l/fr.json"],
        [tx_group(file_filter="l/<lang>.json", overrides={"de": "a/de.txt"})],
        contents={"a/de.txt": "plain words"},
    )
    group = only_group(result)
    assert [row[0] for row in member_rows(result)] == ["a/de.txt", "l/fr.json"]
    assert group["format"] is None
    assert group["unparsed"] is False
    assert [i["format"] for i in result["root"]["locale_files"]] == [None, None]


def test_without_a_type_an_undetectable_source_gives_no_format(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["l/de.json", "z/en.txt"],
        [
            tx_group(
                file_filter="l/<lang>.json",
                source_file="z/en.txt",
            )
        ],
        contents={"z/en.txt": "plain words"},
    )
    assert only_group(result)["format"] is None


@pytest.mark.parametrize("declared", [None, "KEYVALUEJSON"])
@pytest.mark.parametrize("where", ["claimed", "excluded"])
def test_a_source_that_is_not_a_member_leaves_the_format_to_the_first_member(
    tmp_path: Path, where: str, declared: Optional[str]
) -> None:
    source = "l/en.json" if where == "claimed" else "dist/en.json"
    groups = [tx_group(section="r:one", file_filter="l/<lang>.json")]
    if where == "excluded":
        groups = []
    typed = {} if declared is None else {"type": declared}
    groups.append(
        tx_group(
            section="r:two", file_filter="m/<lang>.po", source_file=source, **typed
        )
    )
    result = build(
        tmp_path,
        ["l/en.json", "dist/en.json", "m/fr.po"],
        groups,
        contents={"m/fr.po": PO_TEXT},
        generated=[{"path": "dist/", "reason": "build-dir", "folder": True}],
    )
    group = result["root"]["locale_groups"][-1]
    assert group["source_files"] == []
    assert group["missing"] == []
    # the source is on disk but not a member, so the first member decides
    assert group["format"] == (declared or "PO")
    assert group["unparsed"] is (declared is not None)


# -- GitApp paths keep a backslash ---------------------------------------------


def test_a_gitapp_backslash_is_kept_and_a_config_one_is_converted(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["m/en.json", "l/en.json", "l/fr.json"],
        [
            tx_group(file_filter="m/<lang>.json", source_file="m\\en.json"),
            git_group(
                translation_files_expression="l\\<lang>.json",
                source_file="l\\en.json",
            ),
        ],
    )
    config, gitapp = result["root"]["locale_groups"]
    assert config["source_files"] == ["m/en.json"]
    assert config["missing"] == []
    assert gitapp["pattern"] == "l\\<lang>.json"
    assert gitapp["missing"] == ["l\\en.json"]
    assert gitapp["source_files"] == []
    assert gitapp["targets"] == []
    assert member_rows(result) == [("m/en.json", "en", "source")]


# -- skipped and generated folder entries --------------------------------------


def test_a_folder_entry_matches_by_prefix_with_the_flag_or_the_slash_alone(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["l/fr.json"],
        [
            tx_group(
                file_filter="l/<lang>.json",
                overrides={
                    "de": "flag/x.json",
                    "es": "slash/x.json",
                    "it": "flagged/x.json",
                    "nl": "slashed/x.json",
                    "pt": "exact/x.json",
                },
            )
        ],
        skipped=[{"path": "flag", "reason": "symlink", "folder": True}],
        generated=[
            {"path": "slash/", "reason": "build-dir"},
            {"path": "exact", "reason": "symlink"},
        ],
    )
    assert only_group(result)["missing"] == [
        "flagged/x.json",
        "slashed/x.json",
        "exact/x.json",
    ]


# -- overrides and capture -----------------------------------------------------


def test_an_override_with_an_unknown_capture_stays_a_member(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_codes(monkeypatch, SMALL_LIST)
    result = build(
        tmp_path,
        ["l/fr.json", "l/index.json"],
        [tx_group(file_filter="l/<lang>.json", overrides={"de": "l/index.json"})],
    )
    assert member_rows(result) == [
        ("l/fr.json", "fr", "translation"),
        ("l/index.json", "de", "translation"),
    ]
    assert result["root"]["unmatched_locale_files"] == []


# -- odd segments and path forms -------------------------------------------------


def test_empty_and_dot_segments_inside_a_declared_path_are_dropped(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["a/b/en.json", "a/b/fr.json", "c/d/en.json", "c/d/de.json"],
        [
            tx_group(
                section="r:1",
                file_filter="a//b/<lang>.json",
                source_file="a/./b//en.json",
                overrides={"fr": "a//b/./fr.json"},
            ),
            git_group(
                translation_files_expression="c/./d//<lang>.json",
                source_file="c//d/./en.json",
            ),
        ],
    )
    first, second = result["root"]["locale_groups"]
    assert first["pattern"] == "a/b/<lang>.json"
    assert first["missing"] == []
    assert first["source_files"] == ["a/b/en.json"]
    assert second["pattern"] == "c/d/<lang>.json"
    assert second["missing"] == []
    assert second["source_files"] == ["c/d/en.json"]
    assert member_rows(result) == [
        ("a/b/en.json", "en", "source"),
        ("a/b/fr.json", "fr", "translation"),
        ("c/d/de.json", "de", "translation"),
        ("c/d/en.json", "en", "source"),
    ]


def test_a_leading_backslash_in_a_config_path_is_absolute(tmp_path: Path) -> None:
    result = build(
        tmp_path / "repo",
        ["l/fr.json", "etc/x.json"],
        [
            tx_group(
                file_filter="l/<lang>.json",
                source_file="\\etc\\x.json",
                overrides={"de": "\\etc\\x.json"},
            )
        ],
    )
    group = only_group(result)
    assert group["missing"] == ["\\etc\\x.json", "\\etc\\x.json"]
    assert group["source_files"] == []
    assert member_rows(result) == [("l/fr.json", "fr", "translation")]


def test_a_gitapp_filter_type_other_than_file_matches_only_through_lang(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["l/fr.json", "m/fr.json", "m/de.json"],
        [
            git_group(
                index=0,
                filter_type="zip",
                translation_files_expression="l/<lang>.json",
            ),
            git_group(
                index=1,
                filter_type="zip",
                translation_files_expression="m/de.json",
            ),
        ],
    )
    first, second = result["root"]["locale_groups"]
    assert first["pattern"] == "l/<lang>.json"
    assert first["targets"] == ["fr"]
    assert second["pattern"] == "m/de.json"
    assert second["targets"] == []
    assert member_rows(result) == [("l/fr.json", "fr", "translation")]


# -- many declared groups --------------------------------------------------------

LANGS = ["fr", "de", "es", "it", "ja"]


def addon_repo(
    sections: int, others: int
) -> Tuple[List[str], List[Dict[str, Any]], List[str]]:
    """A repo of `sections` addons, each declared by its own section.

    Each addon has a `.pot`, one `.po` per language in `LANGS` and `others`
    files no section declares. Returns the files, the sections and the files
    no section's pattern can reach.
    """
    files: List[str] = []
    configs: List[Dict[str, Any]] = []
    outside: List[str] = []
    for n in range(sections):
        folder = f"addons/a{n}"
        configs.append(
            tx_group(
                section=f"o:org:p:proj:r:a{n}",
                file_filter=f"{folder}/i18n/<lang>.po",
                source_file=f"{folder}/i18n/a{n}.pot",
                type="PO",
            )
        )
        files.append(f"{folder}/i18n/a{n}.pot")
        files += [f"{folder}/i18n/{code}.po" for code in LANGS]
        extra = [f"{folder}/models/m{k}.py" for k in range(others)]
        files += extra
        outside += extra
    return files, configs, outside


def test_each_path_is_checked_once_and_unreachable_paths_never(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files, configs, outside = addon_repo(40, 5)
    checked: Dict[str, int] = {}
    real = assess_files.is_env_file

    def spy(path: str) -> bool:
        checked[path] = checked.get(path, 0) + 1
        return real(path)

    monkeypatch.setattr(assess_files, "is_env_file", spy)
    result = assess_locales.build_groups(
        tmp_path, [app_entry()], files, {"configs": configs}, [], []
    )
    groups = result["root"]["locale_groups"]
    assert len(groups) == 40
    assert all(group["targets"] == sorted(LANGS) for group in groups)
    assert len(result["root"]["locale_files"]) == 40 * (len(LANGS) + 1)
    # every member is checked, none twice, and a file outside every pattern's
    # fixed start is never looked at
    assert set(checked) == set(files) - set(outside)
    assert max(checked.values()) == 1


def test_many_groups_over_many_files_and_folder_entries_are_fast(
    tmp_path: Path,
) -> None:
    files, configs, _ = addon_repo(400, 40)
    generated = [
        {"path": f"addons/a{n}/static/lib/", "reason": "build-dir", "folder": True}
        for n in range(50)
    ]
    started = time.monotonic()
    result = assess_locales.build_groups(
        tmp_path, [app_entry()], files, {"configs": configs}, [], generated
    )
    seconds = time.monotonic() - started
    assert len(result["root"]["locale_groups"]) == 400
    assert len(result["root"]["locale_files"]) == 400 * (len(LANGS) + 1)
    # one pass over every file per section took about half a minute on this
    # input; one pass over each section's own files takes well under a second
    assert seconds < 5


def test_a_folder_entry_matches_at_any_depth_below_it_and_nowhere_else(
    tmp_path: Path,
) -> None:
    result = build(
        tmp_path,
        ["l/fr.json"],
        [
            tx_group(
                file_filter="l/<lang>.json",
                overrides={
                    "de": "lib/deep/er/x.json",
                    "es": "libs/x.json",
                    "it": "a/lib/x.json",
                    "nl": "x/y/z/x.json",
                    "pt": "x/yz/x.json",
                    "ja": "x/x.json",
                },
            )
        ],
        generated=[
            {"path": "lib/", "reason": "build-dir", "folder": True},
            {"path": "x/y", "reason": "build-dir", "folder": True},
        ],
    )
    assert only_group(result)["missing"] == [
        "libs/x.json",
        "a/lib/x.json",
        "x/yz/x.json",
        "x/x.json",
    ]


# -- an env file is never read --------------------------------------------------


def test_no_declared_env_path_is_read_by_any_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import builtins

    import textfile

    # every name starting with `.env` counts, not only `.env` and `.env.*`
    names = ["cfg/.env", "cfg/.envrc", "l/.env.json", "l/fr.json", ".env.json"]
    write_files(tmp_path, {name: JSON_TEXT for name in names})
    seen: List[str] = []

    def note(path: Any) -> None:
        if isinstance(path, (str, os.PathLike)):
            name = os.fspath(path)
            if isinstance(name, str) and os.path.basename(name).startswith(".env"):
                seen.append(name)

    def wrap(owner: Any, name: str) -> None:
        real = getattr(owner, name)

        def spy(*args: Any, **kwargs: Any) -> Any:
            if args:
                note(args[0])
            elif "file_path" in kwargs:
                note(kwargs["file_path"])
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, spy)

    for name in ("read_bytes", "read_text", "open", "stat", "lstat"):
        wrap(Path, name)
    for name in ("stat", "lstat"):
        wrap(os, name)
    wrap(os.path, "getsize")
    wrap(os.path, "exists")
    wrap(os.path, "isfile")
    wrap(builtins, "open")
    wrap(textfile, "guard_path")
    wrap(textfile, "read_text")

    configs = [
        tx_group(
            file_filter="l/<lang>.json",
            source_file=".env.json",
            overrides={"de": "cfg/.env", "es": "l/.env.json", "it": "cfg/.envrc"},
        ),
        git_group(
            translation_files_expression="l/<lang>.json",
            source_file="cfg/.env",
        ),
    ]
    result = assess_locales.build_groups(
        tmp_path, [app_entry()], sorted(names), {"configs": configs}, [], []
    )
    assert seen == []
    assert member_rows(result) == [("l/fr.json", "fr", "translation")]


def test_a_yaml_line_of_spaces_is_read_by_lines_in_linear_time() -> None:
    started = time.monotonic()
    assert assess_locales._yaml_by_lines("x" + " " * 64000 + "\n") == "YAML_GENERIC"
    assert time.monotonic() - started < 1


@pytest.mark.parametrize(
    "fields",
    [
        {
            "filter_type": "dynamic",
            "source_files_expression": "locales/<lang>/<file>.json",
            "translation_files_expression": "locales/<lang>/<file>.json",
        },
        {
            "filter_type": "dir",
            "source_file_dir": "locales/en",
            "source_file_extension": "json",
            "translation_files_expression": "locales/<lang>/<file>/",
        },
    ],
    ids=["dynamic", "dir"],
)
def test_a_gitapp_token_the_filter_type_does_not_use_does_not_raise(
    tmp_path: Path, fields: Dict[str, Any]
) -> None:
    build(tmp_path, ["locales/en/a.json", "locales/fr/a.json"], [git_group(**fields)])
