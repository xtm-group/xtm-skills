"""Fetch Transifex's copy of the files a push of the source or a pull of translations covers.

`sync_files.py fetch --op push_source|pull_translations --route cli|mcp
[--repo DIR] [--project SLUG] [--resources IDS] [--languages CODES]
[--after FOLDER]` reads a JSON request on stdin (`resources`, the project's
resources as Transifex lists them; `stats`, the project's language stats rows,
or each resource's rows by its slug; `parse`, the parse check's result or null)
and prints the scope: the resources of
`.tx/config` in scope, each with its source file, push keys, `minimum_perc` and
languages, the languages named that no resource holds, and the files left out
with their reason (a resource whose entry is bad, unsafe or has no source file
among them). It makes a private folder in the system temporary folder, records
the scope and the repo there in `fetch.json` (the other commands' `--repo`
defaults to it), and prints the `tx pull` commands that fetch
into its `tx/` folder (the CLI route, one per set of languages) or the
`download_file` arguments (the MCP route, which leaves out the languages `tx
pull` would skip). Both leave out a language with no translations, which `tx
pull` would write filled with the source text, and any locale file that is a
link. With `--after`, it fetches again what an earlier fetch did,
the resources that push created included. It is `blocked`, naming what to ask
for, with no `.tx/config`, with several projects and no `--project`, or when a
pull through the MCP tools needs a resource's own stats rows to apply its
`minimum_perc`. It fails when two resources in scope share a file, also one
whose name differs only by case, and when no section in scope names an
organization (legacy `<project>.<resource>` headers).

`sync_files.py check --fetch FOLDER` reads `{"files": [{"path", "bytes",
"sha256"}]}` on stdin and says per file whether the fetched file has that size
and SHA-256, never printing either.

`sync_files.py diff --fetch FOLDER --op push_source [--repo DIR]
[--replace-edited IDS] [--allow-empty IDS] [--page N [--file PATH]]` compares
each source file with Transifex's copy in the fetch folder, key by key: the
strings added, changed (with both texts) and removed, per resource, with the
`tx push` commands and the `upload_source` arguments that send them. A resource
whose `.tx/config` replaces strings edited in Transifex is held while it has
changed strings, or is sent whole, unless the `--replace-edited` IDS name it;
those resources are sent with that setting. A resource the push would leave with
no strings (`empties`) is left out unless the `--allow-empty` IDS name it. A
file no parser reads is sent whole; a source file that doesn't parse, is
missing, or isn't in the fetch is left out. It records what the push sends in
`preview.json`. `--page` lists every preview line instead, 50 a page.

`sync_files.py diff --fetch FOLDER --op pull_translations [--repo DIR]
[--page N [--file PATH]]` compares each fetched translation file with the local
one, key by key: per file it writes or creates, the strings it replaces (with
both texts), drops and adds, marking those `untranslated` whose Transifex text
is the local source text, with their count; a fetched file with nothing to change is left out,
one no parser reads is written whole, and a file missing from the fetch is
named. It records each local file's SHA-256 in `preview.json`, and `--page`
pages the lines as for a push.

`sync_files.py apply --fetch FOLDER [--repo DIR] [--files PATHS]` writes the
fetched copy of each file the pull preview lists (or of `PATHS`) over the local
one, creating it and its folders when new; it skips a file changed since the
preview, missing from the fetch or that can't be written, and removes the fetch
folder when it skips none. It refuses every write when a target leaves the repo.

`sync_files.py diff --fetch FOLDER --op push_source --after EARLIER` checks a
push: FOLDER is a fetch made after it, EARLIER the fetch whose preview was
pushed. Per resource sent, an added string must exist with the pushed text, a
changed one hold the pushed text or, unless the push replaced edits, the text
Transifex had (`kept`: its editor's edit stays), and a removed one be gone; the
rest is `not_applied`, with the expected and found texts. A resource sent whole
has no strings to check, one missing from FOLDER is `not_fetched`, and one
whose copy in FOLDER doesn't parse is `unreadable`.

`sync_files.py progress` reads `{"stats": rows}` on stdin, as `fetch` takes
them, and prints, per
language, the translated, reviewed and total strings over the resources and the
percent translated, rounded half up, with a one-line summary.

`sync_files.py clean --fetch FOLDER` removes a folder `fetch` made.

Standard library only; no network access; it starts no process.
"""

from __future__ import annotations

import filecmp
import hashlib
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
from functools import partial
from pathlib import Path
from typing import Any, Callable, Dict, List, NoReturn, Optional, Set, Tuple

sys.path[:0] = [
    str(Path(__file__).resolve().parent),
    str(Path(__file__).resolve().parents[3] / "scripts"),
]

import android_parser  # noqa: E402
import json_parser  # noqa: E402
import po_parser  # noqa: E402
import tx_config  # noqa: E402
import xliff_parser  # noqa: E402
import yaml_parser  # noqa: E402
from languages import match  # noqa: E402
from locale_entries import Entry, ParseError  # noqa: E402
from script_result import fail, load_request, ok, parse_options, run  # noqa: E402
from textfile import (  # noqa: E402
    PathRefused,
    TextDecodeError,
    guard_path,
    inside,
    read_text,
)
from yaml_reader import UNSUPPORTED  # noqa: E402

# the size limit of the MCP transfer tools, both ways
MCP_LIMIT_BYTES = 80_000_000

OPS = ("push_source", "pull_translations")
ROUTES = ("cli", "mcp")
PARTS = ("added", "changed", "removed")
# the push's separate yeses: replacing editor edits, and emptying a resource
APPROVALS = ("--replace-edited", "--allow-empty")
# the values the CLI's INI reader takes as a boolean; it refuses any other
_TRUE = frozenset("1 t T true TRUE True YES yes Yes y ON on On".split())
_FALSE = frozenset("0 f F false FALSE False NO no No n OFF off Off".split())
_COUNTS = ("translated_strings", "reviewed_strings", "total_strings")
# files per `download_file` or `upload_source` call
FILES_PER_CALL = 25
# preview lines in all (and removed or not-applied keys per resource), lines a
# page, and characters a text
MAX_LINES = 20
PAGE_LINES = 50
MAX_TEXT = 80
# why a file is sent whole: Transifex reads what these parsers don't
SENT_WHOLE = ("no-parser", UNSUPPORTED)

# each `.tx/config` type's parser
_PARSERS: Dict[str, Callable[[Path], List[Entry]]] = {
    json_parser.KEYVALUE: partial(json_parser.parse, fmt=json_parser.KEYVALUE),
    json_parser.STRUCTURED: partial(json_parser.parse, fmt=json_parser.STRUCTURED),
    yaml_parser.RAILS: partial(yaml_parser.parse, fmt=yaml_parser.RAILS),
    yaml_parser.GENERIC: partial(yaml_parser.parse, fmt=yaml_parser.GENERIC),
    po_parser.FORMAT: po_parser.parse,
    # not as a source file: Transifex stores no `translatable="false"` string
    android_parser.FORMAT: android_parser.parse,
    xliff_parser.FORMAT: xliff_parser.parse,
}


def _bad(field: str) -> NoReturn:
    fail("bad input", field=field)


def _rows(stats: Any) -> List[Dict[str, Any]]:
    """Language stats rows, each with `language`, the string counts and
    `resource`: `stats` is the project's rows (a list), or each resource's rows
    by its slug (an object); the stats tools' rows name no resource."""
    groups = stats.items() if isinstance(stats, dict) else [(None, stats)]
    found = []
    for slug, rows in groups:
        if not isinstance(rows, list):
            _bad("stats")
        for row in rows:
            if not (
                isinstance(row, dict)
                and isinstance(row.get("language"), str)
                and all(
                    isinstance(row.get(name), int) and not isinstance(row[name], bool)
                    for name in _COUNTS
                )
            ):
                _bad("stats")
            found.append({**row, "resource": slug})
    return found


def progress(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Per language, by code, the translated, reviewed and total strings summed
    over the resources' own rows when there are any, else the project's, and the
    percent translated, rounded half up; and the one-line summary."""
    own = [row for row in rows if row.get("resource") is not None]
    sums: Dict[str, Dict[str, int]] = {}
    for row in own or rows:
        counts = sums.setdefault(row["language"], dict.fromkeys(_COUNTS, 0))
        for name in _COUNTS:
            counts[name] += row[name]
    languages = []
    for code in sorted(sums):
        translated, total = (
            sums[code]["translated_strings"],
            sums[code]["total_strings"],
        )
        languages.append(
            {
                "language": code,
                "percent": (200 * translated + total) // (2 * total) if total else 0,
                "translated": translated,
                "reviewed": sums[code]["reviewed_strings"],
                "total": total,
            }
        )
    summary = ", ".join(
        f"{lang['language']} {lang['percent']}% ({lang['translated']}/{lang['total']})"
        for lang in languages
    )
    return {"summary": summary, "languages": languages}


def _request(raw: bytes) -> Dict[str, Any]:
    request = load_request(raw)
    listed = request.get("resources")
    slugs = listed.get("resources") if isinstance(listed, dict) else None
    if not isinstance(slugs, list) or not all(isinstance(s, str) for s in slugs):
        _bad("resources")
    request["stats"] = _rows(request.get("stats"))
    parse = request.get("parse")
    if parse is not None and not (
        isinstance(parse, dict)
        and isinstance(parse.get("unparseable"), list)
        and all(
            isinstance(item, dict) and isinstance(item.get("file"), str)
            for item in parse["unparseable"]
        )
    ):
        _bad("parse")
    return request


def _flag(keys: Dict[str, str], resource: str, field: str) -> bool:
    """A push key as the CLI reads it: false when absent; a value it refuses fails."""
    value = keys.get(field, "false")
    if value in _TRUE:
        return True
    if value not in _FALSE:
        fail("bad .tx/config value", resource=resource, field=field)
    return False


def _minimum(keys: Dict[str, str]) -> int:
    """`minimum_perc` as the CLI reads it, a decimal number; any other value is
    ignored."""
    try:
        return int(keys.get("minimum_perc", "0"), 10)
    except ValueError:
        return 0


def _skipped(row: Optional[Dict[str, Any]], minimum: int) -> Optional[str]:
    """Why `tx pull` skips a language, from its stats row, or None."""
    if row is None:
        return "not-in-project"
    if row["translated_strings"] == 0:
        return "no-translations"
    # only the resource's own row measures its `minimum_perc`
    if (
        row.get("resource") is not None
        and row["translated_strings"] * 100 < minimum * row["total_strings"]
    ):
        return "below-minimum"
    return None


def _unsafe(path: str) -> bool:
    """An absolute path, or one with a `..` part or a drive: joined to a folder,
    it can land outside it, wherever the guard says it resolves."""
    return (
        path.startswith(("/", "\\"))
        or os.path.isabs(path)
        or tx_config._unsafe(re.split(r"[\\/]", path))
    )


def _guarded(root: Path, path: str, resource: Optional[str] = None) -> Path:
    """`path` under `root`, or a `path refused` failure. A link is refused too,
    even one into the repo: reading or writing it reaches the file it names."""
    named = {} if resource is None else {"resource": resource}
    try:
        guarded = guard_path(root, path, written=False)
    except PathRefused as exc:
        fail("path refused", **named, path=path, code=exc.code)
    if guarded.is_symlink():
        fail("path refused", **named, path=path, code="symlink")
    return guarded


def _calls(
    organization: Optional[str], project: Optional[str], files: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """`files` as tool calls of `FILES_PER_CALL` files each."""
    return [
        {
            "organization": organization,
            "project": project,
            "shell": "posix",
            "files": files[start : start + FILES_PER_CALL],
        }
        for start in range(0, len(files), FILES_PER_CALL)
    ]


def _languages(
    parsed: Dict[str, Any],
    section: Dict[str, Any],
    item: Dict[str, Any],
    remote_codes: Set[str],
    names: Optional[List[str]],
    root: Path,
) -> Tuple[Dict[str, str], Set[str]]:
    """A resource's translations, Transifex code to path as the CLI maps it: of
    the languages named, else of those on disk; and the names that matched one.
    The source language is no translation, whatever a stats row says."""
    source = item["source_file"]
    remote_of = {local: remote for remote, local in item["lang_map"].items()}
    local_codes = [
        local for local, path in item["translations"].items() if path != source
    ]
    pairs: List[Tuple[Optional[str], str]] = []
    if names is None:
        pairs = [(None, remote_of.get(local, local)) for local in local_codes]
    else:
        # a Transifex code first: the stats rows' and `lang_map`'s
        remote_pool = remote_codes | set(item["lang_map"])
        local_pool = set(local_codes) | set(item["lang_map"].values())
        for name in names:
            code = match(name, remote_pool)
            if code is None:
                local = match(name, local_pool)
                code = None if local is None else remote_of.get(local, local)
            if code is not None:
                pairs.append((name, code))
    paths = tx_config.resources(
        {**parsed, "sections": [section]}, root, codes=[code for _, code in pairs]
    )[0]["translations"]
    found = {code: paths[code] for _, code in pairs if paths[code] != source}
    return found, {name for name, code in pairs if name and code in found}


def fetch(
    root: Path,
    op: str,
    route: str,
    request: Dict[str, Any],
    project: Optional[str] = None,
    ids: Optional[List[str]] = None,
    names: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """The scope of `op`, or `{"blocked", "resources"}` naming what to ask for."""
    if not (root / ".tx" / "config").is_file():
        return {"blocked": "no-config", "resources": []}
    try:
        config = guard_path(root, ".tx/config", written=False)
        parsed = tx_config.parse(read_text(config)[0])
    except (OSError, PathRefused, TextDecodeError):
        fail("cannot read the file", path=".tx/config")
    except ValueError:
        fail("bad .tx/config")
    sections = parsed["sections"]
    projects = sorted({section["project"] for section in sections})
    if project is None and len(projects) > 1:
        return {"blocked": "several-projects", "resources": projects}
    if project is not None and project not in projects:
        fail("unknown project", project=project)
    in_project = {
        f"{s['project']}.{s['resource']}": s
        for s in sections
        if project in (None, s["project"])
    }
    for wanted in ids or []:
        if wanted not in in_project:
            fail("unknown resource", resource=wanted)
    chosen = {rid: s for rid, s in in_project.items() if ids is None or rid in ids}
    on_disk = tx_config.resources({**parsed, "sections": list(chosen.values())}, root)
    pull = op == "pull_translations"
    mcp = route == "mcp"
    remote_slugs = set(request["resources"]["resources"])
    unparseable = {
        item["file"] for item in (request["parse"] or {}).get("unparseable", [])
    }
    stats = request["stats"]
    # each language's stats row: a resource's own rows when given, which alone
    # give `minimum_perc`, measured per resource; else the project's
    project_rows: Dict[str, Dict[str, Any]] = {}
    own_rows: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for row in stats:
        if row.get("resource") is None:
            project_rows[row["language"]] = row
        else:
            own_rows.setdefault(row["resource"], {})[row["language"]] = row
    resources: List[Dict[str, Any]] = []
    left_out: List[Dict[str, str]] = []
    needed: List[str] = []
    # what the fetch gets: per file its `download_file` entry
    files: List[Dict[str, Any]] = []
    matched: Set[str] = set()
    # each file the fetch writes, with its resource: two can't share one
    claimed: Dict[str, str] = {}

    def leave(path: str, reason: str) -> None:
        left_out.append({"path": path, "reason": reason})

    def claim(path: str, rid: str) -> None:
        # one file on a case-insensitive disk
        owner = claimed.setdefault(path.casefold(), rid)
        if owner != rid:
            fail("shared path", path=path, resources=[owner, rid])

    def over(path: Path) -> bool:
        """Over the MCP transfer limit; the CLI has none."""
        return mcp and path.is_file() and path.stat().st_size > MCP_LIMIT_BYTES

    for (rid, section), item in zip(chosen.items(), on_disk):
        keys = {
            key: tx_config.cli_value(value) for key, value in section["keys"].items()
        }
        source = item["source_file"]
        # the paths as written: the CLI joins them to the folder it runs in
        written = [keys.get("source_file", ""), keys.get("file_filter", "")] + [
            value for key, value in keys.items() if key.startswith("trans.")
        ]
        if any(_unsafe(path) for path in written):
            leave(source or rid, "unsafe-path")
            continue
        # `no-lang` and `symlinked-folder` touch only translations, which a
        # push doesn't send
        bad = item.get("error") in ("lang-map", "unsafe-path")
        if not source or ("error" in item and (pull or bad)):
            leave(source or rid, item.get("error", "no-source-file"))
            continue
        if (root / source).is_symlink():
            leave(source, "symlink")
            continue
        source_path = _guarded(root, source, rid)
        minimum = _minimum(keys)
        rows = own_rows.get(section["resource"]) or project_rows
        languages = []
        if pull:
            paths, found = _languages(parsed, section, item, set(rows), names, root)
            matched |= found
            for code, path in paths.items():
                if _unsafe(path):
                    leave(path, "unsafe-path")
                    continue
                if (root / path).is_symlink():
                    leave(path, "symlink")
                    continue
                target = _guarded(root, path, rid)
                if over(target):
                    leave(path, "over-limit")
                # what `tx pull` skips, which the MCP route must skip itself; and
                # a language with no translations, which `tx pull` writes all
                # the same, filled with the source text
                elif (skipped := _skipped(rows.get(code), minimum)) and (
                    mcp or skipped == "no-translations"
                ):
                    leave(path, skipped)
                else:
                    local = item["lang_map"].get(code, code)
                    languages.append({"remote": code, "local": local, "path": path})
        resource = {
            "id": rid,
            "source_file": source,
            "type": (item["type"] or "").upper(),
            "minimum_perc": minimum,
            "replace_edited_strings": _flag(keys, rid, "replace_edited_strings"),
            "keep_translations": _flag(keys, rid, "keep_translations"),
            "languages": languages,
        }
        new = section["resource"] not in remote_slugs
        if new and pull:
            leave(source, "new-resource")
            continue
        if not pull and source in unparseable:
            leave(source, "unparseable")
            continue
        if not pull and over(source_path):
            leave(source, "over-limit")
            continue
        if (
            pull
            and mcp
            and minimum > 0
            and languages
            and section["resource"] not in own_rows
        ):
            needed.append(rid)
        if new:
            # a new resource has nothing to fetch
            resource["name"] = keys.get("resource_name") or Path(source).name
        else:
            # a pull mustn't write another resource's source file either
            claim(source, rid)
        if not new and not pull:
            files.append(
                {"resource": section["resource"], "language": None, "path": source}
            )
        for language in languages:
            claim(language["path"], rid)
            files.append(
                {
                    "resource": section["resource"],
                    "language": language["remote"],
                    "mode": "default",
                    "path": language["path"],
                }
            )
        resources.append(resource)

    if needed:
        return {"blocked": "resource-stats-needed", "resources": needed}
    organization = next(
        (s["organization"] for s in chosen.values() if s["organization"]), None
    )
    if organization is None:
        # only legacy `<project>.<resource>` headers: no tool call can name it
        fail("no organization")
    project = next((s["project"] for s in chosen.values()), project)
    if inside(os.path.realpath(tempfile.gettempdir()), os.path.realpath(root)):
        fail("temp folder inside the repo")
    folder = Path(tempfile.mkdtemp(prefix="transifex-sync-"))
    tx = folder / "tx"
    commands = download = None
    if mcp:
        download = _calls(
            organization, project, [{**f, "path": f"tx/{f['path']}"} for f in files]
        )
    else:
        (tx / ".tx").mkdir(parents=True)
        shutil.copyfile(config, tx / ".tx" / "config")
        # one command per set of languages, so no resource gets another's
        groups: Dict[str, List[str]] = {}
        for resource in resources:
            if "name" not in resource and (resource["languages"] or not pull):
                codes = ",".join(lang["remote"] for lang in resource["languages"])
                groups.setdefault(codes, []).append(resource["id"])
        commands = [
            f"cd {shlex.quote(str(tx))} && tx pull "
            + (f"-t -f -l {shlex.quote(codes)}" if pull else "-s -f")
            + f" -r {shlex.quote(','.join(rids))}"
            for codes, rids in groups.items()
        ]
    result = {
        "blocked": None,
        "fetch": str(folder),
        "route": route,
        "organization": organization,
        "project": project,
        "resources": resources,
        "named_unknown": [n for n in dict.fromkeys(names or []) if n not in matched]
        if pull
        else [],
        "commands": commands,
        "download_file": download,
        "left_out": left_out,
    }
    (folder / "fetch.json").write_text(
        json.dumps({**result, "op": op, "repo": os.path.realpath(root)}),
        encoding="utf-8",
    )
    return result


def _record(folder: str) -> Dict[str, Any]:
    """The `fetch.json` of a folder `fetch` made."""
    # only such a folder, which `apply` and `clean` remove
    made = Path(folder).name.startswith("transifex-sync-") and os.path.normcase(
        os.path.realpath(Path(folder).parent)
    ) == os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    if not made:
        fail("not a fetch folder", path=folder)
    try:
        record = json.loads((Path(folder) / "fetch.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        fail("not a fetch folder", path=folder)
    if not isinstance(record, dict):
        fail("not a fetch folder", path=folder)
    return record


def _preview(folder: str, op: str, field: str) -> Dict[str, Any]:
    """The `field` of the `preview.json` that `diff` wrote for `op` in a fetch folder."""
    word = op.split("_")[0]
    try:
        preview = json.loads(
            (Path(folder) / "preview.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        fail(f"no {word} preview", path=folder)
    if (
        not isinstance(preview, dict)
        or preview.get("op") != op
        or not isinstance(preview.get(field), dict)
    ):
        fail(f"no {word} preview", path=folder)
    found: Dict[str, Any] = preview[field]
    return found


def _files(raw: bytes) -> List[Dict[str, Any]]:
    files = load_request(raw).get("files")
    if not isinstance(files, list) or not all(
        isinstance(file, dict)
        and isinstance(file.get("path"), str)
        and isinstance(file.get("bytes"), int)
        and not isinstance(file["bytes"], bool)
        and isinstance(file.get("sha256"), str)
        for file in files
    ):
        _bad("files")
    return files


def _mismatch(folder: Path, file: Dict[str, Any]) -> Optional[str]:
    """Why a fetched file isn't the one Transifex reported, or None."""
    path = file["path"]
    # stricter than the guard, which takes these when they land inside
    if _unsafe(path):
        return "outside-dir"
    try:
        target = guard_path(folder, path, written=False)
    except PathRefused:
        return "outside-dir"
    if not target.is_file():
        return "missing"
    if target.stat().st_size != file["bytes"]:
        return "size"
    return None if _sha256(target) == file["sha256"] else "sha256"


def _sha256(path: Path) -> Optional[str]:
    """A file's SHA-256, or None when there is no such file."""
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check(folder: Path, files: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Each fetched file against the size and SHA-256 Transifex reported for it."""
    results = []
    for file in files:
        reason = _mismatch(folder, file)
        results.append({"path": file["path"], "ok": reason is None, "reason": reason})
    return {"ok": all(r["ok"] for r in results), "files": results}


def _strings(entries: List[Entry]) -> Dict[str, Tuple[Any, Optional[str]]]:
    """Each key's text, or map of plural forms, and note, with CRLF read as LF.
    A bilingual source file's string is its source text where it has no target:
    the singular for the first plural form, the plural for the others.
    A note of only blanks is none: Transifex stores "\n" for a PO entry with none.
    """
    found: Dict[str, Tuple[Any, Optional[str]]] = {}
    for entry in entries:
        if entry.plurals:
            forms = entry.plurals
            if not any(forms.values()) and entry.source is not None:
                plural = entry.source_plural or entry.source
                forms = {k: plural if i else entry.source for i, k in enumerate(forms)}
            text: Any = {k: v.replace("\r\n", "\n") for k, v in forms.items()}
        else:
            text = (entry.text or entry.source or "").replace("\r\n", "\n")
        note = entry.note
        found[entry.key] = (
            text,
            note.replace("\r\n", "\n") if note and note.strip() else None,
        )
    return found


def compare(local: List[Entry], remote: List[Entry]) -> Dict[str, Any]:
    """The local strings against Transifex's, by key: those only local are added,
    those only in Transifex removed, and those whose texts differ changed, with
    both texts; there is no base to say which side changed.
    """
    mine, theirs = _strings(local), _strings(remote)
    changed = []
    note_only = 0
    for key in sorted(mine.keys() & theirs.keys()):
        (text, note), (old, old_note) = mine[key], theirs[key]
        if text != old:
            changed.append({"key": key, "text": text, "transifex": old})
        elif note != old_note:
            note_only += 1
    return {
        "added": [
            {"key": k, "text": mine[k][0]} for k in sorted(mine.keys() - theirs.keys())
        ],
        "changed": changed,
        "note_only": note_only,
        "removed": sorted(theirs.keys() - mine.keys()),
    }


def _display(key: str) -> str:
    """A key as the developer's file shows it: Transifex escapes a flat key's dots."""
    return key.replace("\\.", ".")


def _cut(text: Any) -> Any:
    """A preview text, or each plural form, cut to `MAX_TEXT` characters."""
    if isinstance(text, dict):
        return {form: value[:MAX_TEXT] for form, value in text.items()}
    return text if text is None else text[:MAX_TEXT]


def _shown(lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {
            k: _display(v)
            if k == "key"
            else v
            if k in ("op", "file", "untranslated")
            else _cut(v)
            for k, v in line.items()
        }
        for line in lines
    ]


def _window(lines: List[Dict[str, Any]], room: int) -> Tuple[List[Dict[str, Any]], int]:
    """The preview lines that fit in `room`, cut, and how many it leaves out."""
    shown = _shown(lines[:room])
    return shown, len(lines) - len(shown)


def _entries(fmt: str, path: Path, name: str) -> List[Entry]:
    try:
        return _PARSERS[fmt](path)
    except OSError:
        fail("cannot read the file", path=name)


def _compare_files(
    fmt: str, local: Optional[Tuple[Path, str]], remote: Optional[Tuple[Path, str]]
) -> Tuple[Dict[str, Any], Optional[Dict[str, str]]]:
    """`compare` of two files, each a path and its name or None for no file; or,
    for a file no parser reads, why, as `whole`."""
    reason = "no-parser"
    if fmt in _PARSERS:
        try:
            mine, theirs = (
                _entries(fmt, *side) if side else [] for side in (local, remote)
            )
            return compare(mine, theirs), None
        except ParseError as exc:
            reason = exc.rule
        except RecursionError:
            reason = "file-parse"
    return compare([], []), {"reason": reason}


def push_diff(
    root: Path,
    folder: Path,
    record: Dict[str, Any],
    approved: Tuple[str, ...] = (),
    emptied: Tuple[str, ...] = (),
    only: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]]:
    """The push preview of a `push_source` fetch, or of its source file `only`;
    every preview line in its order, each with its file; and the record of what
    the push sends. `approved` names the resources whose changed strings the
    developer approved replacing, also where Transifex's editor edited them;
    `emptied` those the developer approved leaving with no strings.
    """
    resources = [r for r in record["resources"] if only in (None, r["source_file"])]
    if not resources and only is not None:
        fail("unknown file", path=only)
    results: List[Dict[str, Any]] = []
    every: List[Dict[str, Any]] = []
    uploads: List[Dict[str, Any]] = []
    sent: Dict[str, Dict[str, Any]] = {}
    left_out: List[Dict[str, str]] = []
    room = MAX_LINES
    for resource in sorted(resources, key=lambda r: r["source_file"]):
        rid, source, fmt = resource["id"], resource["source_file"], resource["type"]
        local = _guarded(root, source, rid)
        create = "name" in resource
        fetched = _guarded(folder, f"tx/{source}", rid)
        if not local.is_file():
            left_out.append({"path": source, "reason": "missing"})
            continue
        if not create and not fetched.is_file():
            left_out.append({"path": source, "reason": "not-fetched"})
            continue
        remote = None if create else (fetched, f"tx/{source}")
        found, whole = _compare_files(fmt, (local, source), remote)
        if whole is not None and whole["reason"] not in SENT_WHOLE:
            # a source file that doesn't parse is fixed before it is pushed
            left_out.append({"path": source, **whole})
            continue
        changed = len(found["changed"]) + found["note_only"]
        lines = sorted(
            [{"op": "+", **line, "transifex": None} for line in found["added"]]
            + [{"op": "~", **line} for line in found["changed"]],
            key=lambda line: line["key"],
        )
        shown, more = _window(lines, room)
        room -= len(shown)
        every += [{"file": source, **line} for line in lines]
        # a file sent whole may hold changed strings too; a new one holds none
        edited = not create and (changed > 0 or whole is not None)
        replacing = edited and rid in approved
        held = edited and resource["replace_edited_strings"] and not replacing
        # an existing resource the push would leave with no strings: a file
        # sent whole has no strings to count, so one that holds nothing
        if whole is not None:
            empties = not create and not local.read_bytes().strip()
        else:
            empties = bool(
                not create
                and found["removed"]
                and not (found["added"] or found["changed"] or found["note_only"])
                and not _entries(fmt, local, source)
            )
        results.append(
            {
                "id": rid,
                "create": create,
                "added": len(found["added"]),
                "changed": changed,
                "removed": len(found["removed"]),
                "note_only": found["note_only"],
                # the CLI's `keep_translations` off: a changed text loses its
                # translations, unless Transifex keeps its own text
                "translations_reset": 0
                if resource["keep_translations"]
                else len(found["changed"]),
                "lines": shown,
                "lines_more": more,
                "removed_keys": [_display(k) for k in found["removed"][:MAX_LINES]],
                "removed_more": max(len(found["removed"]) - MAX_LINES, 0),
                "held": held,
                "replace": replacing,
                "empties": empties,
                "whole": whole,
            }
        )
        if held or (empties and rid not in emptied):
            continue
        name = {"name": resource["name"]} if create else {}
        uploads.append(
            {
                "resource": rid.split(".", 1)[1],
                "path": source,
                "bytes": local.stat().st_size,
                "sha256": _sha256(local),
                "i18n_format": fmt,
                **name,
                "replace_edited_strings": replacing,
                "keep_translations": resource["keep_translations"],
            }
        )
        sent[rid] = {
            **{part: found[part] for part in PARTS},
            "replace": replacing,
        }
    # the replace flag goes only to the resources the developer approved it for
    cli = [
        f"tx push -s -f -r {shlex.quote(','.join(ids))}{flag}"
        for ids, flag in (
            ([rid for rid in sent if not sent[rid]["replace"]], ""),
            (
                [rid for rid in sent if sent[rid]["replace"]],
                " --replace-edited-strings",
            ),
        )
        if ids
    ]
    preview = {
        "project": f"{record['organization']}/{record['project']}",
        "resources": results,
        "left_out": left_out,
        "commands": {
            "cli": cli,
            "mcp": {
                "upload_source": _calls(
                    record["organization"], record["project"], uploads
                )
            },
        },
        "nothing": not any(
            r["create"] or r["whole"] or r["added"] or r["changed"] or r["removed"]
            for r in results
        ),
    }
    digests = {upload["path"]: upload["sha256"] for upload in uploads}
    return preview, every, {"op": "push_source", "files": digests, "resources": sent}


def _source_texts(root: Path, resource: Dict[str, Any]) -> Dict[str, Any]:
    """The texts of a resource's local source file by key, or none when it
    can't be read or parsed."""
    source = _guarded(root, resource["source_file"], resource["id"])
    if resource["type"] not in _PARSERS or not source.is_file():
        return {}
    try:
        entries = _entries(resource["type"], source, resource["source_file"])
    except (ParseError, RecursionError):
        return {}
    return {key: text for key, (text, _) in _strings(entries).items()}


def pull_diff(
    root: Path, folder: Path, record: Dict[str, Any], only: Optional[str] = None
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]]:
    """The pull preview of a `pull_translations` fetch, or of its file `only`;
    every preview line in its order, each with its file; and each local file's
    SHA-256, None for one the pull creates.
    """
    targets = sorted(
        (
            (language["path"], language["remote"], resource)
            for resource in record["resources"]
            for language in resource["languages"]
            if only in (None, language["path"])
        ),
        key=lambda target: target[0],
    )
    if not targets and only is not None:
        fail("unknown file", path=only)
    files: List[Dict[str, Any]] = []
    whole: List[Dict[str, str]] = []
    left_out: List[Dict[str, str]] = []
    every: List[Dict[str, Any]] = []
    digests: Dict[str, Optional[str]] = {}
    source_texts: Dict[str, Dict[str, Any]] = {}
    room = MAX_LINES
    for path, code, resource in targets:
        rid = resource["id"]
        local = _guarded(root, path, rid)
        fetched = _guarded(folder, f"tx/{path}", rid)
        if not fetched.is_file():
            # a language `tx pull` skipped, or a download left out
            left_out.append({"path": path, "reason": "not-fetched"})
            continue
        digest = _sha256(local)
        if digest is not None and filecmp.cmp(local, fetched, shallow=False):
            continue
        found, reason = _compare_files(
            resource["type"],
            None if digest is None else (local, path),
            (fetched, f"tx/{path}"),
        )
        if reason is not None:
            digests[path] = digest
            whole.append({"path": path, **reason})
            continue
        # replaced and dropped strings, and those only in Transifex, which it
        # adds: a key only local has no Transifex text, one only there no local
        theirs = _strings(_entries(resource["type"], fetched, f"tx/{path}"))
        lines = sorted(
            [
                {
                    "key": line["key"],
                    "local": line["text"],
                    "transifex": line.get("transifex"),
                }
                for line in found["added"] + found["changed"]
            ]
            + [
                {"key": key, "local": None, "transifex": theirs[key][0]}
                for key in found["removed"]
            ],
            key=lambda line: line["key"],
        )
        if not lines:
            continue
        digests[path] = digest
        # Transifex gives the source text for a string it has no translation
        # of; a real translation can match it too ("OK"), so this only says so
        sources = source_texts.setdefault(resource["id"], _source_texts(root, resource))
        for line in lines:
            if (
                line["transifex"] is not None
                and sources.get(line["key"]) == line["transifex"]
            ):
                line["untranslated"] = True
        untranslated = sum("untranslated" in line for line in lines)
        shown, more = _window(lines, room)
        room -= len(shown)
        every += [{"file": path, **line} for line in lines]
        files.append(
            {
                "path": path,
                "language": code,
                "action": "write" if digest else "create",
                "changes": len(lines),
                "untranslated": untranslated,
                "lines": shown,
                "lines_more": more,
            }
        )
    preview = {
        "files": files,
        "whole": whole,
        "left_out": left_out,
        "nothing": not files and not whole,
    }
    return preview, every, {"op": "pull_translations", "files": digests}


def after_check(
    folder: Path, record: Dict[str, Any], sent: Dict[str, Any]
) -> Dict[str, Any]:
    """What a push sent (`sent`, from its preview record) against the fetch
    made after it: per resource, how many strings added, changed and removed
    Transifex holds as pushed, the changed ones it kept as its own text, and
    those not applied, with the expected and found texts.
    """
    sources = {resource["id"]: resource for resource in record["resources"]}
    results: List[Dict[str, Any]] = []
    for rid in sorted(sent):
        if rid not in sources:
            fail("unknown resource", resource=rid)
        source = sources[rid]["source_file"]
        fetched = _guarded(folder, f"tx/{source}", rid)
        if not fetched.is_file():
            # Transifex doesn't hold it: its push isn't confirmed
            results.append({"id": rid, "not_fetched": True})
            continue
        # every string of the fetched file is "added" to nothing
        found, whole = _compare_files(
            sources[rid]["type"], (fetched, f"tx/{source}"), None
        )
        pushed = sent[rid]
        if whole is not None:
            if whole["reason"] in SENT_WHOLE and not any(pushed[p] for p in PARTS):
                # sent whole: there are no strings to check
                results.append({"id": rid, "whole": whole})
            else:
                # Transifex's copy doesn't parse: the push isn't confirmed
                results.append({"id": rid, "unreadable": whole["reason"]})
            continue
        now = {line["key"]: line["text"] for line in found["added"]}
        kept: List[str] = []
        # each string not as pushed: its part, key and expected text
        misses: List[Tuple[str, str, Any]] = [
            ("added", line["key"], line["text"])
            for line in pushed["added"]
            if now.get(line["key"]) != line["text"]
        ]
        for line in pushed["changed"]:
            text = now.get(line["key"])
            # Transifex keeps its editor's edit unless the push replaced it
            if text == line["transifex"] and not pushed["replace"]:
                kept.append(_display(line["key"]))
            elif text != line["text"]:
                misses.append(("changed", line["key"], line["text"]))
        misses += [("removed", key, None) for key in pushed["removed"] if key in now]
        not_applied = [
            {
                "key": _display(key),
                "expected": _cut(expected),
                "found": _cut(now.get(key)),
            }
            for _, key, expected in misses
        ]
        counts = {
            part: {
                "expected": len(pushed[part]),
                "found": len(pushed[part]) - sum(miss[0] == part for miss in misses),
            }
            for part in PARTS
        }
        results.append(
            {
                "id": rid,
                **counts,
                "kept": kept,
                "not_applied": not_applied[:MAX_LINES],
                "not_applied_more": max(len(not_applied) - MAX_LINES, 0),
            }
        )
    return {
        "ok": not any(
            r.get(problem)
            for r in results
            for problem in ("not_fetched", "unreadable", "not_applied")
        ),
        "resources": results,
    }


def _write(fetched: Path, target: Path, new: bool, mask: int) -> None:
    """Replace `target` with a copy of `fetched`, through a temporary file beside it."""
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    os.close(handle)
    try:
        shutil.copyfile(fetched, temporary)
        # the local file's mode, or for a new one the mode `open` gives;
        # mkstemp's is private
        if new:
            os.chmod(temporary, 0o666 & ~mask)
        else:
            shutil.copymode(target, temporary)
        os.replace(temporary, target)
    except BaseException:
        os.unlink(temporary)
        raise


def apply(
    root: Path, folder: Path, digests: Dict[str, Optional[str]]
) -> Dict[str, Any]:
    """Write each fetched file whose local file is as `digests` recorded it, a
    path's SHA-256 or None for no file."""
    # every target first, so a refused one stops the pull before any write
    targets = [
        (path, digest, _guarded(root, path), _guarded(folder, f"tx/{path}"))
        for path, digest in digests.items()
    ]
    result: Dict[str, List[Any]] = {"written": [], "created": [], "skipped": []}
    mask = os.umask(0)
    os.umask(mask)
    for path, digest, local, fetched in targets:
        if not fetched.is_file():
            reason: Optional[str] = "not-fetched"
        elif _sha256(local) != digest or (digest is None and os.path.lexists(local)):
            reason = "changed-since-preview"
        else:
            try:
                _write(fetched, local, digest is None, mask)
                reason = None
            except OSError:
                reason = "write-failed"
        if reason is not None:
            result["skipped"].append({"path": path, "reason": reason})
        else:
            result["created" if digest is None else "written"].append(path)
    return result


def _list(value: Optional[str], option: str) -> Optional[List[str]]:
    """A comma-separated option's values; one given empty is a usage error."""
    if value is None:
        return None
    values = [part.strip() for part in value.split(",") if part.strip()]
    if not values:
        fail("usage", option=option)
    return values


def _folder(options: Dict[str, str]) -> Tuple[str, Dict[str, Any]]:
    """The `--fetch` folder and its record."""
    if "--fetch" not in options:
        fail("usage", option="--fetch")
    return options["--fetch"], _record(options["--fetch"])


def _check_main(args: List[str]) -> None:
    folder, _ = _folder(parse_options(args, ("--fetch",)))
    ok(check(Path(folder), _files(sys.stdin.buffer.read())))


def _diff_main(args: List[str]) -> None:
    options = parse_options(
        args,
        (
            "--repo",
            "--fetch",
            "--op",
            "--page",
            "--file",
            "--after",
        )
        + APPROVALS,
    )
    folder, record = _folder(options)
    op = options.get("--op")
    if op not in OPS or record.get("op") != op:
        fail("usage", option="--op")
    # the resources each separate yes approved
    approvals: Dict[str, Tuple[str, ...]] = {}
    known = {resource["id"] for resource in record["resources"]}
    for option in APPROVALS:
        ids = _list(options.get(option), option)
        if ids is not None and op != "push_source":
            fail("usage", option=option)
        for rid in ids or []:
            if rid not in known:
                fail("unknown resource", resource=rid)
        approvals[option] = tuple(ids or ())
    earlier = options.get("--after")
    if earlier is not None:
        # a check of two fetch folders: no repo, page or approval
        if op != "push_source":
            fail("usage", option="--op")
        for option in ("--repo", "--page", "--file") + APPROVALS:
            if option in options:
                fail("usage", option=option)
        _record(earlier)
        sent = _preview(earlier, "push_source", "resources")
        ok(after_check(Path(folder), record, sent), overflow_dir=folder)
    page = options.get("--page")
    if page is not None and not (page.isdigit() and int(page) > 0):
        fail("usage", option="--page")
    file = options.get("--file")
    if file is not None and page is None:
        fail("usage", option="--file")
    root = Path(options.get("--repo", record.get("repo", ".")))
    if op == "push_source":
        preview, every, sends = push_diff(
            root,
            Path(folder),
            record,
            approvals["--replace-edited"],
            approvals["--allow-empty"],
            file,
        )
    else:
        preview, every, sends = pull_diff(root, Path(folder), record, file)
    if page is None:
        (Path(folder) / "preview.json").write_text(json.dumps(sends), encoding="utf-8")
        ok(preview, overflow_dir=folder)
    start = (int(page) - 1) * PAGE_LINES
    lines = _shown(every[start : start + PAGE_LINES])
    pages = -(-len(every) // PAGE_LINES)
    ok({"page": int(page), "pages": pages, "lines": lines}, overflow_dir=folder)


def _progress_main(args: List[str]) -> None:
    parse_options(args, ())
    ok(progress(_rows(load_request(sys.stdin.buffer.read()).get("stats"))))


def _apply_main(args: List[str]) -> None:
    options = parse_options(args, ("--repo", "--fetch", "--files"))
    folder, record = _folder(options)
    digests = _preview(folder, "pull_translations", "files")
    named = _list(options.get("--files"), "--files")
    if named is not None:
        for path in named:
            if path not in digests:
                fail("unknown file", path=path)
        digests = {path: digests[path] for path in dict.fromkeys(named)}
    result = apply(
        Path(options.get("--repo", record.get("repo", "."))), Path(folder), digests
    )
    # a skipped file is previewed again from this folder
    if not result["skipped"]:
        shutil.rmtree(folder)
    ok(result)


def _clean_main(args: List[str]) -> None:
    folder, _ = _folder(parse_options(args, ("--fetch",)))
    shutil.rmtree(folder)
    ok({"removed": folder})


def _fetch_main(args: List[str]) -> None:
    options = parse_options(
        args,
        (
            "--repo",
            "--op",
            "--route",
            "--project",
            "--resources",
            "--languages",
            "--after",
        ),
    )
    # after a push, the earlier fetch's operation, route and resources
    after = options.get("--after")
    earlier = {} if after is None else _record(after)
    op = options.get("--op", earlier.get("op"))
    route = options.get("--route", earlier.get("route"))
    ids = _list(options.get("--resources"), "--resources")
    if ids is None and after is not None:
        ids = [resource["id"] for resource in earlier.get("resources", [])]
    if op not in OPS:
        fail("usage", option="--op")
    if route not in ROUTES:
        fail("usage", option="--route")
    request = _request(sys.stdin.buffer.read())
    # the resources the earlier push created exist now, whatever the listing says
    request["resources"]["resources"] += [
        resource["id"].split(".", 1)[1]
        for resource in earlier.get("resources", [])
        if "name" in resource
    ]
    result = fetch(
        Path(options.get("--repo", earlier.get("repo", "."))),
        op,
        route,
        request,
        project=options.get("--project", earlier.get("project")),
        ids=ids,
        names=_list(options.get("--languages"), "--languages"),
    )
    # a result too long to print goes into the fetch folder, which `clean` removes
    ok(result, overflow_dir=result.get("fetch"))


COMMANDS = {
    "check": _check_main,
    "diff": _diff_main,
    "apply": _apply_main,
    "clean": _clean_main,
    "progress": _progress_main,
    "fetch": _fetch_main,
}


def main() -> None:
    args = sys.argv[1:]
    command = COMMANDS.get(args[0]) if args else None
    if command is None:
        fail("usage")
    command(args[1:])


if __name__ == "__main__":
    run(main)
