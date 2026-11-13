# Marking with the Transifex Native SDK: React

How to mark hard-coded strings in a React app. Read only this file for a React app.

Contents:
- [Packages](#packages)
- [Forms by finding kind](#forms-by-finding-kind)
- [Where t comes from](#where-t-comes-from)
- [Imports](#imports)
- [Strings with variables](#strings-with-variables)
- [Initialization](#initialization)
- [Where the public token is read](#where-the-public-token-is-read)
- [Not marked](#not-marked)
- [An existing setup](#an-existing-setup)

## Packages

`@transifex/native` and `@transifex/react`. On Yarn or Bun also `prop-types`, unless the manifest already declares it: `@transifex/react` needs it as a peer. The package manager adds them after its own question, never in the marking diff.

## Forms by finding kind

| Finding | Before | After |
| --- | --- | --- |
| JSX text | `<h2>Create your account</h2>` | `<h2><T _str="Create your account" /></h2>` |
| Attribute (the finding names it) | `placeholder="Email address"` | `placeholder={t("Email address")}` |
| Dialog or text-node argument | `alert("Saved.")` | `alert(t("Saved."))` |
| Element-text assignment | `el.textContent = "Saved."` | `el.textContent = t("Saved.")` |

- `_str` takes the text exactly, with no escape added. Quote it with `"`; with `'` when the text holds `"`; as a template literal when it holds both: `` <T _str={`Click "Save" when you're done`} /> ``. Text that also holds a backtick or `${` is "not marked".
- `t(<literal>)` keeps the literal exactly, quotes included.

## Where t comes from

- In a function component with a block body: `const t = useT();` as the first statement of the body, once per component.
- Anywhere else (an arrow component returning JSX directly, a class component, a module-level constant, a helper): the plain `t` from `@transifex/native`. The component stays as it is. The preview lists these strings: they don't update when the language changes until the component renders again.

## Imports

After the file's last import, only the names the file uses:

```js
import { T, useT } from "@transifex/react";
import { t } from "@transifex/native";
```

## Strings with variables

Only when the developer said yes to the string. The text becomes an ICU message with named placeholders:

- `<T _str="Hello {name}" name={user.name} />`
- `t("Hello {name}", { name: user.name })`

A literal `{` or `}` in the text is written `'{'` or `'}'`.

## Initialization

Once, in the entry file (the one that calls `createRoot` or `ReactDOM.render`), after its last import:

```js
import { tx } from "@transifex/native";
tx.init({ token: <the token read, below> });
```

When the entry already imports `t`, put `tx` in the same import. Not when the entry already calls `tx.init(`.

## Where the public token is read

| Bundler (in `package.json`'s `dependencies` or `devDependencies`) | Read as |
| --- | --- |
| `vite` | `import.meta.env.VITE_TRANSIFEX_TOKEN`; with a literal `envPrefix` in the Vite config, `import.meta.env.<prefix>TRANSIFEX_TOKEN` (an array: its first entry) |
| `react-scripts` | `process.env.REACT_APP_TRANSIFEX_TOKEN` |
| `vite` with a non-literal `envPrefix`, another bundler, or none | the token file: `import { TRANSIFEX_TOKEN } from "./transifex-token";` (path from the entry), reading `TRANSIFEX_TOKEN` |

The token file is `src/transifex-token.ts` when the app has a `tsconfig.json`, else `src/transifex-token.js`. When it is missing, the marking diff creates it holding only `export const TRANSIFEX_TOKEN = ""`, and the preview says so: the credentials step fills it. An existing token file is never changed. The secret never appears in app code.

## Not marked

- Text in a static `.html` entry file (`index.html`): "not marked", with the hint "mark it by hand or set it from code with the SDK".
- A string already inside `<T>`, `t(…)` or another translation call.
- A string built by concatenation or a template literal with `${}`, unless the developer said yes to it.
- A string in a file that holds a literal Transifex credential.
- A sentence with an inline element inside it ("text around an element"): never split into fragments; "not marked", with the hint "mark the whole sentence by hand".

## An existing setup

Report each part that exists and add only the missing ones.

| Part | Exists when |
| --- | --- |
| Packages declared | `@transifex/native` and `@transifex/react` in `package.json`'s `dependencies` or `devDependencies` |
| Packages installed | `node_modules/@transifex/native/package.json` and `node_modules/@transifex/react/package.json` exist |
| Initialization | the entry calls `tx.init(` |
| A string marked | its text is already in a `<T _str=…>`, or its literal inside `t(` from `useT()` or `@transifex/native` |
