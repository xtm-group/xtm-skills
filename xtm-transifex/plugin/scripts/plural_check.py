"""Plural checks, per format, against the categories Transifex lists for a language.

Rules, each a `plural` finding: `plural-category-unknown`, `plural-other-missing`,
`plural-category-missing` and `plural-category-extra` (against the language's
set), `po-plural-count` (the `msgstr[n]` count differs from `nplurals`),
`plural-not-whole` (a JSON value whose first `plural` Transifex doesn't read as
the whole value: text before it makes the value plain text, text after it stays
untranslated or makes Transifex refuse the file) and `plural-source-plain` (a
JSON plural whose source string Transifex reads as plain text: it refuses the
file). The category rules apply only to a plural Transifex stores as one (a whole ICU
`plural` without `=N`, i18next suffix groups, Android and YAML plurals); other
plurals, `selectordinal` and ordinal groups get the first two only. One plural
gives one finding: `rule` is the first that applies, `rules` all of them.
Standard library only; no network access.
"""

from __future__ import annotations

from typing import Callable, List, Optional, Sequence, Set, Tuple

import icu_parser
import json_parser
import languages
from locale_entries import CATEGORIES, Entry, Finding, Group, suffix_groups

UNKNOWN = "plural-category-unknown"
OTHER_MISSING = "plural-other-missing"
MISSING = "plural-category-missing"
EXTRA = "plural-category-extra"
PO_COUNT = "po-plural-count"
NOT_WHOLE = "plural-not-whole"
SOURCE_PLAIN = "plural-source-plain"

_EXCERPT = 80
_BEFORE = "Transifex reads this value as plain text: move the text before the plural into each branch"
_AFTER = (
    "Transifex leaves the text after this plural untranslated: move it into each branch"
)
_REFUSED_AFTER = (
    "Transifex refuses the file: move the text after this plural into each branch"
)
_CANT_READ = "Transifex refuses the file: it can't read"
_SOURCE_PLAIN = (
    "Transifex refuses the file: the source reads as plain text;"
    " make it a plural, or this plain text"
)


def check(
    entries: Sequence[Entry],
    file: str,
    language: Optional[str],
    *,
    icu: bool = False,
    i18next: bool = False,
    source: Optional[Sequence[Entry]] = None,
    source_language: Optional[str] = None,
    fmt: str = "",
    nplurals: Optional[int] = None,
    parse: Callable[[str], icu_parser.Message] = icu_parser.parse,
) -> List[Finding]:
    """The plural findings of one file's entries, in file order.

    `language` is the file's code (None when unknown). `icu` and `i18next` turn on
    the ICU and suffix-group checks. `source` and `source_language` (the file's
    own when None) decide which i18next keys form a plural. `fmt` is `PO` for a PO
    file, whose header count is `nplurals`. `parse` reads an ICU text, so the
    caller can share one parse of each text with its other checks. In a JSON
    format, a `source` string Transifex reads as plain text makes its key's
    plural a `plural-source-plain` finding; with `icu` off, the only finding.
    """
    found: List[Finding] = []
    cats = languages.categories(language) if language else None
    # only JSON: elsewhere Transifex skips such a translation and keeps the file
    by_key = {}
    if source is not None and fmt in json_parser.FORMATS:
        by_key = {e.key: e for e in source}

    def source_plain(entry: Entry) -> bool:
        # a plural's type is written in the text; cheaper than the regex below
        if "plural" not in entry.text:
            return False
        held = by_key.get(entry.key)
        return (
            held is not None
            and json_parser.reads_plural(entry.text, fmt)
            and not json_parser.reads_plural(held.text, fmt)
        )

    if i18next:
        found.extend(
            _check_suffix_groups(entries, file, language, cats, source, source_language)
        )
    for entry in entries:
        if entry.plurals:
            if fmt == "PO":
                found.extend(_check_po(entry, file, nplurals))
            else:
                found.extend(_check_named_plural(entry, file, language, cats))
        elif icu:
            refused = source_plain(entry)
            found.extend(
                _check_icu_entry(entry, file, language, cats, parse, fmt, refused)
            )
        elif source_plain(entry):
            # Transifex reads the JSON plural whatever the repo's framework
            rules = [SOURCE_PLAIN]
            found.append(
                _finding(file, entry.key, entry.line, rules, _SOURCE_PLAIN, entry.text)
            )
    return found


def _problems(
    names: List[str],
    language: Optional[str],
    cats: Optional[Tuple[str, ...]],
    exact: bool,
    check_unknown: bool = True,
) -> Tuple[List[str], str]:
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
    file: str, key: str, line: int, rules: List[str], detail: str, excerpt: str
) -> Finding:
    return Finding(
        file=file,
        line=line,
        type="plural",
        rule=rules[0],
        key=key,
        detail=detail,
        excerpt=excerpt[:_EXCERPT],
        rules=rules,
    )


def _check_named_plural(
    entry: Entry, file: str, language: Optional[str], cats: Optional[Tuple[str, ...]]
) -> List[Finding]:
    names = list(entry.plurals)
    rules, detail = _problems(names, language, cats, exact=True)
    if not rules:
        return []
    return [_finding(file, entry.key, entry.line, rules, detail, ", ".join(names))]


def _check_po(entry: Entry, file: str, nplurals: Optional[int]) -> List[Finding]:
    if file.lower().endswith(".pot"):
        return []
    if nplurals is None or entry.untranslated:
        return []
    forms = len(entry.plurals)
    if forms == nplurals:
        return []
    detail = f"the entry has {forms} msgstr forms; the header's nplurals is {nplurals}"
    excerpt = entry.source or ""
    return [_finding(file, entry.key, entry.line, [PO_COUNT], detail, excerpt)]


def _is_plural_group(
    names: List[str], ordinal: bool, cats: Optional[Tuple[str, ...]]
) -> bool:
    """A group is a plural when it holds `other` and, for a cardinal one, a
    category of the language besides it, unless the language has only `other`."""
    if "other" not in names:
        return False
    if ordinal or cats == ("other",):
        return True
    others = [name for name in names if name != "other"]
    if cats is None:
        return bool(others)
    return any(name in cats for name in others)


def _plural_groups(
    entries: Sequence[Entry], cats: Optional[Tuple[str, ...]]
) -> Set[Group]:
    return {
        group
        for group, members in suffix_groups(entries, need_other=True).items()
        if _is_plural_group([name for name, _ in members], group[1], cats)
    }


def _check_suffix_groups(
    entries: Sequence[Entry],
    file: str,
    language: Optional[str],
    cats: Optional[Tuple[str, ...]],
    source: Optional[Sequence[Entry]],
    source_language: Optional[str],
) -> List[Finding]:
    if source is None:
        decided = _plural_groups(entries, cats)
    else:
        src_cats = languages.categories(source_language) if source_language else cats
        decided = _plural_groups(source, src_cats)
    found: List[Finding] = []
    for group, members in suffix_groups(entries, need_other=False).items():
        if group not in decided:
            continue
        base, ordinal = group
        names = [name for name, _ in members]
        rules, detail = _problems(
            names, language, cats, exact=not ordinal, check_unknown=False
        )
        if not rules:
            continue
        key = f"{base}_ordinal" if ordinal else base
        found.append(
            _finding(file, key, members[0][1].line, rules, detail, ", ".join(names))
        )
    found.sort(key=lambda f: f.line)
    return found


def _check_icu_entry(
    entry: Entry,
    file: str,
    language: Optional[str],
    cats: Optional[Tuple[str, ...]],
    parse: Callable[[str], icu_parser.Message],
    fmt: str,
    refused: bool = False,
) -> List[Finding]:
    # a plural's type is written in the text: with neither word there is none
    if "plural" not in entry.text and "selectordinal" not in entry.text:
        return []
    message = parse(entry.text)
    if message.errors:
        # the syntax check reports what doesn't parse
        if not refused:
            return []
        rules = [SOURCE_PLAIN]
        return [_finding(file, entry.key, entry.line, rules, _SOURCE_PLAIN, entry.text)]
    whole = None
    if fmt in json_parser.FORMATS:
        # Transifex reads a JSON value that starts with a plural as that
        # plural, with space before it or text after it
        if json_parser.reads_plural(entry.text, fmt):
            whole = next(n for n in message.nodes if isinstance(n, icu_parser.Argument))
    elif len(message.nodes) == 1 and isinstance(message.nodes[0], icu_parser.Argument):
        whole = message.nodes[0]
    apart = _not_whole(entry.text, message, fmt) if fmt in json_parser.FORMATS else None
    found: List[Finding] = []
    for arg in icu_parser.arguments(message):
        if arg.type not in ("plural", "selectordinal"):
            continue
        names = [b.selector for b in arg.branches if not b.explicit]
        explicit = any(b.explicit for b in arg.branches)
        exact = arg is whole and arg.type == "plural" and not explicit
        rules, detail = _problems(names, language, cats, exact=exact)
        if apart is not None and arg is apart[0]:
            rules = [NOT_WHOLE] + rules
            # the other rules' detail first, as a long detail is cut at its end,
            # but locale-check.md's status row 2 reads "can't read"
            parts = [detail, apart[1]]
            if _CANT_READ in apart[1]:
                parts.reverse()
            detail = "; ".join(filter(None, parts))
        if refused and arg is whole:
            # first, as the file can't go whatever the plural holds
            rules = [SOURCE_PLAIN] + rules
            detail = "; ".join(filter(None, [_SOURCE_PLAIN, detail]))
        if not rules:
            continue
        excerpt = entry.text[arg.start : arg.end]
        found.append(_finding(file, entry.key, entry.line, rules, detail, excerpt))
    return found


def _not_whole(
    text: str, message: icu_parser.Message, fmt: str
) -> Optional[Tuple[icu_parser.Argument, str]]:
    """A JSON value's first plural, not one in a branch, that Transifex doesn't
    read as the whole value, with the finding's detail: one finding a value."""
    nodes = message.nodes
    at = next(
        (
            i
            for i, node in enumerate(nodes)
            if isinstance(node, icu_parser.Argument) and node.type == "plural"
        ),
        None,
    )
    if at is None:
        return None
    plural = nodes[at]
    assert isinstance(plural, icu_parser.Argument)
    # an escaped newline before a plural is text to Transifex; after it, it isn't
    before = any(
        not isinstance(n, icu_parser.Text) or n.value.strip() for n in nodes[:at]
    )
    after = any(
        not isinstance(n, icu_parser.Text) or not json_parser.blank(n.value)
        for n in nodes[at + 1 :]
    )
    left = json_parser.refused_plural(text, fmt)
    if left is not None:
        if after:
            return plural, _REFUSED_AFTER
        if left in [b.selector for b in plural.branches if not b.explicit]:
            return None  # an unknown category is a finding of its own
        detail = f"{_CANT_READ} '{left[:20]}' in this plural"
        return plural, detail
    # Transifex reads the value as plain text whatever its shape: an `=0`, `=1`
    # or `=2` is in this plural, or in a later one of a value it starts
    if json_parser.plain_plural(text[plural.start : plural.end], fmt) or (
        not before and not json_parser.reads_plural(text, fmt)
    ):
        return None
    if before:
        return plural, _BEFORE
    return (plural, _AFTER) if after else None
