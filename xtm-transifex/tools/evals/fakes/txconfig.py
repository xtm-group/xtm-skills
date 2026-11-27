"""`.tx/config` and `.transifexrc` for the fake `tx`.

`load(start)` finds `.tx/config` in `start` or a parent folder, as the real CLI
does, and reads the keys the fake supports: `[main] host`, and per resource
section `file_filter`, `source_file`, `source_lang`, `type` (`KEYVALUEJSON`
only), `minimum_perc` and `resource_name`. Any other key or file type raises
`Unsupported`. A value ends at its first `#` or `;` and loses one pair of
quotes, as in the real CLI's INI reader. `token_status` finds the API token
like the real CLI: the `.transifexrc` section named after the host, which also
needs a `rest_hostname`, with `TX_TOKEN` in place of its token.
A file that isn't INI, isn't UTF-8 or has a `minimum_perc` that isn't a number
raises `Unreadable`.
`select` resolves `-r` ids and `add` writes the section `tx add` adds. Dev
tooling; never shipped.
"""

from __future__ import annotations

import configparser
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence

__all__ = [
    "ArgumentError",
    "Config",
    "ConfigError",
    "Resource",
    "Unreadable",
    "Unsupported",
    "add",
    "load",
    "select",
    "token_status",
]

MAIN_KEYS = ("host",)
RESOURCE_KEYS = (
    "file_filter",
    "source_file",
    "source_lang",
    "type",
    "minimum_perc",
    "resource_name",
)
FILE_TYPES = ("KEYVALUEJSON",)
SECTION_RE = re.compile(r"^o:([^:]+):p:([^:]+):r:([^:]+)$")


class Unsupported(Exception):
    """Something the fake doesn't model; `reason` names it."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ConfigError(Exception):
    """The configuration can't be loaded; `kind` is missing, no-main or no-host."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class ArgumentError(Exception):
    """An argument the real CLI rejects."""


class Unreadable(Exception):
    """`.tx/config` exists but can't be read; the message says why."""


@dataclass
class Resource:
    organization: str
    project: str
    slug: str
    file_filter: str
    source_file: str
    source_lang: Optional[str]
    type: str
    minimum_perc: int
    resource_name: Optional[str]

    @property
    def label(self) -> str:
        """`<project>.<resource>`, the name the real CLI prints."""
        return f"{self.project}.{self.slug}"


@dataclass
class Config:
    root: Path
    host: str
    resources: List[Resource]


def _find(start: Path) -> Optional[Path]:
    for folder in [start, *start.parents]:
        candidate = folder / ".tx" / "config"
        if candidate.is_file():
            return candidate
    return None


def _parser() -> configparser.RawConfigParser:
    parser = configparser.RawConfigParser(strict=False, interpolation=None)
    parser.optionxform = str  # type: ignore[assignment,method-assign]
    return parser


def _section(parser: configparser.RawConfigParser, name: str) -> Dict[str, str]:
    """A section's values as the CLI reads them: cut at `#` or `;`, unquoted."""
    values: Dict[str, str] = {}
    for key, raw in parser.items(name):
        value = re.split("[#;]", raw, maxsplit=1)[0].strip()
        quote = value[:1]
        if quote in ("'", '"') and value.endswith(quote) and value.count(quote) == 2:
            value = value[1:-1]
        values[key] = value
    return values


def _minimum_perc(value: str) -> int:
    try:
        return int(value or 0)
    except ValueError as err:
        raise Unreadable(f"minimum_perc {value!r} is not a number") from err


def _resource(name: str, keys: Mapping[str, str]) -> Resource:
    match = SECTION_RE.match(name)
    if match is None:
        raise Unsupported(f".tx/config section {name}")
    for key in keys:
        if key not in RESOURCE_KEYS:
            raise Unsupported(f".tx/config key {key}")
    file_type = keys.get("type", "")
    if file_type not in FILE_TYPES:
        raise Unsupported(f"file type {file_type}")
    return Resource(
        organization=match.group(1),
        project=match.group(2),
        slug=match.group(3),
        file_filter=keys.get("file_filter", ""),
        source_file=keys.get("source_file", ""),
        source_lang=keys.get("source_lang") or None,
        type=file_type,
        minimum_perc=_minimum_perc(keys.get("minimum_perc", "")),
        resource_name=keys.get("resource_name") or None,
    )


def load(start: Path) -> Config:
    path = _find(Path(start).resolve())
    if path is None:
        raise ConfigError("missing")
    parser = _parser()
    try:
        parser.read_string(path.read_text(encoding="utf-8"))
    except (configparser.Error, UnicodeDecodeError) as err:
        raise Unreadable(f".tx/config can't be read: {err}") from err
    if not parser.has_section("main"):
        raise ConfigError("no-main")
    main = _section(parser, "main")
    for key in main:
        if key not in MAIN_KEYS:
            raise Unsupported(f".tx/config key {key}")
    host = main.get("host", "")
    if not host:
        raise ConfigError("no-host")
    resources = [
        _resource(name, _section(parser, name))
        for name in parser.sections()
        if name != "main"
    ]
    return Config(root=path.parent.parent, host=host, resources=resources)


def select(config: Config, ids: Sequence[str]) -> List[Resource]:
    """The resources `-r` names as `<project>.<resource>`, `*` matching any text;
    all for none."""
    if not ids:
        return list(config.resources)
    chosen: List[Resource] = []
    for value in ids:
        pattern = re.escape(value).replace(r"\*", ".*")
        found = [r for r in config.resources if re.fullmatch(pattern, r.label)]
        if not found:
            raise ArgumentError(f"resource {value} is not in .tx/config")
        chosen.extend(r for r in found if r not in chosen)
    return chosen


def _host_section(home: Path, host: str) -> Optional[Dict[str, str]]:
    rc = Path(home) / ".transifexrc"
    if not rc.is_file():
        return None
    parser = _parser()
    try:
        parser.read_string(rc.read_text(encoding="utf-8"))
    except (configparser.Error, UnicodeDecodeError):
        return None
    return _section(parser, host) if parser.has_section(host) else None


def token_status(env: Mapping[str, str], home: Path, host: str) -> str:
    """`set`, `empty` (the host section lacks a token or a `rest_hostname`) or
    `missing` (no host section and no `TX_TOKEN`: the real CLI then prompts)."""
    section = _host_section(home, host)
    if section is None:
        return "set" if env.get("TX_TOKEN") else "missing"
    if not section.get("rest_hostname"):
        return "empty"
    return "set" if env.get("TX_TOKEN") or section.get("token") else "empty"


def add(
    repo: Path,
    source_file: str,
    organization: str,
    project: str,
    resource: str,
    file_filter: str,
    file_type: str,
    resource_name: Optional[str],
) -> Resource:
    """Append the section `tx add` writes; the source file must exist."""
    if file_type not in FILE_TYPES:
        raise Unsupported(f"file type {file_type}")
    if not (Path(repo) / source_file).is_file():
        raise ArgumentError(f"source file {source_file} does not exist")
    config = _find(Path(repo).resolve())
    if config is None:
        raise ConfigError("missing")
    lines = [
        f"[o:{organization}:p:{project}:r:{resource}]",
        f"file_filter = {file_filter}",
        f"source_file = {source_file}",
        f"type = {file_type}",
    ]
    if resource_name:
        lines.append(f"resource_name = {resource_name}")
    text = config.read_text(encoding="utf-8")
    if text and not text.endswith("\n"):
        text += "\n"
    config.write_text(text + "\n" + "\n".join(lines) + "\n", encoding="utf-8")
    return load(Path(repo)).resources[-1]
