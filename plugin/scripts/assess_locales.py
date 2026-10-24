"""Locale files: language codes, formats, parsing, and the groups a config declares.

`language_of` reads the Transifex language code a path stands for (its file name
first, then its folders, nearest first) through the static list in
`language_codes`, and always returns the list's own spelling. `detect_format`
names the format of a file in the repo, or None when it is not a locale file.
`PARSERS` is the one place that sends a format to its parser. `build_groups`
turns the groups a `.tx/config` or a GitApp config declares into locale groups and
files per app.
Standard library only; no network access, nothing is executed.
"""

from __future__ import annotations

import bisect
import json
import os
import re
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple, Union

import android_parser
import assess_files
import assess_setups
import assess_stacks
import json_parser
import po_parser
import textfile
import xliff_parser
import yaml_parser
import yaml_reader
from locale_entries import Entry, ParseError
from yaml_reader import Map, Scalar

KEYVALUEJSON = "KEYVALUEJSON"
STRUCTURED_JSON = "STRUCTURED_JSON"
CHROME = "CHROME"
YML = "YML"
YAML_GENERIC = "YAML_GENERIC"
PO = "PO"
ANDROID = "ANDROID"
XLIFF = "XLIFF"
# Formats that are reported but not checked.
STRINGS = "STRINGS"
XCSTRINGS = "XCSTRINGS"
ARB = "ARB"
RESX = "RESX"
PROPERTIES = "PROPERTIES"

# A file larger than this is not read to tell its format.
MAX_FILE_BYTES = assess_files.MAX_FILE_BYTES

_ANDROID_LEGACY = {"iw": "he", "in": "id", "ji": "yi"}
_ANDROID_REGION = re.compile(r"r([A-Za-z]{2}|[0-9]{3})")

_CHROME_PATH = re.compile(r"(?:^|/)_locales/([^/]+)/messages\.json$")
_ANDROID_PATH = re.compile(r"(?:^|/)res/values[^/]*/[^/]+\.xml$")
_ANDROID_TAG = re.compile(r"<(?:string|plurals|string-array)[\s>/]")
_YAML_TOP_KEY = re.compile(
    r"""^(?:"([^"]*)"|'([^']*)'|([^\s#'"\-\[\]{}&*!|>%@`,?][^:]*)):(?:\s|$)"""
)

# Tooling files that look like locale files by their content but are not.
_JSON_TOOLING = (
    "package.json",
    "package-lock.json",
    "npm-shrinkwrap.json",
    "composer.json",
    "angular.json",
    "nx.json",
    "lerna.json",
    "turbo.json",
)
_JSON_TOOLING_PREFIXES = ("tsconfig", "jsconfig")
_YAML_TOOLING = (
    "transifex.yml",
    "transifex.yaml",
    ".gitlab-ci.yml",
    ".gitlab-ci.yaml",
    "pnpm-workspace.yaml",
    "crowdin.yml",
    "crowdin.yaml",
    ".phrase.yml",
)


# -- language codes -----------------------------------------------------------


# The language rule is shared with stack detection, so both read file names alike.
name_language = assess_stacks.name_language


def _segment_language(segments: Iterable[str]) -> Optional[str]:
    """The code of the first segment that matches whole, else of the first that splits.

    The segments are given longest first, so the longest whole segment wins.
    """
    found = list(segments)
    for segment in found:
        code = assess_stacks.match_language(segment)
        if code is not None:
            return code
    for segment in found:
        code = assess_stacks.split_language(segment)
        if code is not None:
            return code
    return None


def _android_language(qualifier: str) -> Optional[str]:
    """The language of a `values-<qualifier>` folder (`fr`, `fr-rCA`, `b+sr+Latn`)."""
    if qualifier.startswith("b+"):
        return name_language(qualifier[2:].replace("+", "-"))
    tokens = qualifier.split("-")
    tokens[0] = _ANDROID_LEGACY.get(tokens[0], tokens[0])
    language = assess_stacks.match_language(tokens[0])
    if language is None:
        return None
    if len(tokens) > 1:
        region = _ANDROID_REGION.fullmatch(tokens[1])
        if region:
            return name_language(f"{tokens[0]}-{region.group(1)}") or language
    return language


def language_of(rel: str) -> Optional[str]:
    """The language code a repo path stands for, or None.

    The file name is read first (its stem, or a `.<lang>` or `_<lang>` suffix of
    it), then the folders, nearest first: a folder named like a code, an Android
    `values-<qualifier>` folder, or a `<lang>.lproj` folder. `values`, `Base.lproj`
    and other folders of unknown language stop the search. The code is the list's
    spelling; a name with a region or script the list does not hold gives its
    language.
    """
    parts = rel.split("/")
    stem = os.path.splitext(parts[-1])[0]
    code = _segment_language(assess_stacks.stem_segments(stem, "._"))
    if code is not None:
        return code
    for folder in reversed(parts[:-1]):
        if folder.endswith(".lproj"):
            return name_language(folder[: -len(".lproj")])
        if folder == "values" or folder.startswith("values-"):
            return _android_language(folder[len("values-") :])
        code = name_language(folder)
        if code is not None:
            return code
    return None


# -- format detection ---------------------------------------------------------


def _read(repo: Union[str, "os.PathLike[str]"], rel: str) -> Optional[str]:
    """The text of the repo file `rel`, or None when it cannot be read."""
    try:
        path = textfile.guard_path(repo, rel, written=False)
        if os.path.getsize(path) > MAX_FILE_BYTES:
            return None
        text, _encoding = textfile.read_text(path)
    except (OSError, ValueError, RuntimeError):
        return None
    return text


def _json_format(text: str) -> Optional[str]:
    """`STRUCTURED_JSON`, `KEYVALUEJSON` or None for a JSON text.

    An entry is an object with a `string` key whose value is a string or an
    object (a plural). The file is structured when it has entries and no scalar
    outside them; it is key-value when it has a string and no `null` outside
    entries (numbers and booleans may sit beside the strings).
    """
    try:
        root = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(root, dict):
        return None
    entries = strings = strays = 0
    has_null = False
    stack: List[Any] = [(root, False, True)]
    while stack:
        node, in_entry, is_root = stack.pop()
        if isinstance(node, dict):
            entry = (
                not is_root
                and "string" in node
                and isinstance(node["string"], (str, dict))
            )
            if entry:
                entries += 1
            stack.extend((child, in_entry or entry, False) for child in node.values())
        elif isinstance(node, list):
            stack.extend((child, in_entry, False) for child in node)
        else:
            if isinstance(node, str):
                strings += 1
            if not in_entry:
                strays += 1
                has_null = has_null or node is None
    if entries and not strays:
        return STRUCTURED_JSON
    if strings and not has_null:
        return KEYVALUEJSON
    return None


def _yaml_by_lines(text: str) -> Optional[str]:
    """The YAML format of a text the YAML reader cannot read (a syntax error or a
    construct it does not support), from its top-level keys."""
    if assess_setups.is_gitapp_text(text):
        return None
    keys: List[str] = []
    for line in text.splitlines():
        if not line or line[0] in " \t#%" or line.startswith(("---", "...")):
            continue
        if line == "-" or line.startswith("- "):
            return YAML_GENERIC
        match = _YAML_TOP_KEY.match(line)
        if match:
            keys.append(next(group for group in match.groups() if group is not None))
    if len(keys) == 1 and name_language(keys[0].strip()) is not None:
        return YML
    return YAML_GENERIC


def _yaml_format(text: str) -> Optional[str]:
    """`YML` (rooted at one language), `YAML_GENERIC` or None for a YAML text."""
    try:
        root = yaml_reader.read(text)
    except RecursionError:
        return None
    except ParseError:
        # the reader refused the text (invalid, or valid YAML it does not read):
        # the lines decide
        return _yaml_by_lines(text)
    if root is None or isinstance(root, Scalar) or assess_setups.is_gitapp_config(root):
        return None
    if (
        isinstance(root, Map)
        and len(root.entries) == 1
        and name_language(root.entries[0].key) is not None
    ):
        return YML
    return YAML_GENERIC


def _is_json_tooling(base: str) -> bool:
    return base in _JSON_TOOLING or base.startswith(_JSON_TOOLING_PREFIXES)


def _is_yaml_tooling(rel: str, base: str) -> bool:
    return (
        base in _YAML_TOOLING
        or ".github" in rel.split("/")[:-1]
        or base.startswith("docker-compose")
        or base.endswith("lock.yaml")
    )


def detect_format(
    repo: Union[str, "os.PathLike[str]"], rel: str, declared: bool = False
) -> Optional[str]:
    """The format of the repo file `rel`, or None when it is not a locale file.

    A JSON or YAML file counts only when its path says it is a locale file (a
    locale folder or a language in a name, `assess_stacks.is_locale_path`), then
    it is read to tell the formats apart. Android XML is read too; the other
    formats go by their name. `declared=True` is for a file a config names as a
    locale file: the path needs no such signal, and a `.properties` file needs no
    language in its name. A file that cannot be read is None, and so is JSON that
    does not parse; YAML that does not parse is told by its top-level keys.
    """
    base = rel.rsplit("/", 1)[-1].lower()
    ext = os.path.splitext(base)[1]
    if ext in (".po", ".pot"):
        return PO
    if ext in (".xlf", ".xliff"):
        return XLIFF
    if ext in (".strings", ".stringsdict"):
        return STRINGS
    simple = {".xcstrings": XCSTRINGS, ".arb": ARB, ".resx": RESX}
    if ext in simple:
        return simple[ext]
    if ext == ".properties":
        if declared:
            return PROPERTIES
        # `*_<lang>.properties`: a language after an underscore
        original = os.path.splitext(rel.rsplit("/", 1)[-1])[0]
        segments = assess_stacks.stem_segments(original, "_", whole=False)
        return PROPERTIES if _segment_language(segments) is not None else None
    if ext == ".xml":
        if not _ANDROID_PATH.search(rel):
            return None
        text = _read(repo, rel)
        return ANDROID if text is not None and _ANDROID_TAG.search(text) else None
    if ext == ".json":
        chrome = _CHROME_PATH.search(rel)
        if chrome and name_language(chrome.group(1)) is not None:
            return CHROME
        if _is_json_tooling(base) or not (
            declared or assess_stacks.is_locale_path(rel)
        ):
            return None
        text = _read(repo, rel)
        return _json_format(text) if text is not None else None
    if ext in (".yml", ".yaml"):
        if _is_yaml_tooling(rel, base) or not (
            declared or assess_stacks.is_locale_path(rel)
        ):
            return None
        text = _read(repo, rel)
        return _yaml_format(text) if text is not None else None
    return None


# -- parsing ------------------------------------------------------------------


# the one dispatch from a format to its parser, with what the parser's `parse`
# and `parse_text` take besides the file or the text; Android files are read
# as source files, so strings marked `translatable="false"` are entries too
PARSERS: Dict[str, Tuple[ModuleType, Dict[str, Any]]] = {
    KEYVALUEJSON: (json_parser, {"fmt": KEYVALUEJSON}),
    STRUCTURED_JSON: (json_parser, {"fmt": STRUCTURED_JSON}),
    YML: (yaml_parser, {"fmt": YML}),
    YAML_GENERIC: (yaml_parser, {"fmt": YAML_GENERIC}),
    PO: (po_parser, {}),
    ANDROID: (android_parser, {"source": True}),
    XLIFF: (xliff_parser, {}),
}


def parse_file(path: str, fmt: str) -> Optional[List[Entry]]:
    """Parse the file at `path` as format `fmt`, or None when no parser reads it.

    `path` is a path the caller has already checked with `textfile.guard_path`.
    A parser raises `ParseError` for a file that does not parse; an unreadable
    file raises `OSError` and a deeply nested one can raise `RecursionError`,
    which the caller handles. `fmt` is read in any case, as a declared `type`
    may be written.
    """
    found = PARSERS.get(fmt.upper())
    if found is None:
        return None
    module, options = found
    parsed: List[Entry] = module.parse(path, **options)
    return parsed


def parse_text(text: str, fmt: str) -> List[Entry]:
    """Parse `text` as format `fmt`, a key of `PARSERS`; raises as `parse_file`."""
    module, options = PARSERS[fmt]
    parsed: List[Entry] = module.parse_text(text, **options)
    return parsed


# -- declared groups ----------------------------------------------------------

_LANG = "<lang>"
_DRIVE = re.compile(r"[A-Za-z]:")
_ROLE_SOURCE = "source"
_ROLE_TRANSLATION = "translation"
_ROLE_UNKNOWN = "unknown"

PathOrNone = Tuple[Optional[str], bool]


def _clean_segments(path: str) -> str:
    """The path without empty and `.` segments; a trailing `/` is kept."""
    cleaned = "/".join(part for part in path.split("/") if part not in ("", "."))
    return cleaned + "/" if cleaned and path.endswith("/") else cleaned


def _tx_path(base: str, text: str) -> PathOrNone:
    """A `.tx/config` path resolved from `base`: `(path, refused)`.

    A leading `./` is dropped and `\\` becomes `/` when the path has no `/`. A
    path with a `..` segment, an absolute path and a drive path are refused; a
    blank one is no path at all (`(None, False)`).
    """
    path = text.strip()
    if not path:
        return None, False
    if "/" not in path and not _DRIVE.match(path):
        path = path.replace("\\", "/")
    if path.startswith("/") or _DRIVE.match(path):
        return None, True
    if ".." in re.split(r"[/\\]", path):
        return None, True
    path = _clean_segments(path)
    if not path:
        return None, False
    return (f"{base}/{path}" if base else path), False


def _git_path(text: str) -> PathOrNone:
    """A GitApp path, relative to the repo root: `(path, refused)`.

    A leading `./` or `/` goes with the other empty and `.` segments (`.github`
    stays); a `..` segment is refused; a blank path is no path at all.
    """
    path = text.strip()
    if ".." in path.split("/"):
        return None, True
    path = _clean_segments(path)
    return (path or None), False


def _compile(pattern: str) -> Optional["re.Pattern[str]"]:
    """The regex of a filter with `<lang>`: one path segment, repeats must agree."""
    parts = pattern.split(_LANG)
    if len(parts) == 1:
        return None
    text = re.escape(parts[0]) + "(?P<lang>[^/]+)" + re.escape(parts[1])
    for part in parts[2:]:
        text += "(?P=lang)" + re.escape(part)
    return re.compile(text)


def _lookup(code: str, lang_map: Dict[str, str]) -> Optional[str]:
    """The Transifex code a file's language code stands for, or None.

    The code is looked up case-exact among the local values of `lang_map` (the
    first key in config order wins). Otherwise it counts only when it is exactly a
    Transifex code, as the CLI sends a captured code as written: `pt-br` with no
    map is None, `pt_BR` is `pt_BR`.
    """
    for remote, local in lang_map.items():
        if local == code:
            return remote
    return code if code in assess_stacks.LANGUAGE_CODES else None


@dataclass
class _Spec:
    """One declared group, its paths resolved."""

    entry: Dict[str, Any]
    declared_by: Dict[str, Any]
    pattern: Optional[str] = None
    regex: Optional["re.Pattern[str]"] = None
    single: Optional[str] = None
    source: Optional[str] = None
    source_text: Optional[str] = None
    source_refused: bool = False
    # (local code, resolved path or None when refused, path as written)
    overrides: List[Tuple[str, Optional[str], str]] = field(default_factory=list)
    lang_map: Dict[str, str] = field(default_factory=dict)
    declared_type: Optional[str] = None
    source_lang: Optional[str] = None
    # GitApp `dir` and `dynamic` filters: the sources are found first, then each
    # translation path is built from them (set by `_spec`)
    gitapp: Optional[Dict[str, str]] = None


def _text(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and value.strip() else None


def _spec(entry: Dict[str, Any]) -> _Spec:
    if entry["kind"] == "file-based":
        base = entry.get("base") or ""

        def resolve(text: str) -> PathOrNone:
            return _tx_path(base, text)

        by = {"file": entry["file"], "section": entry["section"]}
        filter_text = _text(entry.get("file_filter"))
        source_text = _text(entry.get("source_file"))
        declared_type = entry.get("type")
        source_lang = entry.get("source_lang")
        single_file_ok = True
    else:
        resolve = _git_path
        by = {"file": entry["file"], "filter": entry["index"]}
        filter_text = _text(entry.get("translation_files_expression"))
        source_text = _text(entry.get("source_file"))
        declared_type = entry.get("file_format")
        source_lang = entry.get("source_language")
        single_file_ok = entry.get("filter_type") == "file"
    spec = _Spec(
        entry=entry,
        declared_by=by,
        lang_map=dict(entry.get("lang_map") or {}),
        declared_type=declared_type,
        source_lang=source_lang,
    )
    if filter_text is not None:
        path, refused = resolve(filter_text)
        if refused:
            spec.pattern = filter_text
        elif path is not None:
            if entry["kind"] == "gitapp":
                path = _gitapp_pattern(spec, entry, path, source_text)
            spec.pattern = path
            if spec.gitapp is None:
                spec.regex = _compile(path)
            if spec.regex is None and spec.gitapp is None and single_file_ok:
                spec.single = path
    if source_text is not None:
        spec.source, spec.source_refused = resolve(source_text)
        spec.source_text = source_text
    for local, text in (entry.get("overrides") or {}).items():
        path, refused = resolve(text)
        if refused:
            spec.overrides.append((local, None, text))
        elif path is not None:
            spec.overrides.append((local, path, text))
    return spec


def _gitapp_pattern(
    spec: _Spec, entry: Dict[str, Any], path: str, source_text: Optional[str]
) -> str:
    """The translation pattern of a GitApp filter, as GitApp builds a path.

    A `file` filter whose expression ends in `/` is a folder: the translation is
    that folder plus the source file's name. A `dir` filter's expression is a
    folder too, the translation adds the source's path below `source_file_dir`
    (a PO `.pot` becomes `.po`). A `dynamic` filter's `<file>` and `<dir>` take the
    values the source expression captured. For the last two `spec.gitapp` holds
    the fields `_gitapp_members` needs.
    """
    kind = entry.get("filter_type")
    if kind == "file":
        source, _refused = _git_path(source_text) if source_text else (None, False)
        if path.endswith("/") and source is not None:
            return path + source.rsplit("/", 1)[-1]
    elif kind == "dir":
        folder, refused = _git_path(entry.get("source_file_dir") or "")
        extension = (entry.get("source_file_extension") or "").lstrip(".")
        if not refused and extension:
            spec.gitapp = {
                "type": "dir",
                "source_dir": folder.rstrip("/") + "/" if folder else "",
                "extension": extension,
                "format": str(entry.get("file_format") or "").upper(),
                "expression": path.rstrip("/") + "/",
            }
            return path.rstrip("/") + "/"
    elif kind == "dynamic":
        expression, refused = _git_path(entry.get("source_files_expression") or "")
        if not refused and expression:
            spec.gitapp = {
                "type": "dynamic",
                "source_expression": expression,
                "expression": path,
            }
    return path


def _excluded_by(entries: Iterable[Dict[str, Any]]) -> Callable[[str], bool]:
    """A test for a path that `list_files` left out: skipped or generated.

    An entry matches its own path; a folder entry also matches what is under it.
    """
    exact: Set[str] = set()
    folders: Set[str] = set()
    for entry in entries:
        path = entry["path"]
        if entry.get("folder") or path.endswith("/"):
            folders.add(path.rstrip("/") + "/")
        else:
            exact.add(path)

    def excluded(path: str) -> bool:
        if path in exact:
            return True
        # each folder above the path, as `a/`, `a/b/`, ...
        cut = path.find("/")
        while cut != -1:
            if path[: cut + 1] in folders:
                return True
            cut = path.find("/", cut + 1)
        return False

    return excluded


def _candidates(names: List[str], spec: _Spec) -> List[str]:
    """The sorted `names` a spec's filter can match: those with its fixed start.

    The fixed start is the filter up to its first `<lang>`; a single-file filter
    can only match itself.
    """
    if spec.single is not None:
        return [spec.single] if _contains(names, spec.single) else []
    if spec.regex is None or spec.pattern is None:
        return []
    return _with_prefix(names, spec.pattern.split(_LANG, 1)[0])


def _with_prefix(names: List[str], prefix: str) -> List[str]:
    start = bisect.bisect_left(names, prefix)
    end = start
    while end < len(names) and names[end].startswith(prefix):
        end += 1
    return names[start:end]


_TOKENS = re.compile(r"<(lang|dir|file)>")


def _expression_regex(expression: str, whole: Dict[str, str]) -> "re.Pattern[str]":
    """The regex of an expression with `<lang>`, `<dir>` and `<file>`.

    `whole` gives the regex of each token the first time it is seen; a repeat must
    equal the first.
    """
    out = ""
    seen: Set[str] = set()
    last = 0
    for token in _TOKENS.finditer(expression):
        name = token.group(1)
        out += re.escape(expression[last : token.start()])
        # a token this filter type does not use (`<file>` in a `dir` filter) is
        # taken as plain text, as GitApp leaves it
        if name not in whole:
            out += re.escape(token.group())
        else:
            out += f"(?P={name})" if name in seen else f"(?P<{name}>{whole[name]})"
            seen.add(name)
        last = token.end()
    return re.compile(out + re.escape(expression[last:]))


def _gitapp_members(
    spec: _Spec, names: List[str], state: Callable[[str], str]
) -> Tuple[List[str], List[Tuple[str, str]]]:
    """`(source paths, (translation path, captured language))` of a `dir` or `dynamic` filter.

    GitApp finds the source files first, then puts each language into the
    expression to get a translation path. With no project languages here, the
    language is captured and the path built from each source is matched against
    the file list.
    """
    info = spec.gitapp
    assert info is not None
    if info["type"] == "dir":
        folder, extension = info["source_dir"], info["extension"]
        extensions = {extension}
        if info["format"] == "PO" and extension == "po":
            extensions.add("pot")
        sources = [
            name
            for name in _with_prefix(names, folder)
            if name.rsplit(".", 1)[-1] in extensions
            and "." in name
            and state(name) == "member"
        ]
        source_set = set(sources)
        wanted = set()
        for name in sources:
            rest = name[len(folder) :]
            if info["format"] == "PO" and extension in ("po", "pot"):
                rest = rest.rsplit(".", 1)[0] + ".po"
            wanted.add(rest)
        regex = _expression_regex(info["expression"], {"lang": "[^/]+"})
        translations = []
        prefix = info["expression"].split(_LANG, 1)[0]
        for name in _with_prefix(names, prefix):
            found = regex.match(name)
            if found is None or state(name) != "member" or name in source_set:
                continue
            if name[found.end() :] in wanted and "lang" in found.groupdict():
                translations.append((name, found.group("lang")))
        return sources, translations
    expression = info["source_expression"]
    folder_part, _, file_part = expression.rpartition("/")
    extension = file_part.rsplit(".", 1)[-1]
    source_regex = _expression_regex(
        (folder_part + "/" if folder_part else "") + file_part,
        {"dir": ".+", "file": "[^/]+"},
    )
    pairs: Set[Tuple[Optional[str], Optional[str]]] = set()
    sources = []
    for name in names:
        if "." not in name or name.rsplit(".", 1)[-1] != extension:
            continue
        found = source_regex.fullmatch(name)
        if found is None or state(name) != "member":
            continue
        sources.append(name)
        values = found.groupdict()
        pairs.add((values.get("dir"), values.get("file")))
    source_set = set(sources)
    expression = info["expression"]
    regex = _expression_regex(
        expression, {"lang": "[^/]+", "dir": ".+", "file": "[^/]+"}
    )
    translations = []
    prefix = expression.split("<", 1)[0]
    for name in _with_prefix(names, prefix):
        found = regex.fullmatch(name)
        if found is None or state(name) != "member" or name in source_set:
            continue
        values = found.groupdict()
        if (values.get("dir"), values.get("file")) in pairs and "lang" in values:
            translations.append((name, values["lang"]))
    return sources, translations


def _contains(names: List[str], path: str) -> bool:
    index = bisect.bisect_left(names, path)
    return index < len(names) and names[index] == path


_SAME_FORMATS = (
    {YML, YAML_GENERIC},
    {STRINGS, "STRINGSDICT"},
    {PROPERTIES, "UNICODEPROPERTIES"},
)


def _agrees(declared: str, detected: Optional[str]) -> bool:
    if detected is None:
        return False
    first, second = declared.upper(), detected.upper()
    return first == second or {first, second} in _SAME_FORMATS


def _app_id_of(apps: List[Dict[str, Any]], path: str) -> str:
    """The id of the innermost app holding `path`, else the first app."""
    for app_id, owned in assess_stacks.assign_files(apps, [path]).items():
        if owned:
            return str(app_id)
    return str(apps[0]["id"])


def _root_or_first(apps: List[Dict[str, Any]]) -> str:
    for app in apps:
        if app["path"] == ".":
            return str(app["id"])
    return str(apps[0]["id"])


def _owner(apps: List[Dict[str, Any]], spec: _Spec, members: List[str]) -> str:
    """The app a declared group attaches to."""
    if spec.source is not None:
        return _app_id_of(apps, spec.source)
    if members:
        return _app_id_of(apps, members[0])
    if spec.entry["kind"] == "file-based":
        return _app_id_of(apps, spec.entry["file"])
    return _root_or_first(apps)


@dataclass
class _Built:
    owner: str
    group: Dict[str, Any]
    members: List[Tuple[str, Optional[str], str]]
    unmatched: List[str]


def _build_group(
    repo: Union[str, "os.PathLike[str]"],
    apps: List[Dict[str, Any]],
    spec: _Spec,
    names: List[str],
    state: Callable[[str], str],
    claimed: Set[str],
) -> _Built:
    source_code = (
        name_language(spec.source_lang) if isinstance(spec.source_lang, str) else None
    )
    members: Dict[str, Tuple[Optional[str], str]] = {}
    unmatched: List[str] = []
    missing: List[str] = []
    refused: List[str] = []

    def captured(path: str) -> Optional[str]:
        found = spec.regex.fullmatch(path) if spec.regex is not None else None
        return _lookup(found.group("lang"), spec.lang_map) if found else None

    source_member: Optional[str] = None
    if spec.source_refused and spec.source_text is not None:
        refused.append(spec.source_text)
    elif spec.source is not None:
        found = state(spec.source)
        if found == "missing":
            missing.append(spec.source)
        elif found == "member" and spec.source not in claimed:
            source_member = spec.source
            language = (
                captured(spec.source)
                or (
                    name_language(spec.source_lang)
                    if isinstance(spec.source_lang, str)
                    else None
                )
                or language_of(spec.source)
            )
            members[spec.source] = (language, _ROLE_SOURCE)
    for local, path, text in spec.overrides:
        if path is None:
            refused.append(text)
            continue
        found = state(path)
        if found == "missing":
            missing.append(path)
        elif found == "member" and path not in claimed and path not in members:
            language = _lookup(local, spec.lang_map)
            if language is None:
                claimed.add(path)
                unmatched.append(path)
            else:
                members[path] = (language, _ROLE_TRANSLATION)
    if spec.gitapp is not None:
        sources, found_translations = _gitapp_members(spec, names, state)
        for path in sources:
            if path not in claimed and path not in members:
                members[path] = (source_code, _ROLE_SOURCE)
        if source_member is None and sources:
            source_member = sources[0]
        for path, code in found_translations:
            if path in claimed or path in members:
                continue
            language = _lookup(code, spec.lang_map)
            if language is None:
                claimed.add(path)
                unmatched.append(path)
            else:
                members[path] = (language, _ROLE_TRANSLATION)
    claimed.update(members)

    for path in _candidates(names, spec):
        if path in claimed or state(path) != "member":
            continue
        if spec.single is not None and path == spec.single:
            language = language_of(path)
        elif spec.regex is not None and spec.regex.fullmatch(path):
            claimed.add(path)
            language = captured(path)
            if language is None:
                unmatched.append(path)
                continue
        else:
            continue
        claimed.add(path)
        if path.endswith(".pot"):
            role = _ROLE_SOURCE
        else:
            role = _ROLE_TRANSLATION if language is not None else _ROLE_UNKNOWN
        members[path] = (language, role)

    paths = sorted(members)
    detected: Dict[str, Optional[str]] = {}

    def detect(path: str) -> Optional[str]:
        if path not in detected:
            detected[path] = detect_format(repo, path, declared=True)
        return detected[path]

    reference = (
        source_member if source_member is not None else (paths[0] if paths else None)
    )
    declared_type = spec.declared_type
    found_format = detect(reference) if reference is not None else None
    if declared_type is not None:
        fmt: Optional[str] = declared_type
        unparsed = not _agrees(declared_type, found_format)
    else:
        fmt = found_format
        unparsed = False
    group: Dict[str, Any] = {
        "pattern": spec.pattern,
        "format": fmt,
        "declared_by": spec.declared_by,
        "lang_map": dict(spec.lang_map),
        "source_language": _placeholder(),
        "source_files": [p for p in paths if members[p][1] == _ROLE_SOURCE],
        "targets": sorted(
            {
                language
                for language, role in members.values()
                if role == _ROLE_TRANSLATION
                and language is not None
                and language != source_code
            }
        ),
        "duplicate_languages": [],
        "missing": missing + refused,
        "strings": None,
        "words": None,
        "unparsed": unparsed,
    }
    rows = [(path, members[path][0], members[path][1]) for path in paths]
    return _Built(_owner(apps, spec, paths), group, rows, sorted(unmatched))


def _placeholder() -> Dict[str, Any]:
    return {"code": None, "status": "unknown", "evidence": [], "candidates": []}


def build_groups(
    repo: Union[str, "os.PathLike[str]"],
    apps: Iterable[Dict[str, Any]],
    files: Iterable[str],
    declared: Dict[str, Any],
    skipped: Iterable[Dict[str, Any]],
    generated: Iterable[Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """The locale groups and files the declared configs give, per app.

    `apps` are the assessment's apps (`id`, `path`), `files` every in-scope repo
    path, `declared` what `assess_setups.declared_sources` returns, and `skipped`
    and `generated` the lists `assess_files.list_files` returns (a folder entry
    matches everything under it). Returns `{app id: {"locale_groups",
    "locale_files", "unmatched_locale_files", "flags", "source_language"}}`, with
    an entry for every app and `{}` when there are none.

    A group belongs to the first declaration that matches a file (`.tx/config`
    files before GitApp ones, then by file; section and filter order is kept).
    Matching follows the Transifex CLI: `<lang>` stays inside one path segment, a
    repeated `<lang>` must agree, a filter without it names one file. A capture
    that is exactly a Transifex code (or a `lang_map` value) is the language; any
    other capture, or an override key that is neither, puts the file in
    `unmatched_locale_files` and raises `needs-lang-map`, as the CLI skips such a
    file on push and pull. The source language is never a target. Only declared groups are
    built here: roles are provisional (a `.pot` or a declared source file is a
    source), the source language is a placeholder and `strings` and `words` are
    None.
    """
    app_list = list(apps)
    if not app_list:
        return {}
    names = sorted(set(files))
    present = set(names)
    left_out = _excluded_by(list(skipped) + list(generated))

    states: Dict[str, str] = {}

    def state(path: str) -> str:
        """`excluded`, `member` or `missing`; worked out once per path."""
        found = states.get(path)
        if found is None:
            if assess_files.is_env_file(path) or left_out(path):
                found = "excluded"
            else:
                found = "member" if path in present else "missing"
            states[path] = found
        return found

    result: Dict[str, Dict[str, Any]] = {
        str(app["id"]): {
            "locale_groups": [],
            "locale_files": [],
            "unmatched_locale_files": [],
            "flags": [],
            "source_language": _placeholder(),
        }
        for app in app_list
    }
    entries = sorted(
        declared.get("configs", []),
        key=lambda item: (item["kind"] != "file-based", item["file"]),
    )
    claimed: Set[str] = set()
    for entry in entries:
        built = _build_group(repo, app_list, _spec(entry), names, state, claimed)
        target = result[built.owner]
        index = len(target["locale_groups"])
        target["locale_groups"].append(built.group)
        for path, language, role in built.members:
            target["locale_files"].append(
                {
                    "path": path,
                    "format": built.group["format"],
                    "language": language,
                    "role": role,
                    "group": index,
                    "strings": None,
                    "words": None,
                }
            )
        for path in built.unmatched:
            target["unmatched_locale_files"].append(
                {"path": path, "format": built.group["format"], "language": None}
            )
            if "needs-lang-map" not in target["flags"]:
                target["flags"].append("needs-lang-map")
    for value in result.values():
        value["locale_files"].sort(key=lambda item: item["path"])
        value["unmatched_locale_files"].sort(key=lambda item: item["path"])
    return result
