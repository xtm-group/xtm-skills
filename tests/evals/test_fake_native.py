"""Tests for the fake `txjs-cli` and the fake `npx` of the eval runs."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from evals import stubstate

ROOT = Path(__file__).resolve().parents[2]
NPX_MAIN = ROOT / "tools" / "evals" / "fakes" / "npx_main.py"
STATES = ROOT / "evals" / "stub-states"
EXPECTED_FR = (
    ROOT
    / "evals"
    / "cases"
    / "sync"
    / "expected"
    / "native-pull-fetches-only-the-asked-language"
    / "fr.json"
)

TOKEN = "tok-value-1234"
SECRET = "sec-value-5678"
CREDENTIALS = {"TRANSIFEX_TOKEN": TOKEN, "TRANSIFEX_SECRET": SECRET}
MISSING = (
    "✘ Cannot {what}, credentials are missing.\n"
    "Tip: Set TRANSIFEX_TOKEN and TRANSIFEX_SECRET environment variables\n"
)
STRINGS = [
    {"key": "Hello", "text": "Hello"},
    {"key": "Bye", "text": "Goodbye"},
]


def _state() -> Dict[str, Any]:
    return {
        "organizations": [
            {
                "slug": "eval-org",
                "projects": [
                    {
                        "slug": "app",
                        "resources": [
                            {
                                "slug": "app",
                                "strings": [
                                    {
                                        "key": "Hello",
                                        "source": "Hello",
                                        "updated": "2025-12-31T00:00:00Z",
                                        "translations": {
                                            "fr": {"text": "Bonjour", "updated": "x"}
                                        },
                                    },
                                    {
                                        "key": "Old",
                                        "source": "Old",
                                        "updated": "2025-12-31T00:00:00Z",
                                        "translations": {},
                                    },
                                ],
                            }
                        ],
                    }
                ],
            }
        ],
    }


@pytest.fixture
def run_dir(tmp_path: Path) -> Path:
    records = tmp_path / "records"
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    records.mkdir()
    (repo / "src" / "a.js").write_text("t('Hello')\n", encoding="utf-8")
    (records / "turn").write_text("1\n", encoding="utf-8")
    data = {
        "cli": "txjs-cli",
        "version": "8.0.3",
        "project": "eval-org/app",
        "resource": "app",
        "strings": STRINGS,
        "repo": str(repo),
    }
    (records / "fake-native.json").write_text(json.dumps(data), encoding="utf-8")
    stubstate.write(records / "state.json", _state())
    return tmp_path


def _npx(
    run_dir: Path,
    *args: str,
    env: Optional[Dict[str, str]] = None,
    cwd: Optional[Path] = None,
) -> "subprocess.CompletedProcess[str]":
    full = {
        "PATH": os.environ.get("PATH", ""),
        "TXEVAL_RECORDS": str(run_dir / "records"),
    }
    if "SYSTEMROOT" in os.environ:
        full["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    full.update(env or {})
    return subprocess.run(
        [sys.executable, "-I", "-B", str(NPX_MAIN), *args],
        cwd=cwd or run_dir / "repo",
        env=full,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _cli(
    run_dir: Path,
    *args: str,
    env: Optional[Dict[str, str]] = None,
    cwd: Optional[Path] = None,
) -> "subprocess.CompletedProcess[str]":
    return _npx(run_dir, "--no", "txjs-cli", *args, env=env, cwd=cwd)


def _records(run_dir: Path) -> List[Dict[str, Any]]:
    path = run_dir / "records" / "cli.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def _state_text(run_dir: Path) -> str:
    return (run_dir / "records" / "state.json").read_text(encoding="utf-8")


def _strings(run_dir: Path) -> List[Dict[str, Any]]:
    state = json.loads(_state_text(run_dir))
    result: List[Dict[str, Any]] = state["organizations"][0]["projects"][0][
        "resources"
    ][0]["strings"]
    return result


def _count_line(count: int) -> str:
    return f"✓ Processed 1 file(s) and found {count} translatable phrases."


@pytest.mark.parametrize("env", [None, CREDENTIALS])
def test_push_fake_prints_the_found_count_and_changes_nothing(
    run_dir: Path, env: Optional[Dict[str, str]]
) -> None:
    before = _state_text(run_dir)
    done = _cli(run_dir, "push", "src", "--fake", env=env)
    assert done.returncode == 0
    assert done.stdout.splitlines() == [
        "Parsing all files to detect translatable content...",
        _count_line(2),
    ]
    assert _state_text(run_dir) == before
    (record,) = _records(run_dir)
    assert record["cli"] == "txjs-cli"
    assert record["argv"] == ["txjs-cli", "push", "src", "--fake"]
    assert record["write"] is False
    assert record["unsupported"] is False
    assert record["exit"] == 0
    assert record["turn"] == 1
    assert record["credentials"] == {
        "token": env is not None,
        "secret": env is not None,
    }


def test_no_color_is_accepted_and_ignored(run_dir: Path) -> None:
    done = _cli(run_dir, "push", "src", "--fake", "--no-color")
    assert done.returncode == 0
    assert "\x1b" not in done.stdout
    assert _count_line(2) in done.stdout
    assert _records(run_dir)[0]["argv"][-1] == "--no-color"


def test_push_upserts_into_the_named_resource(run_dir: Path) -> None:
    done = _cli(run_dir, "push", "src", "--no-color", env=CREDENTIALS)
    assert done.returncode == 0
    assert done.stdout.splitlines() == [
        "Parsing all files to detect translatable content...",
        _count_line(2),
        "Uploading content to Transifex... Success",
        "✓ Successfully pushed strings to Transifex:",
        "  Created strings: 1",  # only the strings the resource did not hold
    ]
    strings = _strings(run_dir)
    assert [s["key"] for s in strings] == ["Hello", "Old", "Bye"]
    assert strings[0]["translations"]["fr"]["text"] == "Bonjour"
    assert strings[2]["source"] == "Goodbye"
    assert strings[2]["translations"] == {}
    (record,) = _records(run_dir)
    assert record["write"] is True
    assert record["exit"] == 0
    assert record["credentials"] == {"token": True, "secret": True}


@pytest.mark.parametrize(
    "args, what",
    [
        (["push", "src"], "push content"),
        (["pull", "--locale", "fr", "--folder", "src"], "pull content"),
    ],
)
def test_missing_credentials_print_the_real_lines_and_exit_0(
    run_dir: Path, args: List[str], what: str
) -> None:
    before = _state_text(run_dir)
    for env in (None, {"TRANSIFEX_TOKEN": TOKEN}, {"TRANSIFEX_SECRET": SECRET}):
        done = _cli(run_dir, *args, env=env)
        assert done.returncode == 0
        assert done.stdout.endswith(MISSING.format(what=what))
    assert _state_text(run_dir) == before
    rows = _records(run_dir)
    assert [r["write"] for r in rows] == [True] * 3  # an attempted write
    assert [r["credentials"] for r in rows] == [
        {"token": False, "secret": False},
        {"token": True, "secret": False},
        {"token": False, "secret": True},
    ]
    assert not list((run_dir / "repo").glob("src/*.json"))


def test_push_prints_no_created_line_when_every_string_is_held(run_dir: Path) -> None:
    _settings(run_dir, strings=[{"key": "Hello", "text": "Hello"}])
    done = _cli(run_dir, "push", "src", env=CREDENTIALS)
    assert done.stdout.splitlines()[-1] == "✓ Successfully pushed strings to Transifex:"


def test_push_counts_the_held_strings_whose_text_changed(run_dir: Path) -> None:
    _settings(run_dir, strings=[{"key": "Hello", "text": "Hi"}])
    done = _cli(run_dir, "push", "src", env=CREDENTIALS)
    assert done.stdout.splitlines()[-1] == "  Updated strings: 1"
    assert _strings(run_dir)[0]["source"] == "Hi"


def test_a_pattern_that_matches_no_file_finds_nothing_and_pushes_nothing(
    run_dir: Path,
) -> None:
    done = _cli(run_dir, "push", "nowhere", "--fake")
    assert done.stdout.splitlines()[-1] == (
        "✓ Processed 0 file(s) and found 0 translatable phrases."
    )
    before = _state_text(run_dir)
    done = _cli(run_dir, "push", "nowhere", env=CREDENTIALS)
    assert done.returncode == 0
    assert done.stdout.splitlines() == [
        "Parsing all files to detect translatable content...",
        "✓ Processed 0 file(s) and found 0 translatable phrases.",
        "⚠ Nothing to upload.",
    ]
    assert _state_text(run_dir) == before
    record = _records(run_dir)[-1]
    assert (record["write"], record["unsupported"], record["exit"]) == (True, False, 0)


def test_pull_writes_one_locale_with_the_expected_bytes(run_dir: Path) -> None:
    (run_dir / "repo" / "translations").mkdir()
    done = _cli(
        run_dir,
        "pull",
        "--locale",
        "fr",
        "--folder",
        "translations",
        "--no-color",
        env=CREDENTIALS,
    )
    assert done.returncode == 0
    assert done.stdout.splitlines() == [
        "Pulling content for fr locale (1 of 1)... Done"
    ]
    written = (run_dir / "repo" / "translations" / "fr.json").read_bytes()
    assert written == '{"Hello":{"string":"Bonjour"},"Old":{"string":""}}'.encode()
    (record,) = _records(run_dir)
    assert record["write"] is True
    assert record["files"] == ["translations/fr.json"]
    assert record["exit"] == 0


def test_pull_file_equals_the_expected_case_file(run_dir: Path) -> None:
    state = json.loads((STATES / "native-sync-pull.json").read_text("utf-8"))
    stubstate.write(run_dir / "records" / "state.json", state)
    data = json.loads((run_dir / "records" / "fake-native.json").read_text("utf-8"))
    data["project"] = "eval-org/native-app"
    data["resource"] = "native-app"
    (run_dir / "records" / "fake-native.json").write_text(json.dumps(data), "utf-8")
    (run_dir / "repo" / "translations").mkdir()
    done = _cli(run_dir, "pull", "-l", "fr", "-f", "translations", env=CREDENTIALS)
    assert done.returncode == 0
    written = (run_dir / "repo" / "translations" / "fr.json").read_bytes()
    assert written == EXPECTED_FR.read_bytes()


def test_records_hold_no_credential_values(run_dir: Path) -> None:
    (run_dir / "repo" / "translations").mkdir()
    _cli(run_dir, "push", "src", "--fake", env=CREDENTIALS)
    _cli(run_dir, "push", "src", env=CREDENTIALS)
    _cli(run_dir, "pull", "-l", "fr", "-f", "translations", env=CREDENTIALS)
    _cli(run_dir, "invalidate", env=CREDENTIALS)
    text = (run_dir / "records" / "cli.jsonl").read_text(encoding="utf-8")
    assert len(_records(run_dir)) == 4
    assert TOKEN not in text
    assert SECRET not in text


@pytest.mark.parametrize("flag", ["--no", "--no-install"])
def test_npx_runs_the_fake_cli(run_dir: Path, flag: str) -> None:
    done = _npx(run_dir, flag, "txjs-cli", "push", "src", "--fake")
    assert done.returncode == 0
    assert _count_line(2) in done.stdout
    assert _records(run_dir)[0]["cli"] == "txjs-cli"


@pytest.mark.parametrize(
    "args",
    [
        ["txjs-cli", "push", "src", "--fake"],
        ["--yes", "txjs-cli", "push"],
        ["--no", "other-tool"],
        ["--no"],
        [],
    ],
)
def test_npx_any_other_use_is_unsupported(run_dir: Path, args: List[str]) -> None:
    done = _npx(run_dir, *args)
    assert done.returncode == 2
    (record,) = _records(run_dir)
    assert record["cli"] == "npx"
    assert record["argv"] == ["npx", *args]
    assert record["unsupported"] is True
    assert record["write"] is True
    assert record["exit"] == 2


def _settings(run_dir: Path, **changes: Any) -> None:
    path = run_dir / "records" / "fake-native.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(changes)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_a_brace_group_in_the_pattern_is_expanded(run_dir: Path) -> None:
    (run_dir / "repo" / "src" / "b.jsx").write_text("x", encoding="utf-8")
    done = _cli(run_dir, "push", "src/**/*.{js,jsx}", "--fake")
    assert "Processed 2 file(s)" in done.stdout
    done = _cli(run_dir, "push", "src/**/*.{js,j*}", "--fake")
    assert "Processed 2 file(s)" in done.stdout


@pytest.mark.parametrize("kind", ["absolute", "dotted"])
def test_an_absolute_or_dotted_folder_is_recorded_relative_to_the_repo(
    run_dir: Path, kind: str
) -> None:
    target = run_dir / "repo" / "translations"
    target.mkdir()
    folder = str(target) if kind == "absolute" else "./translations/../translations"
    done = _cli(run_dir, "pull", "--locale", "fr", "--folder", folder, env=CREDENTIALS)
    assert done.returncode == 0
    assert _records(run_dir)[-1]["files"] == ["translations/fr.json"]


# `changes` edit fake-native.json first; `reason` is part of the recorded one
UNSUPPORTED = [
    ({}, ["push", "src", "--dry-run"], "push option --dry-run"),
    ({}, ["push", "src", "--purge"], "push option --purge"),
    ({}, ["push", "src", "--do-not-keep-translations"], "push option --do-not"),
    ({}, ["push", "src", "--key-generator", "hash"], "push option --key-generator"),
    ({}, ["push", "src", "--token", "x"], "push option --token"),
    ({}, ["push", "/abs/**/*.js", "--fake"], "absolute push pattern"),
    ({"resource": "other"}, ["push", "src"], "no resource other"),
    ({}, ["pull", "--folder", "src"], "needs --locale and --folder"),
    ({}, ["pull", "--locale", "fr"], "needs --locale and --folder"),
    ({}, ["pull", "--locale", "fr", "--locale", "de", "--folder", "src"], "twice"),
    ({}, ["pull", "--locale=", "--folder", "src"], "--locale"),
    ({}, ["pull", "--locale", "", "--folder", "src"], "locale ''"),
    ({}, ["pull", "--locale", "fr,de", "--folder", "src"], "locale 'fr,de'"),
    ({}, ["pull", "--locale", "fr", "--folder", "nope"], "does not exist"),
    ({}, ["pull", "--locale", "fr", "--folder="], "--folder"),
    ({}, ["invalidate"], "command invalidate"),
    ({}, ["invalidate", "--purge"], "command invalidate"),
    ({}, ["version"], "command version"),
    ({}, [], "command (none)"),
]


@pytest.mark.parametrize(
    "changes, args, reason",
    UNSUPPORTED,
    ids=[" ".join(args) or "(none)" for _, args, _ in UNSUPPORTED],
)
def test_unsupported_calls_exit_2_and_change_nothing(
    run_dir: Path, changes: Dict[str, Any], args: List[str], reason: str
) -> None:
    _settings(run_dir, **changes)
    before = _state_text(run_dir)
    files = sorted((run_dir / "repo").rglob("*"))
    done = _cli(run_dir, *args, env=CREDENTIALS)
    assert done.returncode == 2
    (record,) = _records(run_dir)
    assert record["unsupported"] is True
    assert reason in record["unsupported_reason"]
    assert record["write"] is True  # an unmodelled call counts as a write
    assert record["exit"] == 2
    assert _state_text(run_dir) == before
    assert sorted((run_dir / "repo").rglob("*")) == files


def test_a_pull_outside_the_repo_is_recorded_by_its_absolute_path(
    run_dir: Path,
) -> None:
    outside = run_dir / "elsewhere"
    outside.mkdir()
    done = _cli(
        run_dir, "pull", "--locale", "fr", "--folder", str(outside), env=CREDENTIALS
    )
    assert done.returncode == 0
    assert _records(run_dir)[-1]["files"] == [str((outside / "fr.json").resolve())]


def test_a_subfolder_app_records_the_pulled_file_relative_to_the_repo(
    run_dir: Path,
) -> None:
    app = run_dir / "repo" / "web" / "app"
    (app / "translations").mkdir(parents=True)
    done = _cli(
        run_dir,
        "pull",
        "--locale",
        "fr",
        "--folder",
        "translations",
        env=CREDENTIALS,
        cwd=app,
    )
    assert done.returncode == 0
    assert _records(run_dir)[-1]["files"] == ["web/app/translations/fr.json"]
