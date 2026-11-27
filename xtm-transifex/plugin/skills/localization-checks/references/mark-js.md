# Marking with the Transifex Native SDK: plain JavaScript

How to mark hard-coded strings in a JavaScript app with no UI framework, with or without a bundler. Read only this file for a plain JavaScript app.

Contents:
- [Package](#package)
- [With a bundler](#with-a-bundler)
- [Without a bundler](#without-a-bundler)
- [Strings with variables](#strings-with-variables)
- [Where the public token is read](#where-the-public-token-is-read)
- [Not marked](#not-marked)
- [An existing setup](#an-existing-setup)

## Package

`@transifex/native`. The package manager adds it after its own question, never in the marking diff.

## With a bundler

The bundler is the first of `vite`, `webpack`, `parcel`, `rollup`, `esbuild` in `package.json`'s `dependencies` or `devDependencies`. With a bundler, a static entry file such as `index.html` is not changed.

- Every finding kind (a dialog or text-node argument, an element-text assignment, an attribute set from code): the literal becomes `t(<literal>)`, the literal itself unchanged (quotes included).
  - `alert("Write something first.");` → `alert(t("Write something first."));`
  - `el.textContent = "Note saved.";` → `el.textContent = t("Note saved.");`
- Import in each changed file, after its last import: `import { t } from "@transifex/native";`.
- Initialization, once, in the entry file after its last import:

  ```js
  import { tx } from "@transifex/native";
  tx.init({ token: <the token read, below> });
  ```

  When the entry already imports `t`, put `tx` in the same import.

## Without a bundler

The app's `index.html` loads its scripts with `<script src>`.

- Every finding kind: `Transifex.t(<literal>)`, the literal unchanged. A `.ts` file also gains `declare var Transifex: any;` after its imports, once (`var` declarations of one name merge across files; `const` ones give TS2451).
- `index.html` gains two lines before the first app script, and nothing else:

  ```html
  <script src="node_modules/@transifex/native/dist/browser.native.js"></script>
  <script src="<entry folder>/transifex-init.js"></script>
  ```

- Create `transifex-init.js` next to the entry script, holding only:

  ```js
  Transifex.tx.init({ token: window.TRANSIFEX_TOKEN || "" });
  ```

- The preview says the app's server must serve `node_modules`.
- With no `package.json` at or above the app folder, the package manager is npm, not the no-package-manager line: "1. Run `npm install @transifex/native` in `<app folder>`: creates `package.json` and installs it. It uses the network." Until it runs, the page stops at `Transifex is not defined`; on a no, say the not-installed line.
- A script that a page other than `index.html` loads (a `<script src>` naming it there): "not marked", with the hint "only `index.html` loads the SDK; add its `<script>` lines to that page first", since on that page `Transifex.t(` throws `Transifex is not defined`.
- The token file `transifex-token.js` and its `<script>` line come from the credentials step, never from the marking.

## Strings with variables

Only when the developer said yes to the string. The text becomes an ICU message with named placeholders, and the values go in the second argument: `t("Hello {name}", { name: user.name })`. A literal `{` or `}` in the text is written `'{'` or `'}'`.

## Where the public token is read

| Bundler | Read as |
| --- | --- |
| `vite` | `import.meta.env.VITE_TRANSIFEX_TOKEN`; with a literal `envPrefix` in the Vite config, `import.meta.env.<prefix>TRANSIFEX_TOKEN` (an array: its first entry) |
| `vite` with a non-literal `envPrefix`, or another bundler | the token file: `import { TRANSIFEX_TOKEN } from "./transifex-token";` (path from the entry), reading `TRANSIFEX_TOKEN` |
| none | `window.TRANSIFEX_TOKEN`, in `transifex-init.js` as above |

The token file is `src/transifex-token.ts` when the app has a `tsconfig.json`, else `src/transifex-token.js`. When it is missing, the marking diff creates it holding only `export const TRANSIFEX_TOKEN = ""`, and the preview says so: the credentials step fills it. An existing token file is never changed. The secret never appears in app code.

## Not marked

- A string assigned to `.innerHTML`: "not marked", with the hint "set it with `textContent`, or mark it by hand and escape the translation": `t()` returns the translation unescaped, so its markup would reach the page.
- Text in a static `.html` entry file: "not marked", with the hint "mark it by hand or set it from code with the SDK".
- A string already inside `t(…)` or `Transifex.t(…)`.
- A string built by concatenation or a template literal with `${}`, unless the developer said yes to it.
- A string in a module-level constant or a static class field: "not marked", with the hint "translate it where it is rendered": `t()` runs once there, at import, before the translations load.

## An existing setup

Report each part that exists and add only the missing ones.

| Part | Exists when |
| --- | --- |
| Package declared | `@transifex/native` in `package.json`'s `dependencies` or `devDependencies` |
| Package installed | `node_modules/@transifex/native/package.json` exists in the app folder or a folder above it |
| Initialization | the entry calls `tx.init(` (bundler), or `index.html` loads `browser.native.js` and a script calls `Transifex.tx.init(` (no bundler) |
| A string marked | its literal is already inside `t(` imported from `@transifex/native`, or `Transifex.t(` |
