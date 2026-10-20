"""Map changed paths to the specs whose eval cases they can affect.

Dev tooling; never shipped. `affected_specs(files, spec_map)` returns
`{"specs": [...], "files": <count>, "unmapped": <count>}`. The CLI takes
`--base <ref>`, runs `git diff --name-only <ref>...HEAD`, reads
`evals/spec-paths.json` and prints that value as one compact JSON line.

Globs: `*` matches within one path segment, `**` matches any number of
segments (also none). `fnmatch` is not used because its `*` crosses `/`.
"""

from __future__ import annotations

import fnmatch
import json
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence


def _norm(path: str) -> List[str]:
    return [part for part in path.replace("\\", "/").split("/") if part != ""]


def _segment_match(pattern: str, segment: str) -> bool:
    # `*` inside one segment never sees a `/`, so fnmatch is safe here.
    # `[` is escaped so the only wildcards are `*` and `?`-free literals.
    escaped = pattern.replace("[", "[[]").replace("?", "[?]")
    return fnmatch.fnmatchcase(segment, escaped)


def _match(pattern: Sequence[str], parts: Sequence[str]) -> bool:
    if not pattern:
        return not parts
    head = pattern[0]
    if head == "**":
        return any(_match(pattern[1:], parts[i:]) for i in range(len(parts) + 1))
    if not parts:
        return False
    return _segment_match(head, parts[0]) and _match(pattern[1:], parts[1:])


def glob_match(pattern: str, path: str) -> bool:
    """True when `path` matches `pattern`; both accept `\\` or `/`."""
    return _match(_norm(pattern), _norm(path))


def affected_specs(
    files: Sequence[str], spec_map: Dict[str, List[str]]
) -> Dict[str, object]:
    specs = set()
    unmapped = 0
    for file in files:
        hits = [
            spec
            for spec, patterns in spec_map.items()
            if any(glob_match(p, file) for p in patterns)
        ]
        if hits:
            specs.update(hits)
        else:
            unmapped += 1
    return {"specs": sorted(specs), "files": len(files), "unmapped": unmapped}


def _changed_files(base: str) -> List[str]:
    proc = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return [line for line in proc.stdout.splitlines() if line.strip()]


def main(argv: Optional[List[str]] = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 or args[0] != "--base":
        sys.stderr.write("usage: affected_specs.py --base <ref>\n")
        return 2
    try:
        files = _changed_files(args[1])
        spec_map = json.loads(Path("evals/spec-paths.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, subprocess.CalledProcessError):
        sys.stdout.write(json.dumps({"error": "affected_specs failed"}) + "\n")
        return 1
    sys.stdout.write(
        json.dumps(affected_specs(files, spec_map), separators=(",", ":")) + "\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
