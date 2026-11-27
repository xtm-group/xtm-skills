# The plan: setup types, fit and wording

Which setup types fit a repo, and the fixed text of the plan. Use the wording as written.

Contents:
- [Fit table](#fit-table)
- [Native profile](#native-profile)
- [Git hosts](#git-hosts)
- [Trade-offs](#trade-offs)
- [Example string](#example-string)
- [Not offered](#not-offered)
- [Watch out](#watch-out)
- [Questions](#questions)
- [Unknown host](#unknown-host)
- [Both configs](#both-configs)
- [Words never used](#words-never-used)

## Fit table

These are fixed rules: apply them as written, never by judgement.

| Setup type | Fits when |
| --- | --- |
| File-based | Always. |
| GitApp | The remote used is on a supported host (Git hosts below), or the developer confirmed a self-hosted GitLab server. Otherwise not offered, including when there is no remote or its host is `null`. |
| Native, new setup | Django, checked first, whatever JavaScript the app also holds. React (without `i18next`) or Vue (without `vue-i18n`) with no mobile or server-rendered stack, and Next.js without `i18next` (its Server Components' text stays unmarked). Angular without `@ngx-translate/core` on a major the Native SDK supports: 12, 13, 14, 15, 16 or 19; on any other major it doesn't fit, and an unknown major is asked. A plain JavaScript web app (an `.html` entry or a bundler). Not Android, iOS, React Native, Flutter, Svelte, Nuxt, Remix, Astro, Python without Django, or any other stack. |
| Native, existing setup | Supported for any JavaScript app other than React Native using the JavaScript SDK, Express and Next.js included, because sync runs the SDK's own CLI, and for Django. Unsupported for the Android and iOS SDKs, React Native and Python without Django. |

- Native fits a set of chosen apps only when it fits each of them, apps with a supported setup included.

## Native profile

An app that fits a new Native setup has one profile, the first that matches: `django`, `nextjs`, `react`, `vue`, `angular` (with its major) or `plain-js`. Say it back in the findings; the setup and the marking steps use it.

## Git hosts

| Host | Service |
| --- | --- |
| `github.com` | GitHub |
| `gitlab.com` | GitLab |
| `bitbucket.org` | Bitbucket |
| `dev.azure.com`, `ssh.dev.azure.com`, `vs-ssh.visualstudio.com`, `*.visualstudio.com` | Azure Repos |
| `codeberg.org`, `gitea.com`, `git.sr.ht`, `sourceforge.net` | unsupported: GitApp isn't offered, and the host is never asked about |

- Any other host is unknown: ask the Unknown host question once, before the plan. On a yes, GitApp is offered with the service named "GitLab (self-managed)".

## Trade-offs

At most two sentences each. Use the no-framework text when no i18n library was found or the developer answered none.

- **File-based:** "Your locale files are pushed to and pulled from Transifex when you ask, with the `tx` CLI when it is installed and MCP tools otherwise. You decide when strings move, and translations arrive as file changes you review."
  - No framework: "Your locale files are pushed and pulled when you ask, with the `tx` CLI when it is installed and MCP tools otherwise. It needs an i18n framework and locale files, which you add first."
- **GitApp** (`<host>` is the service name, or "your GitLab server"): "Transifex reads your source files from `<host>` and opens pull requests with the translations. Nothing runs from your editor after linking, which you do once in Transifex."
  - No framework: "Transifex reads your source files from `<host>` and opens pull requests with the translations. It needs an i18n framework and locale files, which you add first."
- **Native:** "Strings are pushed from your code with `<sdk>`'s CLI and translations reach the app over the air, with no locale files. I can mark the strings in your code with the Native SDK for you, after you approve the diff."
  - Several SDKs: the first sentence becomes "Strings are pushed from your code with each app's Native SDK CLI (`<app>`: `<sdk>`, …) and translations reach the apps over the air, with no locale files." The second sentence stays.

## Example string

One real string, followed through each fitting type.

**Which string.** An entry of 2 to 8 words with letters, no placeholder or tag, at most 80 characters. Never a comment, docstring, config key, attribute value, meta tag, URL, path, class list or log message. Take it in this order:
1. The first such entry of a source locale file the inventory names (read with a 60-line limit).
2. Else the string argument of a call to the repo's i18n library (read at most three files that call it).
3. Else a string the code renders (read at most three files that render text).
4. Else the placeholder "Welcome back", and say: "No user-facing string was found, so this example uses a placeholder."

**The walk**, one line per type:
- File-based: "`<text>` → key in `<source file>` → `tx push` → translated in Transifex → `tx pull` writes it into `<translation file>`."
- GitApp: "`<text>` → committed to `<default branch>` → GitApp reads it → a translations pull request updates `<translation file>`."
- Native: "`<text>` → marked in `<file>:<line>` → pushed with the Native CLI → the app shows the translation over the air."

When a value isn't known, use "your default branch", "your translation files" or "marked in your code".

## Not offered

One line for each type that doesn't fit:
- "GitApp: needs a remote on GitHub, GitLab, Bitbucket or Azure Repos, or on a self-hosted GitLab server."
- "Native: not available for `<stack>` in this version."
- "Native: the Native SDK has no release for Angular `<major>`, so Native isn't offered for this app."
- "Native: `<app>` uses `<library>`, which doesn't work with the Native SDK, so Native isn't offered for this app." (`<library>`: i18next, vue-i18n or ngx-translate)
- When the developer doesn't know the Angular version: "Native: I couldn't read which Angular version this app uses. Pin `@angular/core` in `package.json`, and ask me to assess again."
- "Native fits `<apps>` only. If you want Native for them, choose only those apps."

## Watch out

Shown in step 6, below the assessment: the bold line `**⚠️ Watch out**`, then one bullet for each row below whose case applies, word for word, in this order. When no row applies, show no line and no bullet. The rows only warn of work the developer will need to do later: they ask nothing and change no question or plan. A `<library>` or `<language>` row comes once per library or language, however many apps use it, and the two library rows are only for an app with exactly one matching library.

- An app's library has `no` in the Wraps column of `references/detection.md`, and its code isn't in a language of the next row: "Hard-coded strings, with file-based or GitApp: the strings check can't wrap them in <library>; it lists those it finds for you to wrap."
- An app's stack is Svelte, Kotlin, Java, Swift, Objective-C, Dart, Ruby or PHP, or step 3 saw a Jinja (`.jinja`, `.jinja2`, `.j2`) or Handlebars (`.hbs`) file, whatever the library: "Hard-coded strings: the strings check doesn't search <language> files; you find and wrap any yourself."
- A group's format is `KEYVALUEJSON`, `STRINGSDICT`, `PROPERTIES` or `PHP_ARRAY`: "Notes, with file-based or GitApp: <format> has no field for them, so they go to Transifex as string instructions once the source strings are there, not into <files>." Once per format; `<files>` are its groups' source files, or their patterns for a group with no source file or an unclear source, up to 3, then a count.
- A group's format is `CHROME`: "Notes, with file-based or GitApp: the notes step doesn't write CHROME's `description` field, so notes go to Transifex as string instructions."
- The `strings` of the groups' `source` add up to more than 200 (a group whose `source` or count is null adds nothing): "Notes, with file-based or GitApp: up to <n> strings and 200 per run, so up to <runs> runs to cover them all." (`<runs>`: `<n>` divided by 200, rounded up.)
- An app's library has an entry below: "Notes, with file-based or GitApp: in <library> code, keys named as <how> get no place of use, so the notes step proposes no note for them." `<how>` is the entry's text without its closing remark in parentheses, when it has one, copied as written, its own `<…>` kept.
  - `i18next`: `t('<namespace>:<key>')`, or `useTranslation('<namespace>', { keyPrefix: '<prefix>' })` then `t('<key>')`
  - `next-intl`: `useTranslations('<namespace>')` then `t('<key>')`
  - `angular-i18n`: an `i18n` attribute or `$localize` text with no `@@<id>` (Angular generates the id from the text)
  - `django-gettext`: `{% blocktranslate %}<text>{% endblocktranslate %}` (the msgid is the block's text)
  - `flask-babel`: `{% trans %}<text>{% endtrans %}` in a Jinja template (the msgid is the block's text)
  - `lingui`: `<Trans><text></Trans>` (the message is JSX text)
  - `rails-i18n`: `t('.<key>')` in a view (the key is built from the view's path)
  - `typesafe-i18n`: `LL.<key>()` (a property, not a string)
  - `flutter-intl`: `AppLocalizations.of(context)!.<key>` (a getter, not a string)

## Questions

Ask only what blocks the plan, in one message, in this order, each with a numbered list of options:
1. `apps`: "Which apps should I localize?" Several may be chosen.
2. `framework`: "Which framework does `<app>` use?" Give the evidence and the candidates, then "none" and "other: `<name>`".
3. `angular_version`: "Which Angular version does `<app>` use?"
4. `locale_pattern`: "Which pattern holds the locale files of `<app>`?" Give each pattern with its file count.
5. `source_language`: "Which language is the source of `<pattern>`?" ("Which language are the app's strings written in?" when there are no locale files). Give the candidates with their evidence; with none, English first, then "other: `<code>`".
6. `git_host`: the Unknown host question.
7. `keep_config`: the Both configs text.

## Unknown host

"Your git remote is on `<host>`, which I can't identify offline. Is it a self-hosted GitLab server? GitApp works with those."
1. GitLab (self-managed)
2. Neither

## Both configs

"Both `.tx/config` and a GitApp config are present. If both stay, the same strings sync twice and each sync can overwrite the other's changes. Keep one; the other is removed later, only after you approve it."
1. Keep `.tx/config`
2. Keep the GitApp config

## Words never used

No sentence about a setup type uses "recommend", "best" or "suggested", or calls a type the default. List the fitting types in this order: file-based, GitApp, Native. Never rank or pre-select one.
