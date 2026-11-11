"""The plugin's Transifex MCP server declaration.

The declaration offers interactive sign-in: it holds no credential and no
variable reference, because any configured `Authorization` header turns
sign-in off in the host. Its one header is the plugin marker.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

PLUGIN = Path(__file__).resolve().parent.parent / "plugin"
MCP_URL = "https://mcp.transifex.ai/mcp"


def _declaration() -> Dict[str, Any]:
    data = json.loads((PLUGIN / ".mcp.json").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_declares_one_http_server_at_the_public_url_with_only_the_marker() -> None:
    servers = _declaration()["mcpServers"]
    assert list(servers) == ["transifex"]
    entry = dict(servers["transifex"])
    headers = entry.pop("headers")
    assert entry == {"type": "http", "url": MCP_URL}
    assert list(headers) == ["X-Transifex-Plugin"]


def test_manifest_points_at_the_declaration() -> None:
    manifest = json.loads(
        (PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
    )
    assert manifest["mcpServers"] == "./.mcp.json"
