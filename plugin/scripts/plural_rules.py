"""Transifex plural categories and gettext plural formulas per language.

The table between the markers is written by `tools/plural_table.py` from saved
pages of Transifex's languages list. It holds 81 languages, checked by hand
against Transifex's rules, which differ from CLDR in places (Catalan has only
`one` and `other`; French, Spanish, Italian and Portuguese have `one`, `many`
and `other`). `PLURALS` maps a language code to its categories in the order
`zero` to `other`, `PLURAL_FORMS` to its `Plural-Forms` value; a language the
table lacks gives None. No network access.
"""

from __future__ import annotations

from typing import Dict, Optional, Tuple, TypeVar

T = TypeVar("T")

# BEGIN plural table
# Written by tools/plural_table.py on 2026-10-22.
# fmt: off
_TABLE: Dict[str, Tuple[Tuple[str, ...], str]] = {
    'af': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'ar': (('zero', 'one', 'two', 'few', 'many', 'other'), 'nplurals=6; plural=n==0 ? 0 : n==1 ? 1 : n==2 ? 2 : n%100>=3 && n%100<=10 ? 3 : n%100>=11 && n%100<=99 ? 4 : 5;'),
    'az': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'be': (('one', 'few', 'many', 'other'), 'nplurals=4; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<12 || n%100>14) ? 1 : n%10==0 || (n%10>=5 && n%10<=9) || (n%100>=11 && n%100<=14)? 2 : 3);'),
    'bg': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'bn': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'bs': (('one', 'few', 'other'), 'nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);'),
    'ca': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'cs': (('one', 'few', 'many', 'other'), 'nplurals=4; plural=(n == 1 && n % 1 == 0) ? 0 : (n >= 2 && n <= 4 && n % 1 == 0) ? 1: (n % 1 != 0 ) ? 2 : 3;'),
    'cy': (('one', 'two', 'many', 'other'), 'nplurals=4; plural=(n==1) ? 0 : (n==2) ? 1 : (n != 8 && n != 11) ? 2 : 3;'),
    'da': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'de': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'el': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'en': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'es': (('one', 'many', 'other'), 'nplurals=3; plural=n == 1 ? 0 : n != 0 && n % 1000000 == 0 ? 1 : 2;'),
    'et': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'eu': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'fa': (('one', 'other'), 'nplurals=2; plural=(n > 1);'),
    'fi': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'fo': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'fr': (('one', 'many', 'other'), 'nplurals=3; plural=(n == 0 || n == 1) ? 0 : n != 0 && n % 1000000 == 0 ? 1 : 2;'),
    'ga': (('one', 'two', 'few', 'many', 'other'), 'nplurals=5; plural=(n==1 ? 0 : n==2 ? 1 : n<7 ? 2 : n<11 ? 3 : 4);'),
    'gl': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'gu': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'he': (('one', 'two', 'other'), 'nplurals=3; plural=(n == 1 && n % 1 == 0) ? 0 : (n == 2 && n % 1 == 0) ? 1: 2;'),
    'hi': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'hr': (('one', 'few', 'other'), 'nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);'),
    'hu': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'id': (('other',), 'nplurals=1; plural=0;'),
    'is': (('one', 'other'), 'nplurals=2; plural=(n % 10 != 1 || n % 100 == 11);'),
    'it': (('one', 'many', 'other'), 'nplurals=3; plural=n == 1 ? 0 : n != 0 && n % 1000000 == 0 ? 1 : 2;'),
    'ja': (('other',), 'nplurals=1; plural=0;'),
    'jv': (('other',), 'nplurals=1; plural=0;'),
    'ka': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'kk': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'km': (('other',), 'nplurals=1; plural=0;'),
    'kn': (('one', 'other'), 'nplurals=2; plural=(n > 1);'),
    'ko': (('other',), 'nplurals=1; plural=0;'),
    'ku': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'ky': (('other',), 'nplurals=1; plural=0;'),
    'lo': (('other',), 'nplurals=1; plural=0;'),
    'lt': (('one', 'few', 'many', 'other'), 'nplurals=4; plural=(n % 10 == 1 && (n % 100 > 19 || n % 100 < 11) ? 0 : (n % 10 >= 2 && n % 10 <=9) && (n % 100 > 19 || n % 100 < 11) ? 1 : n % 1 != 0 ? 2: 3);'),
    'lv': (('zero', 'one', 'other'), 'nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n != 0 ? 1 : 2);'),
    'mk': (('one', 'other'), 'nplurals=2; plural=(n % 10 == 1 && n % 100 != 11) ? 0 : 1;'),
    'ml': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'mn': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'mr': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'ms': (('other',), 'nplurals=1; plural=0;'),
    'my': (('other',), 'nplurals=1; plural=0;'),
    'nb': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'ne': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'nl': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'nn': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'no': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'pl': (('one', 'few', 'many', 'other'), 'nplurals=4; plural=(n==1 ? 0 : (n%10>=2 && n%10<=4) && (n%100<12 || n%100>14) ? 1 : n!=1 && (n%10>=0 && n%10<=1) || (n%10>=5 && n%10<=9) || (n%100>=12 && n%100<=14) ? 2 : 3);'),
    'ps': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'pt': (('one', 'many', 'other'), 'nplurals=3; plural=(n == 0 || n == 1) ? 0 : n != 0 && n % 1000000 == 0 ? 1 : 2;'),
    'pt_BR': (('one', 'many', 'other'), 'nplurals=3; plural=(n == 0 || n == 1) ? 0 : n != 0 && n % 1000000 == 0 ? 1 : 2;'),
    'pt_PT': (('one', 'many', 'other'), 'nplurals=3; plural=(n == 0 || n == 1) ? 0 : n != 0 && n % 1000000 == 0 ? 1 : 2;'),
    'ro': (('one', 'few', 'other'), 'nplurals=3; plural=(n==1?0:(((n%100>19)||((n%100==0)&&(n!=0)))?2:1));'),
    'ru': (('one', 'few', 'many', 'other'), 'nplurals=4; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<12 || n%100>14) ? 1 : n%10==0 || (n%10>=5 && n%10<=9) || (n%100>=11 && n%100<=14)? 2 : 3);'),
    'sk': (('one', 'few', 'many', 'other'), 'nplurals=4; plural=(n % 1 == 0 && n == 1 ? 0 : n % 1 == 0 && n >= 2 && n <= 4 ? 1 : n % 1 != 0 ? 2: 3);'),
    'sl': (('one', 'two', 'few', 'other'), 'nplurals=4; plural=(n%100==1 ? 0 : n%100==2 ? 1 : n%100==3 || n%100==4 ? 2 : 3);'),
    'sq': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'sr': (('one', 'few', 'other'), 'nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);'),
    'sv': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'sw': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'ta': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'te': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'tg': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'th': (('other',), 'nplurals=1; plural=0;'),
    'tk': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'tr': (('one', 'other'), 'nplurals=2; plural=(n > 1);'),
    'ug': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'uk': (('one', 'few', 'many', 'other'), 'nplurals=4; plural=(n % 1 == 0 && n % 10 == 1 && n % 100 != 11 ? 0 : n % 1 == 0 && n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? 1 : n % 1 == 0 && (n % 10 ==0 || (n % 10 >=5 && n % 10 <=9) || (n % 100 >=11 && n % 100 <=14 )) ? 2: 3);'),
    'ur': (('one', 'other'), 'nplurals=2; plural=(n != 1);'),
    'uz': (('other',), 'nplurals=1; plural=0;'),
    'vi': (('other',), 'nplurals=1; plural=0;'),
    'zh': (('other',), 'nplurals=1; plural=0;'),
    'zh_CN': (('other',), 'nplurals=1; plural=0;'),
    'zh_TW': (('other',), 'nplurals=1; plural=0;'),
}
# fmt: on
# END plural table

PLURALS: Dict[str, Tuple[str, ...]] = {code: row[0] for code, row in _TABLE.items()}
PLURAL_FORMS: Dict[str, str] = {code: row[1] for code, row in _TABLE.items()}


def _normal(code: str) -> str:
    base, at, variant = code.replace("-", "_").partition("@")
    first, *rest = base.split("_")
    parts = [first.lower()] + [p.upper() if len(p) == 2 else p for p in rest]
    return "_".join(parts) + at + variant


def _lookup(table: Dict[str, T], lang: str) -> Optional[T]:
    """An exact match, then the code without `@variant`, then the language. The
    language is read in lower case and a two-letter region in upper case, so `EN`,
    `pt-br` and `PT_BR` find `en` and `pt_BR`.
    """
    code = _normal(lang)
    bare = code.split("@")[0]
    for candidate in (code, bare, bare.split("_")[0]):
        if candidate in table:
            return table[candidate]
    return None


def categories(lang: str) -> Optional[Tuple[str, ...]]:
    """The plural categories of a language (`sr@latin` reads as `sr`, `fr_CA` as `fr`), or None."""
    return _lookup(PLURALS, lang)


def plural_forms(lang: str) -> Optional[str]:
    return _lookup(PLURAL_FORMS, lang)
