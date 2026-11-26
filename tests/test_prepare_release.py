import json
import subprocess
from pathlib import Path

import pytest
from prepare_release import notes, prepare


def test_prepare_and_extract_notes(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    manifest = tmp_path / "plugin/.claude-plugin/plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"name": "transifex", "version": "1.0.0"}))
    mcp = tmp_path / "plugin/.mcp.json"
    mcp.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "transifex": {"headers": {"X-Transifex-Plugin": "transifex/1.0.0"}}
                }
            }
        )
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "--allow-empty",
            "-qm",
            "Fix translator instructions",
        ],
        check=True,
    )
    prepare(tmp_path, "1.0.1")
    assert json.loads(manifest.read_text())["version"] == "1.0.1"
    assert (
        json.loads(mcp.read_text())["mcpServers"]["transifex"]["headers"][
            "X-Transifex-Plugin"
        ]
        == "transifex/1.0.1"
    )
    assert (
        notes((tmp_path / "CHANGELOG.md").read_text(), "1.0.1")
        == "- Fix translator instructions\n"
    )


@pytest.mark.parametrize("version", ["0.9.9", "1.0.1-rc1", "01.0.1"])
def test_invalid_version_does_not_write(tmp_path: Path, version: str) -> None:
    manifest = tmp_path / "plugin/.claude-plugin/plugin.json"
    manifest.parent.mkdir(parents=True)
    original = json.dumps({"name": "transifex", "version": "1.0.0"})
    manifest.write_text(original)
    (tmp_path / "plugin/.mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "transifex": {"headers": {"X-Transifex-Plugin": "transifex/1.0.0"}}
                }
            }
        )
    )
    with pytest.raises(ValueError):
        prepare(tmp_path, version)
    assert manifest.read_text() == original
    assert not (tmp_path / "CHANGELOG.md").exists()


def test_prepare_current_version_once(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    manifest = tmp_path / "plugin/.claude-plugin/plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"name": "transifex", "version": "1.0.0"}))
    (tmp_path / "plugin/.mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "transifex": {"headers": {"X-Transifex-Plugin": "transifex/1.0.0"}}
                }
            }
        )
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "--allow-empty",
            "-qm",
            "First",
        ],
        check=True,
    )
    prepare(tmp_path, "1.0.0")
    assert notes((tmp_path / "CHANGELOG.md").read_text(), "1.0.0") == "- First\n"
    with pytest.raises(ValueError, match="already contains"):
        prepare(tmp_path, "1.0.0")


def test_notes_require_matching_nonempty_section() -> None:
    with pytest.raises(ValueError):
        notes("# Changelog\n\n## [1.0.0] - 2026-01-01\n", "1.0.0")
