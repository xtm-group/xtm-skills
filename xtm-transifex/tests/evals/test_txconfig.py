"""Tests for the eval fakes' `.tx/config` and `.transifexrc` reader."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

import pytest
from evals.fakes import txconfig

SECTION = """[o:eval-org:p:web-app:r:en-json]
file_filter = src/locales/<lang>.json
source_file = src/locales/en.json
source_lang = en
type = KEYVALUEJSON
"""
MAIN = "[main]\nhost = https://app.transifex.com\n\n"
HOST = "[https://app.transifex.com]\n"


def _repo(tmp_path: Path, text: str = MAIN + SECTION) -> Path:
    repo = tmp_path / "repo"
    (repo / ".tx").mkdir(parents=True)
    (repo / ".tx" / "config").write_text(text, encoding="utf-8")
    return repo


def test_load_reads_the_supported_keys(tmp_path: Path) -> None:
    extra = "minimum_perc = 50\nresource_name = Main strings\n"
    config = txconfig.load(_repo(tmp_path, MAIN + SECTION + extra))
    assert config.host == "https://app.transifex.com"
    (res,) = config.resources
    assert (res.organization, res.project, res.slug) == (
        "eval-org",
        "web-app",
        "en-json",
    )
    assert res.file_filter == "src/locales/<lang>.json"
    assert res.source_file == "src/locales/en.json"
    assert res.source_lang == "en"
    assert res.type == "KEYVALUEJSON"
    assert res.minimum_perc == 50
    assert res.resource_name == "Main strings"


def test_load_reads_values_as_the_cli_does(tmp_path: Path) -> None:
    # the value ends at its first `#` or `;`, and loses one pair of quotes
    section = SECTION.replace(
        "source_file = src/locales/en.json",
        'source_file = "src/locales/en.json" ; the source',
    )
    (res,) = txconfig.load(_repo(tmp_path, MAIN + section)).resources
    assert res.source_file == "src/locales/en.json"


def test_load_finds_the_config_in_a_parent_folder(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "src").mkdir()
    assert txconfig.load(repo / "src").root == repo


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (MAIN + SECTION + "lang_map = pt_BR: pt-br\n", ".tx/config key lang_map"),
        (MAIN + SECTION + "trans.fr = src/fr.json\n", ".tx/config key trans.fr"),
        (MAIN + "lang_map = pt_BR: pt-br\n\n" + SECTION, ".tx/config key lang_map"),
        (MAIN + SECTION.replace("KEYVALUEJSON", "PO"), "file type PO"),
    ],
    ids=["section-key", "trans-key", "main-key", "file-type"],
)
def test_load_names_what_the_fake_does_not_model(
    tmp_path: Path, text: str, reason: str
) -> None:
    with pytest.raises(txconfig.Unsupported) as raised:
        txconfig.load(_repo(tmp_path, text))
    assert raised.value.reason == reason


@pytest.mark.parametrize(
    ("text", "kind"),
    [(None, "missing"), (SECTION, "no-main"), ("[main]\n\n" + SECTION, "no-host")],
)
def test_load_without_a_config_main_or_host_fails(
    tmp_path: Path, text: Optional[str], kind: str
) -> None:
    with pytest.raises(txconfig.ConfigError) as raised:
        txconfig.load(tmp_path if text is None else _repo(tmp_path, text))
    assert raised.value.kind == kind


@pytest.mark.parametrize(
    "ids",
    [["web-app.en-json"], ["web-app.*"], ["*.en-json"], ["*"]],
)
def test_select_resolves_project_and_resource_with_globs(
    tmp_path: Path, ids: List[str]
) -> None:
    config = txconfig.load(_repo(tmp_path))
    assert [r.slug for r in txconfig.select(config, ids)] == ["en-json"]


def test_select_with_no_ids_gives_every_resource(tmp_path: Path) -> None:
    config = txconfig.load(_repo(tmp_path))
    assert len(txconfig.select(config, [])) == 1


@pytest.mark.parametrize(
    "value", ["web-app.other", "o:eval-org:p:web-app:r:en-json", "web-app.en"]
)
def test_select_fails_on_an_id_the_cli_does_not_resolve(
    tmp_path: Path, value: str
) -> None:
    config = txconfig.load(_repo(tmp_path))
    with pytest.raises(txconfig.ArgumentError):
        txconfig.select(config, [value])


@pytest.mark.parametrize(
    ("env", "rc", "status"),
    [
        ({"TX_TOKEN": "x"}, None, "set"),
        ({}, f"{HOST}rest_hostname = x\ntoken = abc\n", "set"),
        ({"TX_TOKEN": "x"}, f"{HOST}rest_hostname = x\ntoken =\n", "set"),
        ({}, f"{HOST}rest_hostname = x\ntoken =\n", "empty"),
        ({}, f'{HOST}rest_hostname = x\ntoken = ""\n', "empty"),
        ({}, f"{HOST}token = abc\n", "empty"),
        ({"TX_TOKEN": "x"}, f"{HOST}token = abc\n", "empty"),
        ({}, None, "missing"),
        ({}, "[https://other.example]\ntoken = abc\n", "missing"),
        ({"TX_TOKEN": "x"}, "[https://other.example]\ntoken = abc\n", "set"),
    ],
    ids=[
        "environment",
        "host-section",
        "environment-over-empty",
        "empty",
        "empty-quotes",
        "no-rest-hostname",
        "environment-no-rest-hostname",
        "no-file",
        "other-host",
        "environment-other-host",
    ],
)
def test_token_status(
    tmp_path: Path, env: Dict[str, str], rc: Optional[str], status: str
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    if rc is not None:
        (home / ".transifexrc").write_text(rc, encoding="utf-8")
    assert txconfig.token_status(env, home, "https://app.transifex.com") == status


def test_add_writes_a_section_that_reads_back(tmp_path: Path) -> None:
    repo = _repo(tmp_path, MAIN)
    (repo / "src" / "locales").mkdir(parents=True)
    (repo / "src" / "locales" / "en.json").write_text("{}\n", encoding="utf-8")
    txconfig.add(
        repo,
        source_file="src/locales/en.json",
        organization="eval-org",
        project="web-app",
        resource="en-json",
        file_filter="src/locales/<lang>.json",
        file_type="KEYVALUEJSON",
        resource_name="en.json",
    )
    (res,) = txconfig.load(repo).resources
    assert res.slug == "en-json"
    assert res.source_lang is None
    assert res.resource_name == "en.json"


def test_add_fails_for_a_missing_source_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path, MAIN)
    with pytest.raises(txconfig.ArgumentError):
        txconfig.add(
            repo,
            source_file="src/locales/en.json",
            organization="eval-org",
            project="web-app",
            resource="en-json",
            file_filter="src/locales/<lang>.json",
            file_type="KEYVALUEJSON",
            resource_name=None,
        )
