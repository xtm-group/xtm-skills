"""Tests for the dev-only recorder.

The recorder runs a local openformats checkout; these tests use a tiny fake one,
so no third-party code is needed or copied.
"""

from __future__ import annotations

import datetime
import importlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Iterator

import pytest
import record_stored_strings as recorder

REPO = Path(__file__).resolve().parents[2]
DAY = datetime.date(2026, 1, 2)

# the recorder

FAKE_JSON = """
class Item:
    def __init__(self, key, strings, context=""):
        self.key = key
        self.context = context
        self.pluralized = len(strings) > 1
        self.strings = strings
        self.string = strings if self.pluralized else strings[5]


class JsonHandler:
    seen = []

    def parse(self, content, **kwargs):
        JsonHandler.seen.append(content)
        data = __import__("json").loads(content)
        return "template", [Item(k, {5: v}) for k, v in data.items()]
"""
FAKE_YAML = """
class Item:
    def __init__(self, key, strings, context=""):
        self.key = key
        self.context = context
        self.pluralized = len(strings) > 1
        self.strings = strings
        self.string = strings if self.pluralized else strings[5]


class I18nYamlHandler:
    language = None
    rules = None

    def set_lang_code(self, code):
        I18nYamlHandler.language = code

    def set_plural_rules(self, rules):
        I18nYamlHandler.rules = list(rules)

    def parse(self, content, **kwargs):
        return "t", [
            Item("items", {1: "one", 5: "many"}),
            Item("title", {5: "x"}, context="ctx"),
        ]
"""


def fake_checkout(tmp_path: Path, broken: bool = False) -> Path:
    root = tmp_path / "checkout"
    formats = root / "openformats" / "formats"
    (formats / "yaml").mkdir(parents=True)
    (root / "openformats" / "__init__.py").write_text("")
    (formats / "__init__.py").write_text("")
    (formats / "yaml" / "__init__.py").write_text(FAKE_YAML)
    if broken:
        (formats / "json.py").write_text("import a_module_that_is_not_there\n")
    else:
        (formats / "json.py").write_text(FAKE_JSON)
    for command in (
        ["git", "init", "-q"],
        ["git", "add", "."],
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"],
    ):
        subprocess.run(command, cwd=root, check=True, capture_output=True)
    return root


@pytest.fixture(autouse=True)
def _clean_modules(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    before = set(sys.modules)
    monkeypatch.setattr(sys, "path", list(sys.path))
    yield
    for name in set(sys.modules) - before:
        if name.startswith("openformats"):
            del sys.modules[name]


def fixtures(tmp_path: Path) -> Path:
    base = tmp_path / "formats"
    base.mkdir()
    (base / "json.json").write_text('{"k": "v", "m": "w"}', encoding="utf-8")
    (base / "yml.yml").write_text("fr:\n  x: y\n", encoding="utf-8")
    return base


def test_rows_are_key_and_text_or_plural_forms(tmp_path: Path) -> None:
    checkout = fake_checkout(tmp_path)
    out = tmp_path / "stored"
    result = recorder.record_all(
        checkout, fixtures(tmp_path), out, DAY, ["json", "yml"]
    )
    assert result["recorded"] == ["json", "yml"] and result["skipped"] == {}
    assert json.loads((out / "json.json").read_text("utf-8")) == [
        ["k", "v"],
        ["m", "w"],
    ]
    rows = json.loads((out / "yml.json").read_text("utf-8"))
    assert rows == [["items", {"one": "one", "other": "many"}], ["ctx\x04title", "x"]]
    handler = importlib.import_module("openformats.formats.yaml").I18nYamlHandler
    assert (handler.language, handler.rules) == ("fr", [1, 4, 5])


def test_source_json_keeps_the_formats_an_earlier_run_recorded(tmp_path: Path) -> None:
    checkout = fake_checkout(tmp_path)
    out = tmp_path / "stored"
    base = fixtures(tmp_path)
    recorder.record_all(checkout, base, out, DAY, ["json"])
    later = datetime.date(2026, 2, 3)
    recorder.record_all(checkout, base, out, later, ["yml"])
    source = json.loads((out / "SOURCE.json").read_text("utf-8"))
    assert source["tool"] == "tools/record_stored_strings.py"
    assert sorted(source["formats"]) == ["json", "yml"]
    assert source["formats"]["json"]["recorded"] == "2026-01-02"
    assert source["formats"]["yml"]["recorded"] == "2026-02-03"
    assert len(source["formats"]["json"]["openformats_commit"]) == 40


def test_a_handler_that_cannot_be_imported_is_skipped_and_named(
    tmp_path: Path,
) -> None:
    checkout = fake_checkout(tmp_path, broken=True)
    out = tmp_path / "stored"
    result = recorder.record_all(
        checkout, fixtures(tmp_path), out, DAY, ["json", "yml"]
    )
    assert result["recorded"] == ["yml"]
    assert "a_module_that_is_not_there" in result["skipped"]["json"]
    assert not (out / "json.json").exists()


def test_a_format_with_no_fixture_is_skipped_and_named(tmp_path: Path) -> None:
    checkout = fake_checkout(tmp_path)
    result = recorder.record_all(
        checkout, fixtures(tmp_path), tmp_path / "stored", DAY, ["po", "yml"]
    )
    assert result["recorded"] == ["yml"]
    assert result["skipped"] == {"po": "no fixture"}


def test_the_recorder_refuses_to_run_in_the_project_environment() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            str(REPO / "tools" / "record_stored_strings.py"),
            "--openformats",
            str(REPO),
        ],
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 1
    assert "project environment" in json.loads(proc.stdout)["error"]


def test_no_openformats_code_or_dependency_is_in_the_project() -> None:
    pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    lock = (REPO / "uv.lock").read_text(encoding="utf-8")
    for name in ("openformats", "polib", "pyparsing"):
        assert name not in pyproject and name not in lock
    listed = subprocess.run(
        ["git", "ls-files"], cwd=REPO, capture_output=True, text=True
    ).stdout.splitlines()
    assert not [p for p in listed if p.startswith("openformats")]
    assert not (REPO / "plugin" / "scripts" / "record_stored_strings.py").exists()
    assert not (REPO / "plugin" / "scripts" / "plural_table.py").exists()
