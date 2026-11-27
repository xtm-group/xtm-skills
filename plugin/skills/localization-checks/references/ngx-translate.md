# ngx-translate

For Angular apps that use ngx-translate (`@ngx-translate/core`). The forms come from the ngx-translate documentation (README: Usage, the `translate` pipe and directive, `TranslateService`).

Step 3's `--framework` value: `ngx-translate`.

## Already translated

Text in these forms is not a candidate:

- the key before a `translate` pipe (`{{ 'key' | translate }}`, `[title]="'key' | translate"`);
- the content or the value of the `translate` directive, also written `ngx-translate`, or `ngxTranslate` from 18.1 (`<span translate>key</span>`, `<span ngxTranslate>key</span>`, `[translate]="'key'"`);
- the argument of a `TranslateService` call: `instant`, `get` or `stream`;
- the argument of `marker()` or `_()` imported from an ngx-translate extract marker package.

## Forms the repo uses

Count each form per app with the host's file-search tool, one search per form, and keep the counts with the findings:

- `translate` pipe: `\|[[:space:]]*translate\b`
- `[translate]` binding: `\[translate\]=`
- bare `translate` directive: `<[a-zA-Z][^>]*[[:space:]](translate|ngx-translate|ngxTranslate)([[:space:]>=]|$)`
- `instant` call: `\.instant\(`
- marker: `\b(marker|_)\([[:space:]]*['"]`

## Wrapping forms

Forms come from the ngx-translate documentation, Usage.

- Template text: `{{ 'key' | translate }}`; an attribute: `[title]="'key' | translate"` in place of `title="…"`. On a plain HTML element without a property of that name, bind it with `attr.`, else the build fails with NG8002: an `aria-` attribute, `label` outside `option`, `optgroup` and `track`, `placeholder` outside `input` and `textarea`, and `alt` outside `img`, `area` and `input` (`[attr.aria-label]="'key' | translate"`).
- An inline template (a component's `template:` string) takes the template forms, the same as a template file; in a single-quoted `template:` string write an interpolation's key with double quotes (`{{ "key" | translate }}`) and escape the quotes of an attribute's key (`[title]="\'key\' | translate"`), and in a double-quoted one escape the binding's own quotes (`[title]=\"'key' | translate\"`), else the string ends early. A backtick `template:` takes the forms unchanged.
- Pipe import: a standalone component (`standalone: true`, or no `standalone: false` on Angular 19 or later) needs the pipe in its `imports`. Add `TranslatePipe` when a search for `TranslatePipe` finds it in another component, else `TranslateModule` when a search for `TranslateModule` does; with neither, `TranslatePipe` on ngx-translate 16 or later, `TranslateModule` before it (the version in `package.json`). When the file already imports from `@ngx-translate/core`, add the name to that import line; otherwise add one import line after the file's last import. When the `imports` array already holds `TranslatePipe` or `TranslateModule`, add nothing; with no `imports` array, add `imports: [<name>]` to the decorator.
- Code: `this.<field>.instant('key')`, only in a class that already holds a `TranslateService` (a constructor parameter declared `private`, `protected`, `public` or `readonly`, or a field set with `inject(TranslateService)`); `<field>` is that member's name. Only where `this` is that instance (a method, or an arrow function in one), so not in a `static` member, a `function () {}` callback or an object-literal method; and not anywhere inside a field initializer, the constructor or a hook that runs at startup (`ngOnInit`, `ngOnChanges`, `ngAfterViewInit`, `ngAfterContentInit`), callbacks it registers included: at startup they may run before the translations load, so `instant` returns the key and the text never updates. Other code is not wrapped.

## Messages and entries

Messages live in the source locale file (`role` `source`). Follow it: nested or flat JSON, a new entry in sorted position when its keys are sorted, else last (add the comma to the line before). Escape the text for JSON (`"`, `\` and newlines), and keep the indentation and final newline.

New source file: `<source language>.json` in the folder the loader reads: its prefix, or `/assets/i18n/` when it names none (`new TranslateHttpLoader(http)`, `provideTranslateHttpLoader()`), inside the folder that `angular.json`'s `assets` serve at that path (`public/` serves `/`, `src/assets/` serves `/assets/`). `locale_files` format `KEYVALUEJSON`, `syntax` `generic` (`icu` when the app provides `TranslateMessageFormatCompiler`), nested; body `{}` with two-space indentation. When the app loads several folders (`MultiTranslateHttpLoader`, `provideTranslateMultiHttpLoader`, a `resources:` list, or a loader of its own in a lazy module's `forChild(` or `provideChildTranslateService(`), or when the loader is not an HTTP loader (its own `TranslateLoader` class, or `setTranslation(`) and the app has no source file, it is unclear which source file holds the messages: the items are "Not wrapped" with that reason, and the source-file question isn't asked.

## Placeholders

With the default parser a variable is `{{name}}` in the message, passed as `{{ 'key' | translate: { name: expr } }}` or `instant('key', { name: expr })`. With the default parser, write the proposed message's `{name}` as `{{name}}`: the check accepts both, but the default parser shows `{name}` as text.

When the app provides `TranslateMessageFormatCompiler` (one search: `TranslateMessageFormatCompiler`), messages are ICU (the MessageFormat compiler's README): a variable is `{name}`, a count is `{count, plural, one {# item} other {# items}}`, and `{`, `}` and `#` inside a plural are special; write an apostrophe as two `''`, since a single `'` can quote text. In W2's `locale_files`, pass `syntax` `icu` for an existing source file too, in place of its `per_file` value: that is `generic` until the file holds a plural, and the check refuses a plural as `generic`.

## Keys

Read at most 200 keys of the source file with one search. There is a convention when it has at least 5 keys and at least 80% of them share one style: the separator (`.`, `_`, `-`), the case, and the namespace (the first segment is the file or component name, a folder, or one fixed prefix). Name new keys in that style, in the namespace of the code file.

With no convention, say the no-convention line and use `<file stem>.<leaf>` in camelCase: the code file's name up to its first dot (`checkout-form.component.html` gives `checkoutForm`, `export.service.ts` gives `export`) and a few words of the text (`Pay now` gives `payNow`).

- Reuse a key only when the source file holds the same text under it in the same namespace; with no convention, never reuse.
- A key that exists with another text is never used for this one: add `2`, `3`, … to the leaf.
- Two items in a batch with the same text and namespace share one new key.
- In a nested file a dotted key is one object level per segment; in a flat file it is the dotted string. When a segment is already a string in a nested file (`"settings": "Settings"` blocks `settings.title`), add `2`, `3`, … to that segment (`settings2.title`).
- Each new entry holds the string's source text with its placeholders. The check only tests that placeholders are well formed, so the preview shows them for the yes.

## Initialised

Two searches, leaving out test files: `provideTranslateService(` or `TranslateModule.forRoot(`, and a loader or bundled messages: `TranslateLoader|HttpLoader|setTranslation\(`. Run them in the app; with no call or no loader there, once more in the repo, leaving out the other apps' folders, and name the file found (a shared library). No call: not set up (name that). A call but no loader: not set up (no loader, so every key shows as itself).

## Not wrapped

Code in a class that holds no `TranslateService`, and code outside a class; a template of a component declared in an NgModule (`standalone: false`, or before Angular 19 with no `standalone: true`) when that module's `imports` hold none of `TranslateModule`, `TranslatePipe` or a shared module of the app that exports one of them (find the module whose `declarations` lists the class with one search for the class name in the app's `*.module.ts` files; not found counts as none); a string that is passed to `innerHTML` or built into HTML in code; a sentence with an element inside it ("text around an element"): the pipe returns plain text and a translation is never bound with `[innerHTML]`, so the whole sentence is wrapped by hand; text in the app's host page (`src/index.html`, or the `index` file `angular.json` names), which Angular never compiles, so a pipe there shows as typed; unclear which source file holds the messages.

## Preview lines

When the batch adds an `instant` call, say after the keys of the preview: "`instant` reads the translation when the line runs: text already shown doesn't change when the language changes, and before the translations load it returns the key."
