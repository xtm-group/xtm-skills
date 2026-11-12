# vue-i18n

For apps that use vue-i18n. The forms come from the Vue I18n documentation.

Step 3's `--framework` value: `vue-i18n`.

## Already translated

Text in these forms is not a candidate:

- the argument of a call to `$t`, or to the `t` that `useI18n()` gives;
- the `v-t` directive;
- the `<i18n-t>` component, and the `<i18n>` component or custom block.

## Forms the repo uses

Count each form per app with the host's file-search tool, one search per form, and keep the counts with the findings:

- `$t` call: `\$t\(`
- bare `t` call: `(^|[^.$[:alnum:]_])t\(`
- `useI18n` call: `\buseI18n\(`
- `v-t` directive: `\bv-t=`
- `<i18n-t>` component: `<i18n-t[[:space:]/>]`
- `<i18n>` component or block: `<i18n[[:space:]>]`

## Wrapping forms

Calls come from the Vue I18n documentation, Message Format Syntax and Composition API.

- Template text: `{{ $t("key") }}`; an attribute: `:title="$t('key')"`.
- `<script setup>` or `setup()`: `t("key")` with `const { t } = useI18n();` and `import { useI18n } from "vue-i18n";`. In `<script setup>` the binding goes once at the top level after the imports; in `setup()` as the first line of its body.
- Options API: `this.$t("key")` in methods and computed properties.
- Other script code is not wrapped.
- When the file already imports from `vue-i18n`, add the new name to that import line; otherwise add one import line after the script's last import.

## Messages and entries

Messages live in the component's `<i18n>` block when it has one, else in the source locale file (`role` `source`). In a block, add the entry as the block is laid out: under the source language key unless the block has a `locale` attribute, in JSON or YAML as its `lang` says. In the file, follow it: nested or flat JSON, a new entry in sorted position when its keys are sorted, else last (add the comma to the line before); YAML double-quoted. Escape the text for the format; keep the indentation and final newline.

New source file: `src/locales/<source language>.json`, `locale_files` format `KEYVALUEJSON`, `syntax` `vue`, nested; body `{}` with two-space indentation. When every item's component has an `<i18n>` block, no file is needed: don't ask. The app has to load a new file.

## Placeholders

A named variable is `{name}`, passed as `$t("key", { name: expr })` or `t("key", { name: expr })`. These characters are special in a message: `{`, `}`, `@`, `$` and `|`; write one as literal text with `{'{'}` style interpolation, for example `{'@'}`.

## Keys

Read at most 200 keys of the source file (or of the block) with one search. There is a convention when it has at least 5 keys and at least 80% of them share one style: the separator (`.`, `_`, `-`), the case, and the namespace (the first segment is the file or component name, a folder, or one fixed prefix). Name new keys in that style, in the namespace of the code file.

With no convention, say the no-convention line and use `<file stem>.<leaf>` in camelCase: the code file's stem (`CheckoutForm.vue` gives `checkoutForm`) and a few words of the text (`Pay now` gives `payNow`).

- Reuse a key only when the source file holds the same text under it in the same namespace; with no convention, never reuse.
- A key that exists with another text is never used for this one: add `2`, `3`, … to the leaf.
- Two items in a batch with the same text and namespace share one new key.
- In a nested file a dotted key is one object level per segment; in a flat file it is the dotted string.
- Each new entry holds the string's source text with its placeholders. The check only tests that placeholders are well formed, so the preview shows them for the yes.

## Initialised

One search each: `createI18n(` or `new VueI18n(`, and `.use(i18n)` or `Vue.use(VueI18n)`. Not both: not set up (name what is missing).

## Not wrapped

Script code outside the forms above; a component whose body is a concise arrow (a concise-arrow `setup`); unclear which source file or block holds the messages.

## Preview lines

When the batch adds entries to an `<i18n>` block, say after the keys of the preview: "The `<i18n>` blocks of <files> aren't checked; check that they still parse."
