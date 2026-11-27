# Marking with the Transifex Native SDK: Angular

How to mark hard-coded strings in an Angular app. Read only this file for an Angular app.

Contents:
- [Packages and the line per Angular major](#packages-and-the-line-per-angular-major)
- [Forms by place](#forms-by-place)
- [Module and component imports](#module-and-component-imports)
- [Strings with variables](#strings-with-variables)
- [Initialization](#initialization)
- [Not marked](#not-marked)
- [An existing setup](#an-existing-setup)

## Packages and the line per Angular major

The major comes from the `@angular/core` range in `package.json`.

| `@angular/core` major | `@transifex/angular` | `@transifex/native` |
| --- | --- | --- |
| 12, 13 | `^5.4.0` | `^5.0.0` |
| 14, 15 | `^6.0.2` | `^6.0.0` |
| 16 | `~7.1.6` | `^7.0.1` |
| 19 | `^8.0.0` | `^8.0.0` |

- Any Angular major but 12 to 16 and 19 has no Native SDK release: say "The Native SDK has no release for Angular <major>, so I can't mark this app's strings. Nothing was changed.", and declare, install and mark nothing. On Angular 19, a component is standalone unless it sets `standalone: false`.
- An app with `@ngx-translate/core` (or another library with a `translate` pipe) can't be marked: a template that imports both pipes uses only the last one. Say "<app> uses ngx-translate, whose `translate` pipe has the same name as the Native SDK's, so I marked nothing.", and declare, install and mark nothing.
- The package manager command names both packages with their range, quoted: `npm install "@transifex/angular@~7.1.6" "@transifex/native@^7.0.1"`. It runs after its own question, never in the marking diff.

## Forms by place

| Place | Before | After |
| --- | --- | --- |
| Template text | `<h2>Create your account</h2>` | `<h2><T str="Create your account"></T></h2>` |
| Template attribute (the finding names it) | `placeholder="Email address"` | `[placeholder]="'Email address' \| translate"` |
| TypeScript | `alert("Saved.")` | `alert(t("Saved."))` |

- `str` takes the text exactly. Quote it with `"`; with `'` when the text holds `"`. Text that holds both is "not marked".
- `'…' | translate` sits inside a `"…"` attribute, so attribute text that holds a `'` or a `"` is marked from the component instead: a property `<name> = t(<literal>)` in its class, with `t` from `@transifex/native`, and the attribute bound to it, `[title]="<name>"`. The preview lists these strings: they don't update when the language changes until the component is created again.
- An `aria-` attribute is bound with `attr.`, since Angular has no property of that name: `aria-label="Close"` → `[attr.aria-label]="'Close' | translate"`, and from the component `[attr.aria-label]="<name>"`.
- The tables write the pipe as `\|` only because Markdown needs it there: in a template it is a plain `|`.
- In TypeScript, `t(<literal>)` keeps the literal exactly and comes from `@transifex/native`: `import { t } from "@transifex/native";` after the last import.

## Module and component imports

Every file that declares or imports a component with a marked template gets the SDK's Angular parts, from `@transifex/angular`:

- The root NgModule (`AppModule`): `TxNativeModule.forRoot()` in its `imports`.
- Any other NgModule that declares a marked component: `TxNativeModule` in its `imports`.
- A standalone component with a marked template, by line:
  - `^8.0.0` (Angular 19): `TComponent` and `TranslatePipe` in its `imports`;
  - `^6.0.2` and `~7.1.6` (Angular 14 to 16): `TxNativeModule` in its `imports`;
  - Angular 12 and 13 have no standalone components.

## Strings with variables

Only when the developer said yes to the string. The text becomes an ICU message with named placeholders, and the values are passed with it: `t("Hello {name}", { name: user.name })` in TypeScript. In a template, the text becomes `<T>` with the values in `vars`: `{{ route.stops }} stops` → `<T str="{stops} stops" [vars]="{ stops: route.stops }"></T>`. A value with a pipe goes in parentheses: `[vars]="{ departs: (route.departs | date: 'shortTime') }"`. The message is the one the developer said yes to. A literal `{` or `}` in the text is written `'{'` or `'}'`.

## Initialization

Once, in the root component (`AppComponent`): inject `TranslationService` in its constructor and call `init` first in the body (after `super(…)` when there is one). Add a constructor when there is none.

```ts
import { TranslationService } from "@transifex/angular";
import { TRANSIFEX_TOKEN } from "../transifex-token";

export class AppComponent {
  constructor(private translationService: TranslationService) {
    this.translationService.init({ token: TRANSIFEX_TOKEN });
  }
}
```

The token comes from the tracked token file `src/transifex-token.ts` (path from the root component). When it is missing, the marking diff creates it holding only `export const TRANSIFEX_TOKEN = ""`, and the preview says so: the credentials step fills it. An existing token file is never changed. The secret never appears in app code. Not when the root component already calls `.init(` on an injected `TranslationService`, whatever its name.

## Not marked

- A string in an inline template (a component's `template:`): "not marked", with the hint "move the template to a `.html` file, or mark it in the class with `t()`": the Native CLI reads `<T>` and `| translate` only in `.html` files.
- A string assigned to `.innerHTML`: "not marked", with the hint "set it with `textContent`, or mark it by hand and escape the translation": `t()` returns the translation unescaped, so its markup would reach the page.
- Text in `src/index.html`: "not marked", with the hint "mark it by hand or set it from code with the SDK".
- A string already inside `<T>`, `| translate`, `t(…)` or another translation call.
- A string built by concatenation, a template literal with `${}` or an `{{ }}` interpolation, unless the developer said yes to it.
- A string in a module-level constant or a static class field: "not marked", with the hint "translate it where it is rendered": `t()` runs once there, at import, before the translations load.

## An existing setup

Report each part that exists and add only the missing ones.

| Part | Exists when |
| --- | --- |
| Packages declared | `@transifex/native` and `@transifex/angular` in `package.json`'s `dependencies` or `devDependencies` |
| Packages installed | `node_modules/@transifex/native/package.json` and `node_modules/@transifex/angular/package.json` exist in the app folder or a folder above it |
| Module imports | `TxNativeModule.forRoot()` in the root NgModule; `TxNativeModule`, `TComponent` or `TranslatePipe` where a marked component needs them |
| Initialization | the root component calls `.init(` on an injected `TranslationService` |
| A string marked | its text is already in a `<T str=…>` or before `\| translate`, or its literal inside `t(` |
