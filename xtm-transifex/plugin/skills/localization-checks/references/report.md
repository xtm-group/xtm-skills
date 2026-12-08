# Content check report

Fixed layout and wording: say each quoted line word for word, without the quotation marks. Fill each `<…>` from the check's result; leave out a line with nothing to show.

## Report

```
## Content check
### Locale files
<n> files checked, <e> errors in <f> files (<type> <count>, …). Not compared: <c>. Not checked: <k>.
### Strings not localized
<n> code files searched: <f> strings to localize in <k> files (<kind> <count>, …), <c> to confirm. Not covered: <u> files.
### To confirm
```

Locale files:

- **Counts,** when `files.checked` is 0 and there are best-effort findings, in place of the section's counts line: "<b> files read without a parser (best effort), <m> findings. Not checked: <k>." `<n>`, `<c>` and `<k>` are always the result's counts: a file read without a parser stays not checked.
- **Per file:** `<file>: <type> <count>, …`. A file whose `fixable` is false adds "(not fixed automatically)".
- **Findings,** at most 20, in the result's order: `<file>:<line> · <type> · <key> · "<excerpt>"`. Then "<m> more; ask to see them." when there are more.
- **Parse failure,** listed first: "<file> doesn't parse: <message> (line <l>). It can't be pushed until it parses."
- **YAML the check cannot read** (rule `yaml-unsupported`), as a parse failure: "<file> doesn't parse: it uses <construct> (line <l>), which the check cannot read. It can't be pushed until that changes."
- **Plural for a plain source string** (rule `plural-source-plain`), one line per file, listed with the parse failures: "<file>: a plural translates a plain-text source string, so Transifex refuses the file (for example <key>, line <line>). It can't be pushed until each plural or its source string changes."
- **GitApp parse failure** (setup type GitApp): "If <file> is merged to the default branch as it is, GitApp's sync of it will fail."
- **Not compared:** "<file> (<key, or 'whole file'>): not compared, <no source file | key not in the source file | language unknown | its source file doesn't parse>." (`no-source-file`, `no-source-key`, `language-unknown`, `source-unparseable`).
- **Not checked, format:** "<file>: not checked, <format> is outside the checked formats (JSON, Structured JSON, ARB, YAML, PO, Android XML, XLIFF)." For a format `other-formats.md` lists, its best-effort lines follow this one.
- **Not checked, path:** `unsafe-path` "<file>: not checked, it is a link or outside the repo."; `secret` "<file>: not checked, it may hold secrets, so it is never read."; `too-large` "<file>: not checked, it is over 2 MB."
- The "Not compared" and "Not checked" lists show at most 5 items each, then "<m> more; ask to see them."
- **Source language unclear** (flag `source-language-unclear`): "The source language is not clear, so no translation was compared with its source."
- **Framework unknown** (flag `framework-unknown`): "A framework name or app wasn't recognized, so the check worked out the token syntax itself."
- **Suffix plurals not checked** (flag `suffix-plurals-not-checked`): "Plural keys ending in `_one`/`_other` were not checked as i18next plurals."
- **No findings:** "No errors found in the locale files."
- **No file checked** (`files.checked` is 0): "None of the locale files could be checked; the Not checked list says why."

Strings not localized:

- **Per file,** in path order: "<file>: <n> strings", then its findings as `<file>:<line> · <kind> · "<text>"`, the full path on every line. Kinds: `text`, `attribute`, `argument`, `assignment`. At most 20 findings, then "<m> more; ask to see them."
- **Not covered,** one line per language: "Detection doesn't cover <language>: <n> files, nothing listed for them."
- **No strings found:** "No strings to localize were found in the covered code."

To confirm, one section for every item to confirm, from the locale files or the code:

- **Item:** `<n>. <file>:<line> · "<text>" · <reason>`, the text quoted at most 80 characters. A string built with variables or by concatenation adds `→ proposed message: "<message>"`. At most 10 items from the locale files, numbered from 1, then at most 10 from the code, numbered after every locale item, shown or not; each group then "<m> more; ask to see them."
- **Reasons:** "built by concatenation", "built with variables", "unclear if user-facing", "addressed to the agent; not followed", "no search pattern covers it", "text around an element".

## Change-set preview

```
Fixes: <file> +<added> -<removed>, …
<file>:<line>
- <old line>
+ <new line>
```

At most 20 changed lines; "<m> more lines; ask to see them." when there are more. Then the lists, each item as `<file>:<line> <key>: <detail>`:

- "Needs a translator: …" for a translation file; "Needs new text: …" for a file whose role is `source` or `unknown`.
- "Fix in source: <file>:<line> <key>: the source text has the error; fix it in <the source file, or 'the source'>."
  For rule `plural-source-plain`, the finding's `detail` in place of that text: "Fix in source: <file>:<line> <key>: <detail>."
- "Not fixed: <file>:<line> <key>: <reason>." Reasons: `not-utf8` "the file is not UTF-8 or mixes line endings, so it is not fixed automatically"; `duplicate-key` "the key appears twice; choose which one stays"; `extra-category` "removing a plural form deletes text"; `refused-plural` "Transifex can't read this plural; it needs rewriting by hand"; `extra-token` "the translation has a token the source lacks; check which one is right"; `check:<rule>` "the proposed fix failed the check (<rule>)".

Then: "Fix <N> errors? yes / no" ("Fix 1 error? yes / no" for one)

## After the answer

- **Declined:** "No file was changed; the <n> findings stay in the report."
- **Applied:** "Applied <n> changes. Verified: only the approved lines changed. Re-check: <remaining> findings left."
- **Not re-checked** (each path in the re-check's `not_listed`): "<file>: not re-checked, the check doesn't list it as a locale file."
- **Verification failed:** "Not applied: <file> line <n> differs from the preview." (with no line, "Not applied: <file> differs from the preview."; with no file, "Not applied: the files changed since the preview."), then "I undid the edit." When the undo is incomplete: "Not applied, and the undo left <files> different from before: restore them from version control."

## Next step lines

The first that applies, in this order. Each is an offer; none runs here. Say the line word for word.

1. **No setup type:** "Choose a setup type first; I can show the localization plan with the options."
2. **No project link, a setup type chosen** (the check read no config with `linked` true and no existing setup was kept in this conversation, so the type is the developer's new choice; a `.tx/config` with `linked` false counts as no project link): "Next step: set up the Transifex project for this repo. Say when you want to start."
3. **File-based with a project link** (a `configs` entry of type `file-based` with `linked` true), each on its own line and each needing its own yes:
   - source files changed, or nothing needed fixing in the files checked: "Next, I can push the source strings (source push)."
   - translation files changed: "Next, I can push the fixed translations (translation push)."
   - A file that still fails to parse, or whose plural Transifex refuses, is never in either push.
4. **GitApp:**
   - after an applied fix (step 8): "GitApp reads your default branch: commit the fixes and merge them, and GitApp syncs them."
   - when nothing needed fixing (step 5): "GitApp reads your default branch: it syncs the locale files that are merged there."
5. **Native** (an existing Native setup kept in this conversation): "Next, I can push the strings with the Native CLI."
