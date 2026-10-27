"""GitApp config reading and the host of each git remote.

`files` reads a YAML file under any name and, when it is a GitApp config, gives
each filter's declared fields and the files it matches, by the rules GitApp's
public docs state: `file`, `dir` and `dynamic` filters, the `<lang>`, `<dir>`
and `<file>` placeholders, `ignore_dirs`, `ignore_files` and
`settings.language_mapping`. Offline the project's languages are unknown, so
`<lang>` matches a Transifex language code or a mapped repo code found on disk.
`remote` gives the host of each git remote, never its URL. Only `remote` starts
a process: local, read-only `git remote` commands.
Standard library only; no network access.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Pattern, Set, Tuple, Union

sys.path[:0] = [str(Path(__file__).resolve().parent)]

import yaml_reader  # noqa: E402
from languages import LANGUAGE_CODES  # noqa: E402
from locale_entries import ParseError  # noqa: E402
from script_result import fail, ok, run  # noqa: E402
from textfile import (  # noqa: E402
    PathRefused,
    TextDecodeError,
    guard_path,
    is_env_file,
    read_text,
    walk,
)
from yaml_reader import Map, Scalar, Seq  # noqa: E402

PathLike = Union[str, "os.PathLike[str]"]

GIT_TIMEOUT = 10

_REQUIRED = {"filter_type", "translation_files_expression"}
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
    """The `filters` list of one level of a config, when every item is a filter."""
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
                isinstance(item, Map) and _REQUIRED <= {f.key for f in item.entries}
                for item in value.items
            )
        ):
            return value
        return None
    return None


def _config_node(root: Any) -> Optional[Any]:
    """The node GitApp reads, or None when `root` is not a GitApp config.

    It is a GitApp config when its root or its `git:` key holds a complete
    `filters` list. A `git:` key replaces the whole config, wherever it sits.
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


def _settings(node: Any) -> Tuple[Optional[str], Dict[str, str]]:
    """`settings.pr_branch_name` and `settings.language_mapping` (Transifex code to
    repo code) of the node GitApp reads."""
    branch: Optional[str] = None
    mapping: Dict[str, str] = {}
    if not isinstance(node, Map):
        return branch, mapping
    for entry in node.entries:
        if entry.key != "settings" or not isinstance(entry.value, Map):
            continue
        for field in entry.value.entries:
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
        if name in _DECLARED_FIELDS and not isinstance(value, wanted):
            return "invalid-field"
    cleaned = {name: _clean(item.get(name)) for name in _PATH_FIELDS}
    needed = {
        "file": ("source_file",),
        "dir": ("source_file_dir",),
        "dynamic": ("source_files_expression",),
    }[kind] + ("translation_files_expression",)
    for name in needed:
        if item.get(name) is not None and cleaned[name] is None:
            return "unsafe-path"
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


def _match(repo: PathLike, filters: List[Filter], mapping: Dict[str, str]) -> None:
    """Fill each filter's `files` and `missing`, as GitApp matches them."""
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
    except (OSError, TextDecodeError, ParseError, RecursionError):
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


# --- remote -----------------------------------------------------------------------

_SCHEME_URL = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*)://(.*)$", re.DOTALL)
_SCP_URL = re.compile(r"^(?:[^@/\s]+@)?([^:/\s@]+):(?!//)")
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


def parse_host(url: str) -> Optional[str]:
    """The host named by a remote URL, or `None` when it names none.

    Reads `https://[user@]host[:port]/...`, `ssh://...`, `git://...` and the
    `[user@]host:path` form. A `file://` URL, a local path and a Windows drive
    path have no host. User names, passwords and tokens are never returned.
    """
    text = url.strip()
    if not text:
        return None
    scheme = _SCHEME_URL.match(text)
    if scheme:
        if scheme.group(1).lower() == "file":
            return None
        authority = re.split(r"[/?#]", scheme.group(2), maxsplit=1)[0]
        return _authority_host(authority) if authority else None
    scp = _SCP_URL.match(text)
    if scp and len(scp.group(1)) > 1:
        return _clean_host(scp.group(1))
    return None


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


def _inside(path: str, folder: str) -> bool:
    path, folder = os.path.normcase(path), os.path.normcase(folder)
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:  # another drive
        return False


def _real(path: str) -> Optional[str]:
    """`os.path.realpath(path)`, or None when the path cannot be resolved."""
    try:
        return os.path.realpath(path)
    except OSError:  # includes a current folder that no longer exists
        return None


def _current_folder() -> Optional[str]:
    """The current folder, or None when it cannot be read."""
    try:
        return os.getcwd()
    except OSError:
        return None


def _find_git(
    root: str, path_env: Optional[str] = None, names: Optional[List[str]] = None
) -> Optional[str]:
    """The absolute path of `git`, found by walking PATH, or None.

    Only absolute PATH entries are used: an empty entry, `.` or a relative one
    would mean the current folder, where a program could be planted, and so is an
    entry naming the current folder. An entry (or a program) that resolves inside
    the repo is skipped too, so a symlink into the repo is no way in.
    """
    if path_env is None:
        path_env = os.environ.get("PATH", os.defpath)
    if names is None:
        names = _git_names()
    repo = _real(root)
    if repo is None:
        return None
    folder = _current_folder()
    cwd = None if folder is None else _real(folder)
    here: Optional[str] = None if cwd is None else os.path.normcase(cwd)
    for entry in path_env.split(os.pathsep):
        if not entry or not os.path.isabs(entry):
            continue
        resolved = _real(entry)
        if resolved is None:
            continue
        if _inside(resolved, repo) or (
            here is not None and os.path.normcase(resolved) == here
        ):
            continue
        for name in names:
            candidate = os.path.join(entry, name)
            if not os.path.isfile(candidate):
                continue
            if os.name != "nt" and not os.access(candidate, os.X_OK):
                continue
            real = _real(candidate)
            if real is None or _inside(real, repo):
                continue
            return candidate
    return None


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
    """`{"remotes": [{"name", "host"}]}`, sorted by name; the URL is never kept.

    With no `git`, or outside a repo, the list is empty and `reason` says why.
    """
    root = _real(os.fspath(repo))
    git = None if root is None else _find_git(root)
    if root is None or git is None:
        return {"remotes": [], "reason": "no-git"}
    names = _git(git, root, "remote")
    if names is None:
        return {"remotes": [], "reason": "not-a-repo"}
    found = []
    for name in sorted({line.strip() for line in names.splitlines() if line.strip()}):
        url = _git(git, root, "remote", "get-url", name) or ""
        found.append({"name": name, "host": parse_host(url)})
    return {"remotes": found}


# --- command line -----------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description="Read a GitApp config or the remotes.")
    commands = parser.add_subparsers(dest="command")
    reading = commands.add_parser(
        "files", help="a GitApp config and the files it matches"
    )
    reading.add_argument("--repo", default=".")
    reading.add_argument("--file", required=True)
    remote = commands.add_parser("remote", help="the host of each git remote")
    remote.add_argument("--repo", default=".")
    args = parser.parse_args()
    if args.command is None:
        fail("usage")
    if not os.path.isdir(args.repo):
        fail("repo is not a folder")
    if args.command == "remote":
        ok(remotes(args.repo))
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
