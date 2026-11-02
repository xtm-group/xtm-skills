"""No shipped script prints the text of a file it is pointed at.

Each script that takes a path runs in a repo holding a fake token, once in an
`.env` file, once in a plain file and twice in INI text, as a section name and
as a language map, and is given that path directly. Its
output, error or not, must not hold the token.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "plugin" / "scripts"
TOKEN = "1/fake-planted-token-7c41"
CONFIG_REQUEST = {
    "source_files": [],
    "repo_source": "en",
    "repo_targets": [],
    "project": {"organization": "o", "slug": "p", "source": "en", "languages": []},
}


def _diff_request(path: str) -> str:
    diff = f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-other\n+changed\n"
    request: Dict[str, Any] = {
        "diff": diff,
        "files": None,
        "locale_files": [],
        "entries": "keep",
    }
    return json.dumps(request)


def _call(script: str, path: str) -> Tuple[str, List[str]]:
    """The stdin and arguments that hand `path` to `script`."""
    return {
        "gitapp_config.py": ("", ["files", "--file", path]),
        "inventory.py": ("", ["--tx-config", path]),
        "locale_check.py": ("", ["check", "--tx-config", path]),
        "native_env.py": ("", ["literals", "--files", path]),
        "tx_cli.py": ("", ["outcome", "--exit", "1", "--log", path]),
        "tx_config.py": (json.dumps(CONFIG_REQUEST), ["check", "--file", path]),
        "verify_changes.py": (_diff_request(path), ["check"]),
        "presence.py": ("", ["--dotenv", path, "--key", "TX_TOKEN"]),
    }[script]


SCRIPT_NAMES = [
    "gitapp_config.py",
    "inventory.py",
    "locale_check.py",
    "native_env.py",
    "presence.py",
    "tx_cli.py",
    "tx_config.py",
    "verify_changes.py",
]


def test_every_entry_point_is_covered() -> None:
    entry_points = [
        p.name for p in SCRIPTS.glob("*.py") if "__main__" in p.read_text("utf-8")
    ]
    assert sorted(entry_points) == SCRIPT_NAMES


PLANTS = {
    ".env": f"TX_TOKEN={TOKEN}\n",
    "notes.txt": f"TX_TOKEN={TOKEN}\n",
    "section.ini": f"[main]\nhost = https://h.example\n\n[{TOKEN}]\nx = 1\n",
    "langmap.ini": f"[main]\nhost = https://h.example\nlang_map = {TOKEN}\n",
}


@pytest.mark.parametrize("name", sorted(PLANTS))
@pytest.mark.parametrize("script", SCRIPT_NAMES)
def test_no_script_prints_a_planted_token(
    tmp_path: Path, name: str, script: str
) -> None:
    (tmp_path / name).write_text(PLANTS[name], encoding="utf-8")
    stdin, args = _call(script, name)
    done = subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPTS / script), *args],
        input=stdin.encode("utf-8"),
        capture_output=True,
        cwd=tmp_path,
        timeout=60,
    )
    assert TOKEN not in (done.stdout + done.stderr).decode("utf-8", "replace")
