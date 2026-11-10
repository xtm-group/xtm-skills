"""The fake `txjs-cli` (the Transifex Native JavaScript CLI) of the eval runs.

`npx_main.py` runs it for `npx --no txjs-cli <args>`. It models only what the
eval cases run and prints the real CLI's lines for a non-terminal:

- `push <pattern> --fake`: parses nothing, prints the found count of the
  strings in `records/fake-native.json`, with or without credentials, and
  changes no state;
- `push <pattern>`: adds those strings to the stub state's resource that
  `fake-native.json` names, and prints the real lines without counts;
- `pull --locale <code> --folder <dir>`: writes `<dir>/<code>.json` from the
  stub state;
- without both `TRANSIFEX_TOKEN` and `TRANSIFEX_SECRET`, push and pull print
  the real credentials-missing lines and exit 0.

`--no-color` is accepted and ignored: the fake never prints colour. Anything
else, `push --dry-run` (the real one uploads) included, exits 2 as unsupported,
which fails the case. Credentials are read for presence only and never
recorded. Dev tooling; never shipped.
"""

from __future__ import annotations

import datetime
import io
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

TOOLS = Path(__file__).resolve().parents[2]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from evals import stubstate  # noqa: E402
from evals.fakes import records  # noqa: E402

__all__ = ["Unsupported", "main"]

PREFIX = "txjs-cli (eval fake): "
EXTENSIONS = (".js", ".jsx", ".ts", ".tsx", ".html", ".vue", ".pug", ".ejs")
PARSING = "Parsing all files to detect translatable content..."
PUSH_OPTIONS = {"--fake", "--no-color"}
PULL_OPTIONS = {
    "-l": "locale",
    "--locale": "locale",
    "-f": "folder",
    "--folder": "folder",
}


class Unsupported(Exception):
    """Something the fake does not model."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _Out:
    def __init__(self) -> None:
        self.lines: List[str] = []

    def out(self, text: str) -> None:
        sys.stdout.write(text + "\n")
        self.lines.append(text)

    def err(self, text: str) -> None:
        sys.stderr.write(text + "\n")
        self.lines.append(text)


def _credentials() -> Dict[str, bool]:
    return {
        "token": bool(os.environ.get("TRANSIFEX_TOKEN")),
        "secret": bool(os.environ.get("TRANSIFEX_SECRET")),
    }


def _settings(folder: Path) -> Dict[str, Any]:
    try:
        data = json.loads((folder / "fake-native.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise Unsupported("fake-native.json is missing or invalid") from err
    if not isinstance(data, dict):
        raise Unsupported("fake-native.json is not an object")
    return data


def _push_args(args: Sequence[str]) -> Tuple[str, bool]:
    """The pattern and whether `--fake` is set."""
    pattern: List[str] = []
    fake = False
    for arg in args:
        if arg == "--fake":
            fake = True
        elif arg in PUSH_OPTIONS:
            continue
        elif arg.startswith("-"):
            raise Unsupported(f"push option {arg.partition('=')[0]}")
        else:
            pattern.append(arg)
    if len(pattern) != 1:
        raise Unsupported("push needs exactly one pattern")
    return pattern[0], fake


def _pull_args(args: Sequence[str]) -> Tuple[str, str]:
    """The locale and the folder: each given once."""
    found: Dict[str, str] = {}
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg == "--no-color":
            continue
        name, eq, given = arg.partition("=")
        dest = PULL_OPTIONS.get(name)
        if dest is None:
            raise Unsupported(f"pull argument {name}")
        if dest in found:
            raise Unsupported(f"pull option {name} given twice")
        if eq and not given:
            raise Unsupported(f"pull option {name} has an empty value")
        if not eq:
            if index >= len(args):
                raise Unsupported(f"pull option {name} needs a value")
            given = args[index]
            index += 1
        found[dest] = given
    if "locale" not in found or "folder" not in found:
        raise Unsupported("pull needs --locale and --folder")
    return found["locale"], found["folder"]


def _count_files(pattern: str) -> int:
    path = Path(pattern)
    if path.is_file():
        return 1
    if path.is_dir():
        found = [
            p
            for p in path.rglob("*")
            if p.suffix in EXTENSIONS and "node_modules" not in p.parts
        ]
        return len(found)
    if path.is_absolute():
        raise Unsupported("an absolute push pattern")
    files = {
        p for option in _braces(pattern) for p in Path().glob(option) if p.is_file()
    }
    return len(files)


def _braces(pattern: str) -> List[str]:
    """The patterns a `{a,b}` group stands for, one level at a time."""
    start = pattern.find("{")
    if start < 0:
        return [pattern]
    depth = 0
    cuts = [start]
    for index in range(start, len(pattern)):
        char = pattern[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                cuts.append(index)
                break
        elif char == "," and depth == 1:
            cuts.append(index)
    else:
        return [pattern]
    head, tail = pattern[:start], pattern[cuts[-1] + 1 :]
    return [
        expanded
        for first, last in zip(cuts, cuts[1:])
        for expanded in _braces(head + pattern[first + 1 : last] + tail)
    ]


def _strings(settings: Dict[str, Any]) -> List[Dict[str, str]]:
    value = settings.get("strings")
    if not isinstance(value, list):
        raise Unsupported("fake-native.json has no strings")
    return value


def _found(pattern: str, settings: Dict[str, Any], out: _Out) -> None:
    out.out(PARSING)
    out.out(
        f"✓ Processed {_count_files(pattern)} file(s) and found "
        f"{len(_strings(settings))} translatable phrases."
    )


def _missing(what: str, out: _Out) -> None:
    out.out(f"✘ Cannot {what}, credentials are missing.")
    out.out("Tip: Set TRANSIFEX_TOKEN and TRANSIFEX_SECRET environment variables")


def _resource(state: Dict[str, Any], settings: Dict[str, Any]) -> Dict[str, Any]:
    org, _, project = str(settings.get("project", "")).partition("/")
    for found_org in state.get("organizations", []):
        if found_org.get("slug") != org:
            continue
        for found_project in found_org.get("projects", []):
            if found_project.get("slug") != project:
                continue
            for resource in found_project.get("resources", []):
                if resource.get("slug") == settings.get("resource"):
                    result: Dict[str, Any] = resource
                    return result
    raise Unsupported(f"no resource {settings.get('resource')} in {org}/{project}")


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _push(
    args: Sequence[str], folder: Path, settings: Dict[str, Any], out: _Out
) -> Tuple[int, bool]:
    """Returns the exit code and whether the run wrote."""
    pattern, fake = _push_args(args)
    if fake:
        _found(pattern, settings, out)
        return 0, False
    creds = _credentials()
    if not (creds["token"] and creds["secret"]):
        _missing("push content", out)
        return 0, False
    state_file = folder / "state.json"
    state = json.loads(state_file.read_text(encoding="utf-8"))
    resource = _resource(state, settings)
    held = {entry["key"]: entry for entry in resource.setdefault("strings", [])}
    now = _now()
    for item in _strings(settings):
        entry = held.get(item["key"])
        if entry is None:
            entry = {"key": item["key"], "translations": {}}
            resource["strings"].append(entry)
            held[item["key"]] = entry
        if entry.get("source") != item["text"]:
            entry["source"] = item["text"]
            entry["updated"] = now
    stubstate.write(state_file, state)
    out.out(PARSING)
    out.out("Uploading content to Transifex... Success")
    out.out("✓ Successfully pushed strings to Transifex:")
    return 0, True


def _pull(
    args: Sequence[str],
    folder: Path,
    settings: Dict[str, Any],
    out: _Out,
    files: List[str],
) -> Tuple[int, bool]:
    locale, target = _pull_args(args)
    creds = _credentials()
    if not (creds["token"] and creds["secret"]):
        _missing("pull content", out)
        return 0, False
    if not Path(target).is_dir():
        raise Unsupported("pull into a folder that does not exist")
    state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    pulled = {
        entry["key"]: {"string": entry["translations"][locale]["text"]}
        for entry in _resource(state, settings).get("strings", [])
        if locale in entry.get("translations", {})
    }
    # the bytes of `JSON.stringify`: minified, raw UTF-8, no final newline
    data = json.dumps(pulled, separators=(",", ":"), ensure_ascii=False)
    (Path(target) / f"{locale}.json").write_bytes(data.encode("utf-8"))
    written = Path(os.path.relpath(Path(target) / f"{locale}.json"))
    files.append(
        written.as_posix() if ".." not in written.parts else str(written.resolve())
    )
    out.out(f"Pulling content for {locale} locale (1 of 1)... Done")
    return 0, True


def _run(
    args: Sequence[str], folder: Path, out: _Out, files: List[str]
) -> Tuple[int, bool]:
    if not args or args[0] not in ("push", "pull"):
        raise Unsupported(f"command {args[0] if args else '(none)'}")
    settings = _settings(folder)
    if args[0] == "push":
        return _push(args[1:], folder, settings, out)
    return _pull(args[1:], folder, settings, out, files)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        # UTF-8 as the real CLI prints it (its marks), not the locale's code page
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    try:
        folder = records.records_dir()
    except RuntimeError as err:
        sys.stderr.write(f"{PREFIX}{err}\n")
        return 3
    out = _Out()
    files: List[str] = []
    write = True
    reason: Optional[str] = None
    try:
        code, write = _run(args, folder, out, files)
    except Unsupported as err:
        reason = err.reason
        out.err(f"{PREFIX}unsupported {reason}")
        code = 2
    except Exception as err:  # noqa: BLE001 - a crash must still leave a record
        out.err(f"{PREFIX}failed: {type(err).__name__}: {err}")
        code = 1
    try:
        records.append(
            "txjs-cli",
            ["txjs-cli", *args],
            write=write,
            unsupported=reason is not None,
            unsupported_reason=reason,
            exit=code,
            credentials=_credentials(),
            output=[line[:200] for line in out.lines[:40]],
            files=files,
        )
    except OSError as err:
        sys.stderr.write(f"{PREFIX}the call could not be recorded: {err}\n")
        return 3
    return code


if __name__ == "__main__":
    sys.exit(main())
