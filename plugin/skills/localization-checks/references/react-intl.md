# react-intl

For apps that use react-intl. The forms come from the FormatJS react-intl documentation.

Step 3's `--framework` value: `react-intl`.

## Already translated

Text in these forms is not a candidate:

- the `<FormattedMessage>`, `<FormattedHTMLMessage>` and `<FormattedPlural>` components and their props;
- the argument of a call to `formatMessage`, `defineMessage` or `defineMessages`;
- the `defaultMessage` of a message descriptor.

## Forms the repo uses

Count each form per app with the host's file-search tool, one search per form, and keep the counts with the findings:

- `<FormattedMessage>` component: `<FormattedMessage[[:space:]/>]`
- `<FormattedHTMLMessage>` component: `<FormattedHTMLMessage[[:space:]/>]`
- `<FormattedPlural>` component: `<FormattedPlural[[:space:]/>]`
- `formatMessage` call: `\bformatMessage\(`
- `defineMessage` or `defineMessages` call: `\bdefineMessages?\(`

## Wrapping forms

Calls come from the FormatJS documentation, React Intl, Components and API.

- JSX text: `<FormattedMessage id="key" />`.
- An attribute or code in a function component: `intl.formatMessage({ id: "key" })`, with `const intl = useIntl();`.
- Inline `defaultMessage` (`defaultMessage="text"`, or `defaultMessage: "text"` in a descriptor) only when most of the repo's calls carry one. The message then also goes to the source locale file when the app has one.
- When the file already imports from `react-intl`, add the new names to that import line; otherwise add one import line after the file's last import. The `useIntl()` binding goes once, as the first line of the enclosing component's (or custom hook's) body, never in a nested function (event handler, `useMemo` callback, `.map` callback); code in a nested function uses that `intl`. A hook's dependency list (`useMemo`, `useCallback`, `useEffect`) whose callback now uses `intl` gains it: `[tasks]` becomes `[tasks, intl]`.

## Messages and entries

Messages live in the source locale file (`role` `source`), usually flat JSON `"key": "text"`; or inline in `defaultMessage` when the repo does that and has no file. Follow the file: a new entry in sorted position when its keys are sorted, else last (add the comma to the line before); escape the text for JSON (`"`, `\`, newlines); keep the indentation and final newline.

New source file: `src/locales/<source language>.json`, `locale_files` format `KEYVALUEJSON`, `syntax` `icu`, flat; body `{}` with two-space indentation. With inline `defaultMessage` in use and no file, no file is needed: don't ask. The app has to load a new file.

## Placeholders

Messages use ICU MessageFormat (FormatJS documentation, Message Syntax). A variable is `{name}`, passed as `values={{ name: expr }}` or `intl.formatMessage({ id: "key" }, { name: expr })`. Write an apostrophe as `''` and a literal `{` or `}` as `'{'` or `'}'`.

## Keys

Read at most 200 keys of the source file with one search. There is a convention when the file has at least 5 keys and at least 80% of them share one style: the separator (`.`, `_`, `-`), the case, and the namespace (the first segment is the file or component name, a folder, or one fixed prefix). Name new keys in that style, in the namespace of the code file.

With no convention, say the no-convention line and use `<file stem>.<leaf>` in camelCase: the code file's stem (`CheckoutForm.tsx` gives `checkoutForm`) and a few words of the text (`Pay now` gives `payNow`). The file is flat, so the key is that dotted string.

- Reuse a key only when the source file holds the same text under it in the same namespace; with no convention, never reuse.
- A key that exists with another text is never used for this one: add `2`, `3`, … to the leaf.
- Two items in a batch with the same text and namespace share one new key.
- Each new entry holds the string's source text with its placeholders. The check only tests that placeholders are well formed, so the preview shows them for the yes.

## Initialised

One search each: `IntlProvider` or `createIntl`. Neither in the app: not set up (name that).

## Not wrapped

An attribute or code in a class component, outside a component (a helper function) where no `intl` object is in reach, or in a component whose body is a concise arrow (JSX text needs only `<FormattedMessage>`, so it is wrapped there); unclear which source file holds the messages.
