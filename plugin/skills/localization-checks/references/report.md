# Content check report

Fixed layout and wording: say each quoted line word for word, without the quotation marks. Fill each `<…>` from the check's result; leave out a line with nothing to show.

## Report

```
## Content check
### Locale files
<n> files checked, <e> errors in <f> files (<type> <count>, …). Not compared: <c>. Not checked: <k>.
```

- **Per file:** `<file>: <type> <count>, …`. A file whose `fixable` is false adds "(not fixed automatically)".
- **Findings,** at most 20, in the result's order: `<file>:<line> · <type> · <key> · "<excerpt>"`. Then "<m> more; ask to see them." when there are more.
- **Parse failure,** listed first: "<file> doesn't parse: <message> (line <l>). It can't be pushed until it parses."
- **YAML the check cannot read** (rule `yaml-unsupported`), as a parse failure: "<file> doesn't parse: it uses <construct> (line <l>), which the check cannot read. It can't be pushed until that changes."
- **GitApp parse failure** (setup type GitApp): "If <file> is merged to the default branch as it is, GitApp's sync of it will fail."
- **Not compared:** "<file> (<key, or 'whole file'>): not compared, <no source file | key not in the source file | language unknown>." (`no-source-file`, `no-source-key`, `language-unknown`).
- **Not checked, format:** "<file>: not checked, <format> is outside the checked formats (JSON, Structured JSON, YAML, PO, Android XML, XLIFF)."
- **Not checked, path:** `unsafe-path` "<file>: not checked, it is a link or outside the repo."; `secret` "<file>: not checked, it may hold secrets, so it is never read."; `too-large` "<file>: not checked, it is over 2 MB."
- The "Not compared" and "Not checked" lists show at most 5 items each, then "<m> more; ask to see them."
- **Not checked, too large** (`too_large`, the ones not named): "<k> more files not checked: each is over 2 MB."
- **Source language unclear** (flag `source-language-unclear`): "The source language is not clear, so no translation was compared with its source."
- **No findings:** "No errors found in the locale files."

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
- "Not fixed: <file>:<line> <key>: <reason>." Reasons: `not-utf8` "the file is not UTF-8, so it is not fixed automatically"; `duplicate-key` "the key appears twice; choose which one stays"; `extra-category` "removing a plural form deletes text"; `check:<rule>` "the proposed fix failed the check (<rule>)".

Then: "Apply these <N> changes? yes / no"

## After the answer

- **Declined:** "No file was changed; the <n> findings stay in the report."
- **Applied:** "Applied <n> changes. Verified: only the approved lines changed. Re-check: <remaining> findings left."
- **Not re-checked** (each path in the re-check's `not_listed`): "<file>: not re-checked, the check doesn't list it as a locale file."
- **Verification failed:** "Not applied: <file> line <n> differs from the preview." (with no line, "Not applied: <file> differs from the preview."; with no file, "Not applied: the files changed since the preview."), then "I undid the edit." When the undo is incomplete: "Not applied, and the undo left <files> different from before: restore them from version control."

## Next step lines

The first that applies, in this order. Each is an offer; none runs here.

1. **No setup type:** "Choose a setup type first; I can show the localization plan with the options."
2. **No project link, a setup type chosen** (the check read no config, so the type is the developer's choice): "Next step: set up the Transifex project for this repo. Say when you want to start."
3. **File-based with a project link** (a `.tx/config`), each on its own line and each needing its own yes:
   - source files changed, or nothing needed fixing: "Next, I can push the source strings (source push)."
   - translation files changed: "Next, I can push the fixed translations (translation push)."
   - A file that still fails to parse is never in either push.
4. **GitApp:** "GitApp reads your default branch: commit the fixes and merge them, and GitApp syncs them."
5. **Native:** "Next, I can push the strings with the Native CLI."
