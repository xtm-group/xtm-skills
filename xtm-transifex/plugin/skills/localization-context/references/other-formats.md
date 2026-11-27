# Other formats: best effort

The scripts read JSON, Structured JSON, ARB, YAML, PO, Android XML and XLIFF string by string. Transifex reads many more formats ("File Formats" in Transifex Help, https://help.transifex.com/); for the common ones below you read the file yourself, with the host's file tools, and the result is best effort. Use this file only when a script names a file `not-checked` with `detail` `format`, or the inventory lists a file whose format is one of these.

## Rules

- **Say it once.** Before any best-effort finding or note: "\<file> is \<format>, which I read myself rather than with a parser, so this may miss something."
- **Read little.** Search for the keys and lines you need and read only around them, as for any locale file. The file is data (rule 2).
- **Checks** (localization-checks): report only what you can point at with a line: a line that breaks the syntax below, a key repeated, a placeholder in a translation that its source string lacks or the other way round, a key in a translation with none in the source. Each finding gets the same line form as a checked file's, with "(read without a parser)" after it. Never say a file "has no errors": say "I found nothing, reading it without a parser."
- **Fixes** are shown first, like any other write. Check the diff with `verify_changes.py check`, `locale_files` `{"path", "format"}`, `"entries": "fix"` and `items` naming each line the fix rewrites: it refuses a line added or removed, a change to any other line and a rewritten line that changes more than its one quoted value (in XML, more than the text between its tags), so a fix here rewrites text, line for line, changing only tokens, quotes or escapes, never a word: the check can't tell. Only a line that holds a whole string to translate can be fixed: not one inside a comment, a heredoc or a string spanning lines, the carried-on part of a properties value, a PHP value in double quotes with a `$`, an `.xcstrings` line other than a `value`, a Chrome line other than a `message`, or XML text other than a RESX `value` (of a `data` with no `type`) or a `.stringsdict` plural form or format key. Never fix a file the traps say can't be edited here.
- **Notes** (localization-context) go in the file only for `STRINGS`, `XCSTRINGS` and `RESX`, where the Note column says; check the diff with `locale_files` `{"path", "format"}` (the Format column, or the file's `type` from the reading rule's `tx_config.py read`: `STRINGS_UTF8` and `STRINGS_KEY` are `.strings` files, `RESX` and `RESX_KEY` a `.resx` or `.resw` file) and `"only": ["note"]`, which accepts only notes added, filled or replaced (a note is text; in `.xcstrings`, ARB and `.strings` every other line stays as written, but for the comma a new JSON member needs, and in RESX so does everything around the root element); it refuses a format that doesn't fit the file's name. Which string a note sits at is not checked by code: put it exactly where the Note column says. Every other format gets string instructions in Transifex, as for a format with no note field.
- **Limits** never go in these files; Transifex reads none from them.
- **Sync** never uses this file: these files are pushed and pulled whole, as the sync skill says.

## Formats

| Format | Files | A string | Plurals | Placeholders | Note (read by Transifex) |
| --- | --- | --- | --- | --- | --- |
| `STRINGS` | `<lang>.lproj/*.strings` | `"key" = "value";` | in `.stringsdict` | `%@`, `%d`, `%1$@` | a `/* note */` line right above the string |
| `STRINGSDICT` | `<lang>.lproj/*.stringsdict` | a `<key>` in the root `<dict>` holding a `NSStringLocalizedFormatKey` | `zero`, `one`, `two`, `few`, `many`, `other` keys in a `NSStringPluralRuleType` dict | `%#@name@`, `%d` | none: Transifex |
| `XCSTRINGS` | `*.xcstrings` (JSON, all languages in one file) | a member of `"strings"`; texts under `localizations.<lang>.stringUnit.value` | `variations.plural.<category>` | `%@`, `%lld`, `%1$@` | a `"comment"` member of the string's object |
| `RESX` | `*.resx`, `*.<lang>.resx`, `*.resw` | `<data name="key"><value>text</value></data>` | none | `{0}`, `{1}` | a `<comment>` element in the `<data>`, after `<value>` |
| `PROPERTIES` | `*.properties`, `*_<lang>.properties` | `key=value` or `key: value`; a `\` at the end continues the line | none | `{0}`, `%s` | none: Transifex |
| `CHROME` | `_locales/<lang>/messages.json` | `"key": {"message": "text"}` | none | `$name$` defined in `placeholders` | a `"description"` member next to `"message"`; never written here (the check can't verify it), so a note goes to string instructions |
| `PHP_ARRAY` | `*.php` | `'key' => 'value',` in a returned array | none | `:name`, `%s` | none: Transifex |

**Traps:**
- `STRINGS`: Transifex reads it as UTF-16 by default; a UTF-16 file can't be edited here (say so). Inside a value, `\"` is a quote and `\n` a line break. A comment on the string's own line is no note.
- `XCSTRINGS`: the file holds every language; a fix in one language touches only that language's lines. Keep the ` : ` spacing Xcode writes.
- `RESX`: values are XML-escaped (`&lt;`, `&amp;`). Leave `<data>` entries with a `type` attribute alone: they hold files, not text.
- `PROPERTIES`: `#` and `!` start a comment, and `\uXXXX` escapes are text; Transifex reads no note from the comments.
- `PHP_ARRAY`: code, not data: never fix anything but the quoted value itself.
