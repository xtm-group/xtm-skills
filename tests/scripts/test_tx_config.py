"""Unit tests for the shared `.tx/config` reader and config check."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest
from tx_config import check, cli_value, lang_map, parse, read_ini, safe_read

SCRIPT = Path(__file__).resolve().parents[2] / "plugin" / "scripts" / "tx_config.py"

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


def test_parse_refuses_keys_above_the_first_section() -> None:
    # the CLI skips them, so a host there is no host
    with pytest.raises(ValueError, match="keys outside"):
        parse("host = h\n[main]\nhost = h\n")


# the INI reader, as the CLI's reader splits a text


def test_read_ini_reads_lines_as_the_cli_does() -> None:
    text = (
        "top = 1\n"
        "  [main] ; the main section\n"
        "host: https://a\n"
        "  lang_map = x  \r\n"
        "# note\n"
        "[ spaced ]\n"
        "k = 1\n"
        "[main]\n"
        "host = https://b\n"
    )
    assert read_ini(text) == {
        "DEFAULT": {"top": "1"},
        "main": {"host": "https://b", "lang_map": "x"},
        " spaced ": {"k": "1"},
    }


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("[main]\nhost = h\nbare\n", 3),
        ("[main]\n= value\n", 2),
        ("[main\n", 1),
        ("[]\nx = 1\n", 1),
    ],
    ids=["no-delimiter", "empty-key", "unclosed-section", "empty-section"],
)
def test_read_ini_refuses_a_line_the_cli_refuses(text: str, line: int) -> None:
    with pytest.raises(ValueError, match=f"at line {line}$"):
        read_ini(text)


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("a # note", "a"),
        ("a;note", "a"),
        ('"a"', "a"),
        ("'a' ; note", "a"),
        ('""', ""),
        ("'a'b'", "'a'b'"),
        ('"a#b"', '"a'),
    ],
)
def test_cli_value_reads_a_value_as_the_cli_does(raw: str, value: str) -> None:
    assert cli_value(raw) == value


# lang_map and the match rule


def test_lang_map_splits_as_the_cli_does() -> None:
    assert lang_map("pt_BR: pt-BR, zh_Hans:zh") == {"pt_BR": "pt-BR", "zh_Hans": "zh"}
    assert lang_map("") == {}


@pytest.mark.parametrize("value", ["pt_BR", "pt_BR: pt-BR,", "a: b: c", ": pt-BR"])
def test_lang_map_refuses_a_malformed_pair(value: str) -> None:
    with pytest.raises(ValueError):
        lang_map(value)


def test_lang_map_keeps_a_tab_as_the_cli_does() -> None:
    assert lang_map("pt_BR:\tpt-BR") == {"pt_BR": "\tpt-BR"}


def test_codes_match_with_dash_as_underscore_and_case_ignored() -> None:
    assert _check(SECTION, ["PT-br"], ["pt_BR"])["problems"][0]["status"] == "form"
    assert _check(SECTION, ["ptBR"], ["pt_BR"])["problems"][0]["status"] == "none"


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


def test_section_source_lang_that_only_repeats_the_repo_source() -> None:
    result = _check(SECTION, ["de"], ["de"], source="en_US")
    assert result["problems"] == [{"kind": "source", "repo": "en", "project": "en_US"}]


def test_section_source_lang_that_differs() -> None:
    text = SECTION.replace("source_lang = en", "source_lang = fr")
    result = _check(text, ["de"], ["de"])
    assert result["problems"] == [
        {
            "kind": "source",
            "section": "o:eval-org:p:storefront:r:en-json",
            "value": "fr",
        }
    ]


def test_section_without_source_lang_uses_the_project_source() -> None:
    text = SECTION.replace("source_lang = en\n", "")
    assert _check(text, ["de"], ["de"])["ok"] is True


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


@pytest.mark.parametrize(
    "source", ["src//locales/en.json", "src/./locales/en.json", '"src/locales/en.json"']
)
def test_a_source_file_the_cli_reads_as_mapped_is_not_unmapped(source: str) -> None:
    # as `resources` reads it, so the two never disagree on a mapped file
    text = SECTION.replace(
        "source_file = src/locales/en.json", f"source_file = {source}"
    )
    result = _check(text, ["de"], ["de"], files=["src/locales/en.json"])
    assert result["unmapped"] == []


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


def test_unreadable() -> None:
    result = _check("host = h\n[main]\n", ["de"], ["de"])
    assert _kinds(result) == ["unreadable"]
    assert not result["ok"]


def test_unreadable_text_still_checks_the_source_and_languages() -> None:
    result = _check("[main\n", ["de", "xx"], ["de", "fr"], source="fr")
    assert _kinds(result) == ["source", "unreadable", "languages"]
    assert result["extra_languages"] == ["fr"]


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
        {"kind": "project", "organization": "eval-org", "slug": "storefront"},
        {"kind": "unmapped", "file": "src/locales/en.json"},
        {"kind": "languages", "code": "xx", "status": "none", "candidates": []},
    ]


@pytest.mark.parametrize(
    "header", ["o:eval-org:p:storefrnt:r:en-json", "o:other-org:p:storefront:r:en-json"]
)
def test_a_text_with_no_section_of_the_project_is_a_project_problem(
    header: str,
) -> None:
    text = SECTION.replace("o:eval-org:p:storefront:r:en-json", header)
    result = _check(text, ["de"], ["de"])
    assert result["problems"][0] == {
        "kind": "project",
        "organization": "eval-org",
        "slug": "storefront",
    }


def test_a_new_project_with_no_slug_needs_no_section() -> None:
    project = {"organization": "eval-org", "source": None, "new": True}
    result = check(SECTION, FILES, "en", ["de"], {**project, "languages": LIST})
    assert "project" not in _kinds(result)


@pytest.mark.parametrize(
    "file_filter",
    ["src/locales/en.json", "src/locales/de.json", "./src/locales/en.json"],
)
def test_a_file_filter_without_lang_is_a_file_filter_problem(file_filter: str) -> None:
    text = SECTION.replace("src/locales/<lang>.json", file_filter)
    result = _check(text, ["de"], ["de"])
    assert result["problems"] == [
        {"kind": "file_filter", "section": "o:eval-org:p:storefront:r:en-json"}
    ]


def test_a_legacy_section_of_the_project_is_a_legacy_problem() -> None:
    text = SECTION.replace("o:eval-org:p:storefront:r:en-json", "storefront.en-json")
    result = _check(text, ["de"], ["de"])
    assert result["problems"] == [{"kind": "legacy", "section": "storefront.en-json"}]


def test_new_project_section_source_is_the_repo_source() -> None:
    for source in ("", None):
        result = check(
            SECTION, FILES, "en", ["de"], {**_project(LIST, new=True), "source": source}
        )
        assert result["ok"], result["problems"]


def test_an_indented_line_is_a_line_of_its_own_as_in_the_cli() -> None:
    host = "host = https://app.transifex.com\n"
    text = SECTION.replace(host, host + "  lang_map = de: de-DE\n")
    assert _check(text, ["de"], ["de"])["ok"]
    assert _kinds(_check(_with("resource_name = a\n\tb"), ["de"], ["de"])) == [
        "unreadable"
    ]


def test_no_host_is_unreadable() -> None:
    text = "[o:eval-org:p:storefront:r:en-json]\nsource_file = src/locales/en.json\nsource_lang = en\n"
    assert _kinds(_check(text, ["de"], ["de"])) == ["unreadable"]


def test_extra_languages_leave_out_mapped_codes() -> None:
    result = _check(
        _with("lang_map = zh_CN: zh-Hans"), ["de", "zh-Hans"], ["de", "fr", "zh_CN"]
    )
    assert result["ok"]
    assert result["extra_languages"] == ["fr"]


# the `check` command, run as the skill runs it

STORE = {"organization": "eval-org", "slug": "storefront", "source": "en"}


def _request(**changes: Any) -> Dict[str, Any]:
    request: Dict[str, Any] = {
        "text": SECTION,
        "source_files": ["src/locales/en.json"],
        "repo_source": "en",
        "repo_targets": ["de", "fr"],
        "project": {**STORE, "languages": ["de", "fr"]},
    }
    request.update(changes)
    return request


def _run(
    stdin: str, *args: str, cwd: Optional[Path] = None
) -> Tuple[int, Dict[str, Any]]:
    done = subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), "check", *args],
        input=stdin.encode("utf-8"),
        capture_output=True,
        cwd=cwd,
        timeout=60,
    )
    return done.returncode, json.loads(done.stdout)


def _command(request: Dict[str, Any], *args: str, cwd: Optional[Path] = None) -> Any:
    return _run(json.dumps(request), *args, cwd=cwd)


def test_command_checks_the_text_from_stdin() -> None:
    code, result = _command(_request())
    assert code == 0
    assert result["ok"], result["problems"]


def test_command_reads_stdin_as_utf8() -> None:
    # Windows reads stdin in its own code page unless told otherwise
    name = "src/locales/zürich-日本.json"
    code, result = _command(_request(source_files=[name]))
    assert code == 0
    assert result["unmapped"] == [name]


def test_command_reports_problems_with_exit_zero() -> None:
    code, result = _command(_request(repo_targets=["de", "fr", "it"]))
    assert code == 0
    assert [p["code"] for p in result["problems"]] == ["it"]


def test_command_reads_the_file_under_the_repo(tmp_path: Path) -> None:
    (tmp_path / ".tx").mkdir()
    (tmp_path / ".tx" / "config").write_text(SECTION, encoding="utf-8")
    request = _request()
    del request["text"]
    code, result = _command(request, "--repo", str(tmp_path), "--file", ".tx/config")
    assert code == 0
    assert result["ok"], result["problems"]


def test_command_reads_the_file_from_the_working_folder(tmp_path: Path) -> None:
    (tmp_path / ".tx").mkdir()
    (tmp_path / ".tx" / "config").write_text(_with("x = 'y'"), encoding="utf-8")
    request = _request(text=None)
    code, result = _command(request, "--file", ".tx/config", cwd=tmp_path)
    assert code == 0
    assert [p["kind"] for p in result["problems"]] == ["value"]


def test_command_refuses_text_with_a_file(tmp_path: Path) -> None:
    (tmp_path / ".tx").mkdir()
    (tmp_path / ".tx" / "config").write_text(SECTION, encoding="utf-8")
    code, result = _command(_request(), "--repo", str(tmp_path), "--file", ".tx/config")
    assert code == 1
    assert result["field"] == "text"


def test_command_fails_on_a_missing_file(tmp_path: Path) -> None:
    code, result = _command(
        _request(text=None), "--repo", str(tmp_path), "--file", ".tx/config"
    )
    assert code == 1
    assert result["error"] == "cannot read the file"


def test_command_fails_on_a_file_that_is_not_valid_text(tmp_path: Path) -> None:
    (tmp_path / ".tx").mkdir()
    data = SECTION.encode("utf-8") + b"x = \xff\n"
    (tmp_path / ".tx" / "config").write_bytes(data)
    code, result = _command(
        _request(text=None), "--repo", str(tmp_path), "--file", ".tx/config"
    )
    assert code == 1
    assert result == {"error": "not valid text", "line": 9}


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"repo_source": None}, "repo_source"),
        ({"repo_targets": "de"}, "repo_targets"),
        ({"source_files": [3]}, "source_files"),
        ({"text": 3}, "text"),
        ({"project": {"slug": "storefront"}}, "project.languages"),
        ({"project": {**STORE, "languages": ["de"], "slug": None}}, "project.slug"),
        # an existing project always has a source: its row or `get_projects` gives it
        ({"project": {**STORE, "languages": ["de"], "source": None}}, "project.source"),
    ],
)
def test_command_names_the_bad_field(change: Dict[str, Any], field: str) -> None:
    code, result = _command(_request(**change))
    assert code == 1
    assert result["field"] == field


def test_command_needs_no_slug_for_a_new_project() -> None:
    project = {"organization": "eval-org", "source": None, "languages": None}
    code, result = _command(_request(text=None, project=project))
    assert code == 0
    assert result["ok"] is True


def test_command_still_checks_a_new_project_slug_when_given() -> None:
    project = {"organization": "eval-org", "slug": 3, "languages": None}
    code, result = _command(_request(text=None, project=project))
    assert code == 1
    assert result["field"] == "project.slug"


@pytest.mark.parametrize("stdin", ["", "not json", "[1]"])
def test_command_fails_on_bad_stdin(stdin: str) -> None:
    code, result = _run(stdin)
    assert code == 1
    assert result["error"] == "bad input"


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["other"],
        ["check", "--file"],
        ["check", "--x", "y"],
        ["check", "--repo", "a", "--repo", "b"],
    ],
)
def test_command_fails_on_bad_arguments(args: List[str]) -> None:
    done = subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), *args],
        input=b"{}",
        capture_output=True,
        timeout=60,
    )
    assert done.returncode == 1
    assert json.loads(done.stdout)["error"] == "usage"


def test_new_project_codes_come_from_the_language_list() -> None:
    project = {"organization": "eval-org", "slug": "repo", "languages": None}
    code, result = _command(
        _request(text=None, repo_targets=["pt-br", "sr@latin", "de"], project=project)
    )
    assert code == 0
    assert result["ok"], result["problems"]
    assert result["extra_languages"] == []


def test_new_project_reports_a_code_not_in_the_list() -> None:
    project = {"organization": "eval-org", "slug": "repo", "languages": None}
    code, result = _command(
        _request(text=None, repo_targets=["de", "xx-fake"], project=project)
    )
    assert code == 0
    assert [(p["code"], p["status"]) for p in result["problems"]] == [
        ("xx-fake", "none")
    ]


def test_new_project_with_an_unknown_source_is_a_source_problem() -> None:
    project = {"organization": "eval-org", "slug": "repo", "languages": None}
    code, result = _command(_request(text=None, repo_source="xx-fake", project=project))
    assert code == 0
    assert [p["kind"] for p in result["problems"]] == ["source"]


def test_command_starts_no_process_and_loads_no_network_module() -> None:
    probe = (
        "import runpy, subprocess, sys\n"
        "def refuse(*a, **k):\n"
        "    raise AssertionError('process started')\n"
        "subprocess.Popen = refuse\n"
        "sys.argv = [sys.argv[1], 'check']\n"
        "try:\n"
        "    runpy.run_path(sys.argv[0], run_name='__main__')\n"
        "finally:\n"
        "    bad = {'socket', 'ssl', 'http.client', 'urllib.request'} & set(sys.modules)\n"
        "    sys.stderr.write('MODULES ' + ','.join(sorted(bad)))\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", probe, str(SCRIPT)],
        input=json.dumps(_request()).encode("utf-8"),
        capture_output=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["ok"] is True
    assert done.stderr.decode().endswith("MODULES ")


# resources: each section's files, mapped as the CLI maps them

# The tree `tx status` was recorded on: its output is in TX_STATUS, so a change
# here needs a new recording.
TX_CONFIG = """\
[main]
host = https://www.transifex.com
lang_map = pt_BR: brazil

[o:eval-org:p:web-app:r:messages]
file_filter = src/lang/<lang>.json
source_file = src/lang/en.json
source_lang = en
type = KEYVALUEJSON
lang_map = pt_BR: pt-br
trans.de = src/lang/german.json

[o:eval-org:p:web-app:r:emails]
file_filter = emails/<lang>.json
source_file = emails/en.json
source_lang = en
type = KEYVALUEJSON
"""
TX_FILES = [
    "src/lang/en.json",
    "src/lang/fr.json",
    "src/lang/german.json",
    "src/lang/pt-br.json",
]
TX_STATUS = (
    Path(__file__).resolve().parents[1] / "fixtures" / "inventory" / "tx-status.txt"
)


def _resources(root: Path, codes: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    import tx_config

    text = (root / ".tx" / "config").read_text(encoding="utf-8")
    return tx_config.resources(parse(text), root, codes)


def _tree(root: Path, config: str, files: List[str]) -> Path:
    (root / ".tx").mkdir(parents=True)
    (root / ".tx" / "config").write_text(config, encoding="utf-8")
    for name in files:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("{}\n", encoding="utf-8")
    return root


def test_resources_lists_the_files_on_disk_keyed_by_the_local_code(
    tmp_path: Path,
) -> None:
    messages, emails = _resources(_tree(tmp_path, TX_CONFIG, TX_FILES))
    assert messages == {
        "id": "o:eval-org:p:web-app:r:messages",
        "source_file": "src/lang/en.json",
        "pattern": "src/lang/<lang>.json",
        "type": "KEYVALUEJSON",
        "source_lang": "en",
        "lang_map": {"pt_BR": "pt-br"},
        "translations": {
            "de": "src/lang/german.json",
            "en": "src/lang/en.json",
            "fr": "src/lang/fr.json",
            # the CLI also reads the override's own file as a language
            "german": "src/lang/german.json",
            "pt-br": "src/lang/pt-br.json",
        },
        "overrides": {"de": "src/lang/german.json"},
    }
    assert emails == {
        "id": "o:eval-org:p:web-app:r:emails",
        "source_file": "emails/en.json",
        "pattern": "emails/<lang>.json",
        "type": "KEYVALUEJSON",
        "source_lang": "en",
        "lang_map": {"pt_BR": "brazil"},
        "translations": {},
        "overrides": {},
    }


def test_resources_matches_an_empty_code_as_the_cli_does(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:app:r:a]\nfile_filter = a/<lang>.json\nsource_file = a/en.json\n"
    )
    root = _tree(tmp_path, config, ["a/en.json", "a/.json"])
    (resource,) = _resources(root)
    assert resource["translations"] == {"": "a/.json", "en": "a/en.json"}


def test_resources_with_codes_gives_each_code_its_path(tmp_path: Path) -> None:
    tree = _tree(tmp_path, TX_CONFIG, TX_FILES)
    messages, emails = _resources(tree, ["fr", "pt_BR", "de", "es"])
    assert messages["translations"] == {
        "fr": "src/lang/fr.json",
        "pt_BR": "src/lang/pt-br.json",
        "de": "src/lang/german.json",
        "es": "src/lang/es.json",
    }
    assert emails["translations"]["pt_BR"] == "emails/brazil.json"


def test_resources_matches_lang_in_a_folder_and_inside_a_name(tmp_path: Path) -> None:
    config = (
        "[main]\nhost = https://www.transifex.com\n\n"
        "[o:eval-org:p:app:r:po]\nfile_filter = locale/<lang>/LC_MESSAGES/app.po\n"
        "source_file = locale/app.pot\nsource_lang = en\ntype = PO\n\n"
        "[o:eval-org:p:app:r:json]\nfile_filter = ./i18n/messages_<lang>.json\n"
        "source_file = i18n/messages_en.json\nsource_lang = en\ntype = KEYVALUEJSON\n"
    )
    root = _tree(
        tmp_path,
        config,
        [
            "locale/fr/LC_MESSAGES/app.po",
            "locale/de/LC_MESSAGES/other.po",
            "i18n/messages_en.json",
            "i18n/messages_pt-br.json",
            "i18n/notes.json",
        ],
    )
    po, json_resource = _resources(root)
    assert po["translations"] == {"fr": "locale/fr/LC_MESSAGES/app.po"}
    assert json_resource["pattern"] == "i18n/messages_<lang>.json"
    assert json_resource["translations"] == {
        "en": "i18n/messages_en.json",
        "pt-br": "i18n/messages_pt-br.json",
    }


def test_resources_drops_only_a_bad_lang_map(tmp_path: Path) -> None:
    config = (
        "[main]\nhost = https://www.transifex.com\n\n"
        "[o:eval-org:p:app:r:a]\nfile_filter = a/<lang>.json\nsource_file = a/en.json\n"
        "lang_map = pt_BR pt-br\n\n"
        "[o:eval-org:p:app:r:b]\nfile_filter = b/<lang>.json\nsource_file = b/en.json\n"
        "lang_map = pt_BR: pt-br\n"
    )
    root = _tree(tmp_path, config, ["a/en.json", "a/fr.json"])
    first, second = _resources(root)
    assert first["error"] == "lang-map"
    assert first["lang_map"] == {}
    assert first["translations"] == {"en": "a/en.json", "fr": "a/fr.json"}
    assert "error" not in second and second["lang_map"] == {"pt_BR": "pt-br"}


def test_resources_refuses_a_file_filter_leaving_the_root(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:app:r:a]\nfile_filter = ../other/<lang>.json\n"
        "source_file = ../other/en.json\n"
    )
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "fr.json").write_text("{}\n")
    root = _tree(tmp_path / "repo", config, [])
    (resource,) = _resources(root)
    assert resource["error"] == "unsafe-path"
    assert resource["translations"] == {}


def test_resources_never_reads_a_code_out_of_a_shorter_name(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:app:r:a]\nfile_filter = l/messages.<lang>.json\n"
        "source_file = l/messages.json\n"
    )
    root = _tree(tmp_path, config, ["l/messages.json", "l/messages.fr.json"])
    (resource,) = _resources(root)
    assert resource["translations"] == {"fr": "l/messages.fr.json"}


def test_resources_gives_each_lang_of_a_path_one_code(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:app:r:a]\nfile_filter = l/<lang>/<lang>.json\n"
        "source_file = l/en/en.json\n"
    )
    root = _tree(tmp_path, config, ["l/fr/fr.json", "l/fr/de.json"])
    (resource,) = _resources(root)
    assert resource["translations"] == {"fr": "l/fr/fr.json"}


def test_resources_refuses_an_override_leaving_the_root(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:app:r:a]\nfile_filter = l/<lang>.json\n"
        "source_file = l/en.json\ntrans.fr = ../x.json\n"
    )
    (resource,) = _resources(_tree(tmp_path, config, ["l/en.json"]))
    assert resource["error"] == "unsafe-path"
    assert resource["translations"] == {}


def test_resources_skips_an_empty_override(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:app:r:a]\nfile_filter = l/<lang>.json\n"
        "source_file = l/en.json\ntrans.fr =\ntrans. = l/x.json\n"
    )
    (resource,) = _resources(_tree(tmp_path, config, ["l/en.json", "l/fr.json"]))
    assert resource["translations"] == {"en": "l/en.json", "fr": "l/fr.json"}
    assert resource["overrides"] == {}


def test_resources_lets_an_override_win_over_the_file_on_disk(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:app:r:a]\nfile_filter = l/<lang>.json\n"
        "source_file = l/en.json\ntrans.fr = l/french.json\n"
    )
    root = _tree(tmp_path, config, ["l/en.json", "l/fr.json", "l/french.json"])
    (resource,) = _resources(root)
    assert resource["translations"]["fr"] == "l/french.json"
    assert resource["overrides"] == {"fr": "l/french.json"}


def test_resources_reads_each_value_as_the_cli_does(tmp_path: Path) -> None:
    config = (
        '[main]\nhost = https://www.transifex.com\nlang_map = "pt_BR: pt-br"\n\n'
        '[o:eval-org:p:app:r:a]\nfile_filter = "l/<lang>.json"\n'
        "source_file = 'l/en.json'\nsource_lang = en ; English\n"
        'type = KEYVALUEJSON # the format\ntrans.de = "l/german.json"\n'
    )
    root = _tree(tmp_path, config, ["l/en.json", "l/fr.json", "l/german.json"])
    (resource,) = _resources(root)
    assert resource["pattern"] == "l/<lang>.json"
    assert resource["source_file"] == "l/en.json"
    assert resource["source_lang"] == "en"
    assert resource["type"] == "KEYVALUEJSON"
    assert resource["lang_map"] == {"pt_BR": "pt-br"}
    assert resource["overrides"] == {"de": "l/german.json"}
    assert resource["translations"]["fr"] == "l/fr.json"


def test_resources_reads_an_empty_or_comment_only_value_as_unset(
    tmp_path: Path,
) -> None:
    config = (
        "[o:eval-org:p:app:r:a]\nfile_filter = l/<lang>.json\n"
        "source_file = l/en.json\nsource_lang =\ntype = ; to do\n"
    )
    (resource,) = _resources(_tree(tmp_path, config, ["l/en.json"]))
    assert resource["source_lang"] is None
    assert resource["type"] is None


@pytest.mark.parametrize(
    "file_filter",
    ["l//<lang>.json", "l/./<lang>.json", "/l/<lang>.json", ".//l/<lang>.json"],
)
def test_resources_drops_empty_and_dot_parts_as_the_cli_finds_them(
    tmp_path: Path, file_filter: str
) -> None:
    config = (
        f"[o:eval-org:p:app:r:a]\nfile_filter = {file_filter}\n"
        "source_file = /l//en.json\n"
    )
    (resource,) = _resources(_tree(tmp_path, config, ["l/en.json", "l/fr.json"]))
    assert resource["pattern"] == "l/<lang>.json"
    assert resource["source_file"] == "l/en.json"
    assert resource["translations"] == {"en": "l/en.json", "fr": "l/fr.json"}


def test_resources_never_enters_a_symlinked_folder_or_git(tmp_path: Path) -> None:
    import os

    outside = tmp_path / "outside"
    (outside / "p").mkdir(parents=True)
    (outside / "p" / "salaries.json").write_text("{}\n")
    config = (
        "[o:eval-org:p:app:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\n\n"
        "[o:eval-org:p:app:r:b]\nfile_filter = <lang>/x/en.json\nsource_file = en.json\n\n"
        "[o:eval-org:p:app:r:c]\nfile_filter = <lang>/en.json\nsource_file = en.json\n\n"
        "[o:eval-org:p:app:r:d]\nfile_filter = <lang>/sub/en.json\nsource_file = en.json\n"
    )
    root = _tree(tmp_path / "repo", config, [".git/x/en.json", "real/en.json"])
    (root / "de").mkdir()
    try:
        os.symlink(str(outside / "p"), str(root / "l"), target_is_directory=True)
        os.symlink(str(root / "real"), str(root / "linked"), target_is_directory=True)
        os.symlink(
            str(root / "real"), str(root / "de" / "sub"), target_is_directory=True
        )
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    linked, git, folders, below = _resources(root)
    assert linked["translations"] == {}
    assert linked["error"] == "symlinked-folder"
    assert git["translations"] == {}
    # a path the config names through a symlinked folder is listed, for the
    # caller to refuse, but nothing under that folder is listed
    assert folders["translations"] == {
        "linked": "linked/en.json",
        "real": "real/en.json",
    }
    assert below["translations"] == {"de": "de/sub/en.json"}


def test_a_file_filter_with_no_lang_is_a_section_error(tmp_path: Path) -> None:
    config = "[o:o:p:p:r:r]\nfile_filter = l/fr.json\nsource_file = l/en.json\n"
    (resource,) = _resources(_tree(tmp_path, config, ["l/en.json", "l/fr.json"]))
    assert (resource["error"], resource["translations"]) == ("no-lang", {})


@pytest.mark.parametrize(
    "lines",
    [
        "file_filter = C:\\x\\<lang>.json",
        "file_filter = l/<lang>.json\ntrans.fr = c:/x/fr.json",
        # a drive in a later part replaces the path built so far too
        "file_filter = l/D:/x/<lang>.json",
    ],
)
def test_a_drive_in_a_path_is_unsafe(tmp_path: Path, lines: str) -> None:
    config = f"[o:o:p:p:r:r]\n{lines}\n"
    (resource,) = _resources(_tree(tmp_path, config, ["l/en.json"]))
    assert (resource["error"], resource["translations"]) == ("unsafe-path", {})


def test_resources_equals_what_tx_status_recorded(tmp_path: Path) -> None:
    recorded = TX_STATUS
    if not recorded.is_file():
        pytest.skip("tx-status.txt is not recorded yet")
    expected = set()
    for line in recorded.read_text(encoding="utf-8").splitlines():
        if line.startswith("- "):
            code, _, path = line[2:].partition(":")
            path = path.replace("(source)", "").strip()
            expected.add((code.strip(), path[2:] if path.startswith("./") else path))
    found = {
        (code, path)
        for resource in _resources(_tree(tmp_path, TX_CONFIG, TX_FILES))
        for code, path in resource["translations"].items()
    }
    assert found == expected


def test_a_bad_main_lang_map_keeps_each_sections_own(tmp_path: Path) -> None:
    config = (
        "[main]\nlang_map = pt_BR brazil\n\n"
        "[o:eval-org:p:app:r:a]\nfile_filter = a/<lang>.json\nsource_file = a/en.json\n"
        "lang_map = pt_BR: pt-br\n\n"
        "[o:eval-org:p:app:r:b]\nfile_filter = b/<lang>.json\nsource_file = b/en.json\n"
    )
    first, second = _resources(_tree(tmp_path, config, []))
    assert first["lang_map"] == {"pt_BR": "pt-br"}
    assert first["error"] == second["error"] == "lang-map"
    assert second["lang_map"] == {}


SECRET = "txfake-planted-7c41"


@pytest.mark.parametrize(
    "text, other_keys",
    [
        # a token key in [main] or a section, a header comment, a trailing comment
        (f"[main]\nhost = https://app.transifex.com\ntoken = {SECRET}\n", 1),
        (f"[o:o:p:p:r:r]\nsource_file = en.json\npassword = {SECRET}\n", 1),
        (f"[main] ; token = {SECRET}\nhost = https://app.transifex.com\n", 1),
        (f"[o:o:p:p:r:r]\nsource_file = en.json ; token = {SECRET}\n", 1),
        # a comment line, a repeated key or host, a trans.* or lang_map value
        (f"[main]\n# token = {SECRET}\n", 1),
        (f"[main]\n; password = {SECRET}\n", 1),
        (
            f"[main]\nhost = https://api:{SECRET}@www.transifex.com\nhost = https://www.transifex.com\n",
            1,
        ),
        (f"[o:o:p:p:r:r]\ntrans.token = {SECRET}\n", 1),
        (f"[main]\nlang_map = x: y, {SECRET}\n", 1),
        (f"[o:o:p:p:r:r]\nresource_name = 1/{SECRET}\n", 1),
        (f"[o:o:p:p:r:r]\nresource_name = My file\nkeep_translations = true\n", 0),
        # a header tail, a separator inside a shown value
        (f"[o:o:p:p:r:r] token={SECRET}]\nsource_file = en.json\n", 1),
        (f"[o:o:p:p:r:r]\nsource_lang = en\u2028token = {SECRET}\n", 1),
        # the host's unreadable forms
        (f"[main]\nhost = https://api:s3{SECRET}\u2100@www.transifex.com\n", 0),
        (f"[main]\nhost = https://[{SECRET}]\n", 0),
        (f"[main]\nhost = https://api:1/{SECRET}@app.transifex.com\n", 0),
        (f"[main]\nhost = https://app.transifex.com/?token=1/{SECRET}\n", 0),
        (f"[main]\nhost = https://app.transifex.com password={SECRET}\n", 0),
        # a section that is no resource, and keys above the first section
        (f"[https://api:{SECRET}@app.transifex.com]\nx = 1\n", 1),
        (f"token = {SECRET}\n[main]\nhost = https://app.transifex.com\n", 1),
        # the host's user, password, path and query
        (f"[main]\nhost = https://api:{SECRET}@app.transifex.com/x?t={SECRET}\n", 0),
        (f"[main]\nhost = https://app.transifex.com:{SECRET}\n", 0),
        (f"[main]\nhost:{SECRET}\n", 0),
    ],
)
def test_safe_read_never_gives_a_token(text: str, other_keys: int) -> None:
    read = safe_read(text)
    # any token that is not counted must be flagged by the host instead
    assert read["other_keys"] or read["host_credentials"] or SECRET not in text
    assert read["host"] in (None, "unreadable", "https://www.transifex.com") or (
        read["host_credentials"] or read["host"] == "https://app.transifex.com"
    )
    assert read["host"] in (None, "unreadable") or SECRET not in read["host"]
    assert SECRET not in json.dumps(read)
    assert read["other_keys"] == other_keys


def test_safe_read_gives_the_host_sections_and_shown_keys() -> None:
    read = safe_read(CONFIG.replace("app.transifex.com", "u:p@app.transifex.com"))
    assert (read["host"], read["host_credentials"]) == (
        "https://app.transifex.com",
        True,
    )
    assert read["other_keys"] == 2  # its two comment lines
    assert [s["id"] for s in read["sections"]] == [
        "o:eval-org:p:web-app:r:en-json",
        "web-app.messages-po",
    ]
    assert read["sections"][1] == {
        "id": "web-app.messages-po",
        "organization": None,
        "project": "web-app",
        "resource": "messages-po",
        "file_filter": "locale/<lang>/messages.po",
        "source_file": "locale/en/messages.po",
        "source_lang": "en",
        "type": "PO",
    }


@pytest.mark.parametrize(
    "text, expected",
    [
        # a BOM, CRLF: read as the CLI reads them
        ("﻿" + SECTION.replace("\n", "\r\n"), "ok"),
        # a continuation or form-feed line starting with `[`: refused by line only
        (f"[main]\ntoken =\n  [{SECRET}\n", "error"),
        (f"[main]\n\f[{SECRET}\n", "error"),
    ],
)
def test_command_read_prints_no_token_of_the_file(
    tmp_path: Path, text: str, expected: str
) -> None:
    (tmp_path / ".tx").mkdir()
    (tmp_path / ".tx" / "config").write_bytes(text.encode("utf-8"))
    done = subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), "read", "--repo", str(tmp_path)]
        + ["--file", ".tx/config"],
        capture_output=True,
        timeout=60,
    )
    out = json.loads(done.stdout)
    assert SECRET not in done.stdout.decode() + done.stderr.decode()
    assert ("error" in out) == (expected == "error")
    if expected == "ok":
        assert out["sections"][0]["id"] == "o:eval-org:p:storefront:r:en-json"


def test_command_read_over_the_limit_keeps_the_gate_counts(tmp_path: Path) -> None:
    text = "[main]\nhost = https://app.transifex.com\n\n" + "".join(
        f"[o:o:p:p:r:r{n}]\nfile_filter = l/{n}/<lang>.json\nsource_file = l/{n}/en.json\n"
        "source_lang = en\ntype = KEYVALUEJSON\n\n"
        for n in range(30)
    )
    (tmp_path / ".tx").mkdir()
    (tmp_path / ".tx" / "config").write_text(text)
    done = subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), "read", "--repo", str(tmp_path)]
        + ["--file", ".tx/config"],
        capture_output=True,
        timeout=60,
    )
    out = json.loads(done.stdout)
    assert out["counts"] == {"host_credentials": 0, "other_keys": 0, "sections": 30}
    assert "file" in out
