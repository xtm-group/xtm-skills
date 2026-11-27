"""GitApp config reading and the host of each git remote.

`files` reads a YAML file under any name and, when it is a GitApp config, gives
each filter's declared fields and the files it matches, by the rules GitApp's
public docs state: `file`, `dir` and `dynamic` filters, the `<lang>`, `<dir>`
and `<file>` placeholders, `ignore_dirs`, `ignore_files` and
`settings.language_mapping`. Offline the project's languages are unknown, so
`<lang>` matches a Transifex language code or a mapped repo code found on disk.
`check` validates the text of a config against those rules and reports every
problem at once, quoting only paths and keys, and, given a project's
resources, each source file's GitApp resource. `remote` gives the host
and repository path of each git remote, never its URL. Only `remote` starts a
process: local, read-only `git remote` commands.
Standard library only; no network access.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import posixpath
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Pattern, Set, Tuple, Union

sys.path[:0] = [str(Path(__file__).resolve().parent)]

import languages  # noqa: E402
import yaml_reader  # noqa: E402
from languages import LANGUAGE_CODES  # noqa: E402
from locale_entries import ParseError  # noqa: E402
from script_result import fail, load_request, ok, run  # noqa: E402
from textfile import (  # noqa: E402
    PathRefused,
    TextDecodeError,
    find_program,
    guard_path,
    is_env_file,
    read_text,
    real,
    walk,
)
from yaml_reader import Entry, Map, Scalar, Seq  # noqa: E402

PathLike = Union[str, "os.PathLike[str]"]

GIT_TIMEOUT = 10

_COMMON_FIELDS = (
    "file_format",
    "source_language",
    "translation_files_expression",
    "mode",
)
_TYPE_FIELDS = {
    "file": ("source_file",),
    "dir": ("source_file_dir", "source_file_extension", "ignore_dirs", "ignore_files"),
    "dynamic": ("source_files_expression", "ignore_dirs", "ignore_files"),
}
_DECLARED_FIELDS = frozenset(_COMMON_FIELDS).union(*_TYPE_FIELDS.values())
# GitApp matches `file` filters first, then `dynamic`, then `dir`
_TYPE_ORDER = {"file": 0, "dynamic": 1, "dir": 2}
_PATH_FIELDS = (
    "source_file",
    "source_file_dir",
    "translation_files_expression",
    "source_files_expression",
)
_TOKENS = {"<lang>": "lang", "<dir>": "dir", "<file>": "file"}
_TOKEN_SPLIT = re.compile(r"(<lang>|<dir>|<file>)")
_TOKEN_REGEX = {"lang": "[^/]+", "dir": ".+", "file": "[^/]+"}

Filter = Dict[str, Any]


# --- the content check -----------------------------------------------------------


def _filters(node: Any) -> Optional[Seq]:
    """The `filters` list of one level of a config, when every item has a
    `filter_type`; `_prepare` refuses an item that lacks another field."""
    if not isinstance(node, Map):
        return None
    for entry in node.entries:
        if entry.key != "filters":
            continue
        value = entry.value
        if (
            isinstance(value, Seq)
            and value.items
            and all(
                isinstance(item, Map) and "filter_type" in {f.key for f in item.entries}
                for item in value.items
            )
        ):
            return value
        return None
    return None


def _config_node(root: Any) -> Optional[Any]:
    """The node GitApp reads, or None when `root` is not a GitApp config.

    It is a GitApp config when its root or its `git:` key holds a `filters`
    list of items with a `filter_type`. A `git:` key replaces the whole
    config, wherever it sits.
    """
    if not isinstance(root, Map):
        return None
    inner = next((e.value for e in root.entries if e.key == "git"), None)
    has_git = any(e.key == "git" for e in root.entries)
    if _filters(root) is None and _filters(inner) is None:
        return None
    return inner if has_git else root


def _text(node: Any) -> Optional[str]:
    return node.text if isinstance(node, Scalar) else None


def _settings_fields(node: Any) -> List[Entry]:
    """The entries under `settings` of the node GitApp reads."""
    if not isinstance(node, Map):
        return []
    return [
        field
        for entry in node.entries
        if entry.key == "settings" and isinstance(entry.value, Map)
        for field in entry.value.entries
    ]


def _settings(node: Any) -> Tuple[Optional[str], Dict[str, str]]:
    """`settings.pr_branch_name` and `settings.language_mapping` (Transifex code to
    repo code) of the node GitApp reads."""
    branch: Optional[str] = None
    mapping: Dict[str, str] = {}
    for field in _settings_fields(node):
        if field.key == "pr_branch_name":
            branch = _text(field.value) or None
        elif field.key == "language_mapping" and isinstance(field.value, Map):
            for item in field.value.entries:
                local = _text(item.value)
                if local:
                    mapping[item.key] = local
    return branch, mapping


def _declared(index: int, item: Map) -> Filter:
    """A filter's index, type and the fields the docs name, as written."""
    fields = {field.key: field.value for field in item.entries}
    kind = _text(fields.get("filter_type"))
    found: Filter = {"index": index, "filter_type": kind}
    for name in _COMMON_FIELDS + _TYPE_FIELDS.get(kind or "", ()):
        if name not in fields:
            continue
        value = fields[name]
        if isinstance(value, Seq):
            found[name] = [_text(v) for v in value.items if _text(v) is not None]
        else:
            found[name] = _text(value)
    return found


# --- paths and patterns ----------------------------------------------------------


def _clean(path: Optional[str]) -> Optional[str]:
    """`path` relative to the repo root, a leading `./` or `/` dropped; None for a
    `..` part or no path."""
    if path is None:
        return None
    text = path.strip()
    while text.startswith(("./", "/")):
        text = text[2:] if text.startswith("./") else text[1:]
    return None if ".." in text.split("/") else text


def _folder(path: str) -> str:
    """`path` as a folder prefix: empty, or ending in `/`."""
    return path if not path or path.endswith("/") else path + "/"


def _fixed_folder(template: str) -> str:
    """The folder of `template` before its first placeholder."""
    head = template.split("<", 1)[0]
    return head.rsplit("/", 1)[0] if "/" in head else ""


def _regex(template: str, tail: bool = False) -> Pattern[str]:
    """A full-match pattern for `template`: `<lang>` one name part, `<dir>` one or
    more folders, `<file>` one name part; a repeated placeholder must repeat its
    value. With `tail`, anything may follow."""
    body = ""
    seen: Set[str] = set()
    for part in _TOKEN_SPLIT.split(template):
        name = _TOKENS.get(part)
        if name is None:
            body += re.escape(part)
        elif name in seen:
            body += f"(?P={name})"
        else:
            seen.add(name)
            body += f"(?P<{name}>{_TOKEN_REGEX[name]})"
    return re.compile(body + (".*" if tail else ""), re.DOTALL)


def _target(name: str, mapping: Dict[str, str], source: Optional[str]) -> Optional[str]:
    """The Transifex code a name on disk stands for, as GitApp would look for
    it; None when it is no language or is the source language."""
    to_transifex = {local: code for code, local in mapping.items()}
    if name in to_transifex:
        code: Optional[str] = to_transifex[name]
    else:
        code = name if name in LANGUAGE_CODES and name not in mapping else None
    if code is None or code == source or name == mapping.get(source or "", source):
        return None
    return code


# --- matching --------------------------------------------------------------------


def _translations(
    template: str,
    source: str,
    files: Iterable[str],
    mapping: Dict[str, str],
    source_language: Optional[str],
) -> List[Dict[str, str]]:
    pattern = _regex(template)
    found: List[Dict[str, str]] = []
    for path in files:
        match = pattern.fullmatch(path)
        language = match.groupdict().get("lang") if match else None
        if language is None or path == source:
            continue
        code = _target(language, mapping, source_language)
        if code is not None:
            found.append({"path": path, "language": language, "transifex_code": code})
    return sorted(found, key=lambda item: item["path"])


def _sources(
    item: Filter, paths: Dict[str, Any], files: List[str], claimed: Set[str]
) -> List[Tuple[str, str]]:
    """`(source, translation template)` pairs of one filter, sources not yet claimed."""
    kind = item["filter_type"]
    expression = paths["expression"]
    pairs: List[Tuple[str, str]] = []
    ignore_dirs = [_folder(d) for d in paths["ignore_dirs"]]

    def ignored(path: str) -> bool:
        return (
            path in claimed
            or path in paths["ignore_files"]
            or any(path.startswith(d) for d in ignore_dirs)
        )

    if kind == "file":
        source = paths["source"]
        if source in files and source not in claimed:
            name = source.rsplit("/", 1)[-1]
            template = expression + name if expression.endswith("/") else expression
            pairs.append((source, template))
    elif kind == "dir":
        base = _folder(paths["source_dir"])
        extension = item.get("source_file_extension") or ""
        po = (item.get("file_format") or "").upper() == "PO"
        extensions = {extension, "pot"} if po and extension == "po" else {extension}
        for path in files:
            name = path.rsplit("/", 1)[-1]
            if (
                not path.startswith(base)
                or "." not in name
                or name.rsplit(".", 1)[1] not in extensions
                or ignored(path)
            ):
                continue
            below = path[len(base) :]
            if po and below.endswith((".po", ".pot")):
                below = below.rsplit(".", 1)[0] + ".po"
            pairs.append((path, _folder(expression) + below))
    elif kind == "dynamic":
        pattern = _regex(paths["source_expression"])
        for path in files:
            match = None if ignored(path) else pattern.fullmatch(path)
            if match is None:
                continue
            template = expression
            for name, value in match.groupdict().items():
                template = template.replace(f"<{name}>", value)
            pairs.append((path, template))
    return pairs


def _prepare(item: Filter) -> Union[str, Dict[str, Any]]:
    """The filter's cleaned paths, or the code that refuses it."""
    kind = item["filter_type"]
    if kind not in _TYPE_ORDER:
        return "unsupported-type"
    # the config is repo content: a list where text belongs, or text where a
    # list belongs, makes the filter unusable rather than the reading fail
    for name, value in item.items():
        wanted = list if name in ("ignore_dirs", "ignore_files") else str
        # an empty value (`ignore_dirs:`) is no value, as GitApp reads it
        empty = value in ("", None)
        if name in _DECLARED_FIELDS and not empty and not isinstance(value, wanted):
            return "invalid-field"
    cleaned = {name: _clean(item.get(name)) for name in _PATH_FIELDS}
    # the matcher needs the path field only; `check` also asks for the extension
    needed = {
        "file": ("source_file",),
        "dir": ("source_file_dir",),
        "dynamic": ("source_files_expression",),
    }[kind] + ("translation_files_expression",)
    for name in needed:
        if item.get(name) is not None and cleaned[name] is None:
            return "unsafe-path"
        # an empty `source_file_dir` is the repo root; any other needed field
        # must name a path
        if cleaned[name] is None or (not cleaned[name] and name != "source_file_dir"):
            return "missing-field"
    ignore_dirs = [_clean(d) for d in item.get("ignore_dirs") or []]
    ignore_files = [_clean(f) for f in item.get("ignore_files") or []]
    if None in ignore_dirs or None in ignore_files:
        return "unsafe-path"
    return {
        "expression": cleaned["translation_files_expression"] or "",
        "source": cleaned["source_file"] or "",
        "source_dir": cleaned["source_file_dir"] or "",
        "source_expression": cleaned["source_files_expression"] or "",
        "ignore_dirs": ignore_dirs,
        "ignore_files": set(ignore_files),
    }


def _folders(item: Filter, paths: Dict[str, Any]) -> List[str]:
    """The folders to list for a filter: never more than its fixed parts."""
    kind = item["filter_type"]
    folders = [_fixed_folder(paths["expression"])]
    if kind == "dir":
        folders.append(paths["source_dir"].rstrip("/"))
    elif kind == "dynamic":
        folders.append(_fixed_folder(paths["source_expression"]))
    return folders


def _match(
    repo: PathLike,
    filters: List[Filter],
    mapping: Dict[str, str],
    shared: bool = False,
) -> None:
    """Fill each filter's `files` and `missing`, as GitApp matches them. With
    `shared`, every filter lists all its matches, with no priority between filters."""
    prepared: Dict[int, Dict[str, Any]] = {}
    for item in filters:
        item["files"], item["missing"] = [], []
        found = _prepare(item)
        if isinstance(found, str):
            item["error"] = found
        else:
            prepared[item["index"]] = found
    usable = [item for item in filters if item["index"] in prepared]
    listed: Set[str] = set()
    for item in usable:
        for folder in _folders(item, prepared[item["index"]]):
            listed.update(walk(repo, folder))
    for item in usable:
        source = prepared[item["index"]]["source"]
        if item["filter_type"] == "file" and source:
            try:
                if guard_path(repo, source, written=False).is_file():
                    listed.add(source)
            except PathRefused:
                item["error"] = "unsafe-path"
    files = sorted(path for path in listed if not is_env_file(path))
    usable = [item for item in usable if "error" not in item]
    claimed: Set[str] = set()
    pairs: Dict[int, List[Tuple[str, str]]] = {}
    for item in sorted(usable, key=lambda f: _TYPE_ORDER[f["filter_type"]]):
        pairs[item["index"]] = _sources(item, prepared[item["index"]], files, claimed)
        if not shared:
            claimed.update(source for source, _ in pairs[item["index"]])
    translations: Set[str] = set()
    for item in usable:
        language = item.get("source_language")
        item["files"] = [
            {
                "source": s,
                "pattern": t,
                "translations": _translations(t, s, files, mapping, language),
            }
            for s, t in sorted(pairs[item["index"]])
        ]
        translations.update(t["path"] for f in item["files"] for t in f["translations"])
    for item in usable:
        source = prepared[item["index"]]["source"]
        if item["filter_type"] != "file":
            # a source that is another filter's translation is not a source
            item["files"] = [
                f for f in item["files"] if f["source"] not in translations
            ]
        elif source not in listed:
            item["missing"] = [source]


# --- files ------------------------------------------------------------------------


def files(repo: PathLike, rel: str) -> Dict[str, Any]:
    """The GitApp reading of the repo file `rel`.

    Each filter's `files` lists its sources, each with the `pattern` of its
    translations (`<lang>` where the language goes) and the translations found.
    `{"file", "gitapp": false}` for any other YAML; `{"file", "error":
    "unreadable"}` when it can't be read or parsed (the command line fails with
    it); else `{"file", "gitapp": true, "filters", "pr_branch_name",
    "language_mapping"}`. Raises `PathRefused` for a path `guard_path` refuses and
    `FileNotFoundError` for a missing file.
    """
    path = guard_path(repo, rel, written=False)
    shown = path.relative_to(guard_path(repo, "")).as_posix()
    if not path.is_file():
        raise FileNotFoundError(shown)
    unreadable = {"file": shown, "error": "unreadable"}
    try:
        text, _ = read_text(path)
        root = yaml_reader.read(text)
    except (OSError, TextDecodeError, ParseError):
        return unreadable
    node = _config_node(root)
    if node is None:
        return {"file": shown, "gitapp": False}
    branch, mapping = _settings(node)
    found = _filters(node)
    items = found.items if found is not None else []
    filters = [
        _declared(i, item) for i, item in enumerate(items) if isinstance(item, Map)
    ]
    _match(repo, filters, mapping)
    return {
        "file": shown,
        "gitapp": True,
        "filters": filters,
        "pr_branch_name": branch,
        "language_mapping": mapping,
    }


# --- check ------------------------------------------------------------------------

# The rules follow GitApp's public help pages "GitHub: Installation and
# configuration" and "GitLab: Installation and configuration" (both last
# modified 9 Oct 2026; the second has the parameter table). A rule those pages
# do not state is not here. The value decides only for a finding on an entry:
# False makes it a warning on an entry kept as it is, True blocks it there too.
# The True rules (a file GitApp cannot read, a source file no entry covers, the
# language mapping, which applies to the whole config) are found on no entry or
# on `settings`, so they always block; a finding on what a config change never
# writes is added as a warning.
CHECK_RULES: Dict[str, bool] = {
    "yaml-invalid": True,
    "not-gitapp": True,
    "unknown-key": False,
    "field-missing": False,
    "filter-type-invalid": False,
    "lang-placeholder-missing": False,
    # `..` is not stated on any public page: it is this matcher's repo-safety
    # refusal, the one path `files` also refuses
    "path-invalid": False,
    "language-mapping-invalid": False,
    # an entry with no match in the repo matches no given source, so this is a
    # warning on any well-formed entry; it blocks only on one that lacks a
    # required field
    "source-not-found": False,
    "source-uncovered": True,
    "source-matched-twice": False,
    "pattern-matches-extra": False,
    "translation-mismatch": False,
    "source-language-mismatch": False,
    # one mapping applies to the whole config, so these block wherever they are
    "language-mapping-missing": True,
    "language-conflict": True,
    # the recipe never writes one, so it is in the file already and does no harm
    "language-mapping-unneeded": False,
}
MAX_FINDINGS = 20
MAX_ENTRY_SOURCES = 5

_TOP_KEYS = ("filters", "settings")
_SETTINGS_KEYS = ("pr_branch_name", "language_mapping")
_FILTER_KEYS = ("filter_type",) + _COMMON_FIELDS
_REQUIRED = ("file_format", "source_language")
_TYPE_REQUIRED = {
    "file": ("source_file",),
    "dir": ("source_file_dir", "source_file_extension"),
    "dynamic": ("source_files_expression",),
}


class _Findings:
    """The problems and warnings of one document, each at most `MAX_FINDINGS`,
    and how many more of each there are."""

    def __init__(self, kept: Set[int]) -> None:
        self.kept = kept
        self.problems: List[Dict[str, Any]] = []
        self.warnings: List[Dict[str, Any]] = []
        self.problems_more = 0
        self.warnings_more = 0

    def add(
        self,
        rule: str,
        entry: Union[int, str, None],
        line: int,
        message: str,
        warn: bool = False,
    ) -> None:
        item = {"rule": rule, "entry": entry, "line": line, "message": message}
        if not (warn or (not CHECK_RULES[rule] and entry in self.kept)):
            if len(self.problems) < MAX_FINDINGS:
                self.problems.append(item)
            else:
                self.problems_more += 1
        elif len(self.warnings) < MAX_FINDINGS:
            self.warnings.append(item)
        else:
            self.warnings_more += 1


def _missing(item: Map) -> List[Tuple[str, int]]:
    """Each required field of the filter that is absent or empty, with its line."""
    fields = {f.key: f for f in item.entries}
    # `_filters` keeps only items that have a `filter_type`
    kind = (_text(fields["filter_type"].value) or "").strip()
    missing = []
    for name in (
        _REQUIRED + _TYPE_REQUIRED.get(kind, ()) + ("translation_files_expression",)
    ):
        value = (_text(fields[name].value) or "").strip() if name in fields else ""
        # an empty `source_file_dir` is the repo root
        if not value and not (name == "source_file_dir" and name in fields):
            line = fields[name].key_line if name in fields else item.line
            missing.append((name, line))
    return missing


def _check_filter(found: _Findings, n: int, item: Map) -> None:
    fields = {f.key: f for f in item.entries}
    values = {key: (_text(f.value) or "").strip() for key, f in fields.items()}
    kind = values.get("filter_type", "")
    if kind not in _TYPE_FIELDS:
        allowed = set(_FILTER_KEYS).union(*_TYPE_FIELDS.values())
    else:
        allowed = set(_FILTER_KEYS) | set(_TYPE_FIELDS[kind])
    for key, field in fields.items():
        if key not in allowed:
            found.add("unknown-key", n, field.key_line, f"unknown key {key}")
    for name, line in _missing(item):
        found.add("field-missing", n, line, f"{name} is missing or empty")
    if kind not in _TYPE_FIELDS:
        found.add(
            "filter-type-invalid",
            n,
            fields["filter_type"].key_line,
            "filter_type must be file, dir or dynamic",
        )
    expression = values.get("translation_files_expression")
    if expression and "<lang>" not in expression:
        line = fields["translation_files_expression"].key_line
        found.add(
            "lang-placeholder-missing",
            n,
            line,
            "translation_files_expression has no <lang>",
        )
    for name in _PATH_FIELDS + ("ignore_dirs", "ignore_files"):
        if name not in fields:
            continue
        node = fields[name].value
        nodes = node.items if isinstance(node, Seq) else [node]
        for each in nodes:
            text = _text(each)
            if text and _clean(text) is None:
                found.add(
                    "path-invalid",
                    n,
                    fields[name].key_line,
                    f"{name} must stay inside the repo: no .. part",
                )
                break


def _check_settings(found: _Findings, node: Map) -> None:
    for field in _settings_fields(node):
        if field.key not in _SETTINGS_KEYS:
            found.add(
                "unknown-key",
                "settings",
                field.key_line,
                f"unknown key {field.key} under settings",
                warn=True,
            )
        elif field.key == "language_mapping":
            value = field.value
            empty = isinstance(value, Scalar) and not value.text
            good = isinstance(value, Map) and all(
                isinstance(i.value, Scalar) and i.value.text for i in value.entries
            )
            if not (empty or good):
                found.add(
                    "language-mapping-invalid",
                    "settings",
                    field.key_line,
                    "language_mapping must map each language code to a code",
                )


def _joined(numbers: List[Any]) -> str:
    names = [str(n) for n in numbers]
    return ", ".join(names[:-1]) + " and " + names[-1]


def _check_matches(
    found: _Findings,
    filters: List[Filter],
    lines: Dict[int, int],
    mapping: Dict[str, str],
    given: Dict[str, Dict[str, Any]],
    first_line: int,
) -> None:
    """The repo, coverage and translation rules, on each filter's matches."""
    owners: Dict[str, List[int]] = {}
    for item in filters:
        n = item["index"] + 1
        hits = item["hits"]
        if "error" not in item and not item["files"]:
            what = (
                f"source_file {item['source_file']} is not in the repo"
                if item["filter_type"] == "file"
                else "the entry matches no file in the repo"
            )
            found.add("source-not-found", n, lines[n], what)
        extra = [hit["source"] for hit in item["files"] if hit["source"] not in given]
        if item["filter_type"] == "dir" and hits and extra:
            found.add(
                "pattern-matches-extra",
                n,
                lines[n],
                f"the entry also matches {len(extra)} file(s) that are not source "
                f"files, for example {extra[0]}",
            )
        for hit in hits:
            owners.setdefault(hit["source"], []).append(n)
            for each in given[hit["source"]]["translations"]:
                code = each.get("transifex_code") or each["language"]
                wanted = hit["pattern"].replace("<lang>", mapping.get(code, code))
                if wanted != each["path"]:
                    found.add(
                        "translation-mismatch",
                        n,
                        lines[n],
                        f"translation_files_expression does not give {each['path']}",
                    )
                    break
    for path in sorted(given):
        who = owners.get(path, [])
        if not who:
            found.add(
                "source-uncovered",
                None,
                first_line,
                f"{path} is matched by no entry",
            )
        elif len(who) > 1:
            found.add(
                "source-matched-twice",
                who[0],
                lines[who[0]],
                f"{path} is matched by entries {_joined(who)}",
            )


def _check_languages(
    found: _Findings,
    node: Map,
    given: Dict[str, Dict[str, Any]],
    project: Dict[str, Any],
    first_line: int,
) -> None:
    """The language mapping against the project's codes: a repo code spelled
    unlike its project code needs an entry, an entry to the same spelling is not
    needed, and one language spelled two ways can't be mapped at all."""
    spellings: Dict[str, Set[str]] = {}
    for source in given.values():
        for each in source["translations"]:
            code = each.get("transifex_code") or each["language"]
            spellings.setdefault(languages.key(code), set()).add(each["language"])
    mapping: Dict[str, Optional[str]] = {}
    lines: Dict[str, int] = {}
    line = first_line
    for field in _settings_fields(node):
        if field.key == "language_mapping" and isinstance(field.value, Map):
            line = field.key_line
            for item in field.value.entries:
                mapping[item.key] = _text(item.value)
                lines[item.key] = item.key_line
    for tx, local in mapping.items():
        if tx == local:
            found.add(
                "language-mapping-unneeded",
                "settings",
                lines[tx],
                f"language_mapping maps {tx} to the same code",
                warn=True,
            )
    codes = set(project["languages"]) | {project["source_language"]}
    for code_key, group in sorted(spellings.items(), key=lambda item: sorted(item[1])):
        if len(group) > 1:
            found.add(
                "language-conflict",
                None,
                first_line,
                f"one language is spelled {_joined(sorted(group))}; one mapping "
                "applies to the whole config",
            )
            continue
        spelled = next(iter(group))
        # by the Transifex code: `values-in` is `id`, `values-fr-rCA` is `fr_CA`
        code = languages.match(code_key, codes)
        if code is not None and code != spelled and code not in mapping:
            found.add(
                "language-mapping-missing",
                "settings",
                line,
                f"{spelled} files need the language_mapping entry {code}: {spelled}",
            )


def _check_source_language(found: _Findings, maps: List[Map], source: str) -> None:
    """Each entry's `source_language` against the project's, case ignored and
    `-` read as `_`."""
    for n, item in enumerate(maps, start=1):
        for field in item.entries:
            value = (_text(field.value) or "").strip()
            if (
                field.key == "source_language"
                and value
                and languages.key(value) != languages.key(source)
            ):
                found.add(
                    "source-language-mismatch",
                    n,
                    field.key_line,
                    f"source_language is not the project's source language {source}",
                )


def check(
    text: str,
    repo: Optional[PathLike] = None,
    sources: Iterable[Dict[str, Any]] = (),
    left_out: Iterable[str] = (),
    resources: Optional[Iterable[str]] = None,
    branch: Optional[str] = None,
    service: Optional[str] = None,
    repository: Optional[str] = None,
    project: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """The rules' findings for the config `text`, as `check` prints them.

    `ok` is true when there is no problem; a warning never changes it. With a
    `repo`, each entry's matches in it are checked against `sources` (each
    `{"path", "translations": [{"path", "language", "transifex_code"?}]}`, repo
    paths) and `left_out`; without one, only the text is checked and nothing is
    kept. A well-formed entry that matches none of the sources is a kept one: its
    findings are warnings; an entry the matcher refuses is never kept. With
    `resources` too, `link` gives each matched source's GitApp resource. With a
    `project` (`{"source_language", "languages"}`), the language mapping is
    checked against its codes, and each entry's `source_language` against its own.
    """
    found = _Findings(set())
    entries: List[Dict[str, Any]] = []
    matched: Set[str] = set()
    try:
        # a byte-order mark is dropped, as reading the file with --file does
        root = yaml_reader.read(text[1:] if text.startswith("\ufeff") else text)
    except ParseError as exc:
        found.add("yaml-invalid", None, exc.line, "the file is not valid YAML")
        root = None
    if not found.problems:
        node = _config_node(root)
        # a `git:` key without filters still replaces a root list
        seq = _filters(node)
        if seq is None or not isinstance(node, Map):
            first = root.line if isinstance(root, (Map, Seq)) else 1
            message = "the file is not a GitApp config: it has no list of filters"
            found.add("not-gitapp", None, first, message)
        else:
            maps = [item for item in seq.items if isinstance(item, Map)]
            filters: List[Filter] = []
            given: Dict[str, Dict[str, Any]] = {}
            if repo is not None:
                left = set(left_out)
                given = {s["path"]: s for s in sources if s["path"] not in left}
                filters = [_declared(i, item) for i, item in enumerate(maps)]
                mapping = _settings(node)[1]
                _match(repo, filters, mapping, shared=True)
                for f in filters:
                    f["hits"] = [h for h in f["files"] if h["source"] in given]
                # only a well-formed entry that matches no given source is kept;
                # one the matcher refuses, or that lacks a required field,
                # blocks like any other
                found.kept = {
                    f["index"] + 1
                    for f in filters
                    if "error" not in f
                    and not _missing(maps[f["index"]])
                    and not f["hits"]
                }
            for entry in node.entries:
                if entry.key not in _TOP_KEYS:
                    found.add(
                        "unknown-key",
                        None,
                        entry.key_line,
                        f"unknown key {entry.key}",
                        warn=True,
                    )
            if isinstance(root, Map) and node is not root:
                # with `git:`, GitApp reads nothing else at the root
                for entry in root.entries:
                    if entry.key in _TOP_KEYS:
                        found.add(
                            "unknown-key",
                            None,
                            entry.key_line,
                            f"{entry.key} next to git is not read: move it under git",
                            warn=True,
                        )
            for n, item in enumerate(maps, start=1):
                _check_filter(found, n, item)
            _check_settings(found, node)
            if repo is not None:
                lines = {n: item.line for n, item in enumerate(maps, start=1)}
                _check_matches(found, filters, lines, mapping, given, seq.line)
                if project is not None:
                    _check_languages(found, node, given, project, seq.line)
                    _check_source_language(found, maps, project["source_language"])
                for each in filters:
                    shown = sorted(h["source"] for h in each["hits"])
                    matched.update(shown)
                    entries.append(
                        {
                            "n": each["index"] + 1,
                            "line": lines[each["index"] + 1],
                            "filter_type": each["filter_type"],
                            "sources": shown[:MAX_ENTRY_SOURCES],
                            "sources_more": max(0, len(shown) - MAX_ENTRY_SOURCES),
                        }
                    )
    return {
        "ok": not found.problems,
        "problems": found.problems,
        "problems_more": found.problems_more,
        "warnings": found.warnings,
        "warnings_more": found.warnings_more,
        "entries": entries,
        "link": None
        if repo is None or resources is None
        else _link(sorted(matched), set(resources), branch, service, repository),
    }


def _resource_name(service: str, repository: str, branch: str, path: str) -> str:
    """GitApp's resource slug for a source file, as its public auto-syncing pages
    give it: the md5 of `<service>#<repository>#<branch>#<path>`."""
    text = f"{service}#{repository}#{branch}#{path}"
    return hashlib.md5(text.encode("utf-8"), usedforsecurity=False).hexdigest()


def _link(
    paths: List[str],
    resources: Set[str],
    branch: Optional[str],
    service: Optional[str],
    repository: Optional[str],
) -> Dict[str, Any]:
    """Each source in `paths` with its resource in `resources`, or None. With no
    branch, service or repository, none has one: never a false "linked"."""
    found: List[Dict[str, Any]] = []
    for path in paths:
        name = None
        if branch and service and repository:
            name = _resource_name(service, repository, branch, path)
        found.append({"path": path, "resource": name if name in resources else None})
    with_resource = sum(1 for item in found if item["resource"])
    return {
        "linked": bool(found) and with_resource == len(found),
        "with_resource": with_resource,
        "sources": found,
    }


# --- remote -----------------------------------------------------------------------

_SCHEME_URL = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*)://(.*)$", re.DOTALL)
_SCP_URL = re.compile(r"^(?:[^@/\s]+@)?([^:/\s@]+):(?!//)")
_HELPER_URL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+.\-]*::")
_HOST_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9._\-]*[a-z0-9])?$")
_HOST_V6 = re.compile(r"^[0-9a-f:.]+$")
_DIGITS = re.compile(r"^[0-9]+$")


def _clean_host(raw: str) -> Optional[str]:
    """A lower-case host name, or `None` when `raw` is not a plausible host."""
    host = raw.strip().lower()
    if host.startswith("[") and host.endswith("]"):
        inner = host[1:-1]
        return inner if ":" in inner and _HOST_V6.match(inner) else None
    host = host.rstrip(".")
    if len(host) > 253 or not _HOST_NAME.match(host):
        return None
    return host


def _authority_host(authority: str) -> Optional[str]:
    """The host of `[userinfo@]host[:port]`; the userinfo is discarded unread."""
    host_port = authority.rpartition("@")[2]
    if host_port.startswith("["):
        close = host_port.find("]")
        if close < 0:
            return None
        host, rest = host_port[: close + 1], host_port[close + 1 :]
        if rest and not (rest.startswith(":") and _DIGITS.match(rest[1:] or "0")):
            return None
        return _clean_host(host)
    host, colon, port = host_port.partition(":")
    if colon and port and not _DIGITS.match(port):
        return None
    return _clean_host(host)


def _split_remote(url: str) -> Tuple[Optional[str], str]:
    """The host a remote URL names (or `None`) and the raw path after it.

    An "@" after the host means a raw "/", "?" or "#" cut the user part short:
    the host and the path may be parts of a token, so neither is given.
    """
    text = url.strip()
    # `<transport>::<address>` runs a remote helper: its address is not ours to read
    if _HELPER_URL.match(text):
        return None, ""
    scheme = _SCHEME_URL.match(text)
    if scheme:
        if scheme.group(1).lower() == "file":
            return None, ""
        rest = scheme.group(2)
        authority = re.split(r"[/?#]", rest, maxsplit=1)[0]
        if not authority or "@" in rest[len(authority) :]:
            return None, ""
        path = re.split(r"[?#]", rest[len(authority) :], maxsplit=1)[0]
        return _authority_host(authority), path
    scp = _SCP_URL.match(text)
    if scp and len(scp.group(1)) > 1:
        path = text[scp.end() :]
        if "@" in path:
            return None, ""
        return _clean_host(scp.group(1)), re.split(r"[?#]", path, maxsplit=1)[0]
    return None, ""


def parse_host(url: str) -> Optional[str]:
    """The host named by a remote URL, or `None` when it names none.

    Reads `https://[user@]host[:port]/...`, `ssh://...`, `git://...` and the
    `[user@]host:path` form. A `file://` URL, a remote-helper URL, a local path,
    a Windows drive path and a URL with an "@" after its host have no host. User names, passwords and tokens are
    never returned.
    """
    return _split_remote(url)[0]


def parse_repository(url: str) -> Optional[str]:
    """The path a remote URL names after its host (`owner/repo`), as written, or
    `None` when it names no host or no path, runs a remote helper
    (`<transport>::<address>`) or holds an "@" after its host. The scheme, user,
    password, token, port, query, fragment, slashes at either end and a `.git`
    suffix are left out.
    """
    host, path = _split_remote(url)
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[: -len(".git")].strip("/")
    if host is None or not path:
        return None
    return path


def _git_env() -> Dict[str, str]:
    """A small environment for git: no `GIT_*` variable of the caller's reaches it."""
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C",
    }
    for name in ("HOME", "USERPROFILE", "XDG_CONFIG_HOME", "SYSTEMROOT"):
        if name in os.environ:
            env[name] = os.environ[name]
    return env


def _git_names(system: str = os.name, pathext: Optional[str] = None) -> List[str]:
    """The file names tried for `git` in each folder of PATH on `system`."""
    if system != "nt":
        return ["git"]
    if pathext is None:
        pathext = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    wanted = [ext.lower() for ext in pathext.split(";") if ext]
    return ["git" + ext for ext in (".exe", ".cmd") if ext in wanted]


def _find_git(
    root: str, path_env: Optional[str] = None, names: Optional[List[str]] = None
) -> Optional[str]:
    """The path of `git`, found by walking PATH as `find_program` does, or None."""
    if path_env is None:
        path_env = os.environ.get("PATH", os.defpath)
    return find_program(_git_names() if names is None else names, root, path_env)


def _git(git: str, root: str, *args: str) -> Optional[str]:
    """The output of one local git command, or None when it failed."""
    try:
        done = subprocess.run(
            [git, "-c", "core.fsmonitor=false", *args],
            cwd=root,
            env=_git_env(),
            capture_output=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return done.stdout.decode("utf-8", "replace")


def remotes(repo: PathLike) -> Dict[str, Any]:
    """`{"remotes": [{"name", "host", "repository"}]}`, sorted by name; the URL is
    never kept.

    With no `git`, or outside a repo, the list is empty and `reason` says why.
    """
    root = real(os.fspath(repo))
    git = None if root is None else _find_git(root)
    if root is None or git is None:
        return {"remotes": [], "reason": "no-git"}
    names = _git(git, root, "remote")
    if names is None:
        return {"remotes": [], "reason": "not-a-repo"}
    found = []
    for name in sorted({line.strip() for line in names.splitlines() if line.strip()}):
        url = _git(git, root, "remote", "get-url", name) or ""
        found.append(
            {"name": name, "host": parse_host(url), "repository": parse_repository(url)}
        )
    return {"remotes": found}


# --- command line -----------------------------------------------------------------


def _config_text(args: argparse.Namespace, request: Dict[str, Any]) -> str:
    """The text `check` validates: stdin's `config`, or the repo file `--file`."""
    text = request.get("config")
    if args.file is None:
        if not isinstance(text, str):
            fail("bad input", field="config")
        return text
    if text is not None:
        fail("bad input", field="config")
    try:
        return read_text(guard_path(args.repo, args.file, written=False))[0]
    except PathRefused as exc:
        fail("file refused", code=exc.code)
    except TextDecodeError as exc:
        fail("not valid text", line=exc.line)
    except OSError:
        fail("cannot read the file")


def _repo_path(repo: str, value: Any, field: str, where: str) -> str:
    """A repo path from stdin, cleaned; a bad one is `fail`, its `detail` naming
    `where` (and the cause, unless `code` gives it)."""
    path = _clean(value) if isinstance(value, str) else None
    # only a normal form can equal a path the repo walk gives
    if not path or path != posixpath.normpath(path) or "\\" in path:
        detail = f"{where}: must be a normal '/' path inside the repo"
        fail("bad input", field=field, detail=detail)
    try:
        path.encode("utf-8")  # a lone surrogate can't be printed back
        guard_path(repo, path, written=False)
    except PathRefused as exc:
        fail("file refused", code=exc.code, field=field, detail=where)
    except (OSError, UnicodeError):  # a lone surrogate, a path past the OS limit
        fail("bad input", field=field, detail=f"{where}: cannot be used as a path")
    return path


def _sources_in(
    repo: str, request: Dict[str, Any]
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """stdin's `sources` (each path with its translations) and `left_out`, with
    their paths cleaned; `sources` must be a non-empty list and `left_out` may be
    missing; a bad one is `fail`, its `detail` naming the item and the cause."""
    items = request.get("sources")
    if not isinstance(items, list) or not items:
        fail("bad input", field="sources", detail="sources: must be a non-empty list")
    sources: List[Dict[str, Any]] = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            detail = f"sources[{i}]: must be an object"
            fail("bad input", field="sources", detail=detail)
        path = _repo_path(repo, item.get("path"), "sources", f"sources[{i}].path")
        listed = item.get("translations")
        if listed is not None and not isinstance(listed, list):
            detail = f"sources[{i}].translations: must be a list"
            fail("bad input", field="sources", detail=detail)
        translations: List[Dict[str, str]] = []
        for j, each in enumerate(listed or []):
            at = f"sources[{i}].translations[{j}]"
            if not isinstance(each, dict):
                fail("bad input", field="sources", detail=f"{at}: must be an object")
            language, code = each.get("language"), each.get("transifex_code")
            if not isinstance(language, str):
                detail = f"{at}: 'language' must be a string"
                fail("bad input", field="sources", detail=detail)
            if code is not None and not isinstance(code, str):
                detail = f"{at}: 'transifex_code' must be a string"
                fail("bad input", field="sources", detail=detail)
            tr_path = _repo_path(repo, each.get("path"), "sources", f"{at}.path")
            translations.append(
                {"path": tr_path, "language": language, "transifex_code": code or ""}
            )
        sources.append({"path": path, "translations": translations})
    out = request.get("left_out")
    if out is not None and not isinstance(out, list):
        fail("bad input", field="left_out", detail="left_out: must be a list")
    left_out = [
        _repo_path(repo, p, "left_out", f"left_out[{k}]")
        for k, p in enumerate(out or [])
    ]
    return sources, left_out


def _link_in(
    request: Dict[str, Any],
) -> Tuple[Optional[List[str]], Dict[str, Optional[str]]]:
    """stdin's `resources` (a list of slugs, or missing) and the `branch`,
    `service` and `repository` they are matched with; a bad one is `fail`."""
    resources = request.get("resources")
    if resources is not None and not (
        isinstance(resources, list) and all(isinstance(r, str) for r in resources)
    ):
        fail("bad input", field="resources")
    given: Dict[str, Optional[str]] = {}
    for field in ("branch", "service", "repository"):
        value = request.get(field)
        if value is not None and not isinstance(value, str):
            fail("bad input", field=field)
        given[field] = value
    return resources, given


def _project_in(request: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """stdin's `project`: null, or its source language and target languages."""
    project = request.get("project")
    if project is None:
        return None
    if not isinstance(project, dict):
        fail("bad input", field="project")
    codes = project.get("languages")
    if not (
        isinstance(project.get("source_language"), str)
        and isinstance(codes, list)
        and all(isinstance(code, str) for code in codes)
    ):
        fail("bad input", field="project")
    return {"source_language": project["source_language"], "languages": codes}


def main() -> None:
    parser = argparse.ArgumentParser(description="Read a GitApp config or the remotes.")
    commands = parser.add_subparsers(dest="command")
    reading = commands.add_parser(
        "files", help="a GitApp config and the files it matches"
    )
    reading.add_argument("--repo", default=".")
    reading.add_argument("--file", required=True)
    remote = commands.add_parser(
        "remote", help="the host and repository of each git remote"
    )
    remote.add_argument("--repo", default=".")
    checking = commands.add_parser("check", help="check the text of a GitApp config")
    checking.add_argument("--repo", default=".")
    checking.add_argument("--file")
    args = parser.parse_args()
    if args.command is None:
        fail("usage")
    if not os.path.isdir(args.repo):
        fail("repo is not a folder")
    if args.command == "remote":
        ok(remotes(args.repo))
    if args.command == "check":
        request = load_request(sys.stdin.buffer.read())
        text = _config_text(args, request)
        sources, left_out = _sources_in(args.repo, request)
        resources, link = _link_in(request)
        project = _project_in(request)
        result = check(
            text, args.repo, sources, left_out, resources, project=project, **link
        )
        counts = {
            "problems": len(result["problems"]) + result["problems_more"],
            "warnings": len(result["warnings"]) + result["warnings_more"],
        }
        ok(result, counts=counts)
    try:
        result = files(args.repo, args.file)
    except FileNotFoundError:
        fail("file not found")
    except PathRefused as exc:
        fail("file refused", code=exc.code)
    if "error" in result:
        fail(result["error"], file=result["file"])
    ok(result)


if __name__ == "__main__":
    run(main)
