# Marking with the Transifex Native SDK: Next.js

How to mark hard-coded strings in a Next.js app, App Router or Pages Router. Read only this file for a Next.js app.

Contents:
- [Packages](#packages)
- [Which files are marked](#which-files-are-marked)
- [Forms by place](#forms-by-place)
- [Where t comes from](#where-t-comes-from)
- [Imports](#imports)
- [Strings with variables](#strings-with-variables)
- [Initialization](#initialization)
- [Where the public token is read](#where-the-public-token-is-read)
- [Not marked](#not-marked)
- [An existing setup](#an-existing-setup)

## Packages

`@transifex/native` and `@transifex/react`, both `^8.0.2`: earlier releases don't mark their components as Client Components, which the App Router needs. The command names them with that range, quoted: `npm install "@transifex/native@^8.0.2" "@transifex/react@^8.0.2"`. On Yarn or Bun also `prop-types`, unless the manifest already declares it. The package manager adds them after its own question, never in the marking diff.

An app with `i18next` (or `react-i18next`, `next-i18next`) can't be marked: the Native CLI pushes every `t("<key>")` call as a source string, so the app's i18next keys would reach translators as text. Say "<app> uses i18next, whose `t("…")` calls the Native CLI would push as source strings, so I marked nothing." and mark nothing.

## Which files are marked

- **App Router** (an `app/` or `src/app/` folder): outside `pages/` and `src/pages/`, a file is marked only when its first statement is `"use client"`, wherever it is (`app/`, `components/`, `src/components/`). Any other file there is "not marked", with the hint "not a Client Component: add `"use client"` if only Client Components import it".
- **Pages Router** (a `pages/` or `src/pages/` folder): the page and component files, as in a React app, except `pages/api/`, which runs on the server.
- An app with both routers: each file by its folder.

## Forms by place

| Place | Before | After |
| --- | --- | --- |
| JSX text | `<h2>Create your account</h2>` | `<h2><T _str="Create your account" /></h2>` |
| Text of `<title>` or `<textarea>` | `<title>Home</title>` | `<title>{t("Home")}</title>` |
| Attribute (the finding names it) | `placeholder="Email address"` | `placeholder={t("Email address")}` |
| Dialog or text-node argument | `alert("Saved.")` | `alert(t("Saved."))` |

- `_str` takes the text exactly, with no escape added. Quote it with `"`; with `'` when the text holds `"`; as a template literal when it holds both: `` <T _str={`Click "Save" when you're done`} /> ``. Text that also holds a backtick or `${` is "not marked".
- `t(<literal>)` keeps the literal exactly, quotes included.

## Where t comes from

- In a function component with a block body: `const t = useT();` as the first statement of the body, once per component.
- Anywhere else in a marked file (an arrow component returning JSX directly, a helper called while rendering): the plain `t` from `@transifex/native`. The preview lists these strings: they don't update when the language changes until the component renders again.
- When the component or file already binds `t` or `T` to anything but `useT()`, `@transifex/native` or `@transifex/react` (an i18n library's `t`, a parameter, a loop variable, another import), its strings are "not marked", with the reason "`t` is already defined here".

## Imports

After the file's last import (in the App Router, after `"use client"` and the imports), only the names the file uses:

```js
import { T, useT } from "@transifex/react";
import { t } from "@transifex/native";
```

## Strings with variables

Only when the developer said yes to the string. The text becomes an ICU message with named placeholders: `<T _str="Hello {name}" name={user.name} />` or `t("Hello {name}", { name: user.name })`. A literal `{` or `}` in the text is written `'{'` or `'}'`.

## Initialization

Not when a file under `app/`, `pages/`, `lib/` or `src/` already calls `tx.init(` or `createNativeInstance(`, or renders `<TXProvider` (one search each).

With a `<TXProvider`, plain `t` from `@transifex/native` reads the global `tx`, not the provider's instance, so it isn't used: JSX text still takes `<T>`, and any other string outside a function component with a block body is "not marked", with the reason "the app's TXProvider doesn't reach plain `t`".

- **App Router:** the marking diff creates `app/transifex-init.jsx` (`.tsx` when the app has a `tsconfig.json`; under `src/app/` when the app uses it), holding only:

  ```jsx
  "use client";
  import { tx } from "@transifex/native";

  tx.init({ token: process.env.NEXT_PUBLIC_TRANSIFEX_TOKEN });

  export default function TransifexInit() {
    return null;
  }
  ```

  The root layout (`app/layout.*`) imports it after its last import, `import TransifexInit from "./transifex-init";`, and renders `<TransifexInit />` as the first child of `<body>`.
- **Pages Router:** in the app's `_app.*` (`pages/_app.*`, or `src/pages/_app.*` when the pages are under `src/`), after its last import, these two lines. With no `_app`, the diff creates `_app.jsx` in that same pages folder (`.tsx` with a `tsconfig.json`, its props typed with `AppProps` from `next/app`) holding them and a default `App` that renders `<Component {...pageProps} />`.

  ```jsx
  import { tx } from "@transifex/native";
  tx.init({ token: process.env.NEXT_PUBLIC_TRANSIFEX_TOKEN });
  ```

The preview says: pages render their source text on the server; the browser shows a translation once the app sets a language.

## Where the public token is read

`process.env.NEXT_PUBLIC_TRANSIFEX_TOKEN`: Next.js passes `NEXT_PUBLIC_` variables to the browser. The credentials step writes its empty placeholder in the env file. The secret never appears in app code.

## Not marked

- Text in a Server Component (in an App Router app, a file outside `pages/` and `src/pages/` with no `"use client"`): "not marked", with the hint "a Server Component: move the text into a Client Component, or translate it per request as the SDK's Next.js guide shows".
- Text in `metadata` or `generateMetadata`, route handlers (`route.*`), `middleware.*` and `pages/api/`: server code, "not marked".
- A string already inside `<T>`, `t(…)` or another translation call.
- A string built by concatenation or a template literal with `${}`, unless the developer said yes to it.
- A string in a module-level constant or a static class field: "not marked", with the hint "translate it where it is rendered": `t()` runs once there, at import, before the translations load.

## An existing setup

Report each part that exists and add only the missing ones.

| Part | Exists when |
| --- | --- |
| Packages declared | `@transifex/native` and `@transifex/react` in `package.json`'s `dependencies` or `devDependencies`, with ranges that allow only 8.0.2 or later; an older range (`^7`, `^8.0.0`) counts as missing, and the install line names `@^8.0.2` |
| Packages installed | `node_modules/@transifex/native/package.json` and `node_modules/@transifex/react/package.json` exist in the app folder or a folder above it |
| Initialization | a file under `app/`, `pages/`, `lib/` or `src/` calls `tx.init(` or `createNativeInstance(`, or renders `<TXProvider` |
| A string marked | its text is already in a `<T _str=…>`, or its literal inside `t(` from `useT()` or `@transifex/native` |
