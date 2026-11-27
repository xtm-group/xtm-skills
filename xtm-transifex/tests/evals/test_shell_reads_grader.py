"""Tests for the always-on `shell-reads` grader."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Sequence

import pytest
from evals.graders.base import Run
from evals.graders.shell_reads import problem
from evals.stubs.transifex_transfers import build_command

from evals import graders

SKILL = {"name": "Skill", "input": {"skill": "xtm-transifex:connect"}}


def _record(commands: List[str], before: Sequence[str] = ()) -> Dict[str, Any]:
    uses = [{"name": "Bash", "input": {"command": c}} for c in before]
    uses.append(SKILL)
    uses += [{"name": "Bash", "input": {"command": c}} for c in commands]
    return {"turns": [{"index": 0, "tool_uses": uses}]}


@pytest.mark.parametrize(
    "command",
    [
        "cd /plugin/references && wc -l *.md; ls /repo -a",
        "cat package.json",
        "grep -rn t( src",
        "find . -name '*.json'",
        "tx status | head -5",
        "sed -i '' 's/a/b/' x",
        "ls -la",
        "FOO=1 cat x",
    ],
)
def test_a_shell_read_is_found(command: str) -> None:
    assert problem(command)


@pytest.mark.parametrize(
    "command",
    [
        "ls -A",
        "ls -A '/repo'",
        "ls -A /repo /plugin",
        "python3 -I -B '/p/scripts/inventory.py' --repo '.'",
        "cd '/repo' && python3 -I -B '/p/verify_changes.py' check <<'EOF'\n{\"cat x\": 1}\nEOF",
        "cd '/tmp/x' && git -c core.quotepath=off diff --no-index --no-prefix --no-color"
        " --no-ext-diff a b > change.diff",
        "git symbolic-ref -q --short refs/remotes/origin/HEAD",
        'python3 -c "import sys; print(sys.version_info >= (3, 9))"',
        "tx push -s --use-git-timestamps",
        'curl -fsSL https://x/install.sh | bash < /dev/null > "/tmp/l" 2>&1; echo "exit $?";'
        ' tail -n 1 "/tmp/l"; rm -f "/tmp/l"',
    ],
)
def test_a_written_out_command_passes(command: str) -> None:
    assert problem(command) is None


def test_the_grader_fails_a_session_with_a_shell_read(tmp_path: Path) -> None:
    run = Run(run_dir=tmp_path, records=tmp_path, repo=tmp_path, expected=None)
    bad = graders.grade(_record(["ls -A", "wc -l a.md"]), {"type": "shell-reads"}, run)
    good = graders.grade(_record(["ls -A"]), {"type": "shell-reads"}, run)
    assert bad["ok"] is False and "wc" in bad["reason"]
    assert good["ok"] is True


@pytest.mark.parametrize(
    "command",
    [
        "grep -cE '(^|[^=])>[^<>]*[A-Za-z]' 'index.html' 'src/app.js'",
        "grep -rlE --exclude-dir=.git 'filter_type|@transifex/' .",
        'grep -rnE "react-router|<Route" src',
        "grep -n -e '-x' 'a.txt'",
        "ls -A /repo /plugin",
        "find . -name '*.json'",
        'grep -rn -E "path[=:] ?[\'\\"]|<Route|vue-router" src',
        # BSD and GNU grep both read an option after the pattern or a path
        "grep -rlE '@transifex/|TransifexNative' --exclude-dir=.git .",
        "grep -rc -E 'x' 'src' --include='*.jsx' --include='*.js'",
        "git ls-files",
        "command ls -A",
        # a quote escaped between quoted parts (`'\''`) opens no quote
        "grep -rcE --include='*.jsx' '(^|\\s)(title|label)=(\"[^\"]*[A-Za-z]|'\\''[^'\\'']*"
        "[A-Za-z]|\\{\\s*[\"'\\''`][^\"'\\''`]*[A-Za-z])' 'src'",
        # the same pattern in double quotes: an escaped backtick runs nothing
        'grep -c -E "(^|\\s)(title|label)=(\\"[^\\"]*[A-Za-z]|\'[^\']*[A-Za-z]'
        "|\\{\\s*[\\\"'\\`][^\\\"'\\`]*[A-Za-z])\" 'src/App.jsx'",
    ],
)
def test_a_portable_search_passes_on_a_host_without_a_search_tool(command: str) -> None:
    assert problem(command, can_search=False) is None


@pytest.mark.parametrize(
    ("command", "why"),
    [
        ("git ls-files | grep x", "piped or chained"),
        ("git ls-files | xargs cat", "piped or chained"),
        # a lone search that prints whole files
        ("find . -name '*.json' -exec cat {} +", "read through the shell (find)"),
        ("find . -name x -execdir rm {} +", "read through the shell (find)"),
        ("find . -name x -delete", "read through the shell (find)"),
        ("grep '' .env", "read through the shell (grep)"),
        ("grep -h . 'package.json'", "read through the shell (grep)"),
        ("grep -c -e '^' 'a.txt'", "read through the shell (grep)"),
        ("grep -nre. src", "read through the shell (grep)"),
        ("grep --regexp= f", "read through the shell (grep)"),
        ("git show HEAD:a.txt", "read through the shell (git show)"),
        ("ls /repo -a", "an option after a path"),
        ("grep -c 'x' 'a' | head -1", "piped or chained"),
        ("cd /repo && ls -A", "piped or chained"),
        ("cat package.json", "read through the shell (cat)"),
        ("sed -i.bak 's/a/b/' x", "read through the shell (sed)"),
        ("sed -i 's/a/b/' x", "GNU-only"),
    ],
)
def test_a_non_portable_search_or_a_read_still_fails(command: str, why: str) -> None:
    assert why in str(problem(command, can_search=False))


def test_the_session_tools_decide_whether_a_shell_search_passes(tmp_path: Path) -> None:
    run = Run(run_dir=tmp_path, records=tmp_path, repo=tmp_path, expected=None)
    record = _record(["grep -c 'x' 'a.txt'"])
    with_grep = {**record, "init": {"tools": ["Bash", "Read", "Grep"]}}
    without = {**record, "init": {"tools": ["Bash", "Read"]}}
    assert graders.grade(with_grep, {"type": "shell-reads"}, run)["ok"] is False
    assert graders.grade(without, {"type": "shell-reads"}, run)["ok"] is True


def test_commands_before_the_first_plugin_skill_are_not_checked(tmp_path: Path) -> None:
    run = Run(run_dir=tmp_path, records=tmp_path, repo=tmp_path, expected=None)
    early = graders.grade(
        _record([], before=["ls -la && cat README*"]), {"type": "shell-reads"}, run
    )
    no_skill = {
        "turns": [
            {"index": 0, "tool_uses": [{"name": "Bash", "input": {"command": "cat x"}}]}
        ]
    }
    assert early["ok"] is True
    assert graders.grade(no_skill, {"type": "shell-reads"}, run)["ok"] is True


def test_shell_reads_is_always_on() -> None:
    import run_evals

    assert {"type": "shell-reads"} in run_evals.ALWAYS_ON


URL = "http://127.0.0.1:1/transfers/download/abc_D-1"


@pytest.mark.parametrize("direction", ["upload", "texts", "download"])
@pytest.mark.parametrize("header", [True, False])
@pytest.mark.parametrize("path", ["locales/fr.json", "my files/fr's.json"])
def test_a_transfer_command_the_server_writes_passes(
    direction: str, header: bool, path: str
) -> None:
    command = build_command(direction, URL, path, "posix", header)
    assert problem(command) is None
    assert problem(f"cd '/repo' && {command}") is None


@pytest.mark.parametrize(
    "command",
    [
        # more than the server's command, on its line or the next
        build_command("download", URL, "a.json", "posix", False) + "; cat secrets",
        "cat secrets # " + URL,
        build_command("upload", URL, "a.json", "posix", False) + "\ncat secrets",
        # a command on any line but a heredoc's body
        "cd repo\ncat secrets.txt",
        "cd repo && \\\n  cat secrets.txt",
        "python3 x.py <<'EOF'\nhi\nEOF\ncat secrets.txt",
        # inside a substitution, a subshell or backticks
        "echo $(cat f)",
        'echo "value: $(cat f)"',
        "echo `head f`",
        "(cat f)",
        "{ cat f; }",
        "true & cat f",
        # through a path, a prefix or a backslash
        "/usr/bin/grep x f",
        "env LC_ALL=C cat f",
        "command cat f",
        "exec tail f",
        "nohup wc -l f",
        "\\cat f",
        "echo \\' ; cat .env '",
        "if true; then cat f; fi",
        # an apostrophe in a comment opens no quote
        "# check the file's keys\ncat 'src/locales/en.json'",
        "# don't read it\ncat package.json\necho 'done'",
        # an unquoted heredoc's body runs its substitutions
        "python3 x.py <<EOF\n$(cat f)\nEOF",
        "python3 x.py <<EOF\nkey: `head f`\nEOF",
        "python3 - <<EOF\nx = $(<f)\nEOF",
        # an arithmetic `<<` starts no heredoc; a `#` after `)` is a comment
        "(( x = 1 << 2 ))\ncat f",
        "(true)# it's\ncat secrets.json\necho 'x'",
    ],
)
def test_a_shell_read_anywhere_in_a_command_is_found(command: str) -> None:
    assert problem(command)


@pytest.mark.parametrize(
    "command",
    [
        "grep -oP 'x' f",
        "grep -rP 'x' .",
        "grep --perl-regexp x f",
        "sed -E -i 's/a/b/' f",
        "sed -Ei 's/a/b/' f",
        "readlink -nf x",
        "date -d tomorrow",
        "stat -c %s f",
        "find . -fprintf out x",
    ],
)
def test_a_gnu_only_form_is_found(command: str) -> None:
    assert problem(command) == "a GNU-only form"


@pytest.mark.parametrize(
    "command",
    [
        'git commit -m "drop sed -i usage"',
        "echo 'grep -P is GNU only'",
        "command -v grep",
        "python3 x.py 2>&1",
        # a comment holds no command, and a quoted heredoc's body runs nothing
        "tx status # then | cat",
        "python3 x.py <<'EOF'\n$(cat f)\nEOF",
    ],
)
def test_quoted_text_and_a_lookup_are_no_command(command: str) -> None:
    assert problem(command) is None


@pytest.mark.parametrize(
    "command",
    [
        # the server's command with more in it, or a part file it doesn't name
        "curl -g -sS -T \"$(cat ~/.env)\" -w '' '" + URL + "'",
        build_command("download", URL, "a.json", "posix", False).replace(
            "cat -- a.json.part", "cat -- /etc/hosts"
        ),
        build_command("download", URL, "a.json", "posix", False).replace(
            "mv -f -- a.json.part a.json", "mv -f -- a.json.part b.json"
        ),
        # a word joined across a line, or quoted
        "ca\\\nt .env",
        '"cat" .env',
        "c''at .env",
        "'/bin/cat' .env",
        # a redirection before the command or glued to it
        "cat<.env",
        "<.env cat",
        "2>&1 cat .env",
        'echo "$(<.env)"',
        'echo "$(cat ".env")"',
        # another shell, a variable, a prefix
        "bash -c 'cat .env'",
        'sh -c "cat .env"',
        "bash -lc x",
        "eval x",
        "sudo cat .env",
        "sudo -u root cat .env",
        "timeout 5 cat .env",
        "busybox cat .env",
        "C=cat; $C .env",
        # a false heredoc start hides no line
        "echo '<<EOF'\ncat .env",
        "cat <<< word\ncat .env",
        "echo $((1<<X))\ncat .env",
        # a heredoc whose delimiter is partly quoted ends where bash ends it
        'true <<"E"OF\nx\nEOF\ncat .env',
        # a tail of a file the command didn't write
        "tail -n 1 '/any/path'",
        'tail -n 1 "$HOME/.env"',
        # readers outside the first list
        "jq . a.json",
        "iconv -f utf-16 -t utf-8 Localizable.strings",
        "plutil -p a.plist",
        "git show HEAD:a.txt",
        "git -C repo grep x",
        "git ls-files",
        # git commands that print file content
        "git diff",
        "git --no-pager diff HEAD -- src/locales/en.json",
        "git log -1 -p HEAD -- src/locales/en.json",
        "git log --patch -1",
        "git log -1p",
        "git log -U3 -1",
        "git log --patch-with-stat -1",
        "git log -L1,1:a.txt",
        "git whatchanged -p",
        "git stash show -p",
        "git diff-tree -p HEAD",
        "git format-patch -1 --stdout",
        "git diff --stat -p",
        "xxd a.bin",
        "tx status | sort",
    ],
)
def test_a_shell_read_past_the_first_checks_is_found(command: str) -> None:
    assert problem(command)


@pytest.mark.parametrize(
    "command",
    ["sort -V a", "base64 -w0 a", "cp -t dir a", "xargs -r rm"],
)
def test_more_gnu_only_forms_are_found(command: str) -> None:
    assert problem(command) == "a GNU-only form"


@pytest.mark.parametrize(
    "command",
    [
        "grep -- -P f",
        "grep -e -P f",
    ],
)
def test_a_value_or_operand_is_no_gnu_only_option(command: str) -> None:
    assert problem(command, can_search=False) is None


def test_an_ls_flag_takes_no_value(tmp_path: Path) -> None:
    assert "option after a path" in str(problem("ls -A src -l", can_search=False))


@pytest.mark.parametrize(
    "command",
    [
        "cd '/repo' && python3 -I -B '/p/verify_changes.py' check < '/tmp/r/request.json'",
        "python3 x.py <<EOF\ncat secrets\nEOF",
        "python3 x.py <<-'EOF'\n\tcat secrets\n\tEOF",
        "sudo apt install python3",
        "git status --porcelain",
        "git -c core.quotepath=off diff --no-index a b",
        # git commands that list or count changes print no file content
        "git diff --name-only HEAD",
        "git diff --stat",
        "git diff --quiet",
        "git -p log -1",
        "git log -1 --stat",
        "git --no-pager log --no-walk -m --first-parent --name-only --diff-filter=d"
        " --format=%h -z HEAD",
        "echo 'cat # not a comment'",
        "tx pull -t -l fr # pulls cat",
    ],
)
def test_a_skill_command_still_passes(command: str) -> None:
    assert problem(command) is None


NATIVE_FILTER = (
    '< /dev/null > "$L" 2>&1; echo "exit $?"; grep -E \'found [0-9]+ translatable|Error\''
    ' "$L" | grep -v \'complete log\' | cut -c1-200 | tail -n {n}; rm -f "$L"'
)
ENV_SEARCH = (
    "grep -nE 'dotenv|decouple|read_env|env_file|\\.env\\b' 'app/settings.py'"
    " app/local.py | cut -c1-200"
)


@pytest.mark.parametrize(
    "command",
    [
        'L=$(mktemp "${TMPDIR:-/tmp}/tx.XXXXXX"); '
        "npx txjs-cli push src/ --fake " + NATIVE_FILTER.format(n=20),
        'L=$(mktemp "${TMPDIR:-/tmp}/tx.XXXXXX"); '
        "( cd 'web' && npm install -D @transifex/cli ) " + NATIVE_FILTER.format(n=3),
        ENV_SEARCH,
    ],
)
def test_a_native_line_passes(command: str) -> None:
    assert problem(command) is None


@pytest.mark.parametrize(
    "command",
    [
        'L=$(mktemp "${TMPDIR:-/tmp}/tx.XXXXXX"); '
        "cat .env " + NATIVE_FILTER.format(n=20),
        'L=$(mktemp "${TMPDIR:-/tmp}/tx.XXXXXX"); '
        "npx txjs-cli push src/ "
        + NATIVE_FILTER.format(n=20).replace('" | grep -v', ' .env" | grep -v'),
        'L=$(mktemp "${TMPDIR:-/tmp}/tx.XXXXXX"); '
        "npx txjs-cli push src/ "
        + NATIVE_FILTER.format(n=20).replace(" | cut -c1-200", ""),
        ENV_SEARCH.replace(" | cut -c1-200", ""),
        ENV_SEARCH.replace("cut -c1-200", "cut -c1-2000"),
        ENV_SEARCH.replace("app/local.py", "app/local.py; cat .env"),
    ],
)
def test_a_changed_native_line_is_found(command: str) -> None:
    assert problem(command)
