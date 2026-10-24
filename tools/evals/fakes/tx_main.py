"""The fake `tx` CLI of the eval runs.

On the `cli` path a launcher on the run's PATH runs this file as `tx`, with
`-I -B`. It accepts only the commands and options the skills use, in their
short and long forms; anything else exits 2 as unsupported, which fails the
case. It prints the real CLI's version line, token prompt, configuration
errors and the per-resource and per-file result lines, applies push and pull
through the engine to the stub state file and the folder it runs in, and
records every call in `cli.jsonl`. While the stub state says the token is not
valid, push and pull fail each resource with the real CLI's 401 line. A pull
run outside the repo copy (`fake-tx.json`'s `repo`), as a fetch into a
temporary folder is, writes neither the repo nor Transifex, so it is recorded
as a read, with `outside_repo`.
It never reads stdin and imports no network module. Dev tooling; never
shipped.
"""

from __future__ import annotations

import datetime
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

TOOLS = Path(__file__).resolve().parents[2]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from evals import stubstate  # noqa: E402
from evals.fakes import kvjson, records, txconfig, txengine  # noqa: E402
from evals.paths import default_fake_tx_version  # noqa: E402

__all__ = ["ArgumentError", "Parsed", "Unsupported", "main", "parse_args"]

Unsupported = txconfig.Unsupported
ArgumentError = txconfig.ArgumentError

PREFIX = "tx (eval fake): "

# (short, long, destination, takes a value)
Option = Tuple[Optional[str], str, str, bool]
OPTIONS: Dict[str, List[Option]] = {
    "status": [("-r", "--resources", "resources", True)],
    "add": [
        (None, "--organization", "organization", True),
        (None, "--project", "project", True),
        (None, "--resource", "resource", True),
        (None, "--file-filter", "file_filter", True),
        (None, "--type", "type", True),
        (None, "--resource-name", "resource_name", True),
    ],
    "push": [
        ("-s", "--source", "source", False),
        ("-t", "--translation", "translation", False),
        ("-l", "--languages", "languages", True),
        ("-r", "--resources", "resources", True),
        ("-f", "--force", "force", False),
        (None, "--skip", "skip", False),
        (None, "--replace-edited-strings", "replace_edited", False),
        (None, "--keep-translations", "keep_translations", False),
    ],
    "pull": [
        ("-s", "--source", "source", False),
        ("-t", "--translations", "translation", False),
        ("-l", "--languages", "languages", True),
        ("-a", "--all", "all", False),
        ("-r", "--resources", "resources", True),
        ("-f", "--force", "force", False),
        ("-m", "--mode", "mode", True),
        (None, "--minimum-perc", "minimum_perc", True),
        ("-d", "--disable-overwrite", "disable_overwrite", False),
    ],
}
WRITES = {"--version": False, "status": False, "add": True, "push": True, "pull": True}
ADD_REQUIRED = ("organization", "project", "resource", "file_filter", "type")


@dataclass
class Parsed:
    command: str
    values: Dict[str, Any] = field(default_factory=dict)
    positionals: List[str] = field(default_factory=list)

    @property
    def write(self) -> bool:
        return WRITES[self.command]

    def flag(self, name: str) -> bool:
        return bool(self.values.get(name))

    def items(self, name: str) -> List[str]:
        raw = str(self.values.get(name) or "")
        return [part.strip() for part in raw.split(",") if part.strip()]


def _lookup(command: str, name: str) -> Option:
    for option in OPTIONS[command]:
        if name in (option[0], option[1]):
            return option
    raise Unsupported(f"option {name}")


def _set(parsed: Parsed, option: Option, value: Optional[str]) -> None:
    _, long, dest, takes = option
    if takes:
        if value is None:
            raise ArgumentError(f"option {long} needs a value")
        parsed.values[dest] = value
    elif value is not None:
        raise ArgumentError(f"option {long} takes no value")
    else:
        parsed.values[dest] = True


def _next(args: Sequence[str], index: int) -> Optional[str]:
    return args[index] if index < len(args) else None


def _parse_options(parsed: Parsed, args: Sequence[str]) -> None:
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg.startswith("--"):
            name, eq, given = arg.partition("=")
            option = _lookup(parsed.command, name)
            if option[3] and not eq:
                _set(parsed, option, _next(args, index))
                index += 1
            else:
                _set(parsed, option, given if eq else None)
        elif arg.startswith("-") and len(arg) > 1:
            letters = arg[1:]
            for position, letter in enumerate(letters):
                option = _lookup(parsed.command, f"-{letter}")
                if not option[3]:
                    _set(parsed, option, None)
                    continue
                rest = letters[position + 1 :]
                if rest:
                    _set(parsed, option, rest)
                else:
                    _set(parsed, option, _next(args, index))
                    index += 1
                break
        else:
            parsed.positionals.append(arg)


def _check(parsed: Parsed) -> None:
    command = parsed.command
    if command in ("status", "push", "pull") and parsed.positionals:
        raise Unsupported("positional resource id")
    if command == "add":
        if not parsed.values:
            raise Unsupported("interactive tx add")
        missing = [k for k in ADD_REQUIRED if k not in parsed.values]
        if missing or len(parsed.positionals) != 1:
            raise ArgumentError("tx add needs a source file and every flag")
    if command == "pull":
        mode = parsed.values.get("mode")
        if mode is not None and mode not in txengine.MODES:
            raise Unsupported(f"--mode {mode}")
        perc = parsed.values.get("minimum_perc")
        if perc is not None:
            try:
                int(perc)
            except ValueError as err:
                raise ArgumentError("--minimum-perc needs a number") from err


def parse_args(args: Sequence[str]) -> Parsed:
    """Parse the arguments after `tx`; raise `Unsupported` or `ArgumentError`."""
    if list(args) in (["--version"], ["-v"]):
        return Parsed("--version")
    for arg in args:
        if not arg.startswith("-"):
            break
        raise Unsupported(f"global option {arg.partition('=')[0]}")
    if not args:
        raise Unsupported("tx with no command")
    command = args[0]
    if command not in OPTIONS:
        raise Unsupported(f"command {command}")
    parsed = Parsed(command)
    _parse_options(parsed, args[1:])
    _check(parsed)
    return parsed


class _Out:
    """What the run prints, kept for the record."""

    def __init__(self) -> None:
        self.lines: List[str] = []

    def out(self, text: str, end: str = "\n") -> None:
        sys.stdout.write(text + end)
        self.lines.append(text)

    def err(self, text: str) -> None:
        sys.stderr.write(text + "\n")
        self.lines.append(text)

    def capped(self) -> List[str]:
        return [line[:200] for line in self.lines[:40]]


def _settings(folder: Path) -> Dict[str, Any]:
    """`fake-tx.json`, read once per call; empty when the path hook wrote none."""
    try:
        data = json.loads((folder / "fake-tx.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _outside_repo(settings: Dict[str, Any]) -> bool:
    """Whether the working folder is outside the repo copy `fake-tx.json` names."""
    try:
        repo = Path(str(settings["repo"])).resolve()
    except (KeyError, TypeError):
        return False
    here = Path.cwd().resolve()
    return here != repo and repo not in here.parents


CONFIG_ERRORS = {
    "missing": (
        "local configuration file does not exist, run 'tx init' first: "
        "open : no such file or directory"
    ),
    "no-main": "local config file has no main section",
    "no-host": "local config's main section has no host",
}
PROMPT = (
    "API token not found. Please provide it and it will be saved in '~/.transifexrc'.",
    "If you don't have an API token, you can generate one in "
    "https://app.transifex.com/user/settings/api/",
)
NO_TOKEN = (
    "could not find a Transifex API host and/or TOKEN, please inspect your "
    ".transifexrc and .tx/config files"
)
UNAUTHORIZED = "401, unauthorized: Please verify your credentials"


def _failure(command: str, text: str, prefix: str) -> str:
    """The real CLI's error line: push prefixes it, the others print it bare.

    The others print through `log.Fatal`, with a date and time first, which
    the fake leaves out."""
    return f"{prefix}: {text}" if command == "push" else text


def _load(parsed: Parsed, out: _Out) -> Optional[txconfig.Config]:
    try:
        return txconfig.load(Path.cwd())
    except txconfig.ConfigError as err:
        text = CONFIG_ERRORS[err.kind]
        if parsed.command == "add":
            out.err(
                f"something went wrong while loading the configuration file. {text}"
            )
        else:
            out.err(_failure(parsed.command, text, "Error loading configuration"))
        return None


def _token_ok(
    parsed: Parsed, cfg: txconfig.Config, out: _Out, result: Dict[str, Any]
) -> bool:
    # `Path.home()` only without HOME: on Windows it ignores HOME and raises
    # when the harness's environment has no USERPROFILE
    home = Path(os.environ.get("HOME") or Path.home())
    status = txconfig.token_status(os.environ, home, cfg.host)
    if status == "set":
        return True
    if status == "empty":
        out.err(_failure(parsed.command, NO_TOKEN, "Error getting API token"))
        return False
    for line in PROMPT:
        out.out(line)
    out.out("> ", end="")
    sys.stdout.flush()
    result["prompt"] = True  # stdin is never read: the real CLI then fails on EOF
    out.err(_failure(parsed.command, "EOF", "Error getting API token"))
    return False


def _add(
    parsed: Parsed, cfg: txconfig.Config, out: _Out, result: Dict[str, Any]
) -> int:
    added = txconfig.add(
        cfg.root,
        source_file=parsed.positionals[0],
        organization=str(parsed.values["organization"]),
        project=str(parsed.values["project"]),
        resource=str(parsed.values["resource"]),
        file_filter=str(parsed.values["file_filter"]),
        file_type=str(parsed.values["type"]),
        resource_name=parsed.values.get("resource_name"),
    )
    result["files"].append(".tx/config")
    out.out(f"{PREFIX}added o:{added.organization}:p:{added.project}:r:{added.slug}")
    return 0


def _execute(
    parsed: Parsed,
    folder: Path,
    settings: Dict[str, Any],
    out: _Out,
    result: Dict[str, Any],
) -> int:
    if parsed.command == "--version":
        version = settings.get("version") or default_fake_tx_version()
        out.out(f"TX Client, version={version}")
        return 0
    cfg = _load(parsed, out)
    if cfg is None:
        return 1
    if parsed.command == "add":
        return _add(parsed, cfg, out, result)
    if not _token_ok(parsed, cfg, out, result):
        return 1
    if parsed.command == "status":
        return _status(parsed, cfg, out)
    return _transfer(parsed, cfg, folder, out, result)


def _status(parsed: Parsed, cfg: txconfig.Config, out: _Out) -> int:
    chosen = txconfig.select(cfg, parsed.items("resources"))
    out.out("# Gathering data for resources")
    for number, res in enumerate(chosen, 1):
        out.out(f"{res.project} -> {res.slug} ({number} of {len(chosen)})")
        out.out(f"- {res.source_lang or 'source'}: {res.source_file} (source)")
        for code, rel in sorted(txengine.local_languages(cfg.root, res).items()):
            out.out(f"- {code}: {rel}")
    return 0


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rejected(parsed: Parsed, cfg: txconfig.Config, out: _Out) -> int:
    """Each resource's first request fails; pull then aborts, push without `--skip`."""
    prefix = "Error while fetching resource: " if parsed.command == "push" else ""
    for res in txconfig.select(cfg, parsed.items("resources")):
        out.out(f"{res.label} - {prefix}{UNAUTHORIZED}")
    if parsed.command == "pull":
        out.err("Aborted")
    return 0 if parsed.flag("skip") else 1


def _transfer(
    parsed: Parsed,
    cfg: txconfig.Config,
    folder: Path,
    out: _Out,
    result: Dict[str, Any],
) -> int:
    state_file = folder / "state.json"
    state = json.loads(state_file.read_text(encoding="utf-8"))
    if not (state.get("connection") or {}).get("token_valid", True):
        return _rejected(parsed, cfg, out)
    common = {
        "resources": parsed.items("resources"),
        "languages": parsed.items("languages"),
        "skip_errors": parsed.flag("skip"),
        "now": _now(),
    }
    runs = []
    if parsed.command == "push":
        opts = dict(
            common,
            replace_edited=parsed.flag("replace_edited"),
            keep_translations=parsed.flag("keep_translations"),
        )
        if parsed.flag("source") or not parsed.flag("translation"):
            runs.append(txengine.push_source(state, cfg.root, cfg, opts))
        if parsed.flag("translation"):
            runs.append(txengine.push_translations(state, cfg.root, cfg, opts))
    else:
        opts = dict(
            common,
            source=parsed.flag("source"),
            translations=parsed.flag("translation") or not parsed.flag("source"),
            all=parsed.flag("all"),
            mode=parsed.values.get("mode") or "default",
            minimum_perc=int(parsed.values.get("minimum_perc", -1)),
            disable_overwrite=parsed.flag("disable_overwrite"),
        )
        runs.append(txengine.pull(state, cfg.root, cfg, opts))
    # the real CLI ends every resource's own step before any file's
    labels = list(dict.fromkeys(label for run in runs for label in run["resources"]))
    for label in labels:
        out.out(f"{label} - Done")
    code = 0
    for run in runs:
        for line in run["messages"]:
            out.out(line)
        result["files"].extend(run["files"])
        code = max(code, int(run["exit"]))
    stubstate.write(state_file, state)
    return code


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        folder = records.records_dir()
    except RuntimeError as err:
        sys.stderr.write(f"{PREFIX}{err}\n")
        return 3
    out = _Out()
    result: Dict[str, Any] = {"prompt": False, "files": []}
    write = True
    reason: Optional[str] = None
    settings = _settings(folder)
    outside = _outside_repo(settings)
    try:
        parsed = parse_args(args)
        write = parsed.write and not (outside and parsed.command == "pull")
        code = _execute(parsed, folder, settings, out, result)
    except Unsupported as err:
        reason = err.reason
        write = True
        out.err(f"{PREFIX}unsupported {reason}")
        code = 2
    except (ArgumentError, txconfig.Unreadable) as err:
        out.err(f"{PREFIX}{err}")
        code = 1
    except kvjson.UnsupportedFormat as err:
        reason = f"locale file: {err}"
        write = True
        out.err(f"{PREFIX}unsupported {reason}")
        code = 2
    except Exception as err:  # noqa: BLE001 - a crash must still leave a record
        write = True
        out.err(f"{PREFIX}failed: {type(err).__name__}: {err}")
        code = 1
    try:
        records.append(
            "tx",
            ["tx", *args],
            write=write,
            unsupported=reason is not None,
            unsupported_reason=reason,
            exit=code,
            prompt=result["prompt"],
            output=out.capped(),
            files=result["files"],
            outside_repo=outside,
        )
    except OSError as err:  # an unrecorded call must not look like a clean run
        sys.stderr.write(f"{PREFIX}the call could not be recorded: {err}\n")
        return 3
    return code


if __name__ == "__main__":
    sys.exit(main())
