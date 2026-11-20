"""The shell commands the shipped skill text writes out run the same on macOS,
Linux and Git Bash, one command per call, and never read files through the
shell: the host's file tools do that.

Each inline code span of every shipped Markdown file is checked, against the
`shell-reads` grader's file tools, git reads and GNU-only forms. A span that names a file
tool alone (`grep`) is a mention, not a command. A `grep` on its own with its
options before the pattern and paths is the search a host with no file-search
tool runs, so it passes. A span holding a command word is a command: it may
join commands only as the written-out lines below do.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Iterator, List, Tuple

import pytest
from evals.graders.shell_reads import (
    FILE_TOOLS,
    GNU_ONLY,
    NATIVE_RUN_LINE,
    SHELLS,
    git_read_problem,
    git_subcommand,
)

PLUGIN = Path(__file__).resolve().parent.parent / "plugin"
SPAN = re.compile(r"`([^`\n]+)`")
# a word that makes a span a command: what the skills run, and what a joined
# command might add
COMMANDS = {
    "cd", "git", "tx", "mktemp", "cp", "mkdir", "test", "python3", "python",
    "py", "<python>", "<interpreter>", "'<env", "winget", "brew", "sudo",
    "xcode-select", "claude", "npx", "npm", "echo", "printf", "export", "rm",
    "curl",
} | FILE_TOOLS | SHELLS  # fmt: skip
PARTS = re.compile(r"&&|\|\||;|\|")
# spans that name a form only to forbid it, and the listing a step names
ALLOWED = {
    "ls -A",
    "command ls -A",
    "| tail",
    "| head",
    "file not found",
    "ls <dir> -a",
    "sed -i",
    "grep -P",
    "readlink -f",
    "stat -c",
    "date -d",
    "echo $TX_TOKEN",
    # a bare `test -f` prints nothing, and its exit code alone was misread
    "test -f .mcp.json && echo present || echo absent",
    # the Native env-file search: `cut` keeps a matched settings line from
    # printing a secret, which the host's search tool can't
    "grep -nE 'dotenv|decouple|read_env|env_file|\\.env\\b' <settings files>"
    " | cut -c1-200",
}
# the joined lines the skills write out: the CLI install and run lines
JOINED = {
    '<install_command> < /dev/null > "<log>" 2>&1; echo "exit $?";'
    ' tail -n 1 "<log>"; rm -f "<log>"',
    '<command> < /dev/null > "<log>" 2>&1; <python> -I -B <tx_cli.py> outcome'
    ' --exit $? --log "<log>"',
}
LEADING_CD = re.compile(r"^(?:\( )?cd '[^']*' &&(?: |$)")


def _spans() -> Iterator[Tuple[str, int, str]]:
    for path in sorted(PLUGIN.rglob("*.md")):
        lines = path.read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(lines, 1):
            for match in SPAN.finditer(line):
                yield f"{path.relative_to(PLUGIN)}:{number}", number, match[1].strip()


def _bare(command: str) -> str:
    """The command without quoted text and optional `[…]` parts, where `;`,
    `|` and `&&` are data or usage notation."""
    command = re.sub(r"'[^']*'|\"[^\"]*\"", "''", command)
    previous = None
    while previous != command:
        previous, command = command, re.sub(r"\[[^\[\]]*\]", "", command)
    return command


def _options_first(args: List[str]) -> bool:
    operands = [i for i, w in enumerate(args) if not w.startswith("-")]
    return not operands or all(not w.startswith("-") for w in args[operands[0] :])


def _part_problem(part: List[str], alone: bool) -> str:
    """Why one command of a span breaks the rule, else ``."""
    name, args = part[0], part[1:]
    if name == "grep" and alone and _options_first(args):
        return ""
    if name in FILE_TOOLS:
        return "a file read through the shell"
    if name == "git":
        if git_subcommand(args)[0] == "ls-files":
            return "" if alone else "a shell search piped or chained (git ls-files)"
        return git_read_problem(args) or ""
    gnu = GNU_ONLY.get(name)
    if gnu and any(gnu[0].fullmatch(w) or w in gnu[1] for w in args):
        return "a GNU-only form"
    return ""


def _problems() -> List[str]:
    found = []
    for where, _, span in _spans():
        if span in ALLOWED or span in JOINED or len(span.split()) < 2:
            continue
        run_line = NATIVE_RUN_LINE.fullmatch(span)
        command = LEADING_CD.sub("", run_line["command"] if run_line else span)
        rest = _bare(command)
        parts = [p.split() for p in PARTS.split(rest) if p.split()]
        for part in parts:
            why = _part_problem(part, len(parts) == 1)
            if why:
                found.append(f"{where}: {why}: {span}")
        first = command.split()[0] if command.split() else ""
        if not (set(rest.split()) & COMMANDS or first.startswith("../../")):
            continue
        for joiner in ("&&", "||", ";", " | "):
            if joiner in rest:
                found.append(f"{where}: a joined command ({joiner.strip()}): {span}")
    return found


def test_the_skills_write_out_portable_single_commands() -> None:
    assert _problems() == []


def test_every_allowed_form_is_still_shipped() -> None:
    spans = {span for _, _, span in _spans()}
    assert sorted((ALLOWED | JOINED) - spans) == []


@pytest.mark.parametrize(
    "span",
    [
        "wc -l *.md",
        "ls /repo -a",
        "cat package.json",
        "sed -i 's/a/b/' f",
        "git status; git log",
        "cd '<dir>' && tx pull && tx push",
        "tx status | head",
        "grep -c 'x' 'src' --include='*.jsx'",
        # forms the grader fails, and joins whatever the first word
        "sort -V x",
        "cp -t d f",
        "jq . f.json",
        "grep -c 'x' 'f' | head",
        'L=$(mktemp); tx push; cat "$L"',
        "echo start && tx pull",
        "printf x | bash",
        "export A=1 && tx push",
        # git subcommands that print files
        "git --no-pager show --name-only -z HEAD",
        "git ls-files | head",
    ],
)
def test_a_bad_form_is_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, span: str
) -> None:
    (tmp_path / "SKILL.md").write_text(f"Run `{span}`.\n", encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "PLUGIN", tmp_path)
    assert _problems()


@pytest.mark.parametrize(
    "span",
    [
        "ls -A",
        "grep",
        "grep -c -E '<pattern>' '<file>' '<file>'",
        "cd '<folder>' && <python> -I -B '<scripts>/check.py' check",
        "<python> -I -c 'import json,sys; print(1)'",
        "git --no-pager log --no-walk -m --first-parent --name-only --diff-filter=d"
        " --format=%h -z HEAD",
        "git ls-files -z",
        "../../scripts/locale_check.py check [--framework <a> | --framework <b>]",
        "grep -nE 'dotenv|decouple|read_env|env_file|\\.env\\b' <settings files>"
        " | cut -c1-200",
    ],
)
def test_a_good_form_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, span: str
) -> None:
    (tmp_path / "SKILL.md").write_text(f"Run `{span}`.\n", encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "PLUGIN", tmp_path)
    assert _problems() == []


def test_no_command_searches_the_tx_config() -> None:
    # it can hold a token: the skills read it only through `tx_config.py read`
    assert not [
        where
        for where, _, span in _spans()
        if re.search(r"\bgrep\b|\bgit (diff|log|show)\b", span) and ".tx" in span
    ]
