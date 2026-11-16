"""`shell-reads` grader, always on: the agent reads, lists, searches and
measures files with the host's file tools, never through the shell, and runs
no GNU-only form, so what it does works on macOS, Linux and Git Bash alike.

Only commands from the first `transifex:` skill on are checked: before it,
no shipped text has told the agent anything. Every line of a Bash command is
read but a heredoc's body (data), past the `$(...)` and backtick commands of
a body whose delimiter isn't quoted, which bash runs; a line ending in `\\`
joins the next. Quoted text holds no command, but a quoted bare word is that word (`"cat"`, `c''at`)
and a `$(...)` or backtick inside double quotes is a command. The command is
split on `&&`, `||`, `;`, `|`, `&`, line breaks, parentheses and backticks, so
subshells and command substitutions are parts too; `#` starts a comment, read
in the same left-to-right pass as quotes, so a `'` in a comment opens none. A
part's first word, past redirections, assignments, shell keywords and commands
that run the next one (`env`, `sudo`, `timeout` and the like), without its
directory, names what it runs. A part fails the session when that is a file
tool, a `git` subcommand that prints files (`show`, `grep`, `cat-file`, `blame`,
a patch from `log` and the like, `git diff` that doesn't only list or compare
copies with `--no-index`), a `$(<file)`, another shell given a
command string (`bash -c`, `eval`) or a variable, so a chain fails only when one
of its parts does; it passes for `ls -A` (or `command ls -A`, past an alias)
with its options first (the listing a step names), the `sed` that drops a created file's
mode line from a generated diff and the `tail` of the log the `tx` CLI install
line writes. A transfer command the MCP server writes passes when the command
is exactly one it writes. The two Native lines pass as native.md writes them:
the run line when its filter reads only the log it wrote and its own command
passes, and the env-file search when its lines are cut to 200 characters. A
host with no file-search tool (Claude Code from 2.1.300 lists no Grep or Glob)
searches as the skills' reading rule says: one `grep`, `ls`, `find` or
`git ls-files` command on its own, an `ls` with every option before its first
path (macOS `ls` reads none after it; `grep` reads them anywhere), a `find`
that runs, deletes or writes nothing and a `grep` whose pattern doesn't match
every line, so neither prints whole files.
"""

from __future__ import annotations

import re
import shlex
from typing import Any, Dict, List, Mapping, Optional, Pattern, Set, Tuple

from evals.graders.base import GraderResult, Run, fail, ok, tool_uses

__all__ = ["check"]

KIND = "shell-reads"
FILE_TOOLS = {
    "cat", "head", "tail", "wc", "grep", "egrep", "rg", "find", "awk", "xargs",
    "sed", "ls", "less", "more", "stat", "du", "tree", "file", "jq", "iconv",
    "plutil", "xxd", "od", "hexdump", "strings", "sort", "uniq", "cut", "nl",
    "tac", "rev",
}  # fmt: skip
GIT_READS = {"show", "grep", "ls-files", "cat-file", "blame"}
# read by the grader only: the skills show `git diff` to the developer and run
# it only with `--no-index`, on the copies of the edit loop. These print file
# content with a patch option, and `git diff` unless it lists or compares only
GIT_PATCH_READS = {
    "log",
    "whatchanged",
    "stash",
    "diff-tree",
    "diff-index",
    "diff-files",
}
PATCH_OPTIONS = {"-p", "-u", "--cc", "--binary"}
PATCH_PREFIXES = ("--patch", "-U", "--unified", "-L")
DIFF_WITHOUT_CONTENT = {
    "--no-index", "--stat", "--numstat", "--shortstat", "--name-only",
    "--name-status", "--quiet", "--exit-code",
}  # fmt: skip
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
SEARCH_TOOLS = {"grep", "egrep", "ls", "find"}
# the options of a tool whose value is the next word
TAKES_VALUE: Dict[str, Set[str]] = {
    "grep": {"-e", "-f", "-m", "-A", "-B", "-C", "-d", "-D"},
    "egrep": {"-e", "-f", "-m", "-A", "-B", "-C", "-d", "-D"},
}
# a GNU-only form: a command and an option it takes only on GNU, alone or in a
# cluster of short options (`sed -i` with no suffix, `grep -oP`), or the long
# option
GNU_ONLY: Dict[str, Tuple[Pattern[str], Tuple[str, ...]]] = {
    "sed": (re.compile(r"-[A-Za-z]*i"), ("--in-place",)),
    "grep": (re.compile(r"-[A-Za-z]*P[A-Za-z]*"), ("--perl-regexp",)),
    "egrep": (re.compile(r"-[A-Za-z]*P[A-Za-z]*"), ("--perl-regexp",)),
    "readlink": (re.compile(r"-[A-Za-z]*f[A-Za-z]*"), ("--canonicalize",)),
    "stat": (re.compile(r"-[A-Za-z]*c[A-Za-z]*"), ("--format", "--printf")),
    "date": (re.compile(r"-[A-Za-z]*d[A-Za-z]*"), ("--date",)),
    "find": (re.compile(r"-f?printf"), ()),
    "sort": (re.compile(r"-[A-Za-z]*V[A-Za-z]*"), ("--version-sort",)),
    "base64": (re.compile(r"-w\d*"), ("--wrap",)),
    "cp": (re.compile(r"-[A-Za-z]*t"), ("--target-directory",)),
    "mv": (re.compile(r"-[A-Za-z]*t"), ("--target-directory",)),
    "xargs": (re.compile(r"-[A-Za-z]*r[A-Za-z]*"), ("--no-run-if-empty",)),
}
# words that run the command after them, and how many words their options take
PREFIXES = {
    "env", "command", "builtin", "exec", "nohup", "time", "nice", "sudo",
    "timeout", "stdbuf", "busybox", "coproc",
}  # fmt: skip
PREFIX_VALUES = {"nice": {"-n"}, "sudo": {"-u", "-g", "-C", "-h", "-p"}, "exec": {"-a"}}
KEYWORDS = {"{", "!", "if", "then", "else", "elif", "do", "while", "until"}
PLUGIN_SKILL_PREFIX = "transifex:"
SPLIT = re.compile(r"&&|\|\||;;?|\||(?<![>&])&(?![>&])|\n|[()`]")
# what a lone search prints whole files with: a `find` action that runs a
# command, deletes or writes, and a `grep` pattern that matches every line
FIND_ACTIONS = ("-exec", "-ok", "-delete", "-fprint", "-fls")
MATCH_ALL = {"", ".", "^", "$", ".*", "^.*"}
# a short option cluster ending in `-e`, and the pattern attached to it
PATTERN_OPTION = re.compile(r"-[A-Za-df-z]*e(.*)")
# quoted text, `$((...))` and `((...))` (no heredoc), `<<<` (a here-string), a heredoc start
# and its delimiter, a line break
SCAN = re.compile(
    r"'[^']*'|\"(?:[^\"\\]|\\.)*\"|\$?\(\([^)]*\)\)|<<<"
    r"|<<-?[ \t]*(?P<delim>(?:'[^']*'|\"[^\"]*\"|[\w-])+)|(?P<newline>\n)",
    re.S,
)
# a backslash outside quotes escapes the next character, so `\'` opens no
# quote; a comment, read in the same pass, holds no quote
QUOTED = re.compile(
    r"\\.|'[^']*'|\"(?:[^\"\\]|\\.)*\"|(?:^|(?<=[\s;&|()]))#[^\n]*", re.S
)
BARE = re.compile(r"[\w./-]*")
# a command an unquoted heredoc's body runs: `$(...)` or backticks
SUBSTITUTION = re.compile(r"\$\([^)]*\)|`[^`]*`")
REDIRECT = re.compile(r"\d*(?:<<<|<>|>>|>&|<&|&>>|&>|>\||[<>])[ \t]*[^\s<>;&|()]*")
OUTPUT_TARGET = re.compile(r"(?<![<>&\d])>[ \t]*([^\s<>;&|()&]+)")
FILE_SUBSTITUTION = re.compile(r"\$\(\s*<")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=\S*$")
ALLOWED_SED = "'/^new file mode/d'"

# a transfer command the MCP server issues (its ticket URL) runs exactly as the
# stub's `build_command` writes it: one shell word, as `shlex.quote` or a POSIX
# literal writes it, and the part file the download names each time
SERVER_COMMAND = re.compile(r"/transfers/[\w-]+/[\w-]+")
_ARG = r"(?:'[^']*'|\"'\"|\\'|[\w@%+=:,./-])+"
_CURL = r"curl -g -sS(?: -H \"Authorization: Bearer \$TX_TOKEN\")?"
SERVER_SHAPE = re.compile(
    rf"(?:cd {_ARG} && )?(?:"
    rf"{_CURL} -T {_ARG} -w {_ARG} (?P<up>{_ARG})"
    rf"|{_CURL} -X PUT --data-binary {_ARG} -w {_ARG} (?P<put>{_ARG})"
    rf"|tx_http=\$\({_CURL} --create-dirs -o (?P<part>{_ARG}) -w {_ARG} "
    rf"(?P<get>{_ARG})\); case \"\$\?:\$tx_http\" in "
    rf"0:200\) mv -f -- (?P=part) (?P<target>{_ARG});; "
    rf"0:\*\) printf {_ARG} \"\$tx_http\"; cat -- (?P=part); "
    rf"rm -f -- (?P=part); false;; "
    rf"\*\) rm -f -- (?P=part); false;; esac)"
)

NATIVE_RUN_LINE = re.compile(
    r"L=\$\(mktemp \"\$\{TMPDIR:-/tmp\}/tx\.XXXXXX\"\); (?P<command>.+) < /dev/null > \"\$L\" 2>&1; "
    r"echo \"exit \$\?\"; grep -E '[^']*' \"\$L\" \| grep -v 'complete log' "
    r"\| cut -c1-200 \| tail -n \d+; rm -f \"\$L\"",
    re.S,
)
# the Native search keeps `cut` so a matched settings line can't print a secret
NATIVE_ENV_SEARCH = re.compile(
    r"grep -nE 'dotenv\|decouple\|read_env\|env_file\|\\\.env\\b' "
    rf"{_ARG}(?: {_ARG})* \| cut -c1-200"
)


def problem(command: str, can_search: bool = True) -> Optional[str]:
    """Why a Bash command breaks the rule, else None. `can_search` is whether
    the host has a file-search tool, so a shell search has no excuse."""
    text = _without_heredocs(command).replace("\\\n", "").strip()
    if _is_server_command(text):
        return None
    run_line = NATIVE_RUN_LINE.fullmatch(text)
    if run_line:
        return problem(run_line["command"], can_search)
    if NATIVE_ENV_SEARCH.fullmatch(text):
        return None
    masked = QUOTED.sub(_mask, text)
    if FILE_SUBSTITUTION.search(masked):
        return "a file read through the shell (<)"
    written = set(OUTPUT_TARGET.findall(masked))
    parts = [p for p in (p.strip() for p in SPLIT.split(masked)) if p]
    for part in parts:
        words = _command_words(REDIRECT.sub(" ", part))
        if not words:
            continue
        name, args = words[0], _arguments(words[0], words[1:])
        if name.startswith("$"):
            return "a command named by a variable"
        if name == "eval" or (name in SHELLS and any(_has_c(w) for w in args[0])):
            return f"a command run through another shell ({name})"
        if name == "git":
            sub, rest = git_subcommand(words[1:])
            if sub == "ls-files" and not can_search:
                if len(parts) > 1:
                    return "a shell search piped or chained (git ls-files)"
                continue
            found = git_read_problem(words[1:]) or _git_content_read(sub, rest)
            if found:
                return found
            continue
        gnu = GNU_ONLY.get(name)
        if gnu and any(gnu[0].fullmatch(w) or w in gnu[1] for w in args[0]):
            return "a GNU-only form"
        if name not in FILE_TOOLS:
            continue
        if " ".join(words) == f"sed {ALLOWED_SED}":
            continue
        if words[:3] == ["tail", "-n", "1"] and len(words) == 4:
            if words[3] in written and words[3] != "''":
                continue  # the log the command itself wrote
        if words[:2] == ["ls", "-A"] or (not can_search and name in SEARCH_TOOLS):
            if len(parts) > 1:
                return f"a shell search piped or chained ({name})"
            if name == "ls" and _option_after_path(words[1:]):
                return "an option after a path (ls)"
            if _prints_files(name, words[1:], text):
                return f"a file read through the shell ({name})"
            continue
        return f"a file read through the shell ({name})"
    return None


def _is_server_command(text: str) -> bool:
    found = SERVER_SHAPE.fullmatch(text)
    if found is None:
        return False
    url = found["up"] or found["put"] or found["get"]
    if not SERVER_COMMAND.search(url):
        return False
    if found["part"] is None:
        return True
    try:
        part, target = shlex.split(found["part"]), shlex.split(found["target"])
    except ValueError:
        return False
    return len(part) == len(target) == 1 and part[0] == target[0] + ".part"


def _without_heredocs(command: str) -> str:
    """`command` without the bodies of its heredocs, but the commands an
    unquoted delimiter's body runs, each on its own line. Quoted text,
    `$((...))` and `<<<` start none."""
    kept: List[str] = []
    pending: List[Tuple[str, bool]] = []
    pos = 0
    while True:
        found = SCAN.search(command, pos)
        if found is None:
            kept.append(command[pos:])
            break
        if found["delim"]:
            word = re.sub(r"['\"]", "", found["delim"])
            pending.append((word, word != found["delim"]))
        if not found["newline"] or not pending:
            kept.append(command[pos : found.end()])
            pos = found.end()
            continue
        kept.append(command[pos : found.end()])
        pos = found.end()
        for delimiter, quoted in pending:
            while pos < len(command):
                end = command.find("\n", pos)
                end = len(command) if end < 0 else end
                line, pos = command[pos:end], end + 1
                if line.strip() == delimiter:
                    break
                if not quoted:
                    # as an assignment's value, so `$(<file)` reads as one
                    kept += [f"x={m[0]}\n" for m in SUBSTITUTION.finditer(line)]
        pending = []
    return "".join(kept)


def _mask(found: "re.Match[str]") -> str:
    """Quoted text as `''`; a quoted bare word as that word (an empty quote as
    nothing), so `"cat"` and `c''at` are `cat`; the allowed sed kept whole; and
    the text inside double quotes that run a command left unquoted. An escaped
    character is itself when it can be part of a word (`\\cat` is `cat`), else
    quoted text. A comment is nothing."""
    quoted = found[0]
    if quoted.startswith("#"):
        return ""
    if quoted.startswith("\\"):
        return quoted[1] if BARE.fullmatch(quoted[1]) else "''"
    if quoted == ALLOWED_SED:
        return quoted
    inner = quoted[1:-1]
    if BARE.fullmatch(inner):
        return inner
    if quoted.startswith('"') and ("$(" in inner or "`" in inner):
        return inner
    return "''"


def _command_words(part: str) -> List[str]:
    """The words of a part from the command it runs: past assignments, shell
    keywords and commands that run the next one, the first word without its
    directory or a leading backslash."""
    words = part.split()
    while words:
        word = words[0]
        if ASSIGNMENT.match(word) or word in KEYWORDS:
            words = words[1:]
        elif word in PREFIXES:
            if word == "command" and words[1:2] in (["-v"], ["-V"]):
                return []  # a lookup, not a run
            words = words[1:]
            takes = PREFIX_VALUES.get(word, set())
            while words and (words[0].startswith("-") or ASSIGNMENT.match(words[0])):
                words = words[2 if words[0] in takes else 1 :]
            if word == "timeout" and words:
                words = words[1:]  # the duration
        else:
            break
    if words:
        words[0] = words[0].rsplit("/", 1)[-1].lstrip("\\")
    return words


def _arguments(name: str, args: List[str]) -> Tuple[List[str], List[str]]:
    """A command's options (before `--`, without the values of those that take
    one) and its other words."""
    options: List[str] = []
    others: List[str] = []
    takes = TAKES_VALUE.get(name, set())
    skip = False
    for position, word in enumerate(args):
        if skip:
            skip = False
        elif word == "--":
            others.extend(args[position + 1 :])
            break
        elif word.startswith("-") and word != "-":
            options.append(word)
            skip = word in takes
        else:
            others.append(word)
    return options, others


def _has_c(option: str) -> bool:
    return option.startswith("-") and not option.startswith("--") and "c" in option


def git_read_problem(args: List[str]) -> Optional[str]:
    """Why a `git` command, given its words past `git`, prints files, else
    None. Used by the grader and the shipped-text check alike."""
    subcommand, _ = git_subcommand(args)
    if subcommand in GIT_READS:
        return f"a file read through the shell (git {subcommand})"
    return None


def _git_content_read(subcommand: Optional[str], rest: List[str]) -> Optional[str]:
    """Why a `git` command prints file content as a patch, else None."""
    patch = any(
        w in PATCH_OPTIONS or w.startswith(PATCH_PREFIXES) or re.fullmatch(r"-\d+p", w)
        for w in rest
    )
    if (
        (
            subcommand == "diff"
            and (patch or not DIFF_WITHOUT_CONTENT.intersection(rest))
        )
        or (subcommand in GIT_PATCH_READS and patch)
        or (subcommand == "format-patch" and "--stdout" in rest)
    ):
        return f"a file read through the shell (git {subcommand})"
    return None


def git_subcommand(args: List[str]) -> Tuple[Optional[str], List[str]]:
    """The subcommand of a `git` command, past its global options, and the
    words after it."""
    skip = False
    for index, word in enumerate(args):
        if skip:
            skip = False
        elif word in ("-c", "-C", "--git-dir", "--work-tree", "--namespace"):
            skip = True
        elif not word.startswith("-"):
            return word, args[index + 1 :]
    return None, []


def _option_after_path(args: List[str]) -> bool:
    """Whether an `ls` option follows a path."""
    path_seen = False
    for word in args:
        if not word.startswith("-") or word == "-":
            path_seen = True
        elif path_seen:
            return True
    return False


def _prints_files(name: str, args: List[str], text: str) -> bool:
    """Whether a lone search prints whole files: a `find` that runs a command,
    deletes or writes, or a `grep` whose pattern matches every line, read from
    the command as written (`text`), quotes and all."""
    if name == "find":
        return any(word.startswith(FIND_ACTIONS) for word in args)
    if name not in ("grep", "egrep"):
        return False
    try:
        words = shlex.split(text, comments=True)
    except ValueError:
        return True  # quotes the shell would refuse too
    at = next((i for i, w in enumerate(words) if w.rsplit("/", 1)[-1] == name), 0)
    _, others = _arguments(name, words[at + 1 :])
    given = []  # each `-e` value, attached (`-nre.`) or the next word
    for word, after in zip(words, words[1:] + [""]):
        option = PATTERN_OPTION.fullmatch(word)
        if word.startswith("--regexp="):
            given.append(word.split("=", 1)[1])
        elif option:
            given.append(option[1] or after)
    return any(p in MATCH_ALL for p in (given or others[:1]))


def check(record: Mapping[str, Any], spec: Mapping[str, Any], run: Run) -> GraderResult:
    tools = (record.get("init") or {}).get("tools")
    can_search = not tools or "Grep" in tools
    started = False
    for use in tool_uses(record):
        if use["name"] == "Skill":
            skill = str((use["input"] or {}).get("skill", ""))
            started = started or skill.startswith(PLUGIN_SKILL_PREFIX)
        if not started or use["name"] != "Bash":
            continue
        command = str((use["input"] or {}).get("command", ""))
        why = problem(command, can_search)
        if why:
            first = command.strip().splitlines()[0][:160]
            return fail(KIND, f"{why} in turn {use['turn']}: `{first}`")
    return ok(KIND)
