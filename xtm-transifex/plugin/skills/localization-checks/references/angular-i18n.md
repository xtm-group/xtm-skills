# Angular i18n

For apps that use Angular's built-in i18n (`@angular/localize`). The forms come from the Angular internationalization guide.

Step 3's `--framework` value: `angular-i18n`.

## Already translated

Text in these forms is not a candidate:

- the text of an element with the `i18n` attribute;
- the value of an attribute named by an `i18n-<attribute>` attribute on the same element (`i18n-title` marks `title`);
- a `$localize` tagged template.

## Forms the repo uses

Count each form per app with the host's file-search tool, one search per form, and keep the counts with the findings:

- `i18n` attribute: `\si18n(=|[[:space:]/>])`
- `i18n-<attribute>` attribute: `\si18n-[a-zA-Z-]+`
- `$localize` template: `\$localize\b`

## Wrapping forms

Forms come from the Angular documentation, Internationalization, "Prepare component for translation" and "Manage marked text with custom IDs".

- Template text: `i18n="@@key"` on an element whose only content is the text; `<ng-container i18n="@@key">text</ng-container>` when the text sits beside other children.
- An attribute: add `i18n-<attribute>="@@key"` on the element and keep the literal (`title="Close" i18n-title="@@key"`).
- Code: `` $localize`:@@key:text` ``, with a variable as `` $localize`:@@key:Hello ${expr}:name:` ``. It needs no import or binding.
- An inline template (a component's `template:` string) takes the template forms above, the same as a template file.

## Messages and entries

Messages live in the source locale file (`role` `source`), written directly in this change. Add the entry the file's way:

- XLIFF 1.2: `<trans-unit id="key" datatype="html"><source>text</source></trans-unit>`, before `</body>`, laid out like the other units.
- XLIFF 2.0: `<unit id="key"><segment><source>text</source></segment></unit>`.
- Escape the text for XML (`&` as `&amp;`, `<` as `&lt;`). Keep the indentation and final newline.

New source file: `src/locale/messages.xlf`, `locale_files` format `XLIFF` (version 1.2) and `syntax` `icu`, with `<?xml version="1.0" encoding="UTF-8" ?>`, an `<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">` root, `<file source-language="<source language>" datatype="plaintext" original="ng2.template">` and an empty `<body>`.

## Placeholders

Angular documentation, "Work with translation files" (placeholders) and "Prepare component for translation" (`$localize`). An interpolation `{{ expr }}` in template text becomes `<x id="INTERPOLATION" equiv-text="{{ expr }}"/>` in XLIFF 1.2 (`INTERPOLATION_1`, `INTERPOLATION_2`, … in order) and `<ph id="0" equiv="INTERPOLATION" disp="{{ expr }}"/>` in 2.0. In `$localize` a variable is `${expr}:name:`; the unit holds a placeholder with the id `name`. Start `$localize` text that begins with `:` with `\:`.

## Keys

Keys are custom ids written `@@<key>`, also where the file's existing units carry generated ids. Read at most 200 ids of the source file with one search. There is a convention when it has at least 5 custom ids and at least 80% of them share one style: the separator (`.`, `_`, `-`), the case, and the namespace (the first segment is the file or component name, a folder, or one fixed prefix). Name new ids in that style, in the namespace of the code file.

With no convention, say the no-convention line and use `<file stem>.<leaf>` in camelCase: the template or code file's stem (`checkout-form.component.html` gives `checkoutForm`) and a few words of the text (`Pay now` gives `payNow`).

- Reuse an id only when the source file holds the same text under it in the same namespace; with no convention, never reuse.
- An id that exists with another text is never used for this one: add `2`, `3`, … to the leaf.
- Two items in a batch with the same text and namespace share one new id.
- Each new unit holds the string's source text with its placeholders. The check only tests that placeholders are well formed, so the preview shows them for the yes.

## Initialised

One search: `@angular/localize/init` imported in the app's code, or listed in `polyfills` in `angular.json`. Neither: not set up (name that).

## Not wrapped

Template text whose interpolations can't be mapped to placeholders; an app whose extracted source isn't XLIFF (the `extract-i18n` `format` in `angular.json` is `json`, `arb` or `xmb`, or the source is a `messages.json`, `.arb` or `.xmb` file): its items stay "Not wrapped" with that reason, the source-file question isn't asked and no `messages.xlf` is created beside it; unclear which source file holds the messages.

## Preview lines

Say, after the keys of the preview:

- "New messages get custom ids (`@@<key>`), also where the file's existing markers use generated ids."
- "I added the entries to <source file> directly. To regenerate it from the code later, run `ng extract-i18n`; I haven't run it."

Never run the command.
