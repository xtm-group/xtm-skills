"""The shell commands the shipped skill text writes out run the same on macOS,
Linux and Git Bash, one command per call, and never read files through the
shell: the host's file tools do that.

Each inline code span of every shipped Markdown file is checked. A span that
names a file tool alone (`grep`) is a mention, not a command. A `grep` with its
options before the pattern and paths is the search a host with no file-search
tool runs, so it passes.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Iterator, List, Tuple

import pytest

PLUGIN = Path(__file__).resolve().parent.parent / "plugin"
SPAN = re.compile(r"`([^`\n]+)`")
# tools that read, list, search or measure files: the host's file tools do that
FILE_TOOLS = {
    "cat", "head", "tail", "wc", "grep", "egrep", "rg", "find", "awk", "xargs",
    "sed", "ls", "less", "more", "stat", "du", "tree",
}  # fmt: skip
# the first word of a command the skills write out
COMMANDS = {
    "cd", "git", "tx", "mktemp", "cp", "mkdir", "test", "python3", "python",
    "py", "<python>", "<interpreter>", "'<env", "winget", "brew", "sudo",
    "xcode-select", "claude", "npx", "npm",
}  # fmt: skip
GNU_ONLY = re.compile(
    r"\bsed -i\b|\bgrep -P\b|\breadlink -f\b|\bstat -c\b|\bdate -d\b|-printf\b"
)
# spans that name a form only to forbid it, and the one listing a step names
ALLOWED = {
    "ls -A",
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
# the one written-out pipe: it drops the mode line a created file adds
PIPE = "| sed '/^new file mode/d' > '<folder>/change.diff'"
LEADING_CD = re.compile(r"^cd '[^']*' &&(?: |$)")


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


def _problems() -> List[str]:
    found = []
    for where, _, span in _spans():
        if span in ALLOWED:
            continue
        words = span.split()
        if words[:1] == ["grep"] and _options_first(_bare(span).split()[1:]):
            continue
        if len(words) > 1 and words[0] in FILE_TOOLS:
            found.append(f"{where}: a file read through the shell: {span}")
            continue
        if GNU_ONLY.search(span):
            found.append(f"{where}: a GNU-only form: {span}")
        command = LEADING_CD.sub("", span)
        first = command.split()[0] if command.split() else ""
        if not words or not (words[0] in COMMANDS or first.startswith("../../")):
            continue
        rest = _bare(command.replace(PIPE, ""))
        for joiner in ("&&", "||", ";", " | "):
            if joiner in rest:
                found.append(f"{where}: a joined command ({joiner.strip()}): {span}")
    return found


def test_the_skills_write_out_portable_single_commands() -> None:
    assert _problems() == []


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
