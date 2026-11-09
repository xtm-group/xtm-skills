from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import gitapp_config
import pytest
import textfile

SCRIPT = Path(gitapp_config.__file__)
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def _tree(root: Path, names: List[str]) -> Path:
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n", encoding="utf-8")
    return root


def _read(root: Path, text: str, name: str = "transifex.yml") -> Dict[str, Any]:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text, encoding="utf-8")
    return gitapp_config.files(root, name)


def _files(result: Dict[str, Any], index: int = 0) -> Dict[str, List[str]]:
    """`{source: [translation paths]}` of one filter."""
    return {
        item["source"]: [t["path"] for t in item["translations"]]
        for item in result["filters"][index]["files"]
    }


FILE_FILTER = """\
git:
  filters:
    - filter_type: file
      file_format: KEYVALUEJSON
      source_language: en
      source_file: src/locales/en.json
      translation_files_expression: 'src/locales/<lang>.json'
"""


# the content check


def test_a_typed_filters_list_is_a_gitapp_config_at_the_root_and_under_git(
    tmp_path: Path,
) -> None:
    filters = "filters:\n  - filter_type: file\n    translation_files_expression: a/<lang>.json\n"
    nested = "git:\n" + "".join("  " + line + "\n" for line in filters.splitlines())
    assert _read(tmp_path, filters)["gitapp"] is True
    assert _read(tmp_path, nested)["gitapp"] is True


@pytest.mark.parametrize(
    "text",
    [
        "filters:\n  - translation_files_expression: a\n",
        "filters:\n  - filter_type: file\n    translation_files_expression: a\n  - b: c\n",
        "filters:\n  - plain\n",
        "filters: text\n",
        "filters:\n  key: value\n",
        "other: 1\n",
        "- a\n- b\n",
        "text\n",
        "",
    ],
    ids=[
        "no-type",
        "mixed",
        "scalars",
        "scalar-filters",
        "map-filters",
        "no-filters",
        "list-root",
        "scalar-root",
        "empty",
    ],
)
def test_any_other_yaml_is_not_a_gitapp_config(tmp_path: Path, text: str) -> None:
    assert _read(tmp_path, text) == {"file": "transifex.yml", "gitapp": False}


def test_a_filter_missing_a_field_is_refused_alone(tmp_path: Path) -> None:
    text = (
        "filters:\n"
        "  - filter_type: file\n"
        "    source_file: a/en.json\n"
        "    translation_files_expression: a/<lang>.json\n"
        "  - filter_type: file\n"
        "    source_file: b/en.json\n"
        "    translation_file_expression: b/<lang>.json\n"
        "  - filter_type: file\n"
        "    source_file: ' '\n"
        "    translation_files_expression: c/<lang>.json\n"
    )
    found = _read(tmp_path, text)
    assert found["gitapp"] is True
    assert [f.get("error") for f in found["filters"]] == [
        None,
        "missing-field",
        "missing-field",
    ]


def test_an_empty_ignore_list_is_no_list(tmp_path: Path) -> None:
    _tree(tmp_path, ["locale/en/a.json", "locale/fr/a.json"])
    text = (
        "filters:\n"
        "  - filter_type: dir\n"
        "    file_format: KEYVALUEJSON\n"
        "    source_language: en\n"
        "    source_file_dir: locale/en/\n"
        "    source_file_extension: json\n"
        "    translation_files_expression: locale/<lang>/\n"
        "    ignore_dirs:\n"
    )
    found = _read(tmp_path, text)
    assert "error" not in found["filters"][0]
    assert list(_files(found)) == ["locale/en/a.json"]


def test_an_untyped_root_list_never_hides_a_typed_git_list(
    tmp_path: Path,
) -> None:
    typed = "  filters:\n    - filter_type: file\n      translation_files_expression: a/<lang>.json\n"
    assert _read(tmp_path, "filters:\n  - plain\ngit:\n" + typed)["gitapp"]
    assert _read(tmp_path, "git:\n" + typed + "filters:\n  - plain\n")["gitapp"]


def test_with_a_git_key_only_its_filters_count_whatever_the_order(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, ["root.json", "inner.json"])
    root_list = "filters:\n  - filter_type: file\n    source_file: root.json\n    translation_files_expression: '<lang>/root.json'\n"
    git_list = "git:\n  filters:\n    - filter_type: file\n      source_file: inner.json\n      translation_files_expression: '<lang>/inner.json'\n"
    for text in (root_list + git_list, git_list + root_list):
        result = _read(tmp_path, text)
        assert [f["source_file"] for f in result["filters"]] == ["inner.json"]


def test_a_git_key_without_filters_leaves_no_filters(tmp_path: Path) -> None:
    text = "git:\n  branch: main\nfilters:\n  - filter_type: file\n    translation_files_expression: a/<lang>.json\n"
    result = _read(tmp_path, text)
    assert result["gitapp"] is True
    assert result["filters"] == []


def test_a_gitapp_config_under_another_name_and_folder_is_read(tmp_path: Path) -> None:
    _tree(tmp_path, ["src/locales/en.json"])
    result = _read(tmp_path, FILE_FILTER, name="config/i18n/sync.yaml")
    assert result["file"] == "config/i18n/sync.yaml"
    assert result["gitapp"] is True


def test_settings_are_read_from_git_when_it_is_present(tmp_path: Path) -> None:
    text = FILE_FILTER + (
        "  settings:\n"
        "    pr_branch_name: tx_<br_unique_id>\n"
        "    language_mapping:\n"
        "      pt_BR: pt-br\n"
        "settings:\n"
        "  pr_branch_name: ignored\n"
    )
    result = _read(tmp_path, text)
    assert result["pr_branch_name"] == "tx_<br_unique_id>"
    assert result["language_mapping"] == {"pt_BR": "pt-br"}


def test_an_unreadable_yaml_file_gives_unreadable(tmp_path: Path) -> None:
    assert _read(tmp_path, "git: [unclosed\n") == {
        "file": "transifex.yml",
        "error": "unreadable",
    }
    (tmp_path / "bad.yml").write_bytes(b"git:\n  x: \xff\xfe\n")
    assert gitapp_config.files(tmp_path, "bad.yml")["error"] == "unreadable"


def test_a_missing_or_refused_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        gitapp_config.files(tmp_path, "missing.yml")
    with pytest.raises(textfile.PathRefused):
        gitapp_config.files(tmp_path, "../outside.yml")
    (tmp_path / ".env.yml").write_text("filters: x\n")
    with pytest.raises(textfile.PathRefused):
        gitapp_config.files(tmp_path, ".env.yml")


# `file` filters


def test_a_file_filter_lists_its_source_and_translations(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        [
            "src/locales/en.json",
            "src/locales/fr.json",
            "src/locales/de.json",
            "src/locales/notes.json",
        ],
    )
    result = _read(tmp_path, FILE_FILTER)
    assert _files(result) == {
        "src/locales/en.json": ["src/locales/de.json", "src/locales/fr.json"]
    }
    assert result["filters"][0]["missing"] == []
    assert result["filters"][0]["files"][0]["translations"][0] == {
        "path": "src/locales/de.json",
        "language": "de",
        "transifex_code": "de",
    }


def test_a_filter_reports_its_declared_fields_as_written(tmp_path: Path) -> None:
    _tree(tmp_path, ["src/locales/en.json"])
    item = _read(
        tmp_path,
        FILE_FILTER.replace(
            "      source_file:", "      mode: reviewed\n      source_file:"
        ),
    )["filters"][0]
    assert {k: v for k, v in item.items() if k not in ("files", "missing")} == {
        "index": 0,
        "filter_type": "file",
        "file_format": "KEYVALUEJSON",
        "source_language": "en",
        "mode": "reviewed",
        "source_file": "src/locales/en.json",
        "translation_files_expression": "src/locales/<lang>.json",
    }


def test_a_missing_source_file_is_listed_as_missing(tmp_path: Path) -> None:
    result = _read(tmp_path, FILE_FILTER)
    assert result["filters"][0]["files"] == []
    assert result["filters"][0]["missing"] == ["src/locales/en.json"]


def test_a_file_expression_ending_in_a_slash_takes_the_source_name(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, ["locale/example.po", "Translations/fr/example.po"])
    text = (
        "filters:\n- filter_type: file\n  file_format: PO\n  source_language: en\n"
        "  source_file: locale/example.po\n"
        "  translation_files_expression: 'Translations/<lang>/'\n"
    )
    assert _files(_read(tmp_path, text)) == {
        "locale/example.po": ["Translations/fr/example.po"]
    }


def test_lang_can_sit_inside_a_file_name(tmp_path: Path) -> None:
    _tree(tmp_path, ["test.yml", "Translations/target_fr.yml"])
    text = (
        "filters:\n- filter_type: file\n  file_format: YML\n  source_language: en\n"
        "  source_file: test.yml\n"
        "  translation_files_expression: 'Translations/target_<lang>.yml'\n"
    )
    assert _files(_read(tmp_path, text)) == {"test.yml": ["Translations/target_fr.yml"]}


def test_the_source_language_is_never_a_translation(tmp_path: Path) -> None:
    _tree(tmp_path, ["src/source.json", "src/en.json", "src/fr.json"])
    text = (
        "filters:\n- filter_type: file\n  source_language: en\n"
        "  source_file: src/source.json\n"
        "  translation_files_expression: 'src/<lang>.json'\n"
    )
    assert _files(_read(tmp_path, text)) == {"src/source.json": ["src/fr.json"]}


def test_language_mapping_maps_a_repo_code_back_to_transifex(tmp_path: Path) -> None:
    _tree(tmp_path, ["src/locales/en.json", "src/locales/pt-br.json"])
    plain = _read(tmp_path, FILE_FILTER)
    assert _files(plain) == {"src/locales/en.json": []}
    mapped = _read(
        tmp_path,
        FILE_FILTER + "  settings:\n    language_mapping:\n      pt_BR: pt-br\n",
    )
    assert mapped["filters"][0]["files"][0]["translations"] == [
        {
            "path": "src/locales/pt-br.json",
            "language": "pt-br",
            "transifex_code": "pt_BR",
        }
    ]


def test_a_leading_dot_slash_or_slash_is_stripped(tmp_path: Path) -> None:
    _tree(tmp_path, ["src/locales/en.json", "src/locales/fr.json"])
    text = FILE_FILTER.replace("source_file: src/", "source_file: ./src/").replace(
        "'src/locales/<lang>.json'", "'/src/locales/<lang>.json'"
    )
    assert _files(_read(tmp_path, text)) == {
        "src/locales/en.json": ["src/locales/fr.json"]
    }


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("source_file: src/locales/en.json", "source_file: [src/locales/en.json]"),
        ("source_language: en", "source_language: [en]"),
        ("source_language: en", "source_language: en\n      ignore_dirs: src"),
    ],
    ids=["list-path", "list-language", "string-ignore-dirs"],
)
def test_a_field_of_the_wrong_type_gives_the_filter_an_error(
    tmp_path: Path, old: str, new: str
) -> None:
    _tree(tmp_path, ["src/locales/en.json"])
    text = FILE_FILTER.replace(old, new)
    if "ignore_dirs" in new:
        text = text.replace("filter_type: file", "filter_type: dir")
    item = _read(tmp_path, text)["filters"][0]
    assert item["error"] == "invalid-field"
    assert item["files"] == []


def test_a_dot_dot_segment_is_refused(tmp_path: Path) -> None:
    text = FILE_FILTER.replace("source_file: src/", "source_file: ../src/")
    item = _read(tmp_path, text)["filters"][0]
    assert item["error"] == "unsafe-path"
    assert item["files"] == [] and item["missing"] == []


def test_an_unknown_filter_type_gives_the_filter_an_error(tmp_path: Path) -> None:
    _tree(tmp_path, ["src/locales/en.json"])
    text = FILE_FILTER.replace("filter_type: file", "filter_type: glob")
    item = _read(tmp_path, text)["filters"][0]
    assert item["error"] == "unsupported-type"
    assert item["files"] == [] and item["missing"] == []


def test_a_file_source_guard_path_refuses_gives_the_filter_an_error(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, ["src/locales/.env.json"])
    text = FILE_FILTER.replace(
        "source_file: src/locales/en.json", "source_file: src/locales/.env.json"
    )
    item = _read(tmp_path, text)["filters"][0]
    assert item["error"] == "unsafe-path"
    assert item["files"] == []


# `dir` filters


DIR_FILTER = """\
filters:
  - filter_type: dir
    file_format: KEYVALUEJSON
    source_file_extension: json
    source_language: en
    source_file_dir: locale/src
    translation_files_expression: 'locale/<lang>'
"""


def test_a_dir_filter_lists_every_source_file_and_its_translations(
    tmp_path: Path,
) -> None:
    _tree(
        tmp_path,
        [
            "locale/src/a.json",
            "locale/src/sub/b.json",
            "locale/src/notes.txt",
            "locale/fr/a.json",
            "locale/fr/sub/b.json",
            "locale/de/a.json",
        ],
    )
    result = _read(tmp_path, DIR_FILTER)
    assert _files(result) == {
        "locale/src/a.json": ["locale/de/a.json", "locale/fr/a.json"],
        "locale/src/sub/b.json": ["locale/fr/sub/b.json"],
    }
    item = result["filters"][0]
    assert item["source_file_dir"] == "locale/src"
    assert item["source_file_extension"] == "json"


def test_a_dir_filter_skips_ignored_dirs_and_files(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        [
            "localization_project/path1/a.json",
            "localization_project/path1/example2.json",
            "localization_project/path2/b.json",
        ],
    )
    text = (
        "filters:\n  - filter_type: dir\n    file_format: KEYVALUEJSON\n"
        "    source_file_extension: json\n    source_language: en\n"
        "    source_file_dir: localization_project/\n"
        "    translation_files_expression: 'localization_project/translations/<lang>/'\n"
        "    ignore_dirs:\n      - localization_project/path2\n"
        "    ignore_files:\n      - localization_project/path1/example2.json\n"
    )
    result = _read(tmp_path, text)
    assert list(_files(result)) == ["localization_project/path1/a.json"]
    assert result["filters"][0]["ignore_dirs"] == ["localization_project/path2"]


def test_a_po_dir_filter_takes_the_pot_and_drops_its_translations_as_sources(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, ["locale/django.pot", "locale/fr/LC_MESSAGES/django.po"])
    text = (
        "filters:\n  - filter_type: dir\n    file_format: PO\n"
        "    source_file_extension: po\n    source_language: en\n"
        "    source_file_dir: locale\n"
        "    translation_files_expression: 'locale/<lang>/LC_MESSAGES/'\n"
    )
    assert _files(_read(tmp_path, text)) == {
        "locale/django.pot": ["locale/fr/LC_MESSAGES/django.po"]
    }


def test_a_dir_filter_at_the_root_never_walks_a_skip_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(tmp_path, ["en.json", "node_modules/pkg/en.json", "fr/en.json"])
    entered: List[str] = []
    real_scandir = os.scandir

    def spy(path: Any = ".") -> Any:
        entered.append(os.fspath(path))
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", spy)
    text = DIR_FILTER.replace(
        "source_file_dir: locale/src", "source_file_dir: ''"
    ).replace("'locale/<lang>'", "'<lang>'")
    assert _files(_read(tmp_path, text)) == {"en.json": ["fr/en.json"]}
    assert entered and not [p for p in entered if "node_modules" in p]


# `dynamic` filters


def test_a_dynamic_filter_with_file(tmp_path: Path) -> None:
    _tree(tmp_path, ["folder/app.po", "folder/admin.po", "locale/fr/app.po"])
    text = (
        "filters:\n- filter_type: dynamic\n  file_format: PO\n  source_language: en\n"
        "  source_files_expression: folder/<file>.po\n"
        "  translation_files_expression: 'locale/<lang>/<file>.po'\n"
    )
    result = _read(tmp_path, text)
    assert _files(result) == {
        "folder/admin.po": [],
        "folder/app.po": ["locale/fr/app.po"],
    }
    assert result["filters"][0]["source_files_expression"] == "folder/<file>.po"


def test_a_dynamic_filter_with_dir_and_file(tmp_path: Path) -> None:
    _tree(tmp_path, ["web/en.po", "web/fr/en.po", "api/v1/en.po", "api/v1/de/en.po"])
    text = (
        "filters:\n- filter_type: dynamic\n  file_format: PO\n  source_language: en\n"
        "  source_files_expression: <dir>/<file>.po\n"
        "  translation_files_expression: '<dir>/<lang>/<file>.po'\n"
    )
    assert _files(_read(tmp_path, text)) == {
        "api/v1/en.po": ["api/v1/de/en.po"],
        "web/en.po": ["web/fr/en.po"],
    }


def test_a_dynamic_filter_skips_its_ignore_dirs_and_ignore_files(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, ["src/app/en.json", "src/legacy/en.json", "src/old/en.json"])
    text = (
        "filters:\n- filter_type: dynamic\n  file_format: KEYVALUEJSON\n"
        "  source_language: en\n  source_files_expression: src/<dir>/en.json\n"
        "  translation_files_expression: 'src/<dir>/<lang>.json'\n"
        "  ignore_dirs:\n  - src/legacy\n  ignore_files:\n  - src/old/en.json\n"
    )
    result = _read(tmp_path, text)
    assert list(_files(result)) == ["src/app/en.json"]
    assert result["filters"][0]["ignore_dirs"] == ["src/legacy"]


# several filters


def test_a_source_belongs_to_the_first_matching_filter_file_filters_first(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, ["locale/src/a.json", "locale/src/b.json"])
    text = DIR_FILTER + (
        "  - filter_type: file\n    source_language: en\n"
        "    source_file: locale/src/a.json\n"
        "    translation_files_expression: 'other/<lang>.json'\n"
    )
    result = _read(tmp_path, text)
    assert [f["filter_type"] for f in result["filters"]] == ["dir", "file"]
    assert list(_files(result, 0)) == ["locale/src/b.json"]
    assert list(_files(result, 1)) == ["locale/src/a.json"]


def test_a_dir_source_that_is_another_filters_translation_is_not_a_source(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, ["src/en.json", "locale/fr/en.json", "locale/base.json"])
    text = (
        "filters:\n"
        "  - filter_type: file\n    source_language: en\n    source_file: src/en.json\n"
        "    translation_files_expression: 'locale/<lang>/'\n"
        "  - filter_type: dir\n    source_language: en\n    source_file_dir: locale\n"
        "    source_file_extension: json\n    translation_files_expression: 'out/<lang>'\n"
    )
    result = _read(tmp_path, text)
    assert _files(result, 0) == {"src/en.json": ["locale/fr/en.json"]}
    assert list(_files(result, 1)) == ["locale/base.json"]


# parse_host


@pytest.mark.parametrize(
    ("url", "host"),
    [
        ("https://github.com/org/repo.git", "github.com"),
        ("http://git.example.test/org/repo", "git.example.test"),
        ("https://user:token@github.com/org/repo.git", "github.com"),
        ("https://token@gitlab.com:8443/org/repo", "gitlab.com"),
        ("HTTPS://GitHub.COM/org/repo", "github.com"),
        ("https://github.com./org/repo", "github.com"),
        ("ssh://git@bitbucket.org/org/repo.git", "bitbucket.org"),
        ("ssh://git@bitbucket.org:22/org/repo.git", "bitbucket.org"),
        ("git+ssh://git@git.example.test/org/repo.git", "git.example.test"),
        ("git@github.com:org/repo.git", "github.com"),
        ("github.com:org/repo", "github.com"),
        ("user:secret@git.example.test:org/repo.git", "git.example.test"),
        ("git://github.com/org/repo", "github.com"),
        ("ssh://git@[2001:db8::1]:22/org/repo.git", "2001:db8::1"),
        ("https://org@dev.azure.com/org/proj/_git/repo", "dev.azure.com"),
        ("git@ssh.dev.azure.com:v3/org/proj/repo", "ssh.dev.azure.com"),
        ("org@vs-ssh.visualstudio.com:v3/org/proj/repo", "vs-ssh.visualstudio.com"),
        ("https://org.visualstudio.com/proj/_git/repo", "org.visualstudio.com"),
        # a password holding `@`: the host follows the last one
        ("https://user:p@ss@github.com/org/repo.git", "github.com"),
    ],
)
def test_parse_host_url_forms(url: str, host: str) -> None:
    assert gitapp_config.parse_host(url) == host


@pytest.mark.parametrize(
    "url",
    [
        "file:///srv/repo.git",
        "FILE:///srv/repo.git",
        "file://server/share/repo.git",
        "/srv/repo.git",
        "../sibling/repo",
        "repo.git",
        "C:\\repos\\project",
        "C:/repos/project",
        "",
        "   ",
        "https://",
        "https:///org/repo",
        "ssh://git@host:notaport/x",
        "https://user:pa/ss@git.example.test/org/repo",
        # a remote helper's address is never read
        "persistent-https::https://git.example.test/o/r?private_token=SECRET",
        "ext::ssh -i SECRET host.example.test %S /repo",
        # an "@" after the host: the host may be part of a token
        "https://AbCd/EfGhSECRET+tail@github.com/owner/repo.git",
        "https://ghp_AbC?dEf@github.com/o/r",
        "ghp_SECRET:x-oauth-basic@github.com/o/r",
    ],
)
def test_parse_host_gives_none_without_a_host(url: str) -> None:
    assert gitapp_config.parse_host(url) is None


@pytest.mark.parametrize(
    ("url", "repository"),
    [
        ("https://github.com/owner/repo.git", "owner/repo"),
        ("https://user:token@github.com/owner/repo.git", "owner/repo"),
        ("https://user:p@ss@github.com/owner/repo.git/", "owner/repo"),
        ("ssh://git@bitbucket.org:22/owner/repo.git", "owner/repo"),
        ("git@github.com:owner/repo.git", "owner/repo"),
        ("github.com:/owner/repo", "owner/repo"),
        ("https://gitlab.com/group/sub/repo?x=1#top", "group/sub/repo"),
        ("git://github.com/owner/repo", "owner/repo"),
        ("ssh://git@[2001:db8::1]:22/owner/repo.git", "owner/repo"),
        # Azure Repos: the path as written, not the public <project>/<repo>
        ("https://org@dev.azure.com/org/proj/_git/repo", "org/proj/_git/repo"),
        ("git@ssh.dev.azure.com:v3/org/proj/repo", "v3/org/proj/repo"),
        ("git@github.com:owner/repo?private_token=SECRET#top", "owner/repo"),
        ("https://github.com/owner/repo/.git", "owner/repo"),
    ],
)
def test_parse_repository_url_forms(url: str, repository: str) -> None:
    assert gitapp_config.parse_repository(url) == repository


@pytest.mark.parametrize(
    "url",
    [
        "file:///srv/repo.git",
        "/srv/repo.git",
        "../sibling/repo",
        "C:/repos/project",
        "",
        "https://github.com",
        "https://github.com/",
        "https://github.com/.git",
        "git@github.com:",
        "https://bad_host!/owner/repo.git",
        # a raw "/" in the user part ends the host there: no token part may
        # come back as a path
        "https://AbCd/EfGhSECRET+tail@github.com/owner/repo.git",
        "https://oauth:1234/SECRETPART@github.com/owner/repo.git",
        "persistent-https::https://git.example.test/o/r?private_token=SECRET",
        "ext::ssh -i SECRET host.example.test %S /repo",
    ],
)
def test_parse_repository_gives_none_without_a_host_or_a_path(url: str) -> None:
    assert gitapp_config.parse_repository(url) is None


# remote


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    return repo


@needs_git
def test_remote_gives_each_host_and_never_the_url(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _git(
        repo,
        "remote",
        "add",
        "origin",
        "https://user:s3cr3t@github.com/eval-org/app.git",
    )
    _git(repo, "remote", "add", "mirror", "git@gitlab.com:eval-org/app.git")
    result = gitapp_config.remotes(repo)
    assert result == {
        "remotes": [
            {"name": "mirror", "host": "gitlab.com", "repository": "eval-org/app"},
            {"name": "origin", "host": "github.com", "repository": "eval-org/app"},
        ]
    }
    assert "s3cr3t" not in json.dumps(result)


@needs_git
def test_remote_applies_an_insteadof_rule(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _git(repo, "config", "url.https://github.com/.insteadOf", "gh:")
    _git(repo, "remote", "add", "origin", "gh:eval-org/app.git")
    assert gitapp_config.remotes(repo)["remotes"] == [
        {"name": "origin", "host": "github.com", "repository": "eval-org/app"}
    ]


@needs_git
def test_remote_outside_a_repo_gives_no_remotes(tmp_path: Path) -> None:
    folder = tmp_path / "plain"
    folder.mkdir()
    assert gitapp_config.remotes(folder) == {"remotes": [], "reason": "not-a-repo"}


def test_remote_without_git_gives_no_remotes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gitapp_config, "_find_git", lambda *a, **k: None)
    assert gitapp_config.remotes(tmp_path) == {"remotes": [], "reason": "no-git"}


def test_the_git_environment_passes_no_git_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GIT_DIR", "/elsewhere")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/elsewhere/config")
    env = gitapp_config._git_env()
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert not [
        name
        for name in env
        if name.startswith("GIT_") and name != "GIT_TERMINAL_PROMPT"
    ]


# finding git


def _program(folder: Path, name: str, body: str = "#!/bin/sh\nexit 0\n") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _path_of(*entries: Any) -> str:
    return os.pathsep.join(str(entry) for entry in entries)


def test_git_is_found_in_an_absolute_entry_outside_the_repo(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    real = _program(tmp_path / "bin", "git")
    found = gitapp_config._find_git(str(repo), _path_of(tmp_path / "bin"), ["git"])
    assert found is not None and os.path.isabs(found)
    assert os.path.realpath(found) == os.path.realpath(real)


def test_relative_empty_and_dot_entries_are_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    cwd = tmp_path / "cwd"
    _program(cwd, "git")
    _program(cwd / "rel", "git")
    monkeypatch.chdir(cwd)
    path = _path_of("", ".", "rel", os.curdir + os.sep + "rel")
    assert gitapp_config._find_git(str(repo), path, ["git"]) is None


def test_an_entry_inside_the_repo_or_naming_the_cwd_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    _program(repo / "tools", "git")
    _program(repo, "git")
    cwd = tmp_path / "cwd"
    _program(cwd, "git")
    monkeypatch.chdir(cwd)
    assert (
        gitapp_config._find_git(str(repo), _path_of(repo, repo / "tools", cwd), ["git"])
        is None
    )
    outside = _program(tmp_path / "bin", "git")
    found = gitapp_config._find_git(
        str(repo), _path_of(repo, repo / "tools", cwd, tmp_path / "bin"), ["git"]
    )
    assert found is not None
    assert os.path.realpath(found) == os.path.realpath(outside)


def test_a_program_that_is_a_symlink_into_the_repo_is_skipped(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    planted = _program(repo, "git")
    (tmp_path / "bin").mkdir()
    try:
        os.symlink(planted, tmp_path / "bin" / "git")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    assert (
        gitapp_config._find_git(str(repo), _path_of(tmp_path / "bin"), ["git"]) is None
    )


@pytest.mark.skipif(os.name == "nt", reason="needs the POSIX executable bit")
def test_a_file_without_the_executable_bit_is_not_git(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "git").write_text("x", encoding="utf-8")
    (tmp_path / "bin" / "git").chmod(0o644)
    assert (
        gitapp_config._find_git(str(repo), _path_of(tmp_path / "bin"), ["git"]) is None
    )


def test_the_candidate_names_follow_the_platform() -> None:
    assert gitapp_config._git_names("posix") == ["git"]
    assert gitapp_config._git_names("nt", ".COM;.EXE;.BAT;.CMD") == [
        "git.exe",
        "git.cmd",
    ]
    assert gitapp_config._git_names("nt", ".EXE") == ["git.exe"]
    assert gitapp_config._git_names("nt", ".BAT;.VBS") == []


@pytest.mark.skipif(os.name == "nt", reason="the planted program is a POSIX script")
def test_a_git_planted_in_the_repo_or_the_cwd_never_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "ran"
    body = f"#!/bin/sh\ntouch '{marker}'\nexit 0\n"
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    cwd = tmp_path / "cwd"
    for folder in (repo, cwd):
        _program(folder, "git", body)
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("PATH", _path_of("", ".", repo, cwd, "relative"))
    assert gitapp_config.remotes(repo) == {"remotes": [], "reason": "no-git"}
    assert not marker.exists()


# the command line


def _cli(cwd: Path, *args: str) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_files_command_prints_the_config(tmp_path: Path) -> None:
    _tree(tmp_path, ["src/locales/en.json", "src/locales/fr.json"])
    (tmp_path / "transifex.yml").write_text(FILE_FILTER, encoding="utf-8")
    done = _cli(tmp_path, "files", "--repo", ".", "--file", "transifex.yml")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["filters"][0]["files"][0]["source"] == (
        "src/locales/en.json"
    )


def test_the_files_command_fails_on_an_unreadable_config(tmp_path: Path) -> None:
    (tmp_path / "transifex.yml").write_text("git: [unclosed\n", encoding="utf-8")
    done = _cli(tmp_path, "files", "--repo", ".", "--file", "transifex.yml")
    assert done.returncode == 1
    assert json.loads(done.stdout)["error"] == "unreadable"


@pytest.mark.parametrize(
    "args",
    [
        ["files", "--repo", ".", "--file", "missing.yml"],
        ["files", "--repo", ".", "--file", "../outside.yml"],
        ["files", "--repo", "missing", "--file", "transifex.yml"],
        ["files", "--repo", "."],
        ["bogus"],
        [],
    ],
)
def test_the_command_line_fails_on_bad_input(tmp_path: Path, args: List[str]) -> None:
    done = _cli(tmp_path, *args)
    assert done.returncode == 1
    assert "error" in json.loads(done.stdout)
