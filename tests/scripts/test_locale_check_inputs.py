from __future__ import annotations

import gc
import os
import re
import weakref
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

import inventory
import json_parser
import locale_check
import pytest
import translation_check
import verify_changes
from locale_entries import Entry, Finding


def _tree(root: Path, files: Dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _group(
    fmt: Optional[str] = "KEYVALUEJSON",
    source: Optional[str] = "src/locales/en.json",
    translations: Optional[List[Dict[str, Any]]] = None,
    unmatched: Optional[List[Dict[str, str]]] = None,
    flags: Optional[List[str]] = None,
    gid: str = "g1",
) -> Dict[str, Any]:
    """One group as `inventory.collect` returns it."""
    return {
        "id": gid,
        "declared_by": "glob",
        "pattern": "src/locales/<lang>.json",
        "lang_map": {},
        "format": fmt,
        "source": None
        if source is None
        else {"path": source, "language": "en", "strings": 1, "words": 1},
        "source_language": {
            "code": "en" if source else None,
            "status": "detected" if source else "unclear",
            "candidates": ["en"] if source else [],
        },
        "translations": translations or [],
        "unmatched": unmatched or [],
        "missing": [],
        "flags": flags or [],
    }


def _translation(path: str, language: str, **extra: Any) -> Dict[str, Any]:
    return {
        "path": path,
        "language": language,
        "strings": 1,
        "words": None,
        "flags": [],
        **extra,
    }


def _collected(
    groups: List[Dict[str, Any]], skipped: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    skipped = skipped or {}
    return {
        "groups": groups,
        "errors": [],
        "skipped": {
            "count": len(skipped),
            "reasons": dict(Counter(skipped.values())),
            "sample": sorted(skipped)[:5],
            "files": skipped,
            "gitattributes": [],
        },
        "counts": {},
        "configs": [],
    }


@pytest.fixture
def fake_inventory(monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    """Make `inventory.collect` return `state["result"]` and record its arguments."""
    state: Dict[str, Any] = {"result": _collected([]), "calls": []}

    def collect(
        repo: Any,
        tx_configs: Any = (),
        gitapp_configs: Any = (),
        globs: Any = (),
        source_language: Any = None,
    ) -> Dict[str, Any]:
        state["calls"].append(
            (repo, list(tx_configs), list(gitapp_configs), list(globs), source_language)
        )
        result: Dict[str, Any] = state["result"]
        return result

    monkeypatch.setattr(inventory, "collect", collect)
    return state


def _by_path(found: locale_check.Inputs) -> Dict[str, locale_check.LocaleFile]:
    return {f.path: f for f in found.files}


# --- the inventory's groups, in-process ------------------------------------------


def test_default_globs_give_the_groups_with_no_group_argument(tmp_path: Path) -> None:
    repo = _tree(
        tmp_path,
        {
            "src/locales/en.json": '{"hi": "Hi", "bye": "Bye"}\n',
            "src/locales/de.json": '{"hi": "Hallo"}\n',
            "src/locales/fr.json": '{"hi": "Salut"}\n',
        },
    )
    found = locale_check.inputs(repo, source_language="en")
    files = _by_path(found)
    assert sorted(files) == [
        "src/locales/de.json",
        "src/locales/en.json",
        "src/locales/fr.json",
    ]
    assert files["src/locales/en.json"].role == "source"
    assert files["src/locales/en.json"].source_file is None
    for name in ("de", "fr"):
        item = files[f"src/locales/{name}.json"]
        assert (item.role, item.language, item.source_file, item.format) == (
            "translation",
            name,
            "src/locales/en.json",
            "KEYVALUEJSON",
        )
    assert found.flags == []


def test_group_arguments_go_to_the_inventory_as_given(
    fake_inventory: Dict[str, Any],
) -> None:
    locale_check.inputs(
        "repo",
        tx_configs=[".tx/config"],
        gitapp_configs=["transifex.yml"],
        globs=["po/<lang>.po"],
        source_language="en",
    )
    assert fake_inventory["calls"] == [
        ("repo", [".tx/config"], ["transifex.yml"], ["po/<lang>.po"], "en")
    ]


def test_a_file_that_fails_to_parse_is_checked_in_its_groups_format(
    tmp_path: Path,
) -> None:
    # the inventory reads a file no parser accepts as `not-locale`
    repo = _tree(
        tmp_path,
        {
            "src/locales/en.json": '{"hi": "Hi"}\n',
            "src/locales/de.json": '{"hi": ,}\n',
            "src/locales/fr.json": '{"hi": "Salut"}\n',
        },
    )
    found = locale_check.inputs(repo, source_language="en")
    broken = _by_path(found)["src/locales/de.json"]
    assert (broken.role, broken.format, broken.language, broken.source_file) == (
        "unknown",
        "KEYVALUEJSON",
        None,
        None,
    )


def test_every_unmatched_file_is_unknown(fake_inventory: Dict[str, Any]) -> None:
    fake_inventory["result"] = _collected(
        [
            _group(
                translations=[_translation("src/locales/de.json", "de")],
                unmatched=[
                    {"path": "src/locales/config.json", "reason": "no-language"},
                    {"path": "src/locales/old/de.json", "reason": "not-in-config"},
                    {"path": "src/locales/fr.json", "reason": "not-locale"},
                ],
            )
        ]
    )
    files = _by_path(locale_check.inputs("repo"))
    for path in (
        "src/locales/config.json",
        "src/locales/old/de.json",
        "src/locales/fr.json",
    ):
        assert (files[path].role, files[path].language, files[path].format) == (
            "unknown",
            None,
            "KEYVALUEJSON",
        )
    # an unknown file with no language is "not compared" as `language-unknown`
    item = files["src/locales/config.json"]
    result = translation_check.check(
        [Entry("hi", "Hi")], item.path, role=item.role, language=item.language
    )
    assert [n.reason for n in result.not_compared] == ["language-unknown"]


def test_roles_come_from_the_inventory(fake_inventory: Dict[str, Any]) -> None:
    fake_inventory["result"] = _collected(
        [
            _group(
                "PO",
                "locale/messages.pot",
                [_translation("locale/de/LC_MESSAGES/messages.po", "de")],
                gid="g1",
            ),
            _group(
                "ANDROID",
                "app/src/main/res/values/strings.xml",
                [_translation("app/src/main/res/values-fr/strings.xml", "fr")],
                gid="g2",
            ),
            _group(
                "XLIFF",
                "src/locale/messages.xlf",
                [_translation("src/locale/messages.de.xlf", "de")],
                gid="g3",
            ),
        ]
    )
    files = _by_path(locale_check.inputs("repo"))
    for source in (
        "locale/messages.pot",
        "app/src/main/res/values/strings.xml",
        "src/locale/messages.xlf",
    ):
        assert files[source].role == "source"
    assert files["app/src/main/res/values-fr/strings.xml"].source_file == (
        "app/src/main/res/values/strings.xml"
    )
    assert files["locale/de/LC_MESSAGES/messages.po"].format == "PO"
    assert files["src/locale/messages.de.xlf"].group == "g3"


def test_files_are_sorted_by_path(fake_inventory: Dict[str, Any]) -> None:
    fake_inventory["result"] = _collected(
        [
            _group(
                source="z/en.json",
                translations=[_translation("z/de.json", "de")],
                gid="g1",
            ),
            _group(
                source="a/en.json",
                translations=[_translation("a/de.json", "de")],
                gid="g2",
            ),
        ]
    )
    assert [f.path for f in locale_check.inputs("repo").files] == [
        "a/de.json",
        "a/en.json",
        "z/de.json",
        "z/en.json",
    ]


def test_a_group_with_no_source_file_gives_no_source_file(
    fake_inventory: Dict[str, Any],
) -> None:
    fake_inventory["result"] = _collected(
        [
            _group(
                source=None,
                translations=[_translation("src/locales/de.json", "de")],
                flags=["no-source"],
            )
        ]
    )
    # `no-source`: the source language is known but no file holds it
    fake_inventory["result"]["groups"][0]["source_language"] = {
        "code": "en",
        "status": "declared",
        "candidates": ["en"],
    }
    found = locale_check.inputs("repo")
    item = _by_path(found)["src/locales/de.json"]
    assert (item.role, item.source_file) == ("translation", None)
    assert found.flags == []
    result = translation_check.check(
        [Entry("hi", "Hallo")], item.path, role=item.role, language=item.language
    )
    assert [n.reason for n in result.not_compared] == ["no-source-file"]


def test_an_unclear_source_language_makes_every_file_unknown(tmp_path: Path) -> None:
    repo = _tree(
        tmp_path,
        {
            "src/locales/en.json": '{"hi": "Hi"}\n',
            "src/locales/de.json": '{"hi": "Hallo"}\n',
        },
    )
    found = locale_check.inputs(repo)
    assert {f.path: f.role for f in found.files} == {
        "src/locales/de.json": "unknown",
        "src/locales/en.json": "unknown",
    }
    assert {f.language for f in found.files} == {"de", "en"}
    assert found.flags == ["source-language-unclear"]

    found = locale_check.inputs(repo, source_language="en")
    assert {f.path: f.role for f in found.files} == {
        "src/locales/de.json": "translation",
        "src/locales/en.json": "source",
    }
    assert found.flags == []


def test_a_needs_lang_map_file_is_checked_as_its_transifex_code(tmp_path: Path) -> None:
    repo = _tree(
        tmp_path,
        {
            "src/locales/en.json": '{"hi": "Hi"}\n',
            "src/locales/pt-br.json": '{"hi": "Oi"}\n',
        },
    )
    item = _by_path(locale_check.inputs(repo, source_language="en"))[
        "src/locales/pt-br.json"
    ]
    assert item.language == "pt_BR"


def test_formats_outside_the_checked_ones_are_not_checked(
    fake_inventory: Dict[str, Any],
) -> None:
    fake_inventory["result"] = _collected(
        [
            _group(
                "CHROME",
                "_locales/en/messages.json",
                [_translation("_locales/de/messages.json", "de", flags=["unparsed"])],
                gid="g1",
            ),
            _group(
                "STRINGS",
                "en.lproj/Localizable.strings",
                [
                    _translation(
                        "de.lproj/Localizable.strings", "de", flags=["unparsed"]
                    )
                ],
                gid="g2",
            ),
            _group(
                None,
                None,
                unmatched=[{"path": "i18n/x.txt", "reason": "not-locale"}],
                gid="g3",
            ),
        ],
        skipped={
            "src/locales/fr.json": "too-large",
            "src/locales/it.json": "too-large",
            "package.json": "tooling",
        },
    )
    found = locale_check.inputs("repo")
    assert found.files == []
    assert found.not_checked == [
        {"file": "_locales/de/messages.json", "reason": "format", "format": "CHROME"},
        {"file": "_locales/en/messages.json", "reason": "format", "format": "CHROME"},
        {
            "file": "de.lproj/Localizable.strings",
            "reason": "format",
            "format": "STRINGS",
        },
        {
            "file": "en.lproj/Localizable.strings",
            "reason": "format",
            "format": "STRINGS",
        },
        {"file": "i18n/x.txt", "reason": "format", "format": None},
        # a file the inventory skipped as too large is named; a tooling one is not
        {"file": "src/locales/fr.json", "reason": "too-large", "format": None},
        {"file": "src/locales/it.json", "reason": "too-large", "format": None},
    ]


def test_a_too_large_file_is_named_from_the_real_inventory(tmp_path: Path) -> None:
    repo = _tree(
        tmp_path,
        {
            "src/locales/en.json": '{"hi": "Hi"}\n',
            "src/locales/de.json": '{"hi": "'
            + "a" * (inventory.MAX_FILE_BYTES + 1)
            + '"}\n',
        },
    )
    found = locale_check.inputs(repo, source_language="en")
    assert [f.path for f in found.files] == ["src/locales/en.json"]
    # the inventory gives its reason, so the report can name it
    assert found.not_checked == [
        {"file": "src/locales/de.json", "reason": "too-large", "format": None}
    ]


def test_the_checked_formats_are_the_supported_list() -> None:
    assert set(locale_check.CHECKED_FORMATS) == {
        "KEYVALUEJSON",
        "STRUCTURED_JSON",
        "ARB",
        "YML",
        "YAML_GENERIC",
        "PO",
        "ANDROID",
        "XLIFF",
    }


DETECTION = (
    Path(__file__).resolve().parents[2]
    / "plugin/skills/localize/references/detection.md"
)


def test_the_known_frameworks_are_the_localize_skills_library_names() -> None:
    lines = DETECTION.read_text(encoding="utf-8").splitlines()
    start = lines.index("| Dependency or file | Library | Wraps |") + 2
    names = set()
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        cell = line.split("|")[2].strip()
        names.update(re.findall(r"`([^`]+)`", cell) or [cell])
    assert set(locale_check.FRAMEWORKS) == names | {"i18next-icu"}


# --- the ICU decision ------------------------------------------------------------


TYPED = [Entry("n", "{count, plural, one {# item} other {# items}}")]
PLAIN = [Entry("hi", "Hello {name}")]


@pytest.mark.parametrize(
    ("framework", "plugin", "entries", "expected"),
    [
        ("react-intl", False, PLAIN, ("icu", False)),
        ("angular-i18n", False, PLAIN, ("icu", False)),
        ("lingui", False, PLAIN, ("icu", False)),
        ("next-intl", False, PLAIN, ("icu", False)),
        ("i18next", False, TYPED, ("i18next", True)),
        ("i18next", True, PLAIN, ("icu", False)),
        ("vue-i18n", False, TYPED, ("vue", False)),
        ("rails-i18n", False, PLAIN, ("rails", False)),
        ("android-resources", False, PLAIN, ("java", False)),
        (None, False, TYPED, ("icu", False)),
        ("none", False, TYPED, ("icu", False)),
        (None, False, PLAIN, ("generic", False)),
        (None, False, [Entry("d", "{when, date, short}")], ("generic", False)),
        (
            None,
            False,
            [Entry("g", "{g, select, female {She} other {They}}")],
            ("icu", False),
        ),
        (
            None,
            False,
            [Entry("p", "{n, selectordinal, one {#st} other {#th}}")],
            ("icu", False),
        ),
        (
            None,
            False,
            [Entry("w", "{n ,\n plural ,one {#} other {#}}")],
            ("icu", False),
        ),
        # a name with no token syntax of its own is no framework
        ("svelte-i18n", False, TYPED, ("icu", False)),
        ("svelte-i18n", False, PLAIN, ("generic", False)),
        # the source text of a bilingual entry counts
        (None, False, [Entry("x", "", source=TYPED[0].text)], ("icu", False)),
        (
            None,
            False,
            [Entry("p", plurals={"0": ""}, source="x", source_plural=TYPED[0].text)],
            ("icu", False),
        ),
    ],
)
def test_the_icu_decision_follows_the_framework(
    framework: Optional[str], plugin: bool, entries: List[Entry], expected: Any
) -> None:
    assert locale_check.file_syntax(framework, plugin, entries) == expected


def _syntaxes(result: Dict[str, Any]) -> Dict[str, str]:
    return {f["file"]: f["syntax"] for f in result["per_file"]}


def test_a_framework_with_no_syntax_of_its_own_detects_icu(tmp_path: Path) -> None:
    repo = _tree(
        tmp_path,
        {
            "src/locales/en.json": '{"n": "{count, plural, one {# item} othr {# items}}"}\n'
        },
    )
    found = locale_check.inputs(repo, source_language="en")
    result = locale_check.check(repo, found, ["svelte-i18n"])
    assert _syntaxes(result) == {"src/locales/en.json": "icu"}
    assert [f["rule"] for f in result["findings"]] == ["plural-category-unknown"]


def test_a_translation_takes_the_syntax_of_its_source(tmp_path: Path) -> None:
    repo = _tree(
        tmp_path,
        {
            "src/locales/en.json": (
                '{"items": "You have {count, plural, one {# item} other {# items}}'
                ' in {place}"}\n'
            ),
            "src/locales/ja.json": '{"items": "{place}に{count}個のアイテムがあります"}\n',
        },
    )
    result = locale_check.check(repo, locale_check.inputs(repo, source_language="en"))
    assert _syntaxes(result) == {
        "src/locales/en.json": "icu",
        "src/locales/ja.json": "icu",
    }
    # only the source's plural, which isn't its whole value
    assert [f["rule"] for f in result["findings"]] == ["plural-not-whole"]


def test_a_file_with_no_parsed_source_decides_its_own_syntax(tmp_path: Path) -> None:
    typed = '{"n": "{count, plural, one {# x} other {# xs}}"}\n'
    repo = _tree(
        tmp_path,
        {
            "a/en.json": typed,
            "a/de.json": '{"n": "{count} Dinge"}\n',
            "a/x.json": '{"n": "Hallo {name}"}\n',
            "b/en.json": '{"n": ,}\n',
            "b/de.json": typed,
        },
    )

    def item(path: str, role: str, source: Optional[str] = None) -> Any:
        language = {"source": "en", "translation": "de"}.get(role)
        return locale_check.LocaleFile(
            path, role, "KEYVALUEJSON", language, source, path[0]
        )

    found = locale_check.Inputs(
        files=[
            item("a/de.json", "translation", "a/en.json"),
            item("a/en.json", "source"),
            item("a/x.json", "unknown"),
            item("b/de.json", "translation", "b/en.json"),
            item("b/en.json", "source"),
        ]
    )
    result = locale_check.check(repo, found)
    assert _syntaxes(result) == {
        "a/de.json": "icu",
        "a/en.json": "icu",
        "a/x.json": "generic",
        "b/de.json": "icu",
        "b/en.json": "generic",
    }
    assert [(f["file"], f["rule"]) for f in result["findings"]] == [
        ("b/en.json", "file-parse")
    ]


XLIFF_ICU_SOURCE = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">\n'
    ' <file source-language="en" datatype="plaintext" original="ng2.template">\n'
    "  <body>\n"
    '   <trans-unit id="a"><source>{count, plural, one {# item} other {# items}}'
    "</source></trans-unit>\n"
    "  </body>\n </file>\n</xliff>\n"
)


def test_icu_in_the_source_text_of_an_xliff_file_is_detected(tmp_path: Path) -> None:
    repo = _tree(tmp_path, {"src/locale/messages.xlf": XLIFF_ICU_SOURCE})
    result = locale_check.check(repo, locale_check.inputs(repo, source_language="en"))
    assert _syntaxes(result) == {"src/locale/messages.xlf": "icu"}
    assert result["findings"] == []


def _angular(units: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" ?>\n'
        '<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">\n'
        '  <file source-language="en-US" datatype="plaintext" original="ng2.template">\n'
        "    <body>\n" + units + "    </body>\n  </file>\n</xliff>\n"
    )


NAME = '<x id="INTERPOLATION" equiv-text="{{ name }}"/>'
COUNT = '<x id="INTERPOLATION" equiv-text="{{ count }}"/>'
PLURAL = "{VAR_PLURAL, plural, =0 {none} one {one item} other {%s items}}" % COUNT


def test_angular_inline_elements_are_markup_not_icu(tmp_path: Path) -> None:
    source = _angular(
        f'      <trans-unit id="hi" datatype="html"><source>Hello {NAME}</source>'
        "</trans-unit>\n"
        f'      <trans-unit id="n" datatype="html"><source>{PLURAL}</source>'
        "</trans-unit>\n"
    )
    de_plural = PLURAL.replace("item", "Ding")
    translation = _angular(
        f'      <trans-unit id="hi" datatype="html"><source>Hello {NAME}</source>'
        f"<target>Hallo {NAME}</target></trans-unit>\n"
        f'      <trans-unit id="bye" datatype="html"><source>Bye {NAME}</source>'
        "<target>Tschüss</target></trans-unit>\n"
        f'      <trans-unit id="n" datatype="html"><source>{PLURAL}</source>'
        f"<target>{de_plural}</target></trans-unit>\n"
    )
    repo = _tree(
        tmp_path,
        {"src/locale/messages.xlf": source, "src/locale/messages.de.xlf": translation},
    )
    found = locale_check.inputs(repo, source_language="en")
    result = locale_check.check(repo, found, ["angular-i18n"])
    assert set(_syntaxes(result).values()) == {"icu"}
    # the dropped <x/> is a markup difference; no brace in an attribute is ICU
    assert [(f["file"], f["key"], f["rule"]) for f in result["findings"]] == [
        ("src/locale/messages.de.xlf", "bye", "markup-differs")
    ]


def test_each_group_takes_its_own_framework(tmp_path: Path) -> None:
    repo = _tree(
        tmp_path,
        {
            "web/locales/en.json": '{"hi": "Hi {{name}}"}\n',
            "web/locales/de.json": '{"hi": "Hallo {{nmae}}"}\n',
            "api/config/locales/en.yml": 'en:\n  hi: "Hi %{name}"\n',
            "api/config/locales/de.yml": 'de:\n  hi: "Hallo %{nmae}"\n',
        },
    )
    globs = ["web/locales/<lang>.json", "api/config/locales/<lang>.yml"]
    found = locale_check.inputs(repo, globs=globs, source_language="en")
    group = {f.path: f.group for f in found.files}
    web, api = group["web/locales/en.json"], group["api/config/locales/en.yml"]
    assert web != api
    result = locale_check.check(repo, found, [f"{web}=i18next", f"{api}=rails-i18n"])
    assert _syntaxes(result) == {
        "api/config/locales/de.yml": "rails",
        "api/config/locales/en.yml": "rails",
        "web/locales/de.json": "i18next",
        "web/locales/en.json": "i18next",
    }
    assert [(f["file"], f["rule"]) for f in result["findings"]] == [
        ("api/config/locales/de.yml", "variable-not-in-source"),
        ("web/locales/de.json", "variable-not-in-source"),
    ]


def test_i18next_icu_applies_to_its_group_only(tmp_path: Path) -> None:
    repo = _tree(
        tmp_path,
        {
            "web/locales/en.json": '{"hi": "Hi {name}"}\n',
            "web/locales/de.json": '{"hi": "Hallo {nmae}"}\n',
            "api/locales/en.json": '{"hi": "Hi {{name}}"}\n',
            "api/locales/de.json": '{"hi": "Hallo {{name}}"}\n',
        },
    )
    globs = ["web/locales/<lang>.json", "api/locales/<lang>.json"]
    found = locale_check.inputs(repo, globs=globs, source_language="en")
    group = {f.path: f.group for f in found.files}
    web, api = group["web/locales/en.json"], group["api/locales/en.json"]
    result = locale_check.check(repo, found, [f"{web}=i18next-icu", f"{api}=i18next"])
    assert _syntaxes(result) == {
        "api/locales/de.json": "i18next",
        "api/locales/en.json": "i18next",
        "web/locales/de.json": "icu",
        "web/locales/en.json": "icu",
    }
    assert [(f["file"], f["rule"]) for f in result["findings"]] == [
        ("web/locales/de.json", "variable-not-in-source")
    ]
    # the plugin was named, not assumed
    assert result["flags"] == []


XLIFF_WITH_TARGET = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">\n'
    ' <file source-language="en" target-language="fr" datatype="plaintext"'
    ' original="x">\n'
    "  <body>\n"
    '   <trans-unit id="a"><source>Hi</source><target>Salut</target></trans-unit>\n'
    "  </body>\n </file>\n</xliff>\n"
)


def test_an_xml_file_outside_values_is_not_read_as_android(tmp_path: Path) -> None:
    repo = _tree(tmp_path, {"locales/fr.xml": XLIFF_WITH_TARGET})
    found = locale_check.inputs(repo, globs=["locales/<lang>.xml"])
    assert found.files == []
    assert found.not_checked == [
        {"file": "locales/fr.xml", "reason": "format", "format": None}
    ]


def test_a_broken_android_file_in_a_group_with_no_format_is_unparseable(
    tmp_path: Path,
) -> None:
    repo = _tree(tmp_path, {"res/values-fr/strings.xml": "<resources>\n  <string"})
    found = locale_check.inputs(repo, globs=["res/values-<lang>/strings.xml"])
    assert [(f.path, f.format) for f in found.files] == [
        ("res/values-fr/strings.xml", "ANDROID")
    ]
    result = locale_check.check(repo, found)
    assert [u["file"] for u in result["unparseable"]] == ["res/values-fr/strings.xml"]


# --- no listing of its own -------------------------------------------------------


def test_the_check_never_lists_or_walks_the_repo(
    tmp_path: Path, fake_inventory: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(
        tmp_path,
        {
            "src/locales/en.json": '{"hi": "Hi {name}"}\n',
            "src/locales/de.json": '{"hi": "Hallo {nmae}"}\n',
            "src/locales/x.json": '{"hi": "Hi"}\n',
        },
    )
    fake_inventory["result"] = _collected(
        [
            _group(
                translations=[_translation("src/locales/de.json", "de")],
                unmatched=[{"path": "src/locales/x.json", "reason": "no-language"}],
            )
        ]
    )

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the check listed the repo")

    for name in ("scandir", "walk", "listdir"):
        monkeypatch.setattr(os, name, refuse)
    monkeypatch.setattr(Path, "iterdir", refuse)
    monkeypatch.setattr(Path, "glob", refuse)
    monkeypatch.setattr(Path, "rglob", refuse)
    found = locale_check.inputs(tmp_path)
    assert len(found.files) == 3
    result = locale_check.check(tmp_path, found)
    assert result["files"]["checked"] == 3
    assert [f["rule"] for f in result["findings"]] == ["variable-not-in-source"]


def test_a_broken_file_in_a_group_with_no_format_is_read_by_its_extension(
    tmp_path: Path,
) -> None:
    # no file of the group parses, so the inventory gives the group no format
    repo = _tree(tmp_path, {"texts/de.json": '{"a": ,}\n'})
    found = locale_check.inputs(repo, globs=["texts/<lang>.json"])
    assert [(f.path, f.role, f.format) for f in found.files] == [
        ("texts/de.json", "unknown", "KEYVALUEJSON")
    ]


# --- a file in two groups ---------------------------------------------------------


def test_a_file_in_two_groups_is_checked_once(fake_inventory: Dict[str, Any]) -> None:
    de = _translation("src/locales/de.json", "de")
    fake_inventory["result"] = _collected(
        [
            _group(
                source=None,
                unmatched=[{"path": "src/locales/de.json", "reason": "not-in-config"}],
                gid="g1",
            ),
            _group(translations=[de], gid="g2"),
            _group("STRUCTURED_JSON", translations=[de], gid="g3"),
        ]
    )
    found = locale_check.inputs("repo")
    assert [(f.path, f.role, f.format, f.group) for f in found.files] == [
        ("src/locales/de.json", "translation", "KEYVALUEJSON", "g2"),
        ("src/locales/en.json", "source", "KEYVALUEJSON", "g2"),
    ]


def test_the_inventory_errors_and_configs_are_passed_on(
    fake_inventory: Dict[str, Any],
) -> None:
    collected = _collected([])
    collected["errors"] = [{"file": "x.yml", "error": "not-gitapp"}]
    collected["configs"] = [{"path": "x.yml", "type": "gitapp", "linked": True}]
    fake_inventory["result"] = collected
    found = locale_check.inputs("repo")
    assert found.errors == [{"file": "x.yml", "error": "not-gitapp"}]
    assert found.configs == [{"path": "x.yml", "type": "gitapp", "linked": True}]


# --- the parse and the held-back plurals -------------------------------------------


def _one(path: str, fmt: str = "KEYVALUEJSON") -> locale_check.Inputs:
    return locale_check.Inputs(
        files=[locale_check.LocaleFile(path, "unknown", fmt, None, None, "g1")]
    )


def test_a_path_the_guard_refuses_at_read_time_is_not_checked(tmp_path: Path) -> None:
    repo = _tree(tmp_path / "repo", {".env": "A=1\n"})
    result = locale_check.check(repo, _one(".env"))
    assert result["not_checked"]["sample"] == [
        {"file": ".env", "reason": "secret", "format": "KEYVALUEJSON"}
    ]
    assert result["files"]["checked"] == 0
    outside = _tree(tmp_path, {"outside.json": "{}\n"}) / "outside.json"
    try:
        os.symlink(str(outside), str(repo / "de.json"))
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create symlinks here: {type(exc).__name__}")
    linked = locale_check.check(repo, _one("de.json"))
    assert linked["not_checked"]["sample"] == [
        {"file": "de.json", "reason": "unsafe-path", "format": "KEYVALUEJSON"}
    ]


def test_a_parse_is_dropped_after_its_last_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for code in ("en", "de", "es", "fr", "it", "nl"):
        _tree(tmp_path, {f"src/locales/{code}.json": '{"hi": "Hi {name}"}\n'})
    parses: List["weakref.ref[locale_check._Parsed]"] = []
    alive_at_each_parse: List[int] = []
    real_parse = locale_check._parse

    def parse(
        repo: Any, item: locale_check.LocaleFile, strict: bool = True
    ) -> locale_check._Parsed:
        gc.collect()
        alive_at_each_parse.append(sum(ref() is not None for ref in parses))
        parsed = real_parse(repo, item, strict)
        parses.append(weakref.ref(parsed))
        return parsed

    monkeypatch.setattr(locale_check, "_parse", parse)
    found = locale_check.inputs(tmp_path, source_language="en")
    assert locale_check.check(tmp_path, found)["files"]["checked"] == 6
    # the source's parse and the file just checked, not every earlier one
    assert max(alive_at_each_parse) <= 2


def test_a_file_that_cannot_be_read_is_unparseable_and_not_fixable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: Any) -> Any:
        raise OSError("denied")

    monkeypatch.setattr(locale_check, "read_for_parse", refuse)
    repo = _tree(tmp_path, {"a/en.json": "{}\n"})
    result = locale_check.check(repo, _one("a/en.json"))
    assert result["unparseable"] == [
        {
            "file": "a/en.json",
            "errors": [{"line": 1, "message": "the file can't be read"}],
        }
    ]
    assert result["per_file"][0]["fixable"] is False


def test_a_file_nested_too_deep_is_unparseable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def deep(*args: Any) -> Any:
        raise RecursionError

    monkeypatch.setitem(verify_changes.PARSERS, "KEYVALUEJSON", deep)
    # a full check reads a JSON file with the parser that keeps refused plurals
    monkeypatch.setattr(json_parser, "parse_catalog", deep)
    repo = _tree(tmp_path, {"a/en.json": "{}\n"})
    result = locale_check.check(repo, _one("a/en.json"))
    assert result["unparseable"][0]["errors"] == [
        {"line": 1, "message": "nested too deep"}
    ]


def _plural(key: str, rule: str) -> Finding:
    return Finding("x.po", 1, "plural", rule, key=key, rules=[rule])


def test_held_back_po_plurals_skip_a_pot_and_untranslated_entries() -> None:
    entries = [
        Entry("a", plurals={"0": "x", "1": "y"}),
        Entry("b", plurals={"0": "", "1": ""}),
        Entry("c", plurals={"0": "x", "1": "y", "2": "z"}),
    ]
    po = locale_check.LocaleFile("de.po", "translation", "PO", "ru", None, "g1")
    assert locale_check._held_back(po, entries, [], 3, None) == ["a"]
    pot = locale_check.LocaleFile("de.pot", "translation", "PO", "ru", None, "g1")
    assert locale_check._held_back(pot, entries, [], 3, None) == []
    # a key both checks hold back is named once, in the order found
    found = [
        _plural("c", "plural-category-missing"),
        _plural("a", "plural-other-missing"),
    ]
    assert locale_check._held_back(po, entries, found, 3, None) == ["c", "a"]


def test_findings_on_one_line_sort_by_type_before_key() -> None:
    plural = Finding("f", 3, "plural", "r", key="a")
    syntax = Finding("f", 3, "syntax", "r", key="b")
    assert sorted([plural, syntax], key=locale_check._order) == [syntax, plural]
