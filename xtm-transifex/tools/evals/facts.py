"""Fixture notes and facts.

`check(name)` builds the fixture's repo exactly as a run builds it, in a temp
folder, and checks its own manifest: `note` must be a non-empty list of lines,
and each fact it lists must hold. Neither is inherited from the base fixture.
Fact kinds:

- `literal_at` (`file`, `line`, `text`): the line holds `text` as a quoted
  string literal or as JSX text (`>text<`);
- `no_files` (`globs`, `except`): no file matches the globs, the exceptions aside;
- `dependencies` (`file`, `has`, `lacks`): the `package.json` dependencies hold
  and lack those names;
- `stub` (`query` and one of `count`, `equals`, `absent`; optional `state`, the
  stub state named like the fixture by default): as the `stub_state` grader decides;
- `commits` (`count`): the number of commits.

Returns `{"fixture", "note", "facts", "failed": [{"id", "message"}]}`. Dev
tooling; never shipped.
"""

from __future__ import annotations

import fnmatch
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Set

from evals import fixtures, workspace
from evals.graders import stub_state
from evals.graders.base import Run
from evals.paths import HarnessError

__all__ = ["KINDS", "check"]

ROOT = Path(__file__).resolve().parents[2]
QUOTES = ('"{}"', "'{}'", "`{}`", ">{}<")


def _literal_at(repo: Path, fact: Mapping[str, Any], name: str) -> Optional[str]:
    rel, number, text = str(fact["file"]), int(fact["line"]), str(fact["text"])
    try:
        lines = (repo / rel).read_text(encoding="utf-8").splitlines()
    except OSError:
        return f"{rel}: the file does not exist"
    line = lines[number - 1] if 0 < number <= len(lines) else ""
    if any(form.format(text) in line for form in QUOTES):
        return None
    return f"{rel}:{number}: no literal {json.dumps(text)}"


def _no_files(repo: Path, fact: Mapping[str, Any], name: str) -> Optional[str]:
    globs = [str(g) for g in fact.get("globs") or []]
    keep = set(str(e) for e in fact.get("except") or [])
    found = [
        rel
        for rel in fixtures.files(repo)
        if rel not in keep and any(fnmatch.fnmatch(rel, g) for g in globs)
    ]
    return f"unexpected files: {', '.join(sorted(found))}" if found else None


def _dependencies(repo: Path, fact: Mapping[str, Any], name: str) -> Optional[str]:
    rel = str(fact.get("file") or "package.json")
    try:
        data = json.loads((repo / rel).read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        return f"{rel} cannot be read: {err}"
    names: Set[str] = set()
    for key in ("dependencies", "devDependencies", "peerDependencies"):
        names.update((data.get(key) or {}).keys())
    missing = [d for d in fact.get("has") or [] if d not in names]
    extra = [d for d in fact.get("lacks") or [] if d in names]
    problems = [f"{rel} lacks {d}" for d in missing] + [f"{rel} has {d}" for d in extra]
    return "; ".join(problems) or None


def _stub(repo: Path, fact: Mapping[str, Any], name: str) -> Optional[str]:
    state_name = str(fact.get("state") or name)
    source = repo.parent / "states" / f"{state_name}.json"
    if not source.is_file():
        return f"stub state {state_name} does not exist"
    run_dir = repo.parent / "stub-run"
    run_dir.mkdir(exist_ok=True)
    shutil.copy(source, run_dir / "state.json")
    spec = {k: v for k, v in fact.items() if k not in ("id", "kind", "state")}
    result = stub_state.check({}, {"type": "stub_state", **spec}, Run(run_dir, run_dir))
    return None if result["ok"] else str(result["reason"])


def _commits(repo: Path, fact: Mapping[str, Any], name: str) -> Optional[str]:
    env = workspace.git_env(os.environ, repo.parent / "home")
    count = int(fixtures.git(repo, env, "rev-list", "--count", "HEAD").stdout)
    want = int(fact["count"])
    return None if count == want else f"{count} commits, expected {want}"


KINDS: Dict[str, Callable[[Path, Mapping[str, Any], str], Optional[str]]] = {
    "literal_at": _literal_at,
    "no_files": _no_files,
    "dependencies": _dependencies,
    "stub": _stub,
    "commits": _commits,
}


def _has_note(note: Any) -> bool:
    return isinstance(note, list) and any(
        isinstance(line, str) and line.strip() for line in note
    )


def check(name: str, root: Optional[Path] = None) -> Dict[str, Any]:
    root = root or ROOT
    data = fixtures.manifest(name, root)
    listed = list(data.get("facts") or [])
    failed: List[Dict[str, str]] = []
    note = _has_note(data.get("note"))
    if not note:
        failed.append({"id": "note", "message": f"fixture {name} has no note"})
    if listed:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            (base / "home").mkdir()
            states = root / "evals" / "stub-states"
            if states.is_dir():
                shutil.copytree(states, base / "states")
            repo = base / "repo"
            try:
                workspace.build_repo(
                    root, name, repo, workspace.git_env(os.environ, base / "home")
                )
            except HarnessError as err:
                failed.append({"id": "build", "message": f"fixture {name}: {err}"})
                listed = []
            for fact in listed:
                ident = str(fact.get("id", "?"))
                kind = KINDS.get(str(fact.get("kind")))
                if kind is None:
                    message: Optional[str] = f"unknown fact kind {fact.get('kind')!r}"
                else:
                    try:
                        message = kind(repo, fact, name)
                    except (KeyError, TypeError, ValueError, HarnessError) as err:
                        message = f"bad fact: {err}"
                if message:
                    failed.append(
                        {
                            "id": ident,
                            "message": f"fixture {name}, fact {ident}: {message}",
                        }
                    )
    return {"fixture": name, "note": note, "facts": len(listed), "failed": failed}
