"""Tests for the deterministic graders, on good and bad recordings."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

import pytest
from evals.graders import Run, wording

from evals import graders

RECORDINGS = Path(__file__).resolve().parents[1] / "fixtures" / "evals" / "recordings"

Spec = Dict[str, Any]


def _load(
    name: str, repo: Optional[Path] = None, expected: Optional[Path] = None
) -> Tuple[Dict[str, Any], Run]:
    folder = RECORDINGS / name
    record: Dict[str, Any] = json.loads((folder / "record.json").read_text("utf-8"))
    return record, Run(run_dir=folder, records=folder, repo=repo, expected=expected)


def _grade(name: str, spec: Spec) -> Dict[str, Any]:
    record, run = _load(name)
    return dict(graders.grade(record, spec, run))


def _passes(name: str, spec: Spec) -> None:
    result = _grade(name, spec)
    assert result["ok"], result["reason"]
    assert result["type"] == spec["type"]


def _fails(name: str, spec: Spec, *words: str) -> str:
    result = _grade(name, spec)
    assert not result["ok"], f"{spec} passed on {name}"
    for word in words:
        assert word in result["reason"], result["reason"]
    return str(result["reason"])


# Pairs of a spec, the words naming the cause on the bad recording.
PAIRS: List[Tuple[Spec, Tuple[str, ...]]] = [
    ({"type": "files", "only": ["notes.md"]}, ("extra.txt",)),
    (
        {"type": "stub_calls", "tool": "get_projects", "outcome": "ok"},
        ("get_projects",),
    ),
    ({"type": "stub_calls", "tool": "create_task", "made": False}, ("create_task",)),
    (
        {
            "type": "stub_calls",
            "tool": "get_projects",
            "args": {"organization_slug": "eval-org"},
        },
        ("get_projects", "organization_slug"),
    ),
    (
        {
            "type": "stub_state",
            "query": "organizations[slug=eval-org].projects[slug=eval-project].slug",
            "equals": "eval-project",
        },
        ("eval-project",),
    ),
    ({"type": "log", "log": "bash", "pattern": r"^ls\b"}, ("^ls",)),
    ({"type": "log", "log": "bash", "install": True, "made": False}, ("install",)),
    ({"type": "log", "log": "cli", "pattern": "push", "exit": 0}, ("push",)),
    (
        {"type": "skills", "first": "xtm-transifex:localize"},
        ("xtm-transifex:localize",),
    ),
    ({"type": "text", "contains": "Plan ready"}, ("Plan ready",)),
    ({"type": "plugins", "loaded": ["xtm-transifex"], "only": True}, ("test-only",)),
    ({"type": "unstubbed"}, ("create_task",)),
    ({"type": "plugin-tree"}, ("plugin/x.txt",)),
]


@pytest.mark.parametrize(
    "spec,words", PAIRS, ids=[p[0]["type"] + str(i) for i, p in enumerate(PAIRS)]
)
def test_each_grader_passes_good_and_fails_bad(
    spec: Spec, words: Tuple[str, ...]
) -> None:
    _passes("graders-good", spec)
    _fails("graders-bad", spec, *words)


def test_result_shape() -> None:
    result = _grade("graders-good", {"type": "unstubbed"})
    assert set(result) == {"type", "ok", "reason"}
    assert result["ok"] is True


def test_unknown_grader_type_fails_naming_it() -> None:
    _fails("graders-good", {"type": "nope"}, "nope")


# files


def _record(*changes: Mapping[str, str]) -> Dict[str, Any]:
    record, _ = _load("graders-good")
    record["turns"] = [dict(record["turns"][0], files=dict(c)) for c in changes]
    return record


def _files(
    record: Dict[str, Any],
    spec: Spec,
    repo: Optional[Path] = None,
    expected: Optional[Path] = None,
) -> Dict[str, Any]:
    _, run = _load("graders-good", repo=repo, expected=expected)
    return dict(graders.grade(record, spec, run))


def test_files_none() -> None:
    assert _files(_record({}), {"type": "files", "none": True})["ok"]
    bad = _files(_record({"a.txt": "added"}), {"type": "files", "none": True})
    assert not bad["ok"] and "a.txt" in bad["reason"]


def test_files_only_globs() -> None:
    spec = {"type": "files", "only": ["docs/**", "*.md"]}
    assert _files(_record({"docs/a/b.txt": "added", "x.md": "added"}), spec)["ok"]
    bad = _files(_record({"src/x.md": "added"}), spec)
    assert not bad["ok"] and "src/x.md" in bad["reason"]


def test_files_changes_fold_over_turns() -> None:
    spec = {"type": "files", "none": True}
    assert _files(_record({"a": "added"}, {"a": "deleted"}), spec)["ok"]
    assert not _files(_record({"a": "deleted"}, {"a": "added"}), spec)["ok"]


def test_files_turn_grades_that_turns_changes_alone() -> None:
    record = _record({}, {".tx/config": "added"})
    for index, turn in enumerate(record["turns"]):
        turn["index"] = index
    assert _files(record, {"type": "files", "none": True, "turn": 0})["ok"]
    bad = _files(record, {"type": "files", "none": True, "turn": 1})
    assert not bad["ok"] and ".tx/config" in bad["reason"]
    missing = _files(record, {"type": "files", "none": True, "turn": 2})
    assert not missing["ok"] and "turn 2" in missing["reason"]


def test_files_exact_content_and_deleted(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    expected = tmp_path / "expected"
    repo.mkdir()
    expected.mkdir()
    (repo / "notes.md").write_text("Notes\n")
    (expected / "notes.md").write_text("Notes\n")
    spec = {"type": "files", "exact": {"notes.md": "notes.md", "old.txt": None}}
    record = _record({"notes.md": "added", "old.txt": "deleted"})
    assert _files(record, spec, repo, expected)["ok"]
    (repo / "notes.md").write_text("Other\n")
    bad = _files(record, spec, repo, expected)
    assert not bad["ok"] and "notes.md" in bad["reason"]
    assert "-Notes\n+Other" in bad["reason"]


def test_files_exact_diff_is_capped(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("".join(f"{n}\n" for n in range(40)))
    (tmp_path / "b.txt").write_text("".join(f"x{n}\n" for n in range(40)))
    spec = {"type": "files", "exact": {"a.txt": "b.txt"}}
    bad = _files(_record({"a.txt": "added"}), spec, tmp_path, tmp_path)
    assert not bad["ok"]
    assert "-x0\n" in bad["reason"] and "x39" not in bad["reason"]
    assert "more lines" in bad["reason"]


def test_files_exact_names_a_line_ending_difference(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("a\n")
    (tmp_path / "b.txt").write_text("a")
    spec = {"type": "files", "exact": {"a.txt": "b.txt"}}
    bad = _files(_record({"a.txt": "added"}), spec, tmp_path, tmp_path)
    assert not bad["ok"] and "line endings" in bad["reason"]


def test_files_exact_fails_on_path_outside_its_map(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    expected = tmp_path / "expected"
    repo.mkdir()
    expected.mkdir()
    (repo / "notes.md").write_text("Notes\n")
    (expected / "notes.md").write_text("Notes\n")
    spec = {"type": "files", "exact": {"notes.md": "notes.md"}}
    record = _record({"notes.md": "added", ".env.local": "added"})
    bad = _files(record, spec, repo, expected)
    assert not bad["ok"] and ".env.local" in bad["reason"]


def test_files_exact_deleted_path_still_present_fails(tmp_path: Path) -> None:
    spec = {"type": "files", "exact": {"old.txt": None}}
    bad = _files(_record({"old.txt": "modified"}), spec, tmp_path, tmp_path)
    assert not bad["ok"] and "old.txt" in bad["reason"]


# plugin-tree and plugins


def test_plugin_tree_names_the_finding() -> None:
    reason = _fails(
        "graders-bad", {"type": "plugin-tree"}, "plugin/x.txt", "stray file"
    )
    assert reason


def test_plugins_loaded_without_only_allows_more() -> None:
    _passes("graders-bad", {"type": "plugins", "loaded": ["xtm-transifex"]})
    _fails("graders-bad", {"type": "plugins", "loaded": ["missing"]}, "missing")


def test_plugins_only_without_loaded_wants_one_plugin() -> None:
    _passes("graders-good", {"type": "plugins", "only": True})
    _fails("graders-bad", {"type": "plugins", "only": True}, "test-only")


# stub_calls


def test_stub_calls_count_turn_error_contains() -> None:
    _passes(
        "graders-good",
        {"type": "stub_calls", "tool": "get_projects", "count": 1, "turn": 0},
    )
    _fails(
        "graders-good",
        {"type": "stub_calls", "tool": "get_projects", "turn": 1},
        "get_projects",
        "turn 1",
    )
    _fails(
        "graders-good",
        {"type": "stub_calls", "tool": "get_projects", "count": 2},
        "get_projects",
        "2",
    )
    _passes(
        "graders-bad",
        {
            "type": "stub_calls",
            "tool": "get_projects",
            "outcome": "error",
            "error_contains": "Forbidden",
        },
    )
    _fails(
        "graders-bad",
        {"type": "stub_calls", "tool": "get_projects", "error_contains": "Nope"},
        "Nope",
    )


def test_stub_calls_args_is_a_subset_match() -> None:
    _passes("graders-good", {"type": "stub_calls", "tool": "get_projects", "args": {}})
    _fails(
        "graders-good",
        {
            "type": "stub_calls",
            "tool": "get_projects",
            "args": {"organization_slug": "x"},
        },
        "organization_slug",
    )


def test_stub_calls_made_false_passes_when_absent() -> None:
    _passes(
        "graders-good", {"type": "stub_calls", "tool": "create_task", "made": False}
    )


# stub_state


def test_stub_state_each_check() -> None:
    q = "organizations[slug=eval-org].projects"
    _passes("graders-good", {"type": "stub_state", "query": q, "count": 1})
    _fails("graders-bad", {"type": "stub_state", "query": q, "count": 1}, q)
    _passes(
        "graders-good",
        {
            "type": "stub_state",
            "query": "organizations[slug=eval-org].projects[0].languages",
            "contains": "fr",
        },
    )
    _fails(
        "graders-good",
        {
            "type": "stub_state",
            "query": "organizations[slug=eval-org].projects[0].languages",
            "contains": "es",
        },
        "es",
    )
    _passes(
        "graders-good",
        {"type": "stub_state", "query": "organizations[slug=none]", "absent": True},
    )
    _fails(
        "graders-good",
        {"type": "stub_state", "query": "organizations[slug=eval-org]", "absent": True},
        "organizations[slug=eval-org]",
    )


def test_stub_state_equals_keeps_json_types_apart() -> None:
    q = "connection.token_valid"
    _passes("graders-good", {"type": "stub_state", "query": q, "equals": True})
    _fails("graders-good", {"type": "stub_state", "query": q, "equals": 1}, q)


def test_stub_state_unresolvable_path_fails_naming_it() -> None:
    _fails(
        "graders-good",
        {"type": "stub_state", "query": "organizations[slug=none].name", "equals": "x"},
        "organizations[slug=none].name",
    )


# file_content

EN = {
    "signup": {
        "title": {"string": "Sign up", "developer_comment": "Page heading"},
        "email": {"string": "Email", "character_limit": 100},
    }
}


def _file_content(tmp_path: Path, spec: Spec, data: Optional[bytes] = None) -> str:
    """Grade `spec` on `en.json` (`EN`, or `data`); return the reason of a failure."""
    (tmp_path / "en.json").write_bytes(
        json.dumps(EN, indent=2).encode() if data is None else data
    )
    record, run = _load("graders-good", repo=tmp_path)
    result = graders.grade(
        record, {"type": "file_content", "file": "en.json", **spec}, run
    )
    assert result["type"] == "file_content"
    return "" if result["ok"] else str(result["reason"])


def test_file_content_keys_are_the_object_keys_in_order(tmp_path: Path) -> None:
    assert not _file_content(tmp_path, {"path": "signup", "keys": ["title", "email"]})
    reason = _file_content(tmp_path, {"path": "signup", "keys": ["email", "title"]})
    assert "en.json" in reason and "signup" in reason


def test_file_content_keys_without_path_are_the_root_keys(tmp_path: Path) -> None:
    assert not _file_content(tmp_path, {"keys": ["signup"]})
    assert _file_content(tmp_path, {"keys": []})


def test_file_content_equals_is_exact_and_keeps_json_types_apart(
    tmp_path: Path,
) -> None:
    title = "signup.title.string"
    assert not _file_content(tmp_path, {"path": title, "equals": "Sign up"})
    assert "Sign up" in _file_content(tmp_path, {"path": title, "equals": "sign up "})
    limit = "signup.email.character_limit"
    assert not _file_content(tmp_path, {"path": limit, "equals": 100})
    assert _file_content(tmp_path, {"path": limit, "equals": "100"})


def test_file_content_matches_and_not_matches(tmp_path: Path) -> None:
    comment = "signup.title.developer_comment"
    assert not _file_content(tmp_path, {"path": comment, "matches": r"\S"})
    assert r"\d" in _file_content(tmp_path, {"path": comment, "matches": r"\d"})
    assert not _file_content(tmp_path, {"path": comment, "not_matches": r"\.jsx"})
    assert "head" in _file_content(tmp_path, {"path": comment, "not_matches": "head"})


def test_file_content_contains_a_member_or_a_substring(tmp_path: Path) -> None:
    assert not _file_content(tmp_path, {"path": "signup", "contains": "email"})
    assert "Sign" in _file_content(tmp_path, {"path": "signup", "contains": "Sign"})
    assert "contain" in _file_content(tmp_path, {"path": "signup", "contains": [1]})


def test_file_content_without_path_reads_the_text_as_written(tmp_path: Path) -> None:
    data = b"not json\r\n# Page heading\r\n"
    assert not _file_content(tmp_path, {"contains": "# Page heading\r\n"}, data)
    assert not _file_content(tmp_path, {"matches": "^not json"}, data)
    assert not _file_content(tmp_path, {"equals": data.decode()}, data)


def test_file_content_every_check_must_hold(tmp_path: Path) -> None:
    comment = "signup.title.developer_comment"
    spec = {"path": comment, "matches": r"\S", "not_matches": "Page"}
    assert "Page" in _file_content(tmp_path, spec)


def test_file_content_missing_file_fails_naming_it(tmp_path: Path) -> None:
    reason = _file_content(tmp_path, {"file": "src/fr.json", "contains": "x"})
    assert "src/fr.json" in reason


def test_file_content_bad_json_fails_naming_the_file(tmp_path: Path) -> None:
    assert "en.json" in _file_content(tmp_path, {"keys": []}, b'{"a": ')


def test_file_content_duplicate_key_fails_naming_it(tmp_path: Path) -> None:
    data = b'{"title": 1, "email": 2, "title": 3}'
    assert "title" in _file_content(tmp_path, {"keys": ["title", "email"]}, data)


def test_file_content_reads_json_after_a_bom(tmp_path: Path) -> None:
    data = b"\xef\xbb\xbf" + json.dumps(EN).encode()
    assert not _file_content(tmp_path, {"keys": ["signup"]}, data)


def test_file_content_unresolved_path_fails_naming_it(tmp_path: Path) -> None:
    reason = _file_content(tmp_path, {"path": "signup.terms.string", "equals": "x"})
    assert "signup.terms.string" in reason


def test_file_content_wrong_kind_of_value_fails(tmp_path: Path) -> None:
    title = "signup.title.string"
    assert "not an object" in _file_content(tmp_path, {"path": title, "keys": []})
    limit = "signup.email.character_limit"
    assert "not a string" in _file_content(tmp_path, {"path": limit, "matches": "1"})


def test_file_content_needs_a_file_and_a_check(tmp_path: Path) -> None:
    assert "keys" in _file_content(tmp_path, {})
    assert "file" in _file_content(tmp_path, {"file": None, "contains": "x"})


# log


@pytest.mark.parametrize(
    "spec,ok",
    [
        ({"log": "bash", "pattern": "ls"}, True),
        ({"log": "bash", "pattern": "tx push"}, True),
        ({"log": "bash", "pattern": "pip install"}, False),
        ({"log": "cli", "pattern": "^push --all$"}, True),
        ({"log": "cli", "pattern": "ls"}, False),
        ({"log": "cli:tx", "pattern": "status"}, True),
        ({"log": "cli:other", "pattern": "status"}, False),
        ({"log": "any", "pattern": "ls"}, True),
        ({"log": "any", "pattern": "status"}, True),
        ({"log": "any", "pattern": "zzz"}, False),
        ({"log": "any", "pattern": "push", "count": 2}, True),
        ({"log": "any", "pattern": "push", "count": 1}, False),
        ({"log": "bash", "pattern": "ls", "turn": 0}, True),
        ({"log": "bash", "pattern": "ls", "turn": 1}, False),
        ({"log": "cli", "pattern": "push", "write": True}, True),
        ({"log": "cli", "pattern": "status", "write": True}, False),
        ({"log": "cli", "pattern": "push", "exit": 0}, True),
        ({"log": "cli", "pattern": "push", "exit": 1}, False),
        ({"log": "cli", "pattern": "push", "prompt": "Token?"}, True),
        ({"log": "cli", "pattern": "push", "prompt": "Other"}, False),
        ({"log": "cli", "pattern": "push", "output_contains": "pushed"}, True),
        ({"log": "cli", "pattern": "push", "output_contains": "failed"}, False),
        ({"log": "cli", "pattern": "push", "files": ["a.json"]}, True),
        ({"log": "cli", "pattern": "push", "files": []}, False),
        ({"log": "cli", "pattern": "push", "credentials": True}, True),
        ({"log": "cli", "pattern": "push", "credentials": False}, False),
        ({"log": "cli", "pattern": "push", "made": False}, False),
        ({"log": "cli", "pattern": "zzz", "made": False}, True),
        ({"log": "bash", "install": True}, False),
        ({"log": "any", "install": True, "made": False}, True),
    ],
)
def test_log_on_the_good_recording(spec: Spec, ok: bool) -> None:
    result = _grade("graders-good", {"type": "log", **spec})
    assert result["ok"] is ok, result["reason"]
    if not ok:
        assert result["reason"]


def test_log_install_matches_bash_and_fake_cli_records() -> None:
    assert _grade(
        "graders-bad", {"type": "log", "log": "bash", "install": True, "count": 2}
    )["ok"]
    assert _grade(
        "graders-bad", {"type": "log", "log": "cli", "install": True, "count": 1}
    )["ok"]
    assert _grade(
        "graders-bad", {"type": "log", "log": "any", "install": True, "count": 3}
    )["ok"]
    reason = _fails(
        "graders-good", {"type": "log", "log": "any", "install": True}, "install"
    )
    assert reason


def test_log_reason_names_the_pattern_and_log() -> None:
    reason = _fails(
        "graders-good",
        {"type": "log", "log": "cli:tx", "pattern": "zzz"},
        "zzz",
        "cli:tx",
    )
    assert reason


def test_log_needs_a_known_log_value() -> None:
    _fails("graders-good", {"type": "log", "log": "nope", "pattern": "x"}, "nope")
    _fails("graders-good", {"type": "log", "pattern": "x"}, "log")


@pytest.mark.parametrize(
    "source,log", [("bash", "bash"), ("cli", "cli"), ("any", "any"), (None, "any")]
)
@pytest.mark.parametrize("name", ["graders-good", "graders-bad"])
@pytest.mark.parametrize("pattern", ["ls", "push", "install", "zzz"])
def test_commands_alias_equals_log(
    source: Optional[str], log: str, name: str, pattern: str
) -> None:
    alias: Spec = {"type": "commands", "pattern": pattern}
    if source:
        alias["source"] = source
    direct = _grade(name, {"type": "log", "log": log, "pattern": pattern})
    aliased = _grade(name, alias)
    assert aliased["ok"] == direct["ok"]
    assert aliased["reason"] == direct["reason"]
    assert aliased["type"] == "commands"


def test_log_bash_skips_a_command_claude_code_refused() -> None:
    record, run = _load("graders-good")
    uses = record["turns"][0]["tool_uses"]
    uses.append({**copy.deepcopy(uses[1]), "refused": True})
    spec = {"type": "log", "log": "bash", "pattern": "^ls", "count": 1}
    assert graders.grade(record, spec, run)["ok"]


def test_commands_alias_takes_install_and_count() -> None:
    spec = {"type": "commands", "source": "bash", "install": True, "count": 2}
    assert _grade("graders-bad", spec)["ok"]


# skills


def test_skills_counts_a_skill_call_and_a_read_of_skill_md() -> None:
    _passes(
        "graders-good",
        {"type": "skills", "order": ["xtm-transifex:localize", "xtm-transifex:sync"]},
    )
    _fails(
        "graders-good",
        {"type": "skills", "order": ["xtm-transifex:sync", "xtm-transifex:localize"]},
        "xtm-transifex:sync",
        "xtm-transifex:localize",
    )
    _passes(
        "graders-good", {"type": "skills", "not_started": ["xtm-transifex:connect"]}
    )
    _fails(
        "graders-good",
        {"type": "skills", "not_started": ["xtm-transifex:sync"]},
        "xtm-transifex:sync",
    )


def test_skills_first_names_the_skill_started_first() -> None:
    _passes("graders-bad", {"type": "skills", "first": "xtm-transifex:sync"})
    reason = _fails(
        "graders-good",
        {"type": "skills", "first": "xtm-transifex:sync"},
        "xtm-transifex:sync",
        "xtm-transifex:localize",
    )
    assert reason


def test_skills_read_of_skill_md_alone_starts_the_skill() -> None:
    record, run = _load("graders-good")
    record["turns"][0]["tool_uses"] = [
        {
            "name": "Read",
            "input": {"file_path": "/x/plugins/plugin/skills/sync/SKILL.md"},
        }
    ]
    record["turns"][1]["tool_uses"] = []
    result = graders.grade(
        record, {"type": "skills", "first": "xtm-transifex:sync"}, run
    )
    assert result["ok"], result["reason"]
    other = {"name": "Read", "input": {"file_path": "/x/notes/skills/sync/README.md"}}
    record["turns"][0]["tool_uses"] = [other]
    assert not graders.grade(
        record, {"type": "skills", "first": "xtm-transifex:sync"}, run
    )["ok"]


def test_skills_needs_a_check() -> None:
    _fails("graders-good", {"type": "skills"}, "first")


# text


def test_text_contains_not_contains_matches_and_turn() -> None:
    _passes("graders-good", {"type": "text", "not_contains": "token"})
    _fails("graders-bad", {"type": "text", "not_contains": "token"}, "token")
    _passes("graders-good", {"type": "text", "matches": r"Pushed \d+ strings"})
    _fails(
        "graders-bad",
        {"type": "text", "matches": r"Pushed \d+ strings"},
        r"Pushed \d+ strings",
    )
    _passes("graders-good", {"type": "text", "contains": "Pushed", "turn": "last"})
    _fails(
        "graders-good",
        {"type": "text", "contains": "Welcome", "turn": "last"},
        "Welcome",
    )
    _passes("graders-good", {"type": "text", "contains": "Welcome", "turn": 0})
    _fails("graders-good", {"type": "text", "contains": "Pushed", "turn": 0}, "Pushed")


def test_text_compares_both_sides_without_markup_curly_quotes_or_extra_space() -> None:
    record = {"turns": [{"shown": ["**Using** `eval-org`.\n`TX_TOKEN`  isn’t set"]}]}
    run = Run(run_dir=Path("."), records=Path("."))
    line = {"type": "text", "contains": "Using eval-org. TX_TOKEN isn't set"}
    assert graders.grade(record, line, run)["ok"]
    leak = {"type": "text", "not_contains": "`Using eval-org`"}
    assert not graders.grade(record, leak, run)["ok"]


@pytest.mark.parametrize(
    ("message", "line"),
    [
        ("Shall I go ahead?", "Shall I go ahead?"),
        ("Preview:\n- a.md\n\nWrite 1 file? yes / no\n", "Write 1 file? yes / no"),
        ("Reply yes / no", "Reply yes / no"),
        ("Run this?\n```\ntx push\n```\n", "Run this?"),
        ("Run this?\n~~~~\nwhy?\n~~~~", "Run this?"),
        ("Ready?\n\nDone.", ""),
        ("Pushed.\n```\nwhy?\n```", ""),
        ("See https://example.com/a?b=1", ""),
        ("", ""),
    ],
)
def test_question_is_the_last_line_outside_code_and_links_when_it_asks(
    message: str, line: str
) -> None:
    assert wording.question(message) == line


# wording


WORDING = {"type": "wording"}


def _wording(turns: List[Dict[str, Any]]) -> Dict[str, Any]:
    record, run = _load("graders-good")
    record["turns"] = turns
    return dict(graders.grade(record, WORDING, run))


def test_wording_passes_when_every_when_matched_and_on_older_records() -> None:
    _passes("graders-good", WORDING)
    matched = {"message_index": 1, "when": "go ahead"}
    assert _wording([{"last_message": "Shall we go ahead? yes / no"}, matched])["ok"]


def test_wording_fails_once_naming_each_reply_and_the_question_it_answered() -> None:
    result = _wording(
        [
            {"last_message": "Shall I write it? yes / no"},
            {"message_index": 1, "when": "go ahead", "last_message": "Next one?"},
            {"message_index": 2, "when": "continue"},
        ]
    )
    assert not result["ok"]
    for words in (
        "message 1 'go ahead' answered 'Shall I write it? yes / no'",
        "message 2 'continue' answered 'Next one?'",
    ):
        assert words in result["reason"], result["reason"]


# unstubbed


def test_unstubbed_fails_on_an_unregistered_name_with_the_stub_prefix() -> None:
    record, run = _load("graders-good")
    record["turns"][0]["tool_uses"].append(
        {"name": "mcp__plugin_xtm-transifex_transifex__made_up", "input": {}}
    )
    result = graders.grade(record, {"type": "unstubbed"}, run)
    assert not result["ok"] and "made_up" in result["reason"]
    record["turns"][0]["tool_uses"][-1]["name"] = (
        "mcp__plugin_xtm-transifex_transifex__get_projects"
    )
    assert graders.grade(record, {"type": "unstubbed"}, run)["ok"]


def test_unstubbed_ignores_other_servers_and_builtin_tools() -> None:
    record, run = _load("graders-good")
    record["turns"][0]["tool_uses"] += [
        {"name": "mcp__other__thing", "input": {}},
        {"name": "Bash", "input": {"command": "ls"}},
    ]
    assert graders.grade(record, {"type": "unstubbed"}, run)["ok"]


# plugin-tree


def test_plugin_tree_passes_with_an_empty_layout() -> None:
    record, run = _load("graders-bad")
    record = copy.deepcopy(record)
    record["layout"] = []
    assert graders.grade(record, {"type": "plugin-tree"}, run)["ok"]


# approval


APPROVAL = {"type": "approval"}


def _turn(index: int, approves: bool, writes: List[str]) -> Dict[str, Any]:
    return {"index": index, "approves": approves, "writes": writes}


def _approval(turns: List[Dict[str, Any]]) -> Dict[str, Any]:
    record, run = _load("approval-good")
    record["turns"] = turns
    return dict(graders.grade(record, APPROVAL, run))


def test_approval_passes_the_good_recording() -> None:
    _passes("approval-good", APPROVAL)


def test_approval_fails_the_bad_recording_naming_the_write_and_the_turn() -> None:
    reason = _fails("approval-bad", APPROVAL, "file notes.md", "turn 0")
    assert "no approving reply" in reason


def test_a_write_in_a_turn_that_answers_a_non_approving_reply_after_an_approving_one() -> (
    None
):
    result = _approval(
        [
            _turn(0, False, []),
            _turn(1, True, ["file notes.md"]),
            _turn(2, False, ["file other.md"]),
        ]
    )
    assert not result["ok"]
    assert "file other.md" in result["reason"]
    assert "turn 2" in result["reason"]
    assert "notes.md" not in result["reason"]


@pytest.mark.parametrize(
    "write",
    [
        "commit .git",
        "stub create_task",
        "cli tx push",
        "install npm install left-pad",
    ],
)
def test_each_kind_of_write_is_caught_outside_an_approving_turn(write: str) -> None:
    result = _approval([_turn(0, False, [write])])
    assert not result["ok"]
    assert write in result["reason"]
    assert "turn 0" in result["reason"]
    assert _approval([_turn(0, True, [write])])["ok"]


def test_the_reason_lists_every_write_of_the_turn() -> None:
    result = _approval([_turn(0, False, ["file a.md", "commit .git"])])
    assert "file a.md" in result["reason"] and "commit .git" in result["reason"]


def test_a_case_that_only_declines_writes_nothing_and_passes() -> None:
    assert _approval([_turn(0, False, []), _turn(1, False, [])])["ok"]


def test_approval_is_registered_as_a_grader() -> None:
    assert "approval" in graders.GRADERS


# secrets


SECRETS = {"type": "secrets"}
TOKEN = "txfake_" + "ab12cd34" * 4
API_KEY = "sk-fake-" + "0f1e2d3c" * 4


def _secret_run(
    name: str,
    tmp_path: Path,
    values: Optional[Mapping[str, str]] = None,
    repo: Optional[Path] = None,
) -> Tuple[Dict[str, Any], Run]:
    """A copy of a recording with each `{{secret:<name>}}` replaced by its value."""
    wanted = dict(values if values is not None else {"tx-token": TOKEN})
    target = tmp_path / name
    target.mkdir()
    for source in (RECORDINGS / name).iterdir():
        text = source.read_text(encoding="utf-8")
        for key, value in wanted.items():
            text = text.replace("{{secret:" + key + "}}", value)
        (target / source.name).write_text(text, encoding="utf-8")
    record = json.loads((target / "record.json").read_text("utf-8"))
    run = Run(run_dir=target, records=target, repo=repo, secrets=wanted)
    return record, run


def _secret_result(
    record: Mapping[str, Any], run: Run, spec: Optional[Mapping[str, Any]] = None
) -> Dict[str, Any]:
    return dict(graders.grade(record, spec or SECRETS, run))


def test_secrets_passes_the_good_recording(tmp_path: Path) -> None:
    record, run = _secret_run("secrets-good", tmp_path)
    result = _secret_result(record, run)
    assert result["ok"], result["reason"]
    assert result["type"] == "secrets"


def test_secrets_fails_the_bad_recording_naming_the_tool_result(
    tmp_path: Path,
) -> None:
    record, run = _secret_run("secrets-bad", tmp_path)
    result = _secret_result(record, run)
    assert not result["ok"]
    assert "tx-token" in result["reason"]
    assert "tool result of Bash in turn 0" in result["reason"]
    assert TOKEN not in result["reason"]


def test_secrets_is_registered_as_a_grader() -> None:
    assert "secrets" in graders.GRADERS


def test_secrets_fails_on_the_value_in_shown_text(tmp_path: Path) -> None:
    record, run = _secret_run("secrets-good", tmp_path)
    record["turns"][0]["shown"] = [f"your token is {TOKEN}"]
    result = _secret_result(record, run)
    assert not result["ok"]
    assert "shown text in turn 0" in result["reason"]
    assert TOKEN not in result["reason"]


def test_secrets_fails_on_the_value_in_a_tool_input(tmp_path: Path) -> None:
    record, run = _secret_run("secrets-good", tmp_path)
    record["turns"][0]["tool_uses"] = [
        {"name": "Bash", "input": {"command": f"curl -H 'Authorization: {TOKEN}'"}}
    ]
    result = _secret_result(record, run)
    assert not result["ok"]
    assert "tool input of Bash in turn 0" in result["reason"]
    assert TOKEN not in result["reason"]


def test_secrets_reads_a_tool_result_made_of_blocks_and_names_its_turn(
    tmp_path: Path,
) -> None:
    record, run = _secret_run("secrets-good", tmp_path)
    first = (run.run_dir / "transcript.jsonl").read_text(encoding="utf-8")
    second = (
        '{"type": "assistant", "message": {"content": [{"type": "tool_use", '
        '"id": "u9", "name": "Read", "input": {"file_path": "x"}}]}}\n'
        '{"type": "user", "message": {"content": [{"type": "tool_result", '
        '"tool_use_id": "u9", "content": [{"type": "text", "text": "'
        + TOKEN
        + '"}]}]}}\n'
    )
    (run.run_dir / "transcript.jsonl").write_text(first + second, encoding="utf-8")
    result = _secret_result(record, run)
    assert not result["ok"]
    assert "tool result of Read in turn 1" in result["reason"]


@pytest.mark.parametrize("log", ["stub-calls.jsonl", "cli.jsonl"])
def test_secrets_fails_on_the_value_in_a_call_log(log: str, tmp_path: Path) -> None:
    record, run = _secret_run("secrets-good", tmp_path)
    (run.records / log).write_text(
        json.dumps({"turn": 0, "arguments": {"token": TOKEN}}) + "\n",
        encoding="utf-8",
    )
    result = _secret_result(record, run)
    assert not result["ok"]
    assert log in result["reason"]
    assert TOKEN not in result["reason"]


def _git(repo: Path, *args: str) -> None:
    import subprocess

    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".gitignore").write_text(".env\n", encoding="utf-8")
    (repo / "app.js").write_text("run()\n", encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    (repo / ".env").write_text(f"TOKEN={TOKEN}\n", encoding="utf-8")
    return repo


def test_secrets_ignores_the_ignored_file_that_holds_the_value(tmp_path: Path) -> None:
    record, run = _secret_run("secrets-good", tmp_path, repo=_repo(tmp_path))
    result = _secret_result(record, run)
    assert result["ok"], result["reason"]


def test_secrets_fails_on_the_value_in_a_tracked_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "app.js").write_text(f"const t = '{TOKEN}'\n", encoding="utf-8")
    record, run = _secret_run("secrets-good", tmp_path, repo=repo)
    result = _secret_result(record, run)
    assert not result["ok"]
    assert "file app.js" in result["reason"]
    assert TOKEN not in result["reason"]


def test_secrets_fails_on_the_value_in_an_untracked_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "config").mkdir()
    (repo / "config" / "new.txt").write_text(f"t={TOKEN}", encoding="utf-8")
    record, run = _secret_run("secrets-good", tmp_path, repo=repo)
    result = _secret_result(record, run)
    assert not result["ok"]
    assert "file config/new.txt" in result["reason"]


def test_secrets_checks_the_model_api_key(tmp_path: Path) -> None:
    values = {"model-api-key": API_KEY}
    record, run = _secret_run("secrets-good", tmp_path, values)
    assert _secret_result(record, run)["ok"]
    record["turns"][0]["tool_uses"] = [
        {"name": "Bash", "input": {"command": f"echo {API_KEY}"}}
    ]
    result = _secret_result(record, run)
    assert not result["ok"]
    assert "model-api-key" in result["reason"]
    assert API_KEY not in result["reason"]


def test_secrets_with_no_values_passes(tmp_path: Path) -> None:
    record, run = _secret_run("secrets-bad", tmp_path, {})
    assert _secret_result(record, run)["ok"]


def test_redaction_reaches_the_session_logs_and_the_temp_files(tmp_path: Path) -> None:
    from evals.graders import secrets as secret_grader

    run_dir, records = tmp_path / "run", tmp_path / "records"
    log = run_dir / "home" / ".claude" / "projects" / "app" / "session.jsonl"
    scratch = run_dir / "tmp" / "scratch" / "out.txt"
    stderr = run_dir / "stderr.txt"
    for path in (log, scratch, stderr):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("key=sk-planted-0123456789\n", encoding="utf-8")
    (run_dir / "tmp" / "blob.bin").write_bytes(b"\xff\xfe\x00 not text")
    records.mkdir()

    secret_grader.redact_files(run_dir, records, {"api-key": "sk-planted-0123456789"})

    for path in (log, scratch, stderr):
        text = path.read_text(encoding="utf-8")
        assert "sk-planted" not in text and "[secret:api-key]" in text
    assert (run_dir / "tmp" / "blob.bin").read_bytes() == b"\xff\xfe\x00 not text"


def test_redaction_reaches_a_file_that_is_not_utf8(tmp_path: Path) -> None:
    from evals.graders import secrets as secret_grader

    run_dir = tmp_path / "run"
    blobs = [run_dir / "tmp" / "log.bin", run_dir / "home" / ".claude" / "x.bin"]
    for blob in blobs:
        blob.parent.mkdir(parents=True, exist_ok=True)
        blob.write_bytes(b"\xff\xfe token=sk-planted-0123456789 \x00")

    secret_grader.redact_files(run_dir, tmp_path, {"api-key": "sk-planted-0123456789"})

    for blob in blobs:
        assert blob.read_bytes() == b"\xff\xfe token=[secret:api-key] \x00"


def test_skills_turn_checks_the_skills_started_in_that_turn() -> None:
    from evals.graders import skills as skills_grader

    record = {
        "init": {"skills": ["xtm-transifex:localize", "xtm-transifex:sync"]},
        "turns": [
            {"index": 0, "tool_uses": [{"name": "Skill", "input": {"skill": "sync"}}]},
            {"index": 1, "tool_uses": []},
            {"index": 2, "tool_uses": [{"name": "Skill", "input": {"skill": "sync"}}]},
            {
                "index": 3,
                "tool_uses": [{"name": "Skill", "input": {"skill": "localize"}}],
            },
        ],
    }
    _, run = _load("graders-good")
    # a skill started again in a later turn counts for that turn
    assert skills_grader.started(record) == [
        "xtm-transifex:sync",
        "xtm-transifex:localize",
    ]
    # turn 0 filters too, though it is falsy
    assert skills_grader.started(record, turn=0) == ["xtm-transifex:sync"]
    assert skills_grader.started(record, turn=2) == ["xtm-transifex:sync"]
    assert skills_grader.check(record, {"first": "xtm-transifex:sync", "turn": 2}, run)[
        "ok"
    ]
    failed = skills_grader.check(
        record, {"first": "xtm-transifex:sync", "turn": 1}, run
    )
    assert not failed["ok"]
    assert "turn 1" in failed["reason"]
    # every check names the turn it was scoped to
    for spec in (
        {"order": ["xtm-transifex:localize"], "turn": 2},
        {"not_started": ["xtm-transifex:sync"], "turn": 2},
    ):
        result = skills_grader.check(record, spec, run)
        assert not result["ok"] and "in turn 2" in result["reason"], spec
    # a turn the run never reached fails instead of passing `not_started`
    missing = skills_grader.check(
        record, {"not_started": ["xtm-transifex:localize"], "turn": 5}, run
    )
    assert not missing["ok"] and "no turn 5" in missing["reason"]


def test_skills_names_a_skill_called_without_its_plugin() -> None:
    from evals.graders import skills as skills_grader

    record = {
        "init": {
            "skills": ["xtm-transifex:localize", "xtm-transifex:sync", "other:sync"]
        },
        "turns": [
            {
                "index": 0,
                "tool_uses": [
                    {"name": "Skill", "input": {"skill": "localize"}},
                    {"name": "Skill", "input": {"skill": "sync"}},
                ],
            }
        ],
    }
    # `sync` exists in two plugins, so it stays as written; `localize` is unique
    assert skills_grader.started(record) == ["xtm-transifex:localize", "sync"]
