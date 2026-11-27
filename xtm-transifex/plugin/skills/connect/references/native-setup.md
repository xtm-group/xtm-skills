# Native setup (step N)

Sets up Transifex Native in an app: a Native project, the strings marked with the SDK, and placeholders for the credentials. Every write is previewed and asked for. You never read, show or write the secret or an API token; the public token is read only from a token file, and written only into one.

Contents:
- [Before you start](#before-you-start)
- [N0. Before the project](#n0-before-the-project)
- [N1. Type check](#n1-type-check)
- [N2. Marking](#n2-marking)
- [N3. Credentials](#n3-credentials)
- [N4. Presence](#n4-presence)
- [N5. Report](#n5-report)
- [Existing setup](#existing-setup)
- [Credential locations](#credential-locations)

## Before you start

- **One app at a time:** under a localize workflow, run N0 to N5 for each app the workflow chose, in its order, asking no app question; each app's credentials are a plan line of their own. Asked for alone, with several Native apps and none named, ask which one, then run N0 to N5 for it; offer the next one at N5.
- **Prerequisites:** steps A to C, unless this session connected already; the localize skill's findings from this conversation, else the app's manifest and the locale inventory, read again.
- **Keep in the conversation only:** the project (`organization`, `slug`) and each step's outcome (applied, declined, not needed, failed).
- **Order:** N0, step F, N1, N2, N3, N4, N5; each starts after the previous one is approved, declined or not needed. When step G hands a Native project over, run N0 points 1 to 4 for this app unless they ran for it in this session; then, when no project is chosen yet (a Native setup already in the repo names none), N0 point 5's question; then N1. When `localization-checks`' Native marking steps already reached M4 for this app in this session, skip N2: never offer the SDK install twice.
- **Reading app files:** before reading a file of the app for this setup (the entry, the items' files, Django's settings file), run `../../scripts/native_env.py literals --files <paths>` (a shared script; see `references/scripts.md`) on the ones not checked yet in this session. Never read a file it names, and never show a whole file.

## N0. Before the project

1. Keep what the developer said: the setup type Native, and the source language when named. When the localize skill's findings say Native doesn't fit this app, give that reason and stop. For an Angular major with no Native SDK release (any but 12 to 16 and 19): "The Native SDK has no release for Angular <major>, so I can't set up Native for this app. Nothing was changed." With no localize findings, unless it is a Django app, when the manifest lists `react-native`, `expo`, `nuxt`, an `@remix-run/` package, `astro` or `svelte`: "Native isn't available for <stack> in this version, so I can't set up Native for this app. Nothing was changed." When a Vue app lists `vue-i18n`, a React or Next.js app `i18next`, `react-i18next` or `next-i18next`, or an Angular app `@ngx-translate/core`: "<app> uses <library>, which doesn't work with the Native SDK, so I can't set up Native for this app. Nothing was changed."
2. **Existing setup.** Run `literals` on the entry, then `../../scripts/presence.py --dotenv <env file> --key <key>` per credential key (Credential locations, below); for a token file, read it. Read the manifest and the entry (never a file `literals` named) for the SDK package and the initialization, as Existing setup (below) says. Strings already marked are the marking steps' to report.
3. When any part exists, say in one line what exists. Later steps propose only what is missing.
4. When the app has an i18n framework (from the manifest), translated locale files (found with rule 8's search, with a pattern only their content holds, such as `msgstr` in `*.po` files; never an empty pattern, which reads every file) or a `.tx/config`: say "Native keeps your strings in the code and doesn't use your locale files. Strings already wrapped and your locale files stay as they are, nothing is deleted, and existing translations aren't moved to the Native project in this version." and ask "Continue with Native? yes / no". Anything but yes: write nothing and stop. Django's `USE_I18N = True` alone doesn't count; a `.po` file or `LocaleMiddleware` does. Skip the question when it was answered yes earlier in the session.
5. Go to step F. A Native setup already in the repo names no project: ask once "Which Transifex project is this Native setup linked to?" with step F point 3's list, then go to N1.

## N1. Type check

Call `get_project(organization, project)`, even right after creating the project.
- `type: native`: go to N2.
- Another type: "Native needs a Native project; `<project>` is file-based." Offer "Create a new Native project" (step F point 6) or "Choose another project" (step F point 3). Write nothing until the developer chooses.
- An error: step E. The tool is missing: say the project type can't be checked on this connection, and stop before marking.

## N2. Marking

Follow `localization-checks`' Native marking steps and come back with their outcome. With nothing missing to mark and no hard-coded string found: "Nothing to mark.", then the SDK install offer of those steps when the SDK isn't declared and installed. When they come back refused (M1 marked nothing because of the profile or the reference), skip N3 and N4 and report the reason.

## N3. Credentials

1. **What exists.** Take the locations from Credential locations for the app. Run `literals` on the entry and, for Django, the settings file, unless they were checked in this session; `git check-ignore -v <env file>` (it prints the rule that matches the file; nothing printed, or a rule whose pattern starts with `!`: not ignored); `presence.py --dotenv <env file> --key <key>` per key; for a token file, read it. For each entry `literals` returns: "`<file>` (line <n>) holds a literal value for `<key>`.", with rule 6's advice to rotate it. A public token already written in a file stays as it is. When the project was created in this session and a credential is already set (a key `presence.py` reports set, or a filled token file), say: "The credentials already set (`<keys>`) were created for another project. Replace them with the ones of `<project>`." A settings file `literals` named is not read or changed: its lines go to the developer (point 4).
2. **Vite prefix.** When Vite's `envPrefix` isn't a literal (a variable, an expression or a call), or a literal value is a prefix of `TRANSIFEX_SECRET`: "The secret placeholder was not written: this app's Vite `envPrefix` could expose `TRANSIFEX_SECRET` to the browser. Set `TRANSIFEX_SECRET` only for the Native CLI command or the CI push step, never in the shell or CI step that runs the Vite build (Vite also exposes those variables), or set `envPrefix` to a literal that doesn't cover `TRANSIFEX_SECRET`." Plan no secret placeholder, and skip point 3.
3. **Ignore rule first.** When a secret placeholder is planned and `git check-ignore -v <env file>` says the env file isn't ignored, also run `git check-ignore -v --no-index <env file>`. A rule printed there whose pattern doesn't start with `!` means `.gitignore` lists the file but git tracks it: "The secret placeholder was not written: `<env file>` is tracked by git, so a value put there would be committed. Untrack it with `git rm --cached <env file>` and commit that; then ask me again." Go on without the secret placeholder; the public token placeholder is still planned. Otherwise preview the `.gitignore` line alone: "1. `.gitignore`: add `.env`" (the env file's name), then "Apply this change? yes / no".
   - Yes: add the line with the host's edit tool, then run both checks again. Still not ignored: the tracked line above when `--no-index` now prints a rule whose pattern doesn't start with `!`, else "The secret placeholder was not written: `<env file>` still isn't git-ignored." Either way, go on without the secret placeholder.
   - Anything else: "The secret placeholder was not written: `<env file>` isn't git-ignored." Say the secret can go in the CI secret store or a shell variable named `TRANSIFEX_SECRET`. Go on without the secret placeholder; the public token placeholder is still planned.
   - Under a localize workflow, this line is part of the Save Native credentials plan line: while looking, name it in that line's What changes ("`.gitignore` adds `.env` · `.env`: 2 empty keys"), and under the approved plan write it first, with no question of its own.
4. **Preview.** One numbered list of what is missing:
   - the env file's lines: a comment and an empty `KEY=` per key, the public key only where Credential locations puts it in the env file;
   - the token file: without a bundler, `transifex-token.js` with `window.TRANSIFEX_TOKEN = "";` and its `<script src>` line in `index.html` before the `transifex-init.js` line; with a public token the developer pasted, the token file's literal filled;
   - Django: in the settings file, for each of `TRANSIFEX_TOKEN` and `TRANSIFEX_SECRET` it doesn't assign yet (a count search for `^TRANSIFEX_TOKEN\s*=`, `^TRANSIFEX_SECRET\s*=`; an existing assignment stays as it is): `import os` when missing, and at the end of the file, after any `load_dotenv(` or `read_env(` call, `<KEY> = os.environ.get("<KEY>", "")` under a comment; env-file lines only with an env loader (`python-dotenv` or `django-environ`, with a `load_dotenv(` or `read_env(` call). When `literals` named the settings file, there is none, or the marking step gave its `INSTALLED_APPS` line by hand, these lines go under "Add these lines to your settings file yourself:" instead of the list.

   Then say, without asking: "Create the credentials in Transifex: open project `<project>`. If it has no resource yet, add one: for a Native project the form creates the resource with its public token and secret. If it has one, open it and choose Manage Native Credentials. The secret is shown only once. Put each value after the `=` yourself; I never read them." and "In CI, keep the secret in the CI secret store, never in the repo." With an empty list, ask nothing and go to N4. Otherwise ask "Apply these N changes? yes / no" ("Apply this change? yes / no" for one). For a JavaScript app, also say: "The Native CLI reads `TRANSIFEX_TOKEN` and `TRANSIFEX_SECRET` from the environment, not from `.env`: export both where you start the push, or set them in CI."
5. **Yes:** write the settings and token-file lines with the host's edit tool, then run `native_env.py add-placeholders --env-file <env file> --keys <keys>`, adding `--env-prefix <prefix>` for a literal Vite `envPrefix`. Both env lines are written empty: the developer puts the values in, never you. A public token pasted in chat goes to the developer as the line to fill, except in a token file, which you write. A pasted secret gets rule 6.
6. **Anything else:** "No credential placeholder or settings change was written," and name what is missing.

## N4. Presence

Always run `presence.py --env <key>` per key here, even when N3 point 1 already checked it: the report states each key as it is now. Run `presence.py --dotenv <env file> --key <key>` and read the token file again only when point 5 wrote them; for those, reuse N3 point 1's results otherwise. Report each key as set or not set, and the token file as filled or empty, never its value.

## N5. Report

At most seven lines:
- the project: Native, created or chosen;
- marking: the counts, declined, undone, nothing to mark, or refused (the reason);
- the SDK command: done, declined (with the command), failed, or not needed;
- credentials: written where, or not;
- the credentials still missing, by name;
- "Next, I can push the strings with the Native CLI." (offered, not run), word for word on a line of its own, never a list item;
- when marking was applied: the app shows its source strings until it sets a language.

## Existing setup

| App | SDK packages | Initialization exists when |
| --- | --- | --- |
| React | `@transifex/native`, `@transifex/react` | a file under `src/` calls `tx.init(` or `createNativeInstance(`, or renders `<TXProvider` |
| Next.js | `@transifex/native`, `@transifex/react` | a file under `app/`, `pages/`, `lib/` or `src/` calls `tx.init(` or `createNativeInstance(`, or renders `<TXProvider` |
| Vue | `@transifex/native`, `@transifex/vue3` or `@transifex/vue2` | a file under `src/` calls `tx.init(` and the entry uses `TransifexVue` |
| Angular | `@transifex/native`, `@transifex/angular` | the root component calls `.init(` on an injected `TranslationService` |
| Plain JavaScript | `@transifex/native` | the entry calls `tx.init(`, or `index.html` loads `browser.native.js` and a script calls `Transifex.tx.init(` |
| Django | `transifex-python` | `transifex.native.django` is in a module-level `INSTALLED_APPS` |

- A package is declared when it is in `package.json`'s `dependencies` or `devDependencies` (Next.js: only a range that allows 8.0.2 or later) (Django: `requirements*.txt`, `pyproject.toml` or `Pipfile`), and installed when `node_modules/<package>/package.json` exists in the app folder or a folder above it (Django: a `transifex` folder in the `site-packages` of a `.venv`, `venv` or `env` folder).

## Credential locations

| App | Public token | Secret |
| --- | --- | --- |
| Vite | env file key `VITE_TRANSIFEX_TOKEN` (with a literal `envPrefix`: `<prefix>TRANSIFEX_TOKEN`) | env file key `TRANSIFEX_SECRET` |
| react-scripts | env file key `REACT_APP_TRANSIFEX_TOKEN` | as above |
| Next.js (`next`) | env file key `NEXT_PUBLIC_TRANSIFEX_TOKEN` | as above |
| Vue CLI (`@vue/cli-service`) | env file key `VUE_APP_TRANSIFEX_TOKEN` | as above |
| Angular; React or Vue with another bundler or none; other bundlers; a Vite `envPrefix` that isn't a literal | tracked token file `src/transifex-token.ts` (with a `tsconfig.json`) or `src/transifex-token.js`: `export const TRANSIFEX_TOKEN = ""` | as above |
| Plain JavaScript with no bundler | `transifex-token.js` next to the entry script: `window.TRANSIFEX_TOKEN = "";` | as above |
| Django | setting `TRANSIFEX_TOKEN = os.environ.get("TRANSIFEX_TOKEN", "")`; env file key only with an env loader | setting `TRANSIFEX_SECRET`, the same way |

- The bundler is the first of `next`, `vite`, `react-scripts`, `@vue/cli-service`, `@angular/cli`, `webpack`, `parcel`, `rollup`, `esbuild` in `package.json`'s `dependencies` or `devDependencies`; none of them means no bundler.
- The env file is the app root's `.env`, or the file Vite's `envDir` or a named `load_dotenv("<file>")` points to.
- The token file is the public token's place: it ships in the app and is tracked. The secret is only ever in the env file, the settings or the CI secret store.
