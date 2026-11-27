"""Tests for the shipped-text check.

Every bad tree is built in `tmp_path` at test time; nothing is committed under
`tests/fixtures/`.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest
from checks.script_contract import check_script_output
from checks.shipped_text import ALLOWED_URLS, check_shipped_text

REPO = Path(__file__).resolve().parent.parent
PLUGIN = REPO / "plugin"
SHIPPED_TEXT_SCRIPT = REPO / "tools" / "checks" / "shipped_text.py"
MCP_URL = "https://mcp.transifex.ai/mcp"
QUOTED_ADD = (
    f"`claude mcp add --transport http -s user transifex {MCP_URL} "
    "--header 'Authorization: Bearer ${TX_TOKEN}'`"
)

Finding = Dict[str, Any]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _plugin(base: Path, files: Dict[str, str]) -> Path:
    root = base / "plugin"
    for name, text in files.items():
        _write(root / name, text)
    return root


def _findings(root: Path) -> List[Finding]:
    result = check_shipped_text(root)
    assert list(result) == ["files", "findings"]
    return list(result["findings"])


def test_real_plugin_is_clean() -> None:
    result = check_shipped_text(PLUGIN)
    assert result["findings"] == []
    assert result["files"] > 0


def test_clean_tree(tmp_path: Path) -> None:
    root = _plugin(
        tmp_path,
        {
            "skills/connect/SKILL.md": f"Sign in at {MCP_URL}.\n",
            "skills/connect/references/authorize.md": f"Run {QUOTED_ADD}.\n",
            ".mcp.json": json.dumps({"mcpServers": {"transifex": {"url": MCP_URL}}}),
        },
    )
    assert check_shipped_text(root) == {"files": 3, "findings": []}


def test_every_allowed_url_passes(tmp_path: Path) -> None:
    lines = "".join(f"- `{url}`\n" for url in ALLOWED_URLS)
    root = _plugin(tmp_path, {"skills/sync/SKILL.md": lines})
    assert _findings(root) == []


def test_url_off_the_allowlist_fails_with_path_and_line(tmp_path: Path) -> None:
    text = "# Sync\n\nRead https://example.com/guide first.\n"
    root = _plugin(tmp_path, {"skills/sync/references/guide.md": text})
    assert _findings(root) == [
        {
            "rule": "url-not-allowed",
            "path": "plugin/skills/sync/references/guide.md",
            "line": 3,
            "message": "URL not on the allowlist: https://example.com/guide",
        }
    ]


@pytest.mark.parametrize(
    "name", ["scripts/fetch.py", ".mcp.json", ".claude-plugin/plugin.json"]
)
def test_urls_outside_skill_text_are_checked(tmp_path: Path, name: str) -> None:
    root = _plugin(tmp_path, {name: '"http://mcp.example.test/mcp"\n'})
    assert [(f["rule"], f["path"]) for f in _findings(root)] == [
        ("url-not-allowed", f"plugin/{name}")
    ]


def test_a_longer_path_on_an_allowed_host_fails(tmp_path: Path) -> None:
    root = _plugin(tmp_path, {"skills/sync/SKILL.md": f"{MCP_URL}/admin\n"})
    assert [f["rule"] for f in _findings(root)] == ["url-not-allowed"]


@pytest.mark.parametrize(
    "url", ["HTTPS://wiki.example.test/page", "ws://10.0.0.5:8080/socket"]
)
def test_an_upper_case_or_websocket_url_is_checked(tmp_path: Path, url: str) -> None:
    root = _plugin(tmp_path, {"skills/sync/SKILL.md": f"See {url}\n"})
    assert [f["message"] for f in _findings(root)] == [
        f"URL not on the allowlist: {url}"
    ]


@pytest.mark.parametrize("ending", [".", ",", ";", ":", ")", "`", "'", '"'])
def test_punctuation_after_a_url_is_not_part_of_it(tmp_path: Path, ending: str) -> None:
    text = f"Create one at https://app.transifex.com/user/settings/api/{ending}\n"
    root = _plugin(tmp_path, {"skills/connect/SKILL.md": text})
    assert _findings(root) == []


def test_a_url_pattern_without_a_host_is_not_a_url(tmp_path: Path) -> None:
    text = '"""Reads `https://[user@]host[:port]/...` forms."""\n'
    root = _plugin(tmp_path, {"scripts/remote.py": text})
    assert _findings(root) == []


def test_every_url_on_a_line_is_checked(tmp_path: Path) -> None:
    text = f"{MCP_URL} or https://one.example.test and https://two.example.test\n"
    root = _plugin(tmp_path, {"skills/sync/SKILL.md": text})
    assert [f["message"] for f in _findings(root)] == [
        "URL not on the allowlist: https://one.example.test",
        "URL not on the allowlist: https://two.example.test",
    ]


@pytest.mark.parametrize(
    "header",
    [
        '--header "Authorization: Bearer ${TX_TOKEN}"',
        "--header Authorization:Bearer${TX_TOKEN}",
        "--header Authorization:Bearer$TX_TOKEN",
        "--header 'Authorization: Bearer '${TX_TOKEN}",
    ],
    ids=["double-quoted", "unquoted", "unquoted-bare", "outside-the-quotes"],
)
def test_token_header_not_single_quoted_fails(tmp_path: Path, header: str) -> None:
    text = (
        f"1. Run:\n   `claude mcp add --transport http transifex {MCP_URL} {header}`\n"
    )
    root = _plugin(tmp_path, {"skills/connect/references/authorize.md": text})
    assert _findings(root) == [
        {
            "rule": "mcp-header-quoting",
            "path": "plugin/skills/connect/references/authorize.md",
            "line": 2,
            "message": "claude mcp add sends TX_TOKEN outside single quotes",
        }
    ]


def test_an_add_command_without_the_token_passes(tmp_path: Path) -> None:
    text = f"`claude mcp add --transport http transifex {MCP_URL}`, then sign in.\n"
    root = _plugin(tmp_path, {"skills/connect/SKILL.md": text})
    assert _findings(root) == []


def test_the_token_named_after_the_command_is_not_part_of_it(
    tmp_path: Path,
) -> None:
    text = f"{QUOTED_ADD} reads `$TX_TOKEN` from where you start the host.\n"
    root = _plugin(tmp_path, {"skills/connect/SKILL.md": text})
    assert _findings(root) == []


def test_files_that_are_not_text_are_skipped(tmp_path: Path) -> None:
    root = _plugin(tmp_path, {"skills/sync/SKILL.md": f"{MCP_URL}\n"})
    cache = root / "scripts" / "__pycache__" / "fetch.cpython-39.pyc"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"\x00\xff https://example.com")
    (root / "image.png").write_bytes(b"\x89PNG\xff\xfe https://example.com")
    assert check_shipped_text(root) == {"files": 1, "findings": []}


def test_cli_prints_compact_json_and_exit_code(tmp_path: Path) -> None:
    root = _plugin(tmp_path, {"skills/sync/SKILL.md": "https://example.com\n"})
    bad = subprocess.run(
        [sys.executable, str(SHIPPED_TEXT_SCRIPT), str(root)],
        capture_output=True,
        text=True,
        cwd=REPO,
    )
    assert bad.returncode == 1
    assert bad.stdout.count("\n") == 1 and '", "' not in bad.stdout
    value = json.loads(bad.stdout)
    assert value["error"] == "findings"
    assert value["findings"][0]["rule"] == "url-not-allowed"
    assert check_script_output(bad.stdout.encode(), 1) == {"ok": True}
