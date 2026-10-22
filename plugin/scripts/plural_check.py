"""Plural checks for the locale files, per format, against a language's set.

A plural must hold exactly the plural categories Transifex lists for the file's
language (`plural_rules`, not CLDR). Five rules, each reported as a `plural`
finding:

1. `plural-category-unknown`: a name that is not one of the six categories.
2. `plural-other-missing`: no `other`.
3. `plural-category-missing`: a category of the language's set is missing.
4. `plural-category-extra`: a category outside the language's set.
5. `po-plural-count`: the number of `msgstr[n]` differs from the header's
   `nplurals`.

Rules 3 and 4 apply only to a plural Transifex stores as one: a whole ICU value
that is one `plural` without `=N` selectors, i18next suffix groups, and Android
and YAML plurals. A nested ICU plural, or one with `=N` selectors, gets rules 1
and 2 only; so does a `selectordinal` or an i18next ordinal group, since the
table holds cardinal sets. A plural gives at most one finding: `rule` is the
first rule that applies, `rules` lists all of them, and `detail` names every
problem. Standard library only; no network access.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

import icu_parser
import plural_rules
import po_parser
from locale_model import CATEGORIES, PLURAL, STRING, Finding, ParsedFile, Unit, Value

UNKNOWN = "plural-category-unknown"
OTHER_MISSING = "plural-other-missing"
MISSING = "plural-category-missing"
EXTRA = "plural-category-extra"
PO_COUNT = "po-plural-count"

_EXCERPT = 80
_SUFFIX = "|".join(CATEGORIES)
_ORDINAL_KEY = re.compile(r"^(.+)_ordinal_(%s)$" % _SUFFIX)
_CARDINAL_KEY = re.compile(r"^(.+)_(%s)$" % _SUFFIX)


def check(
    parsed: ParsedFile,
    file: str,
    language: Optional[str],
    *,
    icu: bool = False,
    i18next: bool = False,
    source: Optional[ParsedFile] = None,
) -> List[Finding]:
    """The plural findings of one parsed file, in file order.

    `language` is the file's Transifex language code (None when unknown).
    `icu` turns on the ICU checks of string values and `i18next` the suffix
    groups of keys; the caller decides both from the file's syntax. `source` is
    the paired source file's parse, used only to decide which i18next keys form
    a plural; without it the file's own keys decide.
    """
    found: List[Finding] = []
    cats = plural_rules.categories(language) if language else None
    if i18next:
        found.extend(_check_suffix_groups(parsed.units, file, language, cats, source))
    for unit in parsed.units:
        if unit.kind == PLURAL:
            if parsed.format == po_parser.FORMAT:
                found.extend(_check_po(parsed, unit, file))
            else:
                found.extend(_check_named_plural(unit, file, language, cats))
        elif icu and unit.kind == STRING:
            for value in unit.values:
                found.extend(_check_icu_value(unit, value, file, language, cats))
    return found


def _problems(
    names: List[str],
    language: Optional[str],
    cats: Optional[Tuple[str, ...]],
    exact: bool,
    check_unknown: bool = True,
) -> Tuple[List[str], str]:
    """The rules that apply to a plural's names, and the detail naming them."""
    rules: List[str] = []
    parts: List[str] = []
    unknown = [n for n in names if n not in CATEGORIES] if check_unknown else []
    if unknown:
        rules.append(UNKNOWN)
        parts.append(
            _quote(unknown, "is not a plural category", "are not plural categories")
        )
    missing: List[str] = []
    if "other" not in names:
        rules.append(OTHER_MISSING)
        missing.append("other")
    if exact and cats is not None:
        absent = [c for c in cats if c != "other" and c not in names]
        if absent:
            rules.append(MISSING)
            missing = absent + missing
    if missing:
        parts.append(_quote(missing, "is missing", "are missing"))
    if exact and cats is not None:
        extra = [n for n in names if n in CATEGORIES and n not in cats]
        if extra:
            rules.append(EXTRA)
            parts.append(_quote(extra, "is not used", "are not used"))
        if MISSING in rules or EXTRA in rules:
            parts.append(f"{language} uses {', '.join(cats)}")
    # Order the rules as numbered: unknown, other missing, missing, extra.
    order = [UNKNOWN, OTHER_MISSING, MISSING, EXTRA]
    return sorted(rules, key=order.index), "; ".join(parts)


def _quote(names: List[str], one: str, many: str) -> str:
    quoted = [f"'{n}'" for n in names]
    if len(quoted) == 1:
        return f"{quoted[0]} {one}"
    return f"{', '.join(quoted[:-1])} and {quoted[-1]} {many}"


def _finding(
    file: str,
    key: str,
    line: int,
    rules: List[str],
    detail: str,
    excerpt: str,
    span: Optional[Tuple[int, int]],
    col: Optional[int] = None,
) -> Finding:
    return Finding(
        file=file,
        line=line,
        type="plural",
        rule=rules[0],
        key=key,
        detail=detail,
        col=col,
        excerpt=excerpt[:_EXCERPT],
        span=span,
        rules=rules,
    )


def _cover(values: List[Value]) -> Optional[Tuple[int, int]]:
    if not values:
        return None
    return (min(v.span[0] for v in values), max(v.span[1] for v in values))


def _check_named_plural(
    unit: Unit, file: str, language: Optional[str], cats: Optional[Tuple[str, ...]]
) -> List[Finding]:
    names = [v.form for v in unit.values if v.form is not None]
    rules, detail = _problems(names, language, cats, exact=True)
    if not rules:
        return []
    return [
        _finding(
            file,
            unit.key,
            unit.line,
            rules,
            detail,
            ", ".join(names),
            _cover(unit.values),
        )
    ]


def _check_po(parsed: ParsedFile, unit: Unit, file: str) -> List[Finding]:
    if file.lower().endswith(".pot"):
        return []
    count = po_parser.nplurals(parsed)
    if count is None or po_parser.is_untranslated(unit):
        return []
    forms = len(unit.values)
    if forms == count:
        return []
    detail = f"the entry has {forms} msgstr forms; the header's nplurals is {count}"
    return [
        _finding(
            file,
            unit.key,
            unit.line,
            [PO_COUNT],
            detail,
            unit.source_plural or unit.source_text or "",
            _cover(unit.values),
        )
    ]


_Groups = Dict[str, List[Tuple[str, Unit]]]


def _suffix_members(units: List[Unit]) -> Tuple[_Groups, _Groups]:
    """The keys of `units` that end in a plural suffix, by base."""
    cardinal: _Groups = {}
    ordinal: _Groups = {}
    for unit in units:
        if unit.kind != STRING:
            continue
        match = _ORDINAL_KEY.match(unit.key)
        if match:
            ordinal.setdefault(match.group(1), []).append((match.group(2), unit))
            continue
        match = _CARDINAL_KEY.match(unit.key)
        if match:
            cardinal.setdefault(match.group(1), []).append((match.group(2), unit))
    return cardinal, ordinal


def _with_other(groups: _Groups) -> _Groups:
    return {b: m for b, m in groups.items() if any(n == "other" for n, _ in m)}


def _check_suffix_groups(
    units: List[Unit],
    file: str,
    language: Optional[str],
    cats: Optional[Tuple[str, ...]],
    source: Optional[ParsedFile] = None,
) -> List[Finding]:
    """i18next v4 groups: `base_one` ... `base_other` and `base_ordinal_<cat>`.

    Keys sharing a base are a plural only where the source file holds
    `<base>_other` (ordinals: `<base>_ordinal_other`). A file with no source
    takes that from its own keys.
    """
    cardinal, ordinal = _suffix_members(units)
    if source is None:
        cardinal, ordinal = _with_other(cardinal), _with_other(ordinal)
    else:
        src_cardinal, src_ordinal = _suffix_members(source.units)
        src_cardinal, src_ordinal = _with_other(src_cardinal), _with_other(src_ordinal)
        cardinal = {b: m for b, m in cardinal.items() if b in src_cardinal}
        ordinal = {b: m for b, m in ordinal.items() if b in src_ordinal}
    found: List[Finding] = []
    for groups, exact in ((cardinal, True), (ordinal, False)):
        for base, members in groups.items():
            names = [name for name, _ in members]
            rules, detail = _problems(
                names, language, cats, exact=exact, check_unknown=False
            )
            if not rules:
                continue
            first = members[0][1]
            values = [v for _, unit in members for v in unit.values]
            key = base if exact else f"{base}_ordinal"
            found.append(
                _finding(
                    file,
                    key,
                    first.line,
                    rules,
                    detail,
                    ", ".join(names),
                    _cover(values),
                )
            )
    found.sort(key=lambda f: f.line)
    return found


def _check_icu_value(
    unit: Unit,
    value: Value,
    file: str,
    language: Optional[str],
    cats: Optional[Tuple[str, ...]],
) -> List[Finding]:
    message = icu_parser.parse(value.text)
    if message.errors:
        return []
    whole = None
    if len(message.nodes) == 1 and isinstance(message.nodes[0], icu_parser.Argument):
        whole = message.nodes[0]
    found: List[Finding] = []
    for arg in icu_parser.arguments(message):
        if arg.type not in ("plural", "selectordinal"):
            continue
        names = [b.selector for b in arg.branches if not b.explicit]
        explicit = any(b.explicit for b in arg.branches)
        exact = arg is whole and arg.type == "plural" and not explicit
        rules, detail = _problems(names, language, cats, exact=exact)
        if not rules:
            continue
        # A decoded newline is not always a file line (a JSON `\\n` escape), so
        # the line moves down only inside a value that spans several file lines.
        line = value.line
        if value.end_line > value.line:
            inside = icu_parser.line_at(value.text, arg.start) - 1
            line = min(value.line + inside, value.end_line)
        col = value.col if line == value.line else None
        found.append(
            _finding(
                file,
                unit.key,
                line,
                rules,
                detail,
                value.text[arg.start : arg.end],
                value.span,
                col,
            )
        )
    return found
