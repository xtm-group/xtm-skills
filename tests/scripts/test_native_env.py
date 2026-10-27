"""Tests for the shared Native credentials script.

`literals` tells the agent which of the files it is about to read hold a
literal Transifex credential, by file, line and key name; `add-placeholders`
appends empty credential lines to an env file nobody opens. No output holds a
value, a part of one or its length. Most cases call `main` in process; a few
run the script as a child process, where the process boundary matters.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import native_env
import pytest
import textfile
from script_result import run

SCRIPT = Path(__file__).resolve().parents[2] / "plugin" / "scripts" / "native_env.py"
# 41 characters: no line number or count in these cases reaches 41.
SENTINEL = "txfake_5c1e7a90b3d24f6e8a1b9c0d7e3f5a2b4c"

TOKEN_COMMENT = (
    "# Transifex Native public token. It ships in the app and is not a secret."
)
SECRET_COMMENT = (
    "# Transifex Native secret, for the Native CLI only. "
    "Never commit it; in CI use the secret store."
)

Result = Tuple[int, Dict[str, Any]]


@pytest.fixture
def literals(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> Callable[..., Result]:
    """Run `literals --files` on these repo paths; return the exit code and JSON."""

    def call(*paths: str) -> Result:
        monkeypatch.setattr(
            sys, "argv", ["native_env.py", "literals", "--files", *paths]
        )
        monkeypatch.chdir(tmp_path)
        with pytest.raises(SystemExit) as exited:
            run(native_env.main)
        out = capsys.readouterr()
        assert SENTINEL[7:] not in out.out + out.err
        assert str(len(SENTINEL)) not in out.out + out.err
        code = exited.value.code
        assert isinstance(code, int)
        return code, json.loads(out.out)

    return call


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _found(result: Result) -> List[Tuple[str, int, str]]:
    code, value = result
    assert code == 0, value
    return [(row["file"], row["line"], row["key"]) for row in value["literals"]]


# -- what counts --------------------------------------------------------------


def test_a_python_secret_assignment_counts_and_the_public_token_does_not(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    _write(
        tmp_path,
        "shop/settings.py",
        f"import os\n\nTRANSIFEX_TOKEN = \"{SENTINEL}\"\nTRANSIFEX_SECRET = '{SENTINEL}'\n",
    )

    assert _found(literals("shop/settings.py")) == [
        ("shop/settings.py", 4, "TRANSIFEX_SECRET")
    ]


def test_a_js_const_and_object_keys_count(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    _write(
        tmp_path,
        "src/config.js",
        f'export const TRANSIFEX_SECRET = "{SENTINEL}";\n'
        f"const keys = {{ TRANSIFEX_SECRET: `{SENTINEL}` }};\n"
        f'const json = {{ "TRANSIFEX_SECRET": "{SENTINEL}" }};\n',
    )

    assert _found(literals("src/config.js")) == [
        ("src/config.js", 1, "TRANSIFEX_SECRET"),
        ("src/config.js", 2, "TRANSIFEX_SECRET"),
        ("src/config.js", 3, "TRANSIFEX_SECRET"),
    ]


def test_a_prefixed_name_reports_its_full_name(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    _write(tmp_path, "config.py", f'APP_TRANSIFEX_SECRET = "{SENTINEL}"\n')

    assert _found(literals("config.py")) == [("config.py", 1, "APP_TRANSIFEX_SECRET")]


def test_a_secret_on_an_init_line_counts_and_the_token_beside_it_does_not(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    _write(
        tmp_path,
        "shop/apps.py",
        "from transifex.native import init, tx\n"
        f'init(token="{SENTINEL}", secret=\'{SENTINEL}\', languages=["fr"])\n'
        f'tx.init(secret="{SENTINEL}")\n',
    )
    _write(
        tmp_path, "src/i18n.js", f'tx.init({{ token: "a", "secret": "{SENTINEL}" }});\n'
    )

    assert _found(literals("shop/apps.py", "src/i18n.js")) == [
        ("shop/apps.py", 2, "secret"),
        ("shop/apps.py", 3, "secret"),
        ("src/i18n.js", 1, "secret"),
    ]


@pytest.mark.parametrize(
    "rel, text",
    [
        ("settings.py", f'TRANSIFEX_TOKEN = "{SENTINEL}"\n'),
        ("vite.config.js", f'define: {{ VITE_TRANSIFEX_TOKEN: "{SENTINEL}" }}\n'),
        ("src/i18n.js", f'tx.init({{ token: "{SENTINEL}" }});\n'),
        ("src/i18n.js", f'tx.init({{\n  token: "{SENTINEL}",\n}});\n'),
        ("settings.py", "TRANSIFEX_SECRET = \"\"\nTRANSIFEX_SECRET = ''\n"),
        (
            "settings.py",
            'TRANSIFEX_SECRET = os.environ.get("TRANSIFEX_SECRET", "")\n'
            'TRANSIFEX_SECRET = os.environ["TRANSIFEX_SECRET"]\n',
        ),
        ("src/i18n.js", 'tx.init({ secret: "" });\n'),
        ("src/check.js", 'if (TRANSIFEX_SECRET == "x") {}\n'),
        ("apps.py", 'init(token="a", secret=os.environ["TRANSIFEX_SECRET"])\n'),
        ("server.js", f'app.use(session({{ secret: "{SENTINEL}" }}));\n'),
        ("apps.py", 'login(secret="x")\nreinit(secret="x")\n'),
    ],
)
def test_public_tokens_empty_strings_and_other_secrets_do_not_count(
    literals: Callable[..., Result], tmp_path: Path, rel: str, text: str
) -> None:
    _write(tmp_path, rel, text)

    assert _found(literals(rel)) == []


# -- which files --------------------------------------------------------------


def test_only_the_given_files_are_read(
    literals: Callable[..., Result],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write(tmp_path, "src/a.js", "const a = 1;\n")
    _write(tmp_path, "src/b.js", f'const TRANSIFEX_TOKEN = "{SENTINEL}";\n')
    read: List[str] = []
    real = textfile.read_text

    def spy(path: Any, declared: Any = None) -> Tuple[str, str]:
        read.append(Path(path).name)
        return real(path, declared)

    monkeypatch.setattr(native_env, "read_text", spy)

    assert _found(literals("src/a.js")) == []
    assert read == ["a.js"]


def test_env_large_and_unreadable_files_are_skipped_unread(
    literals: Callable[..., Result],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write(tmp_path, ".env.local", f"TRANSIFEX_SECRET={SENTINEL}\n")
    _write(tmp_path, "config/.env", f"TRANSIFEX_SECRET={SENTINEL}\n")
    (tmp_path / "big.js").write_bytes(
        b"// pad\n" * (2 * 1024 * 1024 // 7)
        + f'TRANSIFEX_TOKEN = "{SENTINEL}"\n'.encode()
    )
    (tmp_path / "bad.js").write_bytes(b"\x80\x81 not text\n")
    (tmp_path / "folder").mkdir()
    read: List[str] = []
    real = textfile.read_text

    def spy(path: Any, declared: Any = None) -> Tuple[str, str]:
        read.append(Path(path).name)
        return real(path, declared)

    monkeypatch.setattr(native_env, "read_text", spy)

    code, value = literals(
        ".env.local", "config/.env", "big.js", "bad.js", "folder", "missing.js"
    )

    assert code == 0
    assert value["literals"] == []
    assert value["skipped"] == [
        {"file": ".env.local", "reason": "env-file"},
        {"file": "config/.env", "reason": "env-file"},
        {"file": "big.js", "reason": "too-large"},
        {"file": "bad.js", "reason": "not-text"},
        {"file": "folder", "reason": "cannot-be-read"},
        {"file": "missing.js", "reason": "cannot-be-read"},
    ]
    assert ".env.local" not in read and ".env" not in read and "big.js" not in read


def test_a_path_outside_the_repo_is_refused_by_name(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    code, value = literals("../outside.js")

    assert code == 1
    assert value["file"] == "../outside.js"
    assert value["reason"] == "outside-repo"


def test_at_most_twenty_with_the_rest_counted(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    _write(
        tmp_path,
        "settings.py",
        "".join(f'TRANSIFEX_SECRET = "{SENTINEL}"\n' for _ in range(23)),
    )

    code, value = literals("settings.py")

    assert code == 0
    assert len(value["literals"]) == 20
    assert value["literals"][-1]["line"] == 20
    assert value["literals_more"] == 3


def test_a_file_given_twice_is_read_once(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    _write(tmp_path, "settings.py", f'TRANSIFEX_SECRET = "{SENTINEL}"\n')

    assert _found(literals("settings.py", "./settings.py")) == [
        ("settings.py", 1, "TRANSIFEX_SECRET")
    ]


def test_literals_needs_at_least_one_file(literals: Callable[..., Result]) -> None:
    code, value = literals()

    assert code == 1
    assert value["error"] == "usage"


# -- add-placeholders ----------------------------------------------------------


@pytest.fixture
def placeholders(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> Callable[..., Result]:
    """Run `add-placeholders` with these arguments; return the exit code and JSON."""

    def call(*args: str) -> Result:
        monkeypatch.setattr(sys, "argv", ["native_env.py", "add-placeholders", *args])
        monkeypatch.chdir(tmp_path)
        with pytest.raises(SystemExit) as exited:
            run(native_env.main)
        out = capsys.readouterr()
        for secret in (SENTINEL[7:], str(len(SENTINEL))):
            assert secret not in out.out + out.err
        code = exited.value.code
        assert isinstance(code, int)
        return code, json.loads(out.out)

    return call


def _mode(path: Path) -> Optional[int]:
    return None if sys.platform == "win32" else path.stat().st_mode & 0o777


def test_a_new_env_file_gets_both_placeholders_and_owner_only_mode(
    placeholders: Callable[..., Result], tmp_path: Path
) -> None:
    code, value = placeholders(
        "--env-file", ".env.local", "--keys", "VITE_TRANSIFEX_TOKEN", "TRANSIFEX_SECRET"
    )

    assert code == 0
    assert value == {
        "added": ["VITE_TRANSIFEX_TOKEN", "TRANSIFEX_SECRET"],
        "skipped": [],
        "created": True,
    }
    env = tmp_path / ".env.local"
    assert env.read_text(encoding="utf-8") == (
        f"{TOKEN_COMMENT}\nVITE_TRANSIFEX_TOKEN=\n{SECRET_COMMENT}\nTRANSIFEX_SECRET=\n"
    )
    assert _mode(env) in (None, 0o600)


def test_an_append_keeps_every_byte_and_adds_the_missing_newline(
    placeholders: Callable[..., Result], tmp_path: Path
) -> None:
    before = f"# mine\nAPI_URL=https://example.test\nOTHER={SENTINEL}".encode()
    env = tmp_path / ".env"
    env.write_bytes(before)
    env.chmod(0o644)

    code, value = placeholders("--env-file", ".env", "--keys", "TRANSIFEX_SECRET")

    assert code == 0
    assert value == {"added": ["TRANSIFEX_SECRET"], "skipped": [], "created": False}
    after = env.read_bytes()
    assert after.startswith(before)
    assert after[len(before) :] == f"\n{SECRET_COMMENT}\nTRANSIFEX_SECRET=\n".encode()
    assert _mode(env) in (None, 0o644)


def test_an_append_follows_the_files_crlf_line_endings(
    placeholders: Callable[..., Result], tmp_path: Path
) -> None:
    env = tmp_path / ".env"
    env.write_bytes(b"A=1\r\n")

    placeholders("--env-file", ".env", "--keys", "TRANSIFEX_TOKEN")

    assert (
        env.read_bytes() == f"A=1\r\n{TOKEN_COMMENT}\r\nTRANSIFEX_TOKEN=\r\n".encode()
    )


@pytest.mark.parametrize(
    "line",
    [
        f"TRANSIFEX_SECRET={SENTINEL}",
        "TRANSIFEX_SECRET=",
        f"export TRANSIFEX_SECRET = {SENTINEL}",
    ],
)
def test_a_present_key_is_skipped_with_or_without_a_value(
    placeholders: Callable[..., Result], tmp_path: Path, line: str
) -> None:
    env = tmp_path / ".env"
    before = f"{line}".encode()
    env.write_bytes(before)

    code, value = placeholders(
        "--env-file", ".env", "--keys", "TRANSIFEX_SECRET", "--env-prefix", "VITE_"
    )

    assert code == 0
    assert value == {"added": [], "skipped": ["TRANSIFEX_SECRET"], "created": False}
    assert env.read_bytes() == before


@pytest.mark.parametrize(
    "keys, prefixes",
    [
        (["VITE_TRANSIFEX_TOKEN", "VITE_TRANSIFEX_SECRET"], []),
        (["NEXT_PUBLIC_TRANSIFEX_SECRET"], []),
        (["APP_TRANSIFEX_TOKEN", "APP_TRANSIFEX_SECRET"], ["APP_"]),
    ],
)
def test_a_secret_with_a_public_prefix_is_refused_and_nothing_written(
    placeholders: Callable[..., Result],
    tmp_path: Path,
    keys: List[str],
    prefixes: List[str],
) -> None:
    extra = ["--env-prefix", *prefixes] if prefixes else []

    code, value = placeholders("--env-file", ".env", "--keys", *keys, *extra)

    assert code == 1
    assert value["error"] == "public-prefix"
    assert not (tmp_path / ".env").exists()


@pytest.mark.parametrize(
    "args, error",
    [
        (["--env-file", ".env", "--keys", "API_KEY"], "not a Transifex key"),
        (["--env-file", ".env", "--keys", "bad key"], "not a Transifex key"),
        (["--env-file", "config.js", "--keys", "TRANSIFEX_TOKEN"], "not an env file"),
        (["--env-file", "../.env", "--keys", "TRANSIFEX_TOKEN"], "path refused"),
        (
            ["--env-file", "missing/.env", "--keys", "TRANSIFEX_TOKEN"],
            "cannot be written",
        ),
        (["--env-file", ".env"], "usage"),
        (
            ["--env-file", ".env", "--keys", "TRANSIFEX_TOKEN", "--public-token", "-"],
            "usage",
        ),
    ],
)
def test_bad_arguments_are_refused_and_nothing_written(
    placeholders: Callable[..., Result],
    tmp_path: Path,
    args: List[str],
    error: str,
) -> None:
    code, value = placeholders(*args)

    assert code == 1
    assert value["error"] == error
    assert sorted(p.name for p in tmp_path.iterdir()) == []


def test_a_malformed_key_is_refused_without_echo(
    placeholders: Callable[..., Result], tmp_path: Path
) -> None:
    code, value = placeholders(
        "--env-file", ".env", "--keys", f"TRANSIFEX_SECRET={SENTINEL}"
    )

    assert code == 1
    assert value == {"error": "not a Transifex key"}
    assert not (tmp_path / ".env").exists()


def test_a_key_given_twice_is_added_once(
    placeholders: Callable[..., Result], tmp_path: Path
) -> None:
    code, value = placeholders(
        "--env-file", ".env", "--keys", "TRANSIFEX_TOKEN", "TRANSIFEX_TOKEN"
    )

    assert code == 0
    assert value["added"] == ["TRANSIFEX_TOKEN"]
    assert (tmp_path / ".env").read_text(encoding="utf-8").count(
        "TRANSIFEX_TOKEN="
    ) == 1


def test_an_env_prefix_that_covers_the_bare_secret_refuses_it(
    placeholders: Callable[..., Result], tmp_path: Path
) -> None:
    code, value = placeholders(
        "--env-file", ".env", "--keys", "TRANSIFEX_SECRET", "--env-prefix", "TRANSIFEX_"
    )

    assert code == 1
    assert value["error"] == "public-prefix"
    assert not (tmp_path / ".env").exists()


def test_a_symlinked_env_file_is_refused(
    placeholders: Callable[..., Result], tmp_path: Path
) -> None:
    if sys.platform == "win32":
        pytest.skip("needs symlinks")
    (tmp_path / "app.js").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / ".env").symlink_to("app.js")

    code, value = placeholders("--env-file", ".env", "--keys", "TRANSIFEX_TOKEN")

    assert code == 1
    assert value["error"] == "cannot be written"
    assert (tmp_path / "app.js").read_text(encoding="utf-8") == "x = 1\n"


# -- as a child process -------------------------------------------------------


def test_no_value_or_length_reaches_stdout_or_stderr(tmp_path: Path) -> None:
    _write(tmp_path, "settings.py", f'TRANSIFEX_SECRET = "{SENTINEL}"\n')
    _write(tmp_path, ".env", f"TRANSIFEX_SECRET={SENTINEL}\n")
    _write(tmp_path, "src/i18n.js", f'tx.init({{ secret: "{SENTINEL}" }});\n')
    env = dict(os.environ, TXFAKE_NATIVE_SECRET=SENTINEL)
    proc = subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), "literals", "--files"]
        + ["settings.py", ".env", "src/i18n.js"],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=30,
        check=False,
    )
    seen = proc.stdout + proc.stderr

    assert proc.returncode == 0, seen
    assert SENTINEL[7:] not in seen
    assert str(len(SENTINEL)) not in seen
    assert [row["key"] for row in json.loads(proc.stdout)["literals"]] == [
        "TRANSIFEX_SECRET",
        "secret",
    ]


def test_add_placeholders_keeps_every_value_where_it_was(tmp_path: Path) -> None:
    _write(tmp_path, "settings.py", f'TRANSIFEX_SECRET = "{SENTINEL}"\n')
    _write(tmp_path, ".env", f"OTHER={SENTINEL}\n")
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    proc = subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), "add-placeholders"]
        + ["--env-file", ".env", "--keys", "TRANSIFEX_TOKEN", "TRANSIFEX_SECRET"],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=dict(os.environ, TXFAKE_NATIVE_SECRET=SENTINEL),
        timeout=30,
        check=False,
    )
    seen = proc.stdout + proc.stderr

    assert proc.returncode == 0, seen
    assert SENTINEL[7:] not in seen
    assert str(len(SENTINEL)) not in seen
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(before)
    assert (tmp_path / "settings.py").read_bytes() == before["settings.py"]
    after = (tmp_path / ".env").read_bytes()
    assert after.startswith(before[".env"])
    assert after.count(SENTINEL[7:].encode()) == 1


def test_no_network_or_process_module_is_imported() -> None:
    imported: Set[str] = set()
    for node in ast.walk(ast.parse(SCRIPT.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])

    assert not imported & {"socket", "urllib", "http", "ssl", "subprocess", "asyncio"}
