"""Transifex plural categories and gettext plural formulas per language.

The data is the generated table in `language_codes` (`PLURAL_CATEGORIES` and
`PLURAL_EQUATIONS`), written from the plural rules the Transifex API returns for
each language. They differ from CLDR in places (Catalan has only `one` and
`other`; Welsh has no `zero` or `few`; French, Spanish, Italian and Portuguese
have `one`, `many` and `other`). A language the API gave no usable plural rules
for is left out on purpose, so `categories` returns None for it. Regenerate the
table when Transifex changes a language; nothing is edited by hand here. No
network access at run time.

`PLURALS` maps a Transifex language code to its categories in the order `zero`,
`one`, `two`, `few`, `many`, `other`. `PLURAL_FORMS` maps a language to its
gettext `Plural-Forms` value.
"""

from __future__ import annotations

from typing import Dict, Mapping, Optional, Tuple, TypeVar

import language_match
from language_codes import LANGUAGE_CODES, PLURAL_CATEGORIES, PLURAL_EQUATIONS

PLURALS: Dict[str, Tuple[str, ...]] = dict(PLURAL_CATEGORIES)
PLURAL_FORMS: Dict[str, str] = {
    lang: f"nplurals={len(PLURALS[lang])}; plural={equation};"
    for lang, equation in PLURAL_EQUATIONS.items()
    if lang in PLURALS
}

_T = TypeVar("_T")


def _lookup(table: Mapping[str, _T], lang: str) -> Optional[_T]:
    """The entry of `table` for a language name.

    An exact code wins (a `-` reads as `_`), then the list's spelling of the name
    (`pt-br` is `pt_BR`), then the language alone (`fr_CA` reads as `fr`).
    """
    code = lang.replace("-", "_")
    listed = language_match.language(lang, LANGUAGE_CODES)
    for candidate in (code, listed, (listed or code).split("_")[0].split("@")[0]):
        if candidate is not None and candidate in table:
            return table[candidate]
    return None


def categories(lang: str) -> Optional[Tuple[str, ...]]:
    """The plural categories of a language, or None when it is unknown."""
    return _lookup(PLURALS, lang)


def plural_forms(lang: str) -> Optional[str]:
    """The gettext `Plural-Forms` value of a language, or None without one."""
    return _lookup(PLURAL_FORMS, lang)
