"""Read and check the `tx` CLI's `.tx/config`.

`read_ini` and `cli_value` read an INI text as the CLI's INI reader does, for
`.tx/config` and `~/.transifexrc` alike. `parse` reads both section forms,
`o:<org>:p:<project>:r:<resource>` and the legacy `<project>.<resource>`.
`check` compares a config text with the repo's source files and languages and a
project's languages, and reports problems without changing the text.

As a command, `tx_config.py check [--repo DIR] [--file PATH]` reads a JSON
request on stdin (`text`, `source_files`, `repo_source`, `repo_targets`,
`project`) and prints `check`'s result. With `--file` the text comes from that
file under the repo. A project with `languages: null` is a new one, checked
against the Transifex language list. Standard library only; no network access.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path[:0] = [str(Path(__file__).resolve().parent)]

from language_codes import CODES  # noqa: E402
from language_match import blind  # noqa: E402
from script_result import fail, ok, parse_options, run  # noqa: E402
from textfile import PathRefused, TextDecodeError, guard_path, read_text  # noqa: E402

_ID = re.compile(r"o:([^:]+):p:([^:]+):r:([^:]+)")
_HEADER = re.compile(r"^[ \t]*\[(.+)\]", re.MULTILINE)
# an INI key line, split at its first delimiter (the CLI's reader takes `=` and `:`)
_KEY_VALUE = re.compile(r"([^=:]*)[=:](.*)")
# values the CLI's INI reader reads differently: comments, quotes, continuations
_MISREAD = re.compile(r"[#;]|\\$|^[\"'`]")


def read_ini(text: str) -> Dict[str, Dict[str, str]]:
    """`{section: {key: value}}` as the CLI's INI reader splits `text`.

    Each line is stripped; `#` and `;` start a comment line, and a `[name]`
    header runs to the last `]`, its name kept as written. A key ends at the
    first `=` or `:`. Keys above the first section are in `DEFAULT`, a repeated
    section adds to the first and a repeated key keeps its last value. A line
    with no `=` or `:`, an empty key, an unclosed or empty `[]` raises
    ValueError, as that reader refuses the whole file. Values are kept as
    written: `cli_value` reads one as the CLI does.
    """
    sections: Dict[str, Dict[str, str]] = {}
    current: Optional[Dict[str, str]] = None
    for number, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        header = line[0] == "["
        end = line.rfind("]") if header else -1
        pair = None if header else _KEY_VALUE.match(line)
        if end > 1:
            current = sections.setdefault(line[1:end], {})
        elif pair is not None and pair.group(1).strip():
            if current is None:
                current = sections.setdefault("DEFAULT", {})
            current[pair.group(1).strip()] = pair.group(2).strip()
        else:
            # the line, not its text: a file that isn't a config may hold a secret
            raise ValueError(f"not INI text at line {number}")
    return sections


def cli_value(value: str) -> str:
    """A `read_ini` value as the CLI reads it.

    The value ends at its first `#` or `;` and loses one pair of `"` or `'`
    quotes when that quote appears nowhere else. That reader also takes values
    in backticks or triple quotes as written and joins a line that ends in a
    backslash with the next; those are not mirrored here.
    """
    value = re.split(r"[#;]", value, maxsplit=1)[0].strip()
    quote = value[:1]
    if quote in ("'", '"') and value[-1] == quote and value.count(quote) == 2:
        value = value[1:-1]
    return value


def resource_id(name: str) -> Optional[Tuple[Optional[str], str, str]]:
    """`(organization, project, resource)` of a section name, or None.

    The CLI reads a name with `:` as `o:<org>:p:<project>:r:<resource>` and one
    without as the legacy `<project>.<resource>`, with no organization.
    """
    found = _ID.fullmatch(name)
    if found is not None:
        return found.group(1), found.group(2), found.group(3)
    parts = name.split(".")
    if ":" in name or len(parts) != 2:
        return None
    return None, parts[0], parts[1]


def _line_of(text: str, name: str) -> Optional[int]:
    """The 1-based line of the `[name]` header in `text`."""
    for number, line in enumerate(text.splitlines(), 1):
        header = _HEADER.match(line)
        if header is not None and header.group(1) == name:
            return number
    return None


def parse(text: str) -> Dict[str, Any]:
    """`{"host", "main", "sections"}`; raises ValueError on text the CLI can't read.

    Keys above the first section and a `[DEFAULT]` section, which the CLI
    skips, are refused too.
    """
    found = read_ini(text)
    if "DEFAULT" in found:
        raise ValueError("keys outside [main] and the resource sections")
    sections = []
    for name, keys in found.items():
        if name == "main":
            continue
        parts = resource_id(name)
        if parts is None:
            # the line, not the name: a file that isn't a config may hold a secret
            raise ValueError(
                f"section name is not a resource id at line {_line_of(text, name)}"
            )
        organization, project, resource = parts
        sections.append(
            {
                "id": name,
                "organization": organization,
                "project": project,
                "resource": resource,
                "keys": keys,
            }
        )
    main = found.get("main", {})
    return {"host": main.get("host"), "main": main, "sections": sections}


def lang_map(value: str) -> Dict[str, str]:
    """`{transifex: local}`, split as the CLI splits it; raises ValueError on a bad pair."""
    pairs: Dict[str, str] = {}
    for item in value.split(",") if value.strip() else []:
        parts = [part.strip(" ") for part in item.split(":")]
        if len(parts) != 2 or not all(parts):
            raise ValueError("invalid language mapping")
        pairs[parts[0]] = parts[1]
    return pairs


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
    codes = list(project["languages"])
    known = set(codes)
    new = bool(project.get("new"))
    source = repo_source if new else project.get("source") or ""
    problems: List[Dict[str, Any]] = []

    def add(kind: str, **fields: Any) -> None:
        problems.append({"kind": kind, **fields})

    def same(code: str) -> List[str]:
        """The project codes `code` matches, by `language_match`'s rule."""
        return sorted({other for other in codes if blind(other) == blind(code)})

    def language(code: str, status: str) -> None:
        others = {t for t in codes if _primary(t) == _primary(code)} - set(same(code))
        candidates = (same(code) + sorted(others))[:5]
        add("languages", code=code, status=status, candidates=candidates)

    if new:
        source_differs = len(same(repo_source)) != 1
    else:
        source_differs = blind(repo_source) != blind(source)
    if source_differs:
        add("source", repo=repo_source, project=None if new else source)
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
            add("unreadable", message=str(exc))
            text = None  # the rest is checked as with no text
    if text is not None:
        for block in blocks:
            for name, value in block["keys"].items():
                if _MISREAD.search(value):
                    add("value", section=block["id"], key=name)
        mine = [
            s
            for s in parsed["sections"]
            if s["project"] == project.get("slug")
            and s["organization"] in (None, project.get("organization"))
        ]
        if not mine and isinstance(project.get("slug"), str):
            add(
                "project",
                organization=project.get("organization"),
                slug=project["slug"],
            )
        reported = set()
        for block in [blocks[0], *mine]:
            for code in maps[block["id"]]:
                if code not in known:
                    add("lang_map", section=block["id"], code=code)
        for section in mine:
            # the CLI reads a legacy header with an empty organization, until `tx migrate`
            if section["organization"] is None:
                add("legacy", section=section["id"])
            # on pull the CLI puts each code in place of `<lang>`: with none, every
            # language is written to the one file
            if "<lang>" not in section["keys"].get("file_filter", ""):
                add("file_filter", section=section["id"])
            merged = {**maps["main"], **maps[section["id"]]}
            linked |= {tx for tx, local in merged.items() if local in repo_targets}
            local_to_tx = {local: tx for tx, local in merged.items()}
            for code in repo_targets:
                if local_to_tx.get(code, code) not in known and code not in reported:
                    reported.add(code)
                    language(
                        code, {0: "none", 1: "form"}.get(len(same(code)), "ambiguous")
                    )
            # no `source_lang`: the CLI uses the project's source
            source_lang = section["keys"].get("source_lang", "")
            repeats = source_differs and blind(source_lang) == blind(repo_source)
            if source_lang and blind(source_lang) != blind(source) and not repeats:
                add("source", section=section["id"], value=source_lang)
        counts = Counter(_HEADER.findall(text))
        for name in sorted(n for n, count in counts.items() if count > 1):
            add("duplicate", section=name)
        organizations = sorted(
            {s["organization"] for s in parsed["sections"] if s["organization"]}
        )
        if len(organizations) > 1:
            add("organizations", organizations=organizations)
        mapped = {
            _normalize(s["keys"].get("source_file", "")) for s in parsed["sections"]
        }
        unmapped = [
            f for f in dict.fromkeys(map(_normalize, source_files)) if f not in mapped
        ]
        for file in unmapped:
            add("unmapped", file=file)
    # no config, or no section of this project: the languages alone; a form
    # difference is no problem, since the config written next maps it in `lang_map`
    if not mine:
        for code in repo_targets:
            if len(same(code)) != 1:
                language(code, "ambiguous" if same(code) else "none")
    repo_keys = {blind(code) for code in repo_targets}
    extra = [t for t in codes if blind(t) not in repo_keys and t not in linked]
    return {
        "ok": not problems,
        "problems": problems,
        "unmapped": unmapped,
        "extra_languages": [] if new else sorted(extra),
    }


def _strings(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _text(value: Any) -> bool:
    return value is None or isinstance(value, str)


_FIELDS = (
    ("text", _text),
    ("source_files", _strings),
    ("repo_source", lambda value: isinstance(value, str)),
    ("repo_targets", _strings),
    ("project", lambda value: isinstance(value, dict)),
)


def _request(raw: bytes) -> Dict[str, Any]:
    try:
        request = json.loads(raw.decode("utf-8"))
    except ValueError:
        fail("bad input")
    if not isinstance(request, dict):
        fail("bad input")
    for field, good in _FIELDS:
        if not good(request.get(field)):
            fail("bad input", field=field)
    project = request["project"]
    new = project.get("languages") is None
    checks = (
        # a new project has no slug yet; one that is given must be a string
        ("slug", isinstance(project.get("slug"), str) or new and "slug" not in project),
        ("organization", _text(project.get("organization"))),
        # an existing project's source is compared; a new one's is the repo's
        (
            "source",
            isinstance(project.get("source"), str)
            or new
            and _text(project.get("source")),
        ),
        (
            "languages",
            "languages" in project and (new or _strings(project["languages"])),
        ),
    )
    for name, valid in checks:
        if not valid:
            fail("bad input", field=f"project.{name}")
    return request


def main() -> None:
    args = sys.argv[1:]
    if args[:1] != ["check"]:
        fail("usage")
    options = parse_options(args[1:], ("--repo", "--file"))
    request = _request(sys.stdin.buffer.read())
    text = request.get("text")
    if "--file" in options:
        if text is not None:
            fail("bad input", field="text")
        try:
            path = guard_path(
                options.get("--repo", "."), options["--file"], written=False
            )
            text = read_text(path)[0]
        except PathRefused as exc:
            fail("path refused", code=exc.code)
        except TextDecodeError as exc:
            fail("not valid text", line=exc.line)
        except OSError:
            fail("cannot read the file")
    project = dict(request["project"])
    if project["languages"] is None:
        project.update(languages=list(CODES), new=True)
    ok(
        check(
            text,
            request["source_files"],
            request["repo_source"],
            request["repo_targets"],
            project,
        )
    )


if __name__ == "__main__":
    run(main)
