from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import inventory
import pytest

SCRIPT = Path(inventory.__file__)


def _tree(root: Path, files: Dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _files(group: Dict[str, Any]) -> Dict[str, Any]:
    """`{path: language}` of one group's source and translations."""
    found = {t["path"]: t["language"] for t in group["translations"]}
    if group["source"] is not None:
        found[group["source"]["path"]] = group["source"]["language"]
    return found


PO = 'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\nmsgid "Hi"\nmsgstr ""\n'
ANDROID = '<resources>\n  <string name="hi">Hi</string>\n</resources>\n'
XLIFF = (
    '<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">\n'
    '  <file source-language="en"{target} datatype="plaintext" original="x">\n'
    '    <body><trans-unit id="hi"><source>Hi</source></trans-unit></body>\n'
    "  </file>\n</xliff>\n"
)


def _xliff(target: str = "") -> str:
    return XLIFF.replace("{target}", f' target-language="{target}"' if target else "")


def _patterns(result: Dict[str, Any]) -> List[str]:
    return [group["pattern"] for group in result["groups"]]


def _named(item: Dict[str, Any]) -> Dict[str, Any]:
    """A translation without its counts."""
    return {k: v for k, v in item.items() if k not in ("strings", "words")}


# groups from declared configs

TX_CONFIG = """\
[main]
host = https://www.transifex.com

[o:eval-org:p:web-app:r:messages]
file_filter = src/lang/<lang>.json
source_file = src/lang/en.json
source_lang = en
type = KEYVALUEJSON
trans.de = src/lang/german.json

[o:eval-org:p:web-app:r:emails]
file_filter = emails/<lang>.json
source_file = emails/en.json
source_lang = en
"""


def test_a_tx_config_gives_one_group_per_section(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            ".tx/config": TX_CONFIG,
            "src/lang/en.json": "{}",
            "src/lang/fr.json": "{}",
            "src/lang/german.json": "{}",
        },
    )
    result = inventory.collect(tmp_path, tx_configs=[".tx/config"])
    messages, emails = result["groups"]
    assert messages["declared_by"] == ".tx/config"
    assert messages["pattern"] == "src/lang/<lang>.json"
    assert messages["source"]["path"] == "src/lang/en.json"
    # german.json matches <lang> too, but its trans.de override names it
    assert _files(messages) == {
        "src/lang/en.json": "en",
        "src/lang/fr.json": "fr",
        "src/lang/german.json": "de",
    }
    assert emails["source"] is None and emails["translations"] == []
    assert emails["missing"] == ["emails/en.json"]
    assert result["errors"] == []


def test_a_tx_config_in_a_subfolder_maps_paths_from_that_folder(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "web/.tx/config": "[o:eval-org:p:w:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\n",
            "web/l/en.json": "{}",
            "web/l/fr.json": "{}",
        },
    )
    (group,) = inventory.collect(tmp_path, tx_configs=["web/.tx/config"])["groups"]
    assert group["pattern"] == "web/l/<lang>.json"
    assert group["source"]["path"] == "web/l/en.json"
    assert _files(group) == {"web/l/en.json": "en", "web/l/fr.json": "fr"}


def test_an_absolute_config_path_is_read_relative_to_the_repo(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "web/.tx/config": "[o:eval-org:p:w:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\n",
            "web/l/en.json": "{}",
            "web/l/fr.json": "{}",
        },
    )
    config = str(tmp_path / "web" / ".tx" / "config")
    result = inventory.collect(
        tmp_path, tx_configs=[config], globs=["web/l/<lang>.json"]
    )
    (group,) = result["groups"]
    assert group["declared_by"] == "web/.tx/config"
    assert group["pattern"] == "web/l/<lang>.json"
    assert _files(group) == {"web/l/en.json": "en", "web/l/fr.json": "fr"}


def test_an_unparsable_tx_config_gives_an_error_and_no_groups(tmp_path: Path) -> None:
    _tree(tmp_path, {".tx/config": "[o:eval-org:p:w:r:a\nfile_filter = x\n"})
    result = inventory.collect(tmp_path, tx_configs=[".tx/config"])
    assert result["groups"] == []
    assert result["errors"] == [{"file": ".tx/config", "error": "parse-error"}]
    # it stays a config, one that links no project
    assert result["configs"] == [
        {"path": ".tx/config", "type": "file-based", "linked": False}
    ]


def test_a_bad_lang_map_is_an_error_for_its_section_only(tmp_path: Path) -> None:
    config = "[o:eval-org:p:w:r:a]\nfile_filter = a/<lang>.json\nsource_file = a/en.json\nlang_map = pt_BR pt-br\n"
    _tree(tmp_path, {".tx/config": config, "a/en.json": "{}"})
    result = inventory.collect(tmp_path, tx_configs=[".tx/config"])
    assert result["errors"] == [
        {"file": ".tx/config", "error": "lang-map", "section": "o:eval-org:p:w:r:a"}
    ]
    assert len(result["groups"]) == 1


def test_an_override_names_its_file_s_language(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:w:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\n"
        "trans.it = l/de.json\n"
    )
    _tree(tmp_path, {".tx/config": config, "l/en.json": "{}", "l/de.json": "{}"})
    (group,) = inventory.collect(tmp_path, tx_configs=[".tx/config"])["groups"]
    assert _files(group) == {"l/en.json": "en", "l/de.json": "it"}


def test_an_empty_override_names_no_language(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:w:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\n"
        "trans.de = l/fr.json\ntrans.fr =\n"
    )
    _tree(tmp_path, {".tx/config": config, "l/en.json": "{}", "l/fr.json": "{}"})
    (group,) = inventory.collect(tmp_path, tx_configs=[".tx/config"])["groups"]
    assert _files(group) == {"l/en.json": "en", "l/fr.json": "de"}


def test_a_file_filter_with_no_lang_keeps_the_file_it_names(tmp_path: Path) -> None:
    # no built-in glob takes that file as a group of its own
    config = (
        "[o:eval-org:p:w:r:a]\nfile_filter = locale/fr.json\n"
        "source_file = locale/en.json\nsource_lang = en\ntype = KEYVALUEJSON\n"
    )
    _tree(
        tmp_path,
        {
            ".tx/config": config,
            "locale/en.json": '{"a": "x"}',
            "locale/fr.json": '{"a": "y"}',
        },
    )
    result = inventory.collect(tmp_path, tx_configs=[".tx/config"])
    (group,) = result["groups"]
    assert group["source"]["path"] == "locale/en.json"
    assert group["source_language"]["status"] == "declared"
    assert group["unmatched"] == [{"path": "locale/fr.json", "reason": "no-language"}]
    assert [e["error"] for e in result["errors"]] == ["no-lang"]


def test_a_file_filter_with_no_lang_never_displaces_the_source(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:w:r:a]\nfile_filter = l/messages.xlf\n"
        "source_file = l/source.xlf\ntype = XLIFF\n"
        "[o:eval-org:p:w:r:b]\nfile_filter = other/fr.json\nsource_file = other/en.json\n"
    )
    _tree(
        tmp_path,
        {
            ".tx/config": config,
            "l/source.xlf": _xliff(),
            "l/messages.xlf": _xliff(),
            "other/en.json": "{}",
        },
    )
    first, second = inventory.collect(tmp_path, tx_configs=[".tx/config"])["groups"]
    assert first["source"]["path"] == "l/source.xlf"
    assert first["unmatched"] == [{"path": "l/messages.xlf", "reason": "no-language"}]
    # a path `tx add` refuses is never a declared file
    assert second["missing"] == []


def test_a_gitapp_config_gives_one_group_per_source_file(tmp_path: Path) -> None:
    config = (
        "git:\n  filters:\n"
        "    - filter_type: dir\n      file_format: KEYVALUEJSON\n"
        "      source_language: en\n      source_file_extension: json\n"
        "      source_file_dir: locale/src\n"
        "      translation_files_expression: 'locale/<lang>'\n"
    )
    _tree(
        tmp_path,
        {
            "transifex.yml": config,
            "locale/src/a.json": "{}",
            "locale/src/b.json": "{}",
            "locale/fr/a.json": "{}",
        },
    )
    result = inventory.collect(tmp_path, gitapp_configs=["transifex.yml"])
    first, second = result["groups"]
    assert first["declared_by"] == "transifex.yml"
    assert first["source"]["path"] == "locale/src/a.json"
    assert first["pattern"] == "locale/<lang>/a.json"
    # a declared source language names the source file
    assert _files(first) == {"locale/src/a.json": "en", "locale/fr/a.json": "fr"}
    assert second["source"]["path"] == "locale/src/b.json"


def test_a_missing_tx_config_is_unreadable(tmp_path: Path) -> None:
    result = inventory.collect(tmp_path, tx_configs=[".tx/config"])
    assert result["groups"] == []
    assert result["errors"] == [{"file": ".tx/config", "error": "unreadable"}]


def test_a_yaml_file_that_is_no_gitapp_config_is_an_error(tmp_path: Path) -> None:
    _tree(tmp_path, {"transifex.yml": "name: other\n"})
    result = inventory.collect(tmp_path, gitapp_configs=["transifex.yml"])
    assert result["errors"] == [{"file": "transifex.yml", "error": "not-gitapp"}]


# groups from globs


def test_a_glob_with_a_wildcard_gives_one_group_per_namespace(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "public/locales/en/common.json": "{}",
            "public/locales/en/home.json": "{}",
            "public/locales/fr/common.json": "{}",
            "public/locales/fr/home.json": "{}",
        },
    )
    result = inventory.collect(tmp_path, globs=["public/locales/<lang>/*.json"])
    assert _patterns(result) == [
        "public/locales/<lang>/common.json",
        "public/locales/<lang>/home.json",
    ]
    assert result["groups"][0]["declared_by"] == "glob"
    assert _files(result["groups"][0]) == {
        "public/locales/en/common.json": "en",
        "public/locales/fr/common.json": "fr",
    }


def _content(path: str, target: str = "") -> str:
    """A small valid file for the format `path`'s extension names."""
    if path.endswith(".xlf"):
        return _xliff(target)
    if path.endswith(".xml"):
        return ANDROID
    if path.endswith(".strings"):
        return '"a" = "A";\n'
    return PO


@pytest.mark.parametrize(
    ("glob", "source", "translation"),
    [
        (
            "src/locale/messages.<lang>.xlf",
            "src/locale/messages.xlf",
            "src/locale/messages.fr.xlf",
        ),
        (
            "res/values-<lang>/strings.xml",
            "res/values/strings.xml",
            "res/values-fr/strings.xml",
        ),
        (
            "App/<lang>.lproj/Localizable.strings",
            "App/Base.lproj/Localizable.strings",
            "App/fr.lproj/Localizable.strings",
        ),
        ("languages/*-<lang>.po", "languages/alpha.pot", "languages/alpha-fr_FR.po"),
        (
            "translations/<lang>/LC_MESSAGES/*.po",
            "translations/messages.pot",
            "translations/fr/LC_MESSAGES/messages.po",
        ),
    ],
    ids=["xliff", "android", "apple", "pot", "gettext"],
)
def test_a_source_written_with_no_language_joins_its_group(
    tmp_path: Path, glob: str, source: str, translation: str
) -> None:
    _tree(
        tmp_path, {source: _content(source), translation: _content(translation, "fr")}
    )
    (group,) = inventory.collect(tmp_path, globs=[glob])["groups"]
    files = _files(group)
    assert files[source] is None
    assert files[translation] not in (None, "")


def test_a_whole_folder_lang_has_no_source_form(tmp_path: Path) -> None:
    _tree(tmp_path, {"locales/en/a.json": "{}", "locales/a.json": "{}"})
    result = inventory.collect(tmp_path, globs=["locales/<lang>/a.json"])
    (group,) = [g for g in result["groups"] if g["pattern"] == "locales/<lang>/a.json"]
    assert _files(group) == {"locales/en/a.json": "en"}


@pytest.mark.parametrize(
    ("pattern", "path", "language"),
    [
        ("src/locales/<lang>.json", "src/locales/de.json", "de"),
        ("src/locales/<lang>.json", "src/locales/pt_BR.json", "pt_BR"),
        (
            "public/locales/<lang>/common.json",
            "public/locales/en_US/common.json",
            "en_US",
        ),
        ("src/locale/messages.<lang>.xlf", "src/locale/messages.xlf", ""),
        ("res/values-<lang>/strings.xml", "res/values/strings.xml", ""),
        ("po/app-<lang>.po", "po/app.pot", ""),
        ("locale/<lang>/LC_MESSAGES/django.po", "locale/django.pot", ""),
        ("src/locales/<lang>.json", "src/other/de.json", None),
        ("locales/<lang>/a.json", "locales/a.json", None),
    ],
)
def test_pattern_language_reads_the_lang_or_a_source_form(
    pattern: str, path: str, language: Optional[str]
) -> None:
    assert inventory.pattern_language(pattern, path) == language


def test_a_lang_repeated_in_a_glob_takes_one_value(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en/en.json": "{}", "l/fr/fr.json": "{}", "l/fr/de.json": "{}"})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>/<lang>.json"])["groups"]
    assert sorted(_files(group)) == ["l/en/en.json", "l/fr/fr.json"]


def test_a_star_before_lang_leaves_a_regional_code_whole(tmp_path: Path) -> None:
    names = ["app_en.arb", "app_pt_BR.arb", "app_zh_Hant.arb"]
    _tree(tmp_path, {f"lib/l10n/{name}": "{}" for name in names})
    (group,) = inventory.collect(tmp_path, globs=["lib/l10n/*_<lang>.arb"])["groups"]
    assert group["pattern"] == "lib/l10n/app_<lang>.arb"
    assert _files(group) == {
        "lib/l10n/app_en.arb": "en",
        "lib/l10n/app_pt_BR.arb": "pt_BR",
        "lib/l10n/app_zh_Hant.arb": "zh_Hant",
    }


def test_a_broken_arb_file_is_listed_unparsed(tmp_path: Path) -> None:
    files = {"lib/l10n/app_en.arb": '{"a": "A"}', "lib/l10n/app_fr.arb": '{"a": "A",}'}
    _tree(tmp_path, files)
    (group,) = inventory.collect(tmp_path, globs=["lib/l10n/app_<lang>.arb"])["groups"]
    assert group["format"] == "ARB"
    assert group["translations"][0]["flags"] == ["unparsed"]


def test_an_arb_file_named_for_no_language_takes_its_locale(tmp_path: Path) -> None:
    files = {
        "lib/l10n/intl_messages.arb": '{"@@locale": "en", "a": "A", "b": "B"}',
        "lib/l10n/intl_fr.arb": '{"@@locale": "fr", "a": "A"}',
    }
    _tree(tmp_path, files)
    # the default globs read `intl_messages.arb` as named for no language
    (group,) = inventory.collect(tmp_path)["groups"]
    assert group["source"]["path"] == "lib/l10n/intl_messages.arb"
    assert group["source_language"]["code"] == "en"
    assert group["unmatched"] == []


def test_an_arb_locale_named_by_a_file_stays_unmatched(tmp_path: Path) -> None:
    files = {
        "lib/l10n/intl_messages.arb": '{"@@locale": "en", "a": "A"}',
        "lib/l10n/intl_en.arb": '{"@@locale": "en", "a": "A"}',
        "lib/l10n/intl_fr.arb": '{"@@locale": "fr", "a": "A"}',
    }
    _tree(tmp_path, files)
    (group,) = inventory.collect(tmp_path)["groups"]
    assert group["unmatched"] == [
        {"path": "lib/l10n/intl_messages.arb", "reason": "no-language"}
    ]


def test_a_star_before_lang_keeps_a_name_with_dashes(tmp_path: Path) -> None:
    _tree(tmp_path, {"languages/my-theme-fr_FR.po": PO})
    (group,) = inventory.collect(tmp_path, globs=["languages/*-<lang>.po"])["groups"]
    assert _files(group) == {"languages/my-theme-fr_FR.po": "fr_FR"}


@pytest.mark.parametrize(
    "glob", ["./l/<lang>.json", "/l/<lang>.json", "l\\<lang>.json", "l/<lang>.json "]
)
def test_a_glob_is_read_as_a_file_filter_is(tmp_path: Path, glob: str) -> None:
    _tree(tmp_path, {"l/en.json": "{}"})
    assert _patterns(inventory.collect(tmp_path, globs=[glob])) == ["l/<lang>.json"]


def test_double_star_groups_each_folder_apart(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "themes/alpha/languages/alpha.pot": PO,
            "themes/alpha/languages/alpha-fr_FR.po": PO,
            "themes/beta/languages/beta.pot": PO,
        },
    )
    result = inventory.collect(tmp_path, globs=["**/languages/*-<lang>.po"])
    assert _patterns(result) == [
        "themes/alpha/languages/alpha-<lang>.po",
        "themes/beta/languages/beta-<lang>.po",
    ]


def test_files_a_config_declares_never_join_a_glob_group(tmp_path: Path) -> None:
    config = "[o:eval-org:p:w:r:a]\nfile_filter = src/lang/<lang>.json\nsource_file = src/lang/en.json\n"
    _tree(
        tmp_path,
        {".tx/config": config, "src/lang/en.json": "{}", "src/lang/fr.json": "{}"},
    )
    result = inventory.collect(
        tmp_path, tx_configs=[".tx/config"], globs=["src/lang/<lang>.json"]
    )
    assert [g["declared_by"] for g in result["groups"]] == [".tx/config"]


def test_a_default_glob_group_of_one_file_with_no_language_is_skipped(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, {"src/i18n/config.json": '{"a": "A"}'})
    result = inventory.collect(tmp_path)
    assert result["groups"] == []
    assert result["skipped"] == {
        "count": 1,
        "reasons": {"no-language": 1},
        "sample": ["src/i18n/config.json"],
        "files": {"src/i18n/config.json": "no-language"},
        "gitattributes": [],
    }


def test_a_default_glob_group_of_files_with_no_language_is_kept(
    tmp_path: Path,
) -> None:
    names = ("english", "french", "german")
    _tree(tmp_path, {f"lang/{name}.json": _json(a="A") for name in names})
    (group,) = inventory.collect(tmp_path)["groups"]
    assert group["pattern"] == "lang/<lang>.json"
    assert (group["source"], group["translations"]) == (None, [])
    assert group["unmatched"] == [
        {"path": f"lang/{name}.json", "reason": "no-language"} for name in names
    ]


def test_a_given_glob_group_with_no_language_is_kept(tmp_path: Path) -> None:
    _tree(tmp_path, {"src/i18n/config.json": '{"a": "A"}'})
    result = inventory.collect(tmp_path, globs=["src/i18n/<lang>.json"])
    (group,) = result["groups"]
    assert group["unmatched"] == [
        {"path": "src/i18n/config.json", "reason": "no-language"}
    ]
    assert result["skipped"]["count"] == 0


@pytest.mark.parametrize("declared", ["gitapp", "tx"])
def test_a_given_glob_with_a_declared_pattern_hands_its_files_over(
    tmp_path: Path, declared: str
) -> None:
    gitapp = (
        "filters:\n  - filter_type: file\n    file_format: KEYVALUEJSON\n"
        "    source_language: en\n    source_file: l/en.json\n"
        "    translation_files_expression: 'l/<lang>.json'\n"
        "settings:\n  language_mapping:\n    pt_BR: pt-BR\n"
    )
    config = (
        "[o:o:p:p:r:r]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\n"
        "trans.pt_BR = l/brazil.json\n"
    )
    files = {f"l/{code}.json": _json(a="A") for code in ("en", "fr", "pt_BR")}
    _tree(tmp_path, {"t.yml": gitapp, ".tx/config": config, **files})
    _tree(tmp_path, {"l/brazil.json": _json(a="A"), "l/package.json": "{}"})
    gitapps, configs = (["t.yml"], []) if declared == "gitapp" else ([], [".tx/config"])
    result = inventory.collect(tmp_path, configs, gitapps, ["l/<lang>.json"])
    (group,) = result["groups"]
    assert group["declared_by"] != "glob"
    assert {"path": "l/pt_BR.json", "reason": "not-in-config"} in group["unmatched"]
    assert result["skipped"]["reasons"] == {"tooling": 1}


# scope and safety


def test_double_star_never_enters_a_skip_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(
        tmp_path, {"app/locales/en.json": "{}", "node_modules/x/locales/en.json": "{}"}
    )
    entered: List[str] = []
    real = os.scandir

    def spy(path: Any = ".") -> Any:
        entered.append(os.fspath(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", spy)
    result = inventory.collect(tmp_path, globs=["**/locales/<lang>.json"])
    assert _patterns(result) == ["app/locales/<lang>.json"]
    assert not [p for p in entered if "node_modules" in p]


def test_gitattributes_vendored_and_generated_paths_are_never_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered: List[str] = []
    real = os.scandir

    def spy(path: Any = ".") -> Any:
        entered.append(os.fspath(path))
        return real(path)

    _tree(
        tmp_path,
        {
            ".gitattributes": "third_party/** linguist-vendored\n/gen/*.json linguist-generated=true\n*.md -text\n",
            "app/locales/en.json": "{}",
            "third_party/lib/locales/en.json": "{}",
            "gen/en.json": "{}",
        },
    )
    monkeypatch.setattr(os, "scandir", spy)
    result = inventory.collect(
        tmp_path, globs=["**/locales/<lang>.json", "gen/<lang>.json"]
    )
    assert _patterns(result) == ["app/locales/<lang>.json"]
    assert result["skipped"]["count"] == 0
    assert not [p for p in entered if "third_party" in p]


def test_a_gitattributes_attribute_set_to_false_excludes_nothing(
    tmp_path: Path,
) -> None:
    _tree(
        tmp_path,
        {
            ".gitattributes": "gen/** linguist-generated=false\n",
            "gen/en.json": "{}",
        },
    )
    result = inventory.collect(tmp_path, globs=["gen/<lang>.json"])
    assert _patterns(result) == ["gen/<lang>.json"]


def test_a_gitattributes_folder_pattern_leaves_the_files_inside(tmp_path: Path) -> None:
    # as in git, `dir/` matches the folder only, never the paths inside it
    _tree(
        tmp_path,
        {
            ".gitattributes": "src/locales/ linguist-generated\n",
            "src/locales/en.json": "{}",
        },
    )
    result = inventory.collect(tmp_path, globs=["src/locales/<lang>.json"])
    assert _patterns(result) == ["src/locales/<lang>.json"]


def test_a_gitattributes_bare_folder_pattern_leaves_the_files_inside(
    tmp_path: Path,
) -> None:
    # as in git, only `dir/**` marks the paths inside a folder
    _tree(
        tmp_path,
        {
            ".gitattributes": "public/locales/fr linguist-generated\n",
            "public/locales/en/common.json": "{}",
            "public/locales/fr/common.json": "{}",
        },
    )
    result = inventory.collect(tmp_path, source_language="en")
    (group,) = result["groups"]
    assert [t["language"] for t in group["translations"]] == ["fr"]
    assert result["skipped"]["gitattributes"] == []


def test_secret_symlinked_and_large_files_are_skipped_never_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(tmp_path, {"locales/en.json": "{}", ".env": "TOKEN=x\n"})
    (tmp_path / "locales" / ".env.json").write_text("{}")
    (tmp_path / "locales" / "de.json").write_bytes(b"x" * (2 * 1024 * 1024 + 1))
    try:
        os.symlink(tmp_path / ".env", tmp_path / "locales" / "fr.json")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    opened: List[str] = []
    real_open = open

    def spy(file: Any, *args: Any, **kwargs: Any) -> Any:
        opened.append(os.fspath(file))
        return real_open(file, *args, **kwargs)

    real_read = Path.read_bytes

    def read_spy(self: Path) -> bytes:
        opened.append(str(self))
        return real_read(self)

    monkeypatch.setattr("builtins.open", spy)
    monkeypatch.setattr(Path, "read_bytes", read_spy)
    result = inventory.collect(tmp_path, globs=["locales/<lang>.json"])
    assert _files(result["groups"][0]) == {"locales/en.json": "en"}
    assert result["skipped"]["reasons"] == {"secret": 2, "too-large": 1}
    assert not [p for p in opened if p.endswith((".env.json", "fr.json", "de.json"))]


def test_a_symlink_out_of_the_repo_is_an_unsafe_path(tmp_path: Path) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    repo = _tree(tmp_path / "repo", {"locales/en.json": "{}"})
    try:
        os.symlink(outside, repo / "locales" / "fr.json")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    result = inventory.collect(repo, globs=["locales/<lang>.json"])
    assert _files(result["groups"][0]) == {"locales/en.json": "en"}
    assert result["skipped"]["reasons"] == {"unsafe-path": 1}


def test_a_path_that_is_not_utf_8_is_an_unsafe_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(tmp_path, {"locales/en.json": "{}"})
    # a name the file system gives back undecoded, whatever this OS allows
    listed = ["locales/en.json", "locales/fr\udcff.json"]
    monkeypatch.setattr(inventory, "walk", lambda *args: iter(listed))
    result = inventory.collect(tmp_path, globs=["locales/<lang>.json"])
    assert _files(result["groups"][0]) == {"locales/en.json": "en"}
    assert result["skipped"]["reasons"] == {"unsafe-path": 1}


def test_a_config_path_through_a_symlinked_folder_is_skipped_not_missing(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "salaries.json").write_text("{}")
    config = "[o:o:p:p:r:r]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\n"
    repo = _tree(tmp_path / "repo", {".tx/config": config})
    try:
        os.symlink(outside, repo / "l", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    result = inventory.collect(repo, tx_configs=[".tx/config"])
    (group,) = result["groups"]
    assert group["missing"] == []
    assert result["skipped"]["reasons"] == {"unsafe-path": 1}
    assert "salaries" not in json.dumps(result)


def test_a_symlinked_language_folder_is_skipped_not_lost(tmp_path: Path) -> None:
    config = (
        "[o:o:p:p:r:r]\nfile_filter = loc/<lang>/m.json\nsource_file = loc/en/m.json\n"
    )
    files = {".tx/config": config, "loc/en/m.json": "{}", "shared/fr/m.json": "{}"}
    repo = _tree(tmp_path, files)
    try:
        # a relative target in the platform's separators: Windows doesn't read `/`
        target = os.path.join("..", "shared", "fr")
        os.symlink(target, repo / "loc" / "fr", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    result = inventory.collect(repo, tx_configs=[".tx/config"])
    (group,) = result["groups"]
    assert (group["translations"], group["missing"]) == ([], [])
    assert result["skipped"]["reasons"] == {"unsafe-path": 1}
    assert result["skipped"]["sample"] == ["loc/fr/m.json"]


@pytest.mark.parametrize(
    "name",
    [
        ".eslintrc.json",
        "manifest.json",
        "tsconfig.json",
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "composer.lock",
    ],
)
def test_tooling_files_are_never_locale_files(tmp_path: Path, name: str) -> None:
    _tree(tmp_path, {"en.json": "{}", name: "{}"})
    result = inventory.collect(tmp_path, globs=["<lang>.*"])
    assert _files(result["groups"][0]) == {"en.json": "en"}
    assert result["skipped"]["reasons"] == {"tooling": 1}


def test_a_file_in_no_locale_format_is_skipped(tmp_path: Path) -> None:
    _tree(tmp_path, {"locales/en/a.json": "{}", "locales/en/flag.png": "x"})
    result = inventory.collect(tmp_path, globs=["locales/<lang>/*"])
    assert _patterns(result) == ["locales/<lang>/a.json"]
    assert result["skipped"]["reasons"] == {"not-locale": 1}


def test_a_run_starts_no_process_and_loads_no_network_module(tmp_path: Path) -> None:
    _tree(tmp_path, {"locales/en.json": "{}"})
    probe = (
        "import runpy, subprocess, sys\n"
        "def refuse(*a, **k):\n"
        "    raise AssertionError('process started')\n"
        "subprocess.Popen = refuse\n"
        "sys.argv = [sys.argv[1], '--repo', sys.argv[2], '--glob', 'locales/<lang>.json']\n"
        "try:\n"
        "    runpy.run_path(sys.argv[0], run_name='__main__')\n"
        "finally:\n"
        "    bad = {'socket', 'ssl', 'http.client', 'urllib.request'} & set(sys.modules)\n"
        "    sys.stderr.write('MODULES ' + ','.join(sorted(bad)))\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", probe, str(SCRIPT), str(tmp_path)],
        capture_output=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["groups"]
    assert done.stderr.decode().endswith("MODULES ")


# the command line


def _cli(cwd: Path, *args: str) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_command_prints_the_groups(tmp_path: Path) -> None:
    _tree(tmp_path, {"locales/en.json": "{}", "locales/fr.json": "{}"})
    done = _cli(tmp_path, "--repo", ".", "--glob", "locales/<lang>.json")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["groups"][0]["pattern"] == "locales/<lang>.json"


@pytest.mark.parametrize(
    "args",
    [
        ["--repo", "missing"],
        ["--repo", ".", "--tx-config", "../outside/.tx/config"],
        ["--repo", ".", "--gitapp", "../outside/transifex.yml"],
        ["--bogus"],
    ],
)
def test_the_command_fails_on_bad_input(tmp_path: Path, args: List[str]) -> None:
    done = _cli(tmp_path, *args)
    assert done.returncode == 1
    assert "error" in json.loads(done.stdout)


def test_a_glob_without_double_star_lists_only_its_own_levels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(tmp_path, {"en.json": "{}", "deep/down/fr.json": "{}"})
    entered: List[str] = []
    real = os.scandir

    def spy(path: Any = ".") -> Any:
        entered.append(os.fspath(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", spy)
    # the glob alone: the default globs walk the repo on their own
    groups = inventory._glob_groups(tmp_path, "<lang>.json", {}, set(), lambda p: False)
    assert groups == [("<lang>.json", [("en.json", "en")])]
    assert not [p for p in entered if p.endswith(("deep", "down"))]


def test_a_locale_file_whose_name_holds_lock_is_kept(tmp_path: Path) -> None:
    _tree(tmp_path, {"locales/en/blocks.json": "{}", "locales/en/clock.json": "{}"})
    result = inventory.collect(tmp_path, globs=["locales/<lang>/*.json"])
    assert _patterns(result) == [
        "locales/<lang>/blocks.json",
        "locales/<lang>/clock.json",
    ]
    assert result["skipped"]["count"] == 0


# language, role and format


def test_the_language_is_read_as_written_and_flagged_when_spelled_otherwise(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, {"l/fr.json": "{}", "l/pt-br.json": "{}", "l/notes.json": "{}"})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    by_path = {t["path"]: t for t in group["translations"]}
    assert _named(by_path["l/fr.json"]) == {
        "path": "l/fr.json",
        "language": "fr",
        "flags": [],
    }
    assert _named(by_path["l/pt-br.json"]) == {
        "path": "l/pt-br.json",
        "language": "pt-br",
        "flags": ["needs-lang-map"],
        "transifex_code": "pt_BR",
    }
    assert group["unmatched"] == [{"path": "l/notes.json", "reason": "no-language"}]


def test_a_lang_map_value_is_a_language_with_no_flag(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:w:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\n"
        "lang_map = pt_BR: brazil\n"
    )
    _tree(tmp_path, {".tx/config": config, "l/en.json": "{}", "l/brazil.json": "{}"})
    (group,) = inventory.collect(tmp_path, tx_configs=[".tx/config"])["groups"]
    assert [_named(t) for t in group["translations"]] == [
        {
            "path": "l/brazil.json",
            "language": "brazil",
            "flags": [],
            "transifex_code": "pt_BR",
        }
    ]


def test_a_lang_map_value_and_its_transifex_code_are_flagged_as_one_language(
    tmp_path: Path,
) -> None:
    config = (
        "[o:eval-org:p:w:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\n"
        "lang_map = pt_BR: pt-br\n"
    )
    files = {"l/en.json": "{}", "l/pt-br.json": "{}", "l/pt_BR.json": "{}"}
    _tree(tmp_path, {".tx/config": config, **files})
    (group,) = inventory.collect(tmp_path, tx_configs=[".tx/config"])["groups"]
    assert [(t["path"], t["flags"]) for t in group["translations"]] == [
        ("l/pt-br.json", ["language-duplicate"]),
        ("l/pt_BR.json", ["language-duplicate"]),
    ]


def test_android_language_forms(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "res/values/strings.xml": ANDROID,
            "res/values-fr-rCA/strings.xml": ANDROID,
            "res/values-b+sr+Latn/strings.xml": ANDROID,
        },
    )
    (group,) = inventory.collect(tmp_path, globs=["res/values-<lang>/strings.xml"])[
        "groups"
    ]
    assert group["format"] == "ANDROID"
    assert group["source"]["path"] == "res/values/strings.xml"
    assert group["source"]["language"] is None
    by_path = {t["path"]: t for t in group["translations"]}
    assert by_path["res/values-fr-rCA/strings.xml"]["transifex_code"] == "fr_CA"
    serbian = by_path["res/values-b+sr+Latn/strings.xml"]
    assert serbian["language"] == "b+sr+Latn"
    assert serbian["flags"] == ["needs-lang-map"]
    assert "transifex_code" not in serbian


def test_apple_strings_are_named_and_not_parsed(tmp_path: Path) -> None:
    files = {
        "App/Base.lproj/L.strings": '"a" = "A";\n',
        "App/fr.lproj/L.strings": "not parsed",
    }
    _tree(tmp_path, files)
    (group,) = inventory.collect(tmp_path, globs=["App/<lang>.lproj/L.strings"])[
        "groups"
    ]
    assert group["format"] == "STRINGS"
    assert group["source"]["path"] == "App/Base.lproj/L.strings"
    assert group["translations"] == [
        {
            "path": "App/fr.lproj/L.strings",
            "language": "fr",
            "strings": None,
            "words": None,
            "flags": ["unparsed"],
        }
    ]


def test_a_po_header_or_an_xliff_target_names_the_language(tmp_path: Path) -> None:
    po = PO.replace('charset=UTF-8\\n"', 'charset=UTF-8\\n"\n"Language: de\\n"')
    _tree(tmp_path, {"po/main.po": po, "xliff/custom.xlf": _xliff("fr")})
    result = inventory.collect(tmp_path, globs=["po/<lang>.po", "xliff/<lang>.xlf"])
    po_group, xliff_group = result["groups"]
    assert _files(po_group) == {"po/main.po": "de"}
    assert _files(xliff_group) == {"xliff/custom.xlf": "fr"}


@pytest.mark.parametrize(
    ("glob", "source", "content"),
    [
        ("languages/a-<lang>.po", "languages/a.pot", PO),
        ("src/messages.<lang>.xlf", "src/messages.xlf", _xliff()),
    ],
    ids=["pot", "xliff"],
)
def test_a_pot_and_an_xliff_with_no_target_are_sources(
    tmp_path: Path, glob: str, source: str, content: str
) -> None:
    _tree(tmp_path, {source: content})
    (group,) = inventory.collect(tmp_path, globs=[glob])["groups"]
    assert group["source"]["path"] == source


def test_an_xliff_with_no_target_whose_path_names_a_language_is_a_translation(
    tmp_path: Path,
) -> None:
    files = {
        "src/locale/messages.xlf": _xliff(),
        "src/locale/messages.fr.xlf": _xliff(),
    }
    _tree(tmp_path, files)
    (group,) = inventory.collect(tmp_path, globs=["src/locale/messages.<lang>.xlf"])[
        "groups"
    ]
    assert _files(group) == {
        "src/locale/messages.xlf": None,
        "src/locale/messages.fr.xlf": "fr",
    }


def test_an_xliff_with_no_target_is_the_source_when_its_name_is_no_language(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, {"i18n/messages.xlf": _xliff(), "i18n/fr.xlf": _xliff("fr")})
    (group,) = inventory.collect(tmp_path, globs=["i18n/<lang>.xlf"])["groups"]
    assert group["source"]["path"] == "i18n/messages.xlf"
    assert group["unmatched"] == []


@pytest.mark.parametrize(
    ("path", "content", "fmt"),
    [
        ("_locales/en/messages.json", '{"a": {"message": "A"}}', "CHROME"),
        (
            "l/en.json",
            '{"a": {"string": "A"}, "b": {"c": {"string": "C"}}}',
            "STRUCTURED_JSON",
        ),
        ("l/en.json", '{"a": "A", "b": {"c": "C"}}', "KEYVALUEJSON"),
        ("l/en.yml", "en:\n  a: A\n", "YML"),
        ("l/en.yml", "menu:\n  a: A\n", "YAML_GENERIC"),
    ],
    ids=["chrome", "structured", "keyvalue", "rails", "generic"],
)
def test_the_format_is_told_apart(
    tmp_path: Path, path: str, content: str, fmt: str
) -> None:
    _tree(tmp_path, {path: content})
    glob = path.replace("/en/", "/<lang>/").replace("/en.", "/<lang>.")
    (group,) = inventory.collect(tmp_path, globs=[glob])["groups"]
    assert group["format"] == fmt
    if fmt == "CHROME":
        assert group["translations"][0]["flags"] == ["unparsed"]


def test_a_declared_type_is_parsed_whatever_the_path(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:w:r:a]\nfile_filter = translations/<lang>.xml\n"
        "source_file = translations/en.xml\nsource_lang = en\ntype = ANDROID\n"
    )
    _tree(
        tmp_path,
        {
            ".tx/config": config,
            "translations/en.xml": ANDROID,
            "translations/fr.xml": ANDROID,
        },
    )
    (group,) = inventory.collect(tmp_path, tx_configs=[".tx/config"])["groups"]
    assert group["format"] == "ANDROID"
    assert group["unmatched"] == []
    assert group["source"]["strings"] == 1
    assert [t["path"] for t in group["translations"]] == ["translations/fr.xml"]


def test_a_declared_type_no_parser_reads_is_named_not_parsed(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:w:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\n"
        "source_lang = en\ntype = HTML\n"
    )
    _tree(tmp_path, {".tx/config": config, "l/en.json": "{}", "l/fr.json": "{}"})
    (group,) = inventory.collect(tmp_path, tx_configs=[".tx/config"])["groups"]
    assert group["format"] == "HTML"
    assert group["source"]["strings"] is None
    assert group["translations"][0]["flags"] == ["unparsed"]


def test_the_declared_type_wins(tmp_path: Path) -> None:
    config = "[o:eval-org:p:w:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\ntype = STRUCTURED_JSON\n"
    _tree(tmp_path, {".tx/config": config, "l/en.json": '{"a": {"string": "A"}}'})
    (group,) = inventory.collect(tmp_path, tx_configs=[".tx/config"])["groups"]
    assert group["format"] == "STRUCTURED_JSON"


@pytest.mark.parametrize("content", ["[1, 2]", '{"a": '], ids=["list", "broken"])
def test_a_file_no_parser_accepts_is_unmatched(tmp_path: Path, content: str) -> None:
    _tree(tmp_path, {"l/en.json": "{}", "l/fr.json": content})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["unmatched"] == [{"path": "l/fr.json", "reason": "not-locale"}]


def test_a_json_list_of_strings_is_key_value(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {"l/en.json": '{"a": "A", "steps": ["x", "y"]}', "l/fr.json": '{"a": "A"}'},
    )
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["format"] == "KEYVALUEJSON"
    assert group["unmatched"] == []
    assert group["source"]["path"] == "l/en.json"


def test_a_po_or_xml_in_its_declared_encoding_is_read(tmp_path: Path) -> None:
    header = PO.replace("UTF-8", "ISO-8859-1")
    po = header[: header.rindex('msgstr ""')] + 'msgstr "Caf\u00e9"\n'
    xml = '<?xml version="1.0" encoding="ISO-8859-1"?>\n' + ANDROID.replace(
        "Hi<", "Caf\u00e9<"
    )
    files = {
        "languages/a.pot": PO,
        "languages/a-fr_FR.po": po,
        "res/values/strings.xml": ANDROID,
        "res/values-fr/strings.xml": xml,
    }
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("latin-1"))
    globs = ["languages/a-<lang>.po", "res/values-<lang>/strings.xml"]
    groups = inventory.collect(tmp_path, globs=globs)["groups"]
    assert [g["unmatched"] for g in groups] == [[], []]
    assert [t["language"] for g in groups for t in g["translations"]] == ["fr_FR", "fr"]


def test_two_files_with_one_language_are_flagged(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/pt-br.json": "{}", "l/pt_BR.json": "{}"})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert all("language-duplicate" in t["flags"] for t in group["translations"])


def test_an_xliff_2_trglang_names_the_language(tmp_path: Path) -> None:
    xliff2 = (
        '<xliff version="2.0" xmlns="urn:oasis:names:tc:xliff:document:2.0"'
        ' srcLang="en" trgLang="fr"><file id="f"><unit id="hi"><segment>'
        "<source>Hi</source><target>Salut</target></segment></unit></file></xliff>\n"
    )
    _tree(tmp_path, {"x/custom.xlf": xliff2})
    (group,) = inventory.collect(tmp_path, globs=["x/<lang>.xlf"])["groups"]
    assert group["translations"][0]["language"] == "fr"


def test_sr_latn_is_flagged_and_never_read_as_sr(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": '{"a": "A"}', "l/sr-Latn.json": "{}"})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert [_named(t) for t in group["translations"]] == [
        {"path": "l/sr-Latn.json", "language": "sr-Latn", "flags": ["needs-lang-map"]}
    ]


# source language


def _json(**values: str) -> str:
    return json.dumps(values)


def test_a_declared_source_language_wins(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:w:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/fr.json\n"
        "source_lang = fr\n"
    )
    _tree(
        tmp_path,
        {
            ".tx/config": config,
            "l/en.json": _json(a="A", b="B"),
            "l/fr.json": _json(a="A"),
        },
    )
    (group,) = inventory.collect(
        tmp_path, tx_configs=[".tx/config"], source_language="en"
    )["groups"]
    assert group["source"]["path"] == "l/fr.json"
    assert group["source_language"] == {
        "code": "fr",
        "status": "declared",
        "candidates": ["fr"],
    }
    assert group["flags"] == []


def test_a_declared_source_file_that_is_missing_is_no_source(tmp_path: Path) -> None:
    _tree(tmp_path, {".tx/config": TX_CONFIG})
    _, emails = inventory.collect(tmp_path, tx_configs=[".tx/config"])["groups"]
    assert emails["source"] is None
    assert emails["source_language"]["status"] == "declared"
    assert emails["flags"] == ["no-source"]


def test_the_file_holding_every_key_is_the_source(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {"l/en.json": _json(a="A", b="B", c="C"), "l/fr.json": _json(a="A", b="B")},
    )
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source"]["path"] == "l/en.json"
    assert group["source_language"] == {
        "code": "en",
        "status": "detected",
        "candidates": ["en"],
    }
    assert [t["path"] for t in group["translations"]] == ["l/fr.json"]


def test_plural_suffixes_are_collapsed_for_the_every_key_rule(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "l/en.json": _json(
                title="T", item_one="1 item", item_other="{{count}} items"
            ),
            "l/ru.json": _json(
                item_one="1", item_few="2", item_many="5", item_other="x"
            ),
        },
    )
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source_language"]["status"] == "detected"
    assert group["source"]["path"] == "l/en.json"


def test_a_given_source_language_picks_among_full_files(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": _json(a="A"), "l/fr.json": _json(a="A")})
    (group,) = inventory.collect(
        tmp_path, globs=["l/<lang>.json"], source_language="fr"
    )["groups"]
    assert group["source"]["path"] == "l/fr.json"
    assert group["source_language"] == {
        "code": "fr",
        "status": "given",
        "candidates": ["fr"],
    }


def test_a_given_source_language_wins_over_the_file_holding_every_key(
    tmp_path: Path,
) -> None:
    _tree(
        tmp_path,
        {"l/de.json": _json(a="A", b="B", c="C"), "l/en.json": _json(a="A", b="B")},
    )
    (group,) = inventory.collect(
        tmp_path, globs=["l/<lang>.json"], source_language="en"
    )["groups"]
    assert group["source"]["path"] == "l/en.json"
    assert group["source_language"] == {
        "code": "en",
        "status": "given",
        "candidates": ["en"],
    }


def test_po_files_whose_header_names_a_language_stay_candidates(
    tmp_path: Path,
) -> None:
    files = {
        f"app/locale/{code}/LC_MESSAGES/django.po": PO.replace(
            'charset=UTF-8\\n"', f'charset=UTF-8\\n"\n"Language: {code}\\n"'
        ).replace('msgstr ""\n', 'msgstr "X"\n', 2)
        for code in ("de", "fr")
    }
    _tree(tmp_path, files)
    (group,) = inventory.collect(
        tmp_path, globs=["app/locale/<lang>/LC_MESSAGES/django.po"]
    )["groups"]
    # Django's source PO names its language too, so the header rules out none
    assert group["source"] is None
    assert group["source_language"] == {
        "code": None,
        "status": "unclear",
        "candidates": ["de", "fr"],
    }


def test_two_english_files_holding_every_key_are_unclear(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "l/en.json": _json(a="One two", b="Three"),
            "l/en_GB.json": _json(a="One two", b="Three"),
            "l/fr.json": _json(a="Un deux"),
        },
    )
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source"] is None
    assert group["source_language"] == {
        "code": None,
        "status": "unclear",
        "candidates": ["en", "en_GB"],
    }
    assert group["flags"] == ["source-unclear"]
    words = {t["language"]: t["words"] for t in group["translations"]}
    # each candidate is counted as a source; `en` and `en_GB` are two codes
    assert words == {"en": 3, "en_GB": 3, "fr": None}


def test_a_given_code_no_file_has_is_no_source(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": _json(a="A"), "l/fr.json": _json(a="A")})
    (group,) = inventory.collect(
        tmp_path, globs=["l/<lang>.json"], source_language="de"
    )["groups"]
    assert group["source"] is None
    assert group["source_language"] == {
        "code": "de",
        "status": "given",
        "candidates": ["de"],
    }
    assert group["flags"] == ["no-source"]


def test_a_given_locale_form_finds_its_language_file(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": _json(a="A"), "l/fr.json": _json(a="A")})
    (group,) = inventory.collect(
        tmp_path, globs=["l/<lang>.json"], source_language="en-us"
    )["groups"]
    assert group["source"]["path"] == "l/en.json"
    assert group["source_language"] == {
        "code": "en",
        "status": "given",
        "candidates": ["en"],
    }


def test_a_given_locale_form_prefers_its_transifex_spelling(tmp_path: Path) -> None:
    files = {"l/en.json": _json(a="A"), "l/en_US.json": _json(a="A")}
    _tree(tmp_path, {**files, "l/fr.json": _json(a="A")})
    (group,) = inventory.collect(
        tmp_path, globs=["l/<lang>.json"], source_language="en-us"
    )["groups"]
    assert group["source"]["path"] == "l/en_US.json"
    assert group["source_language"] == {
        "code": "en_US",
        "status": "given",
        "candidates": ["en_US"],
    }


def test_a_given_language_takes_its_one_locale_file(tmp_path: Path) -> None:
    files = {"l/EN-us.json": _json(a="A", b="B"), "l/fr.json": _json(a="A")}
    _tree(tmp_path, files)
    (group,) = inventory.collect(
        tmp_path, globs=["l/<lang>.json"], source_language="En"
    )["groups"]
    assert group["source"]["path"] == "l/EN-us.json"
    assert group["source_language"]["code"] == "EN-us"
    assert group["flags"] == []
    # two locales of that language: none is picked
    _tree(tmp_path, {"l/en_GB.json": _json(a="A", b="B")})
    (group,) = inventory.collect(
        tmp_path, globs=["l/<lang>.json"], source_language="en"
    )["groups"]
    assert group["source"] is None
    assert group["flags"] == ["no-source"]


def test_a_source_with_no_language_takes_the_given_code(tmp_path: Path) -> None:
    _tree(tmp_path, {"languages/a.pot": PO, "languages/a-fr_FR.po": PO})
    glob = ["languages/a-<lang>.po"]
    (unclear,) = inventory.collect(tmp_path, globs=glob)["groups"]
    assert unclear["source"]["path"] == "languages/a.pot"
    assert unclear["source_language"]["status"] == "unclear"
    assert unclear["flags"] == ["source-unclear"]
    (given,) = inventory.collect(tmp_path, globs=glob, source_language="en")["groups"]
    assert given["source_language"] == {
        "code": "en",
        "status": "given",
        "candidates": ["en"],
    }
    assert given["flags"] == []
    assert given["source"]["language"] == "en"


# counts

FORMATS = Path(__file__).resolve().parents[1] / "fixtures" / "formats"
STORED = FORMATS.parent / "stored"
# fixture -> (where the test puts it, the glob that finds it)
COUNTED = {
    "android.xml": ("res/values/strings.xml", "res/values-<lang>/strings.xml"),
    "yaml.yaml": ("locales/en.yaml", "locales/<lang>.yaml"),
    "yml.yml": ("config/locales/en.yml", "config/locales/<lang>.yml"),
    "json.json": ("l/en.json", "l/<lang>.json"),
    "po.po": (
        "locale/en/LC_MESSAGES/django.po",
        "locale/<lang>/LC_MESSAGES/*.po",
    ),
}


def _copy(tmp_path: Path, fixture: str) -> Dict[str, Any]:
    target, glob = COUNTED[fixture]
    path = tmp_path / target
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((FORMATS / fixture).read_bytes())
    # a lone PO names no source by its keys: the language is given
    groups: List[Dict[str, Any]] = inventory.collect(
        tmp_path, globs=[glob], source_language="en"
    )["groups"]
    (group,) = groups
    assert group["source"]["path"] == target
    return group


@pytest.mark.parametrize("fixture", sorted(COUNTED))
def test_string_counts_equal_what_transifex_stores(
    tmp_path: Path, fixture: str
) -> None:
    from test_stored_strings import KNOWN_DIFFERENCES

    fmt = fixture.split(".")[0]
    recording = STORED / f"{fmt}.json"
    if not recording.is_file():
        pytest.skip(f"no recording of {fixture} yet")
    rows = json.loads(recording.read_text(encoding="utf-8"))
    # a Rails mapping with a mistyped category is one plural here, several rows there
    differences = KNOWN_DIFFERENCES.get(fmt, {})
    expected = len(rows) - sum(len(keys) - 1 for _, keys in differences.values())
    assert _copy(tmp_path, fixture)["source"]["strings"] == expected


@pytest.mark.parametrize(
    ("fixture", "words"),
    # worked by hand: whitespace tokens holding a letter or digit, after the
    # placeholders and tags are cut; a plural's first form when it has no `other`
    [("json.json", 33), ("po.po", 20)],
)
def test_word_counts_follow_the_rule(tmp_path: Path, fixture: str, words: int) -> None:
    assert _copy(tmp_path, fixture)["source"]["words"] == words


def test_a_token_of_underscores_is_not_a_word(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": _json(a="Signature: ________")})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source"]["words"] == 1


def test_placeholders_and_tags_are_not_words(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": _json(a="<b>{name}</b> %s {{n}}", b="Hi <i>you</i>")})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source"]["strings"] == 2
    assert group["source"]["words"] == 2


def test_a_placeholder_inside_a_tag_is_cut_once(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": _json(a='<a href="{url}">Read more</a>')})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source"]["words"] == 2


def test_an_icu_plural_or_select_counts_its_other_branch(tmp_path: Path) -> None:
    values = _json(
        a="{count, plural, one {# item} other {# items in the cart}}",
        b="{gender, select, male {He replied} other {They replied}}",
    )
    _tree(tmp_path, {"l/en.json": values})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source"]["words"] == 6


@pytest.mark.parametrize(
    ("value", "words"),
    [
        ("You have {count, plural, one {# item} other {# items in your cart}}", 6),
        ("{n, plural, one {one} other {two {name} <b>three</b>}} left", 3),
        ("Total: {count, number}", 1),
        ("{a, select, x {{n, plural, other {one red apple}}} other {any word}}", 2),
        ("{n, plural, one {one red apple} few {no}} left", 4),
        # a message that does not parse is counted as text
        ("You have {count, plural, one {# item} other {# items}", 8),
    ],
)
def test_an_icu_message_counts_its_text_and_each_other_branch(
    tmp_path: Path, value: str, words: int
) -> None:
    _tree(tmp_path, {"l/en.json": _json(a=value)})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source"]["words"] == words


def test_a_newline_or_tab_escape_separates_words(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": '{"a": "Line one\\nLine two\\tend"}'})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source"]["words"] == 5


def test_a_pot_counts_its_msgids_and_a_plural_once(tmp_path: Path) -> None:
    pot = (
        'msgid ""\nmsgstr ""\n\nmsgid "Sign in now"\nmsgstr ""\n\n'
        'msgid "%d file"\nmsgid_plural "%d files left"\nmsgstr[0] ""\nmsgstr[1] ""\n'
    )
    _tree(tmp_path, {"languages/a.pot": pot})
    (group,) = inventory.collect(tmp_path, globs=["languages/a-<lang>.po"])["groups"]
    assert group["source"]["strings"] == 2
    # the plural's `other` form: "files left"
    assert group["source"]["words"] == 5


def test_translations_count_strings_with_a_value_and_no_words(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {"l/en.json": _json(a="A", b="B", c="C"), "l/fr.json": _json(a="A", b="")},
    )
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source"]["strings"] == 3
    (fr,) = group["translations"]
    assert (fr["strings"], fr["words"]) == (1, None)


def test_no_string_text_is_in_the_output(tmp_path: Path) -> None:
    group = _copy(tmp_path, "json.json")
    texts = json.loads((FORMATS / "json.json").read_text(encoding="utf-8"))
    stack: List[Any] = [texts]
    out = json.dumps(group, ensure_ascii=False)
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            stack.extend(node.values())
        else:
            assert node not in out


# no group argument


def test_with_no_group_argument_the_default_globs_find_the_usual_trees(
    tmp_path: Path,
) -> None:
    _tree(
        tmp_path,
        {
            "public/locales/en/common.json": _json(a="A"),
            "public/locales/fr/common.json": _json(a="A"),
            "src/lang/en.json": _json(a="A"),
            "src/lang/de.json": _json(a="A"),
            "src/locales/en.json": _json(a="A"),
            "shop/locale/fr/LC_MESSAGES/django.po": PO,
            "app/src/main/res/values/strings.xml": ANDROID,
            "app/src/main/res/values-fr/strings.xml": ANDROID,
            "lib/l10n/app_en.arb": "{}",
            "lib/l10n/app_fr.arb": "{}",
        },
    )
    assert sorted(_patterns(inventory.collect(tmp_path))) == [
        "app/src/main/res/values-<lang>/strings.xml",
        "lib/l10n/app_<lang>.arb",
        "public/locales/<lang>/common.json",
        "shop/locale/<lang>/LC_MESSAGES/django.po",
        "src/lang/<lang>.json",
        # matched by two default globs, listed once
        "src/locales/<lang>.json",
    ]


def test_a_glob_adds_to_the_default_globs(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "src/locales/en.json": _json(a="A"),
            "apps/web/strings/en.json": _json(a="A"),
            "apps/web/strings/fr.json": _json(a="A"),
        },
    )
    result = inventory.collect(tmp_path, globs=["apps/web/strings/<lang>.json"])
    assert sorted(_patterns(result)) == [
        "apps/web/strings/<lang>.json",
        "src/locales/<lang>.json",
    ]


def test_with_no_group_argument_root_configs_are_used(tmp_path: Path) -> None:
    gitapp = (
        "filters:\n  - filter_type: file\n    file_format: KEYVALUEJSON\n"
        "    source_language: en\n    source_file: web/en.json\n"
        "    translation_files_expression: 'web/<lang>.json'\n"
    )
    _tree(
        tmp_path,
        {
            ".tx/config": TX_CONFIG,
            "src/lang/en.json": _json(a="A"),
            "src/lang/fr.json": _json(a="A"),
            "tx.yml": gitapp,
            "web/en.json": _json(a="A"),
            "docker-compose.yml": "services: {}\n",
        },
    )
    result = inventory.collect(tmp_path)
    assert [g["declared_by"] for g in result["groups"]] == [
        ".tx/config",
        ".tx/config",
        "tx.yml",
    ]
    assert result["errors"] == []
    # every config read, with its setup type; a YAML file that is no GitApp
    # config is none
    assert result["configs"] == [
        {"path": ".tx/config", "type": "file-based", "linked": True},
        {"path": "tx.yml", "type": "gitapp", "linked": True},
    ]


def test_the_configs_are_named_even_with_no_group(tmp_path: Path) -> None:
    gitapp = (
        "git:\n  filters:\n    - filter_type: file\n      file_format: KEYVALUEJSON\n"
        "      source_language: en\n      source_file: web/en.json\n"
        "      translation_files_expression: 'web/<lang>.json'\n"
    )
    _tree(
        tmp_path,
        {
            ".tx/config": "[main]\nhost = https://www.transifex.com\n",
            "Transifex.YML": gitapp,
            "other.yml": "a: 1\n",
        },
    )
    result = inventory.collect(
        tmp_path,
        tx_configs=[".tx/config"],
        gitapp_configs=["Transifex.YML", "other.yml", "missing.yml"],
    )
    # a file that can't be read or is no GitApp config is an error, not a
    # config; a `.tx/config` with only `[main]` links no project
    assert result["configs"] == [
        {"path": ".tx/config", "type": "file-based", "linked": False},
        {"path": "Transifex.YML", "type": "gitapp", "linked": True},
    ]
    empty = tmp_path / "empty"
    empty.mkdir()
    assert inventory.collect(empty)["configs"] == []


def test_with_no_group_argument_files_a_root_config_leaves_out_are_unmatched(
    tmp_path: Path,
) -> None:
    gitapp = (
        "filters:\n  - filter_type: file\n    file_format: KEYVALUEJSON\n"
        "    source_language: en\n    source_file: locales/en.json\n"
        "    translation_files_expression: 'locales/<lang>.json'\n"
        "settings:\n  language_mapping:\n    pt_BR: pt-BR\n"
    )
    files = {f"locales/{code}.json": _json(a="A") for code in ("en", "fr", "pt_BR")}
    _tree(tmp_path, {"transifex.yml": gitapp, **files})
    result = inventory.collect(tmp_path)
    (group,) = result["groups"]
    assert group["declared_by"] == "transifex.yml"
    assert _files(group) == {"locales/en.json": "en", "locales/fr.json": "fr"}
    assert group["unmatched"] == [
        {"path": "locales/pt_BR.json", "reason": "not-in-config"}
    ]


def test_with_no_group_argument_another_layout_under_a_config_folder_is_its_own_group(
    tmp_path: Path,
) -> None:
    gitapp = (
        "filters:\n  - filter_type: file\n    file_format: KEYVALUEJSON\n"
        "    source_language: en\n    source_file: src/en.json\n"
        "    translation_files_expression: 'src/<lang>.json'\n"
    )
    files = {
        "src/en.json": _json(a="A"),
        "src/admin/locales/en.json": _json(a="A", b="B"),
        "src/admin/locales/fr.json": _json(a="A"),
    }
    _tree(tmp_path, {"transifex.yml": gitapp, **files})
    declared, admin = inventory.collect(tmp_path)["groups"]
    assert declared["unmatched"] == []
    assert admin["declared_by"] == "glob"
    assert admin["pattern"] == "src/admin/locales/<lang>.json"
    assert _files(admin) == {
        "src/admin/locales/en.json": "en",
        "src/admin/locales/fr.json": "fr",
    }


@pytest.mark.parametrize("name", ["pnpm-lock.yaml", "big.yml"])
def test_root_lock_and_large_yaml_files_are_never_read(
    tmp_path: Path, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    gitapp = (
        "filters:\n  - filter_type: file\n    file_format: KEYVALUEJSON\n"
        "    source_language: en\n    source_file: web/en.json\n"
        "    translation_files_expression: 'web/<lang>.json'\n"
    )
    _tree(tmp_path, {name: gitapp, "web/en.json": _json(a="A")})
    if name == "big.yml":
        monkeypatch.setattr(inventory, "MAX_FILE_BYTES", len(gitapp) - 1)
    assert inventory.collect(tmp_path)["groups"] == []


# the output bound


def test_large_output_goes_to_a_file_with_its_counts(tmp_path: Path) -> None:
    import languages

    codes = sorted(c for c in languages.CODES if c.isalpha())[:80]
    repo = _tree(tmp_path / "repo", {f"l/{c}.json": _json(a="A") for c in codes})
    temp = tmp_path / "tmp"
    temp.mkdir()
    done = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(SCRIPT),
            "--repo",
            str(repo),
            "--glob",
            "l/<lang>.json",
        ],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "TMPDIR": str(temp), "TEMP": str(temp), "TMP": str(temp)},
    )
    assert done.returncode == 0, done.stderr
    line = json.loads(done.stdout)
    assert len(done.stdout.encode("utf-8")) <= 4096
    assert line["counts"] == {
        "groups": 1,
        "files": 80,
        "unmatched": 0,
        "missing": 0,
        "skipped": 0,
    }
    assert Path(line["file"]).parent == temp
    full = json.loads(Path(line["file"]).read_text(encoding="utf-8"))
    assert full["counts"] == line["counts"]
    assert line["bytes"] == len(Path(line["file"]).read_bytes())


# layouts and formats the defaults must read


def _po(**pairs: str) -> str:
    entries = "".join(f'\nmsgid "{k}"\nmsgstr "{v}"\n' for k, v in pairs.items())
    return PO.split('\nmsgid "Hi"')[0] + "\n" + entries


def test_po_keys_never_decide_the_source(tmp_path: Path) -> None:
    folder = "app/locale/{}/LC_MESSAGES/django.po"
    _tree(
        tmp_path,
        {
            folder.format("en"): _po(Hello="", Bye=""),
            folder.format("de"): _po(Hello="Hallo", Bye="Tschüss"),
            folder.format("fr"): _po(Hello="", Bye=""),
        },
    )
    (group,) = inventory.collect(tmp_path)["groups"]
    assert group["source"] is None
    assert group["source_language"]["status"] == "unclear"
    counts = {t["language"]: t["strings"] for t in group["translations"]}
    assert counts == {"de": 2, "en": 0, "fr": 0}
    (given,) = inventory.collect(tmp_path, source_language="en-us")["groups"]
    assert given["source"]["path"] == folder.format("en")
    assert given["source"]["strings"] == 2


def test_an_untranslated_xliff_counts_no_string(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/messages.xlf": _xliff(), "l/messages.fr.xlf": _xliff("fr")})
    (group,) = inventory.collect(tmp_path, globs=["l/messages.<lang>.xlf"])["groups"]
    assert group["source"]["strings"] == 1
    assert [t["strings"] for t in group["translations"]] == [0]


def test_the_default_globs_find_apps_below_the_root(tmp_path: Path) -> None:
    theme = "wp-content/themes/alpha/languages/"
    _tree(
        tmp_path,
        {
            "apps/web/public/locales/en/common.json": _json(a="A"),
            "apps/web/public/locales/fr/common.json": _json(a="B"),
            theme + "alpha.pot": PO,
            theme + "alpha-fr_FR.po": PO,
        },
    )
    groups = {g["pattern"]: g for g in inventory.collect(tmp_path)["groups"]}
    assert set(groups) == {
        "apps/web/public/locales/<lang>/common.json",
        theme + "alpha-<lang>.po",
    }
    assert groups[theme + "alpha-<lang>.po"]["source"]["path"] == theme + "alpha.pot"


@pytest.mark.parametrize("folder", ["translations", "app/i18n"])
def test_the_default_globs_find_gettext_catalogs_and_their_template(
    tmp_path: Path, folder: str
) -> None:
    _tree(
        tmp_path,
        {
            f"{folder}/messages.pot": PO,
            f"{folder}/it/LC_MESSAGES/messages.po": PO,
        },
    )
    (group,) = inventory.collect(tmp_path)["groups"]
    assert group["pattern"] == f"{folder}/<lang>/LC_MESSAGES/messages.po"
    assert group["source"]["path"] == f"{folder}/messages.pot"
    assert [t["language"] for t in group["translations"]] == ["it"]


@pytest.mark.parametrize("app", ["", "app/"])
def test_a_flask_babel_template_beside_translations_is_the_source(
    tmp_path: Path, app: str
) -> None:
    catalog = f"{app}translations/it/LC_MESSAGES/messages.po"
    _tree(tmp_path, {f"{app}messages.pot": PO, catalog: PO})
    (group,) = inventory.collect(tmp_path)["groups"]
    assert group["source"]["path"] == f"{app}messages.pot"
    # a template inside `translations/` wins over the one beside it
    _tree(tmp_path, {f"{app}translations/messages.pot": PO})
    (group,) = inventory.collect(tmp_path)["groups"]
    assert group["source"]["path"] == f"{app}translations/messages.pot"
    assert group["unmatched"] == []


def test_each_flask_babel_app_keeps_its_own_template(tmp_path: Path) -> None:
    files = {}
    for app in ("a", "b"):
        files[f"{app}/messages.pot"] = PO
        files[f"{app}/translations/it/LC_MESSAGES/messages.po"] = PO
    _tree(tmp_path, files)
    sources = {
        g["pattern"]: g["source"]["path"] for g in inventory.collect(tmp_path)["groups"]
    }
    assert sources == {
        f"{app}/translations/<lang>/LC_MESSAGES/messages.po": f"{app}/messages.pot"
        for app in ("a", "b")
    }


def test_a_pot_beside_flat_catalogs_opens_no_group(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {"locale/messages.pot": PO, "locale/fr.po": PO, "locale/de.po": PO},
    )
    assert _patterns(inventory.collect(tmp_path)) == ["locale/<lang>.po"]


@pytest.mark.parametrize("given", ["en", "en-us", "en_US"])
def test_a_given_language_catalog_beats_a_pot(tmp_path: Path, given: str) -> None:
    folder = "locale/{}/LC_MESSAGES/django.po"
    _tree(
        tmp_path,
        {
            "locale/django.pot": PO,
            folder.format("en"): PO,
            folder.format("it"): PO,
        },
    )
    (group,) = inventory.collect(tmp_path, source_language=given)["groups"]
    assert group["source"]["path"] == folder.format("en")
    assert group["source_language"]["code"] == "en"
    assert [t["language"] for t in group["translations"]] == ["it"]
    assert group["unmatched"] == [
        {"path": "locale/django.pot", "reason": "no-language"}
    ]
    (alone,) = inventory.collect(tmp_path)["groups"]
    assert alone["source"]["path"] == "locale/django.pot"


def test_the_default_globs_run_with_a_config_argument(tmp_path: Path) -> None:
    config = (
        "[o:o:p:p:r:r]\nfile_filter = api/l/<lang>.json\nsource_file = api/l/en.json\n"
    )
    _tree(
        tmp_path,
        {
            "api/.tx/config": config,
            "api/api/l/en.json": "{}",
            "web/locales/en.json": "{}",
            "web/locales/fr.json": "{}",
        },
    )
    result = inventory.collect(tmp_path, tx_configs=["api/.tx/config"])
    assert _patterns(result) == ["api/api/l/<lang>.json", "web/locales/<lang>.json"]


def test_a_virtualenv_is_never_listed(tmp_path: Path) -> None:
    venv = ".venv/lib/python3.12/site-packages/django/conf/locale/fr/LC_MESSAGES/"
    _tree(tmp_path, {venv + "django.po": PO, "locale/fr/LC_MESSAGES/django.po": PO})
    result = inventory.collect(tmp_path)
    assert _patterns(result) == ["locale/<lang>/LC_MESSAGES/django.po"]
    assert result["skipped"]["count"] == 0


def test_a_declared_type_no_parser_reads_keeps_its_files(tmp_path: Path) -> None:
    config = (
        "[o:o:p:p:r:r]\nfile_filter = lang/<lang>.php\nsource_file = lang/en.php\n"
        "source_lang = en\ntype = PHP_ARRAY\n"
    )
    files = {"lang/en.php": "<?php return [];", "lang/fr.php": "<?php return [];"}
    _tree(tmp_path, {".tx/config": config, **files})
    result = inventory.collect(tmp_path)
    (group,) = result["groups"]
    assert (group["format"], group["source"]["path"]) == ("PHP_ARRAY", "lang/en.php")
    assert group["translations"][0]["flags"] == ["unparsed"]
    assert result["skipped"]["count"] == 0


def test_a_declared_type_is_read_in_any_case(tmp_path: Path) -> None:
    config = (
        "[o:o:p:p:r:r]\nfile_filter = l/<lang>.po\nsource_file = l/en.po\n"
        "source_lang = en\ntype = po\n"
    )
    _tree(tmp_path, {".tx/config": config, "l/en.po": PO, "l/fr.po": PO})
    (group,) = inventory.collect(tmp_path)["groups"]
    assert group["source"]["strings"] == 1
    assert group["translations"][0]["flags"] == []


def test_a_fifo_is_never_read(tmp_path: Path) -> None:
    if sys.platform == "win32":
        pytest.skip("needs named pipes")
    _tree(tmp_path, {"locales/en.json": "{}"})
    os.mkfifo(tmp_path / "locales" / "fr.json")
    result = inventory.collect(tmp_path, globs=["locales/<lang>.json"])
    assert result["skipped"]["reasons"] == {"not-locale": 1}


@pytest.mark.parametrize(
    ("text", "fmt", "strings"),
    [
        (
            '{"hello": "Hello", "count": null, "_meta": {"version": 2}}',
            "KEYVALUEJSON",
            1,
        ),
        ('{"types": {"string": "Text", "number": "Number"}}', "KEYVALUEJSON", 2),
        ('{"string": "String", "number": "Number"}', "KEYVALUEJSON", 2),
        (
            '{"a": {"string": "A", "context": "c", "character_limit": 9}}',
            "STRUCTURED_JSON",
            1,
        ),
    ],
    ids=["scalars", "string-key", "root-string-key", "structured"],
)
def test_the_json_format_follows_what_the_parsers_read(
    tmp_path: Path, text: str, fmt: str, strings: int
) -> None:
    _tree(tmp_path, {"l/en.json": text})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert (group["format"], group["source"]["strings"]) == (fmt, strings)


def test_a_default_glob_group_no_parser_reads_is_skipped(tmp_path: Path) -> None:
    _tree(tmp_path, {"src/i18n/a.json": "[1]", "src/i18n/b.json": "[2]"})
    result = inventory.collect(tmp_path)
    assert result["groups"] == []
    assert result["skipped"]["reasons"] == {"not-locale": 2}


def test_domain_files_of_rails_and_symfony_name_their_language(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "config/locales/en.yml": "en:\n  a: A\n",
            "config/locales/devise.en.yml": "en:\n  d: D\n",
            "config/locales/devise.fr.yml": "fr:\n  d: E\n",
            "translations/messages.en.xlf": _xliff(),
            "translations/messages.fr.xlf": _xliff("fr"),
        },
    )
    groups = {g["pattern"]: g for g in inventory.collect(tmp_path)["groups"]}
    assert set(groups) == {
        "config/locales/<lang>.yml",
        "config/locales/devise.<lang>.yml",
        "translations/messages.<lang>.xlf",
    }
    assert all(not g["unmatched"] for g in groups.values())


def test_android_legacy_codes_are_languages(tmp_path: Path) -> None:
    res = "app/src/main/res/values{}/strings.xml"
    _tree(tmp_path, {res.format(s): ANDROID for s in ("", "-iw", "-in")})
    (group,) = inventory.collect(tmp_path)["groups"]
    assert {t["language"]: t.get("transifex_code") for t in group["translations"]} == {
        "in": "id",
        "iw": "he",
    }
    assert group["unmatched"] == []


def test_a_tooling_name_in_a_language_folder_is_a_locale_file(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            f"public/locales/{c}/{n}.json": "{}"
            for c in ("en", "de")
            for n in ("inbox", "compose")
        },
    )
    result = inventory.collect(tmp_path, source_language="en")
    assert _patterns(result) == [
        "public/locales/<lang>/compose.json",
        "public/locales/<lang>/inbox.json",
    ]
    assert result["skipped"]["count"] == 0


def test_the_gitattributes_patterns_that_left_files_out_are_named(
    tmp_path: Path,
) -> None:
    _tree(
        tmp_path,
        {
            ".gitattributes": "src/locales/*.json linguist-generated\n*.min.js -diff linguist-generated\n",
            "src/locales/en.json": "{}",
            "src/locales/fr.json": "{}",
            "src/app.min.js": "x",
        },
    )
    result = inventory.collect(tmp_path)
    assert result["groups"] == []
    assert result["skipped"]["gitattributes"] == ["src/locales/*.json"]


def test_a_gitattributes_pattern_that_left_out_a_language_folder_is_named(
    tmp_path: Path,
) -> None:
    _tree(
        tmp_path,
        {
            ".gitattributes": "public/locales/fr/** linguist-generated\n",
            **{f"public/locales/{c}/common.json": "{}" for c in ("en", "fr", "de")},
        },
    )
    result = inventory.collect(tmp_path, source_language="en")
    (group,) = result["groups"]
    assert [t["language"] for t in group["translations"]] == ["de"]
    assert result["skipped"]["gitattributes"] == ["public/locales/fr/**"]


def test_a_gitattributes_pattern_that_left_out_no_locale_file_is_not_named(
    tmp_path: Path,
) -> None:
    _tree(
        tmp_path,
        {
            ".gitattributes": "res/drawable/** linguist-generated\n*.min.js linguist-generated\n",
            "res/drawable/icon.xml": "<x/>",
            "public/locales/en/common.json": "{}",
            "public/locales/en/app.min.js": "x",
        },
    )
    result = inventory.collect(tmp_path, source_language="en")
    assert result["skipped"]["gitattributes"] == []


def test_a_rails_file_whose_path_names_no_language_names_none(tmp_path: Path) -> None:
    # every file of a locale has the same root key: `models.yml` holding `en:`
    # is no `en` translation
    _tree(
        tmp_path,
        {
            "config/locales/en.yml": "en:\n  a: A\n",
            "config/locales/fr.yml": "fr:\n  a: B\n",
            "config/locales/models.yml": "en:\n  m: M\n",
        },
    )
    (group,) = inventory.collect(tmp_path, source_language="en")["groups"]
    assert [t["language"] for t in group["translations"]] == ["fr"]
    assert group["unmatched"] == [
        {"path": "config/locales/models.yml", "reason": "no-language"}
    ]


def test_a_rails_root_key_names_the_language_of_its_folder(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {f"config/locales/{c}/models.yml": f"{c}:\n  a: A\n" for c in ("en", "fr")},
    )
    result = inventory.collect(tmp_path, source_language="en")
    found = {t["language"] for g in result["groups"] for t in g["translations"]}
    sources = {g["source"]["path"] for g in result["groups"] if g["source"]}
    assert (found, sources) == ({"fr"}, {"config/locales/en/models.yml"})
    assert result["skipped"]["count"] == 0


def test_a_file_whose_lang_is_no_language_stays_in_its_group(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {f"custom/messages.{c}.yml": f"{c}:\n  a: A\n" for c in ("en", "fr", "foo")},
    )
    result = inventory.collect(
        tmp_path, globs=["custom/*.<lang>.yml"], source_language="en"
    )
    group = next(
        g for g in result["groups"] if g["pattern"] == "custom/messages.<lang>.yml"
    )
    assert [t["language"] for t in group["translations"]] == ["fr"]
    assert group["unmatched"] == [
        {"path": "custom/messages.foo.yml", "reason": "no-language"}
    ]


def test_a_file_whose_lang_is_no_language_is_never_the_source(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "translations/messages.en.xlf": _xliff("en"),
            "translations/messages.fr.xlf": _xliff("fr"),
            "translations/messages.old.xlf": _xliff(),
            "src/app.config.json": "{}",
        },
    )
    result = inventory.collect(
        tmp_path, globs=["src/**/*.<lang>.json"], source_language="en"
    )
    # a file named for no language joins only a group a language names
    (group,) = result["groups"]
    assert group["source"]["path"] == "translations/messages.en.xlf"
    assert group["unmatched"] == [
        {"path": "translations/messages.old.xlf", "reason": "no-language"}
    ]


def test_a_path_that_is_not_utf8_is_printable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(tmp_path, {"l/en.json": "{}"})
    monkeypatch.setattr(
        inventory, "walk", lambda *a, **k: iter(["l/en.json", "l/\udcff.json"])
    )
    result = inventory.collect(tmp_path, globs=["l/<lang>.json"])
    assert result["skipped"]["sample"] == ["l/\\udcff.json"]
    json.dumps(result, ensure_ascii=False).encode("utf-8")


def test_the_wildcards_keep_their_order(tmp_path: Path) -> None:
    folder = "/".join("abcdefghijk")
    _tree(tmp_path, {f"{folder}/en.json": "{}"})
    result = inventory.collect(tmp_path, globs=["*/" * 11 + "<lang>.json"])
    assert _patterns(result) == [f"{folder}/<lang>.json"]


def test_a_glob_is_cleaned_as_a_file_filter(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": "{}"})
    result = inventory.collect(tmp_path, globs=["./l//./<lang>.json"])
    assert _patterns(result) == ["l/<lang>.json"]


def test_an_unknown_source_language_fails(tmp_path: Path) -> None:
    done = _cli(tmp_path, "--repo", ".", "--source-language", "xx;rm")
    assert done.returncode == 1
    assert json.loads(done.stdout) == {
        "error": "unknown source language",
        "code": "unknown-language",
    }


@pytest.mark.parametrize(
    ("name", "known"),
    [("en", True), ("pt_BR", True), ("pt-br", True), ("xx", False), ("english", False)],
)
def test_is_language_follows_the_cli_rules(name: str, known: bool) -> None:
    assert inventory.is_language(name) is known
