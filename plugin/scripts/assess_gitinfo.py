"""What a repo's `.git` files say: remotes, host status, default branch, branches, last fetch.

Everything is read from files (`config`, `HEAD`, `packed-refs`, `refs/remotes/`
and `FETCH_HEAD`), in the `.git` folder or in the folder a `.git` file points
to (a worktree or a submodule). No git program is run and nothing is fetched.
A remote's address is reduced to its host: the path, the port and any user or
token in the address are dropped and never reach the result.

Standard library only; no network access; nothing is written.
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Pattern, Set, Tuple, Union

import assess_files

MAX_TEXT_BYTES = 8 * 1024 * 1024
MAX_REF_FILES = 20000
POINTER_MAX_BYTES = 4096
FETCH_HEAD = "FETCH_HEAD"
TRANSLATIONS_PREFIX = "translations_"
UNIQUE_ID_PLACEHOLDER = "<br_unique_id>"
UNIQUE_ID_PATTERN = "[0-9a-f]{10}"

# The one list of supported git hosts and their service names. A name starting
# with `*.` matches any sub-domain of the rest, not the bare domain.
SUPPORTED_HOSTS: Dict[str, str] = {
    "github.com": "GitHub",
    "gitlab.com": "GitLab",
    "bitbucket.org": "Bitbucket",
    "dev.azure.com": "Azure DevOps",
    "ssh.dev.azure.com": "Azure DevOps",
    "vs-ssh.visualstudio.com": "Azure DevOps",
    "*.visualstudio.com": "Azure DevOps",
}

# Public hosts GitApp does not serve.
UNSUPPORTED_HOSTS = ("codeberg.org", "gitea.com", "git.sr.ht", "sourceforge.net")

_SCHEME_URL = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*)://(.*)$", re.DOTALL)
_SCP_URL = re.compile(r"^(?:[^@/\s]+@)?([^:/\s@]+):(?!//)")
_HOST_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9._\-]*[a-z0-9])?$")
_HOST_V6 = re.compile(r"^[0-9a-f:.]+$")
_DIGITS = re.compile(r"^[0-9]+$")
_HASH = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
_SECTION = re.compile(r'^\[\s*([A-Za-z0-9.\-]+)(?:\s+"((?:[^"\\]|\\.)*)")?\s*\](.*)$')
_KEY = re.compile(r"^([A-Za-z][A-Za-z0-9\-]*)\s*(?:=(.*))?$", re.DOTALL)

PathLike = Union[str, "os.PathLike[str]"]


# --- hosts ---------------------------------------------------------------------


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


def host_info(host: Optional[str]) -> Dict[str, Any]:
    """`host_status`, `service` and `supported` for a host (or `None`, no host).

    `supported` hosts are in the table above; `unsupported` hosts are the
    listed public ones, and a remote with no host; anything else is `unknown`
    (`supported` is `None` there: only the developer can say).
    """
    if host is None:
        return {"host_status": "unsupported", "service": None, "supported": False}
    service = SUPPORTED_HOSTS.get(host)
    if service is None:
        for name, label in SUPPORTED_HOSTS.items():
            if name.startswith("*.") and host.endswith(name[1:]) and host != name[2:]:
                service = label
                break
    if service is not None:
        return {"host_status": "supported", "service": service, "supported": True}
    if host in UNSUPPORTED_HOSTS:
        return {"host_status": "unsupported", "service": None, "supported": False}
    return {"host_status": "unknown", "service": None, "supported": None}


# --- files ---------------------------------------------------------------------


def _read(path: str) -> Optional[str]:
    """A small regular file as text, or `None` (missing, too big, not a file)."""
    try:
        if os.path.getsize(path) > MAX_TEXT_BYTES or not os.path.isfile(path):
            return None
        with open(path, "rb") as handle:
            data = handle.read(MAX_TEXT_BYTES + 1)
    except OSError:
        return None
    return data.decode("utf-8-sig", errors="replace")


def _safe_ref(name: str) -> bool:
    """True for a ref name that stays inside the refs folder when joined to it."""
    if not name or name.startswith("/") or name.endswith("/"):
        return False
    if "\\" in name or ":" in name or "\x00" in name:
        return False
    return all(part not in ("", ".", "..") for part in name.split("/"))


def _git_dirs(root: str) -> Optional[Tuple[str, str]]:
    """`(git dir, common dir)` for a repo root, or `None` when it is not a repo.

    `.git` is a folder, or a file whose first line is `gitdir: <path>` (a
    worktree or a submodule). A worktree's folder names the shared one in
    `commondir`; that holds the config, the packed refs and the remote refs.
    """
    dotgit = os.path.join(root, ".git")
    if os.path.isdir(dotgit):
        return dotgit, dotgit
    if not os.path.isfile(dotgit):
        return None
    try:
        with open(dotgit, "rb") as handle:
            first = handle.read(POINTER_MAX_BYTES).decode("utf-8", "replace")
    except OSError:
        return None
    line = first.splitlines()[0].strip() if first.strip() else ""
    if not line.startswith("gitdir:"):
        return None
    target = line[len("gitdir:") :].strip()
    if not target:
        return None
    gitdir = os.path.normpath(os.path.join(root, target))
    if not os.path.isdir(gitdir):
        return None
    common = gitdir
    pointer = _read(os.path.join(gitdir, "commondir"))
    if pointer and pointer.strip():
        candidate = os.path.normpath(
            os.path.join(gitdir, pointer.strip().splitlines()[0])
        )
        if os.path.isdir(candidate):
            common = candidate
    return gitdir, common


# --- .git/config -------------------------------------------------------------------


def _logical_lines(text: str) -> List[str]:
    """Config lines, a trailing backslash joining a line to the next."""
    lines: List[str] = []
    pending = ""
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw.endswith("\\") and not raw.endswith("\\\\"):
            pending += raw[:-1]
            continue
        lines.append(pending + raw)
        pending = ""
    if pending:
        lines.append(pending)
    return lines


_ESCAPES = {"n": "\n", "t": "\t", "b": "\b", "\\": "\\", '"': '"'}


def _value(raw: str) -> str:
    """A config value: quotes removed, escapes read, an unquoted `#` or `;` ends it."""
    out: List[str] = []
    quoted = False
    index = 0
    while index < len(raw):
        char = raw[index]
        if char == "\\" and index + 1 < len(raw):
            out.append(_ESCAPES.get(raw[index + 1], raw[index + 1]))
            index += 2
            continue
        if char == '"':
            quoted = not quoted
        elif not quoted and char in "#;":
            break
        else:
            out.append(char)
        index += 1
    return "".join(out).strip()


def _remote_urls(text: str) -> Dict[str, Optional[str]]:
    """Remote name to its first `url`, in file order; `None` for a remote with no url.

    Section names and keys are case-insensitive, the remote name is not. Only
    `[remote "<name>"]` sections are read, and nothing is included from other
    files.
    """
    remotes: Dict[str, Optional[str]] = {}
    current: Optional[str] = None
    for line in _logical_lines(text):
        stripped = line.strip()
        if not stripped or stripped[0] in "#;":
            continue
        if stripped.startswith("["):
            header = _SECTION.match(stripped)
            if not header:
                current = None
                continue
            section, sub, rest = (
                header.group(1).lower(),
                header.group(2),
                header.group(3),
            )
            if section == "remote" and sub is not None:
                current = re.sub(r"\\(.)", r"\1", sub)
                remotes.setdefault(current, None)
            else:
                current = None
            stripped = rest.strip()
            if not stripped or stripped[0] in "#;":
                continue
        if current is None:
            continue
        key = _KEY.match(stripped)
        if not key or key.group(1).lower() != "url" or key.group(2) is None:
            continue
        value = _value(key.group(2))
        if value and remotes.get(current) is None:
            remotes[current] = value
    return remotes


# --- refs ----------------------------------------------------------------------------


def _packed_refs(common: str) -> List[str]:
    """The ref names listed in `packed-refs`."""
    text = _read(os.path.join(common, "packed-refs")) or ""
    names: List[str] = []
    for line in text.splitlines():
        if not line or line[0] in "#^":
            continue
        _hash, _space, name = line.partition(" ")
        if name.strip():
            names.append(name.strip())
    return names


def _packed_ref_hash(common: str, ref: str) -> Optional[str]:
    text = _read(os.path.join(common, "packed-refs")) or ""
    for line in text.splitlines():
        value, _space, name = line.partition(" ")
        if name.strip() == ref and _HASH.match(value):
            return value
    return None


def _loose_ref(folder: str, ref: str) -> Optional[str]:
    if not _safe_ref(ref):
        return None
    text = _read(os.path.join(folder, *ref.split("/")))
    return text.strip() if text is not None else None


def _head(gitdir: str, common: str) -> Optional[str]:
    """The commit `HEAD` points to, or `None` (unborn branch, odd content)."""
    text = _read(os.path.join(gitdir, "HEAD"))
    content = text.strip() if text else ""
    if _HASH.match(content):
        return content
    if not content.startswith("ref:"):
        return None
    ref = content[len("ref:") :].strip()
    for folder in (gitdir, common):
        value = _loose_ref(folder, ref)
        if value and _HASH.match(value):
            return value
    return _packed_ref_hash(common, ref) if _safe_ref(ref) else None


def _remote_branches(common: str) -> Set[str]:
    """Full names of the remote-tracking refs, loose and packed."""
    names: Set[str] = set()
    base = os.path.join(common, "refs", "remotes")
    seen = 0
    for folder, subdirs, files in os.walk(base, followlinks=False):
        subdirs.sort()
        for name in files:
            seen += 1
            if seen > MAX_REF_FILES:
                break
            rel = os.path.relpath(os.path.join(folder, name), base)
            # a name that is not UTF-8 shows U+FFFD, so the output can be encoded
            names.add(assess_files.shown("refs/remotes/" + rel.replace(os.sep, "/")))
        if seen > MAX_REF_FILES:
            break
    for name in _packed_refs(common):
        if name.startswith("refs/remotes/") and _safe_ref(name):
            names.add(name)
    return names


def _split_remote_ref(ref: str, remote_names: List[str]) -> Optional[Tuple[str, str]]:
    """`(remote, branch)` for `refs/remotes/<remote>/<branch>`, or `None`."""
    tail = ref[len("refs/remotes/") :]
    known = [n for n in remote_names if tail.startswith(n + "/")]
    if known:
        remote = max(known, key=len)
        return remote, tail[len(remote) + 1 :]
    remote, slash, branch = tail.partition("/")
    return (remote, branch) if slash and remote and branch else None


def _default_branch(common: str, remote: str) -> Optional[str]:
    prefix = f"refs/remotes/{remote}/"
    value = _loose_ref(common, prefix + "HEAD")
    if not value or not value.startswith("ref:"):
        return None
    target = value[len("ref:") :].strip()
    if not target.startswith(prefix) or not _safe_ref(target):
        return None
    return target[len(prefix) :]


def _pattern(name: str) -> Optional[Pattern[str]]:
    """A `pr_branch_name` as a regex: the unique id placeholder, the rest literal."""
    if not name.strip():
        return None
    parts = name.split(UNIQUE_ID_PLACEHOLDER)
    return re.compile(UNIQUE_ID_PATTERN.join(re.escape(p) for p in parts))


def _as_of(gitdir: str, common: str) -> Optional[str]:
    newest: Optional[float] = None
    for folder in {gitdir, common}:
        path = os.path.join(folder, FETCH_HEAD)
        try:
            if os.path.isfile(path):
                mtime = os.stat(path).st_mtime
                newest = mtime if newest is None else max(newest, mtime)
        except OSError:
            continue
    if newest is None:
        return None
    try:
        moment = datetime.fromtimestamp(newest, timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


# --- the reader ----------------------------------------------------------------------


def _choose(remotes: List[Dict[str, Any]]) -> Optional[str]:
    """The remote used: `origin`, the only one, else a supported host, then an unknown one."""
    if not remotes:
        return None
    names = [r["name"] for r in remotes]
    if "origin" in names:
        return "origin"
    if len(remotes) == 1:
        return str(names[0])
    for status in ("supported", "unknown"):
        for entry in remotes:
            if entry["host_status"] == status:
                return str(entry["name"])
    return str(names[0])


def read_git(
    repo: PathLike,
    gitapp_found: bool = False,
    pr_branch_names: Iterable[str] = (),
) -> Dict[str, Any]:
    """Read the git facts of the repo at `repo` from its `.git` files.

    `gitapp_found` says a GitApp config was found in the repo; only then are
    translation branches listed: remote-tracking branches that start with
    `translations_` or match one of `pr_branch_names` (each may hold
    `<br_unique_id>`). Returns `git`, `head`, `remotes` (name, `url_host`,
    `service`, `host_status`, `supported`), `remote` (the name used),
    `default_branch`, `gitapp_branches` (`as_of` and `branches`) and `flags`
    (`no-git`, `no-remote`, `remote-unsupported-host`, `remote-unknown-host`).
    """
    result: Dict[str, Any] = {
        "git": False,
        "head": None,
        "remotes": [],
        "remote": None,
        "default_branch": None,
        "gitapp_branches": {"as_of": None, "branches": []},
        "flags": ["no-git"],
    }
    dirs = _git_dirs(os.fspath(repo))
    if dirs is None:
        return result
    gitdir, common = dirs

    urls = _remote_urls(_read(os.path.join(common, "config")) or "")
    remotes: List[Dict[str, Any]] = []
    for name, url in urls.items():
        host = parse_host(url) if url else None
        remotes.append({"name": name, "url_host": host, **host_info(host)})
    used = _choose(remotes)

    flags: List[str] = []
    if used is None:
        flags.append("no-remote")
    else:
        status = next(r["host_status"] for r in remotes if r["name"] == used)
        if status == "unsupported":
            flags.append("remote-unsupported-host")
        elif status == "unknown":
            flags.append("remote-unknown-host")

    branches: List[Dict[str, str]] = []
    if gitapp_found:
        patterns = [p for p in (_pattern(n) for n in pr_branch_names) if p is not None]
        found: Set[Tuple[str, str]] = set()
        for ref in _remote_branches(common):
            parts = _split_remote_ref(ref, list(urls))
            if parts is None or parts[1] == "HEAD" or parts[1].endswith(".lock"):
                continue
            remote, branch = parts
            if branch.startswith(TRANSLATIONS_PREFIX) or any(
                p.fullmatch(branch) for p in patterns
            ):
                found.add((remote, branch))
        branches = [{"remote": r, "name": b} for r, b in sorted(found)]

    result.update(
        {
            "git": True,
            "head": _head(gitdir, common),
            "remotes": remotes,
            "remote": used,
            "default_branch": _default_branch(common, used) if used else None,
            "gitapp_branches": {"as_of": _as_of(gitdir, common), "branches": branches},
            "flags": flags,
        }
    )
    return result
