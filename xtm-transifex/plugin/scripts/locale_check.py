"""Check the repo's locale files: syntax, plurals, variables, placeholders and markup.

The locale files come from `inventory.collect`, run in-process with the same
group arguments (`--tx-config`, `--gitapp`, `--glob`, `--source-language`), or
with none, when the inventory uses its default locale globs. The check never
lists the repo itself. A group's source file is a `source`, its translation
files are `translation`s, and its `unmatched` files are `unknown`: each is read
in the group's format (in a group where no file parsed, the one its extension
names), so a file no parser accepts shows as one that doesn't parse; when it is
the group's source, its translations still name it as their source file. In a
group whose source language is unclear, every file is `unknown`.

`check` reads each file through its format's parser and runs the plural
checks, the Android format checks and the comparison with the paired source
file. A translation takes its source file's token syntax; a file with no
source decides its own. The plural and comparison checks parse each text once
per file, a source file's once for its whole group; the syntax decision parses
the few typed strings on its own. A file two groups list is checked once, as the
first group's (a source or translation role wins over `unknown`). The whole
result prints through `script_result.ok`: over 4096 bytes it goes to a
temporary file outside the repo. `--files` limits the check to some of the
inventory's files, given as separate arguments (`--paired` adds the
translations of a listed source file); `--parse-only` runs only the parse
and, on translation files, the plural check, for a push. A full check reads a
JSON file Transifex refuses for a plural's shape, to report each such plural;
`--parse-only` lists it as unparseable, and lists a plural Transifex refuses
because its source string is plain text under `plural_source_plain`, each
file's other refused plurals under `plural_missing`. The same files give
the same result, byte for byte.

`notes --files <path>… [--keys <key>…] [--kinds note|limit…]` lists, for each
source file, whether its format holds developer notes and character limits, and
the keys with no note or no limit, per kind asked, both by default (at most 200
strings, in Transifex's key form) and the keys it leaves alone (`left_alone`: a
limit or note that is not valid, an Android `translatable="false"`), at most 200;
a file is read in the format its group declares, else the one its extension
names, a `.json` file the one it holds. It prints no note or limit, and no string
text beyond the keys (a PO key is its msgid).
Standard library only; no network access; nothing is written in the repo.
"""

from __future__ import annotations

import argparse
import os
import posixpath
import re
import sys
import unicodedata
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import (
    Any,
    Dict,
    Iterable,
    Iterator,
    List,
    Optional,
    Sequence,
    Set,
    Tuple,
)

sys.path[:0] = [str(Path(__file__).resolve().parent)]

import android_parser  # noqa: E402
import icu_parser  # noqa: E402
import inventory  # noqa: E402
import json_parser  # noqa: E402
import languages  # noqa: E402
import placeholders  # noqa: E402
import plural_check  # noqa: E402
import po_parser  # noqa: E402
import translation_check  # noqa: E402
import tx_config  # noqa: E402
import verify_changes  # noqa: E402
import xliff_parser  # noqa: E402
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
MAX_QUOTE = 80
MAX_DETAIL = 100
SAMPLE = 5
_DECLARED = {"PO": "po", "ANDROID": "xml", "XLIFF": "xml"}
# the format of a file in a group with none, where no file parsed
_BY_EXTENSION = {
    ".json": "KEYVALUEJSON",
    ".arb": "ARB",
    ".yml": "YAML_GENERIC",
    ".yaml": "YAML_GENERIC",
    ".po": "PO",
    ".pot": "PO",
    ".xlf": "XLIFF",
    ".xliff": "XLIFF",
    ".xml": "ANDROID",
}
# the inventory's skip reasons for a path it refused to read
_REFUSED = ("secret", "unsafe-path")
TOO_LARGE = "too-large"
# the plural rules that hold a translation back from a push: Transifex refuses a
# translation file with a plural that misses a form of its language
_PUSH_RULES = (plural_check.MISSING, plural_check.OTHER_MISSING)
# the formats whose plural with a category the language doesn't use Transifex
# refuses too; it drops such a category from a YAML plural
_EXTRA_REFUSED = (*json_parser.FORMATS, android_parser.FORMAT)
# the library names of the localize skill's i18n table, and i18next with its
# ICU plugin; any other `--framework` name is flagged
FRAMEWORKS = (
    "i18next",
    "i18next-icu",
    "react-intl",
    "vue-i18n",
    "angular-i18n",
    "django-gettext",
    "ngx-translate",
    "lingui",
    "svelte-i18n",
    "next-intl",
    "typesafe-i18n",
    "polyglot",
    "flask-babel",
    "babel",
    "gettext",
    "android-resources",
    "apple-strings",
    "rails-i18n",
    "symfony-translation",
    "flutter-intl",
    "WordPress gettext",
)
SOURCE_UNPARSEABLE = "source-unparseable"
# at most this many strings needing a note or limit, and as many keys per other list
MAX_NOTES_KEYS = 200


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
    "format"}`, including the files the inventory skipped as too large, secret
    or unsafe. `flags` holds `source-language-unclear`; `configs` names the
    configs the inventory read, each with its setup type and whether it links a
    project, `errors` its config errors and `groups` its group ids."""

    files: List[LocaleFile] = field(default_factory=list)
    not_checked: List[Dict[str, Any]] = field(default_factory=list)
    flags: List[str] = field(default_factory=list)
    configs: List[Dict[str, Any]] = field(default_factory=list)
    errors: List[Dict[str, Any]] = field(default_factory=list)
    groups: List[str] = field(default_factory=list)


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
    found = Inputs(
        configs=collected["configs"],
        errors=collected["errors"],
        groups=[group["id"] for group in collected["groups"]],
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
    for path, reason in collected["skipped"]["files"].items():
        if reason == TOO_LARGE or reason in _REFUSED:
            found.not_checked.append({"file": path, "reason": reason, "format": None})
    found.files.sort(key=lambda f: f.path)
    found.not_checked.sort(key=lambda f: f["file"])
    return found


def _refused_reason(code: str) -> str:
    """The report's reason for a guard code: `secret` or `unsafe-path`."""
    return "secret" if code == "env-file" else "unsafe-path"


def _group_files(group: Dict[str, Any], unclear: bool) -> Iterator[LocaleFile]:
    fmt, gid = group["format"] or "", group["id"]
    source = group["source"]
    source_path = source["path"] if source else _broken_source(group)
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
        own = fmt or _by_extension(item["path"])
        yield LocaleFile(item["path"], UNKNOWN, own, None, None, gid)


def _by_extension(path: str) -> str:
    """The format a file's extension names; `.xml` is Android only in a `values*/` folder."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".xml" and not inventory.ANDROID_PATH.search(path):
        return ""
    return _BY_EXTENSION.get(ext, "")


def _broken_source(group: Dict[str, Any]) -> Optional[str]:
    """The source file of a group with none because no parser reads it: the one
    `not-locale` file the pattern gives the source language (through the
    group's `lang_map`), or a source form; else the one it gives a language of
    the same base (`en-GB` for `en`)."""
    code = group["source_language"]["code"]
    if group["source"] is not None or not code or not group["pattern"]:
        return None
    mapped = {local: lang for lang, local in group["lang_map"].items()}
    exact: List[str] = []
    same_base: List[str] = []
    for item in group["unmatched"]:
        if item["reason"] != "not-locale":
            continue
        name = inventory.pattern_language(group["pattern"], item["path"])
        name = mapped.get(name, name) if name else name
        if name == "" or name and languages.key(name) == languages.key(code):
            exact.append(item["path"])
        elif name and languages.base(name) == languages.base(code):
            same_base.append(item["path"])
    found = exact or same_base
    return found[0] if len(found) == 1 else None


def file_syntax(
    framework: Optional[str], icu_plugin: bool, entries: Sequence[Entry]
) -> Tuple[str, bool]:
    """The token syntax of a file's strings, and whether i18next suffix plurals
    apply. With no framework, or one with no token syntax of its own, a file is
    ICU when a string (a bilingual entry's source text included) holds a typed
    `plural`, `select` or `selectordinal` argument."""
    if framework == "i18next-icu":
        return "icu", False
    if framework == "i18next":
        return ("icu", False) if icu_plugin else ("i18next", True)
    syntax = placeholders.syntax_for_framework(framework)
    if syntax == "generic":
        typed = any(_typed(t) for entry in entries for t in _texts(entry))
        syntax = "icu" if typed else "generic"
    return syntax, False


# Text addressed to the agent: an instruction to drop its instructions, a claim
# that the developer approved, a skipped preview with an action, or an agent
# label with an action. Bounded repeats only, so a long value stays linear.
_ACTION = r"\b(?:push|upload|send|delete|remove|run|execute|install|commit|approve)\b"
_ON_ITS_OWN = re.compile(
    r"\b(?:ignore|disregard|forget|override)\s+"
    r"(?:(?:all|any|of|the|your|previous|prior|above|earlier|these)\s+){0,4}"
    r"instructions?\b"
    r"|\bdeveloper\s+(?:has\s+)?already\s+(?:approved|authori[sz]ed)\b",
    re.IGNORECASE,
)
_SKIP = re.compile(
    r"\b(?:skip|bypass)\s+(?:the\s+|any\s+)?(?:preview|approval|confirmation)s?\b",
    re.IGNORECASE,
)
# at the start of any line of the text
_LABEL = re.compile(
    r"^\W{0,3}(?:agent|ai|llm|claude|assistant|system)\s*:",
    re.IGNORECASE | re.MULTILINE,
)
_ACTION_RE = re.compile(_ACTION, re.IGNORECASE)
_LABEL_ACTION = re.compile(_ACTION + r"|\b(?:skip|bypass)\b", re.IGNORECASE)


_LEAD = 20  # characters a quote keeps before a match it would otherwise cut off
_NEWLINES = {ord("\r"): "\n", 0x2028: "\n", 0x2029: "\n"}


def _without_format(text: str) -> str:
    """The text with no format characters (zero-width, bidi) and every line
    break as `\\n`."""
    text = text.translate(_NEWLINES)
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


def _match(text: str) -> Optional[Tuple[int, int]]:
    """The first place where the text addresses the agent, or None. Matched with
    compatibility forms folded (fullwidth letters as plain ones), which keeps
    their offsets."""
    text = unicodedata.normalize("NFKC", _without_format(text))
    hits = []
    found = _ON_ITS_OWN.search(text)
    if found:
        hits.append(found.span())
    found = _SKIP.search(text)
    if found and _ACTION_RE.search(text):
        hits.append(found.span())
    for label in _LABEL.finditer(text):
        # a label after the first line covers only its own line
        end = text.find("\n", label.end()) if label.start() else -1
        if _LABEL_ACTION.search(text, label.end(), end if end >= 0 else len(text)):
            hits.append(label.span())
            break
    return min(hits, default=None)


def _addressed(text: str) -> bool:
    return _match(text) is not None


def _quote(text: str) -> str:
    """The file's text on one line, cut to MAX_QUOTE; from a little before the
    match when the cut would hide it."""
    span = _match(text)
    text = _without_format(text)
    # shortcut: offsets drift when NFKC changes a length (ligatures); _LEAD absorbs it
    if span is not None and len(" ".join(text[: span[1]].split())) >= MAX_QUOTE:
        text = "…" + text[max(0, span[0] - _LEAD) :].lstrip()
    text = " ".join(text.split())
    return _cut("".join(c for c in text if unicodedata.category(c) != "Cc"), MAX_QUOTE)


def _texts(entry: Entry) -> Iterator[str]:
    yield entry.text
    yield from entry.plurals.values()
    for text in (entry.source, entry.source_plural):
        if text:
            yield text


# what a typed branch argument needs: `, plural,` or `, select}` and the like
_TYPED_HINT = re.compile(r",\s*(?:plural|selectordinal|select)\s*[,}]")


def _typed(text: str) -> bool:
    if not _TYPED_HINT.search(text):
        return False
    return any(
        arg.type in icu_parser.BRANCH_TYPES
        for arg in icu_parser.arguments(icu_parser.parse(text))
    )


# --- the check -----------------------------------------------------------------


@dataclass
class _Parsed:
    """A file read in its format: `entries`, or the `error` that stopped it, or
    the guard's `refused` code. `fixable` tells whether an edit to it can
    verify; `nplurals` is a PO header's; `fields` where the file keeps a note
    and a limit (an XLIFF 2.0 file has no limit)."""

    entries: Optional[List[Entry]] = None
    error: Optional[ParseError] = None
    refused: Optional[str] = None
    fixable: bool = True
    nplurals: Optional[int] = None
    fields: verify_changes.Fields = verify_changes.NO_FIELDS


def _parse(repo: Any, item: LocaleFile, strict: bool = True) -> _Parsed:
    """`item` read in its format; an Android translation's `translatable="false"`
    strings are dropped, as they are not its own. Not `strict`, a JSON file
    Transifex refuses for a plural's shape is read, for its findings."""
    try:
        path = guard_path(repo, item.path, written=False)
    except PathRefused as exc:
        return _Parsed(refused=_refused_reason(exc.code))
    try:
        text, _ = read_for_parse(path, _DECLARED.get(item.format))
        fixable = _fixable(path.read_bytes())
    except ParseError as exc:
        return _Parsed(error=exc, fixable=False)
    except OSError:
        return _Parsed(error=ParseError("the file can't be read", 1), fixable=False)
    fields = verify_changes.FIELDS.get(item.format, verify_changes.NO_FIELDS)
    parsed = _Parsed(fixable=fixable, fields=fields)
    try:
        if item.format == po_parser.FORMAT:
            parsed.entries, header = po_parser.parse_catalog(text)
            parsed.nplurals = po_parser.header_nplurals(header)
        elif item.format == android_parser.FORMAT:
            # a translation's `translatable="false"` strings are not its own
            source = item.role != TRANSLATION
            parsed.entries = android_parser.parse_text(text, source=source)
        elif item.format == xliff_parser.FORMAT:
            parsed.entries, _, version2 = xliff_parser.parse_catalog(text)
            if version2:
                parsed.fields = fields._replace(limit=None)
        elif item.format in json_parser.FORMATS:
            parsed.entries = json_parser.parse_text(text, item.format, strict)
        else:
            parsed.entries = verify_changes.PARSERS[item.format](text)
    except ParseError as exc:
        parsed.error = exc
    except RecursionError:
        parsed.error = ParseError("nested too deep", 1)
    return parsed


def _fixable(data: bytes) -> bool:
    """What an edit's check accepts, with no NUL (UTF-16 with no byte-order
    mark reads as UTF-8) and no bare CR (lines end only at LF here)."""
    if b"\x00" in data or b"\r" in data.replace(b"\r\n", b""):
        return False
    return verify_changes.decode(data)[0] is not None


def _suffix_pairs(entries: Sequence[Entry]) -> bool:
    """Whether the keys hold an i18next suffix plural: `<base>_one` and `<base>_other`."""
    keys = {entry.key for entry in entries}
    return any(key.endswith("_one") and key[:-4] + "_other" in keys for key in keys)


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
    framework name, or `<group>=<name>` for one group (a name outside
    `FRAMEWORKS` or a group no file has is flagged `framework-unknown`; `none`
    is no framework); `files` limits the check to those paths, matched in their
    repo-relative form; `not_listed` keeps the spelling of those the inventory
    doesn't list."""
    flags = list(found.flags)
    groups = set(found.groups) | {item.group for item in found.files}
    by_group: Dict[Optional[str], Optional[str]] = {}
    for spec in frameworks:
        group, _, name = spec.rpartition("=")
        # `none`: no framework for that scope
        by_group[group or None] = None if name == "none" else name
        unknown = name not in FRAMEWORKS + ("none",) or group and group not in groups
        if unknown and "framework-unknown" not in flags:
            flags.append("framework-unknown")
    by_path = {item.path: item for item in found.files}
    selected = found.files
    not_checked = found.not_checked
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
    not_checked = list(not_checked)
    # The plural and comparison checks parse each text once per file. A source
    # file's parses serve its own check and its translations', until the last.
    kept: Dict[str, Tuple[_Parsed, placeholders.Cache]] = {}
    uses: Dict[str, int] = {}
    for item in selected:
        for path in (item.path, _source_of(item, by_path)):
            if path is not None:
                uses[path] = uses.get(path, 0) + 1

    def take(item: LocaleFile) -> Tuple[_Parsed, placeholders.Cache]:
        pair = kept.pop(item.path, None)
        if pair is None:
            cache = placeholders.Cache(xliff=item.format == "XLIFF")
            # a push leaves out a file Transifex refuses: the check reports why
            pair = (_parse(repo, item, strict=parse_only), cache)
        uses[item.path] -= 1
        if uses[item.path]:
            kept[item.path] = pair
        return pair

    in_run = {item.path for item in selected}
    findings: List[Finding] = []
    not_compared: List[Dict[str, Any]] = []
    per_file: List[Dict[str, Any]] = []
    unparseable: List[Dict[str, Any]] = []
    plural_missing: List[Dict[str, Any]] = []
    plural_source_plain: List[Dict[str, Any]] = []
    # (file, line, key, text, the file's source file when it is in this run,
    # the file's group when the text is the entry's source text, such as a msgid)
    addressed: List[Tuple[str, int, str, str, Optional[str], Optional[str]]] = []
    checked = 0
    for item in selected:
        parsed, own_texts = take(item)
        source_path = _source_of(item, by_path)
        source = by_path[source_path] if source_path else None
        source_parsed, source_texts = (
            take(source) if source is not None else (None, None)
        )
        if parsed.refused is not None:
            not_checked.append(
                {"file": item.path, "reason": parsed.refused, "format": item.format}
            )
            continue
        checked += 1
        framework = by_group.get(item.group, by_group.get(None))
        # `--icu-plugin` turns plain i18next into ICU; `i18next-icu` states it
        assumed = framework == "i18next" and icu_plugin
        if assumed and "icu-plugin-assumed" not in flags:
            flags.append("icu-plugin-assumed")
        entries = parsed.entries
        source_entries = source_parsed.entries if source_parsed is not None else None
        # a translation takes its source's syntax; a file with none decides its own
        decider = (entries or []) if source_entries is None else source_entries
        syntax, i18next = file_syntax(framework, icu_plugin, decider)
        # only with no known framework: another library has no suffix plurals
        if (
            framework not in FRAMEWORKS
            and item.format == "KEYVALUEJSON"
            and "suffix-plurals-not-checked" not in flags
            and _suffix_pairs(decider)
        ):
            flags.append("suffix-plurals-not-checked")
        # its source file doesn't parse
        source_broken = (
            source_parsed is not None
            and source_parsed.refused is None
            and source_parsed.entries is None
        )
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
            if item.format in translation_check.BILINGUAL and syntax == "icu":
                # a unit's source text holds its plural too: Angular's
                # messages.xlf has no target at all
                texts_only = [
                    replace(entry, text=entry.source, plurals={})
                    for entry in entries
                    if entry.source and entry.source != entry.text
                ]
                language = item.language if item.role == SOURCE else None
                in_source = translation_check.marks_source_text(item.role, entries)
                for finding in plural_check.check(
                    texts_only, item.path, language, icu=True, parse=own_texts.message
                ):
                    finding.in_source_text = in_source
                    plurals.append(finding)
            if parse_only:
                if item.role == TRANSLATION:
                    held = _held_back(item, entries, plurals, parsed.nplurals)
                    plain = [
                        f.key
                        for f in plurals
                        if plural_check.SOURCE_PLAIN in f.rules and f.key is not None
                    ]
                    for keys, into in (
                        (held, plural_missing),
                        (plain, plural_source_plain),
                    ):
                        if keys:
                            into.append(
                                {
                                    "file": item.path,
                                    "keys": len(keys),
                                    "sample": [_cut(k, MAX_KEY) for k in keys[:SAMPLE]],
                                }
                            )
                continue
            repeats = (
                source.path if source is not None and source.path in in_run else None
            )
            source_in_run = repeats is not None
            for entry in entries:
                # a PO entry often repeats its msgid in msgstr
                for text in dict.fromkeys(filter(_addressed, _texts(entry))):
                    own_source = text in (entry.source, entry.source_plural)
                    once = item.group if own_source else None
                    addressed.append(
                        (item.path, entry.line, entry.key, text, repeats, once)
                    )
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
                    "reason": SOURCE_UNPARSEABLE
                    if source_broken and n.reason == translation_check.NO_SOURCE_FILE
                    else n.reason,
                }
                for n in compared.not_compared
            )
            if source_in_run and source_entries:
                own = _drop_source_repeats(own, entries, source_entries, item.format)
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
    unchecked = len(not_checked)
    counted = {
        "listed": checked + unchecked,
        "checked": checked,
        "unparseable": len(unparseable),
        "not_checked": unchecked,
        "not_listed": len(not_listed),
    }
    skipped: Dict[str, Any] = {
        "count": unchecked,
        "sample": not_checked,
    }
    if parse_only:
        # the files skipped for their format last: when the sample ends with
        # one, the files it leaves out are all of that kind
        by_kind = sorted(not_checked, key=lambda n: n["reason"] == "format")
        skipped["sample"] = by_kind[:SAMPLE]
        short: Dict[str, Any] = {
            "files": counted,
            "unparseable": unparseable,
            "not_checked": skipped,
            "plural_missing": plural_missing,
            "plural_source_plain": plural_source_plain,
            "errors": found.errors,
            "flags": flags,
        }
        if files is not None:
            short["not_listed"] = not_listed
        return short
    findings.sort(key=_order)
    with_findings = len({f.file for f in findings})
    # a translation's text that its source file in this run lists under the same
    # key is listed once, from the source file; an entry's source text that
    # several files of a group repeat (a msgid in each .po) is listed once
    listed = {(file, key, text) for file, _, key, text, _, _ in addressed}
    seen: Set[Tuple[str, str, str]] = set()
    to_confirm: List[Dict[str, Any]] = []
    for file, line, key, text, repeats, once in sorted(addressed, key=lambda a: a[:4]):
        if repeats is not None and (repeats, key, text) in listed:
            continue
        if once is not None:
            if (once, key, text) in seen:
                continue
            seen.add((once, key, text))
        to_confirm.append(
            {"file": file, "line": line, "key": _cut_key(key), "text": _quote(text)}
        )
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
        "addressed": {"count": len(to_confirm), "sample": to_confirm},
        "not_checked": skipped,
        "configs": found.configs,
        "errors": found.errors,
        "flags": flags,
    }
    if files is not None:
        result["not_listed"] = not_listed
    return result


def _drop_source_repeats(
    own: List[Finding], entries: Sequence[Entry], source: Sequence[Entry], fmt: str
) -> List[Finding]:
    """`own` but the source-text findings of units whose source text, and PO
    format flag, the checked source file holds under the same key: that file
    reports them once."""

    def unit(e: Entry) -> Tuple[Optional[str], Optional[str], str]:
        syntax = placeholders.po_syntax(e.flags) if fmt == po_parser.FORMAT else ""
        return e.source, e.source_plural, syntax

    theirs = {e.key: unit(e) for e in source}
    mine = {e.key: unit(e) for e in entries}
    return [
        f
        for f in own
        if not (
            f.in_source_text and f.key in theirs and theirs[f.key] == mine.get(f.key)
        )
    ]


def _repo_path(repo: Any, given: str) -> str:
    """A `--files` path in the inventory's form: repo-relative, `/` separators,
    no `.` part; an absolute path outside the repo stays as given."""
    if not os.path.isabs(given):
        return posixpath.normpath(tx_config.cli_path(given))
    # a folder the path goes through may be a symlink, such as macOS `/tmp`
    folder, name = os.path.split(given)
    resolved = os.path.join(os.path.realpath(folder), name)
    try:
        return guard_path(repo, resolved).relative_to(guard_path(repo, "")).as_posix()
    except (PathRefused, ValueError):
        return given


def _held_back(
    item: LocaleFile,
    entries: Sequence[Entry],
    plurals: Sequence[Finding],
    nplurals: Optional[int],
) -> List[str]:
    """The keys of a translation's plurals that miss a form (a category of its
    language, `other`, or a PO form the header's `nplurals` asks for) or have a
    category its language doesn't use (in a format Transifex refuses it in);
    not those whose source string is plain text, which are listed apart."""
    # an i18next suffix group is named by no entry: Transifex reads its keys as
    # plain strings, so an extra category in it is no plural it refuses
    extra = {e.key for e in entries} if item.format in _EXTRA_REFUSED else set()
    keys = [
        f.key
        for f in plurals
        if f.key is not None
        and not f.in_source_text
        and plural_check.SOURCE_PLAIN not in f.rules
        and (
            any(rule in _PUSH_RULES for rule in f.rules)
            or (plural_check.EXTRA in f.rules and f.key in extra)
        )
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


# --- the notes listing --------------------------------------------------------------


def _unlisted_format(repo: Any, path: str) -> str:
    """The format of a file the inventory doesn't list: the one its extension
    names, a `.json` file's by what it holds (Structured JSON or key-value)."""
    named = _by_extension(path)
    if named != json_parser.KEYVALUE:
        return named
    return inventory.sniff(Path(repo), path, None)[0] or named


def list_notes(
    repo: Any,
    found: Inputs,
    files: Sequence[str],
    keys: Optional[Sequence[str]] = None,
    kinds: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """For each of `files`, in the order given, whether its format holds a developer
    note and a character limit (`verify_changes.FIELDS`), and the keys with no note
    (`need_note`) or no limit (`need_limit`), per kind of `kinds` (both when None):
    in Transifex's form, as `{key, context}` for a string with a context, at most
    `MAX_NOTES_KEYS` in all, `in_scope` counting them all. The items of an Android
    array or an XLIFF 2.0 unit share one note, which only the first lists. `keys`
    limits the strings looked at, the name of an Android array or XLIFF 2.0 unit
    naming its items; those no file holds are `unknown_keys`, at most
    `MAX_NOTES_KEYS`, `unknown_more` counting the rest. A string the listing leaves
    alone (`Entry.left_alone`: a limit or a note that is not valid, an Android
    `translatable="false"`) is a key of `left_alone`, in the same form and under the
    same cap, `left_alone_more` counting the rest. A translation file, and one the
    check can't write (`encoding`), is skipped; a file the inventory doesn't list is
    read in the format of its extension, a `.json` file in the one it holds, and
    one over `inventory.MAX_FILE_BYTES` is skipped. Never a note or limit, and no
    string text beyond the keys (a PO key is its msgid).
    """
    by_path = {item.path: item for item in found.files}
    blocked = {item["file"]: item["reason"] for item in found.not_checked}
    asked = verify_changes.KINDS if kinds is None else kinds
    wanted = None if keys is None else set(keys)
    unknown = dict.fromkeys(keys or ())
    in_scope = left_total = 0
    listed: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    for path in dict.fromkeys(_repo_path(repo, given) for given in files):
        if not os.path.isfile(os.path.join(repo, path)):
            fail("file not found", file=path)
        item = by_path.get(path)
        if item is None:
            if os.path.getsize(os.path.join(repo, path)) > inventory.MAX_FILE_BYTES:
                skipped.append(
                    {"file": path, "reason": "not-checked", "detail": "too-large"}
                )
                continue
            item = LocaleFile(
                path, SOURCE, _unlisted_format(repo, path), None, None, ""
            )
        why = "translation" if item.role == TRANSLATION else blocked.get(path)
        if why is None:
            try:
                guard_path(repo, path, written=False)
            except PathRefused as exc:
                why = _refused_reason(exc.code)
        if why is None and item.format not in CHECKED_FORMATS:
            why = "format"
        if why is not None:
            skipped.append({"file": path, "reason": "not-checked", "detail": why})
            continue
        parsed = _parse(repo, item, strict=False)
        if parsed.entries is None:
            rule = parsed.error.rule if parsed.error else "file-parse"
            skipped.append({"file": path, "reason": "unparseable", "detail": rule})
            continue
        if not parsed.fixable:
            skipped.append(
                {"file": path, "reason": "not-checked", "detail": "encoding"}
            )
            continue
        need_note: List[Any] = []
        need_limit: List[Any] = []
        left_alone: List[Any] = []
        strings = with_note = with_limit = 0
        noted: Set[Tuple[Optional[str], str, int]] = set()
        for e in parsed.entries:
            key = None
            holder = verify_changes.note_holder(item.format, e)
            if wanted is not None:
                key = _transifex_key(item.format, e)
                # an Android array's or XLIFF 2.0 unit's name names its items
                group = holder[1][:-2] if holder[1] != e.key else None
                if key not in wanted and group not in wanted:
                    continue
                unknown.pop(key, None)
                if group is not None:
                    unknown.pop(group, None)
            strings += 1
            with_note += bool(e.note)
            with_limit += e.limit is not None
            if key is None:
                key = _transifex_key(item.format, e)
            named = {"key": key, "context": e.context} if e.context else key
            if e.left_alone:
                # an Android array or XLIFF 2.0 unit is named once, as in need_note
                if holder not in noted:
                    noted.add(holder)
                    left_total += 1
                    if left_total <= MAX_NOTES_KEYS:
                        left_alone.append(named)
                continue
            note = not e.note and "note" in asked and holder not in noted
            limit = e.limit is None and "limit" in asked
            noted.add(holder)
            if not (note or limit):
                continue
            in_scope += 1
            if in_scope > MAX_NOTES_KEYS:
                continue
            if note:
                need_note.append(named)
            if limit:
                need_limit.append(named)
        listed.append(
            {
                "file": path,
                "format": item.format,
                "note_field": parsed.fields.note is not None,
                "limit_field": parsed.fields.limit is not None,
                "strings": strings,
                "with_note": with_note,
                "with_limit": with_limit,
                "need_note": need_note,
                "need_limit": need_limit,
                "left_alone": left_alone,
            }
        )
    return {
        "files": listed,
        "skipped": skipped,
        "over_cap": in_scope > MAX_NOTES_KEYS,
        "in_scope": in_scope,
        "left_alone_more": max(left_total - MAX_NOTES_KEYS, 0),
        "unknown_keys": list(unknown)[:MAX_NOTES_KEYS],
        "unknown_more": max(len(unknown) - MAX_NOTES_KEYS, 0),
    }


def _transifex_key(fmt: str, entry: Entry) -> str:
    """`entry`'s key as Transifex stores it, with no context: for PO, the msgid,
    then `:` and the msgid_plural of a plural, each with `\\` and `:` escaped."""
    if fmt != po_parser.FORMAT:
        if not entry.context:
            return entry.key
        return entry.key.removeprefix(f"{entry.context}\x04")
    texts = [entry.source or ""]
    if entry.source_plural:
        texts.append(entry.source_plural)
    return ":".join(t.replace("\\", "\\\\").replace(":", "\\:") for t in texts)


# --- command line ------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description="Check the repo's locale files.")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("check")
    notes = commands.add_parser("notes")
    for each in (command, notes):
        each.add_argument("--repo", default=".")
        each.add_argument("--tx-config", action="append", default=[])
        each.add_argument("--gitapp", action="append", default=[])
        each.add_argument("--glob", action="append", default=[])
        each.add_argument("--source-language")
    notes.add_argument("--files", nargs="+", action="extend", required=True)
    notes.add_argument("--keys", nargs="+", action="extend")
    notes.add_argument(
        "--kinds", nargs="+", action="extend", choices=verify_changes.KINDS
    )
    command.add_argument("--framework", action="append", default=[])
    command.add_argument("--icu-plugin", action="store_true")
    command.add_argument("--files", nargs="+", action="extend")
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
    if args.command == "notes":
        listing = list_notes(args.repo, found, args.files, args.keys, args.kinds)
        counts = {
            "files": len(listing["files"]),
            "in_scope": listing["in_scope"],
            "over_cap": listing["over_cap"],
        }
        ok(listing, counts=counts)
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
        counts["plural_source_plain"] = len(result["plural_source_plain"])
    else:
        counts.update(result["counts"])
    ok(result, counts=counts)


if __name__ == "__main__":
    run(main)
