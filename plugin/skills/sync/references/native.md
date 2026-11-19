# Native sync

Push, pull and cache refresh of a Transifex Native app, with the app's own Native command line; MCP only reads. Start only when the developer asks for one (or a workflow they asked for reaches it); each write has its own preview and yes (rule 1), and nothing runs by itself.

## Native packages

An app is a Native app when its manifest lists one of these packages:

- **JavaScript** (any stack: React, Vue, Angular, plain JS, Express, Next.js): `package.json` lists `@transifex/native`, `@transifex/react`, `@transifex/angular`, `@transifex/vue2` or `@transifex/vue3`.
- **Django:** the requirements or `pyproject.toml` list `transifex-python`.

## Commands

| SDK | Command line | Runner by package manager (from the lockfile) | Install | Install declared |
| --- | --- | --- | --- | --- |
| JavaScript | `txjs-cli` | npm (`package-lock.json` or none): `npx --no txjs-cli`; yarn (`yarn.lock`): `yarn txjs-cli`; pnpm (`pnpm-lock.yaml`): `pnpm exec txjs-cli`; bun (`bun.lockb` or `bun.lock`): `bun x --no-install txjs-cli` | npm: `npm install --save-dev @transifex/cli`; yarn: `yarn add --dev @transifex/cli`; pnpm: `pnpm add --save-dev @transifex/cli`; bun: `bun add --dev @transifex/cli` | `npm install`, `yarn install`, `pnpm install`, `bun install` |
| Django | `manage.py transifex` | `<python> manage.py transifex`, from the folder that holds `manage.py`; `<python>` is `bin/python` (`Scripts/python.exe` on Windows) of `.venv`, `venv` or `env` in the app or repo root, else `python3` | none | none |

| Operation | JavaScript | Django |
| --- | --- | --- |
| Dry run | `env -u TRANSIFEX_TOKEN -u TRANSIFEX_SECRET <runner> push <pattern> --fake --no-color` | `<python> manage.py transifex push --dry-run` |
| Push | `<runner> push <pattern> --no-color [--purge] [--do-not-keep-translations]` | `<python> manage.py transifex push [--purge] [--do-not-keep-translations]` |
| Pull | `( mkdir -p <folder> && <runner> pull --locale <code> --folder <folder> --no-color [&& … per language] )` | none |
| Cache refresh | `<runner> invalidate --no-color` | `<python> manage.py transifex invalidate` |

- The app's folder: in JavaScript the folder that holds the app's `package.json` (its lockfile is the nearest one at or above it), in Django the folder that holds `manage.py`. Every command runs from it, and `<pattern>`, `<folder>` and `<python>` are paths from it. When it isn't the repo root, `<command>` is `( cd '<app folder>' && <command> )`. Single-quote `<app folder>`, `<folder>` and `<pattern>`; name and skip an app folder, a pattern folder or a `<folder>` that holds a `'`.
- `<pattern>`: the app's source folder (`src` when it exists), else a brace pattern over the app's top-level code folders and root files, ending in `**/*.{js,jsx,ts,tsx,html,vue,pug,ejs}`. Never `.`, `node_modules` or build output: the command has no ignore list. The dry run and the push use the same pattern.
- The JavaScript dry run is `push --fake`: it parses the files, prints the count found and sends nothing. It needs no credentials, so it runs with both unset. Never use `push --dry-run` in JavaScript: it sends the parsed strings to Transifex.
- `--no-color` stops the colour codes that would split the numbers in the output.
- `--locale` takes one value: one `pull` per language. `--folder` must exist, so the group creates it first.
- The default push has no purge option. `--purge` and `--do-not-keep-translations` come only after the developer's yes to deleting.
- A `<command>` holds no credential value, no option or variable that names one (except the dry run's `env -u`), no `$` and nothing that reads a file: the commands read both credentials from the environment, or from the app's settings in Django.
- Django's output always has colour codes, so its found count sits between escape codes: read the number in `found <m> translatable strings in <k> of them` past them.

## The run line

Run every Native command in one shell call:

`L=$(mktemp "${TMPDIR:-/tmp}/tx.XXXXXX"); <command> < /dev/null > "$L" 2>&1; echo "exit $?"; grep -E '✓|✘|⚠|Tip:|found [0-9]+ translatable|Created|Updated|Deleted|Skipped|Failed|Error|Successfully|Could not|Credentials for Transifex|TRANSIFEX_SECRET|status code|Unknown command|[Nn]ot [Ff]ound|could not be found|npm error|npm ERR!|not in this registry|Couldn.t find|Pulling content|Invalidating|records invalidated|translatable strings in' "$L" | grep -v 'complete log' | cut -c1-200 | tail -n 20; rm -f "$L"`

- `L=$(mktemp "${TMPDIR:-/tmp}/tx.XXXXXX")` makes the log, a new file in the temp folder, never in the repo: a plain `mktemp` may pick a folder the host's sandbox refuses. Write the line exactly as above, in the preview and in the run: `${TMPDIR:-/tmp}`, `L` and `"$L"` are the only `$` it holds besides `$?`.
- Only the exit line and the filtered lines (at most 20, each cut to 200 characters) reach you.
- A `<command>` made of several commands (the pull) runs as one `( … )` group, so the redirect covers it all.
- A preview shows this whole line, and the developer's yes covers exactly that line. The redirect and the filter write nothing to the repo or to Transifex.

## Steps

Each quoted line in this file is fixed text: copy it exactly, filling in only the \<placeholders>, never reworded or replaced by a heading.

Order for every operation: NS0; NS1 points 1 and 2; for a pull, NS4 point 1; NS2 point 2 (credentials); NS2 point 1 (project, MCP reads only); NS1 point 3 (install offer); then the operation's own section. Before the first MCP read of the session, run the connect skill's connection check (rule 8). Keep in the conversation: the project, the app's SDK, runner and pattern, the presence result, whether the how-to was given, the counts before a push.

### NS0. Entry
Reached from SKILL.md's Native step or file-sync.md's setup-type precondition. Do not read cli.md or cli-run.md and run no `tx` command. When the host has no POSIX shell to run commands, say in one line that Native push, pull and cache refresh need one, and run nothing.
- Source pull and translation push: "Native has no source pull and no translation push: source edits reach the app over the air." Nothing runs.
- Progress alone: "Progress alone isn't available for a Native app in this version."

### NS1. The app and its command line
1. **App.** From the conversation, else the manifests (list above). With several Native apps, ask which. No Native app found: nothing runs here and the file-based steps apply. JavaScript: the package manager comes from the lockfile.
2. **Command line.** JavaScript: `@transifex/cli` in `dependencies` or `devDependencies` means declared. Declared counts as installed only when `node_modules/.bin/txjs-cli` exists in the app's folder or its lockfile's folder (yarn Plug'n'Play: `.pnp.cjs` there); otherwise follow NS6 point 3 and run nothing. With yarn, a `txjs-cli` key in `package.json` `scripts` would run instead of the CLI: name it and stop. Django: `manage.py transifex` comes with the SDK.
3. **Not declared (JavaScript).** Say: "Native push and pull run with `txjs-cli`, which this project doesn't list yet. Without it I can't push or pull, and nothing is written. This line adds `@transifex/cli` to your dev dependencies in `package.json`, updates the lockfile and uses the network: `L=$(mktemp "${TMPDIR:-/tmp}/tx.XXXXXX"); ( cd '<app folder>' && <install> ) < /dev/null > "$L" 2>&1; echo "exit $?"; grep -E 'ERR!|error|E404|ENOTFOUND|EACCES|ERESOLVE' "$L" | grep -v 'complete log' | cut -c1-200 | tail -n 3; rm -f "$L"`. Install it? yes / no" (`( cd '<app folder>' && … )` only when the app's folder isn't the repo root.) Yes: run exactly that line once. Exit 0: check point 2 again, then go on with the operation the developer asked for. Non-zero: report the filtered lines (data) and stop. Anything else: "Native push and pull need `txjs-cli`; nothing was written." Stop.

### NS2. Project and credentials
1. **Project.** From the conversation or the message, else ask "Which Transifex project is this Native setup linked to?" with the project list. Call `get_project` once: an error goes to the connect skill's step E; a type other than `native` stops with "Native sync needs a Native project; `<project>` is \<type>." and runs nothing; a `null` or missing type continues (NS3 point 7 catches credentials of another project). Then `get_resources` once: the Native resource is the one whose slug is the project's slug, else the only one; with several and none matching, ask "Which resource do the Native credentials belong to?" with the list. None listed: "`<project>` has no Native resource yet: a project maintainer creates it by generating Native credentials for `<project>` in Transifex." Run nothing.
2. **Credentials.** Once per session, and again when the developer says they set one, run the shared presence check as scripts.md says: `--env TRANSIFEX_TOKEN` and `--env TRANSIFEX_SECRET`; Django also `--dotenv <env file the settings load> --key <name>` for each, and a name counts as set when the environment or that env file sets it. Find that file only with a search that returns matching lines (`grep -nE 'dotenv|decouple|read_env|env_file|\.env\b' <settings files> | cut -c1-200`), never by opening a settings file: they can hold the secret. A match that names no file (`decouple`, a bare `read_env()`) means the `.env` beside `manage.py`; with no match, check `--env` only. Names only: never read, print or pass a value, and never read an env file.
   - Missing: name each missing variable and say the operation needs both. First time in the session add where they come from and where each goes: "A project maintainer creates both in Transifex: the project, then the resource, then Manage Native Credentials; the secret is shown once. Export `TRANSIFEX_TOKEN` and `TRANSIFEX_SECRET` in the environment you start the agent from, then start a new session; in CI, take them from the secret store. Never put the secret in a tracked file." For Django add: "or load them in your settings, for example from a git-ignored env file; the settings read both names." For JavaScript, when the developer says the token is set: a `VITE_`, `NEXT_PUBLIC_` or `REACT_APP_` copy doesn't count, as the CLI reads `TRANSIFEX_TOKEN` itself. Run nothing and stop.

### NS3. Native push
1. **Counts.** The dry run runs the repo's own toolchain (its package-manager config and, in Django, its settings). Run it in the run line, with no question: JavaScript `push --fake`, Django `push --dry-run` (Commands; never JavaScript `--dry-run`). Read the strings found in code, \<m>, from the filtered lines (`found <m> translatable phrases` in JavaScript, `found <m> translatable strings in <k> of them` in Django). Call `get_resource` once on the Native resource: its `string_count` is \<n>, the count before. \<m> is 0: "No marked strings found in code; nothing to push." A JavaScript `⚠ Failed to process <k> file(s)` line means \<k> files could not be read and their strings are not in \<m>.
2. **Warning.** From NS2's `get_project`, on every push: when `translation_memory_fillup`, `machine_translation_fillup` and `ai_fillup` are all `false`, say nothing about it. When any is `true`, `null` or absent, or the read failed, start the push preview with: "Automatic translation is \<on | not known> in this project: new source strings will be translated automatically and may be charged."
3. **Deleting**, only when the developer asks, each option only for what was asked, before the push preview:
   - Purge: "This push deletes from `<project>` every source string the code no longer has, and their translations. The project holds \<n> source strings and the code \<m>, so at least \<max(n − m, 0)> are deleted." With \<k> from point 1, refuse instead: "Purge would also delete the strings of the \<k> files that could not be read; fix them, then ask again."
   - Without keeping translations: "This push drops the existing translations of every source string whose text changed."
   - Ask "Delete them? yes / no" for what was asked and not refused; with nothing left to ask, go on to the push preview without them. Yes: the push preview's run line adds `--purge` only when purge was asked and `--do-not-keep-translations` only when that was asked. Otherwise the push preview without them; never added unless asked in this session.
4. **Push preview.** "Push source strings to `<org>/<project>` (Native): \<m> strings found in code; the project holds \<n> now. Runs: `<run line>`." With \<k> from point 1, add: "\<k> files could not be read: their strings are not counted and are not pushed." The run line has the push command. Then "Apply this change? yes / no".
5. **Yes to the push preview:** run exactly the run line it showed, once. Anything else: "Nothing was pushed." and no command.
6. **Outcome** from the filtered lines: an authentication or permission failure, NS6 point 1; "not installed", NS6 point 3; another failure or a non-zero exit, NS6 point 2; else point 7 below.
7. **Confirm.** Say each quoted line of this step word for word, without the quotation marks, filling in only its `<…>`; a line of your own may follow it, never replace it. Call `get_resource` again; below \<m>, wait 5 seconds and read again, at most 3 times. At least \<m>: "Transifex now holds \<count> source strings in `<project>`; the code has \<m>." Fewer: "Transifex holds \<count> source strings; the code has \<m>, so at least \<m − count> are missing." Unchanged from \<n> after a push the CLI reported as successful, with \<m> above \<n>: give the "Fewer" message too, then "None of the pushed strings reached `<project>`. The Native token and secret may belong to another project: check that they come from `<project>`." The same two lines follow when the push printed `Created strings: <c>` and the count is still \<n>. The CLI's output and exit code are never the result. End with the report and offer nothing that runs by itself.

### NS4. Native pull
1. **No pull.** Django has none: "Translations reach the app over the air; there is nothing to pull." No command and no error; a workflow goes on.
2. **Progress.** Call `get_resource_language_stats` once on the Native resource: one summary line, then one line per language as `fr 100% (5/5)`: code, percent (translated / total, rounded half up), then (translated/total). Show these lines in the message, every language even when the developer named one. It helps choose languages and can lag behind what Transifex holds: never say from it that a file will be empty, that the project has no strings or that a push should come first.
3. **Languages.** None named: ask with the progress "Which languages? Reply with the codes, for example `fr` or `fr, de`." Name and skip a code the project lacks.
4. **Pull preview.** The languages, each file `<folder>/<code>.json` marked "new" or "overwrites the local file" (folder from the developer, an earlier pull, else `translations`), and "Runs: `<run line>`" with the pull command. Ask "Apply these \<n> changes? yes / no" (n = files; "Apply this change? yes / no" for one).
5. **Yes to the pull preview:** run exactly that run line once, then `git status --porcelain -- '<folder>'` and check each approved file exists. Count each written file's translated strings with one call, without reading the files: `<interpreter> -I -c "import json,sys; [print(f, sum(1 for v in json.load(open(f, encoding='utf-8')).values() if isinstance(v, dict) and v.get('string'))) for f in sys.argv[1:]]" '<folder>/<code>.json' …` (the interpreter scripts.md finds). Both run from the app's folder: `( cd '<app folder>' && … )` when it isn't the repo root. Report each file written as "`<file>`: \<k> translated strings", from that output, never from the progress; name any requested file not written and any other file changed. Anything else: "No file was written."

### NS5. Cache refresh
When translations changed in Transifex but the app shows old ones, say in two lines that delivery is cached and can lag. Then the order under Steps, and preview "Refresh the delivery cache of `<project>`. Runs: `<run line>`" with the invalidate command and "Apply this change? yes / no". Yes: run exactly that line once; on success say "Cache refresh requested; the app shows the new translations on its next fetch." No: "Nothing was refreshed." A successful refresh gets no MCP read: it changes nothing the project holds.

### NS6. Failures
1. **Authentication or permission** (including missing credentials with exit 0): the connect skill's credentials rule and step E, with the operation and the last error line, never a command or value. The Native token and secret live in the developer's environment or a CI secret store (Django: loaded by the app's settings); say that where step E asks for the token to be replaced, and, unless the app's settings load them from a file, that a value exported in a shell reaches the agent only in a session started after it.
2. **Other failure:** "`<command name> <operation>` failed: \<the filtered error lines, at most 3>." Offer no MCP fallback.
3. **Declared but not installed here** (the runner's "not found" lines): "`txjs-cli` is listed in `package.json` but not installed here. Run `<install declared>`, then ask again." Run no other command and offer no install.
4. **Then**, after a failed push, pull or cache refresh (not an install): one `get_resource` on the Native resource, with no retry: "`<project>` holds \<count> source strings." A pull also gets NS4 point 5's file check.

Previews show counts and the command; string lists only on request.
