"""Check that the plugin manifest and MCP header identify the same release."""

import argparse
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEMVER = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args()
    manifest = json.loads((ROOT / "plugin/.claude-plugin/plugin.json").read_text())
    mcp = json.loads((ROOT / "plugin/.mcp.json").read_text())
    version = manifest["version"]
    if not isinstance(version, str) or not SEMVER.fullmatch(version):
        raise SystemExit("Plugin version must be a final semantic version, e.g. 1.2.3")
    expected = f"{manifest['name']}/{version}"
    actual = mcp["mcpServers"]["transifex"]["headers"]["X-Transifex-Plugin"]
    if actual != expected:
        raise SystemExit(f"MCP header must be {expected!r}; got {actual!r}")
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    print(f"Release v{version} at {commit}; MCP header matches")
    if args.github_output:
        with args.github_output.open("a") as output:
            output.write(f"version={version}\ncommit={commit}\n")


if __name__ == "__main__":
    main()
