"""Release metadata must identify one final version across the plugin."""

import json
import sys
from pathlib import Path

import check_release_version
import pytest


def metadata(
    root: Path, version: str = "1.2.3", header: str = "transifex/1.2.3"
) -> None:
    manifest = root / "plugin/.claude-plugin/plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"name": "transifex", "version": version}))
    (root / "plugin/.mcp.json").write_text(
        json.dumps(
            {"mcpServers": {"transifex": {"headers": {"X-Transifex-Plugin": header}}}}
        )
    )


def test_release_metadata_and_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    metadata(tmp_path)
    monkeypatch.setattr(check_release_version, "ROOT", tmp_path)
    monkeypatch.setattr("subprocess.check_output", lambda *a, **k: "abc123\n")
    output = tmp_path / "output"
    monkeypatch.setattr(sys, "argv", ["check", "--github-output", str(output)])
    check_release_version.main()
    assert output.read_text() == "version=1.2.3\ncommit=abc123\n"


@pytest.mark.parametrize(
    ("version", "header"),
    [
        ("1.2.3", "transifex/1.2.2"),
        ("1.2.3-beta.1", "transifex/1.2.3-beta.1"),
        ("01.2.3", "transifex/01.2.3"),
    ],
)
def test_rejects_inconsistent_or_nonfinal_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str, header: str
) -> None:
    metadata(tmp_path, version, header)
    monkeypatch.setattr(check_release_version, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["check"])
    with pytest.raises(SystemExit):
        check_release_version.main()
