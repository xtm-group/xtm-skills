"""The fake `txjs-cli` (the Transifex Native JavaScript CLI) of the eval runs.

`npx_main.py` runs it for `npx --no txjs-cli <args>`. It models only what the
eval cases run and prints the real CLI's lines for a non-terminal:

- `push <pattern> --fake`: parses nothing, prints the found count of the
  strings in `records/fake-native.json` (0 when the pattern matches no file),
  with or without credentials, and changes no state;
- `push <pattern>`: adds those strings to the stub state's resource that
  `fake-native.json` names, and prints the real lines, with the count of the
  strings the resource did not hold; a pattern that matches no file prints
  `Nothing to upload.` and changes nothing;
- `pull --locale <code> --folder <dir>`: writes `<dir>/<code>.json` from the
  stub state;
- without both `TRANSIFEX_TOKEN` and `TRANSIFEX_SECRET`, push and pull print
  the real credentials-missing lines and exit 0 (recorded as a write: the
  call tried one).

`--no-color` is accepted and ignored: the fake never prints colour. Anything
else, `push --dry-run` (the real one uploads) included, exits 2 as unsupported,
which fails the case. Credentials are read for presence only and never
recorded. Dev tooling; never shipped.
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

TOOLS = Path(__file__).resolve().parents[2]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from evals import stubstate  # noqa: E402
from evals.fakes import records  # noqa: E402
from evals.fakes.tx_main import _now, _Out  # noqa: E402
from evals.fakes.txconfig import Unsupported  # noqa: E402
from evals.stubs.errors import find_project, find_resource  # noqa: E402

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


def _credentials() -> Dict[str, bool]:
    return {
        "token": bool(os.environ.get("TRANSIFEX_TOKEN")),
        "secret": bool(os.environ.get("TRANSIFEX_SECRET")),
    }


def _settings(folder: Path) -> Dict[str, Any]:
    data: Dict[str, Any] = json.loads(
        (folder / "fake-native.json").read_text(encoding="utf-8")
    )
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
        if dest == "locale" and (not given or "," in given):
            raise Unsupported(f"pull locale {given!r}")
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
    if path.anchor:  # absolute, or rooted (`/x` on Windows), which glob refuses
        raise Unsupported("an absolute push pattern")
    files = {
        p for option in _braces(pattern) for p in Path().glob(option) if p.is_file()
    }
    return len(files)


def _braces(pattern: str) -> List[str]:
    """The patterns the `{a,b}` groups stand for, innermost first."""
    group = re.search(r"\{([^{}]*)\}", pattern)
    if not group:
        return [pattern]
    head, tail = pattern[: group.start()], pattern[group.end() :]
    return [
        expanded
        for option in group.group(1).split(",")
        for expanded in _braces(head + option + tail)
    ]


def _found(pattern: str, settings: Dict[str, Any], out: _Out) -> None:
    files = _count_files(pattern)
    out.out(PARSING)
    out.out(
        f"✓ Processed {files} file(s) and found "
        f"{len(settings['strings']) if files else 0} translatable phrases."
    )


def _missing(what: str, out: _Out) -> None:
    out.out(f"✘ Cannot {what}, credentials are missing.")
    out.out("Tip: Set TRANSIFEX_TOKEN and TRANSIFEX_SECRET environment variables")


def _resource(state: Dict[str, Any], settings: Dict[str, Any]) -> Dict[str, Any]:
    org, _, project = str(settings["project"]).partition("/")
    try:
        return find_resource(find_project(state, org, project), settings["resource"])
    except LookupError:  # an unsupported call (exit 2), not a crash (exit 1)
        raise Unsupported(
            f"no resource {settings['resource']} in {org}/{project}"
        ) from None


def _push(
    args: Sequence[str], folder: Path, settings: Dict[str, Any], out: _Out
) -> Tuple[int, bool]:
    """Returns the exit code and whether the run wrote."""
    pattern, fake = _push_args(args)
    _found(pattern, settings, out)  # every push parses first, as the real one
    if fake:
        return 0, False
    if _count_files(pattern) == 0:  # checked before the credentials, as the real one
        out.out("⚠ Nothing to upload.")
        return 0, True
    creds = _credentials()
    if not (creds["token"] and creds["secret"]):
        _missing("push content", out)
        return 0, True  # an attempted push is a write, as in the fake `tx`
    state_file = folder / "state.json"
    state = json.loads(state_file.read_text(encoding="utf-8"))
    resource = _resource(state, settings)
    held = {entry["key"]: entry for entry in resource.setdefault("strings", [])}
    now = _now()
    created = updated = 0
    for item in settings["strings"]:
        entry = held.get(item["key"])
        if entry is None:
            entry = {"key": item["key"], "translations": {}}
            resource["strings"].append(entry)
            held[item["key"]] = entry
            created += 1
        elif entry.get("source") != item["text"]:
            updated += 1
        if entry.get("source") != item["text"]:
            entry["source"] = item["text"]
            entry["updated"] = now
    stubstate.write(state_file, state)
    out.out("Uploading content to Transifex... Success")
    out.out("✓ Successfully pushed strings to Transifex:")
    if created:
        out.out(f"  Created strings: {created}")
    if updated:
        out.out(f"  Updated strings: {updated}")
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
        return 0, True  # an attempted pull is a write, as in the fake `tx`
    if not Path(target).is_dir():
        raise Unsupported("pull into a folder that does not exist")
    state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    # as the real one: a key with no translation is pulled as an empty string
    pulled = {
        entry["key"]: {
            "string": entry.get("translations", {}).get(locale, {}).get("text", "")
        }
        for entry in _resource(state, settings).get("strings", [])
    }
    # the bytes of `JSON.stringify`: minified, raw UTF-8, no final newline
    data = json.dumps(pulled, separators=(",", ":"), ensure_ascii=False)
    (Path(target) / f"{locale}.json").write_bytes(data.encode("utf-8"))
    repo = Path(settings.get("repo") or Path.cwd()).resolve()
    written = (Path(target) / f"{locale}.json").resolve()
    try:
        files.append(written.relative_to(repo).as_posix())
    except ValueError:  # outside the repo copy
        files.append(str(written))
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
            output=out.capped(),
            files=files,
        )
    except OSError as err:
        sys.stderr.write(f"{PREFIX}the call could not be recorded: {err}\n")
        return 3
    return code


if __name__ == "__main__":
    sys.exit(main())
