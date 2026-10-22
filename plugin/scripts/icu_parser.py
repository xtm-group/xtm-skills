"""ICU MessageFormat parser: arguments, plural, select, nesting and quoting.

`parse(text)` reads one message and returns a `Message`: the nodes of the text
(`Text`, `Pound` and `Argument`), and the syntax errors found. Every offset is
a character offset into `text`; `line_at` and each error's `line` and `col`
count from 1.

Supported syntax:

- simple arguments `{name}` and `{0}`;
- typed arguments `{x, number|date|time|spellout|ordinal|duration[, style]}`,
  whose style is raw text that is not checked;
- `{x, plural|selectordinal, [offset:n] (=n|keyword) {...} ...}` and
  `{x, select, keyword {...} ...}`;
- `#` inside the branches of a plural or selectordinal;
- apostrophe quoting: `''` is a literal apostrophe, and an apostrophe before
  `{` or `}` (or `#` in a plural branch) quotes up to the next apostrophe;
- nesting, up to `MAX_NESTING` plural, selectordinal or select arguments
  inside each other; a deeper one is a syntax error and is skipped.

Plural categories are not checked here: any keyword is a valid selector.
Standard library only; no network access.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterator, List, Optional, Tuple, Union

RULE = "icu-parse"

UNBALANCED_BRACE = "unbalanced-brace"
MISSING_ARGUMENT_NAME = "missing-argument-name"
UNKNOWN_ARGUMENT_TYPE = "unknown-argument-type"
NO_BRANCHES = "no-branches"
BRANCH_WITHOUT_BRACES = "branch-without-braces"
BAD_OFFSET = "bad-offset"
BAD_SELECTOR = "bad-selector"
NESTED_TOO_DEEP = "nested-too-deep"

MAX_NESTING = 50

SIMPLE_TYPES = ("number", "date", "time", "spellout", "ordinal", "duration")
PLURAL_TYPES = ("plural", "selectordinal")
BRANCH_TYPES = PLURAL_TYPES + ("select",)

_OFFSET = re.compile(r"\d{1,9}")
_EXACT = re.compile(r"=-?\d+(\.\d+)?")


@dataclass
class Text:
    """Literal text, with quoting removed in `value`."""

    start: int
    end: int
    value: str


@dataclass
class Pound:
    """A `#` directly inside a plural or selectordinal branch."""

    start: int
    end: int


@dataclass
class Branch:
    """One `selector {body}`. `start` is the selector's offset; the body is
    `text[body_start:body_end]`, between the braces."""

    selector: str
    start: int
    body_start: int
    body_end: int
    nodes: List[Node] = field(default_factory=list)

    @property
    def explicit(self) -> bool:
        """True for an exact value such as `=0`."""
        return self.selector.startswith("=")


@dataclass
class Argument:
    """An argument. `start` is its `{` and `end` is just past its `}`.

    `type` is empty for a simple argument. `style` is the raw text after the
    type of a typed argument (number, date, time, spellout, ordinal or
    duration). `offset` is the plural offset (0 when
    absent).
    """

    name: str
    start: int
    end: int
    name_start: int = 0
    type: str = ""
    style: str = ""
    offset: int = 0
    branches: List[Branch] = field(default_factory=list)

    @property
    def positional(self) -> bool:
        return self.name.isdigit()


Node = Union[Text, Pound, Argument]


@dataclass
class IcuError:
    """A syntax error. `kind` names the problem, `offset` where it is."""

    rule: str
    kind: str
    message: str
    offset: int
    line: int
    col: int
    type: str = "syntax"


@dataclass
class Message:
    nodes: List[Node] = field(default_factory=list)
    errors: List[IcuError] = field(default_factory=list)


def line_at(text: str, offset: int) -> int:
    """The 1-based line of `offset`; only `\\n` ends a line (`\\r\\n` counts once)."""
    return text.count("\n", 0, max(offset, 0)) + 1


def parse(text: str) -> Message:
    """Parse one message; errors never raise."""
    return _Parser(text).run()


def arguments(message: Message) -> Iterator[Argument]:
    """Every argument of the message, nested ones included, in text order."""
    return _walk(message.nodes)


def _walk(nodes: List[Node]) -> Iterator[Argument]:
    # An explicit stack: a deep tree must not hit the recursion limit.
    stack = [iter(nodes)]
    while stack:
        for node in stack[-1]:
            if isinstance(node, Argument):
                yield node
                stack.extend(iter(b.nodes) for b in reversed(node.branches))
                break
        else:
            stack.pop()


class _Abort(Exception):
    """The text ended inside an open brace; the error is already recorded."""


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.n = len(text)
        self.errors: List[IcuError] = []
        self.level = 0

    def run(self) -> Message:
        nodes: List[Node] = []
        try:
            nodes, _ = self._message(0, False, None)
        except _Abort:
            pass
        except RecursionError:
            # Only when the caller's stack is already deep: MAX_NESTING
            # keeps a message well under the limit.
            self._error(NESTED_TOO_DEEP, "the message is nested too deeply", 0)
        self.errors.sort(key=lambda e: e.offset)
        return Message(nodes, self.errors)

    def _error(self, kind: str, message: str, offset: int) -> None:
        last_break = self.text.rfind("\n", 0, offset)
        self.errors.append(
            IcuError(
                RULE,
                kind,
                message,
                offset,
                line_at(self.text, offset),
                offset - last_break,
            )
        )

    def _abort(self, message: str, offset: int) -> _Abort:
        self._error(UNBALANCED_BRACE, message, offset)
        return _Abort()

    def _skip_space(self, p: int) -> int:
        while p < self.n and self.text[p].isspace():
            p += 1
        return p

    def _word(self, p: int) -> Tuple[str, int]:
        q = p
        while q < self.n and not self.text[q].isspace() and self.text[q] not in "{}":
            q += 1
        return self.text[p:q], q

    # --- message text -----------------------------------------------------

    def _message(
        self, i: int, in_plural: bool, open_at: Optional[int]
    ) -> Tuple[List[Node], int]:
        """Read text from `i`. In a branch (`open_at` is its `{`) stop at the
        closing `}` and return its index; at the top level read to the end."""
        text, n = self.text, self.n
        nodes: List[Node] = []
        buf: List[str] = []
        run_start = i

        def flush(end: int) -> None:
            if buf:
                nodes.append(Text(run_start, end, "".join(buf)))
                del buf[:]

        while i < n:
            c = text[i]
            if c == "'":
                if text.startswith("''", i):
                    buf.append("'")
                    i += 2
                elif i + 1 < n and (
                    text[i + 1] in "{}" or (in_plural and text[i + 1] == "#")
                ):
                    j = i + 1
                    while j < n:
                        if text[j] == "'":
                            if text.startswith("''", j):
                                buf.append("'")
                                j += 2
                                continue
                            break
                        buf.append(text[j])
                        j += 1
                    i = min(j + 1, n)
                else:
                    buf.append(c)
                    i += 1
            elif c == "{":
                flush(i)
                arg, i = self._argument(i)
                if arg is not None:
                    nodes.append(arg)
                run_start = i
            elif c == "}":
                if open_at is not None:
                    flush(i)
                    return nodes, i
                self._error(UNBALANCED_BRACE, "'}' has no opening '{'", i)
                buf.append(c)
                i += 1
            elif c == "#" and in_plural:
                flush(i)
                nodes.append(Pound(i, i + 1))
                i += 1
                run_start = i
            else:
                if not buf:
                    run_start = i
                buf.append(c)
                i += 1
        if open_at is not None:
            raise self._abort("'{' is never closed", open_at)
        flush(i)
        return nodes, i

    # --- arguments --------------------------------------------------------

    def _skip_to_close(self, p: int, open_at: int) -> int:
        """From `p` inside an open brace, the index of the matching `}`; quoted
        braces do not count."""
        text, n = self.text, self.n
        depth = 1
        while p < n:
            c = text[p]
            if c == "'":
                if text.startswith("''", p):
                    p += 2
                    continue
                if p + 1 < n and text[p + 1] in "{}":
                    q = p + 1
                    while q < n:
                        if text[q] == "'":
                            if text.startswith("''", q):
                                q += 2
                                continue
                            break
                        q += 1
                    p = q + 1
                    continue
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return p
            p += 1
        raise self._abort("'{' is never closed", open_at)

    def _argument(self, i: int) -> Tuple[Optional[Argument], int]:
        """Parse the argument whose `{` is at `i`; return it (None when it
        cannot be read) and the index to continue from."""
        text, n = self.text, self.n
        k = i + 1
        while k < n and text[k] not in ",{}":
            k += 1
        if k >= n:
            raise self._abort("'{' is never closed", i)
        if text[k] == "{":
            self._error(UNBALANCED_BRACE, "'{' is never closed", i)
            return None, i + 1
        raw_name = text[i + 1 : k]
        name = raw_name.strip()
        name_start = i + 1 + (len(raw_name) - len(raw_name.lstrip()))
        if not name:
            self._error(MISSING_ARGUMENT_NAME, "the argument has no name", i)
        arg = Argument(name, i, k + 1, name_start)
        if text[k] == "}":
            return (arg if name else None), k + 1

        t = self._skip_space(k + 1)
        e = t
        while e < n and text[e] not in ",{}":
            e += 1
        if e >= n:
            raise self._abort("'{' is never closed", i)
        if text[e] == "{":
            self._error(UNBALANCED_BRACE, "'{' is never closed", i)
            return None, i + 1
        kind = text[t:e].strip()
        arg.type = kind
        if kind not in SIMPLE_TYPES + BRANCH_TYPES:
            shown = repr(kind) if kind else "an empty type"
            self._error(UNKNOWN_ARGUMENT_TYPE, shown + " is not an argument type", t)
            close = self._skip_to_close(e, i)
            return None, close + 1
        if kind in SIMPLE_TYPES:
            if text[e] == "}":
                arg.end = e + 1
                return arg, e + 1
            close = self._skip_to_close(e + 1, i)
            arg.style = text[e + 1 : close].strip()
            arg.end = close + 1
            return arg, close + 1
        if text[e] == "}":
            self._error(NO_BRANCHES, "the %s has no branches" % kind, i)
            arg.end = e + 1
            return arg, e + 1
        if self.level >= MAX_NESTING:
            self._error(
                NESTED_TOO_DEEP,
                "the %s is nested more than %d levels deep" % (kind, MAX_NESTING),
                i,
            )
            close = self._skip_to_close(e + 1, i)
            return None, close + 1
        self.level += 1
        end = self._branches(arg, e + 1, i)
        self.level -= 1
        arg.end = end
        return arg, end

    def _branches(self, arg: Argument, p: int, open_at: int) -> int:
        """Read the branches of a plural, selectordinal or select from `p`;
        return the index just past the argument's `}`."""
        text, n = self.text, self.n
        plural = arg.type in PLURAL_TYPES
        seen = False
        offset_ok = plural
        while True:
            p = self._skip_space(p)
            if p >= n:
                raise self._abort("'{' is never closed", open_at)
            if text[p] == "}":
                if not seen:
                    self._error(
                        NO_BRANCHES, "the %s has no branches" % arg.type, open_at
                    )
                return p + 1
            if text[p] == "{":
                self._error(BAD_SELECTOR, "the branch has no selector", p)
                word, q = "", p
            else:
                word, q = self._word(p)
            if offset_ok and word.startswith("offset:"):
                offset_ok = False
                p = self._offset(arg, word, p, q)
                continue
            offset_ok = False
            seen = True
            if word and plural and word.startswith("="):
                if not _EXACT.fullmatch(word):
                    self._error(
                        BAD_SELECTOR, "%r is not an exact value like '=1'" % word, p
                    )
            q2 = self._skip_space(q)
            if q2 >= n:
                raise self._abort("'{' is never closed", open_at)
            if text[q2] != "{":
                self._error(BRANCH_WITHOUT_BRACES, "%r has no {...} message" % word, p)
                p = q2
                continue
            nodes, close = self._message(
                q2 + 1, plural and arg.type in PLURAL_TYPES, q2
            )
            arg.branches.append(Branch(word, p, q2 + 1, close, nodes))
            p = close + 1

    def _offset(self, arg: Argument, word: str, p: int, q: int) -> int:
        """Read `offset:n` (the word is at `p`..`q`); return where to go on."""
        value = word[len("offset:") :]
        nxt = q
        if not value:
            s = self._skip_space(q)
            candidate, e = self._word(s)
            if _OFFSET.fullmatch(candidate):
                value, nxt = candidate, e
        if _OFFSET.fullmatch(value):
            arg.offset = int(value)
        else:
            self._error(BAD_OFFSET, "%r is not a valid offset" % word, p)
        return nxt
