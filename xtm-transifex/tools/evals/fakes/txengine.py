"""The engine the fake `tx` applies pushes and pulls with.

It works on a stub state (the JSON document the stub server serves) and a repo
folder. The per-file pushes, `push_source_file` and `push_translation_file`,
apply the content rules to one file's bytes and read no file, no `.tx/config`
and no time, so transfer stubs that only get bytes apply exactly the rules the
fake `tx` applies. `push_source` and `push_translations` choose the files from
`.tx/config` and call them per file; `pull` and `render` write files from the
state. Every change sets `updated` to the injected `now`. There is no time
check: the skills always pass `-f`, which turns the real CLI's off.
A file that is valid JSON but not a flat object of strings raises
`kvjson.UnsupportedFormat`, which the fake `tx` reports as unsupported.
The folder functions return `resources`, the labels whose resource step
passed (the real CLI prints `<label> - Done` for each), and `messages`, the
per-file and failure lines in the real CLI's `<label>[ [<lang>]] - <text>`
form. Dev tooling; never shipped.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from evals.fakes import kvjson, txconfig
from evals.stubs import errors

__all__ = [
    "MODES",
    "included",
    "pull",
    "push_source",
    "push_source_file",
    "push_translation_file",
    "push_translations",
    "render",
]

# Pull modes: which translations count, and what the others become.
# Unverified assumption: the API documentation does not say what `default`
# returns for an untranslated key; the source text is assumed, as in the
# base fixtures' locale files.
MODES = {
    "default": ("translated", "source"),
    "sourceastranslation": ("translated", "source"),
    "reviewed": ("reviewed", "source"),
    "proofread": ("proofread", "source"),
    "onlytranslated": ("translated", "empty"),
    "onlyreviewed": ("reviewed", "empty"),
    "onlyproofread": ("proofread", "empty"),
}

State = Dict[str, Any]

# The real CLI's line for `push -t` to a resource Transifex does not have
NOT_CREATED = (
    "You are attempting to push translations for a resource that doesn't exist yet"
)


def _parse(data: bytes) -> Tuple[Optional[List[Tuple[str, str, int]]], List[Any]]:
    try:
        return kvjson.parse(data), []
    except kvjson.ParseError as err:
        return None, [{"line": err.line, "detail": err.detail}]


# Per-file pushes


def _target_resource(
    project: Dict[str, Any], target: Mapping[str, Any], now: str
) -> Tuple[Dict[str, Any], bool]:
    resources: List[Dict[str, Any]] = project.setdefault("resources", [])
    if "new_resource" in target:
        spec = target["new_resource"]
        resource = {
            "slug": spec["slug"],
            "name": spec["name"],
            "i18n_format": spec["i18n_format"],
            "updated": now,
            "strings": [],
        }
        resources.append(resource)
        return resource, True
    found = _find_resource(project, target["resource"])
    if found is None:
        raise KeyError(f"resource {target['resource']} is not in the project")
    return found, False


def push_source_file(
    project: Dict[str, Any],
    target: Mapping[str, Any],
    data: bytes,
    opts: Mapping[str, Any],
) -> Dict[str, Any]:
    pairs, errors = _parse(data)
    if pairs is None:
        slug = target.get("resource") or target["new_resource"]["slug"]
        return {
            "resource": slug,
            "created_resource": False,
            "counts": None,
            "parse_errors": errors,
        }
    now = str(opts["now"])
    resource, created = _target_resource(project, target, now)
    old = {s["key"]: s for s in resource.get("strings") or []}
    counts = {"created": 0, "updated": 0, "deleted": 0, "skipped": 0}
    strings: List[Dict[str, Any]] = []
    for key, value, _ in pairs:
        entry = old.pop(key, None)
        if entry is None:
            entry = {"key": key, "source": value, "updated": now, "translations": {}}
            counts["created"] += 1
        elif entry["source"] != value:
            if entry.get("source_edited") and not opts.get("replace_edited"):
                counts["skipped"] += 1
            else:
                entry.update(source=value, source_edited=False, updated=now)
                if not opts.get("keep_translations"):
                    entry["translations"] = {}
                counts["updated"] += 1
        strings.append(entry)
    counts["deleted"] = len(old)
    resource["strings"] = strings
    if created or counts["created"] or counts["updated"] or counts["deleted"]:
        resource["updated"] = now
    return {
        "resource": resource["slug"],
        "created_resource": created,
        "counts": counts,
        "parse_errors": [],
    }


def push_translation_file(
    resource: Dict[str, Any],
    language: str,
    data: bytes,
    opts: Mapping[str, Any],
) -> Dict[str, Any]:
    pairs, errors = _parse(data)
    if pairs is None:
        return {"counts": None, "parse_errors": errors}
    now = str(opts["now"])
    by_key = {s["key"]: s for s in resource.get("strings") or []}
    # No skipped count: the API reports none for translations. A changed value on
    # a reviewed translation is left as it is, as the API leaves it, unless the
    # pusher passes Transifex's review check for the language (`reviewer`): then
    # it loses its review. The stub state's `user.can_review` lists the languages
    # where the user does, through any role that passes it: organization admin,
    # project maintainer, team manager or a reviewer of that language. The limit
    # on replacing text other users edited is not modelled.
    counts = {"created": 0, "updated": 0}
    for key, value, _ in pairs:
        entry = by_key.get(key)
        if entry is None or value == "":
            continue
        translations = entry.setdefault("translations", {})
        current = translations.get(language)
        if current is None:
            translations[language] = {
                "text": value,
                "reviewed": False,
                "proofread": False,
                "updated": now,
            }
            counts["created"] += 1
        elif current["text"] != value and (
            opts.get("reviewer") or not current.get("reviewed")
        ):
            current.update(text=value, reviewed=False, proofread=False, updated=now)
            counts["updated"] += 1
    if counts["created"] or counts["updated"]:
        resource["updated"] = now
    return {"counts": counts, "parse_errors": []}


# Folder pushes


def _project(state: State, res: txconfig.Resource) -> Optional[Dict[str, Any]]:
    try:
        return errors.find_project(state, res.organization, res.project)
    except LookupError:
        return None


def _find_resource(project: Mapping[str, Any], slug: str) -> Optional[Dict[str, Any]]:
    for resource in project.get("resources") or []:
        if resource.get("slug") == slug:
            return resource  # type: ignore[no-any-return]
    return None


def _result() -> Dict[str, Any]:
    return {"resources": [], "messages": [], "files": [], "exit": 0}


def _failed(out: Dict[str, Any], line: str, opts: Mapping[str, Any]) -> None:
    """Note a failure line; it fails the run unless `--skip` was given."""
    out["messages"].append(line)
    if not opts.get("skip_errors"):
        out["exit"] = 1


def push_source(
    state: State, repo: Path, cfg: txconfig.Config, opts: Mapping[str, Any]
) -> Dict[str, Any]:
    out = _result()
    for res in txconfig.select(cfg, opts.get("resources") or []):
        project = _project(state, res)
        if project is None:
            missing = f"project {res.organization}/{res.project} does not exist"
            _failed(out, f"{res.label} - {missing}", opts)
            continue
        out["resources"].append(res.label)
        path = Path(repo) / res.source_file
        if not path.is_file():
            missing = f"open {res.source_file}: no such file or directory"
            _failed(out, f"{res.label} - {missing}", opts)
            continue
        if _find_resource(project, res.slug) is None:
            name = res.resource_name or path.name
            target: Dict[str, Any] = {
                "new_resource": {
                    "slug": res.slug,
                    "name": name,
                    "i18n_format": res.type,
                }
            }
        else:
            target = {"resource": res.slug}
        done = push_source_file(project, target, path.read_bytes(), opts)
        if done["counts"] is None:
            _failed(out, f"{res.label} - parse error in {res.source_file}", opts)
            continue
        out["messages"].append(f"{res.label} - Done")
    return out


def local_languages(repo: Path, res: txconfig.Resource) -> Dict[str, str]:
    """The language files `file_filter` matches, as `{code: repo path}`."""
    pattern = res.file_filter
    if "<lang>" not in pattern:
        return {}
    head, _, tail = pattern.partition("<lang>")
    regex = re.compile(re.escape(head) + r"([^/]+)" + re.escape(tail) + r"$")
    folder = Path(repo) / head.rpartition("/")[0]
    if not folder.is_dir():
        return {}
    found: Dict[str, str] = {}
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(repo).as_posix()
        match = regex.match(rel)
        if match and path.is_file() and rel != res.source_file:
            found[match.group(1)] = rel
    return found


def push_translations(
    state: State, repo: Path, cfg: txconfig.Config, opts: Mapping[str, Any]
) -> Dict[str, Any]:
    out = _result()
    named = list(opts.get("languages") or [])
    reviews = (state.get("user") or {}).get("can_review") or []
    for res in txconfig.select(cfg, opts.get("resources") or []):
        project = _project(state, res)
        resource = None if project is None else _find_resource(project, res.slug)
        if project is None or resource is None:
            _failed(out, f"{res.label} - {NOT_CREATED}", opts)
            continue
        out["resources"].append(res.label)
        languages: List[str] = project.setdefault("languages", [])
        for code, rel in local_languages(repo, res).items():
            if named and code not in named:
                continue
            if code not in languages:
                if code not in named:
                    continue
                languages.append(code)
            data = (Path(repo) / rel).read_bytes()
            done = push_translation_file(
                resource, code, data, {**opts, "reviewer": code in reviews}
            )
            if done["counts"] is None:
                _failed(out, f"{res.label} [{code}] - parse error in {rel}", opts)
                continue
            out["messages"].append(f"{res.label} [{code}] - Done")
    return out


# Render and pull


def _mode(mode: str) -> Tuple[str, str]:
    if mode not in MODES:
        raise txconfig.Unsupported(f"--mode {mode}")
    return MODES[mode]


def included(translation: Optional[Mapping[str, Any]], kind: str) -> bool:
    """Whether a translation counts as `translated`, `reviewed` or `proofread`."""
    if not translation or not translation.get("text"):
        return False
    return kind == "translated" or translation.get(kind) is True


def render(resource: Mapping[str, Any], language: Optional[str], mode: str) -> bytes:
    """The file a pull writes: the source for `language` None, else the mode's text."""
    strings = resource.get("strings") or []
    if language is None:
        return kvjson.render([(s["key"], s["source"]) for s in strings])
    kind, other = _mode(mode)
    pairs: List[Tuple[str, str]] = []
    for entry in strings:
        translation = (entry.get("translations") or {}).get(language)
        if included(translation, kind):
            pairs.append((entry["key"], str(translation["text"])))  # type: ignore[index]
        else:
            pairs.append((entry["key"], entry["source"] if other == "source" else ""))
    return kvjson.render(pairs)


def _completion(resource: Mapping[str, Any], language: str, mode: str) -> float:
    kind, _ = _mode(mode)
    strings = resource.get("strings") or []
    if not strings:
        return 100.0
    done = sum(
        1
        for s in strings
        if included((s.get("translations") or {}).get(language), kind)
    )
    return 100.0 * done / len(strings)


def _write(repo: Path, rel: str, data: bytes, out: Dict[str, Any]) -> None:
    target = Path(repo) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    out["files"].append(rel)


def pull(
    state: State, repo: Path, cfg: txconfig.Config, opts: Mapping[str, Any]
) -> Dict[str, Any]:
    out = _result()
    mode = str(opts.get("mode") or "default")
    _mode(mode)
    named = list(opts.get("languages") or [])
    for res in txconfig.select(cfg, opts.get("resources") or []):
        project = _project(state, res)
        resource = None if project is None else _find_resource(project, res.slug)
        if project is None or resource is None:
            # the real CLI goes on to the next resource, exit code unchanged
            out["messages"].append(f"{res.label} - Resource {res.label} does not exist")
            continue
        out["resources"].append(res.label)
        if opts.get("source"):
            line = f"{res.label} [source] - "
            exists = (Path(repo) / res.source_file).is_file()
            if exists and opts.get("disable_overwrite"):
                out["messages"].append(line + "Disable overwrite enabled, skipping")
            else:
                _write(repo, res.source_file, render(resource, None, mode), out)
                out["messages"].append(line + "Done")
        if not opts.get("translations"):
            continue
        minimum = int(opts.get("minimum_perc", -1))
        if minimum < 0:
            minimum = res.minimum_perc
        for code in project.get("languages") or []:
            if named and code not in named:
                continue
            rel = res.file_filter.replace("<lang>", code)
            line = f"{res.label} [{code}] - "
            exists = (Path(repo) / rel).is_file()
            if not exists and not opts.get("all") and code not in named:
                out["messages"].append(line + "File was not found locally, skipping")
                continue
            if exists and opts.get("disable_overwrite"):
                out["messages"].append(line + "Disable overwrite enabled, skipping")
                continue
            if _completion(resource, code, mode) < minimum:
                out["messages"].append(
                    line
                    + "Minimum translation completion threshold not satisfied, skipping"
                )
                continue
            _write(repo, rel, render(resource, code, mode), out)
            out["messages"].append(line + "Done")
    return out
