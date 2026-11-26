"""Prepare local release metadata and extract reviewed release notes."""

import argparse
import datetime
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")


def notes(changelog: str, version: str) -> str:
    match = re.search(
        rf"^## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}\n(.*?)(?=^## \[|\Z)",
        changelog,
        re.MULTILINE | re.DOTALL,
    )
    if not match or not match.group(1).strip():
        raise ValueError(f"Missing or empty changelog section for {version}")
    return match.group(1).strip() + "\n"


def prepare(root: Path, version: str) -> None:
    if not VERSION.fullmatch(version):
        raise ValueError("VERSION must be a final semantic version, e.g. 1.2.3")
    manifest_path = root / "plugin/.claude-plugin/plugin.json"
    mcp_path = root / "plugin/.mcp.json"
    changelog_path = root / "CHANGELOG.md"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    mcp = json.loads(mcp_path.read_text(encoding="utf-8"))
    current = manifest["version"]
    if not VERSION.fullmatch(current) or tuple(map(int, version.split("."))) < tuple(
        map(int, current.split("."))
    ):
        # equal is allowed so the first release can use the version already set
        raise ValueError(
            f"VERSION must not be lower than the current version {current}"
        )
    headers = mcp["mcpServers"]["transifex"]["headers"]
    if headers["X-Transifex-Plugin"] != f"{manifest['name']}/{current}":
        raise ValueError("Current manifest version and MCP header do not match")
    changelog = (
        changelog_path.read_text(encoding="utf-8")
        if changelog_path.exists()
        else "# Changelog\n"
    )
    if re.search(rf"^## \[{re.escape(version)}\]", changelog, re.MULTILINE):
        raise ValueError(f"Changelog already contains {version}")
    previous = subprocess.run(
        ["git", "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*"],
        cwd=root,
        text=True,
        capture_output=True,
    )
    revision = (
        f"{previous.stdout.strip()}..HEAD" if previous.returncode == 0 else "HEAD"
    )
    commits = subprocess.check_output(
        ["git", "log", "--format=%s", revision], cwd=root, text=True
    ).splitlines()
    draft = (
        "\n".join(f"- {line}" for line in commits)
        or "- Describe the changes in this release."
    )
    section = f"\n## [{version}] - {datetime.date.today().isoformat()}\n\n{draft}\n"
    if not changelog.startswith("# Changelog\n"):
        raise ValueError("CHANGELOG.md must start with '# Changelog'")
    manifest["version"] = version
    headers["X-Transifex-Plugin"] = f"{manifest['name']}/{version}"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    mcp_path.write_text(
        json.dumps(mcp, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    changelog_path.write_text(
        "# Changelog\n"
        + section
        + "\n"
        + changelog[len("# Changelog\n") :].lstrip("\n"),
        encoding="utf-8",
    )
    print(f"Prepared {version}; review CHANGELOG.md before releasing.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "notes"])
    parser.add_argument("version")
    args = parser.parse_args()
    try:
        if args.action == "prepare":
            prepare(ROOT, args.version)
        else:
            print(
                notes(
                    (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), args.version
                ),
                end="",
            )
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
