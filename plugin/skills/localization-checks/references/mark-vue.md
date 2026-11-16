# Marking with the Transifex Native SDK: Vue

How to mark hard-coded strings in a Vue app, Vue 3 or Vue 2. Read only this file for a Vue app.

Contents:
- [Packages](#packages)
- [Forms by place](#forms-by-place)
- [Strings with variables](#strings-with-variables)
- [Initialization](#initialization)
- [Where the public token is read](#where-the-public-token-is-read)
- [Not marked](#not-marked)
- [An existing setup](#an-existing-setup)

## Packages

`@transifex/native`, and `@transifex/vue3` when `vue` in `package.json` is version 3, `@transifex/vue2` when it is version 2. The package manager adds them after its own question, never in the marking diff.

An app with `vue-i18n` (or another library that adds `$t`) can't be marked: `TransifexVue` replaces that `$t`, so the strings it already translates would show their keys. Say "<app> uses vue-i18n, whose `$t` the Native SDK replaces, so I marked nothing." and mark nothing.

## Forms by place

| Place | Before | After |
| --- | --- | --- |
| Template text | `<h2>Create your account</h2>` | `<h2><T _str="Create your account" /></h2>` |
| Template attribute (the finding names it) | `placeholder="Email address"` | `:placeholder="$t('Email address')"` |
| `<script>`, `.js` or `.ts` | `alert("Saved.")` | `alert(t("Saved."))` |

- `_str` takes the text exactly. Quote it with `"`; with `'` when the text holds `"`. Text that holds both is "not marked".
- `$t('…')` sits inside a `"…"` attribute, so a `'` in the text is written `\'`: `title="See today's routes"` → `:title="$t('See today\'s routes')"`, which the SDK and the Native CLI both read as the text as written. Attribute text that holds a `"` is "not marked".
- In script code, `t(<literal>)` keeps the literal exactly and comes from `@transifex/native`: `import { t } from "@transifex/native";` after the last import. The preview lists these strings: they don't update when the language changes until the component renders again.
- `T` and `$t` need no import: the plugin registers them (see Initialization).

## Strings with variables

Only when the developer said yes to the string. The text becomes an ICU message with named placeholders:

- `<T _str="Hello {name}" :name="user.name" />`
- `$t('Hello {name}', { name: user.name })` and `t("Hello {name}", { name: user.name })`

A literal `{` or `}` in the text is written `'{'` or `'}'`.

## Initialization

Once, in the entry file (the one that calls `createApp` or `new Vue`), after its last import.

Vue 3:

```js
import { tx } from "@transifex/native";
import { TransifexVue } from "@transifex/vue3";
tx.init({ token: <the token read, below> });
```

Then `app.use(TransifexVue)` on the `createApp(…)` result, before `mount`. A chained call becomes `createApp(App).use(TransifexVue).mount("#app")`.

Vue 2: the same lines with `@transifex/vue2`, then `Vue.use(TransifexVue);` before `new Vue(…)`.

When the entry already imports `t`, put `tx` in the same import. Not when a file under `src/` already calls `tx.init(` and the entry uses `TransifexVue`; add only the part that is missing.

- With a `tsconfig.json`, the marking diff also creates, and the preview names, the types the Vue package doesn't ship (not when a `.d.ts` under `src/` already declares them):
  - `src/transifex-vue.d.ts`, holding only `declare module "@transifex/vue3";` (`"@transifex/vue2"` on Vue 2);
  - on Vue 3, `src/transifex-vue-globals.d.ts`:

    ```ts
    export {};

    declare module "vue" {
      interface ComponentCustomProperties {
        $t: (str: string, params?: Record<string, unknown>) => string;
      }
    }
    ```

## Where the public token is read

| Bundler (in `package.json`'s `dependencies` or `devDependencies`) | Read as |
| --- | --- |
| `vite` | `import.meta.env.VITE_TRANSIFEX_TOKEN`; with a literal `envPrefix` in the Vite config, `import.meta.env.<prefix>TRANSIFEX_TOKEN` (an array: its first entry) |
| `@vue/cli-service` | `process.env.VUE_APP_TRANSIFEX_TOKEN` |
| `vite` with a non-literal `envPrefix`, another bundler, or none | the token file: `import { TRANSIFEX_TOKEN } from "./transifex-token";` (path from the entry), reading `TRANSIFEX_TOKEN` |

The token file is `src/transifex-token.ts` when the app has a `tsconfig.json`, else `src/transifex-token.js`. When it is missing, the marking diff creates it holding only `export const TRANSIFEX_TOKEN = ""`, and the preview says so: the credentials step fills it. An existing token file is never changed. The secret never appears in app code.

## Not marked

- A string assigned to `.innerHTML`: "not marked", with the hint "set it with `textContent`, or mark it by hand and escape the translation": `t()` returns the translation unescaped, so its markup would reach the page.
- Text in a static `.html` entry file (`index.html`): "not marked", with the hint "mark it by hand or set it from code with the SDK".
- A string already inside `<T>`, `$t(…)`, `t(…)` or another translation call.
- A string built by concatenation, a template literal with `${}` or a `{{ }}` expression, unless the developer said yes to it.
- A string in a module-level constant or a static class field: "not marked", with the hint "translate it where it is rendered": `t()` runs once there, at import, before the translations load.

## An existing setup

Report each part that exists and add only the missing ones.

| Part | Exists when |
| --- | --- |
| Packages declared | `@transifex/native` and `@transifex/vue3` (or `@transifex/vue2`) in `package.json`'s `dependencies` or `devDependencies` |
| Packages installed | `node_modules/@transifex/native/package.json` and the Vue package's `package.json` exist in the app folder or a folder above it |
| Initialization | a file under `src/` calls `tx.init(` and the entry uses `TransifexVue` |
| A string marked | its text is already in a `<T _str=…>`, or its literal inside `$t(` or `t(` |
