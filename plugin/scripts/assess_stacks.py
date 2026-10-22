"""Apps, stacks, monorepos and i18n frameworks of a repo, from its manifests.

`detect(repo, files)` takes the repo folder and the repo-relative in-scope paths
(from `assess_files.list_files`). It finds the apps (one per manifest folder,
workspaces and nested manifests resolved), the stacks of each, and the i18n
framework each uses. Manifests are read as text, through `textfile`, and parsed
with the `json` module or line by line; nothing is executed and nothing is
written. A manifest that cannot be read or parsed is skipped.

Standard library only; no network access; no subprocess.
"""

from __future__ import annotations

import functools
import json
import os
import re
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Set, Tuple, Union

import assess_files
import textfile
from language_codes import LANGUAGE_CODES

MAX_MANIFEST_BYTES = assess_files.MAX_FILE_BYTES
MAX_SOURCE_BYTES = 256 * 1024
MAX_SETTINGS_FILES = 20
# `package-lock.json` is the one file read past MAX_MANIFEST_BYTES.
MAX_LOCK_BYTES = 32 * 1024 * 1024
# A version or range from a manifest is repository text: longer is not one.
MAX_VERSION_TEXT = 40
MAX_EVIDENCE = 5
# Repository text that reaches a result (package and folder names) is cut to
# this many characters, and a path to MAX_PATH_TEXT.
MAX_NAME_TEXT = 80
MAX_PATH_TEXT = 120
# Workspace patterns come from repository files: only the first MAX_PATTERNS of
# a file count, and a pattern longer than MAX_PATTERN_LENGTH is ignored.
MAX_PATTERNS = 100
MAX_PATTERN_LENGTH = 200

STACK_ORDER = (
    "javascript",
    "typescript",
    "react",
    "angular",
    "vue",
    "svelte",
    "nextjs",
    "nuxt",
    "remix",
    "astro",
    "react-native",
    "python",
    "django",
    "flask",
    "fastapi",
    "android",
    "ios",
    "flutter",
    "rails",
    "other",
)
MOBILE_STACKS = ("android", "ios", "react-native", "flutter")
SERVER_RENDERED_STACKS = ("nextjs", "nuxt", "remix", "astro")

# Frameworks in the order they are listed when several match.
FRAMEWORK_ORDER = (
    "i18next",
    "react-intl",
    "vue-i18n",
    "angular-i18n",
    "ngx-translate",
    "lingui",
    "svelte-i18n",
    "next-intl",
    "typesafe-i18n",
    "polyglot",
    "django-gettext",
    "flask-babel",
    "babel",
    "gettext",
    "android-resources",
    "apple-strings",
    "rails-i18n",
    "flutter-intl",
)
# The frameworks whose source strings can be wrapped for the developer.
WRAPPING_LIST = ("i18next", "react-intl", "vue-i18n", "angular-i18n", "django-gettext")

NPM_SECTIONS = (
    "dependencies",
    "devDependencies",
    "peerDependencies",
    "optionalDependencies",
)
PYTHON_FILES = ("pyproject.toml", "setup.py", "setup.cfg", "Pipfile", "manage.py")
OTHER_FILES = ("composer.json", "go.mod", "pom.xml")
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
    "_locales",
)
LOCALE_EXTENSIONS = (
    ".json",
    ".yml",
    ".yaml",
    ".po",
    ".pot",
    ".xlf",
    ".xliff",
    ".properties",
    ".strings",
    ".stringsdict",
    ".xcstrings",
    ".arb",
    ".resx",
)
APPLE_STRINGS_EXTENSIONS = (".strings", ".stringsdict", ".xcstrings")
LOCALE_WORDS = re.compile(r"i18n|intl|l10n|locale|translat")

# A framework that depends on others absorbs them: their names leave the list
# of detected frameworks, their evidence lines stay under the absorbing one.
ABSORBED = {"flask-babel": ("babel", "gettext"), "django-gettext": ("gettext",)}
# Folders that belong to a mobile app, never apps of their own.
PLATFORM_FOLDERS = {
    "react-native": ("android", "ios"),
    "flutter": (
        "android",
        "ios",
        ".android",
        ".ios",
        "macos",
        "web",
        "windows",
        "linux",
    ),
}

# A dependency that is a Native SDK package: a setup, never a framework.
NATIVE_PREFIXES = ("@transifex/", "transifex")

_PO_PATH = re.compile(r"(?:^|/)locale/[^/]+/LC_MESSAGES/[^/]+\.po$")
_ANDROID_VALUES = re.compile(
    r"(?:^|/)res/values[^/]*/(?:strings|plurals|arrays)[^/]*\.xml$"
)
_RAILS_LOCALES = re.compile(r"(?:^|/)config/locales/.+\.ya?ml$")
_ANDROID_PLUGIN = re.compile(r"com\.android\.(?:application|library)")
_PLUGIN_END = re.compile(r"[;}\n]|\b(?:id|alias)\b")
_APPLY_FALSE = re.compile(r"\bapply\s*\(?\s*false\b")
_REQUIREMENT_NAME = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")
_URL_START = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*://|(?:git|hg|svn|bzr)\+)")
_SECTION = re.compile(r"^\[\[?([^\]]+)\]\]?")
_USE_I18N = re.compile(r"\bUSE_I18N\s*=\s*True\b")
# A version a lock file or an installed package states: three numbers and an
# optional short pre-release tag, nothing else.
_VERSION = re.compile(r"([0-9]{1,4})\.[0-9]{1,6}\.[0-9]{1,6}(?:-[0-9A-Za-z.]{1,20})?")
# A range that names one major: `X`, `X.y.z`, `X.x`, `^X...`, `~X...`.
_RANGE_ONE = re.compile(
    r"[\^~]?([0-9]{1,4})(?:\.(?:[0-9]{1,6}|[xX*])){0,2}(?:-[0-9A-Za-z.]{1,20})?"
)
# `>=X... <X+1`: the upper bound is the next major.
_RANGE_BOUNDS = re.compile(
    r">=[ \t]{0,3}([0-9]{1,4}(?:\.(?:[0-9]{1,6}|[xX*])){0,2}(?:-[0-9A-Za-z.]{1,20})?)"
    r"[ \t]{1,3}<[ \t]{0,3}([0-9]{1,4})(?:\.0){0,2}"
)
# Only ASCII spaces and tabs are trimmed from a range.
_TRIM = " \t"
_GEM = re.compile(r"""^\s*gem\s+["']([^"']+)["']""")
# What may follow a language in a name such as `pt-br`, `zh_Hans` or `es-419`: a region
# (two letters in any case, or three digits) or a script (capitalised, like `Latn`).
REGION_OR_SCRIPT = re.compile(r"[A-Za-z]{2}|[0-9]{3}|[A-Z][a-z]{3}")
_NAME_PARTS = re.compile(r"[-_]")

Deps = Dict[str, Dict[str, str]]


def _read(
    repo: Union[str, "os.PathLike[str]"], rel: str, limit: int = MAX_MANIFEST_BYTES
) -> Optional[str]:
    """The text of the repo file `rel`, or None when it cannot be read or is too large."""
    try:
        path = textfile.guard_path(repo, rel, written=False)
        if os.path.getsize(path) > limit:
            return None
        text, _encoding = textfile.read_text(path)
    except (OSError, ValueError, RuntimeError):
        return None
    return text


def _join(folder: str, name: str) -> str:
    return name if folder == "." else folder + "/" + name


def _parent(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path else "."


# dependency readers


def _py_name(text: str) -> Optional[str]:
    """The normalised package name at the start of a requirement string."""
    match = _REQUIREMENT_NAME.match(text.strip())
    if match is None:
        return None
    return re.sub(r"[-_.]+", "-", match.group(1)).lower()


def _npm_deps(data: Any) -> List[str]:
    names: List[str] = []
    if isinstance(data, dict):
        for section in NPM_SECTIONS:
            block = data.get(section)
            if isinstance(block, dict):
                names.extend(name for name in block if isinstance(name, str))
    return names


def _requirements_deps(text: str) -> List[str]:
    names: List[str] = []
    for raw in text.splitlines():
        line = re.split(r"(?:^|\s)#", raw, maxsplit=1)[0].strip()
        if not line or line[0] in "-./\\" or _URL_START.match(line):
            continue
        name = _py_name(line)
        if name:
            names.append(name)
    return names


def _scan_toml_line(line: str) -> Tuple[List[str], bool]:
    """The quoted strings of a line, and whether a `]` closes the list outside them."""
    found: List[str] = []
    quote = ""
    current: List[str] = []
    index = 0
    while index < len(line):
        char = line[index]
        if quote:
            if char == "\\" and quote == '"' and index + 1 < len(line):
                current.append(line[index + 1])
                index += 2
                continue
            if char == quote:
                found.append("".join(current))
                current = []
                quote = ""
            else:
                current.append(char)
        elif char in "\"'":
            quote = char
        elif char == "#":
            break
        elif char == "]":
            return found, True
        index += 1
    return found, False


def _pyproject_deps(text: str) -> List[str]:
    names: List[str] = []
    section = ""
    in_list = False
    for raw in text.splitlines():
        line = raw.strip()
        if in_list:
            strings, closed = _scan_toml_line(line)
            names.extend(n for n in map(_py_name, strings) if n)
            in_list = not closed
            continue
        if not line or line.startswith("#"):
            continue
        header = _SECTION.match(line)
        if header:
            section = header.group(1).strip()
            continue
        if section == "project":
            match = re.match(r"^dependencies\s*=\s*\[(.*)$", line)
            if match:
                strings, closed = _scan_toml_line(match.group(1))
                names.extend(n for n in map(_py_name, strings) if n)
                in_list = not closed
        elif section == "tool.poetry.dependencies":
            match = re.match(r"""^["']?([A-Za-z0-9][A-Za-z0-9._-]*)["']?\s*=""", line)
            if match:
                name = _py_name(match.group(1))
                if name and name != "python":
                    names.append(name)
    return names


def _pipfile_deps(text: str) -> List[str]:
    names: List[str] = []
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        header = _SECTION.match(line)
        if header:
            section = header.group(1).strip()
            continue
        if section == "packages":
            match = re.match(r"""^["']?([A-Za-z0-9][A-Za-z0-9._-]*)["']?\s*=""", line)
            if match:
                name = _py_name(match.group(1))
                if name:
                    names.append(name)
    return names


def _gem_deps(text: str) -> List[str]:
    return [m.group(1) for m in map(_GEM.match, text.splitlines()) if m]


def _pubspec(text: str) -> Tuple[List[str], bool]:
    """Dependency names of a `pubspec.yaml`, and whether it has a top-level `flutter:` key."""
    names: List[str] = []
    in_block = False
    indent: Optional[int] = None
    has_flutter_key = False
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if not raw[0].isspace():
            in_block = bool(re.match(r"^(?:dependencies|dev_dependencies)\s*:", raw))
            indent = None
            if re.match(r"^flutter\s*:", raw):
                has_flutter_key = True
            continue
        if in_block:
            depth = len(raw) - len(raw.lstrip())
            if indent is None:
                indent = depth
            match = re.match(r"^\s+([A-Za-z0-9_]+)\s*:", raw)
            if match and depth == indent:
                names.append(match.group(1))
    return names, has_flutter_key


# workspaces


def _pnpm_packages(text: str) -> List[str]:
    patterns: List[str] = []
    in_packages = False
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if re.match(r"^packages\s*:", raw):
            in_packages = True
            continue
        if in_packages:
            match = re.match(r"""^\s*-\s*["']?([^"'#\s]+)["']?""", raw)
            if match:
                patterns.append(match.group(1))
            elif not raw[0].isspace() and not raw.startswith("-"):
                in_packages = False
    return _cap_patterns(patterns)


def _applies_android(text: str) -> bool:
    """Whether a Gradle build file applies an Android plugin.

    A declaration with `apply false` (a root build that only pins the plugin
    version for its modules) does not count.
    """
    for match in _ANDROID_PLUGIN.finditer(text):
        end = _PLUGIN_END.search(text, match.end())
        rest = text[match.end() : end.start() if end else len(text)]
        if not _APPLY_FALSE.search(rest):
            return True
    return False


def _gradle_includes(text: str) -> List[str]:
    names: List[str] = []
    joined: List[str] = []
    carry = ""
    for raw in text.splitlines():
        line = carry + raw
        carry = ""
        if line.rstrip().endswith(","):
            carry = line
            continue
        joined.append(line)
    for line in joined:
        match = re.match(r"^\s*include\b\s*\(?(.*)$", line)
        if match:
            for name in re.findall(r"""["']([^"']+)["']""", match.group(1)):
                names.append(name.strip(":").replace(":", "/"))
    return _cap_patterns(names)


def _workspace_patterns(value: Any) -> List[str]:
    if isinstance(value, dict):
        value = value.get("packages")
    if isinstance(value, list):
        return _cap_patterns([item for item in value if isinstance(item, str)])
    return []


def _cap_patterns(patterns: List[str]) -> List[str]:
    """The first MAX_PATTERNS patterns of a file, without the over-long ones."""
    return [p for p in patterns[:MAX_PATTERNS] if len(p) <= MAX_PATTERN_LENGTH]


def _relative(pattern: str) -> str:
    """A workspace pattern without surrounding spaces or leading `./`."""
    text = pattern.strip()
    while text.startswith("./"):
        text = text[2:]
    return text


def _glob(pattern: str) -> List[str]:
    """The path segments of a workspace pattern."""
    return _relative(pattern).strip("/").split("/")


def _segment_match(pattern: str, text: str) -> bool:
    """One path segment against `*` (any run) and `?` (one character).

    Two pointers with one resume point, so it never backtracks more than
    len(pattern) * len(text) steps.
    """
    p = t = 0
    star = -1
    mark = 0
    while t < len(text):
        if p < len(pattern) and pattern[p] == "*":
            star = p
            mark = t
            p += 1
        elif p < len(pattern) and pattern[p] in ("?", text[t]):
            p += 1
            t += 1
        elif star >= 0:
            p = star + 1
            mark += 1
            t = mark
        else:
            return False
    while p < len(pattern) and pattern[p] == "*":
        p += 1
    return p == len(pattern)


def _match_glob(pattern: str, path: str) -> bool:
    """Whether a folder path matches a workspace pattern.

    A segment `**` stands for zero or more folders; `*` and `?` stay inside one
    folder name. The match is a table over (pattern segment, path segment), so
    its cost is polynomial for any pattern.
    """
    segments = _glob(pattern)
    parts = path.split("/")
    width = len(parts)
    below = [False] * width + [True]
    for segment in reversed(segments):
        here = [False] * (width + 1)
        if segment == "**":
            here[width] = below[width]
            for j in range(width - 1, -1, -1):
                here[j] = below[j] or here[j + 1]
        else:
            for j in range(width):
                here[j] = below[j + 1] and _segment_match(segment, parts[j])
        below = here
    return below[0]


def _clean(text: str, limit: int = MAX_NAME_TEXT) -> str:
    """Repository text made safe to show: control characters become spaces,
    whitespace is collapsed and the result is cut to `limit` characters."""
    spaced = "".join(ch if ch.isprintable() else " " for ch in text)
    return " ".join(spaced.split())[:limit].strip()


def _line(file: str, label: str) -> str:
    """An evidence line `<file>: <label>` with both parts sanitised."""
    return f"{_clean(file, MAX_PATH_TEXT)}: {_clean(label)}"


def _folders(files: Iterable[str]) -> Set[str]:
    folders: Set[str] = set()
    for path in files:
        parts = path.split("/")[:-1]
        for end in range(1, len(parts) + 1):
            folders.add("/".join(parts[:end]))
    return folders


# candidates


class _Group:
    """One manifest folder, or several merged into one app."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.signals: Set[str] = set()
        self.deps: Deps = {"npm": {}, "py": {}, "gem": {}, "dart": {}}
        self.workspace = False
        self.members: List[str] = []

    def add_deps(self, kind: str, names: Iterable[str], file: str) -> None:
        for name in names:
            self.deps[kind].setdefault(name, file)

    def merge(self, other: "_Group") -> None:
        self.signals |= other.signals
        for kind, found in other.deps.items():
            for name, file in found.items():
                self.deps[kind].setdefault(name, file)

    def stacks(self) -> List[str]:
        found: Set[str] = set()
        npm = self.deps["npm"]
        py = self.deps["py"]
        if "js" in self.signals:
            found.add("javascript")
            if "ts" in self.signals:
                found.add("typescript")
        if "react" in npm:
            found.add("react")
        if "@angular/core" in npm:
            found.add("angular")
        if "vue" in npm:
            found.add("vue")
        if "svelte" in npm or "@sveltejs/kit" in npm:
            found.add("svelte")
        if "next" in npm:
            found.add("nextjs")
        if "nuxt" in npm:
            found.add("nuxt")
        if any(name.startswith("@remix-run/") for name in npm):
            found.add("remix")
        if "astro" in npm:
            found.add("astro")
        if "react-native" in npm or "expo" in npm:
            found.add("react-native")
        if "python" in self.signals:
            found.add("python")
            if "django" in py or "django-manage" in self.signals:
                found.add("django")
            if "flask" in py:
                found.add("flask")
            if "fastapi" in py:
                found.add("fastapi")
        for signal in ("android", "ios", "flutter", "rails", "other"):
            if signal in self.signals:
                found.add(signal)
        return [name for name in STACK_ORDER if name in found]


def _scan(repo: Union[str, "os.PathLike[str]"], paths: List[str]) -> Dict[str, _Group]:
    """One group per folder holding an app marker, with its signals and dependencies."""
    names = set(paths)
    groups: Dict[str, _Group] = {}
    workspaces: Dict[str, List[str]] = {}

    def group(folder: str) -> _Group:
        return groups.setdefault(folder, _Group(folder))

    for path in paths:
        folder = _parent(path)
        base = path.rsplit("/", 1)[-1]
        if base == "package.json":
            current = group(folder)
            current.signals.add("js")
            text = _read(repo, path)
            data: Any = None
            if text is not None:
                try:
                    data = json.loads(text)
                except (ValueError, RecursionError):
                    data = None
            current.add_deps("npm", _npm_deps(data), path)
            if isinstance(data, dict) and data.get("workspaces"):
                workspaces.setdefault(folder, []).extend(
                    _workspace_patterns(data["workspaces"])
                )
            if _join(folder, "tsconfig.json") in names:
                current.signals.add("ts")
        elif base in PYTHON_FILES or (
            base.startswith("requirements") and base.endswith(".txt")
        ):
            current = group(folder)
            current.signals.add("python")
            text = _read(repo, path)
            if text is None:
                continue
            if base.startswith("requirements"):
                current.add_deps("py", _requirements_deps(text), path)
            elif base == "pyproject.toml":
                current.add_deps("py", _pyproject_deps(text), path)
            elif base == "Pipfile":
                current.add_deps("py", _pipfile_deps(text), path)
            elif base == "manage.py" and re.search(r"django", text, re.IGNORECASE):
                current.signals.add("django-manage")
        elif base in ("build.gradle", "build.gradle.kts"):
            text = _read(repo, path)
            if text is not None and _applies_android(text):
                group(folder).signals.add("android")
        elif base in ("settings.gradle", "settings.gradle.kts"):
            text = _read(repo, path)
            includes = _gradle_includes(text) if text is not None else []
            if len(includes) >= 2:
                workspaces.setdefault(folder, []).extend(includes)
        elif base == "pnpm-workspace.yaml":
            text = _read(repo, path)
            workspaces.setdefault(folder, []).extend(
                _pnpm_packages(text) if text else []
            )
        elif base == "lerna.json":
            text = _read(repo, path)
            listed: List[str] = []
            if text is not None:
                try:
                    listed = _workspace_patterns(json.loads(text))
                except (ValueError, RecursionError):
                    listed = []
            workspaces.setdefault(folder, []).extend(listed or ["packages/*"])
        elif base in ("nx.json", "turbo.json"):
            workspaces.setdefault(folder, [])
        elif base in ("Package.swift", "Podfile"):
            group(folder).signals.add("ios")
        elif base == "pubspec.yaml":
            current = group(folder)
            text = _read(repo, path)
            dart, has_key = _pubspec(text) if text is not None else ([], False)
            current.add_deps("dart", dart, path)
            current.signals.add("flutter" if has_key or "flutter" in dart else "other")
        elif base == "Gemfile":
            current = group(folder)
            text = _read(repo, path)
            gems = _gem_deps(text) if text is not None else []
            current.add_deps("gem", gems, path)
            current.signals.add("rails" if "rails" in gems else "other")
        elif base in OTHER_FILES or base.endswith(".csproj"):
            group(folder).signals.add("other")
        if tuple(path.split("/")[-3:]) == ("src", "main", "AndroidManifest.xml"):
            group("/".join(path.split("/")[:-3]) or ".").signals.add("android")
        parts = path.split("/")
        for index, part in enumerate(parts[:-1]):
            if part.endswith(".xcodeproj"):
                group("/".join(parts[:index]) or ".").signals.add("ios")
                break
    for folder, patterns in workspaces.items():
        if folder in groups:
            groups[folder].workspace = True
            relative = [_relative(p) for p in patterns]
            groups[folder].members = [
                _join(folder, p) for p in relative if p and not p.startswith("!")
            ]
    return groups


def _unique_id(path: str, taken: Set[str]) -> str:
    base = "root" if path == "." else _clean(path.rsplit("/", 1)[-1]) or "app"
    name = base
    count = 2
    while name in taken:
        name = f"{base}-{count}"
        count += 1
    taken.add(name)
    return name


def _owner(paths: Iterable[str], file: str) -> Optional[str]:
    """The longest folder of `paths` that holds `file`."""
    best: Optional[str] = None
    for path in paths:
        if path == "." or file.startswith(path + "/"):
            if best is None or len(path) > len(best) or best == ".":
                best = path
    return best


@functools.lru_cache(maxsize=4)
def _language_index(codes: FrozenSet[str]) -> Dict[str, List[str]]:
    """The language codes grouped by their name with `-` and `_` equal and case ignored."""
    index: Dict[str, List[str]] = {}
    for code in codes:
        index.setdefault(_blind(code), []).append(code)
    return index


def _blind(name: str) -> str:
    return name.replace("-", "_").lower()


def match_language(name: str) -> Optional[str]:
    """The language code a name stands for, in the list's own spelling, or None.

    An exact match on the name as written wins. Otherwise `-` and `_` count as
    equal and case is ignored, and the match is used only when exactly one code
    fits (`pt-BR` gives `pt_BR`, `az@arab` gives `az@Arab`); two or more fit
    gives no match.
    """
    if name in LANGUAGE_CODES:
        return name
    found = _language_index(LANGUAGE_CODES).get(_blind(name), [])
    return found[0] if len(found) == 1 else None


def split_language(name: str) -> Optional[str]:
    """The language of a name split into language plus region or script, or None.

    Only the language part is looked up; the region or script must have the shape
    of one (`fr-CA`, `sr-Latn`, `es-419`) but is not checked against the list.
    """
    parts = _NAME_PARTS.split(name)
    if len(parts) > 1 and all(REGION_OR_SCRIPT.fullmatch(part) for part in parts[1:]):
        return match_language(parts[0])
    return None


def name_language(name: str) -> Optional[str]:
    """The list code a name stands for, whole first, else split; None when none.

    Whole means the name matches a listed code exactly, or with `-` and `_` equal
    and case ignored when exactly one code fits. The result is always a listed code.
    """
    return match_language(name) or split_language(name)


def stem_segments(stem: str, delimiters: str, whole: bool = True) -> List[str]:
    """A file stem and its `.<lang>` / `_<lang>` suffixes, longest first."""
    starts = [i + 1 for i, char in enumerate(stem) if char in delimiters]
    if whole:
        starts.insert(0, 0)
    return [stem[start:] for start in starts if stem[start:]]


def _has_language_name(base: str) -> bool:
    """Whether a file name holds a language code as its stem or as a `.<lang>` / `_<lang>` suffix."""
    stem, ext = os.path.splitext(base)
    if ext.lower() not in LOCALE_EXTENSIONS:
        return False
    return any(name_language(segment) for segment in stem_segments(stem, "._"))


def _is_signal_file(rel: str) -> bool:
    """Whether a path (relative to an app folder) is a locale file.

    This is the single place that decides it.
    """
    base = rel.rsplit("/", 1)[-1]
    ext = os.path.splitext(base)[1].lower()
    return (
        _is_locale_file(rel)
        or _has_language_name(base)
        or bool(_ANDROID_VALUES.search(rel))
        or ext in APPLE_STRINGS_EXTENSIONS
        or bool(_RAILS_LOCALES.search(rel))
        or bool(_PO_PATH.search(rel))
        or ext == ".arb"
        or base == "l10n.yaml"
    )


def _has_signal(group: _Group, files: List[str]) -> bool:
    """Whether a manifest folder shows localization: a framework dependency or locale files."""
    deps = group.deps
    if (
        any(_js_framework(name) for name in deps["npm"])
        or any(_py_framework(name) for name in deps["py"])
        or "rails-i18n" in deps["gem"]
        or "flutter_localizations" in deps["dart"]
    ):
        return True
    prefix = "" if group.path == "." else group.path + "/"
    return any(
        _is_signal_file(path[len(prefix) :])
        for path in files
        if path.startswith(prefix)
    )


def _in_platform_folder(path: str, seen: Iterable[_Group]) -> bool:
    """Whether `path` is inside a platform folder of a React Native or Flutter folder.

    `seen` are the manifest folders already looked at, merged ones included: a
    React Native folder that merged into another app still owns its `android`
    and `ios` folders.
    """
    for app in seen:
        stacks = app.stacks()
        for stack, folders in PLATFORM_FOLDERS.items():
            if stack not in stacks:
                continue
            for folder in folders:
                if path == _join(app.path, folder) or path.startswith(
                    _join(app.path, folder) + "/"
                ):
                    return True
    return False


def _declared_members(groups: Dict[str, _Group]) -> Set[str]:
    """The manifest folders that a workspace root lists as members."""
    declared: Set[str] = set()
    for group in groups.values():
        if not group.workspace:
            continue
        declared.update(
            path
            for path in groups
            if path != group.path
            and any(_match_glob(member, path) for member in group.members)
        )
    return declared


def _resolve(repo: Union[str, "os.PathLike[str]"], files: List[str]) -> List[_Group]:
    """The groups that are apps: workspaces and nested manifests resolved.

    A nested manifest is its own app only with a localization signal; a declared
    workspace member needs one too, unless nothing in the repo has one (then the
    members are the candidate apps). Platform folders of a React Native or
    Flutter app are part of it. Anything else joins the enclosing app.
    """
    groups = _scan(repo, files)
    if not groups:
        return [_Group(".")]
    order = sorted(groups, key=lambda p: (0 if p == "." else p.count("/") + 1, p))
    signal = {path: _has_signal(groups[path], files) for path in order}
    localized = any(signal.values())
    members = _declared_members(groups)
    target_of: Dict[str, _Group] = {}
    apps: List[_Group] = []
    seen: List[_Group] = []
    for path in order:
        current = groups[path]
        ancestor = _owner([p for p in order if p != path], path + "/x")
        seen_before = list(seen)
        seen.append(current)
        if ancestor is not None:
            outer = target_of[ancestor]
            if _in_platform_folder(path, seen_before):
                target_of[path] = outer
                continue
            if not (signal[path] or (path in members and not localized)):
                outer.merge(current)
                target_of[path] = outer
                continue
        target_of[path] = current
        apps.append(current)
    return _drop_workspace_roots(apps, target_of, files)


def _drop_workspace_roots(
    apps: List[_Group], target_of: Dict[str, _Group], files: List[str]
) -> List[_Group]:
    """Remove a workspace root that holds no code of its own outside its members.

    A file belongs to the app its folder resolved to, so code in a folder merged
    into the root counts as the root's own.
    """
    folders = _folders(files)
    kept: List[_Group] = []
    for app in apps:
        if not app.workspace:
            kept.append(app)
            continue
        inside = [
            other
            for other in apps
            if other is not app
            and (app.path == "." or other.path.startswith(app.path + "/"))
        ]
        if not inside:
            kept.append(app)
            continue
        member_folders = [
            f for f in folders if any(_match_glob(m, f) for m in app.members)
        ]
        own = False
        for file in assess_files.code_files(files, app.path):
            holder = _owner(target_of, file)
            if holder is None or target_of[holder] is not app:
                continue
            if any(file.startswith(member + "/") for member in member_folders):
                continue
            own = True
            break
        if own:
            kept.append(app)
    return kept


# frameworks


def _js_framework(name: str) -> Optional[str]:
    if name in ("i18next", "react-i18next", "next-i18next") or name.startswith(
        "i18next-"
    ):
        return "i18next"
    if name in ("react-intl", "@formatjs/intl"):
        return "react-intl"
    if name == "vue-i18n":
        return "vue-i18n"
    if name == "@angular/localize":
        return "angular-i18n"
    if name == "@ngx-translate/core":
        return "ngx-translate"
    if name.startswith("@lingui/"):
        return "lingui"
    if name in ("svelte-i18n", "next-intl", "typesafe-i18n"):
        return name
    if name in ("node-polyglot", "polyglot"):
        return "polyglot"
    return None


def _py_framework(name: str) -> Optional[str]:
    if name in ("flask-babel", "flask-babelex"):
        return "flask-babel"
    if name in ("babel", "gettext"):
        return name
    return None


def _is_locale_file(path: str) -> bool:
    parts = path.split("/")
    return (
        any(part in LOCALE_FOLDERS for part in parts[:-1])
        and os.path.splitext(parts[-1])[1].lower() in LOCALE_EXTENSIONS
    )


def _django_signals(
    repo: Union[str, "os.PathLike[str]"], files: List[str]
) -> List[str]:
    """Evidence lines for Django's own translation setup in the app's files."""
    found: List[str] = []
    seen: Set[str] = set()
    settings = [
        f
        for f in files
        if f.endswith(".py")
        and (
            f.rsplit("/", 1)[-1].startswith("settings")
            or "settings" in f.split("/")[:-1]
        )
    ][:MAX_SETTINGS_FILES]
    for path in settings:
        text = _read(repo, path, MAX_SOURCE_BYTES)
        if text is None:
            continue
        if "use" not in seen and _USE_I18N.search(text):
            seen.add("use")
            found.append(_line(path, "USE_I18N = True"))
        if "middleware" not in seen and "LocaleMiddleware" in text:
            seen.add("middleware")
            found.append(_line(path, "LocaleMiddleware"))
    for path in files:
        if _PO_PATH.search(path):
            found.append(_line(path, "locale file"))
            break
    return found


def _cap_evidence(groups: List[List[str]], limit: int = MAX_EVIDENCE) -> List[str]:
    """At most `limit` lines. Within the cap, all lines in framework order;
    beyond it, one line per framework in turn, so every framework is shown."""
    if sum(len(group) for group in groups) <= limit:
        return [line for group in groups for line in group]
    picked: List[str] = []
    for rank in range(limit):
        for group in groups:
            if rank < len(group) and len(picked) < limit:
                picked.append(group[rank])
    return picked


def _framework(
    repo: Union[str, "os.PathLike[str]"],
    stacks: List[str],
    deps: Deps,
    files: List[str],
) -> Dict[str, Any]:
    # Names and paths come from the repository: every evidence line goes through
    # `_line`, so no raw repository text reaches a result.
    matched: Dict[str, List[str]] = {}
    # Whether the app uses the ICU plugin for i18next is read from the
    # dependencies themselves (exact name), never from the evidence lines, which
    # are capped and sanitised.
    icu_plugin = "i18next-icu" in deps["npm"]

    def add(name: str, line: str) -> None:
        matched.setdefault(name, []).append(line)

    for name, file in deps["npm"].items():
        found = _js_framework(name)
        if found:
            add(found, _line(file, name))
    for name, file in deps["py"].items():
        found = _py_framework(name)
        if found:
            add(found, _line(file, name))
    if "django" in stacks:
        for line in _django_signals(repo, files):
            add("django-gettext", line)
    if "android" in stacks:
        for path in files:
            if _ANDROID_VALUES.search(path):
                add("android-resources", _line(path, "locale file"))
                break
    if "ios" in stacks:
        for path in files:
            if os.path.splitext(path)[1].lower() in APPLE_STRINGS_EXTENSIONS:
                add("apple-strings", _line(path, "locale file"))
                break
    if "rails" in stacks:
        if "rails-i18n" in deps["gem"]:
            add("rails-i18n", _line(deps["gem"]["rails-i18n"], "rails-i18n"))
        for path in files:
            if _RAILS_LOCALES.search(path):
                add("rails-i18n", _line(path, "locale file"))
                break
    if "flutter" in stacks:
        if "flutter_localizations" in deps["dart"]:
            file = deps["dart"]["flutter_localizations"]
            add("flutter-intl", _line(file, "flutter_localizations"))
        for path in files:
            if path.rsplit("/", 1)[-1] == "l10n.yaml" or path.endswith(".arb"):
                add("flutter-intl", _line(path, "locale file"))
                break
    for absorber, absorbed in ABSORBED.items():
        if absorber not in matched:
            continue
        for name in absorbed:
            matched[absorber].extend(matched.pop(name, []))
    names = [name for name in FRAMEWORK_ORDER if name in matched]
    if names:
        # Evidence order: the ICU plugin line first when there is one, then up
        # to MAX_EVIDENCE - 1 of the other lines, all in framework order while
        # they fit, otherwise one line per framework in turn. At most
        # MAX_EVIDENCE lines in total, the ICU line included.
        pinned: List[str] = []
        if icu_plugin and "i18next" in matched:
            icu_line = _line(deps["npm"]["i18next-icu"], "i18next-icu")
            if icu_line in matched["i18next"]:
                matched["i18next"].remove(icu_line)
                pinned.append(icu_line)
        evidence = pinned + _cap_evidence(
            [matched[name] for name in names], MAX_EVIDENCE - len(pinned)
        )
        return {
            "status": "known" if len(names) == 1 else "ambiguous",
            "names": names,
            "evidence": evidence,
            "icu_plugin": icu_plugin and "i18next" in names,
            "wrapping_list": len(names) == 1 and names[0] in WRAPPING_LIST,
        }
    hints: List[str] = []
    for kind in ("npm", "py", "gem", "dart"):
        for name, file in deps[kind].items():
            lowered = name.lower()
            if lowered.startswith(NATIVE_PREFIXES):
                continue
            if LOCALE_WORDS.search(lowered):
                hints.append(_line(file, name))
    locale_hint: List[str] = []
    for path in files:
        if _is_locale_file(path):
            locale_hint.append(_line(path, "locale file"))
            break
    if locale_hint and len(hints) >= MAX_EVIDENCE:
        # With enough dependency hints the cap would drop the locale-file line:
        # keep it, first.
        evidence = (locale_hint + hints)[:MAX_EVIDENCE]
    else:
        evidence = (hints + locale_hint)[:MAX_EVIDENCE]
    return {
        "status": "unknown" if evidence else "none",
        "names": [],
        "evidence": evidence,
        "icu_plugin": False,
        "wrapping_list": False,
    }


# public


def assign_files(
    apps: Iterable[Dict[str, Any]], files: Iterable[str]
) -> Dict[str, List[str]]:
    """Give each file to its innermost app: the one with the longest path holding it.

    Returns `{app id: sorted paths}` with a key for every app. A file under no
    app (when the repo root is not an app) is left out.
    """
    paths = {app["path"]: app["id"] for app in apps}
    owned: Dict[str, List[str]] = {app_id: [] for app_id in paths.values()}
    for file in sorted(files):
        folder = _owner(paths, file)
        if folder is not None:
            owned[paths[folder]].append(file)
    return owned


def detect(
    repo: Union[str, "os.PathLike[str]"], files: Iterable[str]
) -> Dict[str, Any]:
    """Find the apps of a repo and their stacks and frameworks.

    `files` are the repo-relative in-scope paths with `/` separators. Returns
    `{"apps", "flags", "dependencies"}`. Each app has `id`, `path`, `stacks`,
    `mobile`, `server_rendered` and `framework` (`status`, `names`, `evidence`,
    `icu_plugin`, `wrapping_list`). `flags` may hold `monorepo`, `framework-unknown` and
    `framework-ambiguous`. `dependencies` maps an app id to `{package name:
    manifest path}`, for the modules that read setups from the same manifests.
    Those names are raw repository text: they are for lookups, and must not be
    echoed into a summary or a message.
    """
    paths = sorted(set(files))
    groups = sorted(_resolve(repo, paths), key=lambda g: (g.path != ".", g.path))
    taken: Set[str] = set()
    apps: List[Dict[str, Any]] = []
    deps_by_id: Dict[str, Dict[str, str]] = {}
    built: List[Tuple[_Group, Dict[str, Any]]] = []
    for group in groups:
        stacks = group.stacks()
        app: Dict[str, Any] = {
            "id": _unique_id(group.path, taken),
            "path": group.path,
            "stacks": stacks,
            "mobile": any(s in MOBILE_STACKS for s in stacks),
            "server_rendered": any(s in SERVER_RENDERED_STACKS for s in stacks)
            or ("svelte" in stacks and "@sveltejs/kit" in group.deps["npm"]),
        }
        apps.append(app)
        built.append((group, app))
    owned = assign_files(apps, paths)
    flags: List[str] = []
    if len(apps) > 1:
        flags.append("monorepo")
    statuses: Set[str] = set()
    for group, app in built:
        app["framework"] = _framework(repo, app["stacks"], group.deps, owned[app["id"]])
        statuses.add(app["framework"]["status"])
        merged: Dict[str, str] = {}
        for kind in ("npm", "py", "gem", "dart"):
            for name, file in group.deps[kind].items():
                merged.setdefault(name, file)
        deps_by_id[app["id"]] = merged
    for status in ("unknown", "ambiguous"):
        if status in statuses:
            flags.append(f"framework-{status}")
    return {"apps": apps, "flags": flags, "dependencies": deps_by_id}


# Angular major


def _lock_version(lock: Any, key: str) -> Optional[str]:
    """The version of `@angular/core` that a parsed `package-lock.json` states.

    Looks at `packages[key]`, then `packages["node_modules/@angular/core"]`,
    then the version 1 `dependencies["@angular/core"]`.
    """
    if not isinstance(lock, dict):
        return None
    packages = lock.get("packages")
    if isinstance(packages, dict):
        for name in (key, "node_modules/@angular/core"):
            item = packages.get(name)
            version = item.get("version") if isinstance(item, dict) else None
            if isinstance(version, str) and _VERSION.fullmatch(version):
                return version
    dependencies = lock.get("dependencies")
    if isinstance(dependencies, dict):
        item = dependencies.get("@angular/core")
        version = item.get("version") if isinstance(item, dict) else None
        if isinstance(version, str) and _VERSION.fullmatch(version):
            return version
    return None


def _range_version(spec: Any) -> Optional[str]:
    """The version text of a range that names one major, else None.

    Accepts `X`, `X.y.z`, `X.x`, `^X...`, `~X...` and `>=X... <X+1`; the text
    returned is the range without its operator. A tag, a URL, a path,
    `workspace:` or a range over several majors names none.
    """
    if not isinstance(spec, str) or len(spec) > 2 * MAX_VERSION_TEXT:
        return None
    text = spec.strip(_TRIM)
    if len(text) > MAX_VERSION_TEXT:
        return None
    if _RANGE_ONE.fullmatch(text):
        return text.lstrip("^~")
    bounds = _RANGE_BOUNDS.fullmatch(text)
    if bounds:
        low = bounds.group(1)
        if int(bounds.group(2)) == int(re.match(r"[0-9]+", low).group()) + 1:  # type: ignore[union-attr]
            return low
    return None


def _major(version: str) -> int:
    return int(re.match(r"[0-9]+", version).group())  # type: ignore[union-attr]


def _read_json(repo: Union[str, "os.PathLike[str]"], rel: str, limit: int) -> Any:
    text = _read(repo, rel, limit)
    if text is None:
        return None
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def angular_major(
    repo: Union[str, "os.PathLike[str]"], app_path: str
) -> Dict[str, Any]:
    """The Angular major of the app at `app_path`, as `{"major", "version", "source"}`.

    The first source that gives one wins: the nearest `package-lock.json` (the
    app folder, then each parent up to the repo root; `source`
    `package-lock.json`), `node_modules/@angular/core/package.json` in the app
    folder or a parent (`node_modules`), then the app's own `package.json`
    when its range names one major (`package.json`). No source gives one: all
    three fields are None. Nothing is executed; other lock files are not read.
    `version` is a short checked text: a version, or the range without its
    operator.
    """
    none: Dict[str, Any] = {"major": None, "version": None, "source": None}
    folders = [app_path] if app_path not in ("", ".") else ["."]
    while folders[-1] != ".":
        folders.append(_parent(folders[-1]))
    if any(part == ".." for part in app_path.split("/")):
        return none

    def found(version: str, source: str) -> Dict[str, Any]:
        return {"major": _major(version), "version": version, "source": source}

    for folder in folders:
        lock_file = _join(folder, "package-lock.json")
        try:
            exists = os.path.isfile(textfile.guard_path(repo, lock_file, written=False))
        except (OSError, ValueError, RuntimeError):
            exists = False
        if not exists:
            continue
        if app_path in ("", "."):
            below = ""
        else:
            below = app_path if folder == "." else app_path[len(folder) :]
            below = below.strip("/")
        key = "node_modules/@angular/core"
        if below:
            key = f"{below}/{key}"
        version = _lock_version(_read_json(repo, lock_file, MAX_LOCK_BYTES), key)
        if version is not None:
            return found(version, "package-lock.json")
        break
    for folder in folders:
        core = _join(folder, "node_modules/@angular/core/package.json")
        data = _read_json(repo, core, MAX_MANIFEST_BYTES)
        version = data.get("version") if isinstance(data, dict) else None
        if isinstance(version, str) and _VERSION.fullmatch(version):
            return found(version, "node_modules")
        if data is not None:
            break
    manifest = _read_json(repo, _join(folders[0], "package.json"), MAX_MANIFEST_BYTES)
    if isinstance(manifest, dict):
        for section in NPM_SECTIONS:
            deps = manifest.get(section)
            if isinstance(deps, dict) and "@angular/core" in deps:
                version = _range_version(deps["@angular/core"])
                if version is not None:
                    return found(version, "package.json")
                break
    return none
