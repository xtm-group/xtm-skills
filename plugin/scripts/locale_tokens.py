"""Variables, placeholders and markup in a locale string, and their malformed forms.

`extract(text, syntax)` reads one value in one token syntax and returns its
tokens in text order, plus the errors that make a token malformed. The kinds:

- variable: a named token (`{name}`, `{{name}}`, `%{name}`, `%(name)s`, `%<name>s`);
- placeholder: a positional or printf token (`%s`, `%1$d`, `{0}`, a bare `{}`);
- markup: an HTML or XML tag, closing tag or self-closed tag, with its
  attribute names (attribute values are never kept).

The syntaxes are `icu`, `i18next`, `vue`, `rails`, `printf`, `python-brace` and
`generic`. `po_syntax` and `syntax_for_framework` choose one. Markup is read in
every syntax. For `icu` the braces are read as far as they parse and never
reported: the ICU parser owns those errors, nesting deeper than its
`MAX_NESTING` included (the deeper argument's branches are skipped). Standard
library only; no network access.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from icu_parser import MAX_NESTING

VARIABLE = "variable"
PLACEHOLDER = "placeholder"
MARKUP = "markup"

VARIABLE_MALFORMED = "variable-malformed"
PLACEHOLDER_MALFORMED = "placeholder-malformed"
MARKUP_MALFORMED = "markup-malformed"

SYNTAXES = ("icu", "i18next", "vue", "rails", "printf", "python-brace", "generic")

VOID_TAGS = ("br", "hr", "img", "input", "wbr")
ICU_FRAMEWORKS = ("react-intl", "angular-i18n", "lingui", "next-intl")


@dataclass
class Token:
    """One token. `start` and `end` are character offsets into the value.

    `name` is the variable name or the tag name (empty for a placeholder).
    `index` is the position of a positional placeholder (`%1$s` is 1, `{0}` is
    0) and None otherwise. `conversion` is the printf conversion letter.
    `attrs` holds a tag's attribute names, sorted. For an ICU argument with a
    type, `raw` and `end` cover the argument's head only (`{count`).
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
    """A malformed token: `type` is `variable`, `placeholder` or `html_xml`."""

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
    """The syntax a PO entry's flags pick: `c-format`, `python-format` or `python-brace-format`."""
    brace = "python-brace-format" in flags
    printf = "c-format" in flags or "python-format" in flags
    if brace and not printf:
        return "python-brace"
    if printf and not brace:
        return "printf"
    return "generic"


def syntax_for_framework(framework: Optional[str]) -> str:
    """The non-PO syntax of a framework name; a framework with no syntax of its own is `generic`."""
    if framework in ICU_FRAMEWORKS:
        return "icu"
    return {
        "i18next": "i18next",
        "vue-i18n": "vue",
        "rails-i18n": "rails",
        "android-resources": "printf",
    }.get(framework or "", "generic")


def extract(text: str, syntax: str = "generic") -> Tokens:
    """Read the tokens and malformed forms of one value in `syntax`."""
    if syntax not in SYNTAXES:
        raise ValueError("unknown token syntax: " + syntax)
    result = Tokens()
    if syntax == "icu":
        _icu_message(text, 0, result, False, 0)
    else:
        _scan(text, syntax, result)
    _markup(text, result)
    result.tokens.sort(key=lambda t: (t.start, t.end))
    result.errors.sort(key=lambda e: (e.start, e.end))
    return result


# --- shared helpers ------------------------------------------------------


def _variable(result: Tokens, name: str, text: str, start: int, end: int) -> None:
    result.tokens.append(Token(VARIABLE, name, text[start:end], start, end))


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
    # Only ASCII digits are an index ("{²}" is a name), and at most 9 of them,
    # so `int` never meets a huge number.
    if name.isascii() and name.isdigit() and len(name) <= 9:
        _positional(result, int(name), "", text, start, end)
    else:
        _variable(result, name, text, start, end)


def _error(
    result: Tokens, kind: str, rule: str, detail: str, start: int, end: int
) -> None:
    result.errors.append(TokenError(kind, rule, detail, start, max(end, start + 1)))


def _plain_name(name: str) -> bool:
    return bool(name) and not any(ch.isspace() or ch in "{}" for ch in name)


# --- non-ICU scanner -----------------------------------------------------

_PRINTF = re.compile(
    r"%(?:(\d{1,9})\$)?[-+#0]*(?:\d+|\*)?(?:\.(?:\d+|\*))?(?:hh|h|ll|l|L|z|j|t|q)?([diouxXeEfFgGaAcsp@])"
)
_PRINTF_NUMBERED = re.compile(r"%(\d{1,9})\$")
_PRINTF_DIGITS_LETTER = re.compile(r"%\d+(?:\.\d+)?([A-Za-z])")
_NAMED_TAIL = re.compile(r"[-+#0]*\d*(?:\.\d+)?[diouxXeEfFgGcrsa]")
_RUBY_NAMED = re.compile(r"%<(\w+)>[-+#0]*\d*(?:\.\d+)?[A-Za-z]")


def _scan(text: str, syntax: str, result: Tokens) -> None:
    double = syntax in ("i18next", "generic")
    single = syntax in ("vue", "python-brace", "generic")
    percent_named = syntax in ("printf", "generic")
    percent_brace = syntax in ("rails", "generic")
    percent_printf = syntax in ("printf", "generic")
    percent = percent_named or percent_brace or percent_printf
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
                _error(
                    result,
                    "variable",
                    VARIABLE_MALFORMED,
                    "'}}' has no opening '{{'",
                    i,
                    i + 2,
                )
                i += 2
            elif syntax == "python-brace" and text.startswith("}}", i):
                i += 2
            elif single:
                _error(
                    result,
                    "variable",
                    VARIABLE_MALFORMED,
                    "'}' has no opening '{'",
                    i,
                    i + 1,
                )
                i += 1
            else:
                i += 1
        elif c == "%" and percent:
            # In generic text a `%` after a digit is a percent sign ("20%off")
            # unless a positional index follows ("5%1$s").
            after_digit = syntax == "generic" and i > 0 and text[i - 1].isdigit()
            i = _percent(
                text,
                i,
                percent_named,
                percent_brace,
                percent_printf,
                result,
                after_digit,
            )
        else:
            i += 1


def _double_open(text: str, i: int, result: Tokens) -> int:
    n = len(text)
    j = i + 2
    while j < n and text[j] not in "{}":
        j += 1
    if j >= n:
        _error(result, "variable", VARIABLE_MALFORMED, "'{{' is not closed", i, i + 2)
        return i + 2
    if text[j] == "{":
        _error(result, "variable", VARIABLE_MALFORMED, "'{{' is not closed", i, i + 2)
        return i + 2
    if not text.startswith("}}", j):
        _error(
            result,
            "variable",
            VARIABLE_MALFORMED,
            "'{{' closed by a single '}'",
            i,
            j + 1,
        )
        return j + 1
    inner = text[i + 2 : j].strip()
    if inner.startswith("-"):
        inner = inner[1:].strip()
    name = inner.split(",", 1)[0].strip()
    if not name:
        _error(result, "variable", VARIABLE_MALFORMED, "'{{}}' has no name", i, j + 2)
    else:
        _variable(result, name, text, i, j + 2)
    return j + 2


def _single_open(text: str, i: int, syntax: str, result: Tokens) -> int:
    n = len(text)
    j = i + 1
    while j < n and text[j] not in "{}":
        j += 1
    if j >= n or text[j] == "{":
        _error(result, "variable", VARIABLE_MALFORMED, "'{' is not closed", i, i + 1)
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
        _error(result, "variable", VARIABLE_MALFORMED, "'{}' has no name", i, end)
    elif len(name) >= 2 and name[0] == "'" and name[-1] == "'":
        pass
    elif _plain_name(name):
        _name_token(result, name, text, i, end)
    return end


def _percent(
    text: str,
    i: int,
    named: bool,
    brace: bool,
    printf: bool,
    result: Tokens,
    after_digit: bool = False,
) -> int:
    n = len(text)
    nxt = text[i + 1 : i + 2]
    if nxt == "%":
        return i + 2
    if nxt == "{" and brace:
        j = i + 2
        while j < n and text[j] not in "{}":
            j += 1
        if j >= n or text[j] == "{":
            _error(
                result, "variable", VARIABLE_MALFORMED, "'%{' is not closed", i, i + 2
            )
            return i + 2
        name = text[i + 2 : j].strip()
        if not name:
            _error(
                result, "variable", VARIABLE_MALFORMED, "'%{}' has no name", i, j + 1
            )
        else:
            _variable(result, name, text, i, j + 1)
        return j + 1
    if nxt == "<" and brace:
        m = _RUBY_NAMED.match(text, i)
        if m:
            _variable(result, m.group(1), text, i, m.end())
            return m.end()
        return i + 1
    if nxt == "(" and named:
        j = text.find(")", i + 2)
        if j == -1 or "%" in text[i + 2 : j]:
            _error(
                result, "variable", VARIABLE_MALFORMED, "'%(' is not closed", i, i + 2
            )
            return i + 2
        name = text[i + 2 : j].strip()
        if not name:
            _error(
                result, "variable", VARIABLE_MALFORMED, "'%()' has no name", i, j + 1
            )
            return j + 1
        tail = _NAMED_TAIL.match(text, j + 1)
        if tail:
            _variable(result, name, text, i, tail.end())
            return tail.end()
        return j + 1
    if printf:
        if after_digit and not _PRINTF_NUMBERED.match(text, i):
            return i + 1
        return _printf(text, i, result)
    return i + 1


def _printf(text: str, i: int, result: Tokens) -> int:
    m = _PRINTF.match(text, i)
    if m:
        index = int(m.group(1)) if m.group(1) else None
        if index == 0:
            _error(
                result,
                "placeholder",
                PLACEHOLDER_MALFORMED,
                "positional index 0 in '" + m.group(0) + "'",
                i,
                m.end(),
            )
        else:
            _positional(result, index, m.group(2), text, i, m.end())
        return m.end()
    numbered = _PRINTF_NUMBERED.match(text, i)
    if numbered:
        _error(
            result,
            "placeholder",
            PLACEHOLDER_MALFORMED,
            "'" + numbered.group(0) + "' has no valid conversion",
            i,
            numbered.end(),
        )
        return numbered.end()
    letter = _PRINTF_DIGITS_LETTER.match(text, i)
    if letter:
        _error(
            result,
            "placeholder",
            PLACEHOLDER_MALFORMED,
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


# --- ICU arguments -------------------------------------------------------

_PLURAL_TYPES = ("plural", "selectordinal", "select")


def _icu_message(text: str, i: int, result: Tokens, nested: bool, level: int) -> int:
    """Read message text from `i`; in a branch, stop at its closing `}` and return that index.

    `level` counts the plural or select arguments around the text.
    """
    n = len(text)
    while i < n:
        c = text[i]
        if c == "'":
            if text.startswith("''", i):
                i += 2
            elif i + 1 < n and text[i + 1] in "{}":
                j = i + 1
                while j < n:
                    if text[j] == "'":
                        if text.startswith("''", j):
                            j += 2
                            continue
                        break
                    j += 1
                i = j + 1
            else:
                i += 1
        elif c == "{":
            i = _icu_argument(text, i, result, level)
        elif c == "}" and nested:
            return i
        else:
            i += 1
    return i


def _icu_argument(text: str, i: int, result: Tokens, level: int) -> int:
    n = len(text)
    k = i + 1
    while k < n and text[k] not in ",{}":
        k += 1
    if k >= n:
        return n
    if text[k] == "{":
        return k
    name = text[i + 1 : k].strip()
    if text[k] == "}":
        if name:
            _name_token(result, name, text, i, k + 1)
        return k + 1
    if name:
        _name_token(result, name, text, i, k)
    m = k + 1
    ell = m
    while ell < n and text[ell] not in ",{}":
        ell += 1
    kind = text[m:ell].strip()
    if kind in _PLURAL_TYPES and level < MAX_NESTING:
        if ell >= n or text[ell] != ",":
            return ell
        return _icu_branches(text, ell + 1, result, level + 1)
    # Any other argument, or one nested too deep: skip to its closing brace.
    depth = 1
    p = ell
    while p < n:
        ch = text[p]
        if ch == "'":
            q = text.find("'", p + 1)
            p = n if q == -1 else q
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return p + 1
        p += 1
    return n


def _icu_word(text: str, p: int) -> Tuple[str, int]:
    n = len(text)
    while p < n and text[p].isspace():
        p += 1
    q = p
    while q < n and not text[q].isspace() and text[q] not in "{}":
        q += 1
    return text[p:q], q


def _icu_branches(text: str, p: int, result: Tokens, level: int) -> int:
    n = len(text)
    while p < n:
        word, q = _icu_word(text, p)
        if word.startswith("offset:"):
            if word == "offset:":
                _, q = _icu_word(text, q)
            p = q
            continue
        while q < n and text[q].isspace():
            q += 1
        if not word:
            return q + 1 if q < n and text[q] == "}" else q
        if q >= n or text[q] != "{":
            return q
        p = _icu_message(text, q + 1, result, True, level)
        if p >= n:
            return n
        p += 1
    return n


# --- markup --------------------------------------------------------------

_TAG = re.compile(
    r"<(/?)(\d+|[A-Za-z][\w:.-]*)((?:[^<>\"']|\"[^\"]*\"|'[^']*')*?)(/?)>"
)
_ATTR_NAME = re.compile(r"[^\s\"'<>/=]*")


def _attributes(body: str, start: int, end: int, result: Tokens) -> List[str]:
    names: List[str] = []
    seen: Dict[str, bool] = {}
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
            _error(
                result,
                "html_xml",
                MARKUP_MALFORMED,
                "attribute without a name",
                start,
                end,
            )
            if not has_value:
                p += 1
        else:
            key = name.lower()
            if key in seen:
                _error(
                    result,
                    "html_xml",
                    MARKUP_MALFORMED,
                    "attribute '" + name + "' is repeated",
                    start,
                    end,
                )
            seen[key] = True
            names.append(name)
        if has_value:
            q += 1
            while q < n and body[q].isspace():
                q += 1
            if q < n and body[q] in "\"'":
                close = body.find(body[q], q + 1)
                p = n if close == -1 else close + 1
            else:
                value = re.compile(r"[^\s\"'<>]*").match(body, q)
                p = q + (len(value.group(0)) if value else 0)
                if name:
                    _error(
                        result,
                        "html_xml",
                        MARKUP_MALFORMED,
                        "attribute '" + name + "' has an unquoted value",
                        start,
                        end,
                    )
    return sorted(names)


def _markup(text: str, result: Tokens) -> None:
    stack: List[Token] = []
    taken = [(t.start, t.end) for t in result.tokens]
    for m in _TAG.finditer(text):
        if any(a <= m.start() < b for a, b in taken):
            continue
        closing = m.group(1) == "/"
        name = m.group(2)
        body = m.group(3)
        self_closing = m.group(4) == "/"
        start, end = m.start(), m.end()
        if name.isdigit() and body.strip():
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
        if closing:
            _close(token, stack, result)
        elif not self_closing and name.lower() not in VOID_TAGS:
            stack.append(token)
    for token in stack:
        _error(
            result,
            "html_xml",
            MARKUP_MALFORMED,
            "<" + token.name + "> is not closed",
            token.start,
            token.end,
        )


def _close(token: Token, stack: List[Token], result: Tokens) -> None:
    for depth in range(len(stack) - 1, -1, -1):
        if stack[depth].name == token.name:
            if depth != len(stack) - 1:
                inner = stack[-1].name
                _error(
                    result,
                    "html_xml",
                    MARKUP_MALFORMED,
                    "</"
                    + token.name
                    + "> closes out of order: <"
                    + inner
                    + "> is still open",
                    token.start,
                    token.end,
                )
            del stack[depth:]
            return
    _error(
        result,
        "html_xml",
        MARKUP_MALFORMED,
        "</" + token.name + "> has no opening tag",
        token.start,
        token.end,
    )
