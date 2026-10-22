"""Unit tests for the setups a repo already has: `.tx/config`, GitApp and Native."""

from __future__ import annotations

import ast
import builtins
import configparser
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Set

import assess_files
import assess_fit
import assess_setups
import assess_stacks
import pytest
import textfile
import yaml_reader
from assess_helpers import write_files

TX_NEW = (
    "[main]\n"
    "host = https://www.transifex.com\n"
    "\n"
    "[o:eval-org:p:web-app:r:en-json]\n"
    "file_filter = locales/<lang>.json\n"
    "source_file = locales/en.json\n"
    "type = KEYVALUEJSON\n"
)
GITAPP = (
    "git:\n"
    "  filters:\n"
    "    - filter_type: file\n"
    "      file_format: KEYVALUEJSON\n"
    "      source_file: src/en.json\n"
    "      translation_files_expression: src/<lang>.json\n"
)


def run(root: Path, tree: Dict[str, str]) -> Dict[str, Any]:
    """Write `tree` and run the same steps the assessment runs before `find_setups`."""
    write_files(root, tree)
    files = sorted(tree)
    found = assess_stacks.detect(root, files)
    owned = assess_stacks.assign_files(found["apps"], files)
    apps: List[Dict[str, Any]] = []
    for item in found["apps"]:
        angular = None
        if "angular" in item["stacks"]:
            angular = assess_stacks.angular_major(root, item["path"])
        dependencies = found["dependencies"][item["id"]]
        native = assess_fit.native_for_app(
            item, owned[item["id"]], dependencies, angular
        )
        apps.append({**item, "native": native})
    return assess_setups.find_setups(root, files, apps, found["dependencies"])


def of_kind(result: Dict[str, Any], kind: str) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = [s for s in result["setups"] if s["kind"] == kind]
    return found


# -- .tx/config ---------------------------------------------------------------


def test_a_new_style_config_gives_its_project_and_the_first_resource_line(
    tmp_path: Path,
) -> None:
    result = run(tmp_path, {".tx/config": TX_NEW, "package.json": "{}"})
    assert of_kind(result, "file-based") == [
        {
            "kind": "file-based",
            "app": "root",
            "file": ".tx/config",
            "location": "root",
            "line": 4,
            "projects": [{"organization": "eval-org", "project": "web-app"}],
            "supported": True,
            "reason": None,
            "settings": {},
        }
    ]
    assert result["flags"] == []


def test_a_legacy_config_gives_a_project_with_no_organization(tmp_path: Path) -> None:
    config = "[main]\nhost = https://www.transifex.com\n\n[web-app.en-json]\nfile_filter = a\n"
    setup = of_kind(run(tmp_path, {".tx/config": config}), "file-based")[0]
    assert setup["projects"] == [{"organization": None, "project": "web-app"}]
    assert setup["line"] == 4


def test_a_config_with_several_projects_lists_each_once_in_order(
    tmp_path: Path,
) -> None:
    config = (
        "[o:acme:p:site:r:a]\nfile_filter = a\n\n"
        "[o:acme:p:site:r:b]\nfile_filter = b\n\n"
        "[o:acme:p:docs:r:c]\nfile_filter = c\n\n"
        "[legacy.d]\nfile_filter = d\n"
    )
    setup = of_kind(run(tmp_path, {".tx/config": config}), "file-based")[0]
    assert setup["projects"] == [
        {"organization": "acme", "project": "site"},
        {"organization": "acme", "project": "docs"},
        {"organization": None, "project": "legacy"},
    ]
    assert setup["line"] == 1


def test_a_legacy_resource_name_may_hold_dots(tmp_path: Path) -> None:
    config = "[web-app.messages.en]\nfile_filter = a\n"
    setup = of_kind(run(tmp_path, {".tx/config": config}), "file-based")[0]
    assert setup["projects"] == [{"organization": None, "project": "web-app"}]


def test_one_project_slug_in_two_organizations_is_two_projects(tmp_path: Path) -> None:
    config = "[o:one:p:site:r:a]\nx = 1\n\n[o:two:p:site:r:b]\nx = 1\n"
    setup = of_kind(run(tmp_path, {".tx/config": config}), "file-based")[0]
    assert setup["projects"] == [
        {"organization": "one", "project": "site"},
        {"organization": "two", "project": "site"},
    ]


def test_a_repeated_section_and_a_key_with_no_value_are_tolerated(
    tmp_path: Path,
) -> None:
    config = (
        "[main]\nhost = https://www.transifex.com\n"
        "[o:a:p:b:r:c]\nfile_filter = x\n\n[o:a:p:b:r:c]\nfile_filter = y\n"
    )
    setup = of_kind(run(tmp_path, {".tx/config": config}), "file-based")[0]
    assert setup["projects"] == [{"organization": "a", "project": "b"}]
    assert "config_error" not in setup["settings"]


def test_a_config_the_cli_refuses_is_a_parse_error(tmp_path: Path) -> None:
    host = "[main]\nhost = https://www.transifex.com\n"
    refused = {
        "no-host": "[o:a:p:b:r:c]\nfile_filter = x\n",
        "no-main": "[o:a:p:b:r:c]\nfile_filter = x\n",
        "key-without-equals": host + "[o:a:p:b:r:c]\nfile_filter = x\nbare\n",
        "seven-parts": host + "[o:a:p:b:r:c:v2]\nfile_filter = x\n",
    }
    for name, config in refused.items():
        root = tmp_path / name
        setup = of_kind(run(root, {".tx/config": config}), "file-based")[0]
        assert setup["settings"] == {"config_error": "parse-error"}, name
        assert setup["projects"] == [] or name in ("no-host", "no-main"), name


def test_an_indented_line_is_a_line_of_its_own_as_in_the_cli(tmp_path: Path) -> None:
    config = (
        "[main]\nhost = https://www.transifex.com\n[o:a:p:b:r:c]\n"
        "file_filter = x/<lang>.json\n  source_file = x/en.json\n"
    )
    write_files(tmp_path, {".tx/config": config})
    found = assess_setups.find_setups(tmp_path, [".tx/config"], [], {})
    (section,) = sections(assess_setups.declared_sources(tmp_path, found["setups"]))
    assert section["file_filter"] == "x/<lang>.json"
    assert section["source_file"] == "x/en.json"


def test_a_cp1252_config_and_a_key_above_the_first_section_are_read(
    tmp_path: Path,
) -> None:
    text = (
        "lang_map = pt_BR: pt-br\n"
        "[main]\nhost = https://www.transifex.com\n"
        "# \u00dcbersetzung\n"
        "[o:a:p:b:r:c]\nfile_filter = x\n"
    )
    write_files(tmp_path, {".tx/config": text.encode("cp1252")})
    setup = of_kind(
        assess_setups.find_setups(tmp_path, [".tx/config"], [], {}), "file-based"
    )[0]
    assert setup["projects"] == [{"organization": "a", "project": "b"}]
    assert "config_error" not in setup["settings"]


def test_a_config_with_an_unparsable_line_names_no_project(tmp_path: Path) -> None:
    config = "[o:a:p:b:r:c]\n= value without a key\n"
    setup = of_kind(run(tmp_path, {".tx/config": config}), "file-based")[0]
    assert (setup["projects"], setup["line"]) == ([], None)


def test_an_indented_section_header_is_still_found_on_its_line(
    tmp_path: Path,
) -> None:
    config = "# a comment\n\n  [o:a:p:b:r:c]\nfile_filter = x\n"
    setup = of_kind(run(tmp_path, {".tx/config": config}), "file-based")[0]
    assert setup["projects"] == [{"organization": "a", "project": "b"}]
    assert setup["line"] == 3


def test_a_resource_name_may_hold_dots(tmp_path: Path) -> None:
    config = "[o:acme:p:site:r:app.messages]\nfile_filter = a\n"
    setup = of_kind(run(tmp_path, {".tx/config": config}), "file-based")[0]
    assert setup["projects"] == [{"organization": "acme", "project": "site"}]


def test_a_config_with_no_resource_section_names_no_project(tmp_path: Path) -> None:
    config = "[main]\nhost = https://www.transifex.com\n"
    setup = of_kind(run(tmp_path, {".tx/config": config}), "file-based")[0]
    assert setup["projects"] == []
    assert setup["line"] is None
    assert setup["supported"] is True


def test_percent_signs_are_read_as_they_are(tmp_path: Path) -> None:
    config = "[o:a:p:b:r:c]\nfile_filter = 100%/<lang>.json\n"
    setup = of_kind(run(tmp_path, {".tx/config": config}), "file-based")[0]
    assert setup["projects"] == [{"organization": "a", "project": "b"}]


def test_a_config_in_an_app_folder_belongs_to_that_app(tmp_path: Path) -> None:
    tree = {
        "package.json": '{"workspaces": ["apps/*"], "dependencies": {"react": "18"}}',
        "src/index.js": "x",
        "apps/web/package.json": '{"dependencies": {"react-intl": "6"}}',
        "apps/web/.tx/config": TX_NEW,
        ".tx/config": "[o:o:p:root-project:r:r]\nfile_filter = a\n",
    }
    result = run(tmp_path, tree)
    by_file = {s["file"]: s for s in of_kind(result, "file-based")}
    assert sorted(by_file) == [".tx/config", "apps/web/.tx/config"]
    assert by_file[".tx/config"]["app"] == "root"
    assert by_file["apps/web/.tx/config"]["app"] == "web"
    assert by_file["apps/web/.tx/config"]["projects"] == [
        {"organization": "eval-org", "project": "web-app"}
    ]


def test_only_a_file_named_config_in_a_tx_folder_is_a_config(tmp_path: Path) -> None:
    tree = {
        "package.json": "{}",
        "other.tx/config": TX_NEW,
        ".tx/config.bak": TX_NEW,
        ".tx/notes": TX_NEW,
        "x/tx/config": TX_NEW,
    }
    assert run(tmp_path, tree)["setups"] == []


def test_a_config_outside_every_app_has_no_app(tmp_path: Path) -> None:
    write_files(tmp_path, {".tx/config": TX_NEW, "apps/web/package.json": "{}"})
    apps = [
        {
            "id": "web",
            "path": "apps/web",
            "stacks": ["react"],
            "native": {"fits": True, "reason": None},
        }
    ]
    files = [".tx/config", "apps/web/package.json"]
    result = assess_setups.find_setups(tmp_path, files, apps, {"web": {}})
    assert [s["app"] for s in result["setups"]] == [None]


def test_a_malformed_config_is_still_a_setup_with_no_projects(tmp_path: Path) -> None:
    config = "junk before any section\n[o:a:p:b:r:c]\nfile_filter = a\n"
    result = run(tmp_path, {".tx/config": config})
    setup = of_kind(result, "file-based")[0]
    assert setup["projects"] == []
    assert setup["line"] is None
    assert setup["supported"] is True
    assert setup["reason"] is None
    assert setup["settings"] == {"config_error": "parse-error"}


@pytest.mark.parametrize(
    "config",
    [
        "junk before any section\n[o:a:p:b:r:c]\nfile_filter = a\n",
        "bare_key_before_any_section\n",
        "[o:a:p:b:r:c]\n= value without a key\n",
    ],
    ids=["header-less-line", "header-less-key", "empty-key"],
)
def test_a_config_that_does_not_parse_has_the_parse_error(
    tmp_path: Path, config: str
) -> None:
    result = run(tmp_path, {".tx/config": config})
    setup = of_kind(result, "file-based")[0]
    assert setup["settings"] == {"config_error": "parse-error"}
    assert setup["projects"] == []
    assert setup["supported"] is True


def test_a_config_over_the_limit_has_the_too_large_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(assess_files, "MAX_FILE_BYTES", len(TX_NEW) - 1)
    result = run(tmp_path / "big", {".tx/config": TX_NEW})
    setup = of_kind(result, "file-based")[0]
    assert setup["projects"] == []
    assert setup["line"] is None
    assert setup["supported"] is True
    assert setup["reason"] is None
    assert setup["settings"] == {"config_error": "too-large"}
    assert result["flags"] == []
    monkeypatch.setattr(assess_files, "MAX_FILE_BYTES", len(TX_NEW))
    ok = of_kind(run(tmp_path / "exact", {".tx/config": TX_NEW}), "file-based")[0]
    assert ok["projects"] == [{"organization": "eval-org", "project": "web-app"}]
    assert "config_error" not in ok["settings"]


def test_a_config_that_is_not_text_has_the_parse_error(tmp_path: Path) -> None:
    write_files(tmp_path, {".tx/config": b"[o:a:p:b:r:c]\n\xff\xfe\x00 \x80\n"})
    result = assess_setups.find_setups(tmp_path, [".tx/config"], [], {})
    assert [(s["projects"], s["settings"]) for s in result["setups"]] == [
        ([], {"config_error": "parse-error"})
    ]


def test_an_os_error_while_reading_a_config_has_the_unreadable_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_files(tmp_path, {".tx/config": TX_NEW})

    def refuse(path: Any) -> Any:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(textfile, "read_text", refuse)
    result = assess_setups.find_setups(tmp_path, [".tx/config"], [], {})
    assert [(s["projects"], s["settings"]) for s in result["setups"]] == [
        ([], {"config_error": "unreadable"})
    ]


def test_a_decode_failure_that_is_not_an_os_error_has_the_undecodable_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_files(tmp_path, {".tx/config": TX_NEW})

    def refuse(path: Any) -> Any:
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    monkeypatch.setattr(textfile, "read_text", refuse)
    result = assess_setups.find_setups(tmp_path, [".tx/config"], [], {})
    assert [s["settings"] for s in result["setups"]] == [
        {"config_error": "undecodable"}
    ]


@pytest.mark.skipif(
    os.name == "nt", reason="chmod cannot remove read access on Windows"
)
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root reads files whatever their mode",
)
def test_a_config_without_read_permission_has_the_unreadable_error(
    tmp_path: Path,
) -> None:
    write_files(tmp_path, {".tx/config": TX_NEW})
    target = tmp_path / ".tx" / "config"
    target.chmod(0)
    try:
        result = assess_setups.find_setups(tmp_path, [".tx/config"], [], {})
    finally:
        target.chmod(0o600)
    assert [(s["projects"], s["settings"]) for s in result["setups"]] == [
        ([], {"config_error": "unreadable"})
    ]


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symlinks on this platform")
def test_a_config_that_is_a_link_out_of_the_repo_has_the_unsafe_path_error(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside"
    write_files(outside, {"config": TX_NEW})
    repo = tmp_path / "repo"
    (repo / ".tx").mkdir(parents=True)
    try:
        os.symlink(outside / "config", repo / ".tx" / "config")
    except OSError:
        pytest.skip("symlinks are not allowed here")
    result = assess_setups.find_setups(repo, [".tx/config"], [], {})
    assert [(s["projects"], s["line"], s["settings"]) for s in result["setups"]] == [
        ([], None, {"config_error": "unsafe-path"})
    ]


def test_a_malformed_config_still_sets_the_double_sync_flag(tmp_path: Path) -> None:
    result = run(tmp_path, {".tx/config": "junk\n", "transifex.yml": GITAPP})
    assert result["flags"] == ["both-tx-config-and-gitapp"]


def test_a_clean_config_has_no_config_error_key(tmp_path: Path) -> None:
    setup = of_kind(run(tmp_path, {".tx/config": TX_NEW}), "file-based")[0]
    assert setup["settings"] == {}
    assert "config_error" not in setup["settings"]


# -- GitApp -------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "transifex.yml",
        "config/sync.yaml",
        "tools/deep/er/anything.yml",
        ".transifex.yml",
    ],
)
def test_a_gitapp_config_is_found_by_content_under_any_name_and_folder(
    tmp_path: Path, path: str
) -> None:
    result = run(tmp_path, {path: GITAPP, "package.json": "{}"})
    assert of_kind(result, "gitapp") == [
        {
            "kind": "gitapp",
            "app": "root",
            "file": path,
            "location": assess_setups._location(path),
            "line": 2,
            "projects": [],
            "supported": True,
            "reason": None,
            "settings": {},
        }
    ]


def test_a_gitapp_config_with_filters_at_the_root_is_found(tmp_path: Path) -> None:
    root_level = (
        "filters:\n"
        "  - filter_type: file\n"
        "    translation_files_expression: src/<lang>.json\n"
    )
    result = run(tmp_path, {"sync.yml": root_level})
    assert [s["file"] for s in of_kind(result, "gitapp")] == ["sync.yml"]
    assert of_kind(result, "gitapp")[0]["line"] == 1


def test_a_yaml_file_without_filters_is_ignored(tmp_path: Path) -> None:
    tree = {
        "package.json": "{}",
        "a.yml": "name: ci\non: push\n",
        "b.yml": "git:\n  branch: main\n",
        "c.yml": "filters:\n  - name: a\n",
        "d.yml": "filters:\n  - filter_type: file\n",
        "e.yml": "git:\n  filters: []\n",
        "f.yml": "",
        "g.yml": "just text\n",
    }
    result = run(tmp_path, tree)
    assert result["setups"] == []
    assert result["pr_branch_names"] == []


def test_only_yaml_files_are_looked_at(tmp_path: Path) -> None:
    tree = {"package.json": "{}", "sync.txt": GITAPP, "sync.json": GITAPP}
    assert run(tmp_path, tree)["setups"] == []


def test_a_yaml_extension_is_matched_in_any_case(tmp_path: Path) -> None:
    result = run(tmp_path, {"SYNC.YML": GITAPP, "other.Yaml": GITAPP})
    assert [s["file"] for s in of_kind(result, "gitapp")] == ["SYNC.YML", "other.Yaml"]


@pytest.mark.parametrize(
    "git_value", ["git: text\n", "git:\n"], ids=["scalar", "empty"]
)
def test_a_git_value_that_is_not_a_map_replaces_the_config_and_hides_root_settings(
    tmp_path: Path, git_value: str
) -> None:
    config = (
        "filters:\n"
        "  - filter_type: file\n"
        "    file_format: KEYVALUEJSON\n"
        "    source_file: src/en.json\n"
        "    translation_files_expression: src/<lang>.json\n"
        + git_value
        + "settings:\n  pr_branch_name: x\n"
    )
    result = run(tmp_path, {"transifex.yml": config})
    setups = of_kind(result, "gitapp")
    assert [s["file"] for s in setups] == ["transifex.yml"]
    assert setups[0]["settings"] == {}
    assert result["pr_branch_names"] == []


def test_pr_branch_name_is_read_from_the_settings(tmp_path: Path) -> None:
    config = GITAPP + "  settings:\n    pr_branch_name: l10n/<br_unique_id>\n"
    result = run(tmp_path, {"transifex.yml": config})
    setup = of_kind(result, "gitapp")[0]
    assert setup["settings"] == {"pr_branch_name": "l10n/<br_unique_id>"}
    assert result["pr_branch_names"] == ["l10n/<br_unique_id>"]


def test_pr_branch_name_under_git_is_read_when_git_is_present(
    tmp_path: Path,
) -> None:
    under_git = GITAPP + "  settings:\n    pr_branch_name: inner\n"
    result = run(tmp_path, {"transifex.yml": under_git})
    assert of_kind(result, "gitapp")[0]["settings"] == {"pr_branch_name": "inner"}
    assert result["pr_branch_names"] == ["inner"]


def test_root_settings_are_read_only_when_there_is_no_git_key(tmp_path: Path) -> None:
    root = (
        "filters:\n"
        "  - filter_type: file\n"
        "    translation_files_expression: src/<lang>.json\n"
        "settings:\n"
        "  pr_branch_name: outer\n"
    )
    result = run(tmp_path, {"transifex.yml": root})
    assert of_kind(result, "gitapp")[0]["settings"] == {"pr_branch_name": "outer"}
    assert result["pr_branch_names"] == ["outer"]


def test_root_settings_next_to_a_git_key_are_ignored(tmp_path: Path) -> None:
    ignored = GITAPP + "settings:\n  pr_branch_name: outer\n"
    both = (
        GITAPP
        + "  settings:\n    pr_branch_name: inner\n"
        + ("settings:\n  pr_branch_name: outer\n")
    )
    first = run(tmp_path / "a", {"transifex.yml": ignored})
    second = run(tmp_path / "b", {"transifex.yml": both})
    assert of_kind(first, "gitapp")[0]["settings"] == {}
    assert first["pr_branch_names"] == []
    assert second["pr_branch_names"] == ["inner"]


@pytest.mark.parametrize(
    "settings",
    [
        "settings:\n  other: x\n",
        "settings:\n  pr_branch_name: ''\n",
        "settings:\n  pr_branch_name:\n    - a\n",
        "settings:\n  pr_branch_name: {a: b}\n",
        "settings: text\n",
        "settings:\n  - pr_branch_name\n",
    ],
    ids=["missing", "empty", "list", "map", "scalar-settings", "list-settings"],
)
def test_a_pr_branch_name_that_is_not_text_is_left_out(
    tmp_path: Path, settings: str
) -> None:
    under_git = "".join("  " + line for line in settings.splitlines(True))
    result = run(tmp_path, {"transifex.yml": GITAPP + under_git})
    assert of_kind(result, "gitapp")[0]["settings"] == {}
    assert result["pr_branch_names"] == []


def test_every_config_names_its_own_branch_pattern(tmp_path: Path) -> None:
    tree = {
        "b/sync.yml": GITAPP + "  settings:\n    pr_branch_name: two\n",
        "a/sync.yml": GITAPP + "  settings:\n    pr_branch_name: one\n",
        "c/sync.yml": GITAPP,
    }
    result = run(tmp_path, tree)
    assert [s["file"] for s in of_kind(result, "gitapp")] == [
        "a/sync.yml",
        "b/sync.yml",
        "c/sync.yml",
    ]
    assert result["pr_branch_names"] == ["one", "two"]


def test_a_yaml_the_reader_cannot_read_is_found_by_its_lines(tmp_path: Path) -> None:
    # A tab is a syntax error for the reader.
    both = "\tx: 1\n" + GITAPP
    only_filters = "\tx: 1\nfilters:\n  - filter_type: file\n"
    only_expression = "\tx: 1\ntranslation_files_expression: a\n"
    result = run(
        tmp_path,
        {"a.yml": both, "b.yml": only_filters, "c.yml": only_expression},
    )
    found = of_kind(result, "gitapp")
    assert [s["file"] for s in found] == ["a.yml"]
    assert found[0]["line"] == 3
    assert found[0]["settings"] == {}
    assert result["pr_branch_names"] == []


def test_a_branch_name_in_a_yaml_the_reader_cannot_read_is_not_taken(
    tmp_path: Path,
) -> None:
    text = "\tx: 1\n" + GITAPP + "  settings:\n    pr_branch_name: inner\n"
    result = run(tmp_path, {"a.yml": text})
    assert [s["settings"] for s in of_kind(result, "gitapp")] == [{}]
    assert result["pr_branch_names"] == []


def test_a_yaml_that_cannot_be_read_or_is_too_large_is_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(assess_files, "MAX_FILE_BYTES", len(GITAPP) - 1)
    assert run(tmp_path / "big", {"sync.yml": GITAPP})["setups"] == []
    monkeypatch.setattr(assess_files, "MAX_FILE_BYTES", len(GITAPP))
    exact = run(tmp_path / "exact", {"sync.yml": GITAPP})
    assert [s["file"] for s in of_kind(exact, "gitapp")] == ["sync.yml"]


def test_a_yaml_that_is_not_text_is_ignored(tmp_path: Path) -> None:
    broken = b"\xff\xfe\x00 not utf8 \x80\n" + GITAPP.encode()
    write_files(tmp_path, {"sync.yml": broken})
    assert assess_setups.find_setups(tmp_path, ["sync.yml"], [], {})["setups"] == []


def test_the_line_reading_gives_the_line_of_the_filters_key(tmp_path: Path) -> None:
    text = "\tx: 1\n\n\nfilters:\n  translation_files_expression: a\n"
    crlf = "\tx: 1\r\nfilters:\r\n  translation_files_expression: a\r\n"
    result = run(tmp_path, {"a.yml": text, "b.yml": crlf})
    assert [(s["file"], s["line"]) for s in of_kind(result, "gitapp")] == [
        ("a.yml", 4),
        ("b.yml", 2),
    ]
    assert assess_setups.is_gitapp_text(crlf)


def test_a_very_deep_tree_is_not_a_gitapp_config_and_does_not_raise() -> None:
    span = (0, 0)
    node: Any = yaml_reader.Map([], 1, 1, 1, 1, span)
    for _ in range(5000):
        entry = yaml_reader.Entry("git", 1, 1, node)
        node = yaml_reader.Map([entry], 1, 1, 1, 1, span)
    assert assess_setups.is_gitapp_config(node) is False


def test_the_content_check_is_the_one_public_rule() -> None:
    assert callable(assess_setups.is_gitapp_config)
    assert callable(assess_setups.is_gitapp_text)


def reader_root(text: str) -> Any:
    doc = yaml_reader.read(text)
    assert isinstance(doc, yaml_reader.Doc)
    return doc.root


def test_a_complete_filters_list_is_a_gitapp_config_at_the_root_and_under_git() -> None:
    filters = (
        "filters:\n"
        "  - filter_type: file\n"
        "    translation_files_expression: a/<lang>.json\n"
    )
    nested = "git:\n" + "".join("  " + line + "\n" for line in filters.splitlines())
    assert assess_setups.is_gitapp_config(reader_root(filters)) is True
    assert assess_setups.is_gitapp_config(reader_root(nested)) is True


@pytest.mark.parametrize(
    "text",
    [
        "filters:\n  - translation_files_expression: a\n",
        "filters:\n  - filter_type: file\n",
        "filters:\n  - filter_type: file\n    translation_files_expression: a\n  - filter_type: file\n",
        "filters:\n  - filter_type: file\n  - filter_type: file\n    translation_files_expression: a\n",
        "filters:\n  - plain\n",
        "filters: text\n",
        "filters:\n  key: value\n",
        "other: 1\n",
        "- a\n- b\n",
        "text\n",
    ],
    ids=[
        "no-type",
        "no-expression",
        "mixed",
        "mixed-reversed",
        "scalars",
        "scalar-filters",
        "map-filters",
        "no-filters",
        "list-root",
        "scalar-root",
    ],
)
def test_an_incomplete_filters_list_is_not_a_gitapp_config(text: str) -> None:
    assert assess_setups.is_gitapp_config(reader_root(text)) is False


def test_an_incomplete_filters_list_never_hides_a_complete_git_list() -> None:
    complete = (
        "  filters:\n    - filter_type: file\n      translation_files_expression: a\n"
    )
    text = "filters:\n  - plain\ngit:\n" + complete
    assert assess_setups.is_gitapp_config(reader_root(text)) is True
    reverse = "git:\n" + complete + "filters:\n  - plain\n"
    assert assess_setups.is_gitapp_config(reader_root(reverse)) is True
    assert (
        assess_setups.is_gitapp_config(
            reader_root("git:\n  x: 1\nfilters:\n  - plain\n")
        )
        is False
    )


def test_a_git_key_without_filters_does_not_stop_the_search() -> None:
    text = (
        "git:\n  branch: main\n"
        "filters:\n  - filter_type: file\n    translation_files_expression: a\n"
    )
    assert assess_setups.is_gitapp_config(reader_root(text)) is True


def test_an_empty_filters_list_is_not_a_gitapp_config() -> None:
    # The reader gives no empty list for `filters: []` (it is read by lines), so
    # the node is built by hand.
    span = (0, 0)
    empty = yaml_reader.Seq([], 1, 1, 1, 1, span)
    entry = yaml_reader.Entry("filters", 1, 1, empty)
    root = yaml_reader.Map([entry], 1, 1, 1, 1, span)
    assert assess_setups.is_gitapp_config(root) is False
    git = yaml_reader.Map([yaml_reader.Entry("git", 1, 1, root)], 1, 1, 1, 1, span)
    assert assess_setups.is_gitapp_config(git) is False


def test_nothing_but_a_map_is_a_gitapp_config() -> None:
    assert assess_setups.is_gitapp_config(None) is False
    assert assess_setups.is_gitapp_config("filters") is False
    assert assess_setups.is_gitapp_config([]) is False


def test_the_line_reading_needs_both_markers() -> None:
    assert assess_setups.is_gitapp_text("\tx: 1\n" + GITAPP) is True
    assert assess_setups.is_gitapp_text("filters:\n  translation_files_expression: a\n")
    assert not assess_setups.is_gitapp_text("filters:\n  - filter_type: file\n")
    assert not assess_setups.is_gitapp_text("translation_files_expression: a\n")
    assert not assess_setups.is_gitapp_text(
        "filters: []\ntranslation_files_expression: a"
    )
    assert not assess_setups.is_gitapp_text("")


def test_the_line_reading_finds_the_filters_line_only_as_a_whole_key() -> None:
    assert assess_setups.is_gitapp_text("  filters:  \ntranslation_files_expression: a")
    assert not assess_setups.is_gitapp_text(
        "my_filters:\ntranslation_files_expression: a"
    )


# -- locale detection uses the same rule ---------------------------------------


def test_locale_detection_has_no_gitapp_rule_of_its_own() -> None:
    import assess_locales

    assert not hasattr(assess_locales, "_is_gitapp_config")
    assert not hasattr(assess_locales, "_GITAPP_FILTERS")
    assert not hasattr(assess_locales, "is_gitapp_config")
    assert vars(assess_locales)["assess_setups"] is assess_setups


def test_locale_detection_asks_the_setups_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import assess_locales

    write_files(tmp_path, {"i18n/app.yml": "a:\n  b: c\n", "i18n/bad.yml": "\tx: 1\n"})
    assert assess_locales.detect_format(tmp_path, "i18n/app.yml") == "YAML_GENERIC"
    assert assess_locales.detect_format(tmp_path, "i18n/bad.yml") == "YAML_GENERIC"
    monkeypatch.setattr(assess_setups, "is_gitapp_config", lambda node: True)
    assert assess_locales.detect_format(tmp_path, "i18n/app.yml") is None
    monkeypatch.setattr(assess_setups, "is_gitapp_text", lambda text: True)
    assert assess_locales.detect_format(tmp_path, "i18n/bad.yml") is None


def test_setups_do_not_import_locale_detection() -> None:
    source = Path(assess_setups.__file__).read_text(encoding="utf-8")
    imported: Set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "assess_locales" not in imported
    assert not imported & {"socket", "urllib", "http", "subprocess", "ssl"}


# -- Native: JavaScript -------------------------------------------------------


def pkg(deps: Dict[str, str]) -> str:
    return json.dumps({"dependencies": deps})


@pytest.mark.parametrize(
    ("stack_deps", "package"),
    [
        ({"react": "18"}, "@transifex/native"),
        ({"react": "18"}, "@transifex/react"),
        ({"vue": "3"}, "@transifex/vue"),
        ({"vue": "3"}, "@transifex/vue-i18n"),
        ({"vite": "5"}, "@transifex/dom"),
        ({"vite": "5"}, "@transifex/cli"),
        ({"@angular/core": "16.1.0"}, "@transifex/angular"),
    ],
    ids=["native", "react", "vue", "vue-star", "dom", "cli", "angular"],
)
def test_a_native_javascript_dependency_on_a_fitting_app_is_supported(
    tmp_path: Path, stack_deps: Dict[str, str], package: str
) -> None:
    deps = {**stack_deps, package: "1.0.0"}
    result = run(tmp_path, {"package.json": pkg(deps), "src/index.js": "x"})
    assert of_kind(result, "native") == [
        {
            "kind": "native",
            "app": "root",
            "file": "package.json",
            "location": "root",
            "line": None,
            "projects": [],
            "supported": True,
            "reason": None,
            "settings": {"public_token": "unknown", "sdk": "javascript"},
        }
    ]
    assert result["flags"] == []


@pytest.mark.parametrize(
    "package",
    ["@transifex/nativex", "@transifex/vu", "@transifex/", "transifex", "@transifex"],
)
def test_other_transifex_package_names_are_not_a_native_setup(
    tmp_path: Path, package: str
) -> None:
    deps = {"react": "18", package: "1"}
    assert run(tmp_path, {"package.json": pkg(deps)})["setups"] == []


def test_the_dependency_sections_all_count(tmp_path: Path) -> None:
    manifest = json.dumps(
        {"dependencies": {"react": "18"}, "devDependencies": {"@transifex/cli": "1"}}
    )
    result = run(tmp_path, {"package.json": manifest})
    assert len(of_kind(result, "native")) == 1


def test_angular_18_is_an_unsupported_native_setup(tmp_path: Path) -> None:
    deps = {"@angular/core": "18.0.0", "@transifex/angular": "1"}
    result = run(tmp_path, {"package.json": pkg(deps)})
    setup = of_kind(result, "native")[0]
    assert setup["supported"] is False
    assert setup["reason"] == "angular-version"
    assert result["flags"] == ["unsupported-existing-setup"]


def test_an_angular_app_with_no_readable_major_is_unsupported(tmp_path: Path) -> None:
    deps = {"@angular/core": "latest", "@transifex/angular": "1"}
    setup = of_kind(run(tmp_path, {"package.json": pkg(deps)}), "native")[0]
    assert (setup["supported"], setup["reason"]) == (False, "angular-version-unknown")


def test_a_react_native_app_with_native_is_unsupported(tmp_path: Path) -> None:
    deps = {"react-native": "0.74", "@transifex/native": "1"}
    result = run(tmp_path, {"package.json": pkg(deps)})
    setup = of_kind(result, "native")[0]
    assert (setup["supported"], setup["reason"]) == (False, "react-native")
    assert result["flags"] == ["unsupported-existing-setup"]


def test_one_unsupported_native_setup_among_supported_ones_sets_the_flag(
    tmp_path: Path,
) -> None:
    tree = {
        "package.json": '{"workspaces": ["apps/*"]}',
        "apps/a-web/package.json": pkg({"react": "18", "@transifex/native": "1"}),
        "apps/b-mobile/package.json": pkg(
            {"react-native": "1", "@transifex/native": "1"}
        ),
        "apps/web/src/a.js": "x",
        "apps/mobile/src/a.js": "x",
    }
    result = run(tmp_path, tree)
    by_app = {s["app"]: s for s in of_kind(result, "native")}
    assert by_app["a-web"]["supported"] is True
    assert by_app["b-mobile"]["supported"] is False
    assert result["flags"] == ["unsupported-existing-setup"]


def test_with_several_native_packages_the_first_name_in_order_gives_the_file(
    tmp_path: Path,
) -> None:
    tree = {
        "package.json": pkg({"react": "18", "@transifex/native": "1"}),
        "tools/package.json": pkg({"@transifex/cli": "1"}),
        "src/a.js": "x",
    }
    setup = of_kind(run(tmp_path, tree), "native")[0]
    assert setup["file"] == "tools/package.json"


def test_the_manifest_of_a_merged_folder_is_the_setup_file(tmp_path: Path) -> None:
    tree = {
        "package.json": pkg({"react": "18"}),
        "tools/package.json": pkg({"@transifex/cli": "1"}),
        "src/a.js": "x",
    }
    setup = of_kind(run(tmp_path, tree), "native")[0]
    assert (setup["app"], setup["file"]) == ("root", "tools/package.json")


# -- the public token ---------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "content", "expected"),
    [
        (
            "src/transifex-token.ts",
            'export const TRANSIFEX_TOKEN = "abc-FAKE";\n',
            "present",
        ),
        ("src/transifex-token.ts", 'export const TRANSIFEX_TOKEN = "";\n', "absent"),
        (
            "src/transifex-token.ts",
            'export const TRANSIFEX_TOKEN: string = "x";',
            "present",
        ),
        ("src/transifex-token.js", "export const TRANSIFEX_TOKEN = 'x';", "present"),
        ("src/transifex-token.js", "export const TRANSIFEX_TOKEN = '';", "absent"),
        ("transifex-token.js", 'window.TRANSIFEX_TOKEN = "";', "absent"),
        ("transifex-token.js", 'window.TRANSIFEX_TOKEN = "abc";', "present"),
        ("src/transifex-token.js", "export const TRANSIFEX_TOKEN = `x`;", "present"),
        ("src/transifex-token.js", "export const TRANSIFEX_TOKEN = ``;", "absent"),
        (
            "src/transifex-token.js",
            "export const TRANSIFEX_TOKEN = fromSomewhere();",
            "unknown",
        ),
        ("src/transifex-token.js", "// nothing here\n", "unknown"),
        ("src/transifex-token.js", 'export const TRANSIFEX_TOKEN = "', "unknown"),
        ("src/Transifex-token.js", 'export const TRANSIFEX_TOKEN = "x";', "unknown"),
        ("src/transifex-token.json", 'export const TRANSIFEX_TOKEN = "x";', "unknown"),
    ],
    ids=[
        "ts-present",
        "ts-empty",
        "ts-annotated",
        "js-single",
        "js-single-empty",
        "window-empty",
        "window-present",
        "backtick",
        "backtick-empty",
        "not-a-literal",
        "no-assignment",
        "unterminated",
        "wrong-case-name",
        "wrong-extension",
    ],
)
def test_the_public_token_is_present_absent_or_unknown_from_its_file(
    tmp_path: Path, name: str, content: str, expected: str
) -> None:
    tree = {
        "package.json": pkg({"react": "18", "@transifex/native": "1"}),
        name: content,
    }
    result = run(tmp_path, tree)
    setup = of_kind(result, "native")[0]
    assert setup["settings"] == {"public_token": expected, "sdk": "javascript"}
    assert "abc-FAKE" not in json.dumps(result)


def test_a_present_token_value_never_reaches_the_result(tmp_path: Path) -> None:
    secret = "tok_FAKE_0123456789"
    tree = {
        "package.json": pkg({"react": "18", "@transifex/native": "1"}),
        "src/transifex-token.js": f'export const TRANSIFEX_TOKEN = "{secret}";\n',
    }
    result = run(tmp_path, tree)
    assert secret not in json.dumps(result)
    assert of_kind(result, "native")[0]["settings"] == {
        "public_token": "present",
        "sdk": "javascript",
    }


@pytest.mark.parametrize(
    "value",
    ["process.env.TRANSIFEX_TOKEN", "import.meta.env.VITE_TX_TOKEN", "getToken()"],
    ids=["process-env", "import-meta-env", "call"],
)
def test_a_token_assigned_from_a_reference_is_unknown(
    tmp_path: Path, value: str
) -> None:
    tree = {
        "package.json": pkg({"react": "18", "@transifex/native": "1"}),
        "src/transifex-token.js": f"export const TRANSIFEX_TOKEN = {value};\n",
    }
    setup = of_kind(run(tmp_path, tree), "native")[0]
    assert setup["settings"]["public_token"] == "unknown"


def test_the_token_value_appears_nowhere_in_the_output(tmp_path: Path) -> None:
    secret = "1/0123abcd4567efgh_FAKE_TOKEN_VALUE"
    tree = {
        "package.json": pkg({"react": "18", "@transifex/native": "1"}),
        "src/transifex-token.ts": f"export const TRANSIFEX_TOKEN: string = '{secret}';\n",
        "app/transifex-token.js": f"const TRANSIFEX_TOKEN = `{secret}`;\n",
    }
    result = run(tmp_path, tree)
    assert of_kind(result, "native")[0]["settings"]["public_token"] == "present"
    assert secret not in json.dumps(result)
    assert "FAKE_TOKEN" not in json.dumps(result)


def test_not_even_the_first_character_of_the_token_reaches_the_output(
    tmp_path: Path,
) -> None:
    secret = "Q9zk_only_this_one"
    tree = {
        "package.json": pkg({"react": "18", "@transifex/native": "1"}),
        "src/transifex-token.js": f'export const TRANSIFEX_TOKEN = "{secret}";\n',
    }
    dumped = json.dumps(run(tmp_path, tree))
    assert secret not in dumped
    assert "Q" not in dumped


def test_a_token_file_of_another_app_does_not_count(tmp_path: Path) -> None:
    deps = pkg({"react": "18", "@transifex/native": "1"})
    tree = {
        "package.json": '{"workspaces": ["apps/*"]}',
        "apps/a/package.json": deps,
        "apps/a/src/transifex-token.js": 'export const TRANSIFEX_TOKEN = "x";',
        "apps/b/package.json": deps,
        "apps/b/src/index.js": "x",
        "apps/a/src/index.js": "x",
    }
    by_app = {s["app"]: s for s in of_kind(run(tmp_path, tree), "native")}
    assert by_app["a"]["settings"] == {"public_token": "present", "sdk": "javascript"}
    assert by_app["b"]["settings"] == {"public_token": "unknown", "sdk": "javascript"}


def test_a_present_token_wins_over_an_empty_one(tmp_path: Path) -> None:
    tree = {
        "package.json": pkg({"react": "18", "@transifex/native": "1"}),
        "src/transifex-token.js": 'export const TRANSIFEX_TOKEN = "";',
        "src/b/transifex-token.ts": 'export const TRANSIFEX_TOKEN = "x";',
    }
    assert of_kind(run(tmp_path, tree), "native")[0]["settings"] == {
        "public_token": "present",
        "sdk": "javascript",
    }


def test_a_token_file_over_the_limit_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = 'export const TRANSIFEX_TOKEN = "x";'
    tree = {
        "package.json": pkg({"react": "18", "@transifex/native": "1"}),
        "src/transifex-token.js": content,
    }
    monkeypatch.setattr(assess_files, "MAX_FILE_BYTES", len(content))
    assert of_kind(run(tmp_path / "a", tree), "native")[0]["settings"] == {
        "public_token": "present",
        "sdk": "javascript",
    }
    monkeypatch.setattr(assess_files, "MAX_FILE_BYTES", len(content) - 1)
    # the manifest is also past the limit now, so the setup comes from the map
    write_files(tmp_path / "b", tree)
    found = assess_stacks.detect(tmp_path / "b", sorted(tree))
    apps = [{**found["apps"][0], "native": {"fits": True, "reason": None}}]
    result = assess_setups.find_setups(
        tmp_path / "b", sorted(tree), apps, found["dependencies"]
    )
    assert of_kind(result, "native")[0]["settings"] == {
        "public_token": "unknown",
        "sdk": "javascript",
    }


def test_a_vite_app_with_its_token_in_env_is_unknown_and_env_is_never_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "SECRET-IN-ENV-FAKE"
    tree = {
        "package.json": pkg({"react": "18", "vite": "5", "@transifex/native": "1"}),
        "vite.config.js": "export default {}",
        "src/main.jsx": "x",
        ".env": f"VITE_TRANSIFEX_TOKEN={secret}\n",
        ".env.local": f"VITE_TRANSIFEX_TOKEN={secret}\n",
        ".env.production.yml": GITAPP,
        ".tx/config": TX_NEW,
    }
    write_files(tmp_path, tree)
    files = sorted(tree)
    found = assess_stacks.detect(
        tmp_path, [f for f in files if not f.startswith(".env")]
    )
    apps = [{**found["apps"][0], "native": {"fits": True, "reason": None}}]

    opened: List[str] = []
    real_open = builtins.open
    real_read_bytes = Path.read_bytes
    real_read_text = Path.read_text
    real_path_open = Path.open

    def spy_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    def spy_read_bytes(self: Path) -> bytes:
        opened.append(str(self))
        return real_read_bytes(self)

    def spy_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        opened.append(str(self))
        return real_read_text(self, *args, **kwargs)

    def spy_path_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        opened.append(str(self))
        return real_path_open(self, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(Path, "read_bytes", spy_read_bytes)
    monkeypatch.setattr(Path, "read_text", spy_read_text)
    monkeypatch.setattr(Path, "open", spy_path_open)
    result = assess_setups.find_setups(tmp_path, files, apps, found["dependencies"])
    monkeypatch.undo()

    assert opened, "the spy saw no read at all"
    assert not [p for p in opened if os.path.basename(p).startswith(".env")]
    native = of_kind(result, "native")[0]
    assert native["settings"] == {"public_token": "unknown", "sdk": "javascript"}
    assert of_kind(result, "gitapp") == []
    assert secret not in json.dumps(result)


def test_a_config_whose_name_starts_with_env_is_never_read(tmp_path: Path) -> None:
    write_files(tmp_path, {".env-prod.yml": GITAPP, ".envrc.yml": GITAPP})
    for rel in (".env-prod.yml", ".envrc.yml"):
        assert assess_setups._read_checked(tmp_path, rel) == (None, "unsafe-path")
    found = assess_setups.find_setups(tmp_path, [".env-prod.yml", ".envrc.yml"], [], {})
    assert found["setups"] == []


# -- Native: Django, Android, iOS ---------------------------------------------


def test_transifex_python_with_django_is_a_supported_setup(tmp_path: Path) -> None:
    tree = {
        "requirements.txt": "Django==4.2\ntransifex-python==1.0\n",
        "manage.py": "x",
    }
    result = run(tmp_path, tree)
    assert of_kind(result, "native") == [
        {
            "kind": "native",
            "app": "root",
            "file": "requirements.txt",
            "location": "root",
            "line": None,
            "projects": [],
            "supported": True,
            "reason": None,
            "settings": {"sdk": "django"},
        }
    ]
    assert result["flags"] == []


@pytest.mark.parametrize(
    "path",
    [
        "settings.py",
        "mysite/settings.py",
        "mysite/settings_prod.py",
        "mysite/settings/base.py",
    ],
)
def test_the_django_app_in_installed_apps_is_a_supported_setup(
    tmp_path: Path, path: str
) -> None:
    settings = "INSTALLED_APPS = [\n    'django.contrib.admin',\n    'transifex.native.django',\n]\n"
    tree = {"requirements.txt": "django\n", "manage.py": "x", path: settings}
    setup = of_kind(run(tmp_path, tree), "native")[0]
    assert (setup["supported"], setup["reason"], setup["file"]) == (True, None, path)


def test_installed_apps_is_read_in_a_settings_file_only(tmp_path: Path) -> None:
    settings = "INSTALLED_APPS = ['transifex.native.django']\n"
    tree = {
        "requirements.txt": "django\n",
        "manage.py": "x",
        "mysite/config.py": settings,
        "mysite/notsettings.txt": settings,
        "mysite/other/base.py": settings,
        "mysite/settingsx.py": settings,
    }
    result = run(tmp_path, tree)
    assert [s["file"] for s in of_kind(result, "native")] == ["mysite/settingsx.py"]


def test_a_commented_out_native_django_app_is_not_a_setup(tmp_path: Path) -> None:
    settings = "INSTALLED_APPS = [\n    # 'transifex.native.django',\n]\n"
    tree = {"requirements.txt": "django\n", "settings.py": settings}
    assert run(tmp_path, tree)["setups"] == []


def test_settings_files_are_read_up_to_twenty_in_order(tmp_path: Path) -> None:
    signal = "INSTALLED_APPS = ['transifex.native.django']\n"
    tree = {"requirements.txt": "django\n"}
    for number in range(1, 21):
        tree[f"s/settings_{number:02d}.py"] = "x = 1\n"
    tree["s/settings_20.py"] = signal
    assert len(of_kind(run(tmp_path / "a", tree), "native")) == 1
    tree["s/settings_20.py"] = "x = 1\n"
    tree["s/settings_21.py"] = signal
    assert of_kind(run(tmp_path / "b", tree), "native") == []


def test_a_settings_file_over_the_limit_is_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = "INSTALLED_APPS = ['transifex.native.django']\n"
    tree = {"requirements.txt": "django\n", "settings.py": settings}
    monkeypatch.setattr(assess_files, "MAX_FILE_BYTES", len(settings))
    assert len(of_kind(run(tmp_path / "a", tree), "native")) == 1
    monkeypatch.setattr(assess_files, "MAX_FILE_BYTES", len(settings) - 1)
    assert of_kind(run(tmp_path / "b", tree), "native") == []


def test_transifex_python_without_django_is_unsupported(tmp_path: Path) -> None:
    result = run(tmp_path, {"requirements.txt": "transifex-python\nflask\n"})
    setup = of_kind(result, "native")[0]
    assert (setup["supported"], setup["reason"]) == (False, "python-without-django")
    assert result["flags"] == ["unsupported-existing-setup"]


def test_a_native_name_that_is_not_the_django_app_is_not_a_setup(
    tmp_path: Path,
) -> None:
    tree = {
        "requirements.txt": "django\n",
        "settings.py": "INSTALLED_APPS = ['transifex.native', 'transifex.other']\n",
        "settings.md": "INSTALLED_APPS = ['transifex.native.django']\n",
    }
    assert run(tmp_path, tree)["setups"] == []


def test_the_django_app_in_settings_without_django_is_unsupported(
    tmp_path: Path,
) -> None:
    tree = {
        "requirements.txt": "flask\n",
        "settings.py": "INSTALLED_APPS = ['transifex.native.django']\n",
    }
    setup = of_kind(run(tmp_path, tree), "native")[0]
    assert (setup["supported"], setup["reason"]) == (False, "python-without-django")


def test_django_and_javascript_signals_in_one_app_are_two_setups(
    tmp_path: Path,
) -> None:
    tree = {
        "requirements.txt": "django\ntransifex-python\n",
        "manage.py": "x",
        "package.json": pkg({"react": "18", "@transifex/react": "1"}),
        "src/a.js": "x",
    }
    result = run(tmp_path, tree)
    files = [s["file"] for s in of_kind(result, "native")]
    assert sorted(files) == ["package.json", "requirements.txt"]
    assert all(s["supported"] for s in of_kind(result, "native"))


def test_the_django_and_javascript_setups_name_their_own_sdk(tmp_path: Path) -> None:
    tree = {
        "requirements.txt": "django\ntransifex-python\n",
        "manage.py": "x",
        "package.json": pkg({"react": "18", "@transifex/react": "1"}),
        "src/a.js": "x",
    }
    native = {s["file"]: s for s in of_kind(run(tmp_path, tree), "native")}
    assert native["requirements.txt"]["settings"]["sdk"] == "django"
    assert native["package.json"]["settings"]["sdk"] == "javascript"


def test_the_sdk_names_are_the_ones_the_fit_check_uses(tmp_path: Path) -> None:
    django = run(tmp_path / "d", {"requirements.txt": "django\ntransifex-python\n"})
    js = run(
        tmp_path / "j",
        {"package.json": pkg({"react": "18", "@transifex/react": "1"}), "a.js": "x"},
    )
    fit_django = assess_fit.native_for_app(
        {"stacks": ["python", "django"], "mobile": False, "server_rendered": False},
        [],
        {},
    )
    fit_js = assess_fit.native_for_app(
        {"stacks": ["react", "javascript"], "mobile": False, "server_rendered": False},
        ["a.js"],
        {},
    )
    assert of_kind(django, "native")[0]["settings"]["sdk"] == fit_django["sdk"]
    assert of_kind(js, "native")[0]["settings"]["sdk"] == fit_js["sdk"]


def test_android_with_the_native_library_is_an_unsupported_setup(
    tmp_path: Path,
) -> None:
    gradle = (
        "plugins { id 'com.android.application' }\n"
        "dependencies { implementation 'com.transifex.txnative:txnative:1.0' }\n"
    )
    result = run(tmp_path, {"app/build.gradle": gradle, "build.gradle": "x"})
    assert of_kind(result, "native") == [
        {
            "kind": "native",
            "app": "app",
            "file": "app/build.gradle",
            "location": "app",
            "line": None,
            "projects": [],
            "supported": False,
            "reason": "android",
            "settings": {},
        }
    ]
    assert result["flags"] == ["unsupported-existing-setup"]


def test_android_kotlin_gradle_is_read_and_a_comment_is_not_a_setup(
    tmp_path: Path,
) -> None:
    kts = (
        'plugins { id("com.android.application") }\n'
        'dependencies { implementation("com.transifex.txnative:txnative:1") }\n'
    )
    found = run(tmp_path / "a", {"app/build.gradle.kts": kts})
    assert [s["reason"] for s in of_kind(found, "native")] == ["android"]
    commented = (
        "plugins { id 'com.android.application' }\n"
        "// implementation 'com.transifex.txnative:txnative:1.0'\n"
    )
    assert run(tmp_path / "b", {"app/build.gradle": commented})["setups"] == []


def test_another_transifex_android_package_is_not_a_native_setup(
    tmp_path: Path,
) -> None:
    gradle = (
        "plugins { id 'com.android.application' }\n"
        "dependencies { implementation 'com.transifex.other:lib:1.0' }\n"
    )
    assert run(tmp_path, {"app/build.gradle": gradle})["setups"] == []


@pytest.mark.parametrize(
    "entry",
    [
        'txnative = { module = "com.transifex.txnative:txnative", version = "1.0" }',
        'txnative = { group = "com.transifex.txnative", name = "txnative" }',
    ],
    ids=["module", "group"],
)
def test_the_android_library_in_the_root_version_catalog_is_a_setup_of_the_apps(
    tmp_path: Path, entry: str
) -> None:
    android = "plugins { id 'com.android.application' }\n"
    tree = {
        "settings.gradle": "include ':app', ':wear'\n",
        "build.gradle": "buildscript {}\n",
        "gradle/libs.versions.toml": f"[libraries]\n{entry}\n",
        "app/build.gradle": android + "dependencies { implementation libs.txnative }\n",
        "wear/build.gradle": android,
    }
    found = of_kind(run(tmp_path, tree), "native")
    assert [(s["app"], s["file"], s["reason"]) for s in found] == [
        ("app", "gradle/libs.versions.toml", "android"),
        ("wear", "gradle/libs.versions.toml", "android"),
    ]


def test_the_version_catalog_of_a_gradle_build_reaches_only_its_android_apps(
    tmp_path: Path,
) -> None:
    catalog = '[libraries]\ntx = "com.transifex.txnative:txnative:1.0"\n'
    tree = {
        "web/package.json": pkg({"react": "18"}),
        "web/src/main.jsx": "x",
        "mobile/settings.gradle": "include ':app'\n",
        "mobile/gradle/libs.versions.toml": catalog,
        "mobile/app/build.gradle": "plugins { id 'com.android.application' }\n",
        "other/gradle/libs.versions.toml": catalog,
        "other/app/build.gradle": "plugins { id 'com.android.application' }\n",
    }
    found = of_kind(run(tmp_path, tree), "native")
    assert sorted((s["app"], s["file"]) for s in found) == [
        ("app", "mobile/gradle/libs.versions.toml"),
        ("app-2", "other/gradle/libs.versions.toml"),
    ]


def test_a_version_catalog_with_no_android_app_under_it_goes_to_its_owner(
    tmp_path: Path,
) -> None:
    tree = {
        "package.json": pkg({"react-native": "0.74"}),
        "android/settings.gradle": "include ':app'\n",
        "android/gradle/libs.versions.toml": (
            '[libraries]\n# old = "x"\ntx = "com.transifex.txnative:txnative:1"\n'
        ),
        "android/app/build.gradle": "plugins { id 'com.android.application' }\n",
    }
    found = of_kind(run(tmp_path, tree), "native")
    assert [(s["app"], s["file"]) for s in found] == [
        ("root", "android/gradle/libs.versions.toml")
    ]


def test_a_version_catalog_elsewhere_or_commented_is_not_a_setup(
    tmp_path: Path,
) -> None:
    android = "plugins { id 'com.android.application' }\n"
    tree = {
        "app/build.gradle": android,
        "libs.versions.toml": 'tx = "com.transifex.txnative:txnative:1"\n',
        "gradle/libs.versions.toml": '# tx = "com.transifex.txnative:txnative:1"\n',
    }
    assert of_kind(run(tmp_path, tree), "native") == []


def test_the_android_library_in_another_file_name_is_not_read(tmp_path: Path) -> None:
    tree = {
        "app/build.gradle": "plugins { id 'com.android.application' }\n",
        "app/notes.txt": "com.transifex.txnative",
        "app/src/main/AndroidManifest.xml": "<manifest/>",
    }
    assert run(tmp_path, tree)["setups"] == []


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("Podfile", "pod 'TransifexNative'\n"),
        ("Podfile.lock", "PODS:\n  - TransifexNative (1.0)\n"),
        ("Package.swift", '.package(url: "x/transifex-swift", from: "1.0")\n'),
        ("Package.resolved", '{"identity": "transifex-swift"}\n'),
    ],
)
def test_ios_with_the_native_library_is_an_unsupported_setup(
    tmp_path: Path, name: str, content: str
) -> None:
    tree = {"ios/Podfile": "platform :ios\n"}
    tree["ios/" + name] = content
    result = run(tmp_path, tree)
    setup = of_kind(result, "native")[0]
    assert (setup["supported"], setup["reason"]) == (False, "ios")
    assert setup["file"] == "ios/" + name
    assert result["flags"] == ["unsupported-existing-setup"]


def test_a_commented_out_pod_is_not_a_setup(tmp_path: Path) -> None:
    tree = {"Podfile": "platform :ios\n# pod 'TransifexNative'\n"}
    assert run(tmp_path, tree)["setups"] == []


def test_the_ios_library_in_another_file_is_not_read(tmp_path: Path) -> None:
    tree = {
        "Podfile": "platform :ios\n",
        "README.md": "TransifexNative transifex-swift",
    }
    assert run(tmp_path, tree)["setups"] == []


# -- both configs, other platforms, nothing -------------------------------------


def test_a_tx_config_and_a_gitapp_config_set_the_double_sync_flag(
    tmp_path: Path,
) -> None:
    tree = {"package.json": "{}", ".tx/config": TX_NEW, "transifex.yml": GITAPP}
    result = run(tmp_path, tree)
    assert result["flags"] == ["both-tx-config-and-gitapp"]
    assert [s["kind"] for s in result["setups"]] == ["file-based", "gitapp"]


def test_one_config_alone_sets_no_double_sync_flag(tmp_path: Path) -> None:
    assert run(tmp_path / "a", {".tx/config": TX_NEW})["flags"] == []
    assert run(tmp_path / "b", {"transifex.yml": GITAPP})["flags"] == []


def test_the_double_sync_flag_comes_before_the_unsupported_flag(tmp_path: Path) -> None:
    tree = {
        "package.json": pkg({"react-native": "1", "@transifex/native": "1"}),
        ".tx/config": TX_NEW,
        "transifex.yml": GITAPP,
        "crowdin.yml": "project_id: 1\n",
    }
    assert run(tmp_path, tree)["flags"] == [
        "both-tx-config-and-gitapp",
        "unsupported-existing-setup",
        "other-platform-config",
    ]


@pytest.mark.parametrize(
    ("name", "platform"),
    [
        ("crowdin.yml", "crowdin"),
        ("crowdin.yaml", "crowdin"),
        (".phrase.yml", "phrase"),
        ("apps/web/crowdin.yml", "crowdin"),
    ],
)
def test_another_platforms_config_is_listed_and_flagged(
    tmp_path: Path, name: str, platform: str
) -> None:
    result = run(tmp_path, {"package.json": "{}", name: "project_id: 1\n"})
    assert result["other_platforms"] == [
        {
            "platform": platform,
            "file": name,
            "location": assess_setups._location(name),
        }
    ]
    assert result["flags"] == ["other-platform-config"]
    assert result["setups"] == []


def test_other_platform_names_must_match_whole(tmp_path: Path) -> None:
    tree = {
        "package.json": "{}",
        "crowdin.json": "{}",
        "my-crowdin.yml": "a: 1\n",
        "phrase.yml": "a: 1\n",
        ".phrase.yaml": "a: 1\n",
        "CROWDIN.YML": "a: 1\n",
    }
    result = run(tmp_path, tree)
    assert result["other_platforms"] == []
    assert result["flags"] == []


def test_several_other_platform_files_are_listed_by_path(tmp_path: Path) -> None:
    tree = {
        "b/crowdin.yml": "a: 1\n",
        "a/.phrase.yml": "a: 1\n",
        "crowdin.yaml": "a: 1\n",
    }
    result = run(tmp_path, tree)
    assert [p["file"] for p in result["other_platforms"]] == [
        "a/.phrase.yml",
        "b/crowdin.yml",
        "crowdin.yaml",
    ]
    assert result["flags"] == ["other-platform-config"]


def test_a_repo_with_no_setup_gives_empty_results(tmp_path: Path) -> None:
    result = run(tmp_path, {"package.json": pkg({"react": "18"}), "src/a.js": "x"})
    assert result == {
        "setups": [],
        "other_platforms": [],
        "flags": [],
        "pr_branch_names": [],
    }


def test_setups_are_listed_by_kind_then_by_file(tmp_path: Path) -> None:
    tree = {
        "package.json": pkg({"react": "18", "@transifex/native": "1"}),
        "z/transifex.yml": GITAPP,
        "a/transifex.yml": GITAPP,
        "z/.tx/config": TX_NEW,
        "a/.tx/config": TX_NEW,
    }
    result = run(tmp_path, tree)
    assert [(s["kind"], s["file"]) for s in result["setups"]] == [
        ("file-based", "a/.tx/config"),
        ("file-based", "z/.tx/config"),
        ("gitapp", "a/transifex.yml"),
        ("gitapp", "z/transifex.yml"),
        ("native", "package.json"),
    ]


def test_files_given_out_of_order_and_twice_give_the_same_result(
    tmp_path: Path,
) -> None:
    tree = {
        "package.json": pkg({"react": "18", "@transifex/native": "1"}),
        "z/transifex.yml": GITAPP,
        "a/transifex.yml": GITAPP,
        "z/.tx/config": TX_NEW,
        "a/.tx/config": TX_NEW,
        "crowdin.yml": "a: 1\n",
    }
    ordered = run(tmp_path, tree)
    write_files(tmp_path, tree)
    found = assess_stacks.detect(tmp_path, sorted(tree))
    apps = [
        {**item, "native": {"fits": True, "reason": None}} for item in found["apps"]
    ]
    shuffled = sorted(tree, reverse=True) + sorted(tree)
    again = assess_setups.find_setups(tmp_path, shuffled, apps, found["dependencies"])
    assert again == ordered


def test_the_result_is_plain_json(tmp_path: Path) -> None:
    tree = {
        "package.json": pkg({"react": "18", "@transifex/native": "1"}),
        ".tx/config": TX_NEW,
        "transifex.yml": GITAPP,
        "crowdin.yml": "a: 1\n",
    }
    result = run(tmp_path, tree)
    assert json.loads(json.dumps(result)) == result


# -- declared sources ---------------------------------------------------------


def declared(root: Path, tree: Dict[str, str]) -> Dict[str, Any]:
    """Write `tree`, find its setups and read what they declare."""
    write_files(root, tree)
    files = sorted(tree)
    setups = assess_setups.find_setups(root, files, [], {})["setups"]
    result: Dict[str, Any] = assess_setups.declared_sources(root, setups)
    return result


def sections(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = [
        c for c in result["configs"] if c["kind"] == "file-based"
    ]
    return found


def filters(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = [
        c for c in result["configs"] if c["kind"] == "gitapp"
    ]
    return found


def test_declared_sources_gives_section_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    web = (
        "[main]\n"
        "host = https://www.transifex.com\n"
        "\n"
        "[o:acme:p:site:r:strings]\n"
        "file_filter = locales/<lang>/app.json\n"
        "source_file = locales/en/app.json\n"
        "type = KEYVALUEJSON\n"
        "source_lang = en\n"
        "lang_map = pt_BR: pt-br, de_DE: de\n"
        "trans.fr = locales/fr-FR/app.json\n"
        "\n"
        "[legacy.bare]\n"
        "file_filter = other/<lang>.po\n"
    )
    tree = {
        ".tx/config": TX_NEW,
        "apps/web/.tx/config": web,
        "apps/unnamed/.tx/config": TX_NEW,
        "stray.yml": GITAPP,
    }
    write_files(tmp_path, tree)
    all_setups = assess_setups.find_setups(tmp_path, sorted(tree), [], {})["setups"]
    named = [s for s in all_setups if s["file"] != "apps/unnamed/.tx/config"]
    named = [s for s in named if s["kind"] == "file-based"]
    assert [s["file"] for s in named] == [".tx/config", "apps/web/.tx/config"]

    opened: List[str] = []
    real_read = textfile.read_text

    def spy_read(path: Any, *args: Any, **kwargs: Any) -> Any:
        opened.append(str(path).replace("\\", "/"))
        return real_read(path, *args, **kwargs)

    def no_scan(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the repo was scanned")

    monkeypatch.setattr(textfile, "read_text", spy_read)
    monkeypatch.setattr(os, "walk", no_scan)
    monkeypatch.setattr(os, "scandir", no_scan)
    monkeypatch.setattr(os, "listdir", no_scan)
    monkeypatch.setattr(assess_files, "list_files", no_scan)
    result = assess_setups.declared_sources(tmp_path, named)
    monkeypatch.undo()

    assert opened
    assert {os.path.relpath(p, tmp_path).replace("\\", "/") for p in opened} == {
        ".tx/config",
        "apps/web/.tx/config",
    }
    assert result == {
        "configs": [
            {
                "kind": "file-based",
                "file": ".tx/config",
                "base": "",
                "section": "o:eval-org:p:web-app:r:en-json",
                "line": 4,
                "project": {"organization": "eval-org", "project": "web-app"},
                "file_filter": "locales/<lang>.json",
                "source_file": "locales/en.json",
                "type": "KEYVALUEJSON",
                "source_lang": None,
                "lang_map": {},
                "overrides": {},
                "config_error": None,
            },
            {
                "kind": "file-based",
                "file": "apps/web/.tx/config",
                "base": "apps/web",
                "section": "o:acme:p:site:r:strings",
                "line": 4,
                "project": {"organization": "acme", "project": "site"},
                "file_filter": "locales/<lang>/app.json",
                "source_file": "locales/en/app.json",
                "type": "KEYVALUEJSON",
                "source_lang": "en",
                "lang_map": {"pt_BR": "pt-br", "de_DE": "de"},
                "overrides": {"fr": "locales/fr-FR/app.json"},
                "config_error": None,
            },
            {
                "kind": "file-based",
                "file": "apps/web/.tx/config",
                "base": "apps/web",
                "section": "legacy.bare",
                "line": 12,
                "project": {"organization": None, "project": "legacy"},
                "file_filter": "other/<lang>.po",
                "source_file": None,
                "type": None,
                "source_lang": None,
                "lang_map": {},
                "overrides": {},
                "config_error": None,
            },
        ]
    }


def test_declared_sources_ignores_native_setups_and_unnamed_files(
    tmp_path: Path,
) -> None:
    tree = {"package.json": pkg({"react": "18", "@transifex/native": "1"})}
    result = run(tmp_path, tree)
    assert of_kind(result, "native")
    assert assess_setups.declared_sources(tmp_path, result["setups"]) == {"configs": []}


def test_option_names_keep_their_case(tmp_path: Path) -> None:
    config = (
        "[o:a:p:b:r:c]\n"
        "file_filter = x/<lang>.json\n"
        "File_Filter = ignored\n"
        "trans.pt_BR = x/brazil.json\n"
        "trans.PT_br = x/other.json\n"
    )
    found = sections(declared(tmp_path, {".tx/config": config}))
    assert found[0]["overrides"] == {
        "pt_BR": "x/brazil.json",
        "PT_br": "x/other.json",
    }
    assert found[0]["file_filter"] == "x/<lang>.json"


def test_colon_delimiter_is_accepted(tmp_path: Path) -> None:
    config = (
        "[o:a:p:b:r:c]\n"
        "file_filter: x/<lang>.json\n"
        "source_lang : en\n"
        "lang_map = pt_PT: pt-pt\n"
        "type=KEYVALUEJSON\n"
    )
    found = sections(declared(tmp_path, {".tx/config": config}))
    assert found[0]["file_filter"] == "x/<lang>.json"
    assert found[0]["source_lang"] == "en"
    assert found[0]["type"] == "KEYVALUEJSON"
    assert found[0]["lang_map"] == {"pt_PT": "pt-pt"}
    assert found[0]["config_error"] is None


@pytest.mark.parametrize(
    "value",
    [
        "l/<lang>.json ; note",
        "l/<lang>.json;note",
        "l/<lang>.json # note",
        "l/<lang>.json#note",
        '"l/<lang>.json"',
        "'l/<lang>.json'",
        '"l/<lang>.json" ; note',
    ],
)
def test_an_inline_comment_ends_a_value_and_one_pair_of_quotes_is_removed(
    tmp_path: Path, value: str
) -> None:
    config = f"[o:a:p:b:r:c]\nfile_filter = {value}\nsource_file = {value}\n"
    found = sections(declared(tmp_path, {".tx/config": config}))
    assert found[0]["file_filter"] == "l/<lang>.json"
    assert found[0]["source_file"] == "l/<lang>.json"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("\"l/en.json'", "\"l/en.json'"),
        ('"l/en.json', '"l/en.json'),
        ("'a'b'", "'a'b'"),
        ('""', ""),
        ('"a#b"', '"a'),
    ],
    ids=["mismatched", "one-quote", "three-quotes", "empty", "comment-first"],
)
def test_quotes_are_removed_only_as_one_matching_pair(
    tmp_path: Path, value: str, expected: str
) -> None:
    config = f"[o:a:p:b:r:c]\nsource_file = {value}\n"
    found = sections(declared(tmp_path, {".tx/config": config}))
    assert found[0]["source_file"] == expected


def test_comments_and_quotes_are_cleaned_in_every_option(tmp_path: Path) -> None:
    config = (
        "[main]\n"
        "host = https://www.transifex.com\n"
        'lang_map = "pt_BR: pt-br"\n'
        "\n"
        "[o:a:p:b:r:c]\n"
        "file_filter = x/<lang>.json\n"
        "lang_map = de: de-x # was: de: de, fr: fr\n"
        "source_lang = 'en' ; the source\n"
        "type = KEYVALUEJSON;\n"
        'trans.fr = "x/fr-FR.json"\n'
        'trans.it = ""\n'
    )
    tree = {".tx/config": config}
    write_files(tmp_path, tree)
    found = assess_setups.find_setups(tmp_path, [".tx/config"], [], {})
    assert found["setups"][0]["settings"] == {}
    (section,) = sections(assess_setups.declared_sources(tmp_path, found["setups"]))
    assert section["lang_map"] == {"pt_BR": "pt-br", "de": "de-x"}
    assert section["source_lang"] == "en"
    assert section["type"] == "KEYVALUEJSON"
    assert section["overrides"] == {"fr": "x/fr-FR.json"}
    assert section["config_error"] is None


def test_lang_map_section_overrides_main(tmp_path: Path) -> None:
    config = (
        "[main]\n"
        "lang_map = pt_BR: pt-br, de: de-main\n"
        "\n"
        "[o:a:p:b:r:one]\n"
        "lang_map = pt_BR: pt_BR\n"
        "\n"
        "[o:a:p:b:r:two]\n"
        "file_filter = x\n"
    )
    first, second = sections(declared(tmp_path, {".tx/config": config}))
    assert first["lang_map"] == {"pt_BR": "pt_BR", "de": "de-main"}
    assert second["lang_map"] == {"pt_BR": "pt-br", "de": "de-main"}


@pytest.mark.parametrize(
    "entry",
    ["pt_BR pt-br", "pt_BR:", ":pt-br", "pt_BR: pt-br,"],
    ids=["no-colon", "no-local", "no-remote", "empty-entry"],
)
def test_lang_map_malformed_entry_drops_only_that_lang_map(
    tmp_path: Path, entry: str
) -> None:
    config = (
        "[o:a:p:b:r:bad]\n"
        "file_filter = x/<lang>.json\n"
        f"lang_map = {entry}\n"
        "\n"
        "[o:a:p:b:r:good]\n"
        "file_filter = y/<lang>.json\n"
        "lang_map = de: de-x\n"
    )
    tree = {".tx/config": config}
    write_files(tmp_path, tree)
    found = assess_setups.find_setups(tmp_path, [".tx/config"], [], {})
    setup = found["setups"][0]
    assert setup["settings"] == {"config_error": "parse-error"}
    assert setup["projects"] == [{"organization": "a", "project": "b"}]
    bad, good = sections(assess_setups.declared_sources(tmp_path, found["setups"]))
    assert bad["lang_map"] == {}
    assert bad["config_error"] == "parse-error"
    assert bad["file_filter"] == "x/<lang>.json"
    assert good["lang_map"] == {"de": "de-x"}
    assert good["config_error"] is None
    assert good["file_filter"] == "y/<lang>.json"


def test_a_malformed_whole_config_declares_nothing(tmp_path: Path) -> None:
    config = "junk before any section\n[o:a:p:b:r:c]\nfile_filter = a\n"
    assert declared(tmp_path, {".tx/config": config}) == {"configs": []}


def test_trans_overrides_are_local_codes(tmp_path: Path) -> None:
    config = (
        "[o:a:p:b:r:c]\n"
        "file_filter = x/<lang>.json\n"
        "lang_map = pt_BR: pt-br\n"
        "trans.pt-br = x/portugues.json\n"
        "trans.empty =\n"
    )
    found = sections(declared(tmp_path, {".tx/config": config}))
    assert found[0]["overrides"] == {"pt-br": "x/portugues.json"}
    assert found[0]["lang_map"] == {"pt_BR": "pt-br"}


GITAPP_FULL = (
    "git:\n"
    "  filters:\n"
    "    - filter_type: file\n"
    "      file_format: KEYVALUEJSON\n"
    "      source_language: en\n"
    "      source_file: src/en.json\n"
    "      translation_files_expression: src/<lang>.json\n"
    "    - filter_type: dir\n"
    "      file_format: PO\n"
    "      source_file_dir: po/en\n"
    "      source_file_extension: po\n"
    "      translation_files_expression: po/<lang>\n"
    "  settings:\n"
    "    language_mapping:\n"
    "      pt_BR: pt-br\n"
    "      de: de_DE\n"
)


def test_gitapp_file_filter_fields(tmp_path: Path) -> None:
    result = declared(tmp_path, {"sync/transifex.yml": GITAPP_FULL})
    assert filters(result) == [
        {
            "kind": "gitapp",
            "file": "sync/transifex.yml",
            "index": 0,
            "filter_type": "file",
            "file_format": "KEYVALUEJSON",
            "source_language": "en",
            "source_file": "src/en.json",
            "translation_files_expression": "src/<lang>.json",
            "source_file_dir": None,
            "source_file_extension": None,
            "source_files_expression": None,
            "lang_map": {"pt_BR": "pt-br", "de": "de_DE"},
        },
        {
            "kind": "gitapp",
            "file": "sync/transifex.yml",
            "index": 1,
            "filter_type": "dir",
            "file_format": "PO",
            "source_language": None,
            "source_file": None,
            "translation_files_expression": "po/<lang>",
            "source_file_dir": "po/en",
            "source_file_extension": "po",
            "source_files_expression": None,
            "lang_map": {"pt_BR": "pt-br", "de": "de_DE"},
        },
    ]


def test_gitapp_language_mapping_read(tmp_path: Path) -> None:
    at_root = GITAPP_FULL.replace("git:\n", "").replace("\n  ", "\n")
    at_root = at_root.lstrip()
    only_mapping = {"a.yml": at_root}
    found = filters(declared(tmp_path / "root", only_mapping))
    assert [f["lang_map"] for f in found] == [{"pt_BR": "pt-br", "de": "de_DE"}] * 2
    # `git:` replaces the whole config: settings beside it are not read.
    beside = GITAPP_FULL + "settings:\n  language_mapping:\n    fr: fr-root\n"
    found = filters(declared(tmp_path / "beside", {"b.yml": beside}))
    assert [f["lang_map"] for f in found] == [{"pt_BR": "pt-br", "de": "de_DE"}] * 2
    # no mapping, or a mapping that is not a map, is an empty dict.
    plain = filters(declared(tmp_path / "plain", {"c.yml": GITAPP}))
    assert [f["lang_map"] for f in plain] == [{}]
    text = GITAPP + "  settings:\n    language_mapping: nope\n"
    flat = filters(declared(tmp_path / "flat", {"d.yml": text}))
    assert [f["lang_map"] for f in flat] == [{}]


def test_gitapp_unreadable_config_gives_no_groups(tmp_path: Path) -> None:
    # A tab is a syntax error for the reader: the lines still make it a setup.
    text = "\tx: 1\n" + GITAPP_FULL
    tree = {"a.yml": text}
    write_files(tmp_path, tree)
    found = assess_setups.find_setups(tmp_path, ["a.yml"], [], {})
    assert [s["kind"] for s in found["setups"]] == ["gitapp"]
    assert assess_setups.declared_sources(tmp_path, found["setups"]) == {"configs": []}


def test_one_parser_builds_projects_and_sections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: List[configparser.RawConfigParser] = []
    delimiters: List[Any] = []
    real = configparser.RawConfigParser

    class Counting(real):  # type: ignore[valid-type, misc]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            delimiters.append(kwargs.get("delimiters"))
            built.append(self)

    monkeypatch.setattr(configparser, "RawConfigParser", Counting)
    write_files(tmp_path, {".tx/config": TX_NEW})
    found = assess_setups.find_setups(tmp_path, [".tx/config"], [], {})
    after_projects = list(built)
    assert len(after_projects) == 1
    assess_setups.declared_sources(tmp_path, found["setups"])
    monkeypatch.undo()
    assert len(built) == 2
    first, second = built
    assert first.optionxform is str and second.optionxform is str
    assert delimiters == [("=", ":"), ("=", ":")]

    source = Path(assess_setups.__file__).read_text(encoding="utf-8")
    sites = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "RawConfigParser"
    ]
    assert len(sites) == 1


def test_assess_setups_does_not_import_assess_locales() -> None:
    source = Path(assess_setups.__file__).read_text(encoding="utf-8")
    imported: Set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
            imported.update(alias.name for alias in node.names)
    assert not {name for name in imported if name.split(".")[0] == "assess_locales"}
    assert "assess_locales" not in imported


# -- lang_map entries: exactly `remote:local` ---------------------------------


@pytest.mark.parametrize(
    "entry",
    ["pt_BR: pt:br", "pt_BR:pt:br", "pt_BR:", ":pt", " : ", "pt_BR: pt, fr_CA"],
    ids=[
        "extra-colon",
        "extra-colon-tight",
        "empty-local",
        "empty-remote",
        "both-empty",
        "later-no-colon",
    ],
)
def test_a_lang_map_entry_must_split_into_exactly_two_parts(
    tmp_path: Path, entry: str
) -> None:
    config = (
        "[o:a:p:b:r:bad]\n"
        "file_filter = x/<lang>.json\n"
        f"lang_map = {entry}\n"
        "\n"
        "[o:a:p:b:r:good]\n"
        "file_filter = y/<lang>.json\n"
        "lang_map = de: de-x\n"
    )
    write_files(tmp_path, {".tx/config": config})
    found = assess_setups.find_setups(tmp_path, [".tx/config"], [], {})
    setup = found["setups"][0]
    assert setup["settings"] == {"config_error": "parse-error"}
    assert setup["projects"] == [{"organization": "a", "project": "b"}]
    bad, good = sections(assess_setups.declared_sources(tmp_path, found["setups"]))
    assert bad["lang_map"] == {}
    assert bad["config_error"] == "parse-error"
    assert good["lang_map"] == {"de": "de-x"}
    assert good["config_error"] is None


def test_a_lang_map_with_several_valid_entries_splits_each(tmp_path: Path) -> None:
    config = "[o:a:p:b:r:c]\nlang_map = pt_BR: pt-br, fr_CA: fr\n"
    found = sections(declared(tmp_path, {".tx/config": config}))
    assert found[0]["lang_map"] == {"pt_BR": "pt-br", "fr_CA": "fr"}
    assert found[0]["config_error"] is None


def test_a_malformed_main_lang_map_reaches_every_section_that_inherits_it(
    tmp_path: Path,
) -> None:
    config = (
        "[main]\n"
        "lang_map = pt_BR: pt:br\n"
        "\n"
        "[o:a:p:b:r:one]\n"
        "file_filter = x\n"
        "\n"
        "[o:a:p:b:r:two]\n"
        "lang_map = de: de-x\n"
    )
    write_files(tmp_path, {".tx/config": config})
    found = assess_setups.find_setups(tmp_path, [".tx/config"], [], {})
    assert found["setups"][0]["settings"] == {"config_error": "parse-error"}
    assert found["setups"][0]["projects"] == [{"organization": "a", "project": "b"}]
    one, two = sections(assess_setups.declared_sources(tmp_path, found["setups"]))
    for section in (one, two):
        assert section["lang_map"] == {}
        assert section["config_error"] == "parse-error"
    assert one["file_filter"] == "x"


def test_a_bad_section_lang_map_does_not_merge_the_main_pairs(
    tmp_path: Path,
) -> None:
    config = (
        "[main]\n"
        "lang_map = pt_BR: pt-br\n"
        "\n"
        "[o:a:p:b:r:bad]\n"
        "lang_map = de: de:x\n"
        "\n"
        "[o:a:p:b:r:plain]\n"
        "file_filter = x\n"
    )
    bad, plain = sections(declared(tmp_path, {".tx/config": config}))
    assert bad["lang_map"] == {}
    assert bad["config_error"] == "parse-error"
    assert plain["lang_map"] == {"pt_BR": "pt-br"}
    assert plain["config_error"] is None


@pytest.mark.parametrize(
    "option",
    ["", "lang_map =\n", "lang_map =   \n"],
    ids=["missing", "empty", "blank"],
)
def test_a_missing_or_blank_lang_map_is_an_empty_map_with_no_error(
    tmp_path: Path, option: str
) -> None:
    host = "host = https://www.transifex.com\n"
    config = "[main]\n" + host + option + "\n[o:a:p:b:r:c]\n" + option
    write_files(tmp_path, {".tx/config": config})
    found = assess_setups.find_setups(tmp_path, [".tx/config"], [], {})
    assert found["setups"][0]["settings"] == {}
    (section,) = sections(assess_setups.declared_sources(tmp_path, found["setups"]))
    assert section["lang_map"] == {}
    assert section["config_error"] is None


# -- GitApp: `git:` replaces the whole config ---------------------------------

ROOT_FILTERS = (
    "filters:\n"
    "  - filter_type: file\n"
    "    source_file: root/en.json\n"
    "    translation_files_expression: root/<lang>.json\n"
)
GIT_FILTERS = (
    "git:\n"
    "  filters:\n"
    "    - filter_type: file\n"
    "      source_file: git/en.json\n"
    "      translation_files_expression: git/<lang>.json\n"
)


@pytest.mark.parametrize(
    "git_value",
    ["git:\n", "git: text\n", "git:\n  branch: main\n"],
    ids=["empty", "scalar", "map-without-filters"],
)
def test_root_filters_next_to_a_git_key_give_no_declared_filters(
    tmp_path: Path, git_value: str
) -> None:
    for name, text in (
        ("a", ROOT_FILTERS + git_value),
        ("b", git_value + ROOT_FILTERS),
    ):
        root = tmp_path / name
        write_files(root, {"t.yml": text})
        found = assess_setups.find_setups(root, ["t.yml"], [], {})
        # still a GitApp setup
        assert [s["kind"] for s in found["setups"]] == ["gitapp"]
        assert found["setups"][0]["settings"] == {}
        assert assess_setups.declared_sources(root, found["setups"]) == {"configs": []}


@pytest.mark.parametrize("root_first", [True, False], ids=["root-first", "git-first"])
def test_a_git_key_with_its_own_filters_gives_only_those(
    tmp_path: Path, root_first: bool
) -> None:
    text = ROOT_FILTERS + GIT_FILTERS if root_first else GIT_FILTERS + ROOT_FILTERS
    found = filters(declared(tmp_path, {"t.yml": text}))
    assert [f["source_file"] for f in found] == ["git/en.json"]
    assert [f["index"] for f in found] == [0]


def test_root_filters_without_a_git_key_are_declared(tmp_path: Path) -> None:
    found = filters(declared(tmp_path, {"t.yml": ROOT_FILTERS}))
    assert [f["source_file"] for f in found] == ["root/en.json"]


def test_a_git_key_with_incomplete_filters_gives_no_root_filters(
    tmp_path: Path,
) -> None:
    text = ROOT_FILTERS + "git:\n  filters:\n    - plain\n"
    assert filters(declared(tmp_path, {"t.yml": text})) == []


# -- declared sources: further edges ------------------------------------------


def test_a_gitapp_field_that_is_not_text_gives_none(tmp_path: Path) -> None:
    text = (
        "git:\n"
        "  filters:\n"
        "    - filter_type: file\n"
        "      file_format:\n"
        "        - KEYVALUEJSON\n"
        "      source_file:\n"
        "        nested: x\n"
        "      translation_files_expression: src/<lang>.json\n"
    )
    (found,) = filters(declared(tmp_path, {"t.yml": text}))
    assert found["file_format"] is None
    assert found["source_file"] is None
    assert found["translation_files_expression"] == "src/<lang>.json"


def test_a_language_mapping_entry_that_is_not_text_is_dropped(tmp_path: Path) -> None:
    text = GIT_FILTERS + (
        "  settings:\n"
        "    language_mapping:\n"
        "      pt_BR:\n"
        "        - x\n"
        "      fr:\n"
        "        nested: y\n"
        "      de: de_DE\n"
    )
    (found,) = filters(declared(tmp_path, {"t.yml": text}))
    assert found["lang_map"] == {"de": "de_DE"}


def test_a_dynamic_filter_gives_the_same_fields_with_none_for_missing_ones(
    tmp_path: Path,
) -> None:
    text = (
        "git:\n"
        "  filters:\n"
        "    - filter_type: dynamic\n"
        "      file_format: PO\n"
        "      translation_files_expression: po/<lang>/messages.po\n"
    )
    (found,) = filters(declared(tmp_path, {"t.yml": text}))
    assert found == {
        "kind": "gitapp",
        "file": "t.yml",
        "index": 0,
        "filter_type": "dynamic",
        "file_format": "PO",
        "source_language": None,
        "source_file": None,
        "translation_files_expression": "po/<lang>/messages.po",
        "source_file_dir": None,
        "source_file_extension": None,
        "source_files_expression": None,
        "lang_map": {},
    }


def test_a_trans_key_with_no_code_or_no_value_is_skipped(tmp_path: Path) -> None:
    config = (
        "[o:a:p:b:r:c]\ntrans. = x/nameless.json\ntrans.x =\ntrans.fr = x/fr.json\n"
    )
    (found,) = sections(declared(tmp_path, {".tx/config": config}))
    assert found["overrides"] == {"fr": "x/fr.json"}


def test_a_config_over_the_limit_declares_no_sections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_files(tmp_path, {".tx/config": TX_NEW})
    found = assess_setups.find_setups(tmp_path, [".tx/config"], [], {})
    assert sections(assess_setups.declared_sources(tmp_path, found["setups"]))
    monkeypatch.setattr(assess_files, "MAX_FILE_BYTES", len(TX_NEW) - 1)
    assert assess_setups.declared_sources(tmp_path, found["setups"]) == {"configs": []}


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symlinks on this platform")
def test_a_config_that_is_a_link_out_of_the_repo_declares_no_sections(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside"
    write_files(outside, {"config": TX_NEW})
    repo = tmp_path / "repo"
    (repo / ".tx").mkdir(parents=True)
    try:
        os.symlink(outside / "config", repo / ".tx" / "config")
    except OSError:
        pytest.skip("symlinks are not allowed here")
    found = assess_setups.find_setups(repo, [".tx/config"], [], {})
    assert len(found["setups"]) == 1
    assert assess_setups.declared_sources(repo, found["setups"]) == {"configs": []}


def test_a_repeated_section_header_gives_the_first_header_line(
    tmp_path: Path,
) -> None:
    config = (
        "[main]\n"
        "\n"
        "[o:a:p:b:r:c]\n"
        "file_filter = first\n"
        "\n"
        "[o:a:p:b:r:c]\n"
        "source_lang = en\n"
    )
    found = sections(declared(tmp_path, {".tx/config": config}))
    assert [(s["section"], s["line"]) for s in found] == [("o:a:p:b:r:c", 3)]


# -- the line of a GitApp setup -----------------------------------------------

_FULL_FILTERS = (
    "  - filter_type: file\n    translation_files_expression: src/<lang>.json\n"
)
_ROOT_FILTERS = "filters:\n" + _FULL_FILTERS
_GIT_FILTERS = "git:\n  filters:\n" + "".join(
    "  " + row for row in _FULL_FILTERS.splitlines(True)
)


def _gitapp_line(tmp_path: Path, text: str) -> Any:
    write_files(tmp_path, {"sync.yml": text})
    found = assess_setups.find_setups(tmp_path, ["sync.yml"], [], {})
    setups = [s for s in found["setups"] if s["kind"] == "gitapp"]
    assert len(setups) == 1
    return setups[0]["line"]


def test_the_line_is_the_one_under_git_when_root_filters_come_before_it(
    tmp_path: Path,
) -> None:
    assert _gitapp_line(tmp_path, _ROOT_FILTERS + _GIT_FILTERS) == 5


def test_the_line_is_the_one_under_git_when_git_comes_before_root_filters(
    tmp_path: Path,
) -> None:
    assert _gitapp_line(tmp_path, _GIT_FILTERS + _ROOT_FILTERS) == 2


@pytest.mark.parametrize(
    "git",
    [
        "git:\n",
        "git: yes\n",
        "git:\n  branch: main\n",
        "git:\n  filters: []\n",
        "git:\n  filters:\n    - filter_type: file\n",
    ],
    ids=["empty", "scalar", "no-filters", "empty-filters", "incomplete-filters"],
)
@pytest.mark.parametrize("root_first", [True, False])
def test_an_incomplete_git_key_keeps_the_root_filters_line(
    tmp_path: Path, git: str, root_first: bool
) -> None:
    if root_first:
        assert _gitapp_line(tmp_path, _ROOT_FILTERS + git) == 1
    else:
        assert _gitapp_line(tmp_path, git + _ROOT_FILTERS) == git.count("\n") + 1


def test_without_a_git_key_the_line_is_the_root_filters_line(tmp_path: Path) -> None:
    assert _gitapp_line(tmp_path, "name: x\n" + _ROOT_FILTERS) == 2


@pytest.mark.parametrize("root_first", [True, False], ids=["root-first", "git-first"])
def test_complete_root_and_git_lists_are_detected_with_the_git_line(
    tmp_path: Path, root_first: bool
) -> None:
    if root_first:
        assert _gitapp_line(tmp_path, _ROOT_FILTERS + _GIT_FILTERS) == 5
    else:
        assert _gitapp_line(tmp_path, _GIT_FILTERS + _ROOT_FILTERS) == 2
    assert (
        assess_setups.is_gitapp_config(reader_root(_ROOT_FILTERS + _GIT_FILTERS))
        is True
    )
    assert (
        assess_setups.is_gitapp_config(reader_root(_GIT_FILTERS + _ROOT_FILTERS))
        is True
    )


def test_an_incomplete_root_list_before_a_complete_git_list_is_detected(
    tmp_path: Path,
) -> None:
    text = "filters:\n  - plain\n" + _GIT_FILTERS
    assert _gitapp_line(tmp_path, text) == 4
    found = filters(declared(tmp_path / "d", {"t.yml": text}))
    assert [f["translation_files_expression"] for f in found] == ["src/<lang>.json"]


def test_a_complete_root_list_with_an_empty_git_key_is_detected_at_the_root(
    tmp_path: Path,
) -> None:
    for name, text in (
        ("a", _ROOT_FILTERS + "git:\n"),
        ("b", "git:\n" + _ROOT_FILTERS),
    ):
        root = tmp_path / name
        write_files(root, {"t.yml": text})
        found = assess_setups.find_setups(root, ["t.yml"], [], {})
        setups = [s for s in found["setups"] if s["kind"] == "gitapp"]
        assert [s["line"] for s in setups] == [1 if name == "a" else 2]
        assert setups[0]["settings"] == {}
        assert assess_setups.declared_sources(root, found["setups"]) == {"configs": []}


def test_a_file_read_by_its_lines_keeps_the_first_filters_line(
    tmp_path: Path,
) -> None:
    text = "\tx: 1\n" + _ROOT_FILTERS + _GIT_FILTERS
    assert _gitapp_line(tmp_path, text) == 2


# -- a repeated lang_map pair --------------------------------------------------


def test_a_repeated_lang_map_code_keeps_the_last_one_without_an_error(
    tmp_path: Path,
) -> None:
    config = (
        "[main]\n"
        "host = https://www.transifex.com\n"
        "lang_map = pt_BR: a, pt_BR: b\n"
        "\n"
        "[o:a:p:b:r:c]\n"
        "file_filter = x/<lang>.json\n"
        "\n"
        "[o:a:p:b:r:d]\n"
        "file_filter = y/<lang>.json\n"
        "lang_map = fr: f1, fr: f2\n"
    )
    write_files(tmp_path, {".tx/config": config})
    found = assess_setups.find_setups(tmp_path, [".tx/config"], [], {})
    assert found["setups"][0]["settings"] == {}
    first, second = sections(assess_setups.declared_sources(tmp_path, found["setups"]))
    assert first["lang_map"] == {"pt_BR": "b"}
    assert first["config_error"] is None
    assert second["lang_map"] == {"fr": "f2", "pt_BR": "b"}
    assert second["config_error"] is None


def test_a_code_in_main_and_in_a_section_follows_the_section_rule(
    tmp_path: Path,
) -> None:
    config = (
        "[main]\n"
        "lang_map = pt_BR: main, pt_BR: main2\n"
        "\n"
        "[o:a:p:b:r:c]\n"
        "file_filter = x/<lang>.json\n"
        "lang_map = pt_BR: section\n"
    )
    write_files(tmp_path, {".tx/config": config})
    found = assess_setups.find_setups(tmp_path, [".tx/config"], [], {})
    (section,) = sections(assess_setups.declared_sources(tmp_path, found["setups"]))
    assert section["lang_map"] == {"pt_BR": "section"}
    assert section["config_error"] is None


# -- example and test configs -------------------------------------------------


@pytest.mark.parametrize(
    "folder, location",
    [
        *[(name, "test") for name in assess_files.TEST_FOLDERS],
        *[(name, "example") for name in assess_setups.EXAMPLE_FOLDERS],
        ("docs", "docs"),
    ],
)
def test_a_config_in_a_test_example_or_docs_folder_is_a_setup_with_a_location(
    tmp_path: Path, folder: str, location: str
) -> None:
    tree = {
        f"{folder}/.tx/config": TX_NEW,
        f"src/{folder}/deep/transifex.yml": GITAPP,
        f"{folder}/crowdin.yml": "x: 1\n",
    }
    write_files(tmp_path, tree)
    found = assess_setups.find_setups(tmp_path, sorted(tree), [], {})
    assert [(s["file"], s["location"]) for s in found["setups"]] == [
        (f"{folder}/.tx/config", location),
        (f"src/{folder}/deep/transifex.yml", location),
    ]
    assert found["other_platforms"] == [
        {"platform": "crowdin", "file": f"{folder}/crowdin.yml", "location": location}
    ]


def test_a_setup_location_is_root_app_docs_example_or_test(tmp_path: Path) -> None:
    tree = {
        ".tx/config": TX_NEW,
        "apps/web/.tx/config": TX_NEW,
        "apps/docs/.tx/config": TX_NEW,
        "examples/demo/.tx/config": TX_NEW,
        "tests/fixtures/.tx/config": TX_NEW,
        "transifex.yml": GITAPP,
    }
    write_files(tmp_path, tree)
    found = assess_setups.find_setups(tmp_path, sorted(tree), [], {})
    assert {s["file"]: s["location"] for s in found["setups"]} == {
        ".tx/config": "root",
        "apps/web/.tx/config": "app",
        "apps/docs/.tx/config": "docs",
        "examples/demo/.tx/config": "example",
        "tests/fixtures/.tx/config": "test",
        "transifex.yml": "root",
    }


def test_declared_sources_skips_example_and_test_configs_but_not_docs(
    tmp_path: Path,
) -> None:
    tree = {
        "examples/exampleconf/.tx/config": TX_NEW,
        "tests/fixtures/.tx/config": TX_NEW,
        "docs/transifex.yml": GITAPP,
        ".tx/config": TX_NEW,
        "apps/web/.tx/config": TX_NEW,
    }
    write_files(tmp_path, tree)
    found = assess_setups.find_setups(tmp_path, sorted(tree), [], {})
    declared = assess_setups.declared_sources(tmp_path, found["setups"])
    assert [c["file"] for c in declared["configs"]] == [
        ".tx/config",
        "apps/web/.tx/config",
        "docs/transifex.yml",
    ]


def test_declared_sources_skips_an_example_config_it_is_given(tmp_path: Path) -> None:
    tree = {"examples/.tx/config": TX_NEW, "tests/transifex.yml": GITAPP}
    write_files(tmp_path, tree)
    setups = [
        {"kind": "file-based", "file": "examples/.tx/config"},
        {"kind": "gitapp", "file": "tests/transifex.yml"},
    ]
    assert assess_setups.declared_sources(tmp_path, setups) == {"configs": []}


def test_a_key_alone_on_its_line_before_an_indented_value_does_not_raise() -> None:
    text = "[main]\nhost = https://x\n[o:a:p:b:r:c]\nfile_filter\n  = locale/en.json\n"
    assess_setups._parse_tx_config(text)


def test_a_filters_search_stays_fast_on_a_long_run_of_blank_lines() -> None:
    started = time.monotonic()
    assert (
        assess_setups._GITAPP_FILTERS.search("a: &x 1\n" + "\n" * 40000 + "b") is None
    )
    assert time.monotonic() - started < 1
