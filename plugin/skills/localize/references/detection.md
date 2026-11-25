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
- [Remote repo](#remote-repo)

## Apps and workspaces

An app is a folder with an app marker and a localization signal. A repo with no localization signal anywhere and no workspace is one app: the root, or the folder holding its single app marker.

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

"Wraps" says whether the strings check can wrap hard-coded strings for that library. "Uses found" says whether the notes step finds where a key is used: `yes`, or `partly` or `no` with how the code names the keys it misses.

| Dependency or file | Library | Wraps | Uses found |
| --- | --- | --- | --- |
| `i18next`, `react-i18next`, `next-i18next`, `i18next-*` (`i18next-icu` means ICU messages) | `i18next` | yes | partly: `t('<namespace>:<key>')`, or `useTranslation('<namespace>', { keyPrefix: '<prefix>' })` then `t('<key>')` |
| `react-intl`, `@formatjs/intl` | `react-intl` | yes | yes |
| `vue-i18n` | `vue-i18n` | yes | yes |
| `@angular/localize` | `angular-i18n` | yes | partly: an `i18n` attribute or `$localize` text with no `@@<id>`, whose id Angular generates from the text |
| Django with `USE_I18N`, `LocaleMiddleware` or `locale/*/LC_MESSAGES/*.po` | `django-gettext` | yes | partly: `{% blocktranslate %}<text>{% endblocktranslate %}`, whose msgid is the block's text, not a quoted string |
| `@ngx-translate/core` | `ngx-translate` | no | yes |
| `@lingui/*` | `lingui` | no | partly: `<Trans><text></Trans>`, whose message is JSX text, not a quoted string |
| `svelte-i18n` | `svelte-i18n` | no | yes |
| `next-intl` | `next-intl` | no | partly: `useTranslations('<namespace>')` then `t('<key>')` |
| `typesafe-i18n` | `typesafe-i18n` | no | no: `LL.<key>()`, a property, not a string |
| `node-polyglot` | `polyglot` | no | yes |
| `flask-babel` (it also covers `babel` and `gettext` in the same app) | `flask-babel` | no | partly: `{% trans %}<text>{% endtrans %}` in a Jinja template, whose msgid is the block's text, not a quoted string |
| `babel`, `gettext` alone | `babel`, `gettext` | no | yes |
| `res/values*/strings*.xml` | `android-resources` | no | yes |
| `*.lproj/*.strings`, `*.stringsdict`, `*.xcstrings` | `apple-strings` | no | yes |
| `config/locales/*.yml` in a Rails app | `rails-i18n` | no | partly: `t('.<key>')` in a view, the key built from the view's path |
| `symfony/translation` in `composer.json` | `symfony-translation` | no | yes |
| `flutter_localizations`, `l10n.yaml` or `.arb` files (`intl` alone is not enough) | `flutter-intl` | no | no: `AppLocalizations.of(context)!.<key>`, a getter, not a string |
| `.pot` or `.po` under `languages/`, `load_theme_textdomain` | WordPress gettext | no | yes |

When an app's dependencies match no row, or several, never assume a library: say what was found in the `framework` question (step 7 says when).

## Sign-in libraries

A dependency that gives the app a sign-in, for the assessment's Watch out table: `next-auth`, `@auth/*`, `better-auth`, `@clerk/*`, `@auth0/*`, `@supabase/*`, `passport` (npm); `devise`, `omniauth` (Gemfile); `django-allauth`, `flask-login` (Python).

## Locale files

- The inventory script finds the locale files with its built-in globs, the usual locale paths of each library above at any depth, plus any `--glob` given.
- Pass `--glob` only for a layout those globs miss, in `.tx/config` `file_filter` form: `<lang>` where the language goes, `*` for one name part, `**` for any folders (`public/locales/<lang>/*.json`).
- When a glob could match two formats, one sample file tells them apart: a JSON whose leaves are objects with a `string` key is structured JSON, and a YAML rooted at one language key is Rails YAML. Use this only to choose a glob; the inventory decides the format.

## Declared configuration first

- A `.tx/config` or a GitApp config drives the groups; the inventory step says which configs to pass.
- Read a `.tx/config` for its section names only, `[o:<org>:p:<project>:r:<resource>]`, with the reading rule's `tx_config.py read` (its path for one below the root): they name the linked project.
  - A legacy section, `[<project>.<resource>]`, names the project but no organization. Report it as linked, and say that push and pull fail until the header has the `o:<org>:p:<project>:r:<resource>` form: connect offers that rewrite, or `tx migrate` makes it.
  - A `.tx/config` with no resource section, only `[main]` as `tx init` writes it, is no setup: the repo isn't linked.
- A GitApp config can have any file name; only one the script confirms (step 3) is a GitApp config.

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
| Django | `LANGUAGE_CODE` in `settings*.py` (at most 20 files); `en-us` when it isn't set, Django's default |
| Angular | `i18n.sourceLocale` in `angular.json` |
| Rails | `config.i18n.default_locale` |
| react-intl | `defaultLocale` of `<IntlProvider>`, in the files that render it; `en` when it isn't set, react-intl's default |
| Web app | `<html lang>` in the entry HTML |

Settings and build files can hold secrets: find `LANGUAGE_CODE` and `transifex.native.django` in `settings*.py`, `com.android.`, `apply false` and `com.transifex.txnative` in `build.gradle*`, and `include` in `settings.gradle*`, with a search that returns only the matching lines; never open those files whole. In a `Gemfile`, `Podfile` or `requirements*.txt`, search for the packages the tables above name instead of reading it: a `source` or `--index-url` line can hold a token.

Pass a declared source language to the inventory with `--source-language`; when declarations disagree, pass none.

## Where a setup sits

Report every setup, with where it sits: `root`, `app`, `docs`, `example` (an `examples`, `example`, `samples` or `sample` folder) or `test`. Hide none.

## Folders to skip

The scripts never enter dependency folders, Python environments, tool caches or build output (`node_modules`, `vendor`, `.venv`, `build`, `dist` and the like). Read nothing there either.

## Remote repo

When the developer names a repository that isn't the current working tree:
- Use only what the host's own tools can read. Clone or download nothing without showing the command and getting a yes; the clone isn't part of this step.
- Read at most: the root listing, the manifests listed above, `.tx/config` (only with the reading rule's `tx_config.py read`, on a local copy, so never without a checkout), the GitApp config, and one listing per locale folder. Apply this file in short form. Count strings only in a locale file of 100 lines or fewer.
- Produce the assessment and the plan, then say: "Without a checkout I can't: check or fix strings, write setup config, push or pull. Clone the repo and open it here for those steps."
