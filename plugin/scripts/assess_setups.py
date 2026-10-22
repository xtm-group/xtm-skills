"""The setups a repo already has: `.tx/config`, GitApp and Native.

`find_setups` reads, from the in-scope files of a repo, every `.tx/config`, every
GitApp config (found by content, under any name) and every Native SDK in use, and
lists the project each names. Each setup has a `location` (`root`, `app`, `docs`,
`example` or `test`) for the skill to rank or ask about; none is hidden. It also
lists the configs of other localization platforms. It reads
files as text, through `textfile`, and changes nothing.

The GitApp content check lives here and nowhere else: `is_gitapp_config` for a
parsed YAML root and `is_gitapp_text` for a text the YAML reader cannot read.
Locale detection asks the same two functions.

Standard library only; no network access; no subprocess.
"""

from __future__ import annotations

import configparser
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple, Union

import assess_files
import assess_stacks
import textfile
import yaml_reader
from yaml_reader import Entry, Map, Scalar, Seq

# Packages that make a JavaScript app a Native app: these names exactly, and any
# name that starts with `@transifex/vue`.
NATIVE_JS_PACKAGES = (
    "@transifex/native",
    "@transifex/react",
    "@transifex/angular",
    "@transifex/dom",
    "@transifex/cli",
)
NATIVE_JS_PREFIX = "@transifex/vue"
NATIVE_DJANGO_PACKAGE = "transifex-python"
NATIVE_DJANGO_APP = "transifex.native.django"
NATIVE_ANDROID_LIBRARY = "com.transifex.txnative"
NATIVE_IOS_LIBRARIES = ("transifex-swift", "TransifexNative")
GRADLE_FILES = ("build.gradle", "build.gradle.kts")
# The version catalog of a Gradle build, in the `gradle/` folder of its root.
VERSION_CATALOG = "gradle/libs.versions.toml"
IOS_FILES = ("Package.swift", "Package.resolved", "Podfile", "Podfile.lock")
TOKEN_FILES = ("transifex-token.js", "transifex-token.ts")
OTHER_PLATFORMS = {
    "crowdin.yml": "crowdin",
    "crowdin.yaml": "crowdin",
    ".phrase.yml": "phrase",
}
# Folders whose configs are examples (location `example`), besides the test folders
# of `assess_files` (location `test`); `declared_sources` reads neither.
EXAMPLE_FOLDERS = ("examples", "example", "samples", "sample")
LOCATIONS_NOT_DECLARING = ("example", "test")

_GITAPP_FILTERS = re.compile(r"^[ \t]*(filters):[ \t\r]*$", re.MULTILINE)
_NEW_STYLE = re.compile(r"o:([^:]+):p:([^:]+):r:([^:]+)")
_LEGACY = re.compile(r"([^.:]+)\.([^:]+)")
_SECTION_LINE = re.compile(r"\[(.+)\]")
_TOKEN_LITERAL = re.compile(r"TRANSIFEX_TOKEN\s*(?::\s*\w+\s*)?=\s*([\"'`])(.?)")
_COMMENT_PREFIXES = ("#", "//")
_INLINE_COMMENT = re.compile(r"[#;]")


# -- the GitApp content check -------------------------------------------------


def _list_entry(node: Map) -> Optional[Entry]:
    """The `filters` entry at one level of `node`, when its list is complete.

    The first `filters` list at the level decides for that level.
    """
    for entry in node.entries:
        if entry.key == "filters" and isinstance(entry.value, Seq):
            items = entry.value.items
            complete = bool(items) and all(
                isinstance(item, Map)
                and {"filter_type", "translation_files_expression"}
                <= {field.key for field in item.entries}
                for item in items
            )
            return entry if complete else None
    return None


def _filters_entry(node: Any) -> Optional[Entry]:
    """The `filters` entry of a GitApp config, or None.

    The list may sit under the optional `git:` key or at the root; every filter
    has a `filter_type` and a `translation_files_expression`. A complete list
    under `git:` is the one used, wherever the keys sit; otherwise a complete root
    list is. An incomplete list never hides a complete one at the other place.
    """
    if not isinstance(node, Map):
        return None
    inner = _git_filters_entry(node)
    if inner is not None:
        return inner
    return _list_entry(node)


def is_gitapp_config(node: Any) -> bool:
    """Whether a parsed YAML root is a GitApp config: a `filters` list of filters.

    The list may sit at the root or under the optional `git:` key; every filter has
    a `filter_type` and a `translation_files_expression`.
    """
    try:
        return _filters_entry(node) is not None
    except RecursionError:
        return False


def is_gitapp_text(text: str) -> bool:
    """Whether the lines of a YAML text the reader cannot read look like a GitApp config.

    It needs a `filters:` line of its own and the name `translation_files_expression`
    somewhere in the text.
    """
    return bool(_GITAPP_FILTERS.search(text)) and (
        "translation_files_expression" in text
    )


# -- reading ------------------------------------------------------------------


def _read_checked(
    repo: Union[str, "os.PathLike[str]"], rel: str, lenient: bool = False
) -> Tuple[Optional[str], Optional[str]]:
    """The text of the repo file `rel` and why it could not be read.

    Returns `(text, None)` or `(None, error)`, where `error` is `too-large` (past
    `assess_files.MAX_FILE_BYTES`), `undecodable` (not text), `unreadable` (an OS
    error such as a refused permission), or `unsafe-path` (a path the guard
    refuses, a link out of the repo, a file whose name starts with `.env`).
    `lenient` reads text that is not UTF-8 as Latin-1, as the CLI reads bytes.
    """
    try:
        path = textfile.guard_path(repo, rel, written=False)
        if os.path.getsize(path) > assess_files.MAX_FILE_BYTES:
            return None, "too-large"
        try:
            text, _encoding = textfile.read_text(path)
        except textfile.TextDecodeError:
            if not lenient:
                raise
            text = path.read_bytes().decode("latin-1")
    except textfile.TextDecodeError:
        return None, "undecodable"
    except (textfile.PathRefused, RuntimeError):
        return None, "unsafe-path"
    except OSError:
        return None, "unreadable"
    except ValueError:
        return None, "undecodable"
    return text, None


def _read(repo: Union[str, "os.PathLike[str]"], rel: str) -> Optional[str]:
    """The text of the repo file `rel`, or None when it cannot be read."""
    return _read_checked(repo, rel)[0]


def _base(rel: str) -> str:
    return rel.rsplit("/", 1)[-1]


def _location(rel: str) -> str:
    """Where a setup file sits: `test`, `example`, `docs`, `app` (in a subfolder) or `root`."""
    folders = rel.split("/")[:-1]
    lowered = [name.lower() for name in folders]
    if any(name in assess_files.TEST_FOLDERS for name in folders):
        return "test"
    if any(name in EXAMPLE_FOLDERS for name in lowered):
        return "example"
    if any(name in ("docs", "doc", "documentation") for name in lowered):
        return "docs"
    folders = [name for name in folders if not name.startswith(".")]
    return "app" if folders else "root"


def _is_tx_config(rel: str) -> bool:
    """Whether `rel` is a `.tx/config`."""
    return rel == ".tx/config" or rel.endswith("/.tx/config")


def _has_signal(text: str, needles: Iterable[str]) -> bool:
    """Whether a line that is not a comment holds one of the `needles`."""
    names = tuple(needles)
    for line in text.splitlines():
        if line.lstrip().startswith(_COMMENT_PREFIXES):
            continue
        if any(name in line for name in names):
            return True
    return False


def _setup(
    kind: str,
    app: Optional[str],
    file: str,
    *,
    line: Optional[int] = None,
    projects: Optional[List[Dict[str, Optional[str]]]] = None,
    supported: bool = True,
    reason: Optional[str] = None,
    settings: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return {
        "kind": kind,
        "app": app,
        "file": file,
        "location": _location(file),
        "line": line,
        "projects": projects or [],
        "supported": supported,
        "reason": reason,
        "settings": settings or {},
    }


# -- .tx/config ---------------------------------------------------------------


def _tx_parser() -> configparser.RawConfigParser:
    """The one `.tx/config` parser.

    Option names keep their case (`trans.pt_BR` stays as written, as the CLI
    reads it) and both `=` and `:` separate a name from its value.
    """
    parser = configparser.RawConfigParser(
        delimiters=("=", ":"), allow_no_value=False, strict=False
    )
    parser.optionxform = str  # type: ignore[assignment, method-assign]
    return parser


def _clean_value(value: Optional[str]) -> Optional[str]:
    """A `.tx/config` value as the Transifex CLI's INI reader reads it.

    An inline comment starts at the first `#` or `;`, with or without a space
    before it; the rest is trimmed and loses one pair of matching `"` or `'`
    quotes, when that quote appears nowhere else. That reader also takes values in
    backticks or triple quotes as written and joins lines that end in a backslash;
    those are not mirrored here.
    """
    if value is None:
        return None
    value = _INLINE_COMMENT.split(value, 1)[0].strip()
    if (
        len(value) >= 2
        and value[0] in "\"'"
        and value[-1] == value[0]
        and value.count(value[0]) == 2
    ):
        value = value[1:-1]
    return value


def _parse_tx_config(text: str) -> Optional[configparser.RawConfigParser]:
    """The parsed `.tx/config` text, or None when `configparser` cannot read it.

    Every value is cleaned by `_clean_value`.
    """
    parser = _tx_parser()
    # The CLI's INI reader takes a key above the first section, trims each line
    # and has no continuation lines: an indented line is a line of its own.
    flat = "[__top__]\n" + "\n".join(line.lstrip() for line in text.split("\n"))
    try:
        parser.read_string(flat)
    except (configparser.Error, AttributeError):
        # Python 3.9 to 3.12 raise AttributeError for a key alone on a line
        # followed by an indented `= value`; 3.13 raises a configparser.Error
        return None
    for key, value in parser.defaults().items():
        parser.set(parser.default_section, key, _clean_value(value))
    for name in parser.sections():
        for key, value in parser.items(name):
            parser.set(name, key, _clean_value(value))
    return parser


def _resource(name: str) -> Optional[Tuple[Optional[str], str]]:
    """The `(organization, project)` a section name stands for, or None."""
    new = _NEW_STYLE.fullmatch(name)
    if new:
        return new.group(1), new.group(2)
    legacy = _LEGACY.fullmatch(name)
    if legacy:
        return None, legacy.group(1)
    return None


def _lang_map(value: Optional[str]) -> Optional[Dict[str, str]]:
    """The `remote: local` pairs of a `lang_map` value, or None when one is malformed.

    The value is split on `,` and each entry on `:`; an entry is well formed only
    when it has exactly two parts, both non-empty once trimmed. A trailing comma,
    an entry with no colon or with more than one, and an empty side are malformed.
    This is the rule of the Transifex CLI. A code repeated in the value keeps its
    last pair. A missing or blank value is an empty map.
    """
    if value is None or not value.strip():
        return {}
    pairs: Dict[str, str] = {}
    for entry in value.split(","):
        parts = [part.strip() for part in entry.split(":")]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            return None
        remote, local = parts
        pairs[remote] = local
    return pairs


def _tx_projects(
    text: str,
) -> Tuple[List[Dict[str, Optional[str]]], Optional[int], Optional[str]]:
    """The projects a `.tx/config` text names, the line of its first resource and
    the error.

    Sections are `[o:<org>:p:<project>:r:<resource>]` or the legacy
    `[<project>.<resource>]` (no organization). A text `configparser` cannot read
    names no project and gives `parse-error`; so does a key with no name or no
    `=`, a missing `[main] host` and an `o:` section that is not
    `o:<org>:p:<project>:r:<resource>` (the CLI refuses them). A repeated section is
    tolerated. A malformed
    `lang_map` entry gives `parse-error` too, but the projects are still named.
    """
    parser = _parse_tx_config(text)
    if parser is None:
        return [], None, "parse-error"
    resources: Dict[str, Tuple[Optional[str], str]] = {}
    for name in parser.sections():
        resource = _resource(name)
        if resource is not None:
            resources[name] = resource
    projects: List[Dict[str, Optional[str]]] = []
    seen: Set[Tuple[Optional[str], str]] = set()
    for organization, project in resources.values():
        if (organization, project) not in seen:
            seen.add((organization, project))
            projects.append({"organization": organization, "project": project})
    line: Optional[int] = None
    for number, raw in enumerate(text.splitlines(), start=1):
        header = _SECTION_LINE.match(raw.strip())
        if header and header.group(1) in resources:
            line = number
            break
    error: Optional[str] = None
    if not parser.get("main", "host", fallback="").strip() or any(
        name.startswith("o:") and name not in resources for name in parser.sections()
    ):
        # the CLI refuses a config with no `[main] host` or an `o:` section
        # that is not `o:<org>:p:<project>:r:<resource>`
        error = "parse-error"
    for name in parser.sections():
        if name == "main" or name in resources:
            if _lang_map(parser.get(name, "lang_map", fallback=None)) is None:
                error = "parse-error"
    return projects, line, error


def _read_tx_config(
    repo: Union[str, "os.PathLike[str]"], rel: str
) -> Tuple[List[Dict[str, Optional[str]]], Optional[int], Optional[str]]:
    """The projects, first resource line and error of the `.tx/config` file `rel`."""
    text, error = _read_checked(repo, rel, lenient=True)
    if text is None:
        return [], None, error
    return _tx_projects(text)


def _tx_config_setups(
    repo: Union[str, "os.PathLike[str]"],
    paths: List[str],
    owner: Dict[str, str],
) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    for rel in paths:
        if not _is_tx_config(rel):
            continue
        projects, line, error = _read_tx_config(repo, rel)
        settings = {"config_error": error} if error is not None else None
        found.append(
            _setup(
                "file-based",
                owner.get(rel),
                rel,
                line=line,
                projects=projects,
                settings=settings,
            )
        )
    return found


# -- GitApp -------------------------------------------------------------------


def _branch_name(node: Any) -> Optional[str]:
    """The `settings.pr_branch_name` text of a map, or None."""
    if not isinstance(node, Map):
        return None
    for entry in node.entries:
        if entry.key != "settings" or not isinstance(entry.value, Map):
            continue
        for field in entry.value.entries:
            if (
                field.key == "pr_branch_name"
                and isinstance(field.value, Scalar)
                and field.value.text
            ):
                return field.value.text
    return None


def _settings_node(root: Map) -> Any:
    """The map the settings are read from: the value of the `git:` key when the
    config has one (it replaces the whole config), the root otherwise."""
    for entry in root.entries:
        if entry.key == "git":
            return entry.value
    return root


def _git_filters_entry(root: Map) -> Optional[Entry]:
    """The complete `filters` entry under the `git:` key of `root`, or None.

    GitApp reads the list under `git:` when it holds complete filters, so the
    setup's line is that entry's line even when root filters come first.
    """
    for entry in root.entries:
        if entry.key == "git":
            inner = _filters_entry(entry.value)
            if inner is not None:
                return inner
    return None


def _gitapp_parse(
    text: str,
) -> Optional[Tuple[Optional[Map], Optional[Entry], int]]:
    """The one GitApp reader: `(root, filters entry, its line)` for a GitApp text.

    Returns None when the text is not a GitApp config. When the YAML reader cannot
    read it but its lines match, the root and the entry are None and the line
    comes from the lines.
    """
    try:
        result = yaml_reader.read(text)
    except RecursionError:
        return None
    if isinstance(result, (yaml_reader.YamlError, yaml_reader.Unsupported)):
        # the reader cannot read it: the lines decide, and no setting is read
        found = _GITAPP_FILTERS.search(text)
        if not is_gitapp_text(text) or found is None:
            return None
        return None, None, text.count("\n", 0, found.start(1)) + 1
    root = result.root
    try:
        entry = _filters_entry(root)
    except RecursionError:
        return None
    if entry is None or not isinstance(root, Map):
        return None
    return root, entry, entry.key_line


def _gitapp_setup(text: str, rel: str, app: Optional[str]) -> Optional[Dict[str, Any]]:
    """The GitApp setup a YAML text is, or None when it is not a GitApp config."""
    parsed = _gitapp_parse(text)
    if parsed is None:
        return None
    root, _entry, line = parsed
    if root is None:
        return _setup("gitapp", app, rel, line=line)
    name = _branch_name(_settings_node(root))
    settings = {"pr_branch_name": name} if name is not None else {}
    return _setup("gitapp", app, rel, line=line, settings=settings)


def _gitapp_setups(
    repo: Union[str, "os.PathLike[str]"],
    paths: List[str],
    owner: Dict[str, str],
) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    for rel in paths:
        if os.path.splitext(rel)[1].lower() not in (".yml", ".yaml"):
            continue
        text = _read(repo, rel)
        if text is None:
            continue
        setup = _gitapp_setup(text, rel, owner.get(rel))
        if setup is not None:
            found.append(setup)
    return found


# -- declared sources ---------------------------------------------------------


def _scalar_text(node: Any) -> Optional[str]:
    return node.text if isinstance(node, Scalar) else None


def _section_values(
    file: str,
    parser: configparser.RawConfigParser,
    text: str,
) -> List[Dict[str, Any]]:
    """The declared values of every resource section of a parsed `.tx/config`."""
    base = file[: -len(".tx/config")].rstrip("/")
    main = _lang_map(parser.get("main", "lang_map", fallback=None))
    lines: Dict[str, int] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        header = _SECTION_LINE.match(raw.strip())
        if header:
            lines.setdefault(header.group(1), number)
    found: List[Dict[str, Any]] = []
    for name in parser.sections():
        resource = _resource(name)
        if resource is None:
            continue
        options = dict(parser.items(name))
        own = _lang_map(options.get("lang_map"))
        bad = own is None or main is None
        lang_map: Dict[str, str] = {}
        if own is not None and main is not None:
            lang_map = {**main, **own}
        overrides = {
            key[len("trans.") :]: value
            for key, value in options.items()
            if key.startswith("trans.") and len(key) > len("trans.") and value
        }
        found.append(
            {
                "kind": "file-based",
                "file": file,
                "base": base,
                "section": name,
                "line": lines.get(name),
                "project": {"organization": resource[0], "project": resource[1]},
                "file_filter": options.get("file_filter"),
                "source_file": options.get("source_file"),
                "type": options.get("type"),
                "source_lang": options.get("source_lang"),
                "lang_map": lang_map,
                "overrides": overrides,
                "config_error": "parse-error" if bad else None,
            }
        )
    return found


def _language_mapping(node: Any) -> Dict[str, str]:
    """`settings.language_mapping` of a GitApp config: Transifex code to git code."""
    if not isinstance(node, Map):
        return {}
    for entry in node.entries:
        if entry.key != "settings" or not isinstance(entry.value, Map):
            continue
        for field in entry.value.entries:
            if field.key == "language_mapping" and isinstance(field.value, Map):
                return {
                    item.key: item.value.text
                    for item in field.value.entries
                    if isinstance(item.value, Scalar)
                }
    return {}


_GITAPP_FIELDS = (
    "filter_type",
    "file_format",
    "source_language",
    "source_file",
    "translation_files_expression",
    "source_file_dir",
    "source_file_extension",
    "source_files_expression",
)


def _declared_entry(root: Map, entry: Entry) -> Optional[Entry]:
    """The `filters` entry whose filters a GitApp config declares.

    `git:` replaces the whole config: when the key exists, only the filters under
    it count and filters beside it are never used, whatever `git:` holds. The
    entry the setup check found (`entry`) is used when there is no `git:` key.
    """
    for item in root.entries:
        if item.key == "git":
            return _filters_entry(item.value)
    return entry


def _filter_values(file: str, root: Map, entry: Entry) -> List[Dict[str, Any]]:
    """The declared values of every filter of a GitApp config."""
    lang_map = _language_mapping(_settings_node(root))
    found: List[Dict[str, Any]] = []
    items = entry.value.items if isinstance(entry.value, Seq) else []
    for index, item in enumerate(items):
        if not isinstance(item, Map):
            continue
        fields = {field.key: field.value for field in item.entries}
        values = {name: _scalar_text(fields.get(name)) for name in _GITAPP_FIELDS}
        found.append(
            {
                "kind": "gitapp",
                "file": file,
                "index": index,
                **values,
                "lang_map": dict(lang_map),
            }
        )
    return found


def declared_sources(
    repo: Union[str, "os.PathLike[str]"], setups: Iterable[Dict[str, Any]]
) -> Dict[str, Any]:
    """What the `.tx/config` and GitApp setups declare, as raw text.

    `setups` is the list `find_setups` returns; only the files it names are read,
    and the repo is not scanned. Returns `{"configs": [...]}` in setup order.

    A `.tx/config` section gives `{"kind": "file-based", "file", "base" (the folder
    holding `.tx/`, empty at the root), "section", "line", "project":
    {"organization", "project"}, "file_filter", "source_file", "type",
    "source_lang", "lang_map" (remote code to local code, `[main]` under the
    section's own), "overrides" ({local code: path} from `trans.<code>`),
    "config_error"}`. A missing option is None. A malformed `lang_map` entry gives
    an empty `lang_map` and `config_error` `parse-error` for the sections it
    reaches; the other sections are unaffected.

    A GitApp filter gives `{"kind": "gitapp", "file", "index" (position in the
    list), "filter_type", "file_format", "source_language", "source_file",
    "translation_files_expression", "source_file_dir", "source_file_extension",
    "source_files_expression",
    "lang_map" (`settings.language_mapping`: Transifex code to git code)}`. When the
    config has a `git:` key only the filters under it are declared, none when it
    holds no complete list; filters beside it are not used.

    Values are never resolved to a language list. A `.tx/config` that cannot be
    read or parsed, a GitApp config the YAML reader cannot read and a config with
    location `example` or `test` declare nothing; other kinds of setup are skipped.
    """
    configs: List[Dict[str, Any]] = []
    for setup in setups:
        file = setup["file"]
        if _location(file) in LOCATIONS_NOT_DECLARING:
            continue
        if setup["kind"] == "file-based":
            if not _is_tx_config(file):
                continue
            text, _error = _read_checked(repo, file, lenient=True)
            parser = _parse_tx_config(text) if text is not None else None
            if text is None or parser is None:
                continue
            configs.extend(_section_values(file, parser, text))
        elif setup["kind"] == "gitapp":
            text = _read(repo, file)
            parsed = _gitapp_parse(text) if text is not None else None
            if parsed is None or parsed[0] is None or parsed[1] is None:
                continue
            declared = _declared_entry(parsed[0], parsed[1])
            if declared is not None:
                configs.extend(_filter_values(file, parsed[0], declared))
    return {"configs": configs}


# -- Native -------------------------------------------------------------------


def _is_native_js(name: str) -> bool:
    return name in NATIVE_JS_PACKAGES or name.startswith(NATIVE_JS_PREFIX)


def _public_token(repo: Union[str, "os.PathLike[str]"], files: List[str]) -> str:
    """`present`, `absent` or `unknown` for the public token of a JavaScript app.

    Only a tracked token file is read, and only to tell an empty literal from a
    non-empty one: the value is never kept. Without such a file the token is in
    an env file, which is never opened, or somewhere this does not search.
    """
    states: Set[str] = set()
    for rel in files:
        if _base(rel) not in TOKEN_FILES:
            continue
        text = _read(repo, rel)
        literal = _TOKEN_LITERAL.search(text) if text is not None else None
        if literal is None or literal.group(2) == "":
            continue
        states.add("absent" if literal.group(2) == literal.group(1) else "present")
    if "present" in states:
        return "present"
    return "absent" if states else "unknown"


def _first_with_signal(
    repo: Union[str, "os.PathLike[str]"],
    candidates: Iterable[str],
    needles: Iterable[str],
) -> Optional[str]:
    names = tuple(needles)
    for rel in candidates:
        text = _read(repo, rel)
        if text is not None and _has_signal(text, names):
            return rel
    return None


def _is_settings_file(rel: str) -> bool:
    parts = rel.split("/")
    return parts[-1].endswith(".py") and (
        parts[-1].startswith("settings") or "settings" in parts[:-1]
    )


def _catalogs(
    paths: List[str], apps: List[Dict[str, Any]], owner: Dict[str, str]
) -> Dict[str, List[str]]:
    """The Gradle version catalogs each app reads: `{app id: catalog paths}`.

    A catalog serves the Gradle build of the folder that holds its `gradle/`
    folder, so it goes to every Android app in that folder; with none there, to the
    app that holds the catalog file, as a `build.gradle` would.
    """
    found: Dict[str, List[str]] = {}
    for rel in paths:
        if rel != VERSION_CATALOG and not rel.endswith("/" + VERSION_CATALOG):
            continue
        build = rel[: -len(VERSION_CATALOG)].rstrip("/")
        readers = [
            app["id"]
            for app in apps
            if "android" in app.get("stacks", [])
            and (
                not build or app["path"] == build or app["path"].startswith(build + "/")
            )
        ]
        if not readers and rel in owner:
            readers = [owner[rel]]
        for app_id in readers:
            found.setdefault(app_id, []).append(rel)
    return found


def _native_setups(
    repo: Union[str, "os.PathLike[str]"],
    app: Dict[str, Any],
    files: List[str],
    dependencies: Dict[str, str],
    catalogs: List[str],
) -> List[Dict[str, Any]]:
    app_id = app["id"]
    found: List[Dict[str, Any]] = []
    fit = app.get("native") or {}

    js_names = sorted(name for name in dependencies if _is_native_js(name))
    if js_names:
        found.append(
            _setup(
                "native",
                app_id,
                dependencies[js_names[0]],
                supported=bool(fit.get("fits")),
                reason=None if fit.get("fits") else fit.get("reason"),
                settings={
                    "sdk": "javascript",
                    "public_token": _public_token(repo, files),
                },
            )
        )

    django_file: Optional[str] = dependencies.get(NATIVE_DJANGO_PACKAGE)
    if django_file is None:
        settings = [rel for rel in files if _is_settings_file(rel)]
        django_file = _first_with_signal(
            repo, settings[: assess_stacks.MAX_SETTINGS_FILES], (NATIVE_DJANGO_APP,)
        )
    if django_file is not None:
        with_django = "django" in app.get("stacks", [])
        found.append(
            _setup(
                "native",
                app_id,
                django_file,
                supported=with_django,
                reason=None if with_django else "python-without-django",
                settings={"sdk": "django"},
            )
        )

    gradle = [rel for rel in files if _base(rel) in GRADLE_FILES] + catalogs
    android = _first_with_signal(repo, gradle, (NATIVE_ANDROID_LIBRARY,))
    if android is not None:
        found.append(
            _setup("native", app_id, android, supported=False, reason="android")
        )

    apple = [rel for rel in files if _base(rel) in IOS_FILES]
    ios = _first_with_signal(repo, apple, NATIVE_IOS_LIBRARIES)
    if ios is not None:
        found.append(_setup("native", app_id, ios, supported=False, reason="ios"))
    return found


# -- the whole repo -----------------------------------------------------------


def find_setups(
    repo: Union[str, "os.PathLike[str]"],
    files: Iterable[str],
    apps: Iterable[Dict[str, Any]],
    dependencies: Dict[str, Dict[str, str]],
) -> Dict[str, Any]:
    """The setups a repo already has, and the configs of other platforms.

    `files` are the repo-relative in-scope paths with `/` separators. `apps` are
    the assessment's apps, each with `id`, `path`, `stacks` and the `native` entry
    of `assess_fit.native_for_app`; `dependencies` maps an app id to `{package:
    manifest path}` (`assess_stacks.detect`'s `dependencies`).

    Returns `{"setups", "other_platforms", "flags", "pr_branch_names"}`.
    A setup is `{"kind", "app", "file", "line", "projects", "supported",
    "reason", "settings"}`: `kind` is `file-based`, `gitapp` or `native`, `app` the
    id of the app that holds `file` (None outside every app), and `projects` the
    `{"organization", "project"}` pairs a `.tx/config` names (empty for the
    others). A Native setup sets `supported` and `reason` from the app's Native
    fit, and adds `settings.sdk` (`javascript` or `django`, the names of the fit
    check; Android and iOS setups have none). A JavaScript one adds
    `settings.public_token` (`present`, `absent` or `unknown`, never the value).
    An Android one may name the Gradle version catalog of the build the app is in,
    which the app need not hold. Every setup and other-platform entry has a
    `location`: `test`, `example`, `docs`, `app` (a subfolder) or `root`. A `.tx/config` that cannot be
    read or parsed is still a file-based setup with no projects and
    `settings.config_error` (`parse-error`, `too-large`, `undecodable`,
    `unreadable` or `unsafe-path`), so nothing writes over it. `other_platforms`
    holds `{"platform", "file", "location"}`. `flags` may hold `both-tx-config-and-gitapp`,
    `unsupported-existing-setup` and `other-platform-config`. `pr_branch_names`
    are the `pr_branch_name` settings of the GitApp configs, for
    `assess_gitinfo.read_git`.
    """
    paths = sorted(set(files))
    app_list = list(apps)
    owned = assess_stacks.assign_files(app_list, paths)
    owner = {rel: app_id for app_id, items in owned.items() for rel in items}

    file_based = _tx_config_setups(repo, paths, owner)
    gitapp = _gitapp_setups(repo, paths, owner)
    catalogs = _catalogs(paths, app_list, owner)
    native: List[Dict[str, Any]] = []
    for app in app_list:
        native.extend(
            _native_setups(
                repo,
                app,
                owned[app["id"]],
                dependencies.get(app["id"], {}),
                catalogs.get(app["id"], []),
            )
        )

    other = [
        {
            "platform": OTHER_PLATFORMS[_base(rel)],
            "file": rel,
            "location": _location(rel),
        }
        for rel in paths
        if _base(rel) in OTHER_PLATFORMS
    ]
    flags: List[str] = []
    if file_based and gitapp:
        flags.append("both-tx-config-and-gitapp")
    if any(not setup["supported"] for setup in native):
        flags.append("unsupported-existing-setup")
    if other:
        flags.append("other-platform-config")
    return {
        "setups": file_based + gitapp + native,
        "other_platforms": other,
        "flags": flags,
        "pr_branch_names": [
            setup["settings"]["pr_branch_name"]
            for setup in gitapp
            if "pr_branch_name" in setup["settings"]
        ],
    }
