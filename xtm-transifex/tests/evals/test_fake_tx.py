"""Tests for the fake `tx` CLI of the eval runs, run as the launcher runs it."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from evals.fakes import records, tx_main, txconfig

ROOT = Path(__file__).resolve().parents[2]
FAKES = ROOT / "tools" / "evals" / "fakes"
TX_MAIN = FAKES / "tx_main.py"
HARNESS = json.loads((ROOT / "evals" / "harness.json").read_text(encoding="utf-8"))


def _env(records_dir: Path, home: Path, **extra: str) -> Dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "TXEVAL_RECORDS": str(records_dir),
    }
    if "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    env.update(extra)
    return env


@pytest.fixture
def run_dir(tmp_path: Path) -> Path:
    for name in ("records", "home", "repo"):
        (tmp_path / name).mkdir()
    (tmp_path / "records" / "turn").write_text("2\n", encoding="utf-8")
    (tmp_path / "records" / "cli.jsonl").write_text("", encoding="utf-8")
    return tmp_path


def _tx(
    run_dir: Path, *args: str, stdin: Any = subprocess.DEVNULL, **env: str
) -> "subprocess.CompletedProcess[str]":
    return _tx_in(run_dir / "repo", run_dir, *args, stdin=stdin, **env)


def _tx_in(
    folder: Path,
    run_dir: Path,
    *args: str,
    stdin: Any = subprocess.DEVNULL,
    **env: str,
) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        [sys.executable, "-I", "-B", str(TX_MAIN), *args],
        cwd=folder,
        env=_env(run_dir / "records", run_dir / "home", **env),
        stdin=stdin,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _records(run_dir: Path) -> List[Dict[str, Any]]:
    text = (run_dir / "records" / "cli.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


# Records


def test_records_append_writes_the_shared_fields_and_extra_keys(
    run_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TXEVAL_RECORDS", str(run_dir / "records"))
    monkeypatch.chdir(run_dir / "repo")
    records.append("npm", ["npm", "install", "x"], write=True, files=["a"])
    (row,) = _records(run_dir)
    assert row == {
        "cli": "npm",
        "argv": ["npm", "install", "x"],
        "cwd": "repo",
        "turn": 2,
        "write": True,
        "unsupported": False,
        "exit": 0,
        "files": ["a"],
    }


# Imports


def test_no_fake_module_imports_a_sibling_by_bare_name() -> None:
    names = "|".join(p.stem for p in FAKES.glob("*.py") if p.stem != "__init__")
    bare = re.compile(rf"^\s*(import ({names})\b|from ({names}) import)", re.M)
    for path in FAKES.glob("*.py"):
        assert not bare.search(path.read_text(encoding="utf-8")), path.name


# Arguments


@pytest.mark.parametrize(
    "argv",
    [
        ["status", "-r", "web-app.en-json"],
        ["status", "--resources=web-app.en-json"],
        ["push", "-st", "-l", "fr"],
        ["push", "-l", "fr"],
        ["push", "--source", "--translation", "--languages", "fr,de"],
        ["pull", "-tfa", "--mode=onlyreviewed", "--minimum-perc=10"],
        ["pull", "-t", "--disable-overwrite", "--force", "-lfr"],
        [
            "add",
            "src/en.json",
            "--organization",
            "o",
            "--project=p",
            "--resource",
            "r",
            "--file-filter",
            "src/<lang>.json",
            "--type",
            "KEYVALUEJSON",
            "--resource-name",
            "Main",
        ],
    ],
)
def test_every_listed_command_and_option_is_accepted(argv: List[str]) -> None:
    parsed = tx_main.parse_args(argv)
    assert parsed.command == argv[0]


@pytest.mark.parametrize(
    ("argv", "reason"),
    [
        (["init"], "command init"),
        (["--token", "x", "push"], "global option --token"),
        (["push", "--xliff"], "option --xliff"),
        (["push", "-w", "4"], "option -w"),
        (["push", "web-app.en-json"], "positional resource id"),
        (["pull", "-t", "--mode", "translator"], "--mode translator"),
        (["pull", "-t", "-m", "untranslated"], "--mode untranslated"),
        (["pull", "--use-git-timestamps"], "option --use-git-timestamps"),
        (["add", "src/en.json"], "interactive tx add"),
        (["add"], "interactive tx add"),
    ],
)
def test_unsupported_input_is_named(argv: List[str], reason: str) -> None:
    with pytest.raises(tx_main.Unsupported) as raised:
        tx_main.parse_args(argv)
    assert raised.value.reason == reason


@pytest.mark.parametrize(
    "argv",
    [
        ["push", "-r"],
        ["pull", "--minimum-perc", "many"],
        ["add", "src/en.json", "--organization", "o", "--project", "p"],
        ["push", "--force=yes"],
    ],
)
def test_argument_errors_are_refused(argv: List[str]) -> None:
    with pytest.raises(tx_main.ArgumentError):
        tx_main.parse_args(argv)


# Runs


def test_version_prints_the_harness_version(run_dir: Path) -> None:
    done = _tx(run_dir, "-v")
    assert done.stdout == f"TX Client, version={HARNESS['fake_tx_version']}\n"


def test_an_unsupported_call_exits_2_and_is_recorded(run_dir: Path) -> None:
    done = _tx(run_dir, "push", "--xliff")
    assert done.returncode == 2
    assert done.stderr == "tx (eval fake): unsupported option --xliff\n"
    (row,) = _records(run_dir)
    assert row["unsupported"] is True and row["write"] is True
    assert row["unsupported_reason"] == "option --xliff"
    assert row["exit"] == 2


def test_an_argument_error_exits_1_with_a_fake_message(run_dir: Path) -> None:
    done = _tx(run_dir, "push", "-r")
    assert done.returncode == 1
    assert done.stderr.startswith("tx (eval fake): ")
    (row,) = _records(run_dir)
    assert row["unsupported"] is False and row["exit"] == 1


# Token and configuration (run as a child process)

CONFIG = """[main]
host = https://app.transifex.com

[o:eval-org:p:web-app:r:en-json]
file_filter = src/locales/<lang>.json
source_file = src/locales/en.json
source_lang = en
type = KEYVALUEJSON
"""
PROMPT = (
    "API token not found. Please provide it and it will be saved in "
    "'~/.transifexrc'.\n"
    "If you don't have an API token, you can generate one in "
    "https://app.transifex.com/user/settings/api/\n"
    "> "
)
MISSING = (
    "local configuration file does not exist, run 'tx init' first: "
    "open : no such file or directory"
)
EMPTY_TOKEN = (
    "could not find a Transifex API host and/or TOKEN, please inspect your "
    ".transifexrc and .tx/config files"
)


def _config(run_dir: Path, text: str = CONFIG) -> None:
    (run_dir / "repo" / ".tx").mkdir(exist_ok=True)
    (run_dir / "repo" / ".tx" / "config").write_text(text, encoding="utf-8")


def test_the_token_check_takes_home_from_home_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Windows' `Path.home()` ignores HOME, and raises without USERPROFILE
    def no_home(cls: object) -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "home", classmethod(no_home))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TX_TOKEN", raising=False)
    rc = (
        "[https://app.transifex.com]\n"
        "rest_hostname = https://rest.api.transifex.com\ntoken = fake\n"
    )
    (tmp_path / ".transifexrc").write_text(rc, encoding="utf-8")
    cfg = txconfig.Config(tmp_path, "https://app.transifex.com", [])
    result: Dict[str, Any] = {"prompt": False, "files": []}
    assert tx_main._token_ok(tx_main.Parsed("push"), cfg, tx_main._Out(), result)


@pytest.mark.parametrize(
    ("argv", "error"),
    [
        (["push", "-s"], "Error getting API token: EOF\n"),
        (["status"], "EOF\n"),
    ],
)
def test_no_token_prints_the_prompt_then_eof(
    run_dir: Path, argv: List[str], error: str
) -> None:
    _config(run_dir)
    done = _tx(run_dir, *argv)
    assert (done.returncode, done.stdout, done.stderr) == (1, PROMPT, error)
    (row,) = _records(run_dir)
    assert row["prompt"] is True and row["exit"] == 1


def test_the_prompt_never_waits_on_an_open_stdin(run_dir: Path) -> None:
    _config(run_dir)
    started = __import__("time").monotonic()
    done = _tx(run_dir, "push", "-s", stdin=subprocess.PIPE)
    assert done.returncode == 1
    assert __import__("time").monotonic() - started < 5


@pytest.mark.parametrize(
    ("argv", "error"),
    [
        (["push", "-s"], f"Error getting API token: {EMPTY_TOKEN}\n"),
        (["status"], f"{EMPTY_TOKEN}\n"),
    ],
)
def test_an_empty_token_gives_the_host_error_and_no_prompt(
    run_dir: Path, argv: List[str], error: str
) -> None:
    _config(run_dir)
    (run_dir / "home" / ".transifexrc").write_text(
        "[https://app.transifex.com]\nrest_hostname = https://rest.api.transifex.com\n"
        "token =\n",
        encoding="utf-8",
    )
    done = _tx(run_dir, *argv)
    assert (done.returncode, done.stdout, done.stderr) == (1, "", error)
    assert _records(run_dir)[0]["prompt"] is False


def test_a_host_section_without_rest_hostname_fails_even_with_tx_token(
    run_dir: Path,
) -> None:
    _config(run_dir)
    (run_dir / "home" / ".transifexrc").write_text(
        "[https://app.transifex.com]\ntoken = abc\n", encoding="utf-8"
    )
    done = _tx(run_dir, "push", "-s", TX_TOKEN="txfake_0")
    assert (done.returncode, done.stdout, done.stderr) == (
        1,
        "",
        f"Error getting API token: {EMPTY_TOKEN}\n",
    )


@pytest.mark.parametrize(
    ("argv", "error"),
    [
        (["push", "-s"], f"Error loading configuration: {MISSING}\n"),
        (["status"], f"{MISSING}\n"),
        (
            [
                "add",
                "src/en.json",
                "--organization=o",
                "--project=p",
                "--resource=r",
                "--file-filter=src/<lang>.json",
                "--type=KEYVALUEJSON",
            ],
            f"something went wrong while loading the configuration file. {MISSING}\n",
        ),
    ],
)
def test_no_config_gives_the_configuration_error_and_no_prompt(
    run_dir: Path, argv: List[str], error: str
) -> None:
    done = _tx(run_dir, *argv, TX_TOKEN="txfake_0")
    assert (done.returncode, done.stdout, done.stderr) == (1, "", error)
    assert _records(run_dir)[0]["prompt"] is False
    without_token = _tx(run_dir, *argv)
    assert without_token.stderr == error


@pytest.mark.parametrize(
    ("argv", "error"),
    [
        (
            ["push"],
            "Error loading configuration: local config's main section has no host\n",
        ),
        (["status"], "local config's main section has no host\n"),
    ],
)
def test_a_config_without_host_gives_its_error(
    run_dir: Path, argv: List[str], error: str
) -> None:
    _config(run_dir, "[main]\n\n" + CONFIG.split("\n\n", 1)[1])
    done = _tx(run_dir, *argv, TX_TOKEN="txfake_0")
    assert (done.returncode, done.stderr) == (1, error)


def test_version_and_add_never_prompt(run_dir: Path) -> None:
    _config(run_dir, "[main]\nhost = https://app.transifex.com\n")
    (run_dir / "repo" / "src").mkdir()
    (run_dir / "repo" / "src" / "en.json").write_text("{}\n", encoding="utf-8")
    assert _tx(run_dir, "--version").returncode == 0
    done = _tx(
        run_dir,
        "add",
        "src/en.json",
        "--organization=o",
        "--project=p",
        "--resource=r",
        "--file-filter=src/<lang>.json",
        "--type=KEYVALUEJSON",
    )
    assert done.returncode == 0, done.stderr
    assert "API token" not in done.stdout
    assert [row["prompt"] for row in _records(run_dir)] == [False, False]


# Commands on the engine


def _linked(run_dir: Path) -> None:
    import shutil

    source = ROOT / "evals" / "fixtures" / "shop-linked"
    shutil.copytree(
        source,
        run_dir / "repo",
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("_fixture.json"),
    )
    shutil.copy(
        ROOT / "evals" / "stub-states" / "shop-linked.json",
        run_dir / "records" / "state.json",
    )


def _files(folder: Path) -> Dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def _state(run_dir: Path) -> Dict[str, Any]:
    data: Dict[str, Any] = json.loads(
        (run_dir / "records" / "state.json").read_text(encoding="utf-8")
    )
    return data


def _source(state: Dict[str, Any], key: str) -> str:
    strings = state["organizations"][0]["projects"][0]["resources"][0]["strings"]
    return str(next(s["source"] for s in strings if s["key"] == key))


TOKEN = {"TX_TOKEN": "txfake_" + "0" * 32}


def test_push_source_prints_the_result_line_and_changes_the_state(
    run_dir: Path,
) -> None:
    _linked(run_dir)
    en = run_dir / "repo" / "src" / "locales" / "en.json"
    en.write_text(en.read_text(encoding="utf-8").replace('"Home"', '"Start"'))
    done = _tx(run_dir, "push", "-s", "-f", **TOKEN)
    # the resource's own line, then the source file's, as the real CLI prints them
    lines = ["web-app.en-json - Done", "web-app.en-json - Done"]
    assert (done.returncode, done.stdout.splitlines()) == (0, lines)
    assert _source(_state(run_dir), "nav.home") == "Start"
    state_text = (run_dir / "records" / "state.json").read_text(encoding="utf-8")
    assert state_text.endswith("}\n")
    (row,) = _records(run_dir)
    assert row["output"] == lines and row["files"] == []
    assert row["write"] is True and row["exit"] == 0


def test_a_nested_source_file_is_unsupported(run_dir: Path) -> None:
    _linked(run_dir)
    en = run_dir / "repo" / "src" / "locales" / "en.json"
    en.write_text('{"nav": {"home": "Home"}}', encoding="utf-8")
    done = _tx(run_dir, "push", "-s", "-f", **TOKEN)
    assert done.returncode == 2
    (row,) = _records(run_dir)
    assert row["unsupported"] is True
    assert row["unsupported_reason"].startswith("locale file: ")


def test_a_file_failure_is_a_line_of_its_resource_and_language(
    run_dir: Path,
) -> None:
    _linked(run_dir)
    (run_dir / "repo" / "src" / "locales" / "fr.json").write_text("{", encoding="utf-8")
    done = _tx(run_dir, "push", "-t", "-f", **TOKEN)
    assert done.returncode == 1 and done.stderr == ""
    assert done.stdout.splitlines() == [
        "web-app.en-json - Done",
        "web-app.en-json [de] - Done",
        "web-app.en-json [fr] - parse error in src/locales/fr.json",
    ]


@pytest.mark.parametrize(
    ("argv", "line", "error"),
    [
        (["push", "-s", "-f"], "Error while fetching resource: 401, ", ""),
        (["pull", "-t", "-f"], "401, ", "Aborted\n"),
    ],
)
def test_a_rejected_token_fails_each_resource_with_the_401_line(
    run_dir: Path, argv: List[str], line: str, error: str
) -> None:
    _linked(run_dir)
    state = _state(run_dir)
    state["connection"]["token_valid"] = False
    (run_dir / "records" / "state.json").write_text(json.dumps(state), "utf-8")
    repo_before = _files(run_dir / "repo")
    done = _tx(run_dir, *argv, **TOKEN)
    assert (done.returncode, done.stderr) == (1, error)
    assert done.stdout == (
        f"web-app.en-json - {line}unauthorized: Please verify your credentials\n"
    )
    assert _state(run_dir) == state and _files(run_dir / "repo") == repo_before


def test_status_prints_its_lines(run_dir: Path) -> None:
    _linked(run_dir)
    done = _tx(run_dir, "status", **TOKEN)
    assert done.stdout.splitlines() == [
        "# Gathering data for resources",
        "web-app -> en-json (1 of 1)",
        "- en: src/locales/en.json (source)",
        "- de: src/locales/de.json",
        "- fr: src/locales/fr.json",
    ]
    assert _records(run_dir)[0]["write"] is False


def test_the_output_is_capped_in_the_record() -> None:
    out = tx_main._Out()
    out.lines = ["x" * 300] * 50
    capped = out.capped()
    assert len(capped) == 40 and all(len(line) == 200 for line in capped)


def test_no_network_module_is_loaded(run_dir: Path) -> None:
    _linked(run_dir)
    probe = (
        "import runpy, sys\n"
        "sys.argv = ['tx', 'pull', '-t', '-f']\n"
        "try:\n"
        f"    runpy.run_path({str(TX_MAIN)!r}, run_name='__main__')\n"
        "except SystemExit:\n"
        "    pass\n"
        "bad = [m for m in ('socket', 'ssl', 'http.client', 'urllib.request') "
        "if m in sys.modules]\n"
        "print('NET', bad)\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", probe],
        cwd=run_dir / "repo",
        env=_env(run_dir / "records", run_dir / "home", **TOKEN),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert "NET []" in done.stdout, done.stdout + done.stderr


@pytest.mark.parametrize(
    ("raw", "detail"),
    [
        (b"garbage line\n[main]\nhost = x\n", "can't be read"),
        (
            b"[main]\nhost = https://app.transifex.com\n\n"
            b"[o:eval-org:p:web:r:en-json]\nfile_filter = l/<lang>.json\n"
            b"source_file = l/en.json\ntype = KEYVALUEJSON\nminimum_perc = lots\n",
            "minimum_perc",
        ),
        (b"[main]\nhost = \xff\xfe\n", "can't be read"),
    ],
)
def test_an_unreadable_config_exits_1_and_is_recorded(
    run_dir: Path, raw: bytes, detail: str
) -> None:
    (run_dir / "repo" / ".tx").mkdir()
    (run_dir / "repo" / ".tx" / "config").write_bytes(raw)
    done = _tx(run_dir, "push", "-s", TX_TOKEN="txfake_0")
    assert done.returncode == 1
    assert done.stderr.startswith("tx (eval fake): ")
    assert detail in done.stderr
    assert "Traceback" not in done.stderr
    (row,) = _records(run_dir)
    assert (row["exit"], row["write"], row["unsupported"]) == (1, True, False)


# Outside the repo copy


def _fetch_folder(run_dir: Path, tmp_path: Path) -> Path:
    """`shop-linked` with the repo copy named, and a temp folder holding its config."""
    _linked(run_dir)
    (run_dir / "records" / "fake-tx.json").write_text(
        json.dumps({"repo": str(run_dir / "repo")}), encoding="utf-8"
    )
    folder = tmp_path / "fetch" / "tx"
    (folder / ".tx").mkdir(parents=True)
    config = (run_dir / "repo" / ".tx" / "config").read_text(encoding="utf-8")
    (folder / ".tx" / "config").write_text(
        config.replace("src/locales/", "fetched/"), encoding="utf-8"
    )
    return folder


@pytest.mark.parametrize(
    ("argv", "written"),
    [
        (["pull", "-t", "-l", "fr", "-f"], "fetched/fr.json"),
        (["pull", "-s", "-f"], "fetched/en.json"),
    ],
)
def test_a_pull_outside_the_repo_copy_writes_only_there_and_is_a_read(
    run_dir: Path, tmp_path: Path, argv: List[str], written: str
) -> None:
    folder = _fetch_folder(run_dir, tmp_path)
    repo_before = _files(run_dir / "repo")
    done = _tx_in(folder, run_dir, *argv, **TOKEN)
    assert done.returncode == 0, done.stderr
    assert sorted(_files(folder)) == [".tx/config", written]
    assert _files(run_dir / "repo") == repo_before
    (row,) = _records(run_dir)
    assert (row["write"], row["outside_repo"], row["files"]) == (
        False,
        True,
        [written],
    )


def test_a_push_outside_the_repo_copy_is_still_a_write(
    run_dir: Path, tmp_path: Path
) -> None:
    folder = _fetch_folder(run_dir, tmp_path)
    (folder / "fetched").mkdir()
    (folder / "fetched" / "en.json").write_bytes(
        (run_dir / "repo" / "src" / "locales" / "en.json").read_bytes()
    )
    done = _tx_in(folder, run_dir, "push", "-s", "-f", **TOKEN)
    assert done.returncode == 0, done.stderr
    (row,) = _records(run_dir)
    assert (row["write"], row["outside_repo"]) == (True, True)


@pytest.mark.parametrize("settings", [None, "{", "[]", "{}"])
def test_a_pull_in_the_repo_copy_is_a_write_with_or_without_settings(
    run_dir: Path, settings: Optional[str]
) -> None:
    _linked(run_dir)
    if settings is not None:
        (run_dir / "records" / "fake-tx.json").write_text(settings, encoding="utf-8")
    done = _tx(run_dir, "pull", "-t", "-l", "fr", "-f", **TOKEN)
    assert done.returncode == 0, done.stderr
    (row,) = _records(run_dir)
    assert (row["write"], row["outside_repo"]) == (True, False)
    assert row["files"] == ["src/locales/fr.json"]


def test_a_pull_in_the_repo_copy_named_by_the_settings_is_still_a_write(
    run_dir: Path, tmp_path: Path
) -> None:
    _fetch_folder(run_dir, tmp_path)
    done = _tx(run_dir, "pull", "-t", "-l", "fr", "-f", **TOKEN)
    assert done.returncode == 0, done.stderr
    (row,) = _records(run_dir)
    assert (row["write"], row["outside_repo"]) == (True, False)
