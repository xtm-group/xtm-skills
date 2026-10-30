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
import time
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
JS_IMPORT = 'import { tx } from "@transifex/native";\n'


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


def test_a_secret_beside_a_token_in_an_init_call_counts_and_the_token_does_not(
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
        tmp_path,
        "src/i18n.js",
        f'{JS_IMPORT}tx.init({{ token: "a", "secret": "{SENTINEL}" }});\n',
    )

    # an `init(` that names no token is some other library's
    assert _found(literals("shop/apps.py", "src/i18n.js")) == [
        ("shop/apps.py", 2, "secret"),
        ("src/i18n.js", 2, "secret"),
    ]


def test_a_secret_in_an_sdk_call_over_several_lines_counts(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    _write(
        tmp_path,
        "src/i18n.js",
        f'{JS_IMPORT}tx.init({{\n  token: "{SENTINEL}",\n  secret: "{SENTINEL}",\n}});\n',
    )
    _write(
        tmp_path,
        "tools/push.js",
        'import { createNativeInstance } from "@transifex/native";\n'
        "const options = {\n"
        f"  'secret': '{SENTINEL}',\n"
        "};\n"
        "const tx = createNativeInstance(options);\n",
    )
    _write(
        tmp_path,
        "shop/apps.py",
        "from transifex.native import init\n"
        f'init(\n    token="{SENTINEL}",\n    secret="{SENTINEL}",\n)\n',
    )

    _write(
        tmp_path,
        "src/push.js",
        "// don't commit the secret: read it from the environment\n"
        "const tx = createNativeInstance({\n"
        "  // the CLI's token, which is public\n"
        "  token: process.env.TX_TOKEN,\n"
        f"  secret: '{SENTINEL}',\n"
        "});\n",
    )

    assert _found(
        literals("src/i18n.js", "tools/push.js", "shop/apps.py", "src/push.js")
    ) == [
        ("src/i18n.js", 4, "secret"),
        ("tools/push.js", 3, "secret"),
        ("shop/apps.py", 4, "secret"),
        ("src/push.js", 5, "secret"),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "import * as Sentry from '@sentry/node';\n"
        "Sentry.init({ dsn: process.env.DSN });\n"
        f"app.use(session({{ secret: '{SENTINEL}' }}));\n",
        "i18n.use(initReactI18next).init({ lng: 'en' });\n"
        f"const jwt = {{ secret: '{SENTINEL}' }};\n",
        f'sentry_sdk.init(dsn=DSN)\nhmac_check(secret="{SENTINEL}")\n',
        f'function init() {{}}\nconst cfg = {{ secret: "{SENTINEL}" }};\n',
        "passport.init({ strategy: 'local' });\n"
        "const opts = { token: req.headers.authorization };\n"
        f"app.use(session({{ secret: '{SENTINEL}' }}));\n",
        f"{JS_IMPORT}tx.init({{ token: process.env.TX_TOKEN }});\n"
        f"app.use(session({{ secret: '{SENTINEL}' }}));\n",
        "# Pushes strings to Transifex later\n"
        "app.init()\n"
        f'SESSION = dict(secret="{SENTINEL}")\n',
        f'{JS_IMPORT}tx.init({{ secret: "{SENTINEL}" }});\n',
    ],
)
def test_a_secret_outside_an_sdk_call_does_not_count(
    literals: Callable[..., Result], tmp_path: Path, text: str
) -> None:
    _write(tmp_path, "src/server.js", text)

    assert _found(literals("src/server.js")) == []


@pytest.mark.parametrize(
    "text, line",
    [
        (
            "import { tx } from './i18n';\n"
            "tx.init({\n"
            "  token: process.env.TOKEN,\n"
            f"  secret: '{SENTINEL}',\n"
            "});\n",
            4,
        ),
        (f'from .i18n import init\ninit(token=TOKEN, secret="{SENTINEL}")\n', 2),
    ],
)
def test_an_init_given_a_token_and_a_secret_counts_without_naming_transifex(
    literals: Callable[..., Result], tmp_path: Path, text: str, line: int
) -> None:
    # the SDK imported through the app's own module: no Transifex name in sight
    _write(tmp_path, "src/main.js", text)

    assert _found(literals("src/main.js")) == [("src/main.js", line, "secret")]


@pytest.mark.parametrize(
    "text, rows",
    [
        (
            f'export const APP_TRANSIFEX_SECRET =\n  "{SENTINEL}";\n',
            [(1, "APP_TRANSIFEX_SECRET")],
        ),
        (
            f'APP_TRANSIFEX_SECRET: Final[str] = (\n    "{SENTINEL}"\n)\n',
            [(1, "APP_TRANSIFEX_SECRET")],
        ),
        (f'TRANSIFEX_SECRET = (\n    "{SENTINEL}"\n)\n', [(1, "TRANSIFEX_SECRET")]),
        (f'TRANSIFEX_SECRET = \\\n    "{SENTINEL}"\n', [(1, "TRANSIFEX_SECRET")]),
        (f'TRANSIFEX_SECRET = ("{SENTINEL}")\n', [(1, "TRANSIFEX_SECRET")]),
        (
            f'const env = {{\n  TRANSIFEX_SECRET:\n    "{SENTINEL}",\n}};\n',
            [(2, "TRANSIFEX_SECRET")],
        ),
        (
            f'A_TRANSIFEX_SECRET = (\r\n    "{SENTINEL}"\r\n)\r\n'
            f'B_TRANSIFEX_SECRET = "{SENTINEL}"\r\n',
            [(1, "A_TRANSIFEX_SECRET"), (4, "B_TRANSIFEX_SECRET")],
        ),
        (
            f'A_TRANSIFEX_SECRET = (\r    "{SENTINEL}"\r)\r'
            f'B_TRANSIFEX_SECRET = "{SENTINEL}"\r',
            [(1, "A_TRANSIFEX_SECRET"), (4, "B_TRANSIFEX_SECRET")],
        ),
        (
            "from transifex.native import init\n"
            f'init(\n    TOKEN,\n    secret=(\n        "{SENTINEL}"\n    ),\n)\n',
            [(4, "secret")],
        ),
        (
            f'{JS_IMPORT}tx.init({{\n  token: "t",\n  secret:\n    "{SENTINEL}",\n}});\n',
            [(4, "secret")],
        ),
    ],
)
def test_a_value_a_formatter_moved_to_the_next_line_counts_on_the_names_line(
    literals: Callable[..., Result],
    tmp_path: Path,
    text: str,
    rows: List[Tuple[int, str]],
) -> None:
    (tmp_path / "config.py").write_bytes(text.encode("utf-8"))

    assert _found(literals("config.py")) == [("config.py", n, k) for n, k in rows]


@pytest.mark.parametrize(
    "text",
    [
        'TRANSIFEX_SECRET = (\n    os.environ["TRANSIFEX_SECRET"]\n)\n',
        "export const TRANSIFEX_SECRET =\n  process.env.TRANSIFEX_SECRET;\n",
        f"{JS_IMPORT}tx.init({{\n  secret:\n    `${{process.env.TX}}`,\n}});\n",
    ],
)
def test_a_read_a_formatter_moved_to_the_next_line_does_not_count(
    literals: Callable[..., Result], tmp_path: Path, text: str
) -> None:
    _write(tmp_path, "config.py", text)

    assert _found(literals("config.py")) == []


# Prettier and ruff output, as a formatter leaves these files.
_PRETTIER_JS = (
    'import { tx } from "@transifex/native";\n'
    "export const STAGING_APP_TRANSIFEX_SECRET =\n"
    f'  "{SENTINEL}";\n'
    "export function setup() {\n"
    '  if (process.env.NODE_ENV !== "production") {\n'
    "    tx.init({\n"
    "      token: process.env.TOKEN,\n"
    f'      secret: "{SENTINEL}",\n'
    "    });\n"
    "  }\n"
    "}\n"
    "const config = {\n"
    "  transifex: {\n"
    "    native: {\n"
    "      staging: {\n"
    f'        TRANSIFEX_SECRET: "{SENTINEL}",\n'
    "      },\n"
    "    },\n"
    "  },\n"
    "};\n"
)
_PRETTIER_TS = (
    "export const APP_TRANSIFEX_SECRET =\n"
    f'  "{SENTINEL}";\n'
    "export function setup() {\n"
    f'  const TRANSIFEX_SECRET: string = "{SENTINEL}";\n'
    "  createNativeInstance({\n"
    '    token: "t",\n'
    f'    secret: "{SENTINEL}",\n'
    "    cache: undefined,\n"
    "  });\n"
    "}\n"
)
_RUFF_PY = (
    "import sentry_sdk\n"
    "from transifex.native import init\n"
    "\n"
    "PROJECT_STAGING_TRANSIFEX_SECRET: Final[str] = (\n"
    f'    "{SENTINEL}"\n'
    ")\n"
    "\n"
    "\n"
    "def setup():\n"
    "    if DEBUG:\n"
    "        init(\n"
    "            TRANSIFEX_TOKEN,\n"
    "            LANGUAGES,\n"
    f'            secret="{SENTINEL}",\n'
    '            cds_host="https://cds.example",\n'
    "        )\n"
    "        TRANSIFEX_SECRET = (\n"
    f'            "{SENTINEL}{SENTINEL}"\n'
    "        )\n"
)


@pytest.mark.parametrize(
    "rel, text, rows",
    [
        (
            "src/setup.js",
            _PRETTIER_JS,
            [
                (2, "STAGING_APP_TRANSIFEX_SECRET"),
                (8, "secret"),
                (16, "TRANSIFEX_SECRET"),
            ],
        ),
        (
            "src/setup.ts",
            _PRETTIER_TS,
            [(1, "APP_TRANSIFEX_SECRET"), (4, "TRANSIFEX_SECRET"), (7, "secret")],
        ),
        (
            "settings.py",
            _RUFF_PY,
            [
                (4, "PROJECT_STAGING_TRANSIFEX_SECRET"),
                (14, "secret"),
                (17, "TRANSIFEX_SECRET"),
            ],
        ),
    ],
)
def test_every_literal_in_a_formatted_file_counts(
    literals: Callable[..., Result],
    tmp_path: Path,
    rel: str,
    text: str,
    rows: List[Tuple[int, str]],
) -> None:
    _write(tmp_path, rel, text)

    assert _found(literals(rel)) == [(rel, n, k) for n, k in rows]


def test_one_literal_two_patterns_find_gives_one_row(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    # the assignment and the script form both match at the name
    _write(
        tmp_path,
        "package.json",
        "{\n"
        '  "scripts": {\n'
        f'    "push": "APP_TRANSIFEX_SECRET=\'{SENTINEL}\' txjs-cli push"\n'
        "  }\n"
        "}\n",
    )

    assert _found(literals("package.json")) == [
        ("package.json", 3, "APP_TRANSIFEX_SECRET")
    ]


@pytest.mark.parametrize(
    "text",
    [
        f'TRANSIFEX_SECRET: str = "{SENTINEL}"\n',
        f'TRANSIFEX_SECRET: Final[str] = "{SENTINEL}"\n',
        f'export const TRANSIFEX_SECRET: string = "{SENTINEL}";\n',
        f'TRANSIFEX_SECRET = """{SENTINEL}"""\n',
        f"TRANSIFEX_SECRET = '''{SENTINEL}'''\n",
        f'os.environ["TRANSIFEX_SECRET"] = "{SENTINEL}"\n',
        f"process.env['TRANSIFEX_SECRET'] = '{SENTINEL}';\n",
        f'ENV["TRANSIFEX_SECRET"] = "{SENTINEL}"\n',
        f'TRANSIFEX_SECRET = r"{SENTINEL}"\n',
        f"TRANSIFEX_SECRET = b'{SENTINEL}'\n",
        f'TRANSIFEX_SECRET = f"{SENTINEL}"\n',
        f"TRANSIFEX_SECRET = `{SENTINEL}${{suffix}}`;\n",
    ],
)
def test_annotated_indexed_tripled_and_prefixed_assignments_count(
    literals: Callable[..., Result], tmp_path: Path, text: str
) -> None:
    _write(tmp_path, "config.py", text)

    assert _found(literals("config.py")) == [("config.py", 1, "TRANSIFEX_SECRET")]


@pytest.mark.parametrize(
    "line, key",
    [
        (
            f'"push": "TRANSIFEX_SECRET={SENTINEL} txjs-cli push src"',
            "TRANSIFEX_SECRET",
        ),
        (f'"push": "txjs-cli push src --secret={SENTINEL}"', "secret"),
        (f'"push": "txjs-cli push src --secret {SENTINEL} --token=a"', "secret"),
        (f'"push": "txjs-cli push src --secret=\'{SENTINEL}\'"', "secret"),
        (
            f'"push": "cross-env APP_TRANSIFEX_SECRET=\\"{SENTINEL}\\" txjs-cli push"',
            "APP_TRANSIFEX_SECRET",
        ),
    ],
)
def test_a_secret_in_a_package_json_script_counts(
    literals: Callable[..., Result], tmp_path: Path, line: str, key: str
) -> None:
    _write(tmp_path, "package.json", f'{{\n  "scripts": {{\n    {line}\n  }}\n}}\n')

    assert _found(literals("package.json")) == [("package.json", 3, key)]


@pytest.mark.parametrize(
    "line",
    [
        '"push": "TRANSIFEX_SECRET=$TX_SECRET txjs-cli push src"',
        '"push": "txjs-cli push src --secret=${TRANSIFEX_SECRET}"',
        '"push": "txjs-cli push src --secret \\"$TRANSIFEX_SECRET\\""',
        '"push": "txjs-cli push src --secret=%TRANSIFEX_SECRET%"',
        '"push": "txjs-cli push src --secret="',
        '"push": "txjs-cli push src --secret --token=a"',
        '"push": "txjs-cli push src --secret-file=keys.txt"',
    ],
)
def test_an_env_read_in_a_package_json_script_does_not_count(
    literals: Callable[..., Result], tmp_path: Path, line: str
) -> None:
    _write(tmp_path, "package.json", f'{{\n  "scripts": {{\n    {line}\n  }}\n}}\n')

    assert _found(literals("package.json")) == []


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
        ("settings.py", 'TRANSIFEX_SECRET = """"""\nTRANSIFEX_SECRET = f""\n'),
        ("settings.py", "TRANSIFEX_SECRET = f\"{os.environ['TX']}\"\n"),
        ("src/env.js", "const TRANSIFEX_SECRET = `${process.env.TX}`;\n"),
        ("src/i18n.js", "tx.init({\n  secret: `${process.env.TX}`,\n});\n"),
        ("settings.py", 'if os.environ["TRANSIFEX_SECRET"] == "x":\n    pass\n'),
        ("settings.py", 'TRANSIFEX_SECRET: str = os.environ["TRANSIFEX_SECRET"]\n'),
        ("src/env.js", 'const env = { TRANSIFEX_SECRET: read("a"), other: "b" };\n'),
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
    _write(tmp_path, "config/app.env", f"TRANSIFEX_SECRET={SENTINEL}\n")
    (tmp_path / "big.js").write_bytes(
        b"// pad\n" * (2 * 1024 * 1024 // 7)
        + f'TRANSIFEX_TOKEN = "{SENTINEL}"\n'.encode()
    )
    (tmp_path / "bad.js").write_bytes(b"\x80\x00 not text\n")
    (tmp_path / "folder").mkdir()
    read: List[str] = []
    real = textfile.read_text

    def spy(path: Any, declared: Any = None) -> Tuple[str, str]:
        read.append(Path(path).name)
        return real(path, declared)

    monkeypatch.setattr(native_env, "read_text", spy)

    code, value = literals(
        ".env.local",
        "config/.env",
        "config/app.env",
        "big.js",
        "bad.js",
        "folder",
        "missing.js",
    )

    assert code == 0
    assert value["literals"] == []
    assert value["skipped"] == [
        {"file": ".env.local", "reason": "env-file"},
        {"file": "config/.env", "reason": "env-file"},
        {"file": "config/app.env", "reason": "env-file"},
        {"file": "big.js", "reason": "too-large"},
        {"file": "bad.js", "reason": "not-text"},
        {"file": "folder", "reason": "cannot-be-read"},
        {"file": "missing.js", "reason": "cannot-be-read"},
    ]
    # a file no one checked may hold a literal; an env file is never opened
    assert value["files"] == ["big.js", "bad.js", "folder", "missing.js"]
    assert not {".env.local", ".env", "app.env", "big.js"} & set(read)


def test_a_symlink_to_an_env_file_and_an_upper_case_env_name_are_skipped_unread(
    literals: Callable[..., Result],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if sys.platform == "win32":
        pytest.skip("needs symlinks")
    _write(tmp_path, "config/app.env", f"TRANSIFEX_SECRET={SENTINEL}\n")
    _write(tmp_path, "config/APP.ENV", f"TRANSIFEX_SECRET={SENTINEL}\n")
    (tmp_path / "settings.js").symlink_to("config/app.env")
    read: List[str] = []
    real = textfile.read_text

    def spy(path: Any, declared: Any = None) -> Tuple[str, str]:
        read.append(Path(path).name)
        return real(path, declared)

    monkeypatch.setattr(native_env, "read_text", spy)

    code, value = literals("settings.js", "config/APP.ENV")

    assert code == 0
    assert value["literals"] == []
    assert value["skipped"] == [
        {"file": "settings.js", "reason": "env-file"},
        {"file": "config/APP.ENV", "reason": "env-file"},
    ]
    assert read == []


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
    assert value["files"] == ["settings.py"]


def test_every_file_with_a_literal_is_named_past_the_row_cap(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    _write(
        tmp_path,
        "settings.py",
        "".join(f'TRANSIFEX_SECRET = "{SENTINEL}"\n' for _ in range(20)),
    )
    _write(
        tmp_path,
        "src/i18n.js",
        f'{JS_IMPORT}tx.init({{ token: "t", secret: "{SENTINEL}" }});\n',
    )
    _write(tmp_path, "src/clean.js", "const a = 1;\n")
    names = [f"src/feature-{n:02}/config.js" for n in range(30)]
    for name in names:
        _write(tmp_path, name, f'export const TRANSIFEX_SECRET = "{SENTINEL}";\n')

    code, value = literals("settings.py", "src/i18n.js", "src/clean.js", *names)

    assert code == 0
    assert len(value["literals"]) == 20
    assert value["literals_more"] == 31
    assert value["files"] == ["settings.py", "src/i18n.js", *names]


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


@pytest.mark.parametrize("key", [f"TRANSIFEX_SECRET={SENTINEL}", SENTINEL])
def test_a_key_that_is_not_a_transifex_name_is_refused_without_echo(
    placeholders: Callable[..., Result], tmp_path: Path, key: str
) -> None:
    # a pasted value may look like a name, so no refused key is echoed
    code, value = placeholders("--env-file", ".env", "--keys", key)

    assert code == 1
    assert value == {"error": "not a Transifex key"}
    assert not (tmp_path / ".env").exists()


def test_a_token_whose_name_holds_secret_is_not_refused_as_a_secret(
    placeholders: Callable[..., Result], tmp_path: Path
) -> None:
    code, value = placeholders(
        "--env-file", ".env", "--keys", "VITE_MYSECRET_TRANSIFEX_TOKEN"
    )

    assert code == 0
    assert value["added"] == ["VITE_MYSECRET_TRANSIFEX_TOKEN"]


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


def test_an_env_file_named_with_an_env_suffix_is_accepted(
    placeholders: Callable[..., Result], tmp_path: Path
) -> None:
    (tmp_path / "config").mkdir()

    code, value = placeholders(
        "--env-file", "config/app.env", "--keys", "TRANSIFEX_SECRET"
    )

    assert code == 0
    assert value == {"added": ["TRANSIFEX_SECRET"], "skipped": [], "created": True}
    assert (tmp_path / "config" / "app.env").read_text(encoding="utf-8") == (
        f"{SECRET_COMMENT}\nTRANSIFEX_SECRET=\n"
    )


def test_an_upper_case_env_suffix_is_accepted_as_in_literals(
    placeholders: Callable[..., Result], tmp_path: Path
) -> None:
    code, value = placeholders("--env-file", "APP.ENV", "--keys", "TRANSIFEX_TOKEN")

    assert code == 0
    assert value == {"added": ["TRANSIFEX_TOKEN"], "skipped": [], "created": True}
    assert (tmp_path / "APP.ENV").is_file()


@pytest.mark.parametrize(
    "name", ["app.env.js", "appenv", "env", "server.pem", "id_rsa", "app.env/x"]
)
def test_a_name_that_only_holds_env_is_not_an_env_file(
    placeholders: Callable[..., Result], tmp_path: Path, name: str
) -> None:
    code, value = placeholders("--env-file", name, "--keys", "TRANSIFEX_TOKEN")

    assert code == 1
    assert value == {"error": "not an env file", "file": name}
    assert not (tmp_path / name).exists()


def test_a_read_only_env_file_cannot_be_written(
    placeholders: Callable[..., Result], tmp_path: Path
) -> None:
    if getattr(os, "geteuid", lambda: 1)() == 0:
        pytest.skip("root writes read-only files")
    env = tmp_path / ".env"
    env.write_bytes(b"A=1\n")
    env.chmod(0o444)

    try:
        code, value = placeholders("--env-file", ".env", "--keys", "TRANSIFEX_TOKEN")
    finally:
        env.chmod(0o644)

    assert code == 1
    assert value == {"error": "cannot be written", "file": ".env"}
    assert env.read_bytes() == b"A=1\n"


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


def test_an_env_file_swapped_for_a_symlink_after_the_check_is_not_followed(
    placeholders: Callable[..., Result],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not hasattr(os, "O_NOFOLLOW"):
        pytest.skip("needs O_NOFOLLOW")
    (tmp_path / "app.js").write_text("x = 1\n", encoding="utf-8")
    env = tmp_path / ".env"
    env.write_bytes(b"A=1\n")
    read_bytes = Path.read_bytes

    def swap(path: Path) -> bytes:
        data = read_bytes(path)
        path.unlink()
        path.symlink_to("app.js")
        return data

    monkeypatch.setattr(Path, "read_bytes", swap)

    code, value = placeholders("--env-file", ".env", "--keys", "TRANSIFEX_TOKEN")

    assert code == 1
    assert value == {"error": "cannot be written", "file": ".env"}
    assert (tmp_path / "app.js").read_text(encoding="utf-8") == "x = 1\n"


# -- as a child process -------------------------------------------------------


def test_no_value_or_length_reaches_stdout_or_stderr(tmp_path: Path) -> None:
    _write(tmp_path, "settings.py", f'TRANSIFEX_SECRET = "{SENTINEL}"\n')
    _write(tmp_path, ".env", f"TRANSIFEX_SECRET={SENTINEL}\n")
    _write(
        tmp_path,
        "src/i18n.js",
        f'{JS_IMPORT}tx.init({{ token: "t", secret: "{SENTINEL}" }});\n',
    )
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


# -- comments, decoding and speed ---------------------------------------------


def test_a_stray_byte_never_hides_a_literal(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    (tmp_path / "app.js").write_bytes(
        b"// caf\xe9\n" + f'const TRANSIFEX_SECRET = "{SENTINEL}";\n'.encode()
    )

    assert _found(literals("app.js")) == [("app.js", 2, "TRANSIFEX_SECRET")]


def test_a_typed_options_object_counts(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    _write(
        tmp_path,
        "src/push.ts",
        'import { createNativeInstance } from "@transifex/native";\n'
        f'const opts: NativeOptions = {{ token: T, secret: "{SENTINEL}" }};\n'
        "const tx = createNativeInstance(opts);\n",
    )

    assert _found(literals("src/push.ts")) == [("src/push.ts", 2, "secret")]


def test_a_bare_name_never_assigned_gives_no_row(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    _write(
        tmp_path,
        "src/push.js",
        "const tx = createNativeInstance(opts);\n"
        f'session({{ secret: "{SENTINEL}" }});\n',
    )

    assert _found(literals("src/push.js")) == []


@pytest.mark.parametrize(
    "call", ["Sentry.init({ dsn: D, tokenizer: t, ", "auth.init({ tokenUrl: u, "]
)
def test_a_word_holding_token_is_not_a_token(
    literals: Callable[..., Result], tmp_path: Path, call: str
) -> None:
    _write(tmp_path, "src/app.js", f'{call}secret: "{SENTINEL}" }});\n')

    assert _found(literals("src/app.js")) == []


@pytest.mark.parametrize(
    "rel, text, rows",
    [
        (
            "src/i18n.js",
            f'tx.init({{\n  token: TOKEN, // see docs :)\n  secret: "{SENTINEL}",\n}});\n',
            [(3, "secret")],
        ),
        (
            "shop/apps.py",
            f'init(\n    TRANSIFEX_TOKEN,  # step 1)\n    secret="{SENTINEL}",\n)\n',
            [(3, "secret")],
        ),
        (
            "src/i18n.js",
            "tx.init({ token: T, // see (1\n});\n"
            f'app.use(session({{ secret: "{SENTINEL}" }}));\n',
            [],
        ),
        (
            "src/i18n.js",
            f'tx.init({{ token: T, /* ) */ secret: "{SENTINEL}" }});\n',
            [(1, "secret")],
        ),
        (
            "src/i18n.js",
            f'tx.init({{ token: T, note: "a\\"b(", secret: "{SENTINEL}" }});\n'
            f'session({{ secret: "{SENTINEL}" }});\n',
            [(1, "secret")],
        ),
        (
            "dist/app.min.js",
            f's.replace(/"/g,"");tx.init({{token:T,secret:"{SENTINEL}"}});\n',
            [(1, "secret")],
        ),
    ],
    ids=[
        "js-comment-close",
        "py-comment-close",
        "js-comment-open",
        "block",
        "escape",
        "regex-quote",
    ],
)
def test_a_bracket_in_a_comment_or_string_does_not_count(
    literals: Callable[..., Result],
    tmp_path: Path,
    rel: str,
    text: str,
    rows: List[Tuple[int, str]],
) -> None:
    _write(tmp_path, rel, text)

    assert _found(literals(rel)) == [(rel, n, k) for n, k in rows]


@pytest.mark.parametrize(
    "unit",
    [
        "x.init((;",
        "n.init(e);",
        "n.init(v{});",
        "e={{token:1}};n.init(e);",
        "e={{a:1}};n.init(e);",
        "a:",
    ],
)
def test_a_2_mb_file_of_calls_is_checked_in_under_10_seconds(
    literals: Callable[..., Result], tmp_path: Path, unit: str
) -> None:
    count = 2 * 1024 * 1024 // len(unit) - 1
    # `{}` takes a new name per call, so no lookup is cached; `e` is one name
    # that every call passes
    (tmp_path / "gen.js").write_text("".join(unit.format(i) for i in range(count)))
    started = time.monotonic()

    assert _found(literals("gen.js")) == []
    assert time.monotonic() - started < 10


def test_a_file_that_fails_after_its_check_cannot_be_read(
    literals: Callable[..., Result],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write(tmp_path, "a.js", "x\n")
    _write(tmp_path, "b.js", "x\n")
    real_stat = Path.stat

    def stat(self: Path, *args: Any, **kwargs: Any) -> Any:
        # `is_file` passes, the size check fails
        if self.name == "a.js" and not kwargs and not args:
            raise OSError("gone")
        return real_stat(self, *args, **kwargs)

    def read_text(path: Any, declared: Any = None) -> Tuple[str, str]:
        raise OSError("gone")

    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr(Path, "is_file", lambda self: True)
    monkeypatch.setattr(native_env, "read_text", read_text)

    code, value = literals("a.js", "b.js")

    assert code == 0
    assert value["skipped"] == [
        {"file": "a.js", "reason": "cannot-be-read"},
        {"file": "b.js", "reason": "cannot-be-read"},
    ]


def test_a_colon_line_is_a_present_key(
    placeholders: Callable[..., Result], tmp_path: Path
) -> None:
    env = tmp_path / ".env"
    env.write_bytes(b"VITE_TRANSIFEX_TOKEN: pub\n")

    code, value = placeholders("--env-file", ".env", "--keys", "VITE_TRANSIFEX_TOKEN")

    assert (code, value["skipped"]) == (0, ["VITE_TRANSIFEX_TOKEN"])
    assert env.read_bytes() == b"VITE_TRANSIFEX_TOKEN: pub\n"


def test_an_env_file_that_cannot_be_read_cannot_be_written(
    placeholders: Callable[..., Result],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / ".env").write_bytes(b"A=1\n")

    def read_bytes(self: Path) -> bytes:
        raise OSError("gone")

    monkeypatch.setattr(Path, "read_bytes", read_bytes)

    code, value = placeholders("--env-file", ".env", "--keys", "TRANSIFEX_TOKEN")

    assert (code, value) == (1, {"error": "cannot be written", "file": ".env"})


def test_an_env_file_that_is_not_utf8_is_refused_unchanged(
    placeholders: Callable[..., Result], tmp_path: Path
) -> None:
    env = tmp_path / ".env"
    env.write_bytes(b"A=\xff\n")

    code, value = placeholders("--env-file", ".env", "--keys", "TRANSIFEX_TOKEN")

    assert (code, value) == (1, {"error": "env file is not UTF-8 text", "file": ".env"})
    assert env.read_bytes() == b"A=\xff\n"


def test_nested_sdk_calls_count_each_secret_once(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    _write(
        tmp_path,
        "src/i18n.js",
        "tx.init({ token: T, cache: createNativeInstance({\n"
        f'  secret: "{SENTINEL}" }}),\n  secret: "{SENTINEL}" }});\n',
    )

    assert _found(literals("src/i18n.js")) == [
        ("src/i18n.js", 2, "secret"),
        ("src/i18n.js", 3, "secret"),
    ]


@pytest.mark.parametrize(
    "token",
    [
        "TRANSIFEX_TOKEN_PROD",
        "TX_TOKEN_V2",
        "transifexToken",
        "apiToken",
        "nativeTokens",
    ],
)
def test_a_token_named_in_any_spelling_counts(
    literals: Callable[..., Result], tmp_path: Path, token: str
) -> None:
    _write(tmp_path, "app.py", f'init({token}, ["el"], secret="{SENTINEL}")\n')

    assert _found(literals("app.py")) == [("app.py", 1, "secret")]


@pytest.mark.parametrize(
    "before",
    [
        "function setup(options: NativeOptions = {}) {}\n",
        "const a = { options: base }, b = {};\n",
        "// const options = {};\n",
    ],
    ids=["default-param", "object-key", "comment"],
)
def test_every_object_assigned_to_the_name_counts(
    literals: Callable[..., Result], tmp_path: Path, before: str
) -> None:
    _write(
        tmp_path,
        "src/push.ts",
        before
        + f'const options = {{ token: T, secret: "{SENTINEL}" }};\n'
        + "const tx = createNativeInstance(options);\n",
    )

    assert _found(literals("src/push.ts")) == [("src/push.ts", 2, "secret")]


def test_an_init_given_the_name_first_does_not_hide_the_sdk_call(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    _write(
        tmp_path,
        "src/push.js",
        f"const opts = {{ secret: '{SENTINEL}' }};\n"
        "foo.init(opts);\n"
        "const tx = createNativeInstance(opts);\n",
    )

    assert _found(literals("src/push.js")) == [("src/push.js", 1, "secret")]


@pytest.mark.parametrize(
    "rel, text, rows",
    [
        (
            "src/i18n.js",
            "// call tx.init(token) once at boot\n"
            "tx.init({ token: process.env.T });\n"
            f'app.use(session({{ secret: "{SENTINEL}" }}));\n',
            [],
        ),
        (
            "src/i18n.js",
            "tx.init({\n  token: T,\n  ok: /^(?:[a-z]+:)?\\/\\//i.test(u),\n"
            f'  secret: "{SENTINEL}",\n}});\n',
            [(4, "secret")],
        ),
        (
            "app.py",
            'init(\n    TRANSIFEX_TOKEN,\n    note="""see #12 (open\nissue""",\n'
            f'    secret="{SENTINEL}",\n)\n',
            [(5, "secret")],
        ),
        (
            "src/i18n.js",
            "const strip = (s) => s.replace(/\\/*$/, '');\n"
            f"const tx = createNativeInstance({{ token: 't', secret: '{SENTINEL}' }});\n",
            [(2, "secret")],
        ),
        (
            "src/i18n.js",
            "const p = s.replace(/^\\/*/, '');\n"
            f"createNativeInstance({{ token: T, secret: '{SENTINEL}' }});\n"
            "/** Strips the path. */\n",
            [(2, "secret")],
        ),
        (
            "src/i18n.js",
            "const glob = /src\\/*.js/;\n"
            f"createNativeInstance({{ token: T, secret: '{SENTINEL}' }});\n"
            "/** Matches the sources. */\n",
            [(2, "secret")],
        ),
    ],
    ids=[
        "commented-call",
        "js-regex-slashes",
        "py-triple-quote",
        "js-regex-star",
        "js-regex-star-then-comment",
        "js-glob-star-then-comment",
    ],
)
def test_comment_marks_in_code_and_calls_in_comments(
    literals: Callable[..., Result],
    tmp_path: Path,
    rel: str,
    text: str,
    rows: List[Tuple[int, str]],
) -> None:
    _write(tmp_path, rel, text)

    assert _found(literals(rel)) == [(rel, n, k) for n, k in rows]


def test_utf16_with_no_bom_is_binary_and_not_read(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    (tmp_path / "u16.js").write_bytes(
        f'createNativeInstance({{token: "t", secret: "{SENTINEL}"}})\n'.encode(
            "utf-16-le"
        )
    )

    code, value = literals("u16.js")

    assert code == 0
    assert value["skipped"] == [{"file": "u16.js", "reason": "not-text"}]
    assert value["files"] == ["u16.js"]


def test_a_code_file_under_an_env_folder_is_named_in_files(
    literals: Callable[..., Result], tmp_path: Path
) -> None:
    _write(tmp_path, ".envs/config.js", f'TRANSIFEX_SECRET = "{SENTINEL}"\n')

    code, value = literals(".envs/config.js")

    assert code == 0
    assert value["skipped"] == [{"file": ".envs/config.js", "reason": "env-file"}]
    assert value["files"] == [".envs/config.js"]
