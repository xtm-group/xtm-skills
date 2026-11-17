"""Fingerprints of passing eval runs, and the cases they leave stale.

A case's result, `evals/results/<skill>/<behaviour>.json`, holds one entry per
path it passed on: `fingerprint` (what the run depended on, each with the first
12 hex digits of a sha256), `attempts` (runs made, retries included),
`first_attempt` (`{passed, total}` over the rows of the run, more than one with
`--repeat`), `claude_code`, `model`, and `skipped_run` when `skip-run` moved
its hashes without a run: the keys whose hash moved since the last real run. Only a path whose every row passed is written,
a real run replaces the entry, and a run that failed or errored once started
removes it.

A fingerprint key is a file, a folder (ending in `/`, hashed as a tree, so an
added or deleted file changes it), `harness` (`tools/evals/` but the stub
handler modules, `tools/run_evals.py`, and `evals/harness.json` without the
spend knobs `max_cost_usd` and `retries`) or `frontmatter` (the frontmatter of
every shipped skill: each session sees every description). Each entry holds
those two, the plugin's `.mcp.json` and `plugin.json`, the case file, its
fixture chain, stub state base, test plugins and `expected/<behaviour>/`, and
from the run: the skill folders it started, the plugin scripts it ran (the
`python3` log) with the plugin modules they import, and the stub handler
module of each tool it called. A path is `stale` when a hash moved and
`missing` when it has no entry. Dev tooling; never shipped.
"""

from __future__ import annotations

import ast
import functools
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

from evals import fixtures, snapshot
from evals.graders import skills
from evals.graders.base import load_jsonl

__all__ = [
    "Ran",
    "over_plugin",
    "hashes",
    "load",
    "plugin_modules",
    "prune",
    "record",
    "restamp",
    "stale",
]

HARNESS = "harness"
FRONTMATTER = "frontmatter"
SPEND_KNOBS = ("max_cost_usd", "retries")
ABSENT = "absent"  # the hash of a file or folder that is not there
IGNORED = {"__pycache__", ".DS_Store"}
ALWAYS = (HARNESS, FRONTMATTER, "plugin/.mcp.json", "plugin/.claude-plugin/plugin.json")
STUBS = "tools/evals/stubs"

Ran = Tuple[Mapping[str, Any], Mapping[str, Any], Sequence[Path]]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _tree(folder: Path, skip: str = "") -> str:
    if not folder.is_dir():
        return ABSENT
    digest = hashlib.sha256()
    for file in sorted(folder.rglob("*")):
        rel = file.relative_to(folder).as_posix()
        if (
            file.is_file()
            and not IGNORED & set(file.parts)
            and not (skip and rel.startswith(skip))
        ):
            digest.update(f"{rel}\0{snapshot.hash_file(file)}\0".encode())
    return digest.hexdigest()


def _digest(key: str, root: Path) -> str:
    if key == HARNESS:
        config = json.loads((root / "evals/harness.json").read_text(encoding="utf-8"))
        kept = {k: v for k, v in config.items() if k not in SPEND_KNOBS}
        parts = [
            _tree(root / "tools/evals", skip="stubs/transifex_"),
            _digest("tools/run_evals.py", root),
            json.dumps(kept, sort_keys=True),
        ]
        return _sha("\0".join(parts).encode())
    if key == FRONTMATTER:
        heads = [
            p.read_bytes().split(b"\n---\n", 1)[0]
            for p in sorted((root / "plugin/skills").glob("*/SKILL.md"))
        ]
        return _sha(b"\0".join(heads))
    if key.endswith("/"):
        return _tree(root / key)
    path = root / key
    return snapshot.hash_file(path) if path.is_file() else ABSENT


def _short(key: str, root: Path, cache: Dict[str, str]) -> str:
    if key not in cache:
        cache[key] = _digest(key, root)[:12]
    return cache[key]


def _ends(dotted: str) -> Tuple[str, str]:
    parts = dotted.split(".")
    return parts[0], parts[-1]


def _imported(file: Path) -> Iterator[Optional[str]]:
    """Module names a file imports (the first and last part of a dotted name, and
    the names of a `from` import, which may be modules); None for one it names at
    run time."""
    try:
        tree = ast.parse(file.read_bytes())
    except (SyntaxError, ValueError):
        yield None
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield from _ends(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            yield from _ends(node.module)
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.Call):
            called = getattr(node.func, "attr", None) or getattr(node.func, "id", "")
            if called in ("import_module", "__import__"):
                first = node.args[0] if node.args else None
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    yield first.value.split(".")[0]
                else:
                    yield None


def plugin_modules(
    script: Path, root: Path, folders: Optional[List[Path]] = None
) -> Set[str]:
    """The script and the modules it imports from `folders`, as its `sys.path`
    finds them (by default its folder, then `plugin/scripts`); a module named at
    run time adds the folders whole."""
    folders = folders or [script.parent, root / "plugin" / "scripts"]
    found: Set[str] = set()
    todo = [script]
    while todo:
        file = todo.pop()
        rel = file.relative_to(root).as_posix()
        if rel in found or not file.is_file():
            continue
        found.add(rel)
        for name in _imported(file):
            if name is None:
                found.update(f"{f.relative_to(root).as_posix()}/" for f in folders)
                continue
            # by its listed name: a case-insensitive disk also opens `Registry.py`
            # for `registry.py`, which a case-sensitive one lacks
            where = next(
                (
                    f / f"{name}.py"
                    for f in folders
                    if f.is_dir() and f"{name}.py" in os.listdir(f)
                ),
                None,
            )
            if where is not None:
                todo.append(where)
    return found


def _run_keys(folder: Path, root: Path) -> Set[str]:
    """What one run folder (one workspace, or one per prompt) used."""
    keys: Set[str] = set()
    for space in [folder, *sorted(folder.glob("p[0-9]*"))]:
        if (space / "record.json").is_file():
            record = json.loads((space / "record.json").read_text(encoding="utf-8"))
            for name in skills.started(record):
                skill = f"plugin/skills/{name.rpartition(':')[2]}/"
                if (root / skill).is_dir():
                    keys.add(skill)
        for row in load_jsonl(space / "records/cli.jsonl"):
            if row.get("cli") == "python3" and row.get("script"):
                keys |= plugin_modules(root / "plugin" / row["script"], root)
        for row in load_jsonl(space / "records/stub-calls.jsonl"):
            if row.get("name") in _handler_files():
                # a handler module imports other handler modules and plugin scripts
                handler = root / _handler_files()[row["name"]]
                stubs = [handler.parent, root / "plugin" / "scripts"]
                keys |= plugin_modules(handler, root, stubs)
    return keys


@functools.lru_cache(maxsize=None)
def _handler_files() -> Dict[str, str]:
    from evals.stubs import server

    return {
        tool.name: "tools/" + tool.handler.__module__.replace(".", "/") + ".py"
        for tool in server.default_registry().tools()
        if tool.handler is not None
    }


def _case_keys(case: Mapping[str, Any], root: Path) -> Set[str]:
    keys = {*ALWAYS, str(case["file"])}
    if case.get("fixture"):
        keys.update(
            f"evals/fixtures/{name}/"
            for name, _ in fixtures._chain(case["fixture"], root)
        )
    state = case.get("stub_state")
    base = state.get("base") if isinstance(state, dict) else state
    if isinstance(base, str):
        keys.add(f"evals/stub-states/{base}.json")
    keys.update(
        f"evals/plugins/{p}/" for p in case.get("plugins") or [] if p != "plugin"
    )
    skill, _, behaviour = str(case["name"]).partition("/")
    keys.add(f"evals/cases/{skill}/expected/{behaviour}/")  # absent until added
    return keys


def _file(root: Path, name: str) -> Path:
    return root / "evals" / "results" / f"{name}.json"


def load(root: Path, name: str) -> Dict[str, Any]:
    """The case's result entries by path; `ValueError` when the file is unreadable."""
    path = _file(root, name)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError(
            f"{path.relative_to(root).as_posix()} cannot be read"
        ) from None
    if not isinstance(data, dict) or not all(
        isinstance(e, dict) and isinstance(e.get("fingerprint"), dict)
        for e in data.values()
    ):
        raise ValueError(
            f"{path.relative_to(root).as_posix()} must map each path to an entry"
            " with a fingerprint"
        )
    return data


def _save(root: Path, name: str, data: Mapping[str, Any]) -> None:
    path = _file(root, name)
    if not data:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def prune(root: Path, names: Set[str]) -> None:
    """Delete the results of cases not in `names`."""
    folder = root / "evals" / "results"
    for file in folder.rglob("*.json"):
        if file.relative_to(folder).with_suffix("").as_posix() not in names:
            file.unlink()


def hashes(case: Mapping[str, Any], root: Path) -> Dict[str, str]:
    """The hashes a run of the case can depend on, for `record`: take them
    before its first session, so a file edited while it runs leaves it stale."""
    keys = _case_keys(case, root)
    # every key `_run_keys` can give: skill folders, Python files and their folders
    keys.update(
        f"{p.relative_to(root).as_posix()}/"
        for p in (root / "plugin/skills").glob("*")
        if p.is_dir()
    )
    for file in [*(root / "plugin").rglob("*.py"), *(root / STUBS).glob("*.py")]:
        keys.add(file.relative_to(root).as_posix())
        keys.add(f"{file.parent.relative_to(root).as_posix()}/")
    cache: Dict[str, str] = {}
    for key in keys:
        _short(key, root, cache)
    return cache


def record(
    ran: Sequence[Ran], root: Path, before: Optional[Dict[str, str]] = None
) -> None:
    """Write the entry of each (case, path) whose every row passed.

    `ran` holds each row with its case and the folders of its runs, `before`
    the case's `hashes` from before it ran (by default hashed now)."""
    groups: Dict[Tuple[str, str], List[Ran]] = {}
    for item in ran:
        groups.setdefault((str(item[1]["name"]), str(item[1]["path"])), []).append(item)
    cache: Dict[str, str] = dict(before or {})
    for (name, path), items in groups.items():
        rows = [row for _, row, _ in items]
        if any(
            row["status"] == "fail"
            or (row["status"] == "error" and any(f.is_dir() for f in folders))
            for _, row, folders in items
        ):
            # a run that failed or broke must not leave the old passing entry
            # fresh; one that never started (cost cap, deadline) leaves it
            data = load(root, name)
            if data.pop(path, None) is not None:
                _save(root, name, data)
            continue
        if any(row["status"] != "pass" for row in rows):
            continue
        keys = _case_keys(items[0][0], root)
        for _, _, folders in items:
            for folder in folders:
                keys |= _run_keys(folder, root)
        tries = [row.get("attempts") or [row] for row in rows]
        data = load(root, name)
        data[path] = {
            "fingerprint": {k: _short(k, root, cache) for k in sorted(keys)},
            "attempts": sum(len(t) for t in tries),
            "first_attempt": {
                "passed": sum(t[0]["status"] == "pass" for t in tries),
                "total": len(tries),
            },
            # a row read back from a report.json has neither
            "claude_code": ", ".join(
                sorted({v for r in rows for v in r.get("claude_code") or []})
            ),
            "model": ", ".join(sorted({v for r in rows for v in r.get("model") or []})),
        }
        _save(root, name, data)


def over_plugin(entry: Mapping[str, Any]) -> List[str]:
    """The plugin keys (`plugin/…`, `frontmatter`) a re-stamp moved past."""
    skipped = entry.get("skipped_run")
    if not isinstance(skipped, list):
        return []
    return [k for k in skipped if k == FRONTMATTER or k.startswith("plugin/")]


def stale(
    case: Mapping[str, Any], root: Path, cache: Optional[Dict[str, str]] = None
) -> Dict[str, str]:
    """`missing` or `stale` for each path of the case that has to run again."""
    cache = {} if cache is None else cache
    data = load(root, str(case["name"]))
    found: Dict[str, str] = {}
    for path in case["paths"]:
        entry = data.get(path)
        if entry is None:
            found[path] = "missing"
        elif any(_short(k, root, cache) != v for k, v in entry["fingerprint"].items()):
            found[path] = "stale"
    return found


def restamp(
    case: Mapping[str, Any], root: Path, cache: Optional[Dict[str, str]] = None
) -> List[str]:
    """Re-hash the case's entries without a run; return the paths that moved.

    The case's own files are hashed as they are now; entries of paths the case
    no longer runs are dropped. A moved entry's `skipped_run` lists the keys
    whose hash moved, added to those of earlier re-stamps."""
    name = str(case["name"])
    data = {p: e for p, e in load(root, name).items() if p in case["paths"]}
    cache = {} if cache is None else cache
    own = _case_keys(case, root)
    moved: List[str] = []
    for path, entry in data.items():
        keys = {*entry["fingerprint"], *own}
        now = {k: _short(k, root, cache) for k in sorted(keys)}
        if now != entry["fingerprint"]:
            # the keys no run has seen since the last real one
            earlier = entry.get("skipped_run")
            skipped = {k for k in now if now[k] != entry["fingerprint"].get(k)}
            skipped |= set(earlier) if isinstance(earlier, list) else set()
            entry.update(fingerprint=now, skipped_run=sorted(skipped))
            moved.append(path)
    _save(root, name, data)
    return moved
