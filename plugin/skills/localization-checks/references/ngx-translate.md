# ngx-translate

For Angular apps that use ngx-translate (`@ngx-translate/core`). The forms come from the ngx-translate documentation (README: Usage, the `translate` pipe and directive, `TranslateService`).

Step 3's `--framework` value: `ngx-translate`.

## Already translated

Text in these forms is not a candidate:

- the key before a `translate` pipe (`{{ 'key' | translate }}`, `[title]="'key' | translate"`);
- the content or the value of the `translate` directive (`<span translate>key</span>`, `[translate]="'key'"`);
- the argument of a `TranslateService` call: `instant`, `get` or `stream`;
- the argument of `marker()` or `_()` imported from an ngx-translate extract marker package.

## Forms the repo uses

Count each form per app with the host's file-search tool, one search per form, and keep the counts with the findings:

- `translate` pipe: `\|[[:space:]]*translate\b`
- `[translate]` binding: `\[translate\]=`
- bare `translate` directive: `<[a-zA-Z][^>]*[[:space:]]translate([[:space:]>=]|$)`
- `instant` call: `\.instant\(`
- marker: `\b(marker|_)\([[:space:]]*['"]`

## Wrapping forms

Forms come from the ngx-translate documentation, Usage.

- Template text: `{{ 'key' | translate }}`; an attribute: `[title]="'key' | translate"` in place of `title="…"`. An `aria-` attribute is bound with `attr.`, since Angular has no property of that name: `[attr.aria-label]="'key' | translate"`.
- An inline template (a component's `template:` string) takes the template forms, the same as a template file; in a single-quoted `template:` string write an interpolation's key with double quotes (`{{ "key" | translate }}`) and escape the quotes of an attribute's key (`[title]="\'key\' | translate"`), else the string ends early.
- Pipe import: a standalone component (`standalone: true`, or no `standalone: false` on Angular 19 or later) needs the pipe in its `imports`. Add `TranslatePipe` when the repo's other components import it, else `TranslateModule`; with neither, `TranslatePipe` on ngx-translate 16 or later, `TranslateModule` before it (the version in `package.json`). When the file already imports from `@ngx-translate/core`, add the name to that import line; otherwise add one import line after the file's last import. When the `imports` array already holds `TranslatePipe` or `TranslateModule`, add nothing; with no `imports` array, add `imports: [<name>]` to the decorator.
- Code: `this.<field>.instant('key')`, only in a class that already holds a `TranslateService` (a constructor parameter declared `private`, `protected`, `public` or `readonly`, or a field set with `inject(TranslateService)`); `<field>` is that member's name. Other code is not wrapped.

## Messages and entries

Messages live in the source locale file (`role` `source`). Follow it: nested or flat JSON, a new entry in sorted position when its keys are sorted, else last (add the comma to the line before). Escape the text for JSON (`"`, `\` and newlines), and keep the indentation and final newline.

New source file: `public/i18n/<source language>.json` when `public/` exists, else `src/assets/i18n/<source language>.json`; `locale_files` format `KEYVALUEJSON`, `syntax` `generic` (`icu` when the app provides `TranslateMessageFormatCompiler`), nested; body `{}` with two-space indentation. The app has to load it: when its `TranslateHttpLoader` prefix names another folder, use that folder.

## Placeholders

With the default parser a variable is `{{name}}` in the message, passed as `{{ 'key' | translate: { name: expr } }}` or `instant('key', { name: expr })`.

When the app provides `TranslateMessageFormatCompiler` (one search: `TranslateMessageFormatCompiler`), messages are ICU (the MessageFormat compiler's README): a variable is `{name}`, a count is `{count, plural, one {# item} other {# items}}`, and `{`, `}` and `#` inside a plural are special; write an apostrophe as two `''`, since a single `'` can quote text. The check reads these messages as `generic` unless the request says `icu`: pass `syntax` `icu` for the source file in the check request, new or existing.

## Keys

Read at most 200 keys of the source file with one search. There is a convention when it has at least 5 keys and at least 80% of them share one style: the separator (`.`, `_`, `-`), the case, and the namespace (the first segment is the file or component name, a folder, or one fixed prefix). Name new keys in that style, in the namespace of the code file.

With no convention, say the no-convention line and use `<file stem>.<leaf>` in camelCase: the code file's stem without `.component` (`checkout-form.component.html` gives `checkoutForm`) and a few words of the text (`Pay now` gives `payNow`).

- Reuse a key only when the source file holds the same text under it in the same namespace; with no convention, never reuse.
- A key that exists with another text is never used for this one: add `2`, `3`, … to the leaf.
- Two items in a batch with the same text and namespace share one new key.
- In a nested file a dotted key is one object level per segment; in a flat file it is the dotted string.
- Each new entry holds the string's source text with its placeholders. The check only tests that placeholders are well formed, so the preview shows them for the yes.

## Initialised

One search: `provideTranslateService(` or `TranslateModule.forRoot(`. Neither in the app: not set up (name that).

## Not wrapped

Code in a class that holds no `TranslateService`, and code outside a class; a template of a component declared in an NgModule (`standalone: false`, or before Angular 19 with no `standalone: true`) when its module's `imports` hold neither `TranslateModule` nor a shared module of the app that exports it; a string that is passed to `innerHTML` or built into HTML in code; unclear which source file holds the messages.

## Preview lines

When the batch wraps code, say after the keys of the preview: "`instant` reads the translation when the line runs: text already shown doesn't change when the language changes, and before the translations load it returns the key."
