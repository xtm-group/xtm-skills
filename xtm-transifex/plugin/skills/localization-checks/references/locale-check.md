# Fixing locale file findings

## Status of a finding

Read each finding's status from this table: the first row that matches wins. Use only the finding's `rule`, `rules`, `detail` and `in_source_text`, and its file's `role` and `fixable` (from `per_file`).

| # | Status | When |
| --- | --- | --- |
| 1 | Fix in source | `in_source_text` is true, or `rule` is `plural-source-plain` (the developer makes the change its `detail` names). The source text of a translation file is never changed. |
| 2 | Not fixed | `rule` is `duplicate-key` (reason `duplicate-key`); `rules` hold `plural-not-whole` and `detail` says Transifex can't read something in this plural (reason `refused-plural`); `rules` hold `plural-category-extra` (in a JSON file, unless every extra branch reads the same as `other`'s), or `plural-category-unknown` with no `plural-other-missing` or `plural-category-missing`, or `po-plural-count` with more forms than `nplurals` (reason `extra-category`). |
| 3 | Needs a translator | New text is needed: `rules` hold `variable-missing` or `placeholder-count` when the translation lacks a token and no extra token in it is a mistyped copy of the missing one; a plural whose `rules` hold `plural-other-missing` or `plural-category-missing`, unless an unknown category name in it is a mistyped copy of the missing one; `po-plural-count` with fewer forms than `nplurals`; `markup-differs` with a tag missing from the translation. For a file whose role is `source` or `unknown` it reads "Needs new text". |
| 4 | Not fixed | The file has `fixable: false` (reason `not-utf8`). |
| 5 | Not fixed | The translation has a token, placeholder or tag its source lacks and lacks none of the source's: `rules` hold `variable-not-in-source`, `placeholder-count` or `markup-differs`, and `detail` shows nothing missing from the translation (reason `extra-token`). |
| 6 | Mechanical | Every other finding. |

A name is a mistyped copy when it is one or two letters away from exactly one missing source token or one missing plural category of the language (`{nmae}` for `{name}`, `othr` for `other`). With two candidates, it is not mechanical: row 3 applies.

## Writing a mechanical fix

Read only the finding's line; for a file that doesn't parse, up to 2 lines on each side. Change only what the finding names, on its line. Never change, add, join or split a word: the check refuses it, unless every way the message can show reads the same words as before (a plural made whole).

- **Mistyped token or category:** rename it to the one it is meant to be: `Hallo {nmae}` → `Hallo {name}`; `othr {# items}` → `other {# items}`. Rename a category, never drop it: dropping a plural form deletes its text (Extra category names the one exception).
- **Malformed token:** close or balance it: `{name` → `{name}`, `{{name}` → `{{name}}`, `%{name` → `%{name}`, `%1$` with no letter → the source's conversion (`%1$s`).
- **Placeholder conversion:** use the source's letter: `%d` where the source has `%s` → `%s`.
- **Markup:** close an unclosed tag, put closing tags in order, quote an attribute value: `<b>bold` → `<b>bold</b>`, `<a href=x>` → `<a href="x">`.
- **File-level syntax:** add or remove the comma, bracket, brace or quote the parser names at that line: `"a": "x",,` → `"a": "x",`; a JSON `"` inside a value → `\"`.
- **Android escapes:** escape an apostrophe or quote as `\'` or `\"`; replace an unknown escape with the character it meant.
- **PO escapes:** `\'` → `'`, `\?` → `?`.
- **Plural not whole** (`plural-not-whole`): make the plural the whole value by copying the text before and after it into each branch, so every branch reads as before: `Translate {n, plural, one {# file} other {# files}}` → `{n, plural, one {Translate # file} other {Translate # files}}`. Fix it in the source and in each translation that has it.
- **Extra category** (`plural-category-extra` in a JSON file): a branch the language doesn't use (`one` in ja, ko or zh) goes when its text is the same as `other`'s, as it would in a plural made whole: Transifex refuses it in a whole plural.

## The check's request

The edit loop's request for these fixes:

```json
{"diff": "<the unified diff>",
 "files": ["<each changed file>"],
 "locale_files": [{"path": "<each changed file>", "format": "<its format in per_file>", "syntax": "<its syntax in per_file>"}],
 "entries": "fix"}
```

With `"entries": "fix"` the check keeps every entry's key and plural categories, refuses a changed word ("needs new text") unless every way the message can show reads as before, and checks that each file parses and its tokens are well formed after the diff. A fix it refuses goes under "Not fixed" with the reason `check:<rule>`.
