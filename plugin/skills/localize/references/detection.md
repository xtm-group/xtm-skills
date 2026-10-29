# Detection: apps, frameworks and setups

How to read a repo and decide what it holds. A new library or SDK release is one row.

Contents:
- [Apps and workspaces](#apps-and-workspaces)
- [Stacks](#stacks)
- [i18n libraries](#i18n-libraries)
- [Locale files](#locale-files)
- [Declared configuration first](#declared-configuration-first)
- [Native SDKs](#native-sdks)
- [Angular major](#angular-major)
- [Source language declarations](#source-language-declarations)
- [Where a setup sits](#where-a-setup-sits)
- [Folders to skip](#folders-to-skip)
- [When to ask](#when-to-ask)
- [Remote repo](#remote-repo)

## Apps and workspaces

An app is a folder with an app marker and a localization signal.

| App marker | Stack it points to |
| --- | --- |
| `package.json` | JavaScript (see Stacks) |
| `pyproject.toml`, `setup.py`, `setup.cfg`, `requirements*.txt`, `Pipfile`, `manage.py` | Python |
| `build.gradle` or `build.gradle.kts` with `com.android.application` or `com.android.library` (not with `apply false`), or `src/main/AndroidManifest.xml` | Android |
| `*.xcodeproj`, `Package.swift`, `Podfile` | iOS |
| `pubspec.yaml` | Flutter |
| `Gemfile` | Ruby (Rails when `rails` is a dependency) |
| `composer.json` | PHP |
| `style.css` with a `Theme Name:` header, or a PHP file with a `Plugin Name:` header | WordPress theme or plugin |
| `go.mod`, `*.csproj`, `pom.xml` | other |

| Workspace file | Members |
| --- | --- |
| `package.json` `workspaces` | the listed globs |
| `pnpm-workspace.yaml` | `packages:` |
| `lerna.json` | `packages` |
| `nx.json`, `turbo.json` | the package manager's workspaces, or each folder holding a `project.json` (Nx) |
| `settings.gradle` or `settings.gradle.kts` | each `include` |

A member pattern loses a leading `./`.

- **A localization signal** is an i18n library in the folder's manifest, or locale files under it. A tooling manifest or config file (`scripts/package.json`, a root `jest.config.js`, `.eslintrc`, a `docs/` or `e2e/` folder) never makes an app and never changes another app's fit.
- A workspace with no signal anywhere offers its members as the candidate apps.
- The platform folders of React Native and Flutter (`android/`, `ios/`, `.android/`, `.ios/`, `web/`, `macos/`, `windows/`, `linux/`) belong to their app, not to apps of their own.
- Each WordPress theme or plugin with its own `languages/` folder is its own app.

## Stacks

| Stack | Read from |
| --- | --- |
| `javascript` (`typescript` when TypeScript is a dependency) | `package.json` with none of the rows below |
| `react`, `angular`, `vue`, `svelte` | `react`, `@angular/core`, `vue`, `svelte` |
| `nextjs`, `nuxt`, `remix`, `astro` | `next`, `nuxt`, `@remix-run/*`, `astro` |
| `express` and other Node servers | `express`, `fastify`, `koa`, `@nestjs/core`, `hapi` |
| `react-native` | `react-native`, `expo` |
| `python`, `django`, `flask`, `fastapi` | the Python manifests; `django`, `flask`, `fastapi` as dependencies, or `manage.py` |
| `android`, `ios`, `flutter` | the app markers above |
| `rails` | `rails` in `Gemfile` |
| `php` (`wordpress`) | `composer.json`, or a WordPress header |
| `other` | anything else |

## i18n libraries

"Wraps" says whether the strings check can wrap hard-coded strings for that library.

| Dependency or file | Library | Wraps |
| --- | --- | --- |
| `i18next`, `react-i18next`, `next-i18next`, `i18next-*` (`i18next-icu` means ICU messages) | `i18next` | yes |
| `react-intl`, `@formatjs/intl` | `react-intl` | yes |
| `vue-i18n` | `vue-i18n` | yes |
| `@angular/localize` | `angular-i18n` | yes |
| Django with `USE_I18N`, `LocaleMiddleware` or `locale/*/LC_MESSAGES/*.po` | `django-gettext` | yes |
| `@ngx-translate/core` | `ngx-translate` | no |
| `@lingui/*` | `lingui` | no |
| `svelte-i18n` | `svelte-i18n` | no |
| `next-intl` | `next-intl` | no |
| `typesafe-i18n` | `typesafe-i18n` | no |
| `node-polyglot` | `polyglot` | no |
| `flask-babel` (it also covers `babel` and `gettext` in the same app) | `flask-babel` | no |
| `babel`, `gettext` alone | `babel`, `gettext` | no |
| `res/values*/strings*.xml` | `android-resources` | no |
| `*.lproj/*.strings`, `*.stringsdict`, `*.xcstrings` | `apple-strings` | no |
| `config/locales/*.yml` in a Rails app | `rails-i18n` | no |
| `flutter_localizations`, `l10n.yaml` or `.arb` files (`intl` alone is not enough) | `flutter-intl` | no |
| `.pot` or `.po` under `languages/`, `load_theme_textdomain` | WordPress gettext | no |

Two unrelated libraries in one app, or i18n-looking dependencies that match no row, are the `framework` question: say what was found and ask; never assume one.

## Locale files

- The inventory script finds the locale files. Run with no config argument, it uses its built-in globs, the usual locale paths of each library above, plus any `--glob` given.
- Pass `--glob` only for a layout those globs miss, in `.tx/config` `file_filter` form: `<lang>` where the language goes, `*` for one name part, `**` for any folders (`public/locales/<lang>/*.json`).
- When no row fits the files you see, ask the `locale_pattern` question.
- When a glob could match two formats, one sample file tells them apart: a JSON whose leaves are objects with a `string` key is structured JSON, and a YAML rooted at one language key is Rails YAML. Use this only to choose a glob; the inventory decides the format.

## Declared configuration first

- A `.tx/config` or a GitApp config drives the groups. With configs only at the root, run the inventory with no config argument: it reads them itself. When a config sits below the root, pass every config, the root's included, with `--tx-config` or `--gitapp`, and then a `--glob` for each app no config covers.
- Read a `.tx/config` for its section names only, `[o:<org>:p:<project>:r:<resource>]`: they name the linked project.
  - A legacy section, `[<project>.<resource>]`, names the project but no organization. Report it as linked, and say that push and pull fail until the header has the `o:<org>:p:<project>:r:<resource>` form: connect offers that rewrite, or `tx migrate` makes it.
  - A `.tx/config` with no resource section, only `[main]` as `tx init` writes it, is no setup: the repo isn't linked.
- A GitApp config can have any file name. Search YAML files for `filter_type`, then confirm each candidate with `gitapp_config.py files --repo . --file <path>`; only a confirmed one is a GitApp config.
- Another platform's config (`crowdin.yml`, `crowdin.yaml`, `.phrase.yml`) is reported with the plan's "Another platform" line. It changes no fit.

## Native SDKs

An existing Native setup is one of these packages in an app's manifest.

| SDK | Packages |
| --- | --- |
| JavaScript | `@transifex/native`, `@transifex/react`, `@transifex/angular`, `@transifex/vue*`, `@transifex/dom`, `@transifex/cli` |
| Django | `transifex-python`, or `transifex.native.django` in `INSTALLED_APPS` |
| Android | `com.transifex.txnative` (also in `gradle/libs.versions.toml`) |
| iOS | `transifex-swift`, `TransifexNative` |

Whether a public token is set comes from a tracked token file only (`transifex-token.js` or `transifex-token.ts`), never from an env file.

## Angular major

Read the `@angular/core` range in the app's `package.json`. When it names one major (`17`, `^17.3.0`, `~17.0.0`), that is the major; otherwise ask the `angular_version` question. Never read `node_modules` or a lock file.

## Source language declarations

| Framework | Declaration |
| --- | --- |
| Django | `LANGUAGE_CODE` in `settings*.py` (at most 20 files) |
| Angular | `i18n.sourceLocale` in `angular.json` |
| Rails | `config.i18n.default_locale` |
| react-intl | `defaultLocale` of `<IntlProvider>`, in the files that render it; `en` when it isn't set, react-intl's default |
| Web app | `<html lang>` in the entry HTML |

Settings files can hold secrets: find `LANGUAGE_CODE` and `transifex.native.django` with a search that returns only the matching lines, and never open a `settings*.py` whole.

Pass a declared source language to the inventory with `--source-language`. Declarations that disagree are the `source_language` question.

## Where a setup sits

Report every setup, with where it sits: `root`, `app`, `docs`, `example` (an `examples`, `example`, `samples` or `sample` folder) or `test`. Hide none.

## Folders to skip

The scripts never enter dependency folders, Python environments, tool caches or build output (`node_modules`, `vendor`, `.venv`, `build`, `dist` and the like). Read nothing there either.

## When to ask

- Two libraries in one package.
- Locale files with no library.
- Both a `.tx/config` and a GitApp config.
- A layout no row matches.

## Remote repo

When the developer names a repository that isn't the current working tree:
- Use only what the host's own tools can read. Clone or download nothing without showing the command and getting a yes; the clone isn't part of this step.
- Read at most: the root listing, the manifests listed above, `.tx/config`, the GitApp config, and one listing per locale folder. For `crowdin.yml`, which can hold a token, check only that it exists. Apply this file in short form. Count strings only in a locale file of 100 lines or fewer.
- Produce the assessment and the plan, then say: "Without a checkout I can't: check or fix strings, write setup config, push or pull. Clone the repo and open it here for those steps."
