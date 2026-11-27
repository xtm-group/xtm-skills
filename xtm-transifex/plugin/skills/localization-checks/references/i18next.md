# i18next

For apps that use i18next or react-i18next. The forms come from the i18next and react-i18next documentation.

Step 3's `--framework` value: `i18next`, or `i18next-icu` when the app's `package.json` lists `i18next-icu`.

## Already translated

Text in these forms is not a candidate:

- the argument of a call to `t`, `i18next.t` or `i18n.t`, including the `t` that `useTranslation()` or `withTranslation()` gives;
- the `<Trans>` and `<Translation>` components, and the `i18nKey` prop.

## Forms the repo uses

Count each form per app with the host's file-search tool, one search per form, and keep the counts with the findings:

- bare `t` call: `(^|[^.$[:alnum:]_])t\(`
- `i18next.t` or `i18n.t` call: `\bi18n(ext)?\.t\(`
- `useTranslation` hook: `\buseTranslation\(`
- `<Trans>` component: `<Trans[[:space:]/>]`
- `<Translation>` component: `<Translation[[:space:]/>]`

## Wrapping forms

Use the form the "Forms the repo uses" counts show most in that file's kind of code. Calls come from the i18next documentation, Essentials, and the react-i18next documentation, useTranslation hook.

- JSX text: `{t("key")}`; an attribute: `title={t("key")}`.
- In a function component, `t` comes from `const { t } = useTranslation();`, with `import { useTranslation } from "react-i18next";`. A file that already uses `withTranslation` uses `props.t`.
- Code outside components: `i18next.t("key")` with `import i18next from "i18next";`, or `i18n.t("key")` from the repo's own init module when the repo imports one.
- When the file already imports from the module, add the new name to that import line; otherwise add one import line after the file's last import. The `useTranslation()` binding goes once, as the first line of the enclosing component's (or custom hook's) body, never in a nested function (event handler, `useMemo` callback, `.map` callback); code in a nested function uses that `t`. A hook's dependency list (`useMemo`, `useCallback`, `useEffect`) whose callback now uses `t` gains it: `[tasks]` becomes `[tasks, t]`.

## Messages and entries

Messages live in the source locale file (the target with `role` `source`), under the default namespace unless the code names one (`t("ns:key")`). Follow the file: nested or flat JSON, a new entry in sorted position when its keys are sorted, else last (add the comma to the line before); `STRUCTURED_JSON` as `"key": {"string": "text"}`; YAML under the language root key, the value double-quoted. Escape the text for the format (JSON `"`, `\` and newlines), and keep the file's indentation and final newline.

New source file: `public/locales/<source language>/translation.json` when `public/` exists, else `locales/<source language>/translation.json` in the app folder; `locale_files` format `KEYVALUEJSON`, `syntax` `i18next` (`icu` with i18next-icu), nested; body `{}` with two-space indentation. The app has to load it.

## Placeholders

A variable is `{{name}}` in the message and `t("key", { name: expr })` in the call (i18next documentation, Interpolation). A variable named like an option (`count`, `context`, `ns`, `defaultValue`, `lng`, `replace`, `returnObjects`) gets the suffix `Value`: `{{countValue}}`. Interpolated values are escaped by default; write no escaping in the message.

## Keys

Read at most 200 keys of the source file with one search. There is a convention when the file has at least 5 keys and at least 80% of them share one style: the separator (`.`, `_`, `-`), the case, and the namespace (the first segment is the file or component name, a folder, or one fixed prefix). Name new keys in that style, in the namespace of the code file.

With no convention, say the no-convention line and use `<file stem>.<leaf>` in camelCase: the code file's stem (`CheckoutForm.tsx` gives `checkoutForm`) and a few words of the text (`Pay now` gives `payNow`).

- Reuse a key only when the source file holds the same text under it in the same namespace; with no convention, never reuse.
- A key that exists with another text is never used for this one: add `2`, `3`, … to the leaf.
- Two items in a batch with the same text and namespace share one new key.
- A flat file takes the dotted string as the key; a nested file takes one object level per segment.
- Each new entry holds the string's source text with its placeholders. The check only tests that placeholders are well formed, so the preview shows them for the yes.

## Initialised

One search: an `.init(` call on an i18next instance (`i18next.init(`, `i18next.use(…).init(`, `i18n.init(`) or `initReactI18next`. None in the app: not set up (name that).

## Not wrapped

In a class component; outside a component where the repo has no `i18n` or `i18next` import to use; a component whose body is a concise arrow; unclear which source file holds the messages.
