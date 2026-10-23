"""The handoff file: where the assessment of a repo is stored, read and paged.

The file lives outside the repo, in a per-user folder of the system temp
folder, one folder per resolved repo root. `write` replaces it atomically and
keeps the developer's stored `choices` across a refresh; `read` gives the
stored assessment back; `page` cuts one section into pages of at most 50 items
and 4096 bytes.
Paths, counts and the example only: no other content, no credential.
Standard library only; no network access.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import tempfile
import unicodedata
from typing import Any, Dict, List, Optional, Set, Tuple

import script_result
import textfile

SCHEMA = 1
FILE_NAME = "assessment.json"
PAGE_ITEMS = 50
PAGE_BYTES = script_result.MAX_BYTES
_ID_DIGITS = 16
_LONG_TEXT = 200
_ENVELOPE_NUMBER = 999999

# Sections kept inside each app, and sections of the whole assessment.
APP_SECTIONS = (
    "locale_files",
    "unmatched_locale_files",
    "code_files",
    "android_resource_files",
)
TOP_SECTIONS = (
    "apps",
    "generated_excluded",
    "skipped",
    "setups",
    "other_platforms",
    "gitapp_branches",
    "remotes",
)
SECTIONS = APP_SECTIONS + TOP_SECTIONS


def empty_choices() -> Dict[str, Any]:
    """A fresh `choices` block with every key unset."""
    return {
        "apps": None,
        "framework": {},
        "locale_pattern": {},
        "source_language": {},
        "git_host": None,
        "setup_type": None,
        "keep_config": None,
    }


class HandoffFolderError(OSError):
    """A handoff folder that is not safe to use."""


def _owner_uid(path: str) -> int:
    return os.lstat(path).st_uid


def _check_folder(folder: str) -> None:
    """Refuse an existing folder that another user could have planted or edit.

    A symlink, a folder owned by someone else, or one that is group- or
    other-writable is refused. POSIX only: skipped on Windows.
    """
    if sys.platform == "win32":
        return
    info = os.lstat(folder)
    if stat.S_ISLNK(info.st_mode):
        reason = "it is a symbolic link"
    elif _owner_uid(folder) != os.geteuid():
        reason = "it belongs to another user"
    elif info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        reason = "other users can write to it"
    else:
        return
    raise HandoffFolderError(f"handoff folder {folder} is not safe to use: {reason}")


def _check_existing(folder: str) -> bool:
    """Check `folder` when it exists; say whether it did."""
    try:
        os.lstat(folder)
    except FileNotFoundError:
        return False
    _check_folder(folder)
    return True


def _private_folder(folder: str) -> None:
    """Check `folder`, creating it (mode 0700) when it is missing."""
    if _check_existing(folder):
        return
    os.makedirs(os.path.dirname(folder), exist_ok=True)
    try:
        os.mkdir(folder, 0o700)
    except FileExistsError:
        pass
    _check_folder(folder)


def _base_name() -> str:
    """`transifex-skills-<euid>` on POSIX, where the temp folder is shared by
    all users; `transifex-skills` on Windows, where it is per user."""
    if sys.platform == "win32":
        return "transifex-skills"
    return f"transifex-skills-{os.geteuid()}"


def location(repo: str, handoff_dir: Optional[str] = None) -> str:
    """The handoff file path for `repo`.

    `<system temp>/<base>/<id>/assessment.json`, where `<base>` is
    `transifex-skills-<euid>` on POSIX and `transifex-skills` on Windows, and
    `<id>` is the first 16 hex digits of the SHA-256 of the resolved repo root.
    `handoff_dir` replaces the `<system temp>/<base>` part (used by tests).
    """
    root = unicodedata.normalize("NFC", os.path.realpath(repo))
    if sys.platform in ("darwin", "win32"):
        root = root.casefold()  # `MyRepo` and `myrepo` are one folder there
    digest = hashlib.sha256(root.encode("utf-8", "surrogatepass")).hexdigest()[
        :_ID_DIGITS
    ]
    base = handoff_dir or os.path.join(tempfile.gettempdir(), _base_name())
    return os.path.join(base, digest, FILE_NAME)


def read(repo: str, handoff_dir: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The stored assessment, or None when there is none or it can't be used."""
    path = location(repo, handoff_dir)
    try:
        folder = os.path.dirname(path)
        _check_existing(os.path.dirname(folder))
        _check_existing(folder)
        text, _ = textfile.read_text(path)
        data = json.loads(text)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return None
    return data


def write(
    repo: str, assessment: Dict[str, Any], handoff_dir: Optional[str] = None
) -> str:
    """Store `assessment` atomically and return the file path.

    The `choices` of a previous file for the same repo root are kept, minus a
    choice for an app that is gone and minus `git_host` when the unknown
    host(s) changed. The folders are created with mode 0700 and the file with
    0600. Raises OSError when the folder can't be written, and its subclass
    HandoffFolderError when an existing folder is refused (see `_check_folder`);
    an earlier file is then left as it was.
    """
    path = location(repo, handoff_dir)
    folder = os.path.dirname(path)
    _private_folder(os.path.dirname(folder))
    _private_folder(folder)
    stored = dict(assessment)
    stored["choices"] = _kept_choices(read(repo, handoff_dir), assessment)
    # ASCII escapes keep a lone surrogate (a bad name or string) writable
    text = json.dumps(stored, separators=(",", ":"))
    fd, temp = tempfile.mkstemp(prefix=".assessment-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise
    return path


def _app_ids(assessment: Dict[str, Any]) -> Set[str]:
    apps = assessment.get("apps")
    return {
        app["id"]
        for app in (apps if isinstance(apps, list) else [])
        if isinstance(app, dict) and isinstance(app.get("id"), str)
    }


def _unknown_hosts(assessment: Dict[str, Any]) -> Set[str]:
    remotes = assessment.get("remotes")
    return {
        str(remote.get("url_host"))
        for remote in (remotes if isinstance(remotes, list) else [])
        if isinstance(remote, dict) and remote.get("host_status") == "unknown"
    }


def _kept_choices(old: Optional[Dict[str, Any]], new: Dict[str, Any]) -> Dict[str, Any]:
    choices = empty_choices()
    if old is None:
        carried = new.get("choices")
        if not (isinstance(carried, dict) and _is_choices(carried)):
            return choices
        stored: Any = carried
    else:
        stored = old.get("choices")
        if not isinstance(stored, dict):
            return choices
    ids = _app_ids(new)
    for key in choices:
        if key in stored:
            choices[key] = stored[key]
    chosen = choices["apps"]
    if isinstance(chosen, list):
        left = [item for item in chosen if isinstance(item, str) and item in ids]
        choices["apps"] = left or None
    elif chosen is not None:
        choices["apps"] = None
    for key in ("framework", "locale_pattern", "source_language"):
        per_app = choices[key]
        choices[key] = (
            {app: value for app, value in per_app.items() if app in ids}
            if isinstance(per_app, dict)
            else {}
        )
    if old is not None and _unknown_hosts(old) != _unknown_hosts(new):
        choices["git_host"] = None
    return choices


def _is_choices(value: Any) -> bool:
    return isinstance(value, dict) and set(value) == set(empty_choices())


def _dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _size(value: Any) -> int:
    return len(_dumps(value).encode("utf-8", "surrogatepass"))


def _section_items(
    assessment: Dict[str, Any], section: str, app: Optional[str]
) -> List[Any]:
    if section not in SECTIONS:
        raise ValueError(f"unknown section: {section}")
    if section in APP_SECTIONS:
        apps = [a for a in assessment.get("apps") or [] if isinstance(a, dict)]
        if app is not None:
            apps = [a for a in apps if a.get("id") == app]
            if not apps:
                raise ValueError(f"unknown app: {app}")
        items: List[Any] = []
        for entry in apps:
            items.extend(entry.get(section) or [])
        return items
    if section == "gitapp_branches":
        found = assessment.get("gitapp_branches")
        branches = found.get("branches") if isinstance(found, dict) else None
        return list(branches or [])
    return list(assessment.get(section) or [])


def _shorten(value: Any) -> Any:
    """Cut every long string in `value`, so one item can't pass the byte bound."""
    if isinstance(value, str):
        return value if len(value) <= _LONG_TEXT else value[:_LONG_TEXT] + "…"
    if isinstance(value, list):
        return [_shorten(item) for item in value]
    if isinstance(value, dict):
        return {key: _shorten(item) for key, item in value.items()}
    return value


def _partition(items: List[Any], room: int) -> List[List[Any]]:
    """Greedy pages: at most 50 items and `room` bytes of serialized items."""
    pages: List[List[Any]] = []
    current: List[Any] = []
    used = 0
    for item in items:
        cost = _size(item)
        if cost > room:
            item = _shorten(item)
            cost = _size(item)
            if cost > room:
                item = {"truncated": True}
                cost = _size(item)
        extra = cost + (1 if current else 0)
        if current and (len(current) >= PAGE_ITEMS or used + extra > room):
            pages.append(current)
            current, used, extra = [], 0, cost
        current.append(item)
        used += extra
    if current:
        pages.append(current)
    return pages


def page(
    assessment: Dict[str, Any], section: str, app: Optional[str], page: int
) -> Dict[str, Any]:
    """One page (1-based) of `section`, for `app` or, without it, every app.

    A page holds at most 50 items and its JSON line at most 4096 bytes; it ends
    before the item that would pass the bound, so `pages` depends only on the
    stored assessment. A page past the end has no items. An item that alone is
    too big for a page is shortened (long strings cut), never split.
    Raises ValueError for an unknown section or app, or a page below 1.
    """
    if page < 1:
        raise ValueError("page starts at 1")
    items = _section_items(assessment, section, app)
    envelope: Dict[str, Any] = {
        "section": section,
        "app": app,
        "page": _ENVELOPE_NUMBER,
        "pages": _ENVELOPE_NUMBER,
        "total": _ENVELOPE_NUMBER,
        "items": [],
    }
    room = PAGE_BYTES - _size(envelope) - 1  # the newline
    parts: List[List[Any]] = _partition(items, room) or [[]]
    chosen: Tuple[Any, ...] = tuple(parts[page - 1]) if page <= len(parts) else ()
    return {
        "section": section,
        "app": app,
        "page": page,
        "pages": len(parts),
        "total": len(items),
        "items": list(chosen),
    }
