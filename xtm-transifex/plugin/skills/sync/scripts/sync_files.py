"""Fetch Transifex's copy of the files a push or pull of the source or of translations covers.

`sync_files.py fetch --op push_source|pull_translations|push_translations|pull_source
--route cli|mcp [--repo DIR] [--project SLUG] [--resources IDS] [--languages
CODES] [--after FOLDER]` reads a JSON request on stdin (`resources`, the
project's resources as Transifex lists them; `stats`, the project's language
stats rows, or each resource's rows by its slug, a list as is or as the MCP
tools wrap it (`{"result": [...]}`); `parse`, the parse check's result, or null
but for a translation push; for a source push, `no_strings`, the slugs of listed
resources that hold no strings, which Transifex can't export, so they are
compared with nothing and not downloaded) and prints the scope: the resources
of `.tx/config` in scope, each with its source file, push keys, `minimum_perc`
and languages, `named_unknown` (the languages named that no resource holds), and
the files left out with their reason (a resource whose entry is bad, unsafe or
has no source file
among them). It makes a private folder in the system temporary folder, records
the scope and the repo there in `fetch.json` (the other commands' `--repo`
defaults to it), and prints the `tx pull` commands that fetch
into its `tx/` folder (the CLI route, one per set of languages; the folder gets
a copy of `.tx/config` without its `token` and `password` lines) or the
`download_file` arguments (the MCP route, which leaves out the languages `tx
pull` would skip; a source file's entry has no `mode`). Both leave out a
language with no translations, which `tx pull` would write filled with the
source text, any locale file that is a link, and the languages of a
resource mapped to one file, also by names that differ only by case
(`shared-file`). With `--after`, it fetches
again what an earlier fetch did, the resources that push created included. It
is `blocked`, naming what to ask for, with no `.tx/config`, with several
projects and no `--project`, when a pull through the MCP tools needs a
resource's own stats rows to apply its `minimum_perc`, or when a translation
push has no stats row of a resource at all. It fails when two resources in
scope share a file, also one whose name differs only by case, and when no
section in scope names an organization (legacy `<project>.<resource>` headers).
A `.tx/config` the CLI can't read fails naming the `line`, and the `resource`
whose section holds it or the `field` outside every section, when known (a
field only when it is a `.tx/config` key).
Except on a translation pull, a source file the parse check didn't check (its
`not_checked`, or given to it and in its `not_listed`) is left out as one that
doesn't parse is; and the fetch fails when the check counts more such files
than it names, or, on a translation push, when it passed fewer files (its
`files.checked`, less those it names) than the push would send with the source
files of its resources.

With `--op pull_source` it fetches each source file into `tx/`; the types no
parser here reads, and a resource Transifex lacks, are left out.

With `--op push_translations` the request also holds `languages`, the
project's target languages (as is or wrapped as `stats`), and `parse` may hold
`plural_missing` (the name is older than what it holds: plurals that miss a
form or have an extra category) and `plural_source_plain` (plurals whose source
string is plain text). Per resource
it takes the translation files of the languages named, else of those on disk,
and leaves out a resource Transifex lacks, a language the project lacks, a named
language with no local file, a language `tx push -t -l` would send two local files for (one mapped to
it, the other mapped to it or having it as its local code; with both files), a file that doesn't parse, one the check
didn't check (with its reason), one with plurals Transifex
would refuse (with its key count, and sample keys for the first 5 such files;
`plural-source-plain` before `plural-missing` when it has both), and the
types no parser here reads. It fetches the source and translation files into
`tx/` and, for each language whose stats row reports reviewed strings or that
has no row (the project's rows of a language counted by their most reviewed
strings), the reviewed-mode file into `reviewed/`.

`sync_files.py check --fetch FOLDER` reads `{"files": [{"path", "bytes",
"sha256"}]}` on stdin and says per file whether the fetched file has that size
and SHA-256, never printing either. On the MCP route, `diff` and `apply` read
only the files a check confirmed: a transfer that isn't `done` can leave an
error body at the path, which counts as not fetched.

`sync_files.py diff --fetch FOLDER --op push_source [--repo DIR]
[--replace-edited IDS] [--allow-empty IDS] [--page N [--file PATH]]` compares
each source file with Transifex's copy in the fetch folder, key by key: the
strings added, changed (with both texts) and removed, per resource, with the
`tx push` commands and the `upload_source` arguments that send them. A resource
whose `.tx/config` replaces strings edited in Transifex is held while it has
changed strings, or is sent whole, unless the `--replace-edited` IDS name it;
those resources are sent with that setting. An upload path starting with `~`
or `$` gets `./`, so the command never expands it. A resource the push would leave with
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

`sync_files.py diff --fetch FOLDER --op pull_source [--repo DIR] [--page N
[--file PATH] [--warning]]` compares each fetched source file with the local
one, key by key: per file the strings added, changed (with both texts) and
removed, which the pull adds, replaces and drops, with the keys replaced and
dropped listed in full, and `notes`, the keys whose local developer note it
replaces or drops (left out when none). An Android file's `translatable="false"`
strings are listed as its others are. A file with the same strings, whatever
its layout or notes, is left out, and so is a file that doesn't parse, local
(with the parse rule it breaks, `unparseable` for a plain parse failure) or
fetched (`fetched-unparseable`), and one holding a value no line lists that
Transifex's copy lacks (`unlisted-content`: a JSON number, boolean or null, a
YAML number, boolean or date), which the pull would lose unnamed. It records each local file's SHA-256 in `preview.json`, and `--page`
pages the lines.

`sync_files.py diff --fetch FOLDER --op push_translations [--repo DIR]
[--resources IDS] [--languages CODES] [--page N [--file PATH] [--warning]]`
compares each local translation file with Transifex's copy, key by key: a
non-empty local text that differs is a change, `+` where Transifex has no
translation or the source text (marked `same_as_source`: it may be a
translation equal to it), else `~`; a key the source file lacks is
ignored and counted, a fuzzy PO entry skipped, and a JSON ICU plural compared
by its forms. Per changed key it reads, where the fetch got one, the
reviewed-mode file: a JSON-like file holds the source text for an unreviewed
string, so a key whose text there is Transifex's translation is reviewed, and
one whose translation is the source text can't be told and is counted
(`unclear_untranslated`, left out when none); in the other formats a key with a
text there is reviewed. It prints the reviewed keys the push overwrites, the
`tx push -t` commands and the `upload_translation` arguments, of the resources
IDS and languages CODES when given, with `named_unknown`, the names no language
of the fetch matches, and records the keys it sends with their texts, and
Transifex's texts of the reviewed ones, in `preview.json`. A local file that
doesn't parse is left out with the rule it breaks (`unparseable` for a plain
parse failure), and one whose fetched copy or source doesn't parse as
`fetched-unparseable`.

For either of these two, `warning` counts the keys the source pull replaces or
drops, or the reviewed translations the push overwrites, and names their files;
`--page N --warning` pages those keys instead, with both texts, 50 a page.

`sync_files.py apply --fetch FOLDER [--repo DIR] [--files PATHS]` writes the
fetched copy of each file the pull preview lists (or of `PATHS`) over the local
one, with the local file's UTF-8 byte-order mark and line endings, creating it
and its folders when new; it skips a file changed since the
preview, missing from the fetch or that can't be written. It refuses every
write when a target leaves the repo; `clean` removes the fetch folder after it.

`sync_files.py diff --fetch FOLDER --op push_source --after EARLIER [--failed
PATHS]` checks a push: FOLDER is a fetch made after it, EARLIER the fetch whose preview was
pushed. Per resource sent, an added string must exist with the pushed text, a
changed one hold the pushed text or, unless the push replaced edits, the text
Transifex had (`kept`: its editor's edit stays), and a removed one be gone; the
rest is `not_applied`, with the expected and found texts. A resource sent whole
has no strings to check, one missing from FOLDER is `not_fetched`, and one
whose copy in FOLDER doesn't parse is `unreadable`. A resource whose file is
in `--failed` PATHS, the files whose upload failed, is only `failed`.
With `--op push_translations`, the check is per file and language: each key
sent must hold the pushed text or, for a reviewed one, the text
Transifex had (`kept`: only a reviewer of the language overwrites it); a file
missing from FOLDER is `not_fetched`, one that doesn't parse `unreadable`, one
in `--failed` PATHS `failed`. It
ignores `--resources` and `--languages`: EARLIER's preview holds only the files
it was narrowed to.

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
from typing import (
    AbstractSet,
    Any,
    Callable,
    Dict,
    List,
    NoReturn,
    Optional,
    Sequence,
    Set,
    Tuple,
)

sys.path[:0] = [
    str(Path(__file__).resolve().parent),
    str(Path(__file__).resolve().parents[3] / "scripts"),
]

import android_parser  # noqa: E402
import icu_parser  # noqa: E402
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
UTF8_BOM = b"\xef\xbb\xbf"
# the byte-order marks of UTF-16 and UTF-32, whose line breaks aren't one byte
_WIDE_BOMS = (b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff")
# a `.tx/config` line holding a credential, which no copy of it keeps
_CREDENTIAL = re.compile(rb"\s*(?:token|password)\s*[=:]", re.IGNORECASE)

# the operations that list a file string by string only in the checked formats
CHECKED_OPS = ("push_translations", "pull_source")
OPS = ("push_source", "pull_translations") + CHECKED_OPS
ROUTES = ("cli", "mcp")
PARTS = ("added", "changed", "removed")
# the push's separate yeses: replacing editor edits, and emptying a resource
APPROVALS = ("--replace-edited", "--allow-empty")
# the options naming resources, and the operation that takes each
RESOURCE_OPTIONS = {
    **dict.fromkeys(APPROVALS, "push_source"),
    "--resources": "push_translations",
}
# the values the CLI's INI reader takes as a boolean; it refuses any other
_TRUE = frozenset("1 t T true TRUE True YES yes Yes y ON on On".split())
_FALSE = frozenset("0 f F false FALSE False NO no No n OFF off Off".split())
_COUNTS = ("translated_strings", "reviewed_strings", "total_strings")
# the keys `.tx/config` holds, which an error may name
_CONFIG_KEYS = frozenset(
    (
        "host",
        "lang_map",
        "source_file",
        "file_filter",
        "source_lang",
        "type",
        "minimum_perc",
        "resource_name",
        "replace_edited_strings",
        "keep_translations",
    )
)
_TRANS_KEY = re.compile(r"trans\.[A-Za-z]{2,3}(?:[-_@][A-Za-z0-9]+)*")
# files per `download_file` or `upload_source` call
FILES_PER_CALL = 25
# preview lines in all (and removed or not-applied keys per resource), lines a
# page, and characters a text
MAX_LINES = 20
PAGE_LINES = 50
MAX_TEXT = 80
# why a file is sent whole: Transifex reads what these parsers don't
SENT_WHOLE = ("no-parser", UNSUPPORTED)

# each `.tx/config` type's parser; a JSON plural Transifex refuses is read, as
# the parse check already leaves its file out of a push, and Transifex's own
# copy or a pull's local file can hold one
_PARSERS: Dict[str, Callable[[Path], List[Entry]]] = {
    **{
        fmt: partial(json_parser.parse, fmt=fmt, strict=False)
        for fmt in json_parser.FORMATS
    },
    yaml_parser.RAILS: partial(yaml_parser.parse, fmt=yaml_parser.RAILS),
    yaml_parser.GENERIC: partial(yaml_parser.parse, fmt=yaml_parser.GENERIC),
    po_parser.FORMAT: po_parser.parse,
    # not as a source file: Transifex stores no `translatable="false"` string
    android_parser.FORMAT: android_parser.parse,
    xliff_parser.FORMAT: xliff_parser.parse,
}
# the types whose reviewed-mode file holds the source text for an unreviewed
# string; the others leave it empty or out
SOURCE_FILLED = json_parser.FORMATS
# the types whose ICU plurals Transifex compiles back on one line
ICU_JSON = json_parser.FORMATS
# the types whose files can be listed, string by string, before a translation
# push or a source pull; the others are left to the Transifex editor
CHECKED_TYPES = tuple(_PARSERS)
_YAML_TYPES = (yaml_parser.RAILS, yaml_parser.GENERIC)


def _bad(field: str) -> NoReturn:
    fail("bad input", field=field)


def _unwrapped(value: Any) -> Any:
    """`value` without the `{"result": [...]}` an MCP tool wraps a list in."""
    if (
        isinstance(value, dict)
        and list(value) == ["result"]
        and isinstance(value["result"], list)
    ):
        return value["result"]
    return value


def _rows(stats: Any, slugs: Sequence[str] = ()) -> List[Dict[str, Any]]:
    """Language stats rows, each with `language`, the string counts and
    `resource`: `stats` is the project's rows (a list), or each resource's rows
    by its slug (an object); the stats tools' rows name no resource. Either may
    come wrapped as the MCP tools return it, unless `slugs`, the project's
    resources, hold one named `result`."""
    if "result" not in slugs:
        stats = _unwrapped(stats)
    groups = stats.items() if isinstance(stats, dict) else [(None, stats)]
    found = []
    for slug, rows in groups:
        rows = _unwrapped(rows)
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


def _request(raw: bytes, op: str) -> Dict[str, Any]:
    request = load_request(raw)
    listed = request.get("resources")
    if not tx_config.is_string_list(
        listed.get("resources") if isinstance(listed, dict) else None
    ):
        _bad("resources")
    # the project's target languages, which a translation push alone reads
    request["languages"] = _unwrapped(request.get("languages"))
    if op == "push_translations" and not tx_config.is_string_list(request["languages"]):
        _bad("languages")
    slugs = request["resources"]["resources"]
    request["stats"] = _rows(request.get("stats"), slugs)
    if not tx_config.is_string_list(request.setdefault("no_strings", [])):
        _bad("no_strings")
    parse = request.get("parse")
    # a translation push needs the parse check: Transifex rejects a file with
    # plurals its language doesn't take
    if parse is None and op == "push_translations":
        _bad("parse")
    if parse is not None and not (
        isinstance(parse, dict)
        and isinstance(parse.get("unparseable"), list)
        and all(
            isinstance(item, dict) and isinstance(item.get("file"), str)
            for item in parse["unparseable"]
        )
        and all(
            isinstance(parse.get(name, []), list)
            and all(
                isinstance(item, dict)
                and isinstance(item.get("file"), str)
                and isinstance(item.get("keys"), int)
                and not isinstance(item["keys"], bool)
                and tx_config.is_string_list(item.get("sample"))
                for item in parse.get(name, [])
            )
            for name in ("plural_missing", "plural_source_plain")
        )
        and _skipped_files(parse.get("not_checked", {"count": 0, "sample": []}))
        # the files given to the check that it doesn't list, as given
        and tx_config.is_string_list(parse.get("not_listed", []))
        and _counted(parse.get("files"))
    ):
        _bad("parse")
    return request


def _counted(value: Any) -> bool:
    """The parse check's `files`, when given: `checked` counts the files it
    parsed, those that don't parse or have plurals Transifex refuses included."""
    return value is None or (
        isinstance(value, dict)
        and isinstance(value.get("checked"), int)
        and not isinstance(value["checked"], bool)
    )


def _given(root: Path, path: str) -> str:
    """A path given to the parse check, as `.tx/config` paths are written:
    relative to the repo, `/` separators, no empty or `.` part."""
    if os.path.isabs(path):
        # the folder resolved, not the file: a link stays itself
        real = os.path.join(
            os.path.realpath(os.path.dirname(path)), os.path.basename(path)
        )
        base = os.path.realpath(root)
        if not inside(real, base):
            return path
        path = os.path.relpath(real, base)
    return tx_config.cli_path(path)


def _skipped_files(value: Any) -> bool:
    """The parse check's `not_checked`: `count`, and in `sample` the files it
    names, each with the check's `reason`."""
    return (
        isinstance(value, dict)
        and isinstance(value.get("count"), int)
        and not isinstance(value["count"], bool)
        and isinstance(value.get("sample"), list)
        and all(
            isinstance(item, dict)
            and isinstance(item.get("file"), str)
            and isinstance(item.get("reason"), str)
            for item in value["sample"]
        )
    )


def _config_fault(text: str, message: str) -> Dict[str, Any]:
    """Where `.tx/config` breaks the CLI's reader: the `line`, and the
    `resource` whose section holds it or the `field` outside every section,
    when known; never the text, which in a file that isn't a config may hold a
    secret."""
    lines = text.split("\n")
    found = re.search(r"at line (\d+)", message)
    if found is None:
        # keys above the first section, or in `[DEFAULT]`
        section: Optional[str] = None
        for number, raw in enumerate(lines, 1):
            line = raw.strip()
            header = tx_config._HEADER.match(raw)
            if header is not None:
                section = header.group(1)
            elif line and line[0] not in "#;" and section in (None, "DEFAULT"):
                pair = tx_config._KEY_VALUE.match(line)
                if pair is not None:
                    # a key only when it is one: other text may be a secret
                    name = pair.group(1).strip()
                    known = name in _CONFIG_KEYS or _TRANS_KEY.fullmatch(name)
                    return {"line": number, **({"field": name} if known else {})}
        return {}
    number = int(found.group(1))
    fault: Dict[str, Any] = {"line": number}
    if tx_config._HEADER.match(lines[number - 1]) is None:
        for raw in reversed(lines[: number - 1]):
            header = tx_config._HEADER.match(raw)
            if header is not None:
                parts = tx_config.resource_id(header.group(1))
                if parts is not None:
                    fault["resource"] = f"{parts[1]}.{parts[2]}"
                break
    return fault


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


def _code(name: str, remotes: Set[str], remote_of: Dict[str, str]) -> Optional[str]:
    """The Transifex code a language name matches: one of `remotes` first, else
    a local code of `remote_of`, as its Transifex code."""
    code = match(name, remotes)
    if code is None:
        local = match(name, set(remote_of))
        code = None if local is None else remote_of[local]
    return code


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
        # every Transifex code `lang_map` gives a local code: two that share
        # one file are left out as `shared-file`, never one dropped
        pairs = [
            (None, remote)
            for local in local_codes
            for remote in [r for r, to in item["lang_map"].items() if to == local]
            or [local]
        ]
    else:
        # a Transifex code first: the stats rows' and `lang_map`'s
        remote_pool = remote_codes | set(item["lang_map"])
        local_pool = set(local_codes) | set(item["lang_map"].values())
        local_of = {local: remote_of.get(local, local) for local in local_pool}
        for name in names:
            code = _code(name, remote_pool, local_of)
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
    reviewed: bool = True,
) -> Dict[str, Any]:
    """The scope of `op`, or `{"blocked", "resources"}` naming what to ask for;
    a translation push's reviewed-mode files too, unless `reviewed` is false."""
    if not (root / ".tx" / "config").is_file():
        return {"blocked": "no-config", "resources": []}
    try:
        config = guard_path(root, ".tx/config", written=False)
        text = read_text(config)[0]
    except (OSError, PathRefused, TextDecodeError):
        fail("cannot read the file", path=".tx/config")
    try:
        parsed = tx_config.parse(text)
    except ValueError as exc:
        fail("bad .tx/config", **_config_fault(text, str(exc)))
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
    push = op == "push_translations"
    translations = pull or push
    mcp = route == "mcp"
    remote_slugs = set(request["resources"]["resources"])
    no_strings = set(request.get("no_strings", []))
    parse = request.get("parse") or {}
    unparseable = {item["file"] for item in parse.get("unparseable", [])}
    # files the check skipped, with its reason: none of them is known to parse
    skipped_files = parse.get("not_checked", {"count": 0, "sample": []})
    sample = skipped_files["sample"]
    unchecked = {item["file"]: item["reason"] for item in sample}
    # the check names the files skipped for their format last, so a sample that
    # ends with one leaves out only those, which no operation needs checked
    format_only = bool(sample) and sample[-1]["reason"] == "format"
    if skipped_files["count"] > len(unchecked) and not format_only:
        # the check names only some: any file in scope may be one of the others
        fail(
            "parse check incomplete",
            count=skipped_files["count"],
            named=len(unchecked),
        )
    # files given to the check that it doesn't list, a too-large one beyond
    # those it names among them: none was checked
    for given in parse.get("not_listed", []):
        unchecked.setdefault(_given(root, given), "not-listed")
    # files with plurals Transifex refuses: one missing a form, or one for a
    # source string that is plain text, which needs the source fixed first
    plurals, plain = (
        {
            item["file"]: {"keys": item["keys"], "sample": item["sample"]}
            for item in parse.get(name, [])
        }
        for name in ("plural_missing", "plural_source_plain")
    )
    # the project's languages, which only a translation push reads
    targets = set(request["languages"]) if push else set()
    stats = request["stats"]
    # each language's stats row: a resource's own rows when given, which alone
    # give `minimum_perc`, measured per resource; else the project's
    project_rows: Dict[str, Dict[str, Any]] = {}
    own_rows: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for row in stats:
        if row.get("resource") is None:
            # rows of one language pooled: the most reviewed strings, so a
            # translation push misses none
            pooled = project_rows.get(row["language"], row)
            most = max(row["reviewed_strings"], pooled["reviewed_strings"])
            project_rows[row["language"]] = {**row, "reviewed_strings": most}
        else:
            own_rows.setdefault(row["resource"], {})[row["language"]] = row
    resources: List[Dict[str, Any]] = []
    left_out: List[Dict[str, Any]] = []
    needed: List[str] = []
    # what the fetch gets: per file its `download_file` entry
    files: List[Dict[str, Any]] = []
    matched: Set[str] = set()
    # each file the fetch writes, with its resource: two can't share one
    claimed: Dict[str, str] = {}

    def leave(path: str, reason: str, **detail: Any) -> None:
        left_out.append({"path": path, "reason": reason, **detail})

    def claim(path: str, rid: str) -> None:
        # one file on a case-insensitive disk
        owner = claimed.setdefault(path.casefold(), rid)
        if owner != rid:
            fail("shared path", path=path, resources=[owner, rid])

    def over(path: Path) -> bool:
        """Over the MCP transfer limit; the CLI has none."""
        return mcp and path.is_file() and path.stat().st_size > MCP_LIMIT_BYTES

    def held(
        code: str, path: str, target: Path, sharing: Dict[str, List[str]]
    ) -> Optional[Dict[str, Any]]:
        """Why a translation push leaves a file out, or None."""
        why: Dict[str, Any] = {"language": code}
        # `-l` would add the language to the project
        if code not in targets:
            return {"reason": "not-in-project", **why}
        # `tx push -t` sends whichever of them its map order gives last
        if len(sharing.get(code, [])) > 1:
            return {"reason": "ambiguous-language", **why, "files": sharing[code]}
        if not target.is_file():
            return {"reason": "missing", **why}
        if path in unparseable:
            return {"reason": "unparseable", **why}
        if path in unchecked:
            return {"reason": "not-checked", **why, "check_reason": unchecked[path]}
        if path in plain:
            return {"reason": "plural-source-plain", **why, **plain[path]}
        if path in plurals:
            return {"reason": "plural-missing", **why, **plurals[path]}
        return {"reason": "over-limit", **why} if over(target) else None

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
        # source push or pull doesn't send or write
        bad = item.get("error") in ("lang-map", "unsafe-path")
        if not source or ("error" in item and (translations or bad)):
            leave(source or rid, item.get("error", "no-source-file"))
            continue
        if (root / source).is_symlink():
            leave(source, "symlink")
            continue
        fmt = (item["type"] or "").upper()
        if op in CHECKED_OPS and fmt not in CHECKED_TYPES:
            leave(source, "unsupported-format")
            continue
        source_path = _guarded(root, source, rid)
        new = section["resource"] not in remote_slugs
        # an existing resource with no strings: Transifex can't export it
        holds_none = (
            not new and op == "push_source" and section["resource"] in no_strings
        )
        minimum = _minimum(keys)
        rows = own_rows.get(section["resource"]) or project_rows
        paths: Dict[str, str] = {}
        if pull:
            # before a new resource is left out: a language it alone maps is
            # no unknown one
            paths, found = _languages(parsed, section, item, set(rows), names, root)
            matched |= found
        if new and op != "push_source":
            leave(source, "new-resource")
            continue
        languages: List[Dict[str, Any]] = []
        resource = {
            "id": rid,
            "source_file": source,
            "type": fmt,
            "minimum_perc": minimum,
            "replace_edited_strings": _flag(keys, rid, "replace_edited_strings"),
            "keep_translations": _flag(keys, rid, "keep_translations"),
            "languages": languages,
        }
        if not pull and source in unparseable:
            leave(source, "unparseable")
            continue
        # a source push sends a file of a type the check doesn't read whole
        sent_whole = fmt not in CHECKED_TYPES and unchecked.get(source) == "format"
        if not pull and source in unchecked and not sent_whole:
            leave(source, "not-checked", check_reason=unchecked[source])
            continue
        if not pull and over(source_path):
            leave(source, "over-limit")
            continue
        # per code, the local files on disk `tx push -t -l <code>` sends: those
        # whose Transifex code is <code>, and those whose local code is, which
        # go to their own Transifex code (and add it to the project if missing)
        sharing: Dict[str, List[str]] = {}
        if push:
            paths, found = _languages(parsed, section, item, targets, names, root)
            matched |= found
            remote_of = {local: remote for remote, local in item["lang_map"].items()}
            for local, path in item["translations"].items():
                if path != source:
                    for code in dict.fromkeys([remote_of.get(local, local), local]):
                        sharing.setdefault(code, []).append(path)
        if translations:
            # the languages each file is mapped to, as one file on any disk:
            # `tx pull` would write one over the other, and the hub refuses
            # the whole call
            mapped: Dict[str, List[str]] = {}
            for code, path in paths.items():
                mapped.setdefault(path.casefold(), []).append(code)
            for code, path in paths.items():
                if len(mapped[path.casefold()]) > 1:
                    shared = mapped[path.casefold()]
                    leave(path, "shared-file", language=code, languages=shared)
                    continue
                if _unsafe(path):
                    leave(path, "unsafe-path")
                    continue
                if (root / path).is_symlink():
                    leave(path, "symlink")
                    continue
                target = _guarded(root, path, rid)
                if push:
                    why = held(code, path, target, sharing)
                elif over(target):
                    why = {"reason": "over-limit"}
                # what `tx pull` skips, which the MCP route must skip itself; and
                # a language with no translations, which `tx pull` writes all
                # the same, filled with the source text
                elif (skipped := _skipped(rows.get(code), minimum)) and (
                    mcp or skipped == "no-translations"
                ):
                    why = {"reason": skipped}
                else:
                    why = None
                if why is None:
                    local = item["lang_map"].get(code, code)
                    language = {"remote": code, "local": local, "path": path}
                    if push:
                        # the reviewed-mode file where Transifex reports reviewed
                        # strings, or no row says
                        row = rows.get(code) or project_rows.get(code)
                        language["reviewed"] = reviewed and (
                            row is None or row["reviewed_strings"] > 0
                        )
                    languages.append(language)
                else:
                    leave(path, **why)
        if (
            pull
            and mcp
            and minimum > 0
            and languages
            and section["resource"] not in own_rows
        ):
            needed.append(rid)
        # with no rows, the push can't tell whether it overwrites reviewed strings
        if push and reviewed and languages and not rows:
            needed.append(rid)
        if new:
            # a new resource has nothing to fetch
            resource["name"] = keys.get("resource_name") or Path(source).name
        elif holds_none:
            resource["no_strings"] = True
        else:
            # a pull mustn't write another resource's source file either
            claim(source, rid)
        # a source file has no mode: the transfer tools take one for a
        # translation only
        if not new and not holds_none and not pull and (languages or not translations):
            files.append(
                {"resource": section["resource"], "language": None, "path": source}
            )
        for language in languages:
            claim(language["path"], rid)
            entry = {
                "resource": section["resource"],
                "language": language["remote"],
                "mode": "default",
                "path": language["path"],
            }
            files.append(entry)
            if language.get("reviewed"):
                files.append({**entry, "mode": "reviewed"})
        resources.append(resource)

    counted = parse.get("files")
    if push and counted is not None:
        # a translation file the check neither named nor passed: it may not
        # parse. The check passed `checked` less the files it names, and it
        # counts the source files given to it: those of the resources a
        # translation is pushed for.
        pushed = len(
            {f["path"] for f in files if f["language"] is not None}
            | {r["source_file"] for r in resources if r["languages"]}
        )
        passed = counted["checked"] - len(unparseable) - len(plurals.keys() | plain)
        if pushed > passed:
            fail("parse check incomplete", in_scope=pushed, passed=passed)

    # sample keys for the first files that need a translator only
    for entry in [entry for entry in left_out if "sample" in entry][5:]:
        del entry["sample"]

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
    commands = download = None
    if mcp:
        fetched = []
        for f in files:
            sub = "reviewed" if f.get("mode") == "reviewed" else "tx"
            fetched.append({**f, "path": f"{sub}/{f['path']}"})
        download = _calls(organization, project, fetched)
    else:
        # without a credential line: a run abandoned at a question leaves the
        # folder behind
        lines = config.read_bytes().splitlines(keepends=True)
        copy = b"".join(line for line in lines if not _CREDENTIAL.match(line))
        # the translation push compares with a reviewed-mode fetch too
        for sub in ("tx", "reviewed") if push and reviewed else ("tx",):
            (folder / sub / ".tx").mkdir(parents=True)
            (folder / sub / ".tx" / "config").write_bytes(copy)
        # one command per folder and set of languages, so no resource gets
        # another's
        groups: Dict[Tuple[str, str], List[str]] = {}
        for resource in resources:
            if (
                "name" in resource
                or resource.get("no_strings")
                or (translations and not resource["languages"])
            ):
                continue
            codes = ",".join(lang["remote"] for lang in resource["languages"])
            # a push compares every language, whatever `minimum_perc` says
            base = "-t -f" if pull else "-s -t -f --minimum-perc 0"
            options = f"{base} -l {shlex.quote(codes)}" if translations else "-s -f"
            groups.setdefault(("tx", options), []).append(resource["id"])
            marked = [
                lang["remote"] for lang in resource["languages"] if lang.get("reviewed")
            ]
            if marked:
                flags = (
                    "-t -f -m reviewed --minimum-perc 0"
                    f" -l {shlex.quote(','.join(marked))}"
                )
                groups.setdefault(("reviewed", flags), []).append(resource["id"])
        commands = [
            f"cd {shlex.quote(str(folder / sub))} && tx pull {options}"
            f" -r {shlex.quote(','.join(rids))}"
            for (sub, options), rids in groups.items()
        ]
    result = {
        "blocked": None,
        "fetch": str(folder),
        "route": route,
        "organization": organization,
        "project": project,
        "resources": resources,
        "named_unknown": [n for n in dict.fromkeys(names or []) if n not in matched]
        if translations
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
    # only such a folder, which `clean` removes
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


def _confirmed(folder: Path) -> Set[str]:
    """The fetched files `check` confirmed, by their path in the fetch folder."""
    try:
        found = json.loads((folder / "checked.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return set(found) if isinstance(found, list) else set()


def _present(folder: Path, fetched: Path, name: str) -> bool:
    """Whether the fetch holds `name`, at `fetched`. On the MCP route only a
    file `check` confirmed counts: a transfer that isn't `done` can leave an
    error body at the path."""
    if not fetched.is_file():
        return False
    return _record(str(folder)).get("route") != "mcp" or name in _confirmed(folder)


def check(folder: Path, files: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Each fetched file against the size and SHA-256 Transifex reported for it.
    It records the files that match, with those an earlier check confirmed."""
    _record(str(folder))
    results = []
    confirmed = _confirmed(folder)
    for file in files:
        reason = _mismatch(folder, file)
        results.append({"path": file["path"], "ok": reason is None, "reason": reason})
        if reason is None:
            confirmed.add(file["path"])
        else:
            confirmed.discard(file["path"])
    (folder / "checked.json").write_text(json.dumps(sorted(confirmed)), "utf-8")
    return {"ok": all(r["ok"] for r in results), "files": results}


def _strings(
    entries: List[Entry], fallback: bool = True
) -> Dict[str, Tuple[Any, Optional[str]]]:
    """Each key's text, or map of plural forms, and note, with CRLF read as LF.
    With `fallback`, a bilingual source file's string is its source text where
    it has no target: the singular for the first plural form, the plural for
    the others. A translation file's has none.
    A note of only blanks is none: Transifex stores "\n" for a PO entry with none.
    """
    found: Dict[str, Tuple[Any, Optional[str]]] = {}
    for entry in entries:
        source = entry.source if fallback else None
        if entry.plurals:
            forms = entry.plurals
            if not any(forms.values()) and source is not None:
                plural = entry.source_plural or source
                forms = {k: plural if i else source for i, k in enumerate(forms)}
            text: Any = {k: v.replace("\r\n", "\n") for k, v in forms.items()}
        else:
            text = (entry.text or source or "").replace("\r\n", "\n")
        note = entry.note
        found[entry.key] = (
            text,
            note.replace("\r\n", "\n") if note and note.strip() else None,
        )
    return found


def compare(local: List[Entry], remote: List[Entry]) -> Dict[str, Any]:
    """The local strings against Transifex's, by key: those only local are added,
    those only in Transifex removed, and those whose texts differ changed, with
    both texts; there is no base to say which side changed. A string whose text
    is the same counts in `note_only` when its note differs, in `limit_only`
    when its character limit does, and in `meta_only` when either does: a
    source push sends both with the file.
    """
    mine, theirs = _strings(local), _strings(remote)
    limits = {entry.key: entry.limit for entry in local}
    old_limits = {entry.key: entry.limit for entry in remote}
    changed = []
    note_only = limit_only = meta_only = 0
    for key in sorted(mine.keys() & theirs.keys()):
        (text, note), (old, old_note) = mine[key], theirs[key]
        if text != old:
            changed.append({"key": key, "text": text, "transifex": old})
            continue
        new_note = note != old_note
        new_limit = limits.get(key) != old_limits.get(key)
        note_only += new_note
        limit_only += new_limit
        meta_only += new_note or new_limit
    return {
        "added": [
            {"key": k, "text": mine[k][0]} for k in sorted(mine.keys() - theirs.keys())
        ],
        "changed": changed,
        "note_only": note_only,
        "limit_only": limit_only,
        "meta_only": meta_only,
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
            if k in ("op", "file", "untranslated", "same_as_source")
            else _cut(v)
            for k, v in line.items()
        }
        for line in lines
    ]


def _windows(
    entries: List[Dict[str, Any]], first: Callable[[Dict[str, Any]], bool]
) -> None:
    """Cut each entry's `lines` to the preview's MAX_LINES in all, the lines
    `first` picks across every file before any other, and set `lines_more`."""
    room = MAX_LINES
    picked: List[List[Dict[str, Any]]] = [[] for _ in entries]
    for wanted in (True, False):
        for chosen, entry in zip(picked, entries):
            for line in entry["lines"]:
                if room and first(line) == wanted:
                    chosen.append(line)
                    room -= 1
    for chosen, entry in zip(picked, entries):
        entry["lines_more"] = len(entry["lines"]) - len(chosen)
        entry["lines"] = _shown(chosen)


def _window(lines: List[Dict[str, Any]], room: int) -> Tuple[List[Dict[str, Any]], int]:
    """The preview lines that fit in `room`, cut, and how many it leaves out."""
    shown = _shown(lines[:room])
    return shown, len(lines) - len(shown)


def _warning(warned: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The files the warning lines `warned` name, and how many keys they hold."""
    return {
        "files": list(dict.fromkeys(w["file"] for w in warned)),
        "count": len(warned),
    }


def _entries(fmt: str, path: Path, name: str, source: bool = False) -> List[Entry]:
    parser = _PARSERS[fmt]
    if source and fmt == android_parser.FORMAT:
        # a source file's `translatable="false"` strings are strings of it too
        parser = partial(android_parser.parse, source=True)
    try:
        return parser(path)
    except OSError:
        fail("cannot read the file", path=name)


def _parsed(
    fmt: str, *files: Optional[Tuple[Path, str]], source: bool = False
) -> Tuple[List[List[Entry]], Optional[str]]:
    """Each file's entries, a path and its name or None for no file, read as
    source files when `source` says; or none and why a file isn't read: no
    parser, or the parse rule it breaks."""
    reason = "no-parser"
    if fmt in _PARSERS:
        try:
            return [
                _entries(fmt, *file, source=source) if file else [] for file in files
            ], None
        except ParseError as exc:
            reason = exc.rule
        except RecursionError:
            reason = "file-parse"
    return [[] for _ in files], reason


def _typed_values(fmt: str, path: Path, name: str) -> Set[Tuple[str, str]]:
    """The values of a JSON or YAML file that aren't strings, so no parser here
    lists them (numbers, booleans and JSON's nulls, YAML's dates), each by its
    key with its text, and an ARB file's metadata; none for another type."""
    if fmt not in (*json_parser.FORMATS, *_YAML_TYPES):
        return set()
    try:
        text = read_text(path)[0]
    except (OSError, TextDecodeError):
        fail("cannot read the file", path=name)
    if fmt in _YAML_TYPES:
        return yaml_parser.typed_values(text)
    found: Set[Tuple[str, str]] = set()

    def walk(value: Any, key: Tuple[Any, ...]) -> None:
        if isinstance(value, dict):
            for field, child in value.items():
                walk(child, (*key, field))
        elif isinstance(value, list):
            for position, child in enumerate(value):
                walk(child, (*key, position))
        elif not isinstance(value, str):
            found.add((json.dumps(key), json.dumps(value)))

    root = json.loads(text)
    walk(root, ())
    if fmt == json_parser.ARB and isinstance(root, dict):
        found |= _arb_unlisted(root)
    return found


def _arb_unlisted(root: Dict[str, Any]) -> Set[Tuple[str, str]]:
    """What an ARB file holds that no string lists: its metadata (but the
    descriptions, which are notes, and an object left empty without them) and
    the text of a key whose `type` makes it no string, such as an image path."""
    found: Set[Tuple[str, str]] = set()
    for key, value in root.items():
        if not key.startswith("@"):
            meta = root.get("@" + key)
            kind = meta.get("type", "text") if isinstance(meta, dict) else "text"
            if kind != "text":
                found.add((json.dumps([key]), json.dumps(value)))
            continue
        if isinstance(value, dict) and not key.startswith("@@"):
            value = {
                k: v
                for k, v in value.items()
                if not (k == "description" and isinstance(v, str))
            }
            if not value:
                continue
        found.add((json.dumps([key]), json.dumps(value, sort_keys=True)))
    return found


def _compare_files(
    fmt: str, local: Optional[Tuple[Path, str]], remote: Optional[Tuple[Path, str]]
) -> Tuple[Dict[str, Any], Optional[Dict[str, str]]]:
    """`compare` of two files, each a path and its name or None for no file; or,
    for a file no parser reads, why, as `whole`."""
    (mine, theirs), reason = _parsed(fmt, local, remote)
    return compare(mine, theirs), None if reason is None else {"reason": reason}


def _upload(slug: str, path: str, local: Path, fmt: str, **more: Any) -> Dict[str, Any]:
    """A local file's `upload_source` or `upload_translation` entry. A path
    starting with `~` or `$` gets `./`, so the command never expands it."""
    return {
        "resource": slug,
        "path": f"./{path}" if path.startswith(("~", "$")) else path,
        "bytes": local.stat().st_size,
        "sha256": _sha256(local),
        "i18n_format": fmt,
        **more,
    }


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
    for resource in sorted(resources, key=lambda r: r["source_file"]):
        rid, source, fmt = resource["id"], resource["source_file"], resource["type"]
        local = _guarded(root, source, rid)
        create = "name" in resource
        blank = create or resource.get("no_strings")
        fetched = _guarded(folder, f"tx/{source}", rid)
        if not local.is_file():
            left_out.append({"path": source, "reason": "missing"})
            continue
        if not blank and not _present(folder, fetched, f"tx/{source}"):
            left_out.append({"path": source, "reason": "not-fetched"})
            continue
        remote = None if blank else (fetched, f"tx/{source}")
        found, whole = _compare_files(fmt, (local, source), remote)
        if whole is not None and whole["reason"] not in SENT_WHOLE:
            # a source file that doesn't parse is fixed before it is pushed
            left_out.append({"path": source, **whole})
            continue
        changed = len(found["changed"]) + found["meta_only"]
        lines = sorted(
            [{"op": "+", **line, "transifex": None} for line in found["added"]]
            + [{"op": "~", **line} for line in found["changed"]],
            key=lambda line: line["key"],
        )
        every += [{"file": source, **line} for line in lines]
        # a file sent whole may hold changed strings too; a new one holds none
        edited = not create and (changed > 0 or whole is not None)
        replacing = edited and rid in approved
        # only a text change can replace an edit made in Transifex's editor
        texts = not create and (bool(found["changed"]) or whole is not None)
        held = texts and resource["replace_edited_strings"] and not replacing
        # an existing resource the push would leave with no strings: a file
        # sent whole has no strings to count, so one that holds nothing
        if whole is not None:
            empties = not create and not local.read_bytes().strip()
        else:
            empties = bool(
                not create
                and found["removed"]
                and not (found["added"] or found["changed"] or found["meta_only"])
                and not _entries(fmt, local, source)
            )
        results.append(
            {
                "id": rid,
                "create": create,
                "no_strings": bool(resource.get("no_strings")),
                "added": len(found["added"]),
                "changed": changed,
                "removed": len(found["removed"]),
                "note_only": found["note_only"],
                "limit_only": found["limit_only"],
                # the CLI's `keep_translations` off: a changed text loses its
                # translations, unless Transifex keeps its own text
                "translations_reset": 0
                if resource["keep_translations"]
                else len(found["changed"]),
                # windowed after the loop, replaced text before added keys
                "lines": lines,
                "lines_more": 0,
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
            _upload(
                rid.split(".", 1)[1],
                source,
                local,
                fmt,
                **name,
                replace_edited_strings=replacing,
                keep_translations=resource["keep_translations"],
            )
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
    _windows(results, lambda line: line["op"] != "+")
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
    return _texts(entries, fallback=True)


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
    for path, code, resource in targets:
        rid = resource["id"]
        local = _guarded(root, path, rid)
        fetched = _guarded(folder, f"tx/{path}", rid)
        if not _present(folder, fetched, f"tx/{path}"):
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
        every += [{"file": path, **line} for line in lines]
        files.append(
            {
                "path": path,
                "language": code,
                "action": "write" if digest else "create",
                "changes": len(lines),
                "replaced": sum(
                    line["local"] is not None and line["transifex"] is not None
                    for line in lines
                ),
                "added": sum(line["local"] is None for line in lines),
                "dropped": sum(line["transifex"] is None for line in lines),
                "untranslated": untranslated,
                # windowed after the loop: only what replaces or drops local
                # text, as added keys are counted, never listed
                "lines": [line for line in lines if line["local"] is not None],
                "lines_more": 0,
            }
        )
    _windows(files, lambda line: True)
    preview = {
        "files": files,
        "whole": whole,
        "left_out": left_out,
        "nothing": not files and not whole,
    }
    return preview, every, {"op": "pull_translations", "files": digests}


def source_diff(
    root: Path,
    folder: Path,
    record: Dict[str, Any],
    only: Optional[str] = None,
    warning: bool = False,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]]:
    """The pull preview of a `pull_source` fetch, or of its file `only`; every
    preview line, or with `warning` every warning line, in its order, each with
    its file; and each local file's SHA-256, None for one the pull creates. A
    string whose text differs is replaced, one only local is dropped, and both
    lists are never cut.
    """
    resources = sorted(
        (r for r in record["resources"] if only in (None, r["source_file"])),
        key=lambda r: r["source_file"],
    )
    if not resources and only is not None:
        fail("unknown file", path=only)
    files: List[Dict[str, Any]] = []
    left_out: List[Dict[str, str]] = []
    every: List[Dict[str, Any]] = []
    digests: Dict[str, Optional[str]] = {}
    room = MAX_LINES

    def line(op: str, key: str, local: Any, transifex: Any) -> Dict[str, Any]:
        return {"key": key, "op": op, "local": local, "transifex": transifex}

    for resource in resources:
        rid, path = resource["id"], resource["source_file"]
        local = _guarded(root, path, rid)
        fetched = _guarded(folder, f"tx/{path}", rid)
        if not _present(folder, fetched, f"tx/{path}"):
            left_out.append({"path": path, "reason": "not-fetched"})
            continue
        digest = _sha256(local)
        if digest is not None and filecmp.cmp(local, fetched, shallow=False):
            continue
        fmt = resource["type"]
        (mine,), bad = _parsed(
            fmt, None if digest is None else (local, path), source=True
        )
        # a local file that doesn't parse would lose its strings unlisted
        if bad is not None:
            reason = "unparseable" if bad == "file-parse" else bad
            left_out.append({"path": path, "reason": reason})
            continue
        (remote,), bad = _parsed(fmt, (fetched, f"tx/{path}"), source=True)
        if bad is not None:
            left_out.append({"path": path, "reason": "fetched-unparseable"})
            continue
        # a key only in Transifex has no local text, nor one only local its own
        found = compare(mine, remote)
        ours, theirs = _strings(mine), _strings(remote)
        lines = sorted(
            [line("added", key, None, theirs[key][0]) for key in found["removed"]]
            + [
                line("changed", k["key"], k["text"], k["transifex"])
                for k in found["changed"]
            ]
            + [line("removed", k["key"], k["text"], None) for k in found["added"]],
            key=lambda each: each["key"],
        )
        if not lines:
            continue
        # the pull writes Transifex's whole file: a local value that is no
        # string, which no line lists, would be lost unnamed
        if digest is not None and _typed_values(fmt, local, path) - _typed_values(
            fmt, fetched, f"tx/{path}"
        ):
            left_out.append({"path": path, "reason": "unlisted-content"})
            continue
        # the local developer notes the pull replaces or drops
        notes = found["note_only"] + sum(
            ours[k["key"]][1] != theirs[k["key"]][1] for k in found["changed"]
        )
        digests[path] = digest
        shown, more = _window(lines, room)
        room -= len(shown)
        every += [{"file": path, **each} for each in lines]
        files.append(
            {
                "path": path,
                "id": rid,
                "changes": len(lines),
                **({"notes": notes} if notes else {}),
                "lines": shown,
                "lines_more": more,
                "added": sum(e["op"] == "added" for e in lines),
                "replaced": [_display(e["key"]) for e in lines if e["op"] == "changed"],
                "dropped": [_display(e["key"]) for e in lines if e["op"] == "removed"],
            }
        )
    warned = [each for each in every if each["op"] != "added"]
    preview = {
        "files": files,
        "warning": _warning(warned),
        "left_out": left_out,
        "nothing": not files,
    }
    sends = {"op": "pull_source", "files": digests}
    return preview, warned if warning else every, sends


def _texts(entries: List[Entry], *, fallback: bool) -> Dict[str, Any]:
    """`_strings` without the notes, with or without a bilingual file's source
    text as `fallback` says."""
    return {key: text for key, (text, _) in _strings(entries, fallback).items()}


def _icu_forms(text: str) -> Optional[Tuple[Any, ...]]:
    """A JSON value as written that holds an ICU plural, as its parts with the
    layout between them dropped and each argument's forms sorted; or None for
    any other text, or one that doesn't parse."""
    try:
        decoded = json.loads(f'"{text}"')
    except ValueError:
        return None
    message = icu_parser.parse(decoded)
    if message.errors or not any(
        argument.type in icu_parser.PLURAL_TYPES
        for argument in icu_parser.arguments(message)
    ):
        return None
    return _icu_parts(message.nodes)


def _icu_parts(nodes: List[icu_parser.Node]) -> Tuple[Any, ...]:
    parts: List[Any] = []
    for node in nodes:
        if isinstance(node, icu_parser.Text):
            # one text, however the parser split it
            if parts and isinstance(parts[-1], str):
                parts[-1] += node.value
            else:
                parts.append(node.value)
        elif isinstance(node, icu_parser.Pound):
            parts.append(("#",))
        else:
            forms = sorted((b.selector, _icu_parts(b.nodes)) for b in node.branches)
            style = node.style.strip()
            parts.append((node.name, node.type, style, node.offset, tuple(forms)))
    return tuple(parts)


def _same(fmt: str, text: Any, other: Any) -> bool:
    """Two texts of a key alike as Transifex stores them: a JSON ICU plural by
    its forms, which Transifex writes back with its own layout."""
    if text == other:
        return True
    if fmt not in ICU_JSON or not (isinstance(text, str) and isinstance(other, str)):
        return False
    forms = _icu_forms(text)
    return forms is not None and forms == _icu_forms(other)


def _filled(text: Any) -> bool:
    return any(text.values()) if isinstance(text, dict) else bool(text)


def translation_diff(
    root: Path,
    folder: Path,
    record: Dict[str, Any],
    ids: Optional[List[str]] = None,
    names: Optional[List[str]] = None,
    only: Optional[str] = None,
    warning: bool = False,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]]:
    """The push preview of a `push_translations` fetch, of the resources `ids`
    and languages `names` when given, or of its file `only`; every preview line,
    or with `warning` every warning line with Transifex's text, in its order,
    each with its file; and per resource and language the keys the push
    changes, with their local texts. A name no language of the fetch matches is
    named in `named_unknown`.
    """
    # per resource, the Transifex codes of the languages named, as `fetch`
    # matches them
    named_codes: Dict[str, Set[str]] = {}
    matched: Set[str] = set()
    for resource in record["resources"]:
        remote_of = {lang["local"]: lang["remote"] for lang in resource["languages"]}
        codes = named_codes[resource["id"]] = set()
        for name in names or []:
            code = _code(name, set(remote_of.values()), remote_of)
            if code is not None:
                codes.add(code)
                matched.add(name)
    targets = sorted(
        (
            (language, resource)
            for resource in record["resources"]
            if ids is None or resource["id"] in ids
            for language in resource["languages"]
            if (names is None or language["remote"] in named_codes[resource["id"]])
            and only in (None, language["path"])
        ),
        key=lambda target: target[0]["path"],
    )
    if not targets and only is not None:
        fail("unknown file", path=only)
    files: List[Dict[str, Any]] = []
    left_out: List[Dict[str, str]] = []
    every: List[Dict[str, Any]] = []
    warned: List[Dict[str, Any]] = []
    uploads: List[Dict[str, Any]] = []
    sent: Dict[str, Dict[str, Dict[str, Any]]] = {}
    # the reviewed translations the push overwrites, with Transifex's texts
    overwrites: Dict[str, Dict[str, Dict[str, Any]]] = {}
    # each resource's fetched source file: its texts, or why it isn't read
    sources: Dict[str, Tuple[Dict[str, Any], Optional[str]]] = {}
    room = MAX_LINES
    for language, resource in targets:
        rid, fmt = resource["id"], resource["type"]
        path, code = language["path"], language["remote"]
        local = _guarded(root, path, rid)
        source_name = f"tx/{resource['source_file']}"
        copies = [f"tx/{path}", source_name]
        if language["reviewed"]:
            copies.append(f"reviewed/{path}")
        fetched = [(_guarded(folder, name, rid), name) for name in copies]
        where = {"path": path, "language": code}
        if not local.is_file():
            left_out.append({**where, "reason": "missing"})
            continue
        # a reviewed file the fetch lacks too: its reviewed keys can't be told
        if not all(_present(folder, found, name) for found, name in fetched):
            left_out.append({**where, "reason": "not-fetched"})
            continue
        if filecmp.cmp(local, fetched[0][0], shallow=False):
            continue
        (ours,), reason = _parsed(fmt, (local, path))
        if reason is not None:
            reason = "unparseable" if reason == "file-parse" else reason
            left_out.append({**where, "reason": reason})
            continue
        if rid not in sources:
            (entries,), reason = _parsed(fmt, fetched[1])
            sources[rid] = _texts(entries, fallback=True), reason
        source_texts, reason = sources[rid]
        if reason is None:
            parsed, reason = _parsed(fmt, *fetched[:1], *fetched[2:])
        # Transifex's copy, the source file's or the translation's
        if reason is not None:
            left_out.append({**where, "reason": "fetched-unparseable"})
            continue
        mine, theirs = (
            _texts(ours, fallback=False),
            _texts(parsed[0], fallback=False),
        )
        reviewed_texts = _texts(parsed[1], fallback=False) if len(parsed) > 1 else None
        # Transifex skips a fuzzy PO translation
        fuzzy = {entry.key for entry in ours if "fuzzy" in entry.flags}
        lines: List[Dict[str, Any]] = []
        overwritten: List[str] = []
        reviewed_keys: Dict[str, Any] = {}
        unclear = 0
        ignored = 0
        for key, text in sorted(mine.items()):
            if key not in source_texts:
                ignored += 1
                continue
            old = theirs.get(key)
            if key in fuzzy or not _filled(text) or _same(fmt, text, old):
                continue
            # Transifex gives the source text for a string it has no translation of
            as_source = _same(fmt, old, source_texts[key])
            untranslated = not _filled(old) or as_source
            line = {
                "key": key,
                "op": "+" if untranslated else "~",
                "transifex": None if untranslated else old,
                "local": text,
                # possibly a translation equal to the source text
                **({"same_as_source": True} if as_source else {}),
            }
            lines.append(line)
            if reviewed_texts is None:
                continue
            if fmt not in SOURCE_FILLED:
                reviewed = _filled(reviewed_texts.get(key))
            elif as_source:
                # reviewed as the source text, or untranslated: counted only.
                # After the push it must hold the pushed text: still the source
                # text, it isn't confirmed
                unclear += 1
                continue
            else:
                reviewed = old is not None and _same(fmt, reviewed_texts.get(key), old)
            if reviewed:
                overwritten.append(_display(key))
                warned.append({"file": path, **line, "transifex": old})
                reviewed_keys[key] = old
        if not lines:
            continue
        if reviewed_keys:
            overwrites.setdefault(rid, {})[code] = reviewed_keys
        # the preview lists only the translations it replaces; new ones are counted
        shown, more = _window([line for line in lines if line["op"] == "~"], room)
        room -= len(shown)
        every += [{"file": path, **line} for line in lines]
        slug = rid.split(".", 1)[1]
        new = sum(line["op"] == "+" for line in lines)
        files.append(
            {
                "path": path,
                "id": rid,
                "resource": slug,
                "language": code,
                "changes": len(lines),
                # strings with no translation in Transifex yet, and replaced ones
                "new": new,
                "changed": len(lines) - new,
                "lines": shown,
                "lines_more": more,
                "reviewed_overwritten": overwritten,
                **({"unclear_untranslated": unclear} if unclear else {}),
                "ignored_keys": ignored,
            }
        )
        uploads.append(_upload(slug, path, local, fmt, language=code))
        sent.setdefault(rid, {})[code] = {line["key"]: line["local"] for line in lines}
    # one command per set of languages, so no resource gets another's
    groups: Dict[str, List[str]] = {}
    for rid, languages in sent.items():
        groups.setdefault(",".join(sorted(languages)), []).append(rid)
    preview = {
        "project": f"{record['organization']}/{record['project']}",
        "files": files,
        "warning": _warning(warned),
        "named_unknown": [n for n in dict.fromkeys(names or []) if n not in matched],
        "left_out": left_out,
        "commands": {
            "cli": [
                f"tx push -t -f -l {shlex.quote(joined)} -r {shlex.quote(','.join(rids))}"
                for joined, rids in groups.items()
            ],
            "mcp": {
                "upload_translation": _calls(
                    record["organization"], record["project"], uploads
                )
            },
        },
        "nothing": not files,
    }
    sends = {"op": "push_translations", "resources": sent, "reviewed": overwrites}
    return preview, warned if warning else every, sends


def _unsent(failed: AbstractSet[str], paths: Set[str]) -> None:
    """A `failed` path the push didn't send is a usage error."""
    for path in sorted(failed - paths):
        fail("unknown file", path=path)


def after_check(
    folder: Path,
    record: Dict[str, Any],
    sent: Dict[str, Any],
    failed: AbstractSet[str] = frozenset(),
) -> Dict[str, Any]:
    """What a push sent (`sent`, from its preview record) against the fetch
    made after it: per resource, how many strings added, changed and removed
    Transifex holds as pushed, the changed ones it kept as its own text, and
    those not applied, with the expected and found texts. A resource whose
    source file is in `failed`, an upload that failed, is only `failed`: its
    strings unchanged would look kept.
    """
    sources = {resource["id"]: resource for resource in record["resources"]}
    for rid in sent:
        if rid not in sources:
            fail("unknown resource", resource=rid)
    _unsent(failed, {sources[rid]["source_file"] for rid in sent})
    results: List[Dict[str, Any]] = []
    for rid in sorted(sent):
        source = sources[rid]["source_file"]
        if source in failed:
            results.append({"id": rid, "failed": True})
            continue
        fetched = _guarded(folder, f"tx/{source}", rid)
        if not _present(folder, fetched, f"tx/{source}"):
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
            for problem in ("failed", "not_fetched", "unreadable", "not_applied")
        ),
        "resources": results,
    }


def translation_after(
    folder: Path,
    record: Dict[str, Any],
    sent: Dict[str, Any],
    reviewed: Dict[str, Any],
    failed: AbstractSet[str] = frozenset(),
) -> Dict[str, Any]:
    """What a translation push sent (`sent`, from the preview record of the
    earlier fetch `record`) against the fetch made after it: per file and
    language, how many pushed strings Transifex holds as pushed, the reviewed
    ones it kept as they were (of `reviewed`), and those it doesn't hold, with
    the expected and found texts. A file in `failed`, an upload that failed,
    is only `failed`.
    """
    targets = sorted(
        (
            (language, resource)
            for resource in record["resources"]
            for language in resource["languages"]
            if language["remote"] in sent.get(resource["id"], {})
        ),
        key=lambda target: target[0]["path"],
    )
    _unsent(failed, {language["path"] for language, _ in targets})
    results: List[Dict[str, Any]] = []
    for language, resource in targets:
        rid, path, code = resource["id"], language["path"], language["remote"]
        where = {"path": path, "id": rid, "language": code}
        if path in failed:
            results.append({**where, "failed": True})
            continue
        fetched = _guarded(folder, f"tx/{path}", rid)
        if not _present(folder, fetched, f"tx/{path}"):
            # not fetched after the push: its push isn't confirmed
            results.append({**where, "not_fetched": True})
            continue
        (entries,), reason = _parsed(resource["type"], (fetched, f"tx/{path}"))
        if reason is not None:
            results.append({**where, "unreadable": reason})
            continue
        now = _texts(entries, fallback=False)
        pushed = sent[rid][code]
        # only a reviewer of the language overwrites a reviewed translation
        before = reviewed.get(rid, {}).get(code, {})
        kept: List[str] = []
        misses: List[Dict[str, Any]] = []
        fmt = resource["type"]
        for key, text in sorted(pushed.items()):
            found = now.get(key)
            if _same(fmt, found, text):
                continue
            if key in before and _same(fmt, found, before[key]):
                kept.append(_display(key))
            else:
                # the key as stored: the page shows it as the file does
                misses.append({"key": key, "expected": text, "found": found})
        shown, more = _window(misses, MAX_LINES)
        results.append(
            {
                **where,
                "expected": len(pushed),
                "found": len(pushed) - len(misses) - len(kept),
                "kept": kept,
                "not_applied": shown,
                "not_applied_more": more,
            }
        )
    return {
        "ok": not any(
            r.get(problem)
            for r in results
            for problem in ("failed", "not_fetched", "unreadable", "not_applied")
        ),
        "files": results,
    }


def _as_local(data: bytes, local: bytes) -> bytes:
    """`data` with the local file's UTF-8 byte-order mark, or none, and its line
    endings, CRLF or LF, when it has a line break: a pull changes strings, not
    the file's layout. A UTF-16 or UTF-32 file is kept as Transifex sent it."""
    if data.startswith(_WIDE_BOMS) or local.startswith(_WIDE_BOMS):
        return data
    if data.startswith(UTF8_BOM):
        data = data[len(UTF8_BOM) :]
    end = local.find(b"\n")
    if end >= 0:
        data = data.replace(b"\r\n", b"\n")
        if local[end - 1 : end] == b"\r":
            data = data.replace(b"\n", b"\r\n")
    return UTF8_BOM + data if local.startswith(UTF8_BOM) else data


def _write(fetched: Path, target: Path, new: bool, mask: int) -> None:
    """Replace `target` with `fetched`, in the target's byte-order mark and line
    endings, through a temporary file beside it."""
    data = fetched.read_bytes()
    if not new:
        data = _as_local(data, target.read_bytes())
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    os.close(handle)
    try:
        Path(temporary).write_bytes(data)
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
        if not _present(folder, fetched, f"tx/{path}"):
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
    # the one option without a value; a second one is a usage error
    warning = "--warning" in args
    if warning:
        args = args[:]
        args.remove("--warning")
    options = parse_options(
        args,
        (
            "--repo",
            "--fetch",
            "--op",
            "--page",
            "--file",
            "--after",
            "--failed",
            "--resources",
            "--languages",
        )
        + APPROVALS,
    )
    folder, record = _folder(options)
    op = options.get("--op")
    if op not in OPS or record.get("op") != op:
        fail("usage", option="--op")
    # the resources each option names, and the operation that takes it: the
    # source push's separate yeses, and a translation push's narrowing
    chosen: Dict[str, Optional[List[str]]] = {}
    known = {resource["id"] for resource in record["resources"]}
    for option, taker in RESOURCE_OPTIONS.items():
        ids = chosen[option] = _list(options.get(option), option)
        if ids is not None and op != taker:
            fail("usage", option=option)
        for rid in ids or []:
            if rid not in known:
                fail("unknown resource", resource=rid)
    names = _list(options.get("--languages"), "--languages")
    if names is not None and op != "push_translations":
        fail("usage", option="--languages")
    if warning and ("--page" not in options or op not in CHECKED_OPS):
        fail("usage", option="--warning")
    earlier = options.get("--after")
    # the files whose upload failed, as the upload tools name them
    failed = {
        path[2:] if path.startswith("./") else path
        for path in _list(options.get("--failed"), "--failed") or []
    }
    if failed and earlier is None:
        fail("usage", option="--failed")
    if earlier is not None:
        # a check of two fetch folders: no repo, page or approval. A
        # translation push's `--resources` and `--languages` are ignored: the
        # earlier preview holds only the files it narrowed to.
        if op not in ("push_source", "push_translations"):
            fail("usage", option="--op")
        for option in ("--repo", "--page", "--file") + APPROVALS:
            if option in options:
                fail("usage", option=option)
        before = _record(earlier)
        sent = _preview(earlier, op, "resources")
        if op == "push_source":
            checked = after_check(Path(folder), record, sent, failed)
        else:
            # the paths of the files pushed are those of the earlier fetch
            reviewed = _preview(earlier, op, "reviewed")
            checked = translation_after(Path(folder), before, sent, reviewed, failed)
        ok(checked, overflow_dir=folder)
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
            tuple(chosen["--replace-edited"] or ()),
            tuple(chosen["--allow-empty"] or ()),
            file,
        )
    elif op == "pull_source":
        preview, every, sends = source_diff(root, Path(folder), record, file, warning)
    elif op == "push_translations":
        preview, every, sends = translation_diff(
            root, Path(folder), record, chosen["--resources"], names, file, warning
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
    pulled = "pull_source" if record.get("op") == "pull_source" else "pull_translations"
    digests = _preview(folder, pulled, "files")
    named = _list(options.get("--files"), "--files")
    if named is not None:
        for path in named:
            if path not in digests:
                fail("unknown file", path=path)
        digests = {path: digests[path] for path in dict.fromkeys(named)}
    result = apply(
        Path(options.get("--repo", record.get("repo", "."))), Path(folder), digests
    )
    ok(result)  # the closing `clean` removes the folder


def _remove(folder: str) -> None:
    """Delete a fetch folder. The CLI fetch line can leave the working
    directory inside it, and Windows can't delete that: step out first."""
    gone = os.path.realpath(folder)
    if inside(os.path.realpath(os.getcwd()), gone):
        os.chdir(os.path.dirname(gone))
    shutil.rmtree(folder)


def _clean_main(args: List[str]) -> None:
    folder, _ = _folder(parse_options(args, ("--fetch",)))
    _remove(folder)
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
    request = _request(sys.stdin.buffer.read(), op)
    if after is not None:
        # after the push, a resource that held no strings holds some: fetch it
        request["no_strings"] = []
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
        # the check after a push reads only the default files
        reviewed=after is None,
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
