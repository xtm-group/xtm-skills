"""Unit tests for the shared `.tx/config` reader and config check."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest
from tx_config import DEFAULT_HOST, REST_HOST, check, key, lang_map, parse

CONFIG = """\
# Transifex config
[main]
host = https://app.transifex.com
lang_map = pt_BR: pt-BR

[o:eval-org:p:web-app:r:en-json]
file_filter = src/locales/<lang>.json
source_file = src/locales/en.json
source_lang = en
type = KEYVALUEJSON

; legacy section
[web-app.messages-po]
file_filter = locale/<lang>/messages.po
source_file = locale/en/messages.po
source_lang = en
type = PO
trans.pt_BR = locale/pt-BR/messages.po
"""

SECTION = """\
[main]
host = https://app.transifex.com

[o:eval-org:p:storefront:r:en-json]
file_filter = src/locales/<lang>.json
source_file = src/locales/en.json
source_lang = en
type = KEYVALUEJSON
"""

FILES = ["src/locales/en.json"]


def _project(
    languages: List[str], source: str = "en", new: bool = False
) -> Dict[str, Any]:
    return {
        "organization": "eval-org",
        "slug": "storefront",
        "source": source,
        "languages": languages,
        "new": new,
    }


def _check(
    text: Optional[str],
    targets: List[str],
    languages: List[str],
    source: str = "en",
    files: List[str] = FILES,
    **project: Any,
) -> Dict[str, Any]:
    return check(text, files, "en", targets, {**_project(languages, source), **project})


def _kinds(result: Dict[str, Any]) -> List[str]:
    return [problem["kind"] for problem in result["problems"]]


def _with(line: str) -> str:
    return SECTION + line + "\n"


def test_hosts_are_the_public_ones() -> None:
    assert DEFAULT_HOST == "https://app.transifex.com"
    assert REST_HOST == "https://rest.api.transifex.com"


# parse


def test_parse_main_and_both_section_forms() -> None:
    parsed = parse(CONFIG)
    assert parsed["host"] == "https://app.transifex.com"
    assert parsed["main"] == {
        "host": "https://app.transifex.com",
        "lang_map": "pt_BR: pt-BR",
    }
    first, legacy = parsed["sections"]
    assert first["id"] == "o:eval-org:p:web-app:r:en-json"
    assert (first["organization"], first["project"], first["resource"]) == (
        "eval-org",
        "web-app",
        "en-json",
    )
    assert first["keys"]["source_file"] == "src/locales/en.json"
    assert (legacy["organization"], legacy["project"], legacy["resource"]) == (
        None,
        "web-app",
        "messages-po",
    )
    assert legacy["keys"]["trans.pt_BR"] == "locale/pt-BR/messages.po"


def test_parse_crlf_gives_the_same_result() -> None:
    assert parse(CONFIG.replace("\n", "\r\n")) == parse(CONFIG)


def test_parse_without_main() -> None:
    assert parse("[o:a:p:b:r:c]\nsource_file = s.json\n")["host"] is None


@pytest.mark.parametrize(
    "header",
    ["[o:a:p:b]", "[x:a:p:b:r:c]", "[web-app]", "[a.b.c]", "[o:a:p:b.r]", "[DEFAULT]"],
)
def test_parse_refuses_a_bad_section_name(header: str) -> None:
    with pytest.raises(ValueError):
        parse(f"[main]\nhost = h\n\n{header}\nsource_file = s\n")


def test_parse_refuses_text_that_is_not_ini() -> None:
    with pytest.raises(ValueError):
        parse("host = h\n[main]\n")


# lang_map and key


def test_lang_map_splits_as_the_cli_does() -> None:
    assert lang_map("pt_BR: pt-BR, zh_Hans:zh") == {"pt_BR": "pt-BR", "zh_Hans": "zh"}
    assert lang_map("") == {}


@pytest.mark.parametrize("value", ["pt_BR", "pt_BR: pt-BR,", "a: b: c", ": pt-BR"])
def test_lang_map_refuses_a_malformed_pair(value: str) -> None:
    with pytest.raises(ValueError):
        lang_map(value)


def test_key_ignores_case_and_separator() -> None:
    assert key("pt-BR") == key("pt_BR") == key("PT_br") == "ptbr"


# check: languages


def test_form_difference_needs_its_lang_map() -> None:
    without = _check(SECTION, ["pt-BR"], ["pt_BR"])
    assert without["problems"] == [
        {
            "kind": "languages",
            "code": "pt-BR",
            "status": "form",
            "candidates": ["pt_BR"],
        }
    ]
    assert _check(_with("lang_map = pt_BR: pt-BR"), ["pt-BR"], ["pt_BR"])["ok"]


def test_main_lang_map_counts_too() -> None:
    text = SECTION.replace(
        "host = https://app.transifex.com\n", "host = h\nlang_map = pt_BR: pt-BR\n"
    )
    assert _check(text, ["pt-BR"], ["pt_BR"])["ok"]


def test_unmatched_code_lists_same_language_candidates() -> None:
    result = _check(None, ["zh"], ["de", "zh_Hant", "zh_Hans"])
    assert result["problems"] == [
        {
            "kind": "languages",
            "code": "zh",
            "status": "none",
            "candidates": ["zh_Hans", "zh_Hant"],
        }
    ]


@pytest.mark.parametrize("text", [None, SECTION])
def test_ambiguous_code(text: Optional[str]) -> None:
    result = _check(text, ["pt-br"], ["pt_BR", "pt-BR", "pt_PT"])
    assert result["problems"] == [
        {
            "kind": "languages",
            "code": "pt-br",
            "status": "ambiguous",
            "candidates": ["pt-BR", "pt_BR", "pt_PT"],
        }
    ]


def test_candidates_are_capped_at_five() -> None:
    project = ["es_AR", "es_CL", "es_CO", "es_ES", "es_MX", "es_PE"]
    result = _check(None, ["es-US"], project)
    assert result["problems"][0]["candidates"] == sorted(project)[:5]


# check: the language difference


def test_all_matching() -> None:
    result = _check(SECTION, ["de", "fr"], ["de", "fr"])
    assert result == {"ok": True, "problems": [], "unmapped": [], "extra_languages": []}


def test_different_source() -> None:
    result = _check(None, ["de"], ["de"], source="de")
    assert result["problems"] == [{"kind": "source", "repo": "en", "project": "de"}]


def test_section_source_lang_that_differs() -> None:
    result = _check(SECTION, ["de"], ["de"], source="en_US")
    assert result["problems"] == [
        {"kind": "source", "repo": "en", "project": "en_US"},
        {
            "kind": "source",
            "section": "o:eval-org:p:storefront:r:en-json",
            "value": "en",
        },
    ]


def test_form_only_is_no_difference_before_any_config() -> None:
    result = check(None, FILES, "en-US", ["pt-BR"], _project(["pt_BR"], "en_US"))
    assert result["ok"]


@pytest.mark.parametrize("text", [None, SECTION])
def test_missing_repo_language(text: Optional[str]) -> None:
    assert _kinds(_check(text, ["de", "it"], ["de"])) == ["languages"]


@pytest.mark.parametrize("text", [None, SECTION])
def test_only_extra_project_languages_is_no_difference(text: Optional[str]) -> None:
    result = _check(text, ["de"], ["ja", "de", "fr"])
    assert result["ok"]
    assert result["extra_languages"] == ["fr", "ja"]


@pytest.mark.parametrize("text", [None, SECTION])
def test_extra_and_missing_is_a_difference(text: Optional[str]) -> None:
    result = _check(text, ["de", "it"], ["de", "ja"])
    assert _kinds(result) == ["languages"]
    assert result["extra_languages"] == ["ja"]


# check: a new project against the language list


LIST = ["de", "en", "fr", "pt_BR", "pt_PT", "sr", "sr@latin", "zh_Hans", "zh_Hant"]


def _new(targets: List[str], source: str = "en") -> Dict[str, Any]:
    return check(None, FILES, source, targets, _project(LIST, source="", new=True))


def test_new_project_codes_found_in_the_list() -> None:
    result = _new(["pt-br", "sr@latin", "de"])
    assert result == {"ok": True, "problems": [], "unmapped": [], "extra_languages": []}


def test_new_project_code_with_candidates() -> None:
    assert _new(["zh"])["problems"] == [
        {
            "kind": "languages",
            "code": "zh",
            "status": "none",
            "candidates": ["zh_Hans", "zh_Hant"],
        }
    ]


def test_new_project_unknown_source() -> None:
    assert _new(["de"], source="xx")["problems"] == [
        {"kind": "source", "repo": "xx", "project": None}
    ]


# check: unmapped files


def test_unmapped_files_normalize_paths() -> None:
    text = SECTION.replace(
        "source_file = src/locales/en.json", "source_file = ./src\\locales\\en.json"
    )
    files = ["src\\locales\\en.json", "./apps/admin/en.json", "apps/admin/en.json"]
    result = _check(text, ["de"], ["de"], files=files)
    assert result["unmapped"] == ["apps/admin/en.json"]
    assert result["problems"] == [{"kind": "unmapped", "file": "apps/admin/en.json"}]


# check: what the config check refuses


@pytest.mark.parametrize(
    "line",
    [
        "minimum_perc = 10 # comment",
        "minimum_perc = 10; comment",
        'resource_name = "Messages"',
        "resource_name = `Messages`",
        "resource_name = Messages\\",
    ],
)
def test_value_the_cli_reads_differently(line: str) -> None:
    problems = _check(_with(line), ["de"], ["de"])["problems"]
    assert problems == [
        {
            "kind": "value",
            "section": "o:eval-org:p:storefront:r:en-json",
            "key": line.split(" ")[0],
        }
    ]


def test_lang_map_key_that_is_not_a_project_language() -> None:
    result = _check(_with("lang_map = ja: ja-JP"), ["de"], ["de"])
    assert result["problems"] == [
        {
            "kind": "lang_map",
            "section": "o:eval-org:p:storefront:r:en-json",
            "code": "ja",
        }
    ]


def test_duplicate_section() -> None:
    text = SECTION + "\n[o:eval-org:p:storefront:r:en-json]\nsource_lang = en\n"
    assert _kinds(_check(text, ["de"], ["de"])) == ["duplicate"]


def test_more_than_one_organization() -> None:
    text = (
        SECTION
        + "\n[o:other-org:p:storefront:r:x]\nsource_file = src/locales/en.json\nsource_lang = en\n"
    )
    result = _check(text, ["de"], ["de"])
    assert result["problems"] == [
        {"kind": "organizations", "organizations": ["eval-org", "other-org"]}
    ]


@pytest.mark.parametrize(
    "text",
    [
        "host = h\n[main]\n",
        "[main]\nhost = h\n\n[web-app]\nx = 1\n",
        "[main]\nlang_map = pt_BR\n",
    ],
)
def test_unreadable(text: str) -> None:
    result = _check(text, ["de"], ["de"])
    assert _kinds(result) == ["unreadable"]
    assert not result["ok"]


def test_no_text_checks_only_languages_and_source() -> None:
    result = _check(None, ["de"], ["de"], files=["never/mapped.json"])
    assert result["ok"]
    assert result["unmapped"] == []


# check: review fixes


def test_candidates_put_the_matching_codes_first() -> None:
    project = ["zh", "zh_CN", "zh_HK", "zh_Hans", "zh_Hant", "zh_SG", "zh_TW"]
    problems = _check(SECTION, ["zh-tw"], project)["problems"]
    assert problems[0]["status"] == "form"
    assert problems[0]["candidates"][0] == "zh_TW"


def test_other_projects_sections_are_not_checked() -> None:
    text = (
        SECTION
        + "\n[o:eval-org:p:docs:r:x]\nsource_file = docs/en.md\nsource_lang = en_US\nlang_map = es_ES: es\n"
    )
    result = _check(text, ["de"], ["de"], files=["src/locales/en.json", "docs/en.md"])
    assert result["ok"], result["problems"]


def test_no_section_of_this_project_checks_the_languages() -> None:
    result = _check("[main]\nhost = h\n", ["de", "xx"], ["de"])
    assert result["problems"] == [
        {"kind": "unmapped", "file": "src/locales/en.json"},
        {"kind": "languages", "code": "xx", "status": "none", "candidates": []},
    ]


def test_new_project_section_source_is_the_repo_source() -> None:
    for source in ("", None):
        result = check(
            SECTION, FILES, "en", ["de"], {**_project(LIST, new=True), "source": source}
        )
        assert result["ok"], result["problems"]


def test_continuation_line_is_refused() -> None:
    assert _kinds(_check(_with("resource_name = a\n\tb"), ["de"], ["de"])) == ["value"]


def test_no_host_is_unreadable() -> None:
    text = "[o:eval-org:p:storefront:r:en-json]\nsource_file = src/locales/en.json\nsource_lang = en\n"
    assert _kinds(_check(text, ["de"], ["de"])) == ["unreadable"]


def test_extra_languages_leave_out_mapped_codes() -> None:
    result = _check(
        _with("lang_map = zh_CN: zh-Hans"), ["de", "zh-Hans"], ["de", "fr", "zh_CN"]
    )
    assert result["ok"]
    assert result["extra_languages"] == ["fr"]
