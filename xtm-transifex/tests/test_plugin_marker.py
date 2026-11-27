"""The marker header the plugin's MCP entry sends.

The host can't read the manifest into a header, so the value is written in
`.mcp.json` by hand and this test keeps it equal to the manifest's
`transifex/<version>`. The pattern keeps paths, variables and whitespace out of it.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import List

PLUGIN = Path(__file__).resolve().parent.parent / "plugin"
HEADER = "X-Transifex-Plugin"
# The name is fixed, not the plugin's (`xtm-transifex`): the Transifex MCP
# server reads only `transifex/x.y.z`, so a renamed plugin keeps sending it.
NAME = "transifex"
# Any other value counts as no plugin, so a version it can't read would
# silently stop the counts.
PATTERN = re.compile(r"transifex/\d{1,4}\.\d{1,4}\.\d{1,4}", re.ASCII)


def marker_problems(plugin: Path) -> List[str]:
    manifest = json.loads(
        (plugin / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
    )
    expected = f"{NAME}/{manifest['version']}"
    entry = json.loads((plugin / ".mcp.json").read_text(encoding="utf-8"))
    headers = entry["mcpServers"]["transifex"].get("headers", {})
    if list(headers) != [HEADER]:
        return [f"the only header must be {HEADER}, found {sorted(headers)}"]
    value = headers[HEADER]
    problems = []
    if value != expected:
        problems.append(f"{HEADER} is {value!r}, the manifest says {expected!r}")
    if not PATTERN.fullmatch(value):
        problems.append(f"{HEADER} {value!r} is not transifex/<x.y.z> of 1 to 4 digits")
    return problems


def _copy(tmp_path: Path) -> Path:
    (tmp_path / ".claude-plugin").mkdir()
    shutil.copy(PLUGIN / ".mcp.json", tmp_path / ".mcp.json")
    shutil.copy(
        PLUGIN / ".claude-plugin" / "plugin.json",
        tmp_path / ".claude-plugin" / "plugin.json",
    )
    return tmp_path


def test_the_plugin_sends_the_fixed_name_and_its_version() -> None:
    assert marker_problems(PLUGIN) == []


def test_a_missing_header_fails(tmp_path: Path) -> None:
    plugin = _copy(tmp_path)
    path = plugin / ".mcp.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["mcpServers"]["transifex"]["headers"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert marker_problems(plugin) == [f"the only header must be {HEADER}, found []"]


def test_a_version_bump_without_the_header_fails_naming_both(tmp_path: Path) -> None:
    plugin = _copy(tmp_path)
    path = plugin / ".claude-plugin" / "plugin.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    old = f"{NAME}/{manifest['version']}"
    manifest["version"] = "99.0.0"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    [problem] = marker_problems(plugin)
    assert old in problem
    assert f"{NAME}/99.0.0" in problem


def test_the_pattern_refuses_what_the_server_ignores() -> None:
    assert PATTERN.fullmatch("transifex/0.1.0")
    assert PATTERN.fullmatch("transifex/2026.10.9999")
    assert not PATTERN.fullmatch("transifex/1.0.12345")
    assert not PATTERN.fullmatch("other/0.1.0")
    assert not PATTERN.fullmatch("transifex/\u0661.\u0660.\u0660")
    assert not PATTERN.fullmatch("transifex/0.1.0\n")
    assert not PATTERN.fullmatch("transifex/0.2.0-rc1")
    assert not PATTERN.fullmatch("transifex/${VERSION}")
    assert not PATTERN.fullmatch("Transifex/1.0.0")
    assert not PATTERN.fullmatch(" transifex/1.0.0")
    assert not PATTERN.fullmatch("transifex/1.0")
