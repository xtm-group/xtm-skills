"""Map changed paths to the specs whose eval cases they can affect.

Dev tooling; never shipped. `affected_specs(files, spec_map)` returns
`{"specs": [...], "files": <count>, "unmapped": <count>}`. The CLI takes
`--base <ref>`, runs `git diff -z --no-renames --name-only <ref>...HEAD`, reads
`evals/spec-paths.json` and prints that value as one compact JSON line.

Globs: `*` matches within one path segment, `**` matches any number of
segments (also none). Every other character matches itself: `?` and `[` are
not wildcards. Backslashes are read as `/`.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence


def _regex(pattern: str) -> "re.Pattern[str]":
    """Translate a glob into a regex over a path with `/` after every segment."""
    parts = [p for p in pattern.replace("\\", "/").split("/") if p != ""]
    out = []
    for part in parts:
        if part == "**":
            out.append(r"(?:[^/]+/)*")
        else:
            out.append(
                "[^/]*".join(re.escape(piece) for piece in part.split("*")) + "/"
            )
    return re.compile("".join(out))


def glob_match(pattern: str, path: str) -> bool:
    """True when `path` matches `pattern`; both accept `\\` or `/`."""
    parts = [p for p in path.replace("\\", "/").split("/") if p != ""]
    text = "".join(f"{p}/" for p in parts)
    return _regex(pattern).fullmatch(text) is not None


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
        ["git", "diff", "-z", "--no-renames", "--name-only", f"{base}...HEAD"],
        capture_output=True,
        check=True,
    )
    names = proc.stdout.decode("utf-8", errors="surrogateescape").split("\0")
    return [name for name in names if name]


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
