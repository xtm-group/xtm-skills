"""The locale files of each group, with the language each path names.

Groups come from a `.tx/config` (`--tx-config`: one per resource section), a
GitApp config (`--gitapp`: one per source file) or a glob in `.tx/config`
`file_filter` form (`--glob`: `<lang>` where the language goes, `*` for one
name part, `**` for any folders; one group per distinct match of the other
wildcards). Files a config declares, or an earlier glob lists, never join a
glob group; a glob group whose pattern is a declared group's is that group's
`unmatched`. `DEFAULT_GLOBS` always run after the given globs; with no config
argument, the `.tx/config` and GitApp configs at the repo root are read too. Each
group gets its source language
and its counts: strings and words for the source, strings for the
translations; no string's text is ever output. Only the declared
paths and the globs' folders are listed (a `**/` glob lists the repo once,
opening no file): no folder of `textfile.SKIP_FOLDERS` is entered, and a path the repo's `.gitattributes`
marks vendored or generated is never listed. A matched file that is a secret,
over 2 MB, not a regular file, not a UTF-8 path, in no locale format or a
tooling file is skipped with its reason and never opened. A default glob's
group of one file that names no language, or of files no parser reads whose
paths name no language, is read, then skipped. No process is started; no network access.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Optional,
    Pattern,
    Sequence,
    Set,
    Tuple,
)

sys.path[:0] = [str(Path(__file__).resolve().parent)]

import android_parser  # noqa: E402
import gitapp_config  # noqa: E402
import icu_parser  # noqa: E402
import json_parser  # noqa: E402
import languages  # noqa: E402
import placeholders  # noqa: E402
import po_parser  # noqa: E402
import tx_config  # noqa: E402
import xliff_parser  # noqa: E402
import yaml_parser  # noqa: E402
import yaml_reader  # noqa: E402
from locale_entries import Entry, ParseError  # noqa: E402
from script_result import fail, ok, run  # noqa: E402
from textfile import (  # noqa: E402
    PathRefused,
    TextDecodeError,
    guard_path,
    read_text,
    walk,
)

# files that are never locale files, by name or folder
TOOLING_NAMES = frozenset(
    {
        "package.json",
        "composer.json",
        "manifest.json",
        ".gitlab-ci.yml",
        ".travis.yml",
        "azure-pipelines.yml",
        "bitbucket-pipelines.yml",
    }
)
TOOLING_PREFIXES = ("tsconfig", ".eslintrc", "docker-compose", "compose.")
# package managers' lock files; a locale file such as `blocks.json` is kept
TOOLING_LOCKS = ("-lock.json", "-lock.yaml", ".lock")
TOOLING_FOLDERS = (".github/", ".circleci/")
SAMPLE = 5
MAX_FILE_BYTES = 2 * 1024 * 1024
# formats Transifex names that no parser here reads: listed, never counted
UNPARSED = {
    ".strings": "STRINGS",
    ".stringsdict": "STRINGSDICT",
    ".xcstrings": "XCSTRINGS",
    ".resx": "RESX",
    ".properties": "PROPERTIES",
}
LOCALE_EXTENSIONS = (
    ".json",
    ".yml",
    ".yaml",
    ".po",
    ".pot",
    ".xml",
    ".xlf",
    ".xliff",
    ".arb",
    *UNPARSED,
)
_CHROME = re.compile(r"(?:^|/)_locales/[^/]+/messages\.json$")
ANDROID_PATH = re.compile(r"(?:^|/)values[^/]*/[^/]+\.xml$")
_ANDROID_REGION = re.compile(r"^([a-z]{2,3})-r([A-Za-z]{2})$")
# the legacy codes Android Studio and Java still write (`values-iw/`, `iw_IL`)
_ANDROID_LEGACY = {"iw": "he", "in": "id", "ji": "yi"}
# a language tag: a language, then regions (two letters or three digits) or scripts
_TAG = re.compile(r"^[a-z]{2,3}(?:[-_](?:[A-Za-z]{4}|[A-Za-z]{2}|[0-9]{3}))+$")

LOCALE_FOLDERS = (
    "locales",
    "locale",
    "i18n",
    "lang",
    "langs",
    "languages",
    "translations",
    "messages",
    "l10n",
    "intl",
)
# each i18n library's usual locale paths, at any depth (an app in `apps/web/`)
DEFAULT_GLOBS = tuple(
    glob if glob.startswith("**/") else "**/" + glob
    for glob in (
        # i18next
        "public/locales/<lang>/*.json",
        "src/locales/<lang>.json",
        "locales/<lang>/*.json",
        # react-intl
        "src/lang/<lang>.json",
        "lang/<lang>.json",
        # Angular
        "src/locale/messages.<lang>.xlf",
        # gettext: Django, Flask-Babel, pybabel (`locale/`, `translations/`, ...)
        "<lang>/LC_MESSAGES/*.po",
        # Rails: `devise.en.yml` before `en.yml`
        "config/locales/**/*.<lang>.yml",
        "config/locales/**/<lang>.yml",
        # Symfony
        "translations/*.<lang>.yml",
        "translations/*.<lang>.xlf",
        # Android
        "src/main/res/values-<lang>/strings*.xml",
        # Apple
        "<lang>.lproj/*.strings",
        # Flutter
        "lib/l10n/*_<lang>.arb",
        # WordPress
        "languages/*-<lang>.po",
        # Chrome
        "_locales/<lang>/messages.json",
    )
) + tuple(
    f"**/{folder}/<lang>.{ext}"
    for folder in LOCALE_FOLDERS
    for ext in ("json", "yml", "po")
)
_PLURAL_SUFFIX = re.compile(r"_(?:zero|one|two|few|many|other|plural)$")
# a letter or digit (`\w` also takes `_`)
_WORD = re.compile(r"[^\W_]")
# a backslash escape, as a raw value keeps it (`\n`, `\\`)
_ESCAPE = re.compile(r"\\(.)")

_TOKEN = re.compile(r"\*\*/|<lang>|\*")
# a file name of only `*` and an extension, which any file of that type fits
_ANY_NAME = re.compile(r"\*\.[^./*]+")
_LINGUIST = {"linguist-vendored", "linguist-generated"}

Group = Dict[str, Any]


# --- globs ------------------------------------------------------------------------


def _compile(pattern: str, shortest: bool = False) -> Pattern[str]:
    """A full-match pattern for a glob: `<lang>` one name part (a repeat must be
    equal), `*` any part of one name (as little as it can with `shortest`), `**/`
    any folders; wildcards are `w0`, `w1`…"""
    body, pos, count, lang = "", 0, 0, False
    for match in _TOKEN.finditer(pattern):
        body += re.escape(pattern[pos : match.start()])
        token = match.group(0)
        if token == "<lang>":
            body += "(?P=lang)" if lang else "(?P<lang>[^/]+)"
            lang = True
        else:
            if token == "**/":
                inner = "(?:[^/]+/)*"
            else:
                inner = "[^/]*?" if shortest else "[^/]*"
            body += f"(?P<w{count}>{inner})"
            count += 1
        pos = match.end()
    return re.compile(body + re.escape(pattern[pos:]))


def _fill(pattern: str, values: Sequence[str]) -> str:
    """`pattern` with its `*` and `**/` wildcards replaced by `values`, `<lang>` kept."""
    found = iter(values)
    return _TOKEN.sub(
        lambda m: m.group(0) if m.group(0) == "<lang>" else next(found), pattern
    )


def _source_forms(pattern: str) -> List[str]:
    """The paths a source written with no language takes: `<lang>` and one `.`, `-`
    or `_` next to it dropped (`messages.<lang>.xlf`, `values-<lang>/`),
    `Base.lproj` for `<lang>.lproj`, the file name one folder up for
    `<lang>/LC_MESSAGES/` (`messages.pot` for `<lang>/LC_MESSAGES/messages.po`),
    and a `.pot` for a `.po` pattern. Any other `<lang>` that is a whole folder or
    file name has none, nor has a form with no extension left."""
    if "<lang>" not in pattern:
        return []
    head, tail = pattern.split("<lang>", 1)
    if tail.startswith(".lproj"):
        return [head + "Base" + tail]
    forms = []
    if head[-1:] in (".", "-", "_"):
        forms.append(head[:-1] + tail)
    if tail[:1] in (".", "-", "_"):
        forms.append(head + tail[1:])
    # gettext keeps its template one folder above the language folders
    if tail.startswith("/LC_MESSAGES/"):
        forms.append(head + tail[len("/LC_MESSAGES/") :])
    # a form whose file name lost its extension is not a source form
    forms = [f for f in forms if "." in f.rsplit("/", 1)[-1]]
    if pattern.endswith(".po"):
        forms = [f[: -len(".po")] + ".pot" for f in forms if f.endswith(".po")]
    return sorted(set(forms))


def _fixed_folder(pattern: str) -> str:
    """The folder of `pattern` before its first wildcard."""
    first = _TOKEN.search(pattern)
    head = pattern if first is None else pattern[: first.start()]
    return head.rsplit("/", 1)[0] if "/" in head else ""


# --- .gitattributes -----------------------------------------------------------------


def _attribute_pattern(spec: str) -> Pattern[str]:
    """A `.gitattributes` path pattern: `*`, `**` and a leading `/`. As in git,
    `dir/` matches the folder only, so it marks no file and no walk skips it."""
    anchored = spec.startswith("/") or "/" in spec.rstrip("/")
    text = spec.lstrip("/")
    # `dir/**` marks the folder too, so a walk never enters it
    tail = "(?:/.*)?" if text.endswith("/**") else ""
    text = text[: -len("/**")] if tail else text
    body = re.escape(text)
    body = (
        body.replace(r"\*\*/", "(?:.*/)?")
        .replace(r"\*\*", ".*")
        .replace(r"\*", "[^/]*")
    )
    body += tail
    return re.compile(body if anchored else "(?:.*/)?" + body)


def _excluded_by_attributes(repo: Path) -> List[Tuple[str, Pattern[str]]]:
    """`(pattern as written, pattern)` for each path pattern the repo's
    `.gitattributes` marks vendored or generated."""
    try:
        path = guard_path(repo, ".gitattributes", written=False)
        if not path.is_file():
            return []
        text, _ = read_text(path)
    except (PathRefused, TextDecodeError, OSError):
        return []
    found = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2 or parts[0].startswith("#"):
            continue
        names = {
            attr.split("=", 1)[0] for attr in parts[1:] if not attr.endswith("=false")
        }
        if names & _LINGUIST:
            found.append((parts[0], _attribute_pattern(parts[0])))
    return found


# --- scope -----------------------------------------------------------------------


def _skip_reason(
    repo: Path,
    path: str,
    configs: Set[str],
    declared: bool = False,
    lang: Optional[str] = None,
) -> Optional[str]:
    """Why a matched file is left out, read from its name, size and file type,
    never opened; None to keep it. A file a config declares keeps any extension.
    A config's source file keeps a tooling name, and so does an i18next
    namespace in a language's place (`public/locales/en/compose.json`)."""
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return "unsafe-path"
    name = path.rsplit("/", 1)[-1]
    if lang is None:
        exempt = declared
    else:
        namespace = name == "manifest.json" or name.startswith("compose.")
        exempt = namespace and _language(lang, {}) is not None
    try:
        real = guard_path(repo, path, written=False)
    except PathRefused as exc:
        return "secret" if exc.code == "env-file" else "unsafe-path"
    if (
        path in configs
        or (not exempt and name in TOOLING_NAMES)
        or (not exempt and name.startswith(TOOLING_PREFIXES))
        or name.lower().endswith(TOOLING_LOCKS)
        or path.startswith(TOOLING_FOLDERS)
    ):
        return "tooling"
    if not declared and not name.lower().endswith(LOCALE_EXTENSIONS):
        return "not-locale"
    try:
        info = real.stat()
    except OSError:
        return "unsafe-path"
    # a FIFO, socket or device would block or fail the read
    if not stat.S_ISREG(info.st_mode):
        return "not-locale"
    if info.st_size > MAX_FILE_BYTES:
        return "too-large"
    return None


def _exists(repo: Path, path: str) -> bool:
    try:
        return guard_path(repo, path, written=False).is_file()
    except PathRefused:
        return False


def _missing(repo: Path, path: str) -> bool:
    """True for a declared path that is not on disk; a path `guard_path` refuses
    is not missing: it is skipped with its reason."""
    try:
        return not guard_path(repo, path, written=False).is_file()
    except PathRefused:
        return False


# --- declared groups ----------------------------------------------------------------


def _group(
    declared_by: str,
    pattern: Optional[str],
    files: List[Tuple[str, Optional[str]]],
    *,
    fmt: Optional[str] = None,
    source_lang: Optional[str] = None,
    lang_map: Optional[Dict[str, str]] = None,
    source_file: Optional[str] = None,
    missing: Sequence[str] = (),
    default: bool = False,
) -> Group:
    """A group before its files are read: `files` are `(path, <lang> match)`;
    `default` for a group of a `DEFAULT_GLOBS` glob."""
    return {
        "declared_by": declared_by,
        "pattern": pattern,
        "type": fmt,
        "source_lang": source_lang,
        "lang_map": lang_map or {},
        "source_file": source_file,
        "files": files,
        "missing": list(missing),
        "unmatched": [],
        "default": default,
    }


def _tx_groups(repo: Path, rel: str, errors: List[Dict[str, Any]]) -> List[Group]:
    """One group per resource section of the `.tx/config` at `rel`."""
    path = guard_path(repo, rel, written=False)
    base = PurePosixPath(rel).parent.parent.as_posix()
    prefix = "" if base in ("", ".") else base + "/"
    try:
        # a FIFO or a device would block the read
        if not path.is_file():
            raise OSError(rel)
        text, _ = read_text(path)
    except (OSError, TextDecodeError):
        errors.append({"file": rel, "error": "unreadable"})
        return []
    try:
        parsed = tx_config.parse(text)
    except ValueError:
        errors.append({"file": rel, "error": "parse-error"})
        return []
    groups = []
    for resource in tx_config.resources(parsed, repo / prefix if prefix else repo):
        if "error" in resource:
            errors.append(
                {"file": rel, "error": resource["error"], "section": resource["id"]}
            )
        by_path: Dict[str, str] = {}
        for code, local in resource["translations"].items():
            # an override names its file's language, whatever <lang> matches there
            if local not in by_path or code in resource["overrides"]:
                by_path[local] = code
        source = resource["source_file"]
        # the one file a `file_filter` with no `<lang>` names stays here, named
        # for no language, so no glob takes it as a group of its own
        filtered = resource["pattern"]
        if (
            resource.get("error") == "no-lang"
            and filtered != source
            and not _missing(repo, prefix + filtered)
        ):
            by_path.setdefault(filtered, "")
        files: List[Tuple[str, Optional[str]]] = [
            (prefix + p, code) for p, code in sorted(by_path.items())
        ]
        missing = [prefix + p for p in sorted(by_path) if _missing(repo, prefix + p)]
        if source is not None and source not in by_path:
            if _missing(repo, prefix + source):
                missing.append(prefix + source)
            else:
                files.append((prefix + source, None))
        groups.append(
            _group(
                rel,
                prefix + resource["pattern"],
                [(p, c) for p, c in files if p not in missing],
                fmt=resource["type"],
                source_lang=resource["source_lang"],
                lang_map=resource["lang_map"],
                source_file=None if source is None else prefix + source,
                missing=missing,
            )
        )
    return groups


def _gitapp_groups(repo: Path, rel: str, errors: List[Dict[str, Any]]) -> List[Group]:
    """One group per source file of each filter of the GitApp config at `rel`."""
    try:
        found = gitapp_config.files(repo, rel)
    except FileNotFoundError:
        errors.append({"file": rel, "error": "unreadable"})
        return []
    if "error" in found:
        errors.append({"file": rel, "error": found["error"]})
        return []
    if not found["gitapp"]:
        errors.append({"file": rel, "error": "not-gitapp"})
        return []
    groups = []
    for item in found["filters"]:
        if "error" in item:
            errors.append(
                {"file": rel, "error": item["error"], "filter": item["index"]}
            )
            continue
        declared = {
            "fmt": item.get("file_format"),
            "source_lang": item.get("source_language"),
            "lang_map": found["language_mapping"],
        }
        for source in item["files"]:
            translations = [(t["path"], t["language"]) for t in source["translations"]]
            files = [(source["source"], None), *translations]
            groups.append(
                _group(
                    rel,
                    source["pattern"],
                    files,
                    source_file=source["source"],
                    **declared,
                )
            )
        if not item["files"] and item["missing"]:
            groups.append(
                _group(
                    rel,
                    item.get("translation_files_expression"),
                    [],
                    missing=item["missing"],
                    **declared,
                )
            )
    return groups


# --- glob groups --------------------------------------------------------------------


def _glob_groups(
    repo: Path,
    glob: str,
    listed: Dict[Tuple[str, Optional[int]], List[str]],
    claimed: Set[str],
    exclude: Callable[[str], bool],
) -> List[Tuple[str, List[Tuple[str, Optional[str]]]]]:
    """`(pattern, files)` per distinct match of the glob's other wildcards.

    Only the glob's own folder is listed, as deep as its parts go (any depth
    with `**/`), never entering what `exclude` marks."""
    folder = _fixed_folder(glob)
    rest = glob[len(folder) :].lstrip("/")
    depth = None if "**/" in glob else rest.count("/")
    if (folder, depth) not in listed:
        listed[folder, depth] = list(walk(repo, folder, exclude, depth))
    main, short = _compile(glob), _compile(glob, shortest=True)
    forms = [(form, _compile(form)) for form in _source_forms(glob)]
    grouped: Dict[Tuple[str, ...], List[Tuple[str, Optional[str]]]] = {}
    # a form named only `*` (`*.yml` for `*.<lang>.yml`) joins only a group its
    # wildcards name (`app.json` for `app.<lang>.json`); a `.pot` always does
    loose: List[Tuple[Tuple[str, ...], str, Optional[str]]] = []
    for path in listed[folder, depth]:
        if path in claimed:
            continue
        # a language first (`app_en.arb` also fits the form `*.arb`), with the
        # shortest `*` when that gives one (`app_pt_BR.arb` is `pt_BR`, not `BR`),
        # then a source form (`Base.lproj` also fits `<lang>.lproj`), then any match
        match = main.fullmatch(path)
        lang = match.group("lang") if match and "<lang>" in glob else None
        shorter = short.fullmatch(path) if lang is not None else None
        if shorter is not None and _language(shorter.group("lang"), {}) is not None:
            match, lang = shorter, shorter.group("lang")
        joins = True
        if lang is None or _language(lang, {}) is None:
            for form, pattern in forms:
                found = pattern.fullmatch(path)
                if found is None:
                    continue
                name = form.rsplit("/", 1)[-1]
                # a gettext template (`locale/*.pot`) joins only a group a
                # catalog opens, so a `.pot` beside `locale/fr.po` opens none
                joins = not _ANY_NAME.fullmatch(name) or (
                    name.endswith(".pot") and "/LC_MESSAGES/" not in glob
                )
                if joins or match is None:
                    match, lang = found, None
                else:
                    # a `*` form never takes a file the pattern matched
                    # (`messages.foo.yml`): it joins that group, named for no
                    # language
                    lang = ""
                break
        if match is None:
            continue
        # in pattern order, as `_fill` puts them back (`w10` after `w9`)
        values = tuple(v for k, v in match.groupdict().items() if k != "lang")
        if joins:
            grouped.setdefault(values, []).append((path, lang))
        else:
            loose.append((values, path, lang))
    for values, path, lang in loose:
        if values in grouped:
            grouped[values].append((path, lang))
    # Flask-Babel's documented layout keeps `messages.pot` beside `translations/`:
    # it joins that one group, unless the group already has a template
    if glob.startswith("**/") and "/LC_MESSAGES/" in glob:
        for values, path, lang in loose:
            up = (values[0] + "translations/", *values[1:])
            if values not in grouped and up in grouped:
                if not any(p.endswith(".pot") for p, _ in grouped[up]):
                    grouped[up].append((path, lang))
    return sorted((_fill(glob, values), files) for values, files in grouped.items())


# --- language, role and format ------------------------------------------------------


_STRUCTURED_KEYS = {"string", "context", "developer_comment", "character_limit"}


def _json_format(data: Any) -> Optional[str]:
    """`STRUCTURED_JSON` when every entry is an inner object of Structured JSON
    keys with a `string`, else `KEYVALUEJSON`, which reads any object; None for
    a file that is no object. Numbers, booleans and null hold no string: the
    parsers skip them."""
    if not isinstance(data, dict):
        return None
    kinds: Set[str] = set()
    stack = [data]
    while stack:
        node = stack.pop()
        if (
            isinstance(node, dict)
            and node is not data
            and isinstance(node.get("string"), str)
            and set(node) <= _STRUCTURED_KEYS
        ):
            kinds.add("structured")
        elif isinstance(node, dict):
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, str):
            kinds.add("text")
    return json_parser.STRUCTURED if kinds == {"structured"} else json_parser.KEYVALUE


def _yaml_format(text: str) -> str:
    """`YML` when the root is one mapping keyed by a language code, else `YAML_GENERIC`."""
    root = yaml_reader.read(text)
    if (
        isinstance(root, yaml_reader.Map)
        and len(root.entries) == 1
        and isinstance(root.entries[0].value, yaml_reader.Map)
        and languages.match(root.entries[0].key) is not None
    ):
        return "YML"
    return "YAML_GENERIC"


# extensions whose content declares its encoding, as `read_text` reads it
_ENCODED = {".po": "po", ".pot": "po", ".xml": "xml", ".xlf": "xml", ".xliff": "xml"}

# formats a parser here reads, whatever the file's name or folder
PARSED_FORMATS = {*json_parser.FORMATS, "YML", "YAML_GENERIC"}
PARSED_FORMATS |= {"PO", "XLIFF", "ANDROID"}


def _parse(fmt: str, text: str) -> Tuple[Optional[str], List[Entry]]:
    """The language the content names and the entries of `text` read as `fmt`."""
    if fmt in json_parser.FORMATS:
        entries, language = json_parser.parse_catalog(text, fmt)
        return language, entries
    if fmt in ("YML", "YAML_GENERIC"):
        entries, language = yaml_parser.parse_catalog(text, fmt)
        return language, entries
    if fmt == "PO":
        entries, header = po_parser.parse_catalog(text)
        return header.get("Language") or None, entries
    if fmt == "XLIFF":
        entries, target, _ = xliff_parser.parse_catalog(text)
        return target or None, entries
    return None, android_parser.parse_text(text)


def _guess(path: str, ext: str, text: str) -> Optional[str]:
    """The format from the extension and the path, with one look at the content."""
    if ext == ".json":
        return _json_format(json.loads(text))
    if ext in (".yml", ".yaml"):
        return _yaml_format(text)
    if ext in (".po", ".pot"):
        return "PO"
    if ext in (".xlf", ".xliff"):
        return "XLIFF"
    if ext == ".arb":
        return json_parser.ARB
    if ext == ".xml" and ANDROID_PATH.search(path):
        return "ANDROID"
    return None


def sniff(
    repo: Path, path: str, declared: Optional[str]
) -> Tuple[Optional[str], Optional[str], Optional[List[Entry]]]:
    """The file's format (None when no parser accepts it), the language its
    content names (a PO `Language:` header, an XLIFF target language, a Rails
    YAML root key) and its
    entries (None for a format no parser reads). A declared format is used as
    declared: parsed when a parser reads it, whatever the file's name or folder,
    else named and not parsed."""
    name = path.rsplit("/", 1)[-1].lower()
    ext = name[name.rfind(".") :] if "." in name else ""
    # the CLI reads a `type` in any case
    declared = declared.upper() if declared else None
    if declared is not None and declared not in PARSED_FORMATS:
        return declared, None, None
    if declared is None and ext in UNPARSED:
        return UNPARSED[ext], None, None
    if declared is None and ext == ".json" and _CHROME.search(path):
        return "CHROME", None, None
    try:
        text, _ = read_text(guard_path(repo, path, written=False), _ENCODED.get(ext))
        fmt = declared or _guess(path, ext, text)
        if fmt is None:
            return None, None, None
        named, entries = _parse(fmt, text)
        return fmt, named, entries
    except (
        ParseError,
        PathRefused,
        TextDecodeError,
        ValueError,
        OSError,
        RecursionError,
    ):
        # an `.arb` file is ARB by its name alone: listed, flagged unparsed
        if ext == ".arb" and declared in (None, json_parser.ARB):
            return json_parser.ARB, None, None
        return None, None, None


def is_language(name: str) -> bool:
    """Whether a name as written is a language by the CLI's rules (no `lang_map`)."""
    return _language(name, {}) is not None


def pattern_language(pattern: str, path: str) -> Optional[str]:
    """The name `path` holds where `pattern` has `<lang>`, `""` for one of its
    source forms (written with no language), else None."""
    found = _compile(pattern).fullmatch(path)
    if found is not None and "lang" in found.groupdict():
        return found.group("lang")
    if any(_compile(form).fullmatch(path) for form in _source_forms(pattern)):
        return ""
    return None


def _language(name: str, lang_map: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """`{"language", "flags", "transifex_code"?}` for a name as written, by the CLI's
    rules, or None when it is no language. A Transifex code or a `lang_map` value
    needs nothing; another spelling (`pt-br`, Android `fr-rCA` and `b+sr+Latn`)
    gets `needs-lang-map`, with `transifex_code` when exactly one code matches.
    A `lang_map` value gets the code it maps to as `transifex_code`."""
    mapped = {local: code for code, local in lang_map.items()}
    if name in mapped:
        return {"language": name, "flags": [], "transifex_code": mapped[name]}
    if name in languages.LANGUAGE_CODES:
        return {"language": name, "flags": []}
    spelled = name
    region = _ANDROID_REGION.match(name)
    if region:
        spelled = f"{region.group(1)}-{region.group(2)}"
    elif name.startswith("b+"):
        spelled = "-".join(name[2:].split("+"))
    head = re.split(r"[-_]", spelled, maxsplit=1)[0]
    spelled = _ANDROID_LEGACY.get(head, head) + spelled[len(head) :]
    code = languages.match(spelled)
    if code is not None:
        return {"language": name, "flags": ["needs-lang-map"], "transifex_code": code}
    if _TAG.match(spelled) and languages.base(spelled) in languages.LANGUAGE_CODES:
        return {"language": name, "flags": ["needs-lang-map"]}
    return None


def _valued(entry: Entry) -> bool:
    return bool(entry.text) or any(entry.plurals.values())


def _keys(entries: Optional[List[Entry]]) -> Set[str]:
    """The keys holding a value, plural suffixes (`_one`, `_other`…) collapsed."""
    return {_PLURAL_SUFFIX.sub("", e.key) for e in entries or [] if _valued(e)}


def _icu_text(message: icu_parser.Message, text: str) -> str:
    """The text nodes of a parsed ICU message, as written in `text`: an
    argument with branches gives its `other` branch (else the first), a simple
    argument and `#` give nothing."""
    pieces: List[str] = []
    # an explicit stack: a deep message must not hit the recursion limit
    stack = [iter(message.nodes)]
    while stack:
        for node in stack[-1]:
            if isinstance(node, icu_parser.Text):
                pieces.append(text[node.start : node.end])
            elif isinstance(node, icu_parser.Argument) and node.branches:
                branches = node.branches
                branch = next((b for b in branches if b.selector == "other"), None)
                stack.append(iter((branch or branches[0]).nodes))
                break
        else:
            stack.pop()
    return " ".join(pieces)


def _words(text: str) -> int:
    """Whitespace tokens holding a letter or digit, once the placeholders and
    tags are cut; a `\\n` or `\\t` escape separates words, and an ICU message
    counts its text and the `other` branch of each plural or select. Text with
    no spaces (CJK) is one word."""
    message = icu_parser.parse(text) if "{" in text else None
    if message is not None and not message.errors:
        text = _icu_text(message, text)
    pieces, pos = [], 0
    for token in placeholders.extract(text).tokens:
        if token.start >= pos:
            pieces.append(text[pos : token.start])
            pos = token.end
    pieces.append(text[pos:])
    joined = _ESCAPE.sub(
        lambda m: " " if m.group(1) in "nt" else m.group(0), " ".join(pieces)
    )
    return sum(1 for word in joined.split() if _WORD.search(word))


def _counts(
    entries: Optional[List[Entry]], words: bool, source: bool = False
) -> Tuple[Optional[int], Optional[int]]:
    """`(strings, words)`: units with a value, a plural once; words of the
    `other` form, else the first form, when `words`. A bilingual `source` with
    no value anywhere (a `.pot`, an XLIFF with no targets) counts its source
    texts, as Transifex does; an untranslated translation counts none."""
    if entries is None:
        return None, None
    by_source = (
        source and not any(map(_valued, entries)) and any(e.source for e in entries)
    )
    strings = total = 0
    for e in entries:
        if by_source:
            text = e.source_plural or e.source or ""
        elif _valued(e):
            text = (
                e.plurals.get("other") or next(iter(e.plurals.values()), "") or e.text
            )
        else:
            continue
        if text:
            strings += 1
            total += _words(text) if words else 0
    return strings, total if words else None


def _shape(
    repo: Path, group: Group, kept: List[Dict[str, Any]], given: Optional[str]
) -> Group:
    """The group with its format, source, source language, translations and
    unmatched files, and their counts."""
    source: Optional[Dict[str, Any]] = None
    items: List[Dict[str, Any]] = []
    unmatched: List[Dict[str, str]] = list(group["unmatched"])
    formats: List[str] = []
    named_by_path = {item["lang"] for item in kept if item["lang"]}
    for item in kept:
        path, lang = item["path"], item["lang"]
        fmt, named, entries = sniff(repo, path, group["type"])
        if fmt is None:
            unmatched.append({"path": path, "reason": "not-locale"})
            continue
        formats.append(fmt)
        # an ARB file named for no language (`intl_messages.arb`) takes the one
        # its `@@locale` names, unless a file is named for it
        if (
            lang == ""
            and fmt == json_parser.ARB
            and named
            and is_language(named)
            and named not in named_by_path
        ):
            lang = named
        # `""`: a file named for no language, never the source
        if lang == "":
            unmatched.append({"path": path, "reason": "no-language"})
            continue
        # an XLIFF with a target language is a translation by its content
        target = fmt == "XLIFF" and bool(named)
        found = {"path": path, "entries": entries, "target": target}
        # the format first, then the path, then a declared source file; an
        # XLIFF with no target is a source when its path names no language
        if source is None and (
            lang is None
            or path == group["source_file"]
            or path.endswith(".pot")
            or (
                fmt == "XLIFF"
                and named is None
                and _language(lang, group["lang_map"]) is None
            )
        ):
            source = {**found, "language": lang or named}
            continue
        info = _language(lang, group["lang_map"]) if lang else None
        # a Rails root key is shared by every file of its locale: it names the
        # file's language only when a folder does (`en/models.yml`), so
        # `models.yml` holding `en:` is no `en` translation
        rails = fmt in ("YML", "YAML_GENERIC")
        if info is None and named and (not rails or named in path.split("/")[:-1]):
            info = _language(named, group["lang_map"])
        if info is None:
            unmatched.append({"path": path, "reason": "no-language"})
            continue
        if entries is None:
            info["flags"].append("unparsed")
        items.append({**found, **info})

    def take(code: str) -> Optional[Dict[str, Any]]:
        for item in items:
            if code in (item["language"], item.get("transifex_code")):
                items.remove(item)
                return item
        return None

    def take_given(code: str) -> Optional[Dict[str, Any]]:
        # as given, then its Transifex spelling, then its language (`en-us`)
        for want in (code, languages.match(code), languages.base(code)):
            found = take(want) if want else None
            if found is not None:
                return found
        # else the one file of its language (`en` takes `en-US.json`)
        same = [i for i in items if languages.base(i["language"]) == code.lower()]
        if len(same) == 1:
            items.remove(same[0])
            return same[0]
        return None

    # the source language: declared, a source form, given, the file holding
    # every key, else unclear
    candidates: List[Dict[str, Any]] = []
    declared = group["source_lang"]
    if declared:
        status, code = "declared", declared
        source = source or take(declared)
    elif source is not None:
        status, code = "detected", source["language"]
        if code is None:
            # a catalog of the given language beats a `.pot` (Django's `en`)
            pot = source["path"].endswith(".pot")
            own = take_given(given) if given and pot else None
            if own is not None:
                unmatched.append({"path": source["path"], "reason": "no-language"})
                source = own
            status, code = (
                ("given", own["language"] if own else given)
                if given
                else ("unclear", None)
            )
    elif given:
        source = take_given(given)
        status, code = "given", source["language"] if source else given
    else:
        every = set().union(*(_keys(i["entries"]) for i in items))
        full = [
            i
            for i in items
            if i["entries"] is not None
            and not i["target"]
            and _keys(i["entries"]) >= every
        ]
        # PO and XLIFF hold the same source texts in every file, so their keys
        # decide nothing: each of their files is a candidate (the source PO
        # often has no translation at all)
        bilingual = bool(set(formats) & {"PO", "XLIFF"})
        if len(full) == 1 and not bilingual:
            status, code = "detected", full[0]["language"]
            source = take(code)
        else:
            status, code = "unclear", None
            candidates = (
                [i for i in items if i["entries"] is not None and not i["target"]]
                if bilingual
                else full
            )
    flags = []
    if status == "unclear":
        flags.append("source-unclear")
    elif source is None:
        flags.append("no-source")

    translations: List[Dict[str, Any]] = []
    for item in items:
        strings, words = _counts(item["entries"], item in candidates)
        entry = {
            "path": item["path"],
            "language": item["language"],
            "strings": strings,
            "words": words,
            "flags": item["flags"],
        }
        if "transifex_code" in item:
            entry["transifex_code"] = item["transifex_code"]
        translations.append(entry)
    seen = Counter(t.get("transifex_code", t["language"]) for t in translations)
    for item in translations:
        if seen[item.get("transifex_code", item["language"])] > 1:
            item["flags"].append("language-duplicate")
    if source is not None:
        strings, words = _counts(source["entries"], True, source=True)
        source = {
            "path": source["path"],
            # a declared or given code names a source whose path holds none
            "language": source["language"] or code,
            "strings": strings,
            "words": words,
        }
    return {
        "id": None,  # numbered once the group is kept
        "declared_by": group["declared_by"],
        "pattern": group["pattern"],
        "lang_map": group["lang_map"],
        # the CLI reads a `type` in any case
        "format": (group["type"] or "").upper() or (formats[0] if formats else None),
        "source": source,
        "source_language": {
            "code": code,
            "status": status,
            "candidates": [i["language"] for i in candidates]
            if candidates
            else ([code] if code else []),
        },
        "translations": translations,
        "unmatched": unmatched,
        "missing": group["missing"],
        "flags": flags,
    }


# --- collect ------------------------------------------------------------------------


def _hand_over(
    repo: Path,
    declared: List[Group],
    pattern: str,
    files: List[Tuple[str, Optional[str]]],
    configs: Set[str],
    skipped: Dict[str, str],
) -> List[Tuple[str, Optional[str]]]:
    """The files of a glob group, or none when a declared group has the same
    pattern: they then go to that group's `unmatched` as `not-in-config`, or to
    `skipped` with their reason."""
    owner = next((g for g in declared if g["pattern"] == pattern), None)
    if owner is None:
        return files
    for path, lang in files:
        reason = _skip_reason(repo, path, configs, lang=lang)
        if reason is not None:
            skipped[path] = reason
        else:
            owner["unmatched"].append({"path": path, "reason": "not-in-config"})
    return []


def _root_yaml(repo: Path) -> List[str]:
    """The YAML files at the repo root, but lock files and files over 2 MB;
    `guard_path` refuses a secret one later."""
    try:
        found = [
            e.name
            for e in os.scandir(repo)
            if e.is_file() and e.stat().st_size <= MAX_FILE_BYTES
        ]
    except OSError:
        return []
    names = [n.lower() for n in found]
    return sorted(
        n
        for n, low in zip(found, names)
        if low.endswith((".yml", ".yaml")) and not low.endswith(TOOLING_LOCKS)
    )


def _printable(path: str) -> str:
    """`path` with any byte that is not UTF-8 escaped, so it can be printed."""
    return path.encode("utf-8", "backslashreplace").decode("utf-8")


def collect(
    repo: Any,
    tx_configs: Iterable[str] = (),
    gitapp_configs: Iterable[str] = (),
    globs: Iterable[str] = (),
    source_language: Optional[str] = None,
) -> Dict[str, Any]:
    """The groups, the errors, the skipped files and the counts.

    Each group: `id`, `declared_by` (the config's path, or `glob`), `pattern`
    (`<lang>` where the language goes), `lang_map` (the config's `{code: name}`,
    else empty), `format`, `source` (`{"path",
    "language", "strings", "words"}`, or None), `source_language` (`{"code",
    "status", "candidates"}`, status `declared`, `detected`, `given` or
    `unclear`), `translations` (`{"path", "language", "strings", "words",
    "flags", "transifex_code"?}`; `words` only for a candidate source),
    `unmatched` (`{"path", "reason"}`: `no-language`; `not-in-config`, a file
    a declared group's pattern holds but its config does not take; or
    `not-locale`, a file no parser accepts), `missing` (declared files not on
    disk) and `flags` (`source-unclear`, `no-source`). `DEFAULT_GLOBS` run after
    any `globs`; with no config argument, the root's configs are read too. A
    group of a `globs` glob is kept even when no file names a language; a
    default glob's group of one such file, or of files no parser accepts whose
    paths name no language, is no group: its files are `skipped`. `skipped.files`
    maps every skipped path to its reason; `skipped.gitattributes` lists the
    `.gitattributes` patterns that left out a file a glob matches, a locale
    folder or a language folder in one. `configs` holds `{"path", "type",
    "linked"}` for each config read, `type` `file-based` or `gitapp`; `linked`
    is false for a `.tx/config` that doesn't parse or has no resource section.
    One that can't be read or is no GitApp config is only in `errors`.
    Raises `PathRefused` for a config path outside the repo.
    """
    root = Path(repo)
    errors: List[Dict[str, Any]] = []
    top = guard_path(root, "")

    def relative(rel: str) -> str:
        """A config path as given (absolute, or with backslashes), repo-relative."""
        return guard_path(root, rel).relative_to(top).as_posix()

    tx_list = [relative(rel) for rel in tx_configs]
    gitapp_list = [relative(rel) for rel in gitapp_configs]
    # a glob is read as a `file_filter` is: a backslash is a separator, and
    # empty and `.` parts are dropped
    globs = [tx_config.cli_path(g.strip()) for g in globs]
    given_globs = len(globs)
    globs += DEFAULT_GLOBS
    defaults = not (tx_list or gitapp_list)
    if defaults:
        tx_list = [".tx/config"] if _exists(root, ".tx/config") else []
    declared = [g for rel in tx_list for g in _tx_groups(root, rel, errors)]
    declared += [g for rel in gitapp_list for g in _gitapp_groups(root, rel, errors)]
    for name in _root_yaml(root) if defaults else []:
        # a root YAML file is a GitApp config only by its content
        found: List[Dict[str, Any]] = []
        try:
            root_groups = _gitapp_groups(root, name, found)
        except PathRefused:
            continue
        if not any(e["error"] in ("not-gitapp", "unreadable") for e in found):
            declared += root_groups
            errors += found
            gitapp_list.append(name)
    claimed = {path for group in declared for path, _ in group["files"]}
    listed: Dict[Tuple[str, Optional[int]], List[str]] = {}
    patterns = _excluded_by_attributes(root)
    matchers = [_compile(g) for glob in globs for g in (glob, *_source_forms(glob))]
    folders = {name.lower() for name in LOCALE_FOLDERS} | {"_locales", "res"}
    left_out: Set[str] = set()

    def exclude(path: str) -> bool:
        """Whether `.gitattributes` leaves `path` out; a pattern that leaves out
        a file a glob matches, a locale folder or a language folder in one
        (`public/locales/fr`) is kept for the output. As in git, only `dir/**`
        leaves out a folder's files."""
        matched = [spec for spec, p in patterns if p.fullmatch(path)]
        if not matched:
            return False
        folder = os.path.isdir(root / path)
        spec = next((s for s in matched if not folder or s.endswith("/**")), None)
        parent, _, name = path.rpartition("/")
        if spec is not None and (
            any(m.fullmatch(path) for m in matchers)
            or folder
            and (
                name.lower() in folders
                or parent.rsplit("/", 1)[-1].lower() in folders
                and _language(name, {}) is not None
            )
        ):
            left_out.add(spec)
        return spec is not None

    skipped: Dict[str, str] = {}
    configs = set(gitapp_list) | set(tx_list)
    found = list(declared)
    for index, glob in enumerate(globs):
        for pattern, files in _glob_groups(root, glob, listed, claimed, exclude):
            claimed.update(path for path, _ in files)
            # a file a declared group's pattern holds but its config does not
            # take is that group's
            files = _hand_over(root, declared, pattern, files, configs, skipped)
            if files:
                default = index >= given_globs
                found.append(_group("glob", pattern, files, default=default))
    groups: List[Group] = []
    for group in found:
        kept: List[Dict[str, Any]] = []
        by_config = group["declared_by"] != "glob"
        for path, lang in group["files"]:
            reason = _skip_reason(root, path, configs, by_config, lang)
            if reason is None:
                kept.append({"path": path, "lang": lang})
            else:
                skipped[path] = reason
        if not (kept or group["missing"] or by_config):
            continue
        shaped = _shape(root, group, kept, source_language)
        if group["default"] and not (shaped["source"] or shaped["translations"]):
            unmatched_reasons = [u["reason"] for u in shaped["unmatched"]]
            # one file of a default glob that names no language and is no
            # source form (`src/i18n/config.json`), or files no parser reads
            # whose paths name no language: not a locale group. A locale file
            # that fails to parse stays, for the assessment to show
            named = any(k["lang"] and _language(k["lang"], {}) for k in kept)
            if unmatched_reasons == ["no-language"] or (
                set(unmatched_reasons) == {"not-locale"} and not named
            ):
                for item in shaped["unmatched"]:
                    skipped[item["path"]] = item["reason"]
                continue
        shaped["id"] = f"g{len(groups) + 1}"
        groups.append(shaped)
    reasons = Counter(skipped.values())
    unread = {e["file"] for e in errors if e["error"] in ("not-gitapp", "unreadable")}
    typed = {path: "file-based" for path in tx_list}
    typed.update((path, "gitapp") for path in gitapp_list)
    # a `.tx/config` gives one group per resource section
    sections = {g["declared_by"] for g in declared}
    return {
        "groups": groups,
        "errors": errors,
        "configs": [
            {
                "path": path,
                "type": kind,
                "linked": kind == "gitapp" or path in sections,
            }
            for path, kind in sorted(typed.items())
            if path not in unread
        ],
        "skipped": {
            "count": len(skipped),
            "reasons": dict(sorted(reasons.items())),
            # a path that is not UTF-8 can't be printed as it is
            "sample": [_printable(p) for p in sorted(skipped)[:SAMPLE]],
            # every skipped path with its reason, for a caller in process;
            # `main` leaves it out of the printed result
            "files": {_printable(p): reason for p, reason in sorted(skipped.items())},
            "gitattributes": sorted(left_out),
        },
        "counts": {
            "groups": len(groups),
            "files": sum(
                len(g["translations"]) + (g["source"] is not None) for g in groups
            ),
            "unmatched": sum(len(g["unmatched"]) for g in groups),
            "missing": sum(len(g["missing"]) for g in groups),
            "skipped": len(skipped),
        },
    }


# --- command line -------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description="List the locale files of each group.")
    parser.add_argument("--repo", default=".")
    parser.add_argument("--tx-config", action="append", default=[])
    parser.add_argument("--gitapp", action="append", default=[])
    parser.add_argument("--glob", action="append", default=[])
    parser.add_argument("--source-language")
    args = parser.parse_args()
    if not os.path.isdir(args.repo):
        fail("repo is not a folder")
    if args.source_language and not is_language(args.source_language):
        fail("unknown source language", code="unknown-language")
    try:
        result = collect(
            args.repo, args.tx_config, args.gitapp, args.glob, args.source_language
        )
    except PathRefused as exc:
        fail("config refused", code=exc.code)
    del result["skipped"]["files"]
    # over the output limit, the result goes to a file and stdout gets its counts
    ok(result, counts=result["counts"])


if __name__ == "__main__":
    run(main)
