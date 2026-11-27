"""Checks of a locale file's tokens, alone and against its source.

`check` returns the findings and the "not compared" entries of one file. Every
value is checked for malformed tokens (and ICU syntax errors); a translation is
also compared with its source: variable names, placeholders and tag names, never
attribute values. In a plural any form may drop a token the source's forms
hold, but `other` must keep the source `other`'s and no form may add one no
source form holds; `#` counts as the plural argument. Untranslated entries and
values with an ICU syntax error are not compared, and a missing source is
listed as not compared, never as a finding. Each text is parsed and tokenized
once per `placeholders.Cache`.
Standard library only; no network access.
"""

from __future__ import annotations

import bisect
from collections import Counter
from dataclasses import dataclass, field, fields, replace
from operator import attrgetter
from typing import (
    Callable,
    Dict,
    Iterator,
    List,
    Optional,
    Sequence,
    Set,
    Tuple,
    TypeVar,
)

import icu_parser
from locale_entries import Entry, Finding, Group, suffix_groups
from placeholders import (
    MARKUP,
    PLACEHOLDER,
    VARIABLE,
    Cache,
    Token,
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

BILINGUAL = ("PO", "XLIFF")

_EXCERPT = 80

_OUTSIDE = "outside"
_HEAD = "head"
_FORM = "form"

K = TypeVar("K")


@dataclass
class NotCompared:
    file: str
    key: Optional[str]
    reason: str


@dataclass
class Result:
    findings: List[Finding] = field(default_factory=list)
    not_compared: List[NotCompared] = field(default_factory=list)


@dataclass
class _Part:
    """The tokens of one piece of a string: outside text (`_OUTSIDE`), an ICU plural's
    argument (`_HEAD`) or one plural form (`_FORM`). It is required when it is
    outside text or an `other` form; `text` is the whole value it comes from.
    """

    tokens: List[Token]
    kind: str = _OUTSIDE
    other: bool = False
    form: Optional[str] = None
    text: str = ""
    line: int = 0  # the entry's line, when it differs from the finding's (groups)
    path: Tuple[str, ...] = ()  # the select arms and argument a plural form is in

    @property
    def required(self) -> bool:
        return self.kind == _OUTSIDE or self.other


@dataclass
class _Side:
    parts: List[_Part] = field(default_factory=list)
    broken: bool = False
    select: bool = False  # an ICU select: its arms are alternatives

    @property
    def plural(self) -> bool:
        return any(p.kind == _FORM for p in self.parts)

    @property
    def can_miss(self) -> bool:
        return not self.plural or any(p.other for p in self.parts)


def check(
    entries: Sequence[Entry],
    file: str,
    *,
    role: str,
    source: Optional[Sequence[Entry]] = None,
    syntax: str = "generic",
    i18next: bool = False,
    language: Optional[str] = None,
    fmt: str = "",
    cache: Optional[Cache] = None,
    source_cache: Optional[Cache] = None,
) -> Result:
    """Check the entries of one file of `role` `source`, `translation` or `unknown`.

    `source` is the paired source's entries (None when absent or unparsed),
    `syntax` the token syntax (a PO entry's flags override it), `fmt` `PO` or
    `XLIFF` for a bilingual file, `i18next` turns on suffix plural groups, and
    `language` tells an unknown file with a language from one without.
    `cache` holds the parses of this file's texts and `source_cache` those of
    the source's, so a caller can share them with its other checks and files.
    """
    if cache is None:
        cache = Cache(xliff=fmt == "XLIFF")
    if source_cache is None:
        source_cache = cache
    result = Result()
    bilingual = fmt in BILINGUAL
    translation = role == TRANSLATION
    in_source = marks_source_text(role, entries)
    if role == UNKNOWN:
        reason = NO_SOURCE_FILE if language else LANGUAGE_UNKNOWN
        result.not_compared.append(NotCompared(file, None, reason))
    elif translation and not bilingual and source is None:
        result.not_compared.append(NotCompared(file, None, NO_SOURCE_FILE))
    by_key: Dict[str, Entry] = {}
    by_kind: Dict[Tuple[bool, str], Entry] = {}
    source_groups: Dict[Group, List[Tuple[str, Entry]]] = {}
    translation_groups: Dict[Group, List[Tuple[str, Entry]]] = {}
    member_of: Dict[str, Group] = {}
    if source is not None and translation and not bilingual:
        by_key = {entry.key: entry for entry in source}
        # a string and a plural may share a name (Android)
        by_kind = {(bool(entry.plurals), entry.key): entry for entry in source}
        if i18next:
            source_groups = suffix_groups(source, need_other=True)
            translation_groups = suffix_groups(entries, need_other=False)
            for grouped, group_members in translation_groups.items():
                for _, member in group_members:
                    member_of[member.key] = grouped
    done: Set[Group] = set()
    for entry in entries:
        entry_syntax = po_syntax(entry.flags) if fmt == "PO" else syntax
        result.findings.extend(
            _well_formed(cache, file, entry, entry_syntax, bilingual, in_source)
        )
        if not translation:
            continue
        if bilingual:
            if not entry.untranslated:
                found = _compare_own_source(cache, file, entry, entry_syntax)
                result.findings.extend(found)
        elif source is not None:
            group = member_of.get(entry.key) if i18next and not entry.plurals else None
            if group is not None and group in source_groups:
                if group in done:
                    continue
                done.add(group)
                name = f"{group[0]}_ordinal" if group[1] else group[0]
                members = translation_groups[group]
                src = _group_side(source_cache, source_groups[group], syntax)
                tr = _group_side(cache, members, syntax)
                result.findings.extend(
                    _compare(file, name, members[0][1].line, src, tr)
                )
                continue
            counterpart = by_kind.get((bool(entry.plurals), entry.key))
            counterpart = counterpart or by_key.get(entry.key)
            if counterpart is None:
                result.not_compared.append(NotCompared(file, entry.key, NO_SOURCE_KEY))
                continue
            if entry.untranslated:
                continue
            src = _entry_side(source_cache, counterpart, syntax)
            tr = _entry_side(cache, entry, syntax)
            result.findings.extend(_compare(file, entry.key, entry.line, src, tr))
    return result


def marks_source_text(role: str, entries: Sequence[Entry]) -> bool:
    """Whether a bilingual file's source-text findings are `in_source_text`: in a
    translation, or in an unknown file with text of its own (one with none, such
    as a target-less XLIFF, is a source)."""
    if role == UNKNOWN:
        return any(entry.text or entry.plurals for entry in entries)
    return role == TRANSLATION


def _texts(entry: Entry) -> Iterator[str]:
    for text in entry.plurals.values() if entry.plurals else (entry.text,):
        if text:
            yield text


def _well_formed(
    cache: Cache,
    file: str,
    entry: Entry,
    syntax: str,
    bilingual: bool,
    in_source: bool,
) -> List[Finding]:
    # `in_source`: this file is not the source, so its source-text findings
    # are marked `in_source_text`
    found: List[Finding] = []
    if bilingual:
        for text in (entry.source, entry.source_plural):
            if text:
                found.extend(
                    _text_findings(cache, file, entry, text, syntax, in_source)
                )
    for text in _texts(entry):
        found.extend(_text_findings(cache, file, entry, text, syntax, False))
    return found


def _text_findings(
    cache: Cache, file: str, entry: Entry, text: str, syntax: str, in_source: bool
) -> List[Finding]:
    errors = cache.tokens(text, syntax).errors
    icu_errors = cache.message(text).errors if syntax == "icu" else []
    found: List[Tuple[int, Finding]] = []

    def add(offset: int, type_: str, rule: str, detail: str, excerpt: str) -> None:
        finding = Finding(
            file=file,
            line=entry.line,
            type=type_,
            rule=rule,
            key=entry.key,
            detail=detail,
            excerpt=(excerpt or text)[:_EXCERPT],
            in_source_text=in_source,
        )
        found.append((offset, finding))

    for err in errors:
        add(err.start, err.type, err.rule, err.detail, text[err.start : err.end])
    for ierr in icu_errors:
        add(
            ierr.offset,
            ierr.type,
            ierr.rule,
            ierr.message,
            text[ierr.offset : ierr.offset + _EXCERPT],
        )
    found.sort(key=lambda pair: pair[0])
    return [finding for _, finding in found]


def _outer_plurals(
    nodes: Sequence[icu_parser.Node], path: Tuple[str, ...] = ()
) -> Iterator[Tuple[Tuple[str, ...], icu_parser.Argument]]:
    for node in nodes:
        if isinstance(node, icu_parser.Argument):
            if node.type in icu_parser.PLURAL_TYPES:
                yield path + (node.name,), node
            else:
                for branch in node.branches:
                    inner = path + (node.name, branch.selector)
                    for found in _outer_plurals(branch.nodes, inner):
                        yield found


def _pounds(nodes: Sequence[icu_parser.Node], name: str) -> Iterator[Token]:
    for node in nodes:
        if isinstance(node, icu_parser.Pound):
            if icu_parser.is_index(name):
                yield Token(PLACEHOLDER, "", "#", node.start, node.end, index=int(name))
            else:
                yield Token(VARIABLE, name, "#", node.start, node.end)
        elif isinstance(node, icu_parser.Argument):
            inner = node.name if node.type in icu_parser.PLURAL_TYPES else name
            for branch in node.branches:
                for token in _pounds(branch.nodes, inner):
                    yield token


def _text_parts(cache: Cache, text: str, syntax: str) -> _Side:
    """The parts of one string value."""
    tokens = cache.tokens(text, syntax).tokens
    whole = _Side([_Part(tokens, _OUTSIDE, text=text)])
    if syntax != "icu":
        return whole
    message = cache.message(text)
    if message.errors:
        whole.broken = True
        return whole
    # an argument's type is written in the text: no word, no walk of a long message
    select = "select" in text and any(
        a.type == "select" for a in icu_parser.arguments(message)
    )
    whole.select = select
    plurals = list(_outer_plurals(message.nodes))
    if not plurals:
        return whole
    inside: Set[int] = set()
    heads: List[Token] = []
    branches: List[_Part] = []
    starts = [t.start for t in tokens]  # the tokens come in text order
    for path, arg in plurals:
        for branch in arg.branches:
            low = bisect.bisect_left(starts, branch.body_start)
            high = bisect.bisect_left(starts, branch.body_end)
            members = tokens[low:high]
            inside.update(id(t) for t in members)
            members.extend(_pounds(branch.nodes, arg.name))
            branches.append(
                _Part(
                    members,
                    _FORM,
                    other=branch.selector == "other",
                    form=branch.selector,
                    text=text,
                    path=path,
                )
            )
        at = bisect.bisect_left(starts, arg.start)
        while at < len(tokens) and tokens[at].start == arg.start:
            heads.append(tokens[at])
            at += 1
    head_ids = {id(t) for t in heads}
    outside = [t for t in tokens if id(t) not in inside and id(t) not in head_ids]
    head = [_Part(heads, _HEAD, text=text)] if heads else []
    parts = [_Part(outside, _OUTSIDE, text=text)] + head + branches
    return _Side(parts, select=select)


def _entry_side(cache: Cache, entry: Entry, syntax: str) -> _Side:
    side = _Side()
    if entry.plurals:
        last = list(entry.plurals)[-1]
        for form, text in entry.plurals.items():
            if not text:
                continue
            # a named form is `other` by name; a numbered PO form as the last
            other = form == last if icu_parser.is_index(form) else form == "other"
            tokens = cache.tokens(text, syntax).tokens
            side.parts.append(_Part(tokens, _FORM, other, form, text))
    elif entry.text:
        inner = _text_parts(cache, entry.text, syntax)
        side.parts.extend(inner.parts)
        side.broken = inner.broken
        side.select = inner.select
    return side


def _group_side(
    cache: Cache, members: Sequence[Tuple[str, Entry]], syntax: str
) -> _Side:
    side = _Side()
    for category, entry in members:
        if entry.text and not entry.untranslated:
            tokens = cache.tokens(entry.text, syntax).tokens
            side.parts.append(
                _Part(
                    tokens, _FORM, category == "other", category, entry.text, entry.line
                )
            )
    return side


def _source_side(cache: Cache, entry: Entry, syntax: str) -> _Side:
    text = entry.source or ""
    if entry.plurals:
        plural = entry.source_plural or ""
        return _Side(
            [
                _Part(cache.tokens(text, syntax).tokens, _FORM, False, "one", text),
                _Part(
                    cache.tokens(plural, syntax).tokens, _FORM, True, "other", plural
                ),
            ]
        )
    return _text_parts(cache, text, syntax)


def _compare_own_source(
    cache: Cache, file: str, entry: Entry, syntax: str
) -> List[Finding]:
    tr = _entry_side(cache, entry, syntax)
    if not tr.parts:
        return []
    src = _source_side(cache, entry, syntax)
    return _compare(file, entry.key, entry.line, src, tr)


def _compare(file: str, key: str, line: int, src: _Side, tr: _Side) -> List[Finding]:
    if not tr.parts or tr.broken or src.broken or _same(src, tr):
        return []
    src, tr = _implicit(src, tr), _implicit(tr, src)
    found: List[Finding] = []
    for check_one in (_variables, _placeholders, _named_types, _markup):
        finding = check_one(file, key, line, src, tr)
        if finding is not None:
            found.append(finding)
    return found


# positions and spelling: no comparison reads them
_NOT_COMPARED = {"raw", "start", "end", "self_closing"}
# what any comparison reads of a token: every other field
_token_key = attrgetter(*(f.name for f in fields(Token) if f.name not in _NOT_COMPARED))


def _same(src: _Side, tr: _Side) -> bool:
    """The same parts with the same tokens in the same order: no comparison
    can find a difference, so the common case skips them."""
    if len(src.parts) != len(tr.parts):
        return False
    for a, b in zip(src.parts, tr.parts):
        if (a.kind, a.other, a.form, a.path) != (b.kind, b.other, b.form, b.path):
            return False
        if list(map(_token_key, a.tokens)) != list(map(_token_key, b.tokens)):
            return False
    return True


def _implicit(side: _Side, other: _Side) -> _Side:
    """Number `side`'s unnumbered placeholders when `other` numbers all of its own, each
    part on its own (printf from 1, brace from 0): `{} of {}` equals `{0} of {1}`.
    """
    mine = _tokens(side, PLACEHOLDER)
    theirs = _tokens(other, PLACEHOLDER)
    if not mine or not theirs:
        return side
    if any(t.index is not None for t in mine) or any(t.index is None for t in theirs):
        return side
    parts = []
    for part in side.parts:
        tokens: List[Token] = []
        count = 0
        for token in part.tokens:
            if token.kind == PLACEHOLDER:
                start = 1 if token.raw.startswith("%") else 0
                token = replace(token, index=count + start)
                count += 1
            tokens.append(token)
        parts.append(replace(part, tokens=tokens))
    return replace(side, parts=parts)


def _tokens(side: _Side, kind: str, required: bool = False) -> List[Token]:
    return [
        t
        for p in side.parts
        if p.required or not required
        for t in p.tokens
        if t.kind == kind
    ]


@dataclass
class _Delta:
    """What the translation adds that no source part holds, and what a required source part lacks."""

    extra: List[object] = field(default_factory=list)
    missing: List[object] = field(default_factory=list)
    extra_text: List[str] = field(default_factory=list)
    missing_text: List[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.extra or self.missing)


def _labels(
    tokens: Sequence[Token],
    keyfn: Callable[[Token], object],
    labelfn: Callable[[Token], str],
) -> Dict[object, str]:
    labels: Dict[object, str] = {}
    for token in tokens:
        labels.setdefault(keyfn(token), labelfn(token))
    return labels


def _diff(
    src: _Side,
    tr: _Side,
    kind: str,
    keyfn: Callable[[Token], object],
    labelfn: Callable[[Token], str],
    multiset: bool = False,
) -> _Delta:
    """The extra and missing tokens of `kind` by `keyfn`: counts for a multiset,
    otherwise sets, a token missing only when no required translation part has it.
    """
    delta = _Delta()
    source_all = _tokens(src, kind)
    target_all = _tokens(tr, kind)
    if multiset:
        wanted = Counter(keyfn(t) for t in source_all)
        found = Counter(keyfn(t) for t in target_all)
        delta.extra = sorted((found - wanted).elements(), key=str)
        delta.missing = sorted((wanted - found).elements(), key=str)
    else:
        delta.extra = sorted(
            {keyfn(t) for t in target_all} - {keyfn(t) for t in source_all}, key=str
        )
        if tr.can_miss:
            delta.missing = sorted(_missing(src, tr, kind, keyfn), key=str)
    extra_labels = _labels(target_all, keyfn, labelfn)
    missing_labels = _labels(source_all, keyfn, labelfn)
    delta.extra_text = [extra_labels[k] for k in delta.extra]
    delta.missing_text = [missing_labels[k] for k in delta.missing]
    return delta


def _missing(
    src: _Side, tr: _Side, kind: str, keyfn: Callable[[Token], object]
) -> Set[object]:
    """What a required source part holds that the translation lacks. Each source
    `other` form is judged against the translation's `other` forms of the same
    plural (same select arms and name), so one plural's `other` cannot hide
    another's; with none at that path, against every required part.
    """

    def keys(parts: Sequence[_Part]) -> Set[object]:
        return {keyfn(t) for p in parts for t in p.tokens if t.kind == kind}

    outside = [p for p in tr.parts if p.kind == _OUTSIDE]
    provided = keys([p for p in tr.parts if p.required])
    others: Dict[Tuple[str, ...], List[_Part]] = {}
    for part in tr.parts:
        if part.other:
            others.setdefault(part.path, []).append(part)
    judged: Dict[Tuple[str, ...], Set[object]] = {}  # per path, once
    for path, same in others.items():
        judged[path] = keys(outside + same)
    missing = keys([p for p in src.parts if p.kind == _OUTSIDE]) - provided
    for part in src.parts:
        if part.other:
            missing |= keys([part]) - judged.get(part.path, provided)
    return missing


def _quote(names: Sequence[str]) -> str:
    return ", ".join(f"'{n}'" for n in names)


def _detail(delta: _Delta) -> str:
    parts: List[str] = []
    if delta.extra:
        parts.append(f"{_quote(delta.extra_text)} not in the source")
    if delta.missing:
        parts.append(f"{_quote(delta.missing_text)} missing from the translation")
    return "; ".join(parts)


def _culprit(
    tr: _Side, kind: str, keyfn: Callable[[Token], object], delta: _Delta
) -> _Part:
    """The part to point at: one holding an extra token, else the `other` (or first required) part."""
    if delta.extra:
        wanted = set(delta.extra)
        for part in tr.parts:
            if any(t.kind == kind and keyfn(t) in wanted for t in part.tokens):
                return part
        return tr.parts[0]
    for part in tr.parts:
        if part.other:
            return part
    return next((p for p in tr.parts if p.required), tr.parts[0])


def _make(
    file: str,
    key: str,
    line: int,
    part: _Part,
    type_: str,
    rule: str,
    detail: str,
    rules: Optional[List[str]] = None,
) -> Finding:
    return Finding(
        file=file,
        line=part.line or line,
        type=type_,
        rule=rule,
        key=key,
        detail=detail,
        excerpt=part.text[:_EXCERPT],
        plural_form=part.form if part.kind == _FORM else None,
        rules=rules if rules is not None else [rule],
    )


def _variables(
    file: str, key: str, line: int, src: _Side, tr: _Side
) -> Optional[Finding]:
    def name(token: Token) -> object:
        return token.name

    delta = _diff(src, tr, VARIABLE, name, lambda t: t.name)
    if not delta:
        return None
    rules = []
    if delta.extra:
        rules.append(VARIABLE_NOT_IN_SOURCE)
    if delta.missing:
        rules.append(VARIABLE_MISSING)
    part = _culprit(tr, VARIABLE, name, delta)
    return _make(file, key, line, part, "variable", rules[0], _detail(delta), rules)


def _named_types(
    file: str, key: str, line: int, src: _Side, tr: _Side
) -> Optional[Finding]:
    """A named printf token (`%(name)d`) whose letter the source's same name
    lacks. A Ruby `%{name}` prints any value, so among Ruby tokens it matches
    any letter; against another token it reads as `s`."""
    letters: Dict[str, Set[str]] = {}
    for t in _tokens(src, VARIABLE):
        if _letter(t):
            letters.setdefault(t.name, set()).add(_letter(t))
    for part in tr.parts:
        for t in part.tokens:
            if t.kind != VARIABLE or _letter(t) in letters.get(t.name, {_letter(t)}):
                continue
            same = [t] + [s for s in _tokens(src, VARIABLE) if s.name == t.name]
            if all(x.raw.startswith(("%<", "%{")) for x in same) and any(
                x.raw.startswith("%{") for x in same
            ):
                continue
            detail = "the source has {}; the translation has {}".format(
                _list([s for s in _tokens(src, VARIABLE) if s.name == t.name]),
                _list([x for x in _tokens(tr, VARIABLE) if x.name == t.name]),
            )
            return _make(file, key, line, part, "placeholder", PLACEHOLDER_TYPE, detail)
    return None


# printf letters that print the same: `%i` is `%d` in C and in Python
_SAME_LETTER = {"i": "d"}


def _letter(token: Token) -> str:
    # a Ruby `%{name}` prints its value as a string, as `%<name>s` does
    if not token.conversion and token.raw.startswith("%{"):
        return "s"
    return _SAME_LETTER.get(token.conversion, token.conversion)


def _placeholder_key(token: Token) -> object:
    return (token.index, _letter(token))


def _placeholders(
    file: str, key: str, line: int, src: _Side, tr: _Side
) -> Optional[Finding]:
    if src.plural or tr.plural:
        delta = _diff(src, tr, PLACEHOLDER, _placeholder_key, lambda t: t.raw)
        if not delta:
            return None
        # a swap (as many extra as missing) is a type difference
        swapped = bool(delta.extra) and len(delta.extra) == len(delta.missing)
        rule = PLACEHOLDER_TYPE if swapped else PLACEHOLDER_COUNT
        part = _culprit(tr, PLACEHOLDER, _placeholder_key, delta)
        return _make(file, key, line, part, "placeholder", rule, _detail(delta))
    source = _tokens(src, PLACEHOLDER)
    target = _tokens(tr, PLACEHOLDER)
    numbered_s = [t for t in source if t.index is not None]
    numbered_t = [t for t in target if t.index is not None]
    plain_s = [_letter(t) for t in source if t.index is None]
    plain_t = [_letter(t) for t in target if t.index is None]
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
    part = next(
        (
            p
            for p in tr.parts
            if any(
                t.kind == PLACEHOLDER and _placeholder_key(t) in wanted
                for t in p.tokens
            )
        ),
        tr.parts[0],
    )
    return _make(file, key, line, part, "placeholder", rule, detail)


def _list(tokens: Sequence[Token]) -> str:
    return _quote([t.raw for t in tokens]) if tokens else "none"


def _tag_key(token: Token) -> object:
    return (token.name, token.attrs, token.closing)


def _tag(token: Token) -> str:
    if token.closing:
        return f"</{token.name}>"
    return "<" + " ".join((token.name,) + token.attrs) + ">"


def _markup(file: str, key: str, line: int, src: _Side, tr: _Side) -> Optional[Finding]:
    delta = _diff(
        src,
        tr,
        MARKUP,
        _tag_key,
        _tag,
        multiset=not (src.plural or tr.plural or src.select or tr.select),
    )
    if not delta:
        return None
    part = _culprit(tr, MARKUP, _tag_key, delta)
    return _make(file, key, line, part, "html_xml", MARKUP_DIFFERS, _detail(delta))
