"""Variables, placeholders and tags in a locale string, and their malformed forms.

`extract(text, syntax)` returns the tokens of one value in text order and the
errors that make a token malformed: variables (`{name}`, `%{name}`, `%(name)s`),
placeholders (`%s`, `%1$d`, `{0}`, `{}`) and markup (tags with their attribute
names, never values). Syntaxes: `icu`, `i18next`, `vue`, `rails`, `printf`,
`java`, `python-brace`, `generic`. For `icu` the tokens are `icu_parser`'s
arguments, none when the message does not parse. A `%` that is no valid printf
token is text in `generic` and an error only in `printf` and `java`.
A `Cache` keeps each text's ICU parse and tokens, so the checks of one file
parse each text once; in XLIFF it blanks the inline elements before the ICU
parse (`mask_xliff_inline`), since they are markup.
Standard library only; no network access.
"""

from __future__ import annotations

import bisect
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Counter as CounterType
from typing import Dict, List, Optional, Sequence, Set, Tuple

import icu_parser
from icu_parser import is_index

VARIABLE = "variable"
PLACEHOLDER = "placeholder"
MARKUP = "markup"

VARIABLE_MALFORMED = "variable-malformed"
PLACEHOLDER_MALFORMED = "placeholder-malformed"
MARKUP_MALFORMED = "markup-malformed"

SYNTAXES = (
    "icu",
    "i18next",
    "vue",
    "rails",
    "printf",
    "java",
    "python-brace",
    "generic",
)

VOID_TAGS = ("br", "hr", "img", "input", "wbr")
# Outside ICU an unclosed `<word>` is markup only for these names and `<0>`.
HTML_TAGS = frozenset(
    "a abbr b bdi bdo big blockquote br caption cite code dd del dfn div dl dt em"
    " font h1 h2 h3 h4 h5 h6 hr i img input ins kbd label li mark ol p pre q s"
    " samp small span strike strong sub sup table tbody td th thead time tr tt u"
    " ul var wbr".split()
)
_RULES = {
    "variable": VARIABLE_MALFORMED,
    "placeholder": PLACEHOLDER_MALFORMED,
    "html_xml": MARKUP_MALFORMED,
}
ICU_FRAMEWORKS = ("react-intl", "angular-i18n", "lingui", "next-intl", "flutter-intl")


@dataclass
class Token:
    """One token with character offsets `start` and `end`. `index` is a positional
    placeholder's position (`%1$s` is 1, `{0}` is 0), `conversion` the printf
    letter (a named `%(name)s` has one too), `attrs` a tag's sorted attribute names. For a typed ICU argument
    `raw` and `end` cover its head only (`{count`).
    """

    kind: str
    name: str
    raw: str
    start: int
    end: int
    index: Optional[int] = None
    conversion: str = ""
    attrs: Tuple[str, ...] = ()
    closing: bool = False
    self_closing: bool = False


@dataclass
class TokenError:
    type: str
    rule: str
    detail: str
    start: int
    end: int


@dataclass
class Tokens:
    tokens: List[Token] = field(default_factory=list)
    errors: List[TokenError] = field(default_factory=list)


def po_syntax(flags: Sequence[str]) -> str:
    """The syntax a PO entry's flags pick (`c-format`, `python-format`, `python-brace-format`)."""
    brace = "python-brace-format" in flags
    printf = "c-format" in flags or "python-format" in flags
    if brace and not printf:
        return "python-brace"
    if printf and not brace:
        return "printf"
    return "generic"


def syntax_for_framework(framework: Optional[str]) -> str:
    """The non-PO syntax of a framework name, `generic` when it has none of its own."""
    if framework in ICU_FRAMEWORKS:
        return "icu"
    return {
        "i18next": "i18next",
        "vue-i18n": "vue",
        "rails-i18n": "rails",
        "android-resources": "java",
    }.get(framework or "", "generic")


def extract(
    text: str, syntax: str = "generic", message: Optional[icu_parser.Message] = None
) -> Tokens:
    """The tokens of `text`; for `icu`, `message` is its parse when the caller has one."""
    if syntax not in SYNTAXES:
        raise ValueError("unknown token syntax: " + syntax)
    result = Tokens()
    if syntax == "icu":
        if message is None:
            message = icu_parser.parse(text)
        _icu_tokens(text, result, message)
    else:
        _scan(text, syntax, result)
    _markup(text, result, syntax == "icu")
    result.tokens.sort(key=lambda t: (t.start, t.end))
    result.errors.sort(key=lambda e: (e.start, e.end))
    return result


def _variable(
    result: Tokens, name: str, text: str, start: int, end: int, conversion: str = ""
) -> None:
    result.tokens.append(
        Token(VARIABLE, name, text[start:end], start, end, conversion=conversion)
    )


def _positional(
    result: Tokens,
    index: Optional[int],
    conversion: str,
    text: str,
    start: int,
    end: int,
) -> None:
    result.tokens.append(
        Token(
            PLACEHOLDER,
            "",
            text[start:end],
            start,
            end,
            index=index,
            conversion=conversion,
        )
    )


def _name_token(result: Tokens, name: str, text: str, start: int, end: int) -> None:
    # only ASCII digits, at most 9, are an index ("{²}" is a name)
    if is_index(name):
        _positional(result, int(name), "", text, start, end)
    else:
        _variable(result, name, text, start, end)


def _bad(result: Tokens, kind: str, detail: str, start: int, end: int) -> None:
    result.errors.append(
        TokenError(kind, _RULES[kind], detail, start, max(end, start + 1))
    )


def _plain_name(name: str) -> bool:
    return bool(name) and not any(ch.isspace() or ch in "{}" for ch in name)


_PRINTF = re.compile(
    r"%(?:(\d{1,9})\$)?[-+#0]*(?:\d+|\*)?(?:\.(?:\d+|\*))?(?:hh|h|ll|l|L|z|j|t|q)?([diouxXeEfFgGaAcsp@])"
)
# java.util.Formatter: `t` and `T` take one more letter (`%1$tY`); `%n` is text
_JAVA = re.compile(
    r"%(?:(\d{1,9})\$)?[-#+0,(]*(?:\d+)?(?:\.\d+)?([tT][A-Za-z]|[bBhHsScCdoxXeEfgGaA])"
)
_PRINTF_NUMBERED = re.compile(r"%(\d{1,9})\$")
_PRINTF_DIGITS_LETTER = re.compile(r"%\d+(?:\.\d+)?([A-Za-z])")
_NAMED_TAIL = re.compile(r"[-+#0]*\d*(?:\.\d+)?[diouxXeEfFgGcrsa]")
_RUBY_NAMED = re.compile(r"%<(\w+)>[-+#0]*\d*(?:\.\d+)?[A-Za-z]")


def _scan(text: str, syntax: str, result: Tokens) -> None:
    double = syntax in ("i18next", "generic")
    single = syntax in ("vue", "python-brace", "generic")
    c_style = syntax in ("printf", "generic")  # named `%(x)s` and C printf
    percent_brace = syntax in ("rails", "generic")
    java = syntax == "java"
    strict = syntax in ("printf", "java")  # a bad printf token is reported
    percent = c_style or percent_brace or java
    n = len(text)
    i = 0
    while i < n:
        c = text[i]
        if c == "{" and double and text.startswith("{{", i):
            i = _double_open(text, i, result)
        elif c == "{" and single:
            if syntax == "python-brace" and text.startswith("{{", i):
                i += 2
            else:
                i = _single_open(text, i, syntax, result)
        elif c == "}":
            if double and text.startswith("}}", i):
                _bad(result, "variable", "'}}' has no opening '{{'", i, i + 2)
                i += 2
            elif syntax == "python-brace" and text.startswith("}}", i):
                i += 2
            elif single:
                _bad(result, "variable", "'}' has no opening '{'", i, i + 1)
                i += 1
            else:
                i += 1
        elif c == "%" and percent:
            # in generic text a `%` after a digit is a percent sign ("20%off") unless "5%1$s"
            after_digit = syntax == "generic" and i > 0 and text[i - 1].isdigit()
            i = _percent(
                text, i, c_style, percent_brace, java, strict, result, after_digit
            )
        else:
            i += 1


def _double_open(text: str, i: int, result: Tokens) -> int:
    n = len(text)
    j = i + 2
    while j < n and text[j] not in "{}":
        j += 1
    if j >= n or text[j] == "{":
        _bad(result, "variable", "'{{' is not closed", i, i + 2)
        return i + 2
    if not text.startswith("}}", j):
        _bad(result, "variable", "'{{' closed by a single '}'", i, j + 1)
        return j + 1
    inner = text[i + 2 : j].strip()
    if inner.startswith("-"):
        inner = inner[1:].strip()
    name = inner.split(",", 1)[0].strip()
    if not name:
        _bad(result, "variable", "'{{}}' has no name", i, j + 2)
    else:
        _variable(result, name, text, i, j + 2)
    return j + 2


def _single_open(text: str, i: int, syntax: str, result: Tokens) -> int:
    n = len(text)
    j = i + 1
    while j < n and text[j] not in "{}":
        j += 1
    if j >= n or text[j] == "{":
        _bad(result, "variable", "'{' is not closed", i, i + 1)
        return i + 1
    content = text[i + 1 : j]
    end = j + 1
    if syntax == "python-brace":
        name = re.split(r"[!:]", content, maxsplit=1)[0]
        if not name:
            _positional(result, None, "", text, i, end)
        elif _plain_name(name):
            _name_token(result, name, text, i, end)
        return end
    name = content.strip()
    if not name:
        _bad(result, "variable", "'{}' has no name", i, end)
    elif len(name) >= 2 and name[0] == "'" and name[-1] == "'":
        pass
    elif _plain_name(name):
        _name_token(result, name, text, i, end)
    return end


def _percent(
    text: str,
    i: int,
    c_style: bool,
    brace: bool,
    java: bool,
    strict: bool,
    result: Tokens,
    after_digit: bool = False,
) -> int:
    n = len(text)
    nxt = text[i + 1 : i + 2]
    if nxt == "%" or (java and nxt == "n"):
        return i + 2
    if nxt == "{" and brace:
        j = i + 2
        while j < n and text[j] not in "{}":
            j += 1
        if j >= n or text[j] == "{":
            _bad(result, "variable", "'%{' is not closed", i, i + 2)
            return i + 2
        name = text[i + 2 : j].strip()
        if not name:
            _bad(result, "variable", "'%{}' has no name", i, j + 1)
        else:
            _variable(result, name, text, i, j + 1)
        return j + 1
    if nxt == "<" and brace:
        m = _RUBY_NAMED.match(text, i)
        if m:
            _variable(result, m.group(1), text, i, m.end(), m.group()[-1])
            return m.end()
        return i + 1
    if nxt == "(" and c_style:
        j = text.find(")", i + 2)
        if j == -1 or "%" in text[i + 2 : j]:
            _bad(result, "variable", "'%(' is not closed", i, i + 2)
            return i + 2
        name = text[i + 2 : j].strip()
        if not name:
            _bad(result, "variable", "'%()' has no name", i, j + 1)
            return j + 1
        tail = _NAMED_TAIL.match(text, j + 1)
        if tail:
            _variable(result, name, text, i, tail.end(), tail.group()[-1])
            return tail.end()
        return j + 1
    if java:
        return _printf(text, i, result, _JAVA, True)
    if c_style:
        if after_digit and not _PRINTF_NUMBERED.match(text, i):
            return i + 1
        return _printf(text, i, result, _PRINTF, strict)
    return i + 1


def _printf(
    text: str, i: int, result: Tokens, pattern: "re.Pattern[str]", strict: bool
) -> int:
    m = pattern.match(text, i)
    if m:
        index = int(m.group(1)) if m.group(1) else None
        if index == 0:
            if strict:
                _bad(
                    result,
                    "placeholder",
                    "positional index 0 in '" + m.group(0) + "'",
                    i,
                    m.end(),
                )
        else:
            _positional(result, index, m.group(2), text, i, m.end())
        return m.end()
    if not strict:
        return i + 1
    numbered = _PRINTF_NUMBERED.match(text, i)
    if numbered:
        _bad(
            result,
            "placeholder",
            "'" + numbered.group(0) + "' has no valid conversion",
            i,
            numbered.end(),
        )
        return numbered.end()
    letter = _PRINTF_DIGITS_LETTER.match(text, i)
    if letter:
        _bad(
            result,
            "placeholder",
            "unknown conversion '"
            + letter.group(1)
            + "' after '"
            + text[i : letter.end() - 1]
            + "'",
            i,
            letter.end(),
        )
        return letter.end()
    return i + 1


def _icu_tokens(text: str, result: Tokens, message: icu_parser.Message) -> None:
    if message.errors:
        return
    for arg in icu_parser.arguments(message):
        # a typed argument's token covers its head only (`{count`)
        end = text.find(",", arg.start) if arg.type else arg.end
        _name_token(result, arg.name, text, arg.start, end)


# the lookahead stops a long name being retried at every shorter length (an unclosed `<aaa…` stays linear);
# a `/` may be escaped as in JSON text (`<\/b>`, `<br\/>`)
_TAG = re.compile(
    r"<((?:\\?/)?)(\d+(?![\w:.-])|[A-Za-z][\w:.-]*(?![\w:.-]))"
    r"((?:[^<>\"']|\"[^\"]*\"|'[^']*')*?)((?:\\?/)?)>"
)
_ATTR_NAME = re.compile(r"[^\s\"'<>/=]*")
_UNQUOTED = re.compile(r"[^\s\"'<>]*")


def _attributes(body: str, start: int, end: int, result: Tokens) -> List[str]:
    names: List[str] = []
    seen: Set[str] = set()
    n = len(body)
    p = 0
    while p < n:
        while p < n and (body[p].isspace() or body[p] == "/"):
            p += 1
        if p >= n:
            break
        m = _ATTR_NAME.match(body, p)
        name = m.group(0) if m else ""
        p += len(name)
        q = p
        while q < n and body[q].isspace():
            q += 1
        has_value = q < n and body[q] == "="
        if not name:
            _bad(result, "html_xml", "attribute without a name", start, end)
            if not has_value:
                p += 1
        else:
            key = name.lower()
            if key in seen:
                _bad(
                    result,
                    "html_xml",
                    "attribute '" + name + "' is repeated",
                    start,
                    end,
                )
            seen.add(key)
            names.append(name)
        if has_value:
            q += 1
            while q < n and body[q].isspace():
                q += 1
            if q < n and body[q] in "\"'":
                close = body.find(body[q], q + 1)
                p = n if close == -1 else close + 1
            elif body.startswith(('\\"', "\\'"), q):
                # a quote escaped as in JSON text (`href=\"x\"`), as Transifex stores it
                close = body.find(body[q : q + 2], q + 2)
                p = n if close == -1 else close + 2
            else:
                value = _UNQUOTED.match(body, q)
                p = q + (len(value.group(0)) if value else 0)
                if name:
                    _bad(
                        result,
                        "html_xml",
                        "attribute '" + name + "' has an unquoted value",
                        start,
                        end,
                    )
    return sorted(names)


def _is_text(key: str, icu: bool) -> bool:
    return not icu and not is_index(key) and key not in HTML_TAGS


def _markup(text: str, result: Tokens, icu: bool) -> None:
    if "<" not in text:
        return
    stack: List[Tuple[str, Token]] = []  # (comparison name, token)
    opened: CounterType[str] = Counter()
    dropped: Set[int] = set()  # ids of unclosed words that are text
    # the spans of the other tokens: sorted starts and the largest end so far
    spans = sorted((t.start, t.end) for t in result.tokens)
    starts = [a for a, _ in spans]
    reach: List[int] = []
    for _, b in spans:
        reach.append(max(reach[-1], b) if reach else b)
    for m in _TAG.finditer(text):
        at = bisect.bisect_right(starts, m.start()) - 1
        if at >= 0 and reach[at] > m.start():
            continue
        closing = bool(m.group(1))
        name = m.group(2)
        body = m.group(3)
        self_closing = bool(m.group(4))
        start, end = m.start(), m.end()
        if is_index(name) and body.strip():
            continue
        attrs = [] if closing else _attributes(body, start, end, result)
        token = Token(
            MARKUP,
            name,
            m.group(0),
            start,
            end,
            attrs=tuple(attrs),
            closing=closing,
            self_closing=self_closing,
        )
        result.tokens.append(token)
        key = name if icu else name.lower()
        if closing:
            _close(key, token, stack, opened, dropped, icu, result)
        elif not self_closing and name.lower() not in VOID_TAGS:
            stack.append((key, token))
            opened[key] += 1
    for key, token in stack:
        if _is_text(key, icu):
            dropped.add(id(token))
        else:
            _bad(
                result,
                "html_xml",
                "<" + token.name + "> is not closed",
                token.start,
                token.end,
            )
    if dropped:
        result.tokens[:] = [t for t in result.tokens if id(t) not in dropped]


def _close(
    key: str,
    token: Token,
    stack: List[Tuple[str, Token]],
    opened: CounterType[str],
    dropped: Set[int],
    icu: bool,
    result: Tokens,
) -> None:
    if not opened[key]:
        _bad(
            result,
            "html_xml",
            "</" + token.name + "> has no opening tag",
            token.start,
            token.end,
        )
        return
    # The walk stops at the match, and every tag it passes is popped.
    depth = len(stack) - 1
    while stack[depth][0] != key:
        depth -= 1
    inner = None
    for name, above in reversed(stack[depth + 1 :]):
        if _is_text(name, icu):
            dropped.add(id(above))
        elif inner is None:
            inner = above.name
    if inner is not None:
        _bad(
            result,
            "html_xml",
            "</" + token.name + "> closes out of order: <" + inner + "> is still open",
            token.start,
            token.end,
        )
    for name, _ in stack[depth:]:
        opened[name] -= 1
    del stack[depth:]


# --- XLIFF inline elements and the cache ----------------------------------------

# XLIFF 1.2 and 2.0 inline elements: a start, end or empty tag of one, or a
# 1.2 `ph`, `bpt`, `ept` or `it` with its native code (an attribute value may
# hold braces, as Angular's `equiv-text="{{ name }}"`)
_ATTRS = r"(?![\w:.-])(?:[^<>\"']|\"[^\"]*\"|'[^']*')*?"
_XLIFF_INLINE = re.compile(
    r"<(ph|bpt|ept|it)" + _ATTRS + r"(?<!/)>"
    r"|</?(?:x|g|ph|bx|ex|bpt|ept|it|mrk|pc|sc|ec|sm|em)" + _ATTRS + r"/?>"
)
_CLOSING = {
    name: re.compile(r"</" + name + r"\s*>") for name in ("ph", "bpt", "ept", "it")
}


def mask_xliff_inline(text: str) -> str:
    """`text` with each XLIFF inline element's tags, and the native code inside a
    1.2 `ph`, `bpt`, `ept` or `it`, as spaces: same length, so offsets hold.
    What `g`, `mrk` and `pc` hold stays: it is text."""
    # once a search finds no closing tag of a name, no later opening tag has one
    closing_after = {name: True for name in _CLOSING}
    parts: List[str] = []
    position = 0
    while True:
        match = _XLIFF_INLINE.search(text, position)
        if match is None:
            break
        end = match.end()
        name = match.group(1)
        if name is not None and closing_after[name]:
            closing = _CLOSING[name].search(text, end)
            if closing is None:
                closing_after[name] = False
            else:
                end = closing.end()
        parts.append(text[position : match.start()])
        parts.append(" " * (end - match.start()))
        position = end
    parts.append(text[position:])
    return "".join(parts)


def parse_icu(text: str, xliff: bool = False) -> icu_parser.Message:
    """The ICU parse of `text`; in XLIFF its inline elements are masked first."""
    return icu_parser.parse(mask_xliff_inline(text) if xliff else text)


class Cache:
    """Each text's ICU parse and its tokens per syntax, computed once while the
    cache lives: the checks of one file share one, and a source file's serves
    its translations. With `xliff`, the ICU parse reads the text with its XLIFF
    inline elements masked; the tokens still name them as markup."""

    def __init__(self, xliff: bool = False) -> None:
        self.xliff = xliff
        self._messages: Dict[str, icu_parser.Message] = {}
        self._tokens: Dict[Tuple[str, str], Tokens] = {}

    def message(self, text: str) -> icu_parser.Message:
        found = self._messages.get(text)
        if found is None:
            found = self._messages[text] = parse_icu(text, self.xliff)
        return found

    def tokens(self, text: str, syntax: str) -> Tokens:
        found = self._tokens.get((text, syntax))
        if found is None:
            message = self.message(text) if syntax == "icu" else None
            found = self._tokens[(text, syntax)] = extract(text, syntax, message)
        return found
