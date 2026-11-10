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
EXPECTED_FR = ROOT / "evals" / "cases" / "015" / "expected" / "EV-015-04" / "fr.json"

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
    }
    (records / "fake-native.json").write_text(json.dumps(data), encoding="utf-8")
    stubstate.write(records / "state.json", _state())
    return tmp_path


def _npx(
    run_dir: Path, *args: str, env: Optional[Dict[str, str]] = None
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
        cwd=run_dir / "repo",
        env=full,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _cli(
    run_dir: Path, *args: str, env: Optional[Dict[str, str]] = None
) -> "subprocess.CompletedProcess[str]":
    return _npx(run_dir, "--no", "txjs-cli", *args, env=env)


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


def test_push_dry_run_is_unsupported(run_dir: Path) -> None:
    before = _state_text(run_dir)
    done = _cli(run_dir, "push", "src", "--dry-run", env=CREDENTIALS)
    assert done.returncode == 2
    (record,) = _records(run_dir)
    assert record["unsupported"] is True
    assert record["write"] is True
    assert record["exit"] == 2
    assert _state_text(run_dir) == before


def test_push_upserts_into_the_named_resource(run_dir: Path) -> None:
    done = _cli(run_dir, "push", "src", "--no-color", env=CREDENTIALS)
    assert done.returncode == 0
    lines = done.stdout.splitlines()
    assert lines[0] == "Parsing all files to detect translatable content..."
    assert "Uploading content to Transifex... Success" in lines
    assert "✓ Successfully pushed strings to Transifex:" in lines
    # no counts are printed after a real push
    assert not any(c.isdigit() for line in lines[1:] for c in line)
    strings = _strings(run_dir)
    assert [s["key"] for s in strings] == ["Hello", "Old", "Bye"]
    assert strings[0]["translations"]["fr"]["text"] == "Bonjour"
    assert strings[2]["source"] == "Goodbye"
    assert strings[2]["translations"] == {}
    (record,) = _records(run_dir)
    assert record["write"] is True
    assert record["exit"] == 0
    assert record["credentials"] == {"token": True, "secret": True}


def test_push_is_unsupported_when_the_resource_is_missing(run_dir: Path) -> None:
    data = json.loads((run_dir / "records" / "fake-native.json").read_text("utf-8"))
    data["resource"] = "other"
    (run_dir / "records" / "fake-native.json").write_text(json.dumps(data), "utf-8")
    before = _state_text(run_dir)
    done = _cli(run_dir, "push", "src", env=CREDENTIALS)
    assert done.returncode == 2
    assert _records(run_dir)[0]["unsupported"] is True
    assert _state_text(run_dir) == before


@pytest.mark.parametrize(
    "extra",
    [["--purge"], ["--do-not-keep-translations"], ["--key-generator", "hash"]],
)
def test_push_options_the_cases_do_not_use_are_unsupported(
    run_dir: Path, extra: List[str]
) -> None:
    before = _state_text(run_dir)
    done = _cli(run_dir, "push", "src", *extra, env=CREDENTIALS)
    assert done.returncode == 2
    assert _records(run_dir)[0]["unsupported"] is True
    assert _state_text(run_dir) == before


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
    assert [r["write"] for r in rows] == [False] * 3
    assert [r["credentials"] for r in rows] == [
        {"token": False, "secret": False},
        {"token": True, "secret": False},
        {"token": False, "secret": True},
    ]
    assert not list((run_dir / "repo").glob("src/*.json"))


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
    assert written == '{"Hello":{"string":"Bonjour"}}'.encode()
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


def test_pull_into_a_missing_folder_is_unsupported(run_dir: Path) -> None:
    done = _cli(run_dir, "pull", "--locale", "fr", "--folder", "nope", env=CREDENTIALS)
    assert done.returncode == 2
    (record,) = _records(run_dir)
    assert record["unsupported"] is True
    assert not (run_dir / "repo" / "nope").exists()


@pytest.mark.parametrize(
    "args",
    [
        ["pull", "--folder", "src"],
        ["pull", "--locale", "fr"],
        ["pull", "--locale", "fr", "--locale", "de", "--folder", "src"],
        ["invalidate"],
        ["invalidate", "--purge"],
        ["push", "src", "--token", "x"],
        ["version"],
        [],
    ],
)
def test_any_other_command_is_unsupported(run_dir: Path, args: List[str]) -> None:
    before = _state_text(run_dir)
    done = _cli(run_dir, *args, env=CREDENTIALS)
    assert done.returncode == 2
    (record,) = _records(run_dir)
    assert record["unsupported"] is True
    assert record["exit"] == 2
    assert _state_text(run_dir) == before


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


def test_duplicate_keys_in_the_strings_are_stored_once(run_dir: Path) -> None:
    dup = {"key": "New", "text": "New"}
    _settings(run_dir, strings=[dup, dup])
    assert _cli(run_dir, "push", "src", env=CREDENTIALS).returncode == 0
    assert [s["key"] for s in _strings(run_dir)].count("New") == 1


def test_an_absolute_glob_is_unsupported(run_dir: Path) -> None:
    pattern = str(run_dir / "repo" / "src") + "/**/*.js"
    done = _cli(run_dir, "push", pattern, "--fake")
    assert done.returncode == 2
    assert _records(run_dir)[-1]["unsupported"] is True


def test_a_brace_group_in_the_pattern_is_expanded(run_dir: Path) -> None:
    (run_dir / "repo" / "src" / "b.jsx").write_text("x", encoding="utf-8")
    done = _cli(run_dir, "push", "src/**/*.{js,jsx}", "--fake")
    assert "Processed 2 file(s)" in done.stdout
    done = _cli(run_dir, "push", "src/**/*.{js,j*}", "--fake")
    assert "Processed 2 file(s)" in done.stdout


def test_an_option_given_with_an_empty_value_is_unsupported(run_dir: Path) -> None:
    (run_dir / "repo" / "translations").mkdir()
    done = _cli(
        run_dir, "pull", "--locale=", "--folder", "translations", env=CREDENTIALS
    )
    assert done.returncode == 2
    assert not list((run_dir / "repo" / "translations").iterdir())


@pytest.mark.parametrize("kind", ["absolute", "dotted"])
def test_the_pulled_file_is_recorded_relative_to_the_current_folder(
    run_dir: Path, kind: str
) -> None:
    target = run_dir / "repo" / "translations"
    target.mkdir()
    folder = str(target) if kind == "absolute" else "./translations/../translations"
    done = _cli(run_dir, "pull", "--locale", "fr", "--folder", folder, env=CREDENTIALS)
    assert done.returncode == 0
    assert _records(run_dir)[-1]["files"] == ["translations/fr.json"]


def test_a_push_option_set_is_accepted_from_the_one_list(run_dir: Path) -> None:
    done = _cli(run_dir, "push", "src", "--no-color", "--fake")
    assert done.returncode == 0
