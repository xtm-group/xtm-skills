"""Read and check the `tx` CLI's `.tx/config`.

`read_ini` and `cli_value` read an INI text as the CLI's INI reader does, for
`.tx/config` and `~/.transifexrc` alike. `parse` reads both section forms,
`o:<org>:p:<project>:r:<resource>` and the legacy `<project>.<resource>`.
`check` compares a config text with the repo's source files and languages and a
project's languages, and reports problems without changing the text.

`safe_read` gives what a skill may see of a config that can hold a token.

As a command, `tx_config.py read [--repo DIR] --file PATH` prints `safe_read`
of that file, and `tx_config.py check [--repo DIR] [--file PATH]` reads a JSON
request on stdin (`text`, `source_files`, `repo_source`, `repo_targets`,
`project`) and prints `check`'s result. With `--file` the text comes from that
file under the repo. A project with `languages: null` is a new one, checked
against the Transifex language list. Standard library only; no network access.
"""

from __future__ import annotations

import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

sys.path[:0] = [str(Path(__file__).resolve().parent)]

from languages import CODES, base  # noqa: E402
from languages import key as blind  # noqa: E402
from script_result import fail, load_request, ok, parse_options, run  # noqa: E402
from textfile import (  # noqa: E402
    PathRefused,
    TextDecodeError,
    guard_path,
    is_git,
    is_junction,
    read_text,
)

_DRIVE = re.compile(r"[A-Za-z]:")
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


def cli_path(path: str) -> str:
    """A config path with `/` separators and no empty or `.` part, as the CLI
    finds it (`l//<lang>.json`, `l/./<lang>.json` and `/l/<lang>.json` are
    `l/<lang>.json`)."""
    parts = path.replace("\\", "/").split("/")
    return "/".join(part for part in parts if part not in ("", "."))


def _enters(path: Path, rest: List[str]) -> bool:
    """False for a `.git` part, or a symlinked folder the search would go
    through, which the CLI follows but the scripts never read through."""
    if is_git(path.name):
        return False
    return not (rest and (path.is_symlink() or is_junction(str(path))))


def _linked(path: Path, rest: List[str]) -> bool:
    """True for a file at `rest` below a symlinked folder `path`: listed, for
    the caller to refuse, but never searched."""
    return not is_git(path.name) and path.joinpath(*rest).is_file()


def _search(root: Path, parts: List[str]) -> Dict[str, str]:
    """The files `parts` matches under `root`, keyed by the local code, as the CLI
    searches a `file_filter`: `<lang>` takes the text between the prefix and the
    suffix of its part, and later parts use the same code. No `.git` part and
    no symlinked folder is entered; a file below a symlinked folder is listed
    when no `<lang>` is left to match there."""
    if not parts:
        return {"": ""} if root.is_file() else {}
    head, rest = parts[0], parts[1:]
    if "<lang>" not in head:
        if not _enters(root / head, rest):
            if any("<lang>" in part for part in rest) or not _linked(root / head, rest):
                return {}
            return {"": "/".join(parts)}
        found = _search(root / head, rest)
        return {code: f"{head}/{path}".rstrip("/") for code, path in found.items()}
    left, right = head.split("<lang>", 1)
    result: Dict[str, str] = {}
    try:
        names = sorted(entry.name for entry in os.scandir(root))
    except OSError:
        return result
    for name in names:
        if len(name) < len(left) + len(right):
            continue
        if not (name.startswith(left) and name.endswith(right)):
            continue
        code = name[len(left) : len(name) - len(right)]
        below = [part.replace("<lang>", code) for part in rest]
        if not _enters(root / name, rest):
            if _linked(root / name, below):
                result[code] = "/".join([name, *below])
            continue
        if "" in _search(root / name, below):
            result[code] = "/".join([name, *below])
    return result


def _unsafe(parts: List[str]) -> bool:
    """A `..` part, or a drive (`C:`) in any part, which on Windows replaces
    the path built so far."""
    return ".." in parts or any(_DRIVE.match(part) for part in parts)


def _through_link(root: Path, parts: List[str]) -> bool:
    """Whether a folder before the first `<lang>` part is a symlink, which the
    CLI follows but `_search` never enters."""
    folder = root
    for part in parts[:-1]:
        if "<lang>" in part:
            return False
        folder = folder / part
        if folder.is_symlink() or is_junction(str(folder)):
            return True
    return False


def resources(
    parsed: Dict[str, Any], root: Path, codes: Optional[Sequence[str]] = None
) -> List[Dict[str, Any]]:
    """Each resource section's files, mapped as the `tx` CLI maps them.

    `root` is the folder holding `.tx/`. Per section: `id`, `source_file`,
    `pattern` (the `file_filter`), `type`, `source_lang`, `lang_map` (the
    section's over `[main]`'s, Transifex code to local code), `translations`
    and `overrides` (the `trans.<local code>` paths applied). Values are read
    as the CLI reads them (`cli_value`). With `codes`, `translations` maps each
    given Transifex code to its path, through `lang_map` and the overrides;
    without, it maps each local code to a file on disk that `file_filter`
    matches, the overrides included. A malformed `lang_map`, the section's or
    `[main]`'s, gives `error: lang-map` and only that map is dropped; a
    `file_filter` or override with a `..` part or a drive gives `error:
    unsafe-path` and no files; a `file_filter` with no `<lang>` gives `error:
    no-lang` and only its overrides; one that finds nothing because it goes through a
    symlinked folder gives `error: symlinked-folder`.
    """
    try:
        main_map = lang_map(cli_value(parsed["main"].get("lang_map", "")))
        main_error = False
    except ValueError:
        main_map, main_error = {}, True
    found: List[Dict[str, Any]] = []
    for section in parsed["sections"]:
        keys = {name: cli_value(value) for name, value in section["keys"].items()}
        item: Dict[str, Any] = {
            "id": section["id"],
            "source_file": cli_path(keys["source_file"])
            if "source_file" in keys
            else None,
            "pattern": cli_path(keys.get("file_filter", "")),
            # an empty value, or one that is only a comment, is no value
            "type": keys.get("type") or None,
            "source_lang": keys.get("source_lang") or None,
        }
        # a malformed map is dropped alone: the section's own over `[main]`'s
        try:
            own = lang_map(keys.get("lang_map", ""))
        except ValueError:
            own = {}
            item["error"] = "lang-map"
        if main_error:
            item["error"] = "lang-map"
        item["lang_map"] = {**main_map, **own}
        overrides = {
            name[len("trans.") :]: cli_path(value)
            for name, value in keys.items()
            if name.startswith("trans.")
            and len(name) > len("trans.")
            and cli_path(value)
        }
        item["overrides"] = overrides
        parts = item["pattern"].split("/") if item["pattern"] else []
        if _unsafe(parts) or any(
            _unsafe(path.split("/")) for path in overrides.values()
        ):
            item["error"] = "unsafe-path"
            item["translations"] = {}
            item["overrides"] = {}
        elif parts and "<lang>" not in item["pattern"]:
            # `tx add` refuses a `file_filter` with no `<lang>`; push and pull
            # still use its overrides
            item["error"] = "no-lang"
            item["translations"] = dict(sorted(overrides.items()))
        elif codes is None:
            on_disk = _search(root, parts) if parts else {}
            if not on_disk and _through_link(root, parts):
                item["error"] = "symlinked-folder"
            item["translations"] = dict(sorted({**on_disk, **overrides}.items()))
        else:
            translations = {}
            for code in codes:
                local = item["lang_map"].get(code, code)
                translations[code] = overrides.get(local) or item["pattern"].replace(
                    "<lang>", local
                )
            item["translations"] = translations
        found.append(item)
    return found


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
        """The project codes `code` matches, by `languages.key`."""
        return sorted({other for other in codes if blind(other) == blind(code)})

    def language(code: str, status: str) -> None:
        others = {t for t in codes if base(t) == base(code)} - set(same(code))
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
        # read as `resources` reads a source file, so a file it maps is mapped here
        mapped = {
            cli_path(cli_value(s["keys"].get("source_file", "")))
            for s in parsed["sections"]
        }
        unmapped = [
            f for f in dict.fromkeys(map(cli_path, source_files)) if f not in mapped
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


def is_string_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _text(value: Any) -> bool:
    return value is None or isinstance(value, str)


_FIELDS = (
    ("text", _text),
    ("source_files", is_string_list),
    ("repo_source", lambda value: isinstance(value, str)),
    ("repo_targets", is_string_list),
    ("project", lambda value: isinstance(value, dict)),
)


def _request(raw: bytes) -> Dict[str, Any]:
    request = load_request(raw)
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
            "languages" in project and (new or is_string_list(project["languages"])),
        ),
    )
    for name, valid in checks:
        if not valid:
            fail("bad input", field=f"project.{name}")
    return request


# the keys `read` prints; _KNOWN lists the others that need no count in other_keys
_SHOWN = ("file_filter", "source_file", "source_lang", "type", "minimum_perc")
_KNOWN = {
    "main": {"host", "lang_map"},
    "section": {*_SHOWN, "lang_map", "resource_name", "replace_edited_strings", "keep_translations"},
}  # fmt: skip
_PLAIN = ("resource_name", "replace_edited_strings", "keep_translations")
_PLAIN_VALUE = re.compile(r"[\w .-]*")  # no `/`, which a token starts with
_HOST_NAME = re.compile(r"[a-z0-9.-]+")
_LANG_MAP = re.compile(r"(\s*[\w-]+\s*:\s*[\w-]+\s*,?)+")
_TRANS_PATH = re.compile(r"[\w./<>-]+\.\w+")


def _safe_host(raw: str) -> Tuple[str, bool]:
    """The host as `scheme://name[:port]` and whether it held more than that."""
    try:
        url = urlsplit(raw)
        port = f":{url.port}" if url.port else ""
    except ValueError:  # its message quotes the text
        return "unreadable", True
    name = url.hostname or ""
    if (
        url.scheme not in ("http", "https")
        or not _HOST_NAME.fullmatch(name)
        or "[" in raw
    ):
        return "unreadable", True
    host = f"{url.scheme}://{name}{port}"
    return host, raw.rstrip("/").lower() != host


def safe_read(text: str) -> Dict[str, Any]:
    """What a skill may see of a `.tx/config`, never a value that can hold a token.

    `host` keeps only the scheme, host name and port (`None` with no host,
    `"unreadable"` when it is not an http(s) URL), and `host_credentials` says
    whether it held more than that. Each resource section gives its id parts and
    the `_SHOWN` keys, read as the CLI reads them. `other_keys` counts what may
    hold a token: unknown keys and sections, comment lines, a value with a
    trailing comment, a repeated key or section, a `trans.*` or `lang_map` value
    of another form, and a shown value that isn't printable. Raises ValueError,
    naming a line only, on text the CLI can't read.
    """
    found = read_ini(text)
    lines = [line.strip() for line in text.split("\n")]
    lines = [line for line in lines if line]
    comments = sum(line[0] in "#;" for line in lines)
    headers = sum(line[0] == "[" for line in lines)
    named = len(found) - ("DEFAULT" in found)
    # repeated sections and keys are merged by read_ini
    other = comments + headers - named
    other += sum(line[0] == "[" and not line.endswith("]") for line in lines)
    other += len(lines) - comments - headers - sum(map(len, found.values()))
    host, credentials = None, False
    sections = []
    for name, keys in found.items():
        parts = None if re.search(r"[\]\s]", name) else resource_id(name)
        kind = "main" if name == "main" else "section" if parts else None
        if kind is None:  # DEFAULT keys, or a section that is no resource
            other += max(len(keys), 1)
            continue
        for key, raw in keys.items():
            value = cli_value(raw)
            if kind == "section" and key.startswith("trans."):
                counted = not _TRANS_PATH.fullmatch(value)
            elif key == "lang_map":
                counted = not _LANG_MAP.fullmatch(value)
            elif key in _PLAIN:
                counted = not _PLAIN_VALUE.fullmatch(value)
            else:
                counted = key not in _KNOWN[kind]
            other += counted or bool(re.search("[#;]", raw))
        if kind == "main" and "host" in keys:
            host, credentials = _safe_host(cli_value(keys["host"]))
        elif parts is not None:
            organization, project, resource = parts
            shown = {k: cli_value(keys[k]) for k in _SHOWN if k in keys}
            hidden = [k for k, v in shown.items() if not v.isprintable()]
            other += len(hidden)
            sections.append(
                {
                    "id": name,
                    "organization": organization,
                    "project": project,
                    "resource": resource,
                    **{k: v for k, v in shown.items() if k not in hidden},
                }
            )
    return {
        "host": host,
        "host_credentials": credentials,
        "sections": sections,
        "other_keys": other,
    }


def _file_text(options: Dict[str, str]) -> str:
    try:
        path = guard_path(options.get("--repo", "."), options["--file"], written=False)
        return read_text(path)[0]
    except PathRefused as exc:
        fail("path refused", code=exc.code)
    except TextDecodeError as exc:
        fail("not valid text", line=exc.line)
    except OSError:
        fail("cannot read the file")


def main() -> None:
    args = sys.argv[1:]
    if args[:1] == ["read"]:
        options = parse_options(args[1:], ("--repo", "--file"))
        if "--file" not in options:
            fail("usage")
        try:
            result = safe_read(_file_text(options))
        except ValueError as exc:  # names a line, never its text
            fail("not a config the tx CLI reads", detail=str(exc))
        # over 4096 bytes `ok` prints a file path, so the counts must stand alone
        counts = {k: int(result[k]) for k in ("host_credentials", "other_keys")}
        ok(result, counts={**counts, "sections": len(result["sections"])})
    if args[:1] != ["check"]:
        fail("usage")
    options = parse_options(args[1:], ("--repo", "--file"))
    request = _request(sys.stdin.buffer.read())
    text = request.get("text")
    if "--file" in options:
        if text is not None:
            fail("bad input", field="text")
        text = _file_text(options)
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
