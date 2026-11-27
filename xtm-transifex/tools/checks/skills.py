"""Skill-authoring check for the shipped plugin folder.

Dev tooling; never shipped. `check_skills` returns
`{"skills": <count>, "findings": [...]}`. The CLI follows the shipped script
contract: it prints that value as one compact JSON line, or
`{"error": "findings", ...}` and exit 1 when it has findings.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

if __package__ in (None, ""):  # run as a script: put `tools/` on the path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_SCRIPTS = Path(__file__).resolve().parents[2] / "plugin" / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from script_result import fail, ok, run  # noqa: E402

from checks.frontmatter import (  # noqa: E402
    find_h2_headings,
    find_links,
    split_frontmatter,
)

MAX_BODY_LINES = 500
MAX_DESCRIPTION = 1024
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")


def _is_reference(root: Path, path: Path) -> bool:
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return False
    return len(parts) == 4 and parts[0] == "skills" and parts[2] == "references"


def _resolve(root: Path, source: Path, target: str) -> Optional[Path]:
    """The existing file inside the plugin that `target` points to, else None."""
    if not target or _SCHEME.match(target) or target.startswith(("/", "\\")):
        return None
    local = target.split("#", 1)[0].split("?", 1)[0]
    if not local:
        return None
    candidate = Path(os.path.normpath(source.parent / local))
    try:
        candidate.relative_to(os.path.normpath(root))
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def check_skills(root: Path) -> Dict[str, Any]:
    """Check every skill folder under `root/skills` against the skill-authoring rules."""
    root = Path(root)
    findings: List[Dict[str, Any]] = []
    skills_dir = root / "skills"
    folders = (
        sorted(p for p in skills_dir.iterdir() if p.is_dir())
        if skills_dir.is_dir()
        else []
    )

    def add(
        skill: str, rule: str, file: Path, message: str, line: Optional[int] = None
    ) -> None:
        rel = file.relative_to(root).as_posix()
        finding: Dict[str, Any] = {
            "skill": skill,
            "rule": rule,
            "path": f"{root.name}/{rel}",
        }
        if line is not None:
            finding["line"] = line
        finding["message"] = message
        findings.append(finding)

    for folder in folders:
        skill = folder.name
        skill_file = folder / "SKILL.md"
        try:
            text = skill_file.read_text(encoding="utf-8-sig")
            if text.splitlines()[:1] != ["---"]:
                raise ValueError("no frontmatter: the file must start with '---'")
            meta, body, offset = split_frontmatter(text)
        except (OSError, ValueError) as error:
            add(skill, "frontmatter-invalid", skill_file, str(error))
            continue

        body_lines = len(body.splitlines())
        if body_lines > MAX_BODY_LINES:
            add(
                skill,
                "body-too-long",
                skill_file,
                f"body has {body_lines} lines, the limit is {MAX_BODY_LINES}",
            )

        if not any(h.text == "Rules" for h in find_h2_headings(body)):
            add(skill, "rules-section-missing", skill_file, "no '## Rules' heading")

        for link in find_links(body):
            if link.target.startswith("#"):
                continue
            if _resolve(root, skill_file, link.target) is None:
                add(
                    skill,
                    "link-unresolved",
                    skill_file,
                    f"link does not resolve to a file in the plugin: {link.target}",
                    link.line + offset,
                )

        description = meta.get("description")
        trimmed = description.strip() if isinstance(description, str) else ""
        if not trimmed:
            add(skill, "description-empty", skill_file, "description is empty")
        elif len(trimmed) > MAX_DESCRIPTION:
            add(
                skill,
                "description-too-long",
                skill_file,
                f"description has {len(trimmed)} code points, the limit is "
                f"{MAX_DESCRIPTION}",
            )

        if meta.get("name") != skill:
            add(
                skill,
                "name-mismatch",
                skill_file,
                f"name is {meta.get('name')!r}, the folder is {skill!r}",
            )

        references = folder / "references"
        if references.is_dir():
            for ref in sorted(references.glob("*.md")):
                try:
                    ref_text = ref.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                try:
                    _, ref_body, ref_offset = split_frontmatter(ref_text)
                except ValueError:
                    # unreadable frontmatter counts as none: scan the whole text
                    ref_body, ref_offset = ref_text, 0
                for link in find_links(ref_body):
                    found = _resolve(root, ref, link.target)
                    if (
                        found is not None
                        and found != ref
                        and _is_reference(root, found)
                    ):
                        add(
                            skill,
                            "reference-links-reference",
                            ref,
                            f"reference file links to another reference file: "
                            f"{link.target}",
                            link.line + ref_offset,
                        )

    return {"skills": len(folders), "findings": findings}


def main(argv: Optional[List[str]] = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    result = check_skills(Path(args[0] if args else "plugin"))
    if result["findings"]:
        fail("findings", **result)
    ok(result)


if __name__ == "__main__":
    run(main)
