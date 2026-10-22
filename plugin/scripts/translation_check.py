"""Checks of a locale file's tokens, alone and against its source.

`check` runs on one parsed file and gives its findings and the "not compared"
entries:

- Every value of every file, source or translation, is checked for malformed
  tokens (`locale_tokens`) and, in an ICU file, for ICU syntax errors.
- A translation is also compared with its source string: the variable names,
  the placeholders (count, conversion, index) and the markup (tag names and
  attribute names, never attribute values). A `msgid` or `<source>` that is
  malformed in a bilingual translation file is flagged `in_source_text`.
- In a plural, any form may drop a token the source's forms hold, but the
  `other` form must keep the tokens of the source's `other` form, and no form
  may add a token no source form holds. `#` counts as the plural argument.
- A fuzzy or empty PO entry is untranslated and never compared, and neither
  is a string whose source or translation has an ICU syntax error.
- A file or key with no source, and a file of unknown language, is listed as
  not compared and never gets a finding of this kind.

Standard library only; no network access.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Set, Tuple

import icu_parser
import po_parser
import xliff_parser
from locale_model import PLURAL, STRING, Finding, ParsedFile, Unit, Value
from locale_tokens import (
    MARKUP,
    PLACEHOLDER,
    VARIABLE,
    Token,
    extract,
    po_syntax,
)

SOURCE = "source"
TRANSLATION = "translation"
UNKNOWN = "unknown"

NO_SOURCE_FILE = "no-source-file"
NO_SOURCE_KEY = "no-source-key"
LANGUAGE_UNKNOWN = "language-unknown"

VARIABLE_MISSING = "variable-missing"
VARIABLE_NOT_IN_SOURCE = "variable-not-in-source"
PLACEHOLDER_COUNT = "placeholder-count"
PLACEHOLDER_TYPE = "placeholder-type"
MARKUP_DIFFERS = "markup-differs"

_EXCERPT = 80
_CATEGORIES = "zero|one|two|few|many|other"
_ORDINAL_KEY = re.compile(r"^(.+)_ordinal_(%s)$" % _CATEGORIES)
_CARDINAL_KEY = re.compile(r"^(.+)_(%s)$" % _CATEGORIES)

_OUTSIDE = "outside"
_HEAD = "head"
_FORM = "form"


@dataclass
class NotCompared:
    """A file (`key` None) or a key left out of the comparison, and why."""

    file: str
    key: Optional[str]
    reason: str


@dataclass
class Result:
    findings: List[Finding] = field(default_factory=list)
    not_compared: List[NotCompared] = field(default_factory=list)


@dataclass
class _Part:
    """The tokens of one piece of a string.

    `_OUTSIDE` is text outside any plural branch (or a whole plain string),
    `_HEAD` the argument of an ICU plural, and `_FORM` one plural form. A part
    is required when it is outside text or an `other` form.
    """

    tokens: List[Token]
    kind: str = _OUTSIDE
    other: bool = False
    form: Optional[str] = None
    value: Optional[Value] = None

    @property
    def required(self) -> bool:
        return self.kind == _OUTSIDE or self.other


@dataclass
class _Side:
    parts: List[_Part] = field(default_factory=list)
    broken: bool = False

    @property
    def plural(self) -> bool:
        return any(p.kind == _FORM for p in self.parts)

    @property
    def can_miss(self) -> bool:
        """False when the side has plural forms but no `other` to judge."""
        return not self.plural or any(p.other for p in self.parts)


def check(
    parsed: ParsedFile,
    file: str,
    *,
    role: str,
    source: Optional[ParsedFile] = None,
    syntax: str = "generic",
    i18next: bool = False,
    language: Optional[str] = None,
) -> Result:
    """Check one parsed file.

    `role` is `source`, `translation` or `unknown`.
    `source` is the paired source file of a non-bilingual translation. `syntax`
    is the token syntax of the file (`locale_tokens.SYNTAXES`); a PO entry's
    flags override it. `i18next` turns on the suffix plural groups of keys.
    `language` tells an unknown file with a known language (no source file)
    from one with none. An unparseable file gives an empty result.
    """
    result = Result()
    if not parsed.parseable:
        return result
    bilingual = parsed.format in (po_parser.FORMAT, xliff_parser.FORMAT)
    translation = role == TRANSLATION
    paired = source if source is not None and source.parseable else None
    if role == UNKNOWN:
        reason = NO_SOURCE_FILE if language else LANGUAGE_UNKNOWN
        result.not_compared.append(NotCompared(file, None, reason))
    elif translation and not bilingual and paired is None:
        result.not_compared.append(NotCompared(file, None, NO_SOURCE_FILE))
    by_key: Dict[str, Unit] = {}
    source_groups: Dict[Tuple[str, bool], List[Unit]] = {}
    translation_groups: Dict[Tuple[str, bool], List[Unit]] = {}
    if paired is not None and translation and not bilingual:
        by_key = {unit.key: unit for unit in paired.units}
        if i18next:
            source_groups = _groups(paired.units, True)
            translation_groups = _groups(parsed.units, False)
    done: Set[Tuple[str, bool]] = set()
    for unit in parsed.units:
        unit_syntax = _syntax(parsed, unit, syntax)
        result.findings.extend(
            _well_formed(file, unit, unit_syntax, bilingual, translation)
        )
        if not translation:
            continue
        if bilingual:
            if parsed.format == po_parser.FORMAT and po_parser.is_untranslated(unit):
                continue
            result.findings.extend(_compare_own_source(file, unit, unit_syntax))
        elif paired is not None:
            group = _group_id(unit) if i18next else None
            if group is not None and group in source_groups:
                if group in done:
                    continue
                done.add(group)
                name = _group_name(group)
                members = source_groups[group]
                src = _group_side(members, syntax)
                tr = _group_side(translation_groups[group], syntax)
                result.findings.extend(_compare(file, name, src, tr))
                continue
            counterpart = by_key.get(unit.key)
            if counterpart is None:
                result.not_compared.append(NotCompared(file, unit.key, NO_SOURCE_KEY))
                continue
            src = _unit_side(counterpart, syntax)
            tr = _unit_side(unit, syntax)
            result.findings.extend(_compare(file, unit.key, src, tr))
    return result


# --- syntax and keys -----------------------------------------------------


def _syntax(parsed: ParsedFile, unit: Unit, syntax: str) -> str:
    if parsed.format == po_parser.FORMAT:
        return po_syntax(unit.flags)
    return syntax


def _group_id(unit: Unit) -> Optional[Tuple[str, bool]]:
    """The i18next plural group a key belongs to: (base, ordinal)."""
    if unit.kind != STRING:
        return None
    match = _ORDINAL_KEY.match(unit.key)
    if match:
        return (match.group(1), True)
    match = _CARDINAL_KEY.match(unit.key)
    if match:
        return (match.group(1), False)
    return None


def _group_name(group: Tuple[str, bool]) -> str:
    return f"{group[0]}_ordinal" if group[1] else group[0]


def _groups(
    units: Sequence[Unit], need_other: bool
) -> Dict[Tuple[str, bool], List[Unit]]:
    """The i18next suffix groups of a file; a source group needs an `other`."""
    groups: Dict[Tuple[str, bool], List[Unit]] = {}
    for unit in units:
        group = _group_id(unit)
        if group is not None:
            groups.setdefault(group, []).append(unit)
    return {
        group: members
        for group, members in groups.items()
        if not need_other or any(_suffix(m.key) == "other" for m in members)
    }


def _suffix(key: str) -> str:
    match = _ORDINAL_KEY.match(key) or _CARDINAL_KEY.match(key)
    return match.group(2) if match else ""


# --- well-formed tokens --------------------------------------------------


def _where(value: Value, text: str, offset: int) -> Tuple[int, Optional[int]]:
    """The line and column of `offset` in a value's text.

    A decoded newline is not always a file line (a JSON `\\n` escape), so the
    line moves down only inside a value that spans several file lines.
    """
    line = value.line
    if value.end_line > value.line:
        line = min(value.line + icu_parser.line_at(text, offset) - 1, value.end_line)
    return line, (value.col if line == value.line else None)


def _well_formed(
    file: str, unit: Unit, syntax: str, bilingual: bool, translation: bool
) -> List[Finding]:
    found: List[Finding] = []
    if bilingual:
        in_source = translation
        for text in (unit.source_text, unit.source_plural):
            if text:
                found.extend(_text_findings(file, unit, text, syntax, None, in_source))
    for value in unit.values:
        if value.text:
            found.extend(_text_findings(file, unit, value.text, syntax, value, False))
    return found


def _text_findings(
    file: str,
    unit: Unit,
    text: str,
    syntax: str,
    value: Optional[Value],
    in_source: bool,
) -> List[Finding]:
    found: List[Tuple[int, Finding]] = []

    def add(offset: int, type_: str, rule: str, detail: str, excerpt: str) -> None:
        if value is None:
            line, col, span = unit.line, None, None
        else:
            line, col = _where(value, text, offset)
            span = value.span
        found.append(
            (
                offset,
                Finding(
                    file=file,
                    line=line,
                    type=type_,
                    rule=rule,
                    key=unit.key,
                    detail=detail,
                    col=col,
                    excerpt=(excerpt or text)[:_EXCERPT],
                    span=span,
                    in_source_text=in_source,
                ),
            )
        )

    for err in extract(text, syntax).errors:
        add(err.start, err.type, err.rule, err.detail, text[err.start : err.end])
    if syntax == "icu":
        for ierr in icu_parser.parse(text).errors:
            add(
                ierr.offset,
                ierr.type,
                ierr.rule,
                ierr.message,
                text[ierr.offset : ierr.offset + _EXCERPT],
            )
    found.sort(key=lambda pair: pair[0])
    return [finding for _, finding in found]


# --- sides ---------------------------------------------------------------


def _outer_plurals(nodes: Sequence[icu_parser.Node]) -> Iterator[icu_parser.Argument]:
    for node in nodes:
        if isinstance(node, icu_parser.Argument):
            if node.type in icu_parser.PLURAL_TYPES:
                yield node
            else:
                for branch in node.branches:
                    for inner in _outer_plurals(branch.nodes):
                        yield inner


def _pounds(nodes: Sequence[icu_parser.Node], name: str) -> Iterator[Token]:
    """`#` as its plural argument: `{0}` for a positional one, else `{name}`."""
    for node in nodes:
        if isinstance(node, icu_parser.Pound):
            if name.isascii() and name.isdigit() and len(name) <= 9:
                yield Token(PLACEHOLDER, "", "#", node.start, node.end, index=int(name))
            else:
                yield Token(VARIABLE, name, "#", node.start, node.end)
        elif isinstance(node, icu_parser.Argument):
            inner = node.name if node.type in icu_parser.PLURAL_TYPES else name
            for branch in node.branches:
                for token in _pounds(branch.nodes, inner):
                    yield token


def _text_parts(text: str, syntax: str, value: Optional[Value]) -> _Side:
    """The parts of one string value: one part, or one per ICU plural branch."""
    tokens = extract(text, syntax).tokens
    whole = _Side([_Part(tokens, _OUTSIDE, value=value)])
    if syntax != "icu":
        return whole
    message = icu_parser.parse(text)
    if message.errors:
        whole.broken = True
        return whole
    plurals = list(_outer_plurals(message.nodes))
    if not plurals:
        return whole
    inside: Set[int] = set()
    heads: List[Token] = []
    branches: List[_Part] = []
    for arg in plurals:
        for branch in arg.branches:
            members = [
                t for t in tokens if branch.body_start <= t.start < branch.body_end
            ]
            inside.update(id(t) for t in members)
            members.extend(_pounds(branch.nodes, arg.name))
            branches.append(
                _Part(
                    members,
                    _FORM,
                    other=branch.selector == "other",
                    form=branch.selector,
                    value=value,
                )
            )
        heads.extend(t for t in tokens if t.start == arg.start)
    head_ids = {id(t) for t in heads}
    outside = [t for t in tokens if id(t) not in inside and id(t) not in head_ids]
    return _Side(
        [_Part(outside, _OUTSIDE, value=value)] + _head(heads, value) + branches
    )


def _head(tokens: List[Token], value: Optional[Value]) -> List[_Part]:
    return [_Part(tokens, _HEAD, value=value)] if tokens else []


def _other_form(unit: Unit, value: Value) -> bool:
    """A named form is `other` by name; a numbered PO form is `other` as the last."""
    if value.form is not None and value.form.isdigit():
        return value is unit.values[-1]
    return value.form == "other"


def _unit_side(unit: Unit, syntax: str) -> _Side:
    side = _Side()
    for value in unit.values:
        if not value.text:
            continue
        if unit.kind == PLURAL:
            tokens = extract(value.text, syntax).tokens
            side.parts.append(
                _Part(tokens, _FORM, _other_form(unit, value), value.form, value)
            )
        else:
            inner = _text_parts(value.text, syntax, value)
            side.parts.extend(inner.parts)
            side.broken = side.broken or inner.broken
    return side


def _group_side(members: Sequence[Unit], syntax: str) -> _Side:
    side = _Side()
    for unit in members:
        for value in unit.values:
            if value.text:
                suffix = _suffix(unit.key)
                tokens = extract(value.text, syntax).tokens
                side.parts.append(
                    _Part(tokens, _FORM, suffix == "other", suffix, value)
                )
    return side


def _source_side(unit: Unit, syntax: str) -> _Side:
    """The source string of a bilingual unit: its `msgid` or `<source>`."""
    text = unit.source_text or ""
    if unit.kind == PLURAL:
        return _Side(
            [
                _Part(extract(text, syntax).tokens, _FORM, False, "one"),
                _Part(
                    extract(unit.source_plural or "", syntax).tokens,
                    _FORM,
                    True,
                    "other",
                ),
            ]
        )
    return _text_parts(text, syntax, None)


def _compare_own_source(file: str, unit: Unit, syntax: str) -> List[Finding]:
    tr = _unit_side(unit, syntax)
    if not tr.parts:
        return []
    return _compare(file, unit.key, _source_side(unit, syntax), tr)


# --- comparison ----------------------------------------------------------


def _compare(file: str, key: str, src: _Side, tr: _Side) -> List[Finding]:
    if not tr.parts or tr.broken or src.broken:
        return []
    found: List[Finding] = []
    for check_one in (_variables, _placeholders, _markup):
        finding = check_one(file, key, src, tr)
        if finding is not None:
            found.append(finding)
    return found


def _tokens(side: _Side, kind: str, required: bool = False) -> List[Token]:
    return [
        t
        for p in side.parts
        if p.required or not required
        for t in p.tokens
        if t.kind == kind
    ]


def _make(
    file: str,
    key: str,
    part: _Part,
    type_: str,
    rule: str,
    detail: str,
    rules: Optional[List[str]] = None,
) -> Finding:
    value = part.value
    assert value is not None
    return Finding(
        file=file,
        line=value.line,
        type=type_,
        rule=rule,
        key=key,
        detail=detail,
        col=value.col,
        excerpt=value.text[:_EXCERPT],
        span=value.span,
        plural_form=part.form if part.kind == _FORM else None,
        rules=rules if rules is not None else [rule],
    )


def _part_holding(
    side: _Side, kind: str, wanted: Set[object], keyfn: Callable[[Token], object]
) -> _Part:
    for part in side.parts:
        if any(t.kind == kind and keyfn(t) in wanted for t in part.tokens):
            return part
    return side.parts[0]


def _missing_part(side: _Side) -> _Part:
    for part in side.parts:
        if part.other:
            return part
    return next((p for p in side.parts if p.required), side.parts[0])


def _quote(names: Sequence[str]) -> str:
    return ", ".join(f"'{n}'" for n in names)


def _variables(file: str, key: str, src: _Side, tr: _Side) -> Optional[Finding]:
    source_all = {t.name for t in _tokens(src, VARIABLE)}
    extra = sorted({t.name for t in _tokens(tr, VARIABLE)} - source_all)
    missing: List[str] = []
    if tr.can_miss:
        required = {t.name for t in _tokens(src, VARIABLE, True)}
        provided = {t.name for t in _tokens(tr, VARIABLE, True)}
        missing = sorted(required - provided)
    if not extra and not missing:
        return None
    parts: List[str] = []
    rules: List[str] = []
    if extra:
        parts.append(f"{_quote(extra)} not in the source")
        rules.append(VARIABLE_NOT_IN_SOURCE)
    if missing:
        parts.append(f"{_quote(missing)} missing from the translation")
        rules.append(VARIABLE_MISSING)
    wanted: Set[object] = set(extra)
    part = (
        _part_holding(tr, VARIABLE, wanted, lambda t: t.name)
        if extra
        else _missing_part(tr)
    )
    return _make(file, key, part, "variable", rules[0], "; ".join(parts), rules)


def _placeholder_key(token: Token) -> Tuple[Optional[int], str]:
    return (token.index, token.conversion)


def _placeholders(file: str, key: str, src: _Side, tr: _Side) -> Optional[Finding]:
    if src.plural or tr.plural:
        return _plural_placeholders(file, key, src, tr)
    source = _tokens(src, PLACEHOLDER)
    target = _tokens(tr, PLACEHOLDER)
    numbered_s = [t for t in source if t.index is not None]
    numbered_t = [t for t in target if t.index is not None]
    plain_s = [t.conversion for t in source if t.index is None]
    plain_t = [t.conversion for t in target if t.index is None]
    count = {t.index for t in numbered_s} != {t.index for t in numbered_t}
    count = count or len(plain_s) != len(plain_t)
    kind = {_placeholder_key(t) for t in numbered_s} != {
        _placeholder_key(t) for t in numbered_t
    } or plain_s != plain_t
    if not count and not kind:
        return None
    rule = PLACEHOLDER_COUNT if count else PLACEHOLDER_TYPE
    detail = "the source has {}; the translation has {}".format(
        _list(source), _list(target)
    )
    wanted = {_placeholder_key(t) for t in target} - {
        _placeholder_key(t) for t in source
    }
    part = _part_holding(tr, PLACEHOLDER, set(wanted), _placeholder_key)
    return _make(file, key, part, "placeholder", rule, detail)


def _list(tokens: Sequence[Token]) -> str:
    return _quote([t.raw for t in tokens]) if tokens else "none"


def _plural_placeholders(
    file: str, key: str, src: _Side, tr: _Side
) -> Optional[Finding]:
    source_all = {_placeholder_key(t) for t in _tokens(src, PLACEHOLDER)}
    extra = {_placeholder_key(t) for t in _tokens(tr, PLACEHOLDER)} - source_all
    missing: Set[Tuple[Optional[int], str]] = set()
    if tr.can_miss:
        required = {_placeholder_key(t) for t in _tokens(src, PLACEHOLDER, True)}
        provided = {_placeholder_key(t) for t in _tokens(tr, PLACEHOLDER, True)}
        missing = required - provided
    if not extra and not missing:
        return None
    swapped = bool(extra) and len(extra) == len(missing)
    rule = PLACEHOLDER_TYPE if swapped else PLACEHOLDER_COUNT
    parts: List[str] = []
    if extra:
        parts.append(f"{_quote(_names(tr, extra))} not in the source")
    if missing:
        parts.append(f"{_quote(_names(src, missing))} missing from the translation")
    part = (
        _part_holding(tr, PLACEHOLDER, set(extra), _placeholder_key)
        if extra
        else _missing_part(tr)
    )
    return _make(file, key, part, "placeholder", rule, "; ".join(parts))


def _names(side: _Side, keys: Set[Tuple[Optional[int], str]]) -> List[str]:
    seen: List[str] = []
    for token in _tokens(side, PLACEHOLDER):
        if _placeholder_key(token) in keys and token.raw not in seen:
            seen.append(token.raw)
    return seen


def _tag_key(token: Token) -> Tuple[str, Tuple[str, ...], bool]:
    return (token.name, token.attrs, token.closing)


def _tag(key: Tuple[str, Tuple[str, ...], bool]) -> str:
    name, attrs, closing = key
    if closing:
        return f"</{name}>"
    return "<" + " ".join((name,) + attrs) + ">"


def _markup(file: str, key: str, src: _Side, tr: _Side) -> Optional[Finding]:
    extra: List[Tuple[str, Tuple[str, ...], bool]]
    missing: List[Tuple[str, Tuple[str, ...], bool]]
    if src.plural or tr.plural:
        source_all = {_tag_key(t) for t in _tokens(src, MARKUP)}
        extra = sorted({_tag_key(t) for t in _tokens(tr, MARKUP)} - source_all)
        missing = []
        if tr.can_miss:
            required = {_tag_key(t) for t in _tokens(src, MARKUP, True)}
            provided = {_tag_key(t) for t in _tokens(tr, MARKUP, True)}
            missing = sorted(required - provided)
    else:
        source_count = Counter(_tag_key(t) for t in _tokens(src, MARKUP))
        target_count = Counter(_tag_key(t) for t in _tokens(tr, MARKUP))
        extra = sorted((target_count - source_count).elements())
        missing = sorted((source_count - target_count).elements())
    if not extra and not missing:
        return None
    parts: List[str] = []
    if extra:
        parts.append(f"{_quote([_tag(k) for k in extra])} not in the source")
    if missing:
        parts.append(
            f"{_quote([_tag(k) for k in missing])} missing from the translation"
        )
    part = (
        _part_holding(tr, MARKUP, set(extra), _tag_key) if extra else _missing_part(tr)
    )
    return _make(file, key, part, "html_xml", MARKUP_DIFFERS, "; ".join(parts))
