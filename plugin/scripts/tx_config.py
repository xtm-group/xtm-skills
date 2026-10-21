"""Read and check the `tx` CLI's `.tx/config`.

`parse` reads both section forms, `o:<org>:p:<project>:r:<resource>` and the
legacy `<project>.<resource>`. `check` compares a config text with the repo's
source files and languages and a project's languages, and reports problems
without changing the text. Standard library only; no network access.
"""

from __future__ import annotations

import configparser
import re
from typing import Any, Dict, List, Optional, Sequence

DEFAULT_HOST = "https://app.transifex.com"
REST_HOST = "https://rest.api.transifex.com"

_ID = re.compile(r"o:([^:]+):p:([^:]+):r:([^:]+)")
_HEADER = re.compile(r"^[ \t]*\[(.+)\]", re.MULTILINE)
# values the CLI's INI reader reads differently: comments, quotes, continuations
_MISREAD = re.compile(r"[#;\n]|\\$|^[\"'`]")


class _Parser(configparser.RawConfigParser):
    def optionxform(self, optionstr: str) -> str:
        return optionstr  # keep keys as written: `trans.pt_BR`


def parse(text: str) -> Dict[str, Any]:
    """`{"host", "main", "sections"}`; raises ValueError on text the CLI can't read."""
    # no default section: `[DEFAULT]` is a name like any other, and is refused
    parser = _Parser(strict=False, interpolation=None, default_section="\0")
    try:
        parser.read_string(text)
    except configparser.Error as exc:
        raise ValueError(f"not INI text: {exc.message}") from None
    sections = []
    for name in parser.sections():
        if name == "main":
            continue
        found = _ID.fullmatch(name)
        legacy = () if ":" in name else (None, *name.split("."))
        parts = found.groups() if found else legacy
        if len(parts) != 3:
            raise ValueError(f"section name is not a resource id: {name}")
        sections.append(
            {
                "id": name,
                "organization": parts[0],
                "project": parts[1],
                "resource": parts[2],
                "keys": dict(parser.items(name)),
            }
        )
    main = dict(parser.items("main")) if parser.has_section("main") else {}
    return {"host": main.get("host"), "main": main, "sections": sections}


def lang_map(value: str) -> Dict[str, str]:
    """`{transifex: local}`, split as the CLI splits it; raises ValueError on a bad pair."""
    pairs: Dict[str, str] = {}
    for item in value.split(",") if value.strip() else []:
        parts = [part.strip(" ") for part in item.split(":")]
        if len(parts) != 2 or not all(parts):
            raise ValueError(f"invalid language mapping: {item.strip()}")
        pairs[parts[0]] = parts[1]
    return pairs


def key(code: str) -> str:
    """The language match rule: codes match when equal ignoring case, `-` and `_`."""
    return re.sub(r"[-_]", "", code.strip()).lower()


def _normalize(path: str) -> str:
    return re.sub(r"^(\./)+", "", path.replace("\\", "/"))


def _primary(code: str) -> str:
    return re.split(r"[-_@]", code.strip())[0].lower()


def check(
    text: Optional[str],
    source_files: Sequence[str],
    repo_source: str,
    repo_targets: Sequence[str],
    project: Dict[str, Any],
) -> Dict[str, Any]:
    """The config check, for the sections of `project` (`organization`, `slug`,
    `source`, `languages`, `new`). For a new project `languages` is the Transifex
    language list. With `text` None only the source and languages are checked."""
    languages = list(project["languages"])
    new = bool(project.get("new"))
    source = repo_source if new else project.get("source") or ""
    problems: List[Dict[str, Any]] = []

    def same(code: str) -> List[str]:
        return sorted({t for t in languages if key(t) == key(code)})

    def language(code: str, status: str) -> Dict[str, Any]:
        others = {t for t in languages if _primary(t) == _primary(code)} - set(
            same(code)
        )
        candidates = (same(code) + sorted(others))[:5]
        return {
            "kind": "languages",
            "code": code,
            "status": status,
            "candidates": candidates,
        }

    if new and len(same(repo_source)) != 1:
        problems.append({"kind": "source", "repo": repo_source, "project": None})
    elif not new and key(repo_source) != key(source):
        problems.append({"kind": "source", "repo": repo_source, "project": source})
    unmapped: List[str] = []
    mine: List[Dict[str, Any]] = []
    linked = set()
    if text is not None:
        try:
            parsed = parse(text)
            if not parsed["host"]:
                raise ValueError("no host in [main]")
            blocks = [{"id": "main", "keys": parsed["main"]}, *parsed["sections"]]
            maps = {b["id"]: lang_map(b["keys"].get("lang_map", "")) for b in blocks}
        except ValueError as exc:
            problem = {"kind": "unreadable", "message": str(exc)}
            return {
                "ok": False,
                "problems": [problem],
                "unmapped": [],
                "extra_languages": [],
            }
        for block in blocks:
            for name, value in block["keys"].items():
                if _MISREAD.search(value):
                    problems.append(
                        {"kind": "value", "section": block["id"], "key": name}
                    )
        mine = [
            s
            for s in parsed["sections"]
            if s["project"] == project.get("slug")
            and s["organization"] in (None, project.get("organization"))
        ]
        reported = set()
        for block in [blocks[0], *mine]:
            for code in maps[block["id"]]:
                if code not in languages:
                    problems.append(
                        {"kind": "lang_map", "section": block["id"], "code": code}
                    )
        for section in mine:
            merged = {**maps["main"], **maps[section["id"]]}
            linked |= {tx for tx, local in merged.items() if local in repo_targets}
            local_to_tx = {local: tx for tx, local in merged.items()}
            for code in repo_targets:
                if (
                    local_to_tx.get(code, code) not in languages
                    and code not in reported
                ):
                    reported.add(code)
                    status = {0: "none", 1: "form"}.get(len(same(code)), "ambiguous")
                    problems.append(language(code, status))
            source_lang = section["keys"].get("source_lang", "")
            if key(source_lang) != key(source):
                problems.append(
                    {"kind": "source", "section": section["id"], "value": source_lang}
                )
        names = _HEADER.findall(text)
        for name in sorted({n for n in names if names.count(n) > 1}):
            problems.append({"kind": "duplicate", "section": name})
        organizations = sorted(
            {s["organization"] for s in parsed["sections"] if s["organization"]}
        )
        if len(organizations) > 1:
            problems.append({"kind": "organizations", "organizations": organizations})
        mapped = {
            _normalize(s["keys"].get("source_file", "")) for s in parsed["sections"]
        }
        unmapped = [
            f for f in dict.fromkeys(map(_normalize, source_files)) if f not in mapped
        ]
        problems += [{"kind": "unmapped", "file": f} for f in unmapped]
    if not mine:  # no config, or no section of this project: the languages alone
        for code in repo_targets:
            if len(same(code)) != 1:
                problems.append(language(code, "ambiguous" if same(code) else "none"))
    repo_keys = {key(code) for code in repo_targets}
    extra = [t for t in languages if key(t) not in repo_keys and t not in linked]
    return {
        "ok": not problems,
        "problems": problems,
        "unmapped": unmapped,
        "extra_languages": [] if new else sorted(extra),
    }
