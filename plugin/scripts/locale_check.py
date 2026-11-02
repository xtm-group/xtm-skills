"""Check the repo's locale files: syntax, plurals, variables, placeholders and markup.

The locale files come from `inventory.collect`, run in-process with the same
group arguments (`--tx-config`, `--gitapp`, `--glob`, `--source-language`), or
with none, when the inventory uses its default locale globs. The check never
lists the repo itself. A group's source file is a `source`, its translation
files are `translation`s, and its `unmatched` files are `unknown`: each is read
in the group's format (in a group where no file parsed, the one its extension
names), so a file no parser accepts shows as one that doesn't parse. In a group whose source language is unclear, every file is `unknown`.

`check` reads each file through its format's parser and runs the plural
checks, the Android format checks and the comparison with the paired source
file. A translation takes its source file's token syntax; a file with no
source decides its own. Each text is parsed once per file, a source file's
once for its whole group. A file two groups list is checked once, as the
first group's (a source or translation role wins over `unknown`). The whole
result prints through `script_result.ok`: over 4096 bytes it goes to a
temporary file outside the repo. `--files` limits the check to some of the
inventory's files, given as separate arguments (`--paired` adds the
translations of a listed source file); `--parse-only` runs only the parse
and, on translation files, the plural check, for a push. The same files give
the same result, byte for byte.
Standard library only; no network access; nothing is written in the repo.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    Iterator,
    List,
    Optional,
    Sequence,
    Tuple,
)

sys.path[:0] = [str(Path(__file__).resolve().parent)]

import android_parser  # noqa: E402
import icu_parser  # noqa: E402
import inventory  # noqa: E402
import placeholders  # noqa: E402
import plural_check  # noqa: E402
import po_parser  # noqa: E402
import translation_check  # noqa: E402
import tx_config  # noqa: E402
import verify_changes  # noqa: E402
from locale_entries import Entry, Finding, ParseError  # noqa: E402
from script_result import fail, ok, run  # noqa: E402
from textfile import PathRefused, guard_path, read_for_parse  # noqa: E402

SOURCE = "source"
TRANSLATION = "translation"
UNKNOWN = "unknown"

# the formats with a parser; a file of any other format is not checked
CHECKED_FORMATS = tuple(verify_changes.PARSERS)
# the finding types, in the order findings on one line are sorted
TYPES = ("syntax", "plural", "variable", "placeholder", "html_xml")
MAX_EXCERPT = 60
MAX_KEY = 80
MAX_DETAIL = 100
SAMPLE = 5
_DECLARED = {"PO": "po", "ANDROID": "xml", "XLIFF": "xml"}
# the format of a file in a group with none, where no file parsed
_BY_EXTENSION = {
    ".json": "KEYVALUEJSON",
    ".yml": "YAML_GENERIC",
    ".yaml": "YAML_GENERIC",
    ".po": "PO",
    ".pot": "PO",
    ".xlf": "XLIFF",
    ".xliff": "XLIFF",
    ".xml": "ANDROID",
}
# the encodings an edit can verify in: ASCII is UTF-8
_UTF8 = ("utf-8", "utf-8-sig", "ascii")
# the inventory's skip reasons for a path it refused to read
_REFUSED = ("secret", "unsafe-path")
# the plural rules that hold a translation back from a push
_PUSH_RULES = (plural_check.MISSING, plural_check.OTHER_MISSING)


@dataclass
class LocaleFile:
    """One file to check. `language` is its Transifex code when the inventory
    gives one; `source_file` is the source of its group, for a translation."""

    path: str
    role: str
    format: str  # empty when the inventory names none
    language: Optional[str]
    source_file: Optional[str]
    group: str


@dataclass
class Inputs:
    """The files to check, by path; `not_checked` holds `{"file", "reason",
    "format"}`. `too_large` counts the files the inventory never read for their
    size, `refused` those it refused that its sample doesn't name. `flags`
    holds `source-language-unclear`; `configs` names the configs the inventory
    read, each with its setup type, and `errors` its config errors."""

    files: List[LocaleFile] = field(default_factory=list)
    not_checked: List[Dict[str, Any]] = field(default_factory=list)
    too_large: int = 0
    refused: int = 0
    flags: List[str] = field(default_factory=list)
    configs: List[Dict[str, str]] = field(default_factory=list)
    errors: List[Dict[str, Any]] = field(default_factory=list)


def inputs(
    repo: Any,
    tx_configs: Iterable[str] = (),
    gitapp_configs: Iterable[str] = (),
    globs: Iterable[str] = (),
    source_language: Optional[str] = None,
) -> Inputs:
    """The inventory's locale files, with their role, format and language.
    Raises `PathRefused` for a config path outside the repo."""
    collected = inventory.collect(
        repo, tx_configs, gitapp_configs, globs, source_language
    )
    skipped = collected["skipped"]
    found = Inputs(
        too_large=skipped["reasons"].get("too-large", 0),
        configs=collected["configs"],
        errors=collected["errors"],
    )
    chosen: Dict[str, LocaleFile] = {}
    for group in collected["groups"]:
        unclear = "source-unclear" in group["flags"]
        if unclear and "source-language-unclear" not in found.flags:
            found.flags.append("source-language-unclear")
        for item in _group_files(group, unclear):
            kept = chosen.get(item.path)
            if kept is None or kept.role == UNKNOWN and item.role != UNKNOWN:
                chosen[item.path] = item
    for item in chosen.values():
        if item.format in CHECKED_FORMATS:
            found.files.append(item)
        else:
            found.not_checked.append(
                {"file": item.path, "reason": "format", "format": item.format or None}
            )
    # the inventory's sample mixes its skip reasons: a sampled path the guard
    # refuses is named, the rest only counted
    found.refused = sum(skipped["reasons"].get(r, 0) for r in _REFUSED)
    for path in skipped["sample"]:
        reason = _refusal(repo, path)
        if reason is not None and found.refused and path not in chosen:
            found.not_checked.append({"file": path, "reason": reason, "format": None})
            found.refused -= 1
    found.files.sort(key=lambda f: f.path)
    found.not_checked.sort(key=lambda f: f["file"])
    return found


def _refusal(repo: Any, path: str) -> Optional[str]:
    """The inventory's skip reason for a path the guard refuses, else None."""
    try:
        guard_path(repo, path, written=False)
    except PathRefused as exc:
        return "secret" if exc.code == "env-file" else "unsafe-path"
    return None


def _group_files(group: Dict[str, Any], unclear: bool) -> Iterator[LocaleFile]:
    fmt, gid = group["format"] or "", group["id"]
    source = group["source"]
    source_path = source["path"] if source else None
    if source is not None:
        role = UNKNOWN if unclear else SOURCE
        yield LocaleFile(source["path"], role, fmt, source["language"], None, gid)
    for item in group["translations"]:
        language = item.get("transifex_code", item["language"])
        if unclear:
            yield LocaleFile(item["path"], UNKNOWN, fmt, language, None, gid)
        else:
            yield LocaleFile(item["path"], TRANSLATION, fmt, language, source_path, gid)
    for item in group["unmatched"]:
        own = fmt or _BY_EXTENSION.get(os.path.splitext(item["path"])[1].lower(), "")
        yield LocaleFile(item["path"], UNKNOWN, own, None, None, gid)


def file_syntax(
    framework: Optional[str],
    icu_plugin: bool,
    entries: Sequence[Entry],
    parse: Callable[[str], icu_parser.Message] = icu_parser.parse,
) -> Tuple[str, bool]:
    """The token syntax of a file's strings, and whether i18next suffix plurals
    apply. With no framework, or one with no token syntax of its own, a file is
    ICU when a string (a bilingual entry's source text included) holds a typed
    `plural`, `select` or `selectordinal` argument. `parse` reads an ICU text."""
    if framework == "i18next":
        return ("icu", False) if icu_plugin else ("i18next", True)
    syntax = placeholders.syntax_for_framework(framework)
    if syntax == "generic":
        typed = any(_typed(t, parse) for entry in entries for t in _texts(entry))
        syntax = "icu" if typed else "generic"
    return syntax, False


def _texts(entry: Entry) -> Iterator[str]:
    yield entry.text
    yield from entry.plurals.values()
    for text in (entry.source, entry.source_plural):
        if text:
            yield text


# what a typed branch argument needs: `, plural,` or `, select}` and the like
_TYPED_HINT = re.compile(r",\s*(?:plural|selectordinal|select)\s*[,}]")


def _typed(text: str, parse: Callable[[str], icu_parser.Message]) -> bool:
    if not _TYPED_HINT.search(text):
        return False
    return any(
        arg.type in icu_parser.BRANCH_TYPES for arg in icu_parser.arguments(parse(text))
    )


# --- the check -----------------------------------------------------------------


@dataclass
class _Parsed:
    """A file read in its format: `entries`, or the `error` that stopped it, or
    the guard's `refused` code. `fixable` tells whether an edit to it can
    verify; `nplurals` is a PO header's."""

    entries: Optional[List[Entry]] = None
    error: Optional[ParseError] = None
    refused: Optional[str] = None
    fixable: bool = True
    nplurals: Optional[int] = None


def _parse(repo: Any, item: LocaleFile) -> _Parsed:
    try:
        path = guard_path(repo, item.path, written=False)
    except PathRefused as exc:
        return _Parsed(refused=exc.code)
    try:
        text, encoding = read_for_parse(path, _DECLARED.get(item.format))
    except ParseError as exc:
        return _Parsed(error=exc, fixable=False)
    except OSError:
        return _Parsed(error=ParseError("the file can't be read", 1), fixable=False)
    parsed = _Parsed(fixable=_fixable(text, encoding))
    try:
        if item.format == po_parser.FORMAT:
            parsed.entries, header = po_parser.parse_catalog(text)
            parsed.nplurals = po_parser.header_nplurals(header)
        elif item.format == android_parser.FORMAT:
            # a translation's `translatable="false"` strings are not its own
            source = item.role != TRANSLATION
            parsed.entries = android_parser.parse_text(text, source=source)
        else:
            parsed.entries = verify_changes.PARSERS[item.format](text)
    except ParseError as exc:
        parsed.error = exc
    except RecursionError:
        parsed.error = ParseError("nested too deep", 1)
    return parsed


def _fixable(text: str, encoding: str) -> bool:
    """UTF-8, one kind of line ending and no NUL, as an edit's check wants."""
    crlf = text.count("\r\n")
    return encoding in _UTF8 and "\x00" not in text and crlf in (0, text.count("\n"))


def _source_of(item: LocaleFile, by_path: Dict[str, LocaleFile]) -> Optional[str]:
    """The listed source file a translation is compared with, else None."""
    if item.role == TRANSLATION and item.source_file in by_path:
        return item.source_file
    return None


def check(
    repo: Any,
    found: Inputs,
    frameworks: Sequence[str] = (),
    icu_plugin: bool = False,
    files: Optional[Sequence[str]] = None,
    paired: bool = False,
    parse_only: bool = False,
) -> Dict[str, Any]:
    """The result of the checks on `found`'s files. `frameworks` holds a
    framework name, or `<group>=<name>` for one group; `files` limits the check
    to those paths, matched in their repo-relative form; `not_listed` keeps
    the spelling of those the inventory doesn't list."""
    by_group: Dict[Optional[str], str] = {}
    for spec in frameworks:
        group, _, name = spec.rpartition("=")
        by_group[group or None] = name
    by_path = {item.path: item for item in found.files}
    selected = found.files
    not_checked = found.not_checked
    too_large = found.too_large
    refused = found.refused
    not_listed: List[str] = []
    if files is not None:
        given = {path: _repo_path(repo, path) for path in files}
        wanted = set(given.values())
        known = set(by_path) | {n["file"] for n in not_checked}
        not_listed = sorted(p for p, rel in given.items() if rel not in known)
        selected = [
            item
            for item in found.files
            if item.path in wanted
            or paired
            and item.role == TRANSLATION
            and item.source_file in wanted
        ]
        not_checked = [n for n in not_checked if n["file"] in wanted]
        too_large = refused = 0
    not_checked = list(not_checked)
    cache: Dict[str, _Parsed] = {}

    def parsed_of(item: LocaleFile) -> _Parsed:
        if item.path not in cache:
            cache[item.path] = _parse(repo, item)
        return cache[item.path]

    # Each file's texts are parsed once. A source file's parses serve its own
    # check, its group's syntax and its translations, until the last of them.
    texts: Dict[str, placeholders.Cache] = {}
    uses: Dict[str, int] = {}
    for item in selected:
        for path in (item.path, _source_of(item, by_path)):
            if path is not None:
                uses[path] = uses.get(path, 0) + 1

    def texts_of(item: LocaleFile) -> placeholders.Cache:
        kept = texts.pop(item.path, None)
        if kept is None:
            kept = placeholders.Cache(xliff=item.format == "XLIFF")
        uses[item.path] -= 1
        if uses[item.path]:
            texts[item.path] = kept
        return kept

    decided: Dict[Tuple[str, Optional[str]], Tuple[str, bool]] = {}

    def syntax_of(
        item: LocaleFile,
        framework: Optional[str],
        entries: Sequence[Entry],
        read: placeholders.Cache,
    ) -> Tuple[str, bool]:
        key = (item.path, framework)
        if key not in decided:
            decided[key] = file_syntax(framework, icu_plugin, entries, read.message)
        return decided[key]

    flags = list(found.flags)
    findings: List[Finding] = []
    not_compared: List[Dict[str, Any]] = []
    per_file: List[Dict[str, Any]] = []
    unparseable: List[Dict[str, Any]] = []
    plural_missing: List[Dict[str, Any]] = []
    for item in selected:
        own_texts = texts_of(item)
        source_path = _source_of(item, by_path)
        source = by_path[source_path] if source_path else None
        source_texts = texts_of(source) if source is not None else None
        parsed = parsed_of(item)
        if parsed.refused is not None:
            not_checked.append(
                {"file": item.path, "reason": parsed.refused, "format": item.format}
            )
            continue
        framework = by_group.get(item.group, by_group.get(None))
        if framework == "i18next" and icu_plugin and "icu-plugin-assumed" not in flags:
            flags.append("icu-plugin-assumed")
        entries = parsed.entries
        source_entries = parsed_of(source).entries if source is not None else None
        # a translation takes its source's syntax; a file with none decides its own
        if (
            source is not None
            and source_texts is not None
            and source_entries is not None
        ):
            syntax, i18next = syntax_of(source, framework, source_entries, source_texts)
        else:
            syntax, i18next = syntax_of(item, framework, entries or [], own_texts)
        own: List[Finding] = []
        if entries is None:
            error = parsed.error or ParseError("the file doesn't parse", 1)
            own.append(error.finding(item.path))
            unparseable.append(
                {
                    "file": item.path,
                    "errors": [
                        {"line": error.line, "message": _cut(error.message, MAX_DETAIL)}
                    ],
                }
            )
        else:
            plurals = plural_check.check(
                entries,
                item.path,
                item.language,
                icu=syntax == "icu",
                i18next=i18next,
                source=source_entries,
                source_language=source.language if source is not None else None,
                fmt=item.format,
                nplurals=parsed.nplurals,
                parse=own_texts.message,
            )
            if parse_only:
                if item.role == TRANSLATION:
                    keys = _held_back(item, entries, plurals, parsed.nplurals)
                    if keys:
                        plural_missing.append(
                            {
                                "file": item.path,
                                "keys": len(keys),
                                "sample": [_cut(k, MAX_KEY) for k in keys[:SAMPLE]],
                            }
                        )
                continue
            own.extend(plurals)
            if item.format == android_parser.FORMAT:
                own.extend(android_parser.format_findings(entries, item.path))
            compared = translation_check.check(
                entries,
                item.path,
                role=item.role,
                source=source_entries,
                syntax=syntax,
                i18next=i18next,
                language=item.language,
                fmt=item.format,
                cache=own_texts,
                source_cache=source_texts,
            )
            own.extend(compared.findings)
            not_compared.extend(
                {
                    "file": n.file,
                    "key": _cut_key(n.key),
                    "reason": n.reason,
                }
                for n in compared.not_compared
            )
        findings.extend(own)
        if parse_only:
            continue
        per_file.append(
            {
                "file": item.path,
                "role": item.role,
                "format": item.format,
                "language": item.language,
                "source_file": item.source_file,
                "syntax": syntax,
                "fixable": parsed.fixable,
                "status": "checked" if entries is not None else "unparseable",
                "counts": _counts(own, nonzero=True),
            }
        )
    not_checked.sort(key=lambda n: n["file"])
    checked = sum(1 for item in selected if cache[item.path].refused is None)
    unchecked = len(not_checked) + too_large + refused
    counted = {
        "listed": checked + unchecked,
        "checked": checked,
        "unparseable": len(unparseable),
        "not_checked": unchecked,
        "not_listed": len(not_listed),
    }
    skipped: Dict[str, Any] = {
        "count": unchecked,
        "too_large": too_large,
        "sample": not_checked,
    }
    if parse_only:
        skipped["sample"] = not_checked[:SAMPLE]
        short: Dict[str, Any] = {
            "files": counted,
            "unparseable": unparseable,
            "not_checked": skipped,
            "plural_missing": plural_missing,
            "errors": found.errors,
            "flags": flags,
        }
        if files is not None:
            short["not_listed"] = not_listed
        return short
    findings.sort(key=_order)
    with_findings = len({f.file for f in findings})
    result: Dict[str, Any] = {
        "files": {
            "listed": counted["listed"],
            "checked": counted["checked"],
            "with_findings": with_findings,
            "unparseable": counted["unparseable"],
            "not_checked": counted["not_checked"],
            "not_listed": counted["not_listed"],
        },
        "counts": _counts(findings),
        "per_file": per_file,
        "findings": [_finding(i, f) for i, f in enumerate(findings, 1)],
        "unparseable": unparseable,
        "not_compared": {"count": len(not_compared), "sample": not_compared},
        "not_checked": skipped,
        "configs": found.configs,
        "errors": found.errors,
        "flags": flags,
    }
    if files is not None:
        result["not_listed"] = not_listed
    return result


def _repo_path(repo: Any, given: str) -> str:
    """A `--files` path in the inventory's form: repo-relative, `/` separators,
    no `.` part; an absolute path outside the repo stays as given."""
    if not os.path.isabs(given):
        return tx_config.cli_path(given)
    try:
        return guard_path(repo, given).relative_to(guard_path(repo, "")).as_posix()
    except (PathRefused, ValueError):
        return given


def _held_back(
    item: LocaleFile,
    entries: Sequence[Entry],
    plurals: Sequence[Finding],
    nplurals: Optional[int],
) -> List[str]:
    """The keys of a translation's plurals that miss a form: a category of its
    language, `other`, or a PO form the header's `nplurals` asks for."""
    keys = [
        f.key
        for f in plurals
        if f.key is not None and any(rule in _PUSH_RULES for rule in f.rules)
    ]
    if item.format == po_parser.FORMAT and nplurals is not None:
        if not item.path.lower().endswith(".pot"):
            keys += [
                e.key
                for e in entries
                if e.plurals and not e.untranslated and len(e.plurals) < nplurals
            ]
    return list(dict.fromkeys(keys))


def _order(f: Finding) -> Tuple[Any, ...]:
    return (
        f.file,
        f.line,
        f.col or 0,
        TYPES.index(f.type),
        f.key or "",
        f.rule,
        f.detail,
    )


def _counts(findings: Sequence[Finding], nonzero: bool = False) -> Dict[str, int]:
    counts = {t: sum(1 for f in findings if f.type == t) for t in TYPES}
    return {t: n for t, n in counts.items() if n} if nonzero else counts


def _finding(number: int, f: Finding) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "id": f"F{number}",
        "file": f.file,
        "line": f.line,
        "type": f.type,
        "key": _cut_key(f.key),
        "rule": f.rule,
        "rules": list(f.rules) or [f.rule],
        "detail": _cut(f.detail, MAX_DETAIL),
        "excerpt": _cut(f.excerpt, MAX_EXCERPT),
    }
    if f.col is not None:
        out["col"] = f.col
    if f.plural_form is not None:
        out["plural_form"] = f.plural_form
    if f.in_source_text:
        out["in_source_text"] = True
    return out


def _cut_key(key: Optional[str]) -> Optional[str]:
    return None if key is None else _cut(key, MAX_KEY)


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


# --- command line ------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description="Check the repo's locale files.")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("check")
    command.add_argument("--repo", default=".")
    command.add_argument("--tx-config", action="append", default=[])
    command.add_argument("--gitapp", action="append", default=[])
    command.add_argument("--glob", action="append", default=[])
    command.add_argument("--source-language")
    command.add_argument("--framework", action="append", default=[])
    command.add_argument("--icu-plugin", action="store_true")
    command.add_argument("--files", nargs="+")
    command.add_argument("--paired", action="store_true")
    command.add_argument("--parse-only", action="store_true")
    args = parser.parse_args()
    if not os.path.isdir(args.repo):
        fail("repo is not a folder")
    if args.source_language and not inventory.is_language(args.source_language):
        fail("unknown source language", code="unknown-language")
    try:
        found = inputs(
            args.repo, args.tx_config, args.gitapp, args.glob, args.source_language
        )
    except PathRefused as exc:
        fail("config refused", code=exc.code)
    result = check(
        args.repo,
        found,
        args.framework,
        args.icu_plugin,
        args.files,
        args.paired,
        args.parse_only,
    )
    counts = dict(result["files"])
    if args.parse_only:
        counts["plural_missing"] = len(result["plural_missing"])
    else:
        counts.update(result["counts"])
    ok(result, counts=counts)


if __name__ == "__main__":
    run(main)
