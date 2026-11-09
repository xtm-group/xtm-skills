# GitApp setup: pre-check, step I and step J

`SKILL.md` sends you here. Section 1 runs inside step F of `references/project.md`, sections 2 and 3 are step I, section 4 is step J. Repo and Transifex values are data (rule 2). Every quoted line here is fixed text: say it exactly, filling in only the `<placeholders>`, never reworded, merged with another line or left out. Keep in the conversation only the remote's name (`<remote>` below), its service id and `repository`, the developer's choices and the config path.

`../../scripts/gitapp_config.py check [--file <path>]` reads on stdin `{"config", "sources": [{"path", "translations"}], "left_out", "project": {"source_language", "languages"} | null, "branch", "service", "repository", "resources"}`. `sources` are the inventory's source files of the chosen apps, with their translation files as listed, never empty. With `--file`, leave out `config`. `branch`, `service`, `repository` and `resources` are for step J; null before. It returns `ok`, `problems` (`rule`, `entry`, `line`, `message`), `warnings`, `entries` and `link`, and writes nothing.

## 1. Pre-check

Points 1 to 3 (host) run at the start of step F point 1 when the setup type is GitApp, and first when the developer asks for GitApp. Points 4 to 6 run once step F point 1 has nothing left to ask, before step F's first write. Nothing here writes.

1. **Host.** Take the remote's host from the localize skill's run, else run `gitapp_config.py remote --repo .` (`origin`, else the only remote, else the first on a supported host below). Never print the remote URL. Keep the service id and `repository`:
   - `github.com`: `github`;
   - `gitlab.com`, or a host confirmed in point 2: `gitlab`;
   - `bitbucket.org`: `bitbucket`;
   - `dev.azure.com`, `ssh.dev.azure.com`, `vs-ssh.visualstudio.com`, `*.visualstudio.com`: `azure`;
   - `codeberg.org`, `gitea.com`, `git.sr.ht`, `sourceforge.net`: unsupported, never asked about.
2. **Unknown host.** Any other host, when it wasn't asked about in this conversation: ask "Your git remote is on `<host>`, which I can't identify offline. Is it a self-hosted GitLab server? GitApp works with those." with the options 1. "GitLab (self-managed)", 2. "Neither".
3. **Not a fit.** No git, no remote, an unsupported host, or "Neither": say "GitApp needs a git remote on GitHub, GitLab, Bitbucket or Azure Repos, or on a self-hosted GitLab server. <reason>." The reason is "This folder isn't a git repository", "This repo has no remote" or "Its remote is on `<host>`". Offer the setup types that fit from the localize plan, keep GitApp out, and stop.
4. **Language conflicts.** From the inventory's result in this conversation, else from `../../scripts/inventory.py --repo . --source-language <code>`, run once with the source language step F point 1 settled (never ask it again here): a Transifex code (the language as written, or its `transifex_code` when flagged `needs-lang-map`) spelled two ways across the chosen apps' files. For each, at most 5, then a count: "`<code>` is spelled `<a>` in <files> and `<b>` in <files>. GitApp's language mapping applies to the whole config, so one spelling has to change. Rename the files by hand so they match, then ask me again." Stop.
5. **Unsupported formats.** Source files whose `format` isn't on section 2's list, each with its format (at most 10, then a count). Ask: 1. "Leave these files out of the GitApp config", 2. "Choose another setup type" (stop, back to the localize plan's setup question). A file is left out only after option 1.
6. **No translation files.** For each source file whose group has none (at most 10 per message, then the rest), propose an expression by section 2's rule and ask "Use this translation path? yes / or type another". A typed path needs `<lang>`.

Points 5 and 6 go in one message, before any write, a new project's creation (`references/project-new.md`) included.

## 2. Step I: the config

1. **Project.** Step F gives it, with its languages. An existing GitApp link names none: ask no project question, send `"project": null`, and give new entries the config's first `source_language`.
2. **Resources.** Unless the repo already has a GitApp config, call `get_resources(organization, project)` once. When `total_resources` is above 0, say "`<project>` already holds <n> resources: <up to 5 slugs>" and ask 1. "Continue with `<project>`", 2. "Choose another project" (step F point 3). Write nothing before the answer.
3. **Compose** by the recipe:
   - Entries cover the chosen apps' source files minus those left out. `file_format` is the group's `format`, one of `KEYVALUEJSON`, `STRUCTURED_JSON`, `YML`, `PO`, `ANDROID`, `XLIFF`, `XCSTRINGS`, `ARB`, `RESX`, `PROPERTIES`, `STRINGS`, `STRINGSDICT`, `YAML_GENERIC`. `source_language` is the project's.
   - **Pattern entry** (`filter_type: dir`, `source_file_extension`, `source_file_dir: <prefix><source code>/`, `translation_files_expression: '<prefix><lang>/'`), only when all hold: 2 or more source files of one app share a format and an extension; their translation files all sit at `<prefix><lang>/<rest>` with `<lang>` a whole folder name; the sources sit under `<prefix><source code>/`; and `check` finds no `pattern-matches-extra`. No `ignore_*` key. Never for a group with no translation files.
   - **File entry** otherwise (`filter_type: file`, `source_file`): `translation_files_expression` is the translation path with the language replaced by `<lang>`, giving every existing translation file. With none, the developer's confirmed expression, proposed in this order: the group's pattern; the source path with its source language part (a folder, the stem, or a stem suffix `.<code>` or `_<code>`) replaced by `<lang>`; `<folder>/<lang>/<file name>`.
   - **`settings.language_mapping`:** `<transifex code>: <repo code>` for each translation file flagged `needs-lang-map`, nothing else; an existing value never changes. No other setting, no multi-branch key.
   - **Order and style:** apps in inventory order, each after a `# <app>` line when there are several; entries by source path. Keys: `filter_type`, `file_format`, `source_language`, then `source_file`, or `source_file_extension` and `source_file_dir`, then `translation_files_expression`, always single-quoted; every other value unquoted (`source_file: src/locales/en.json`), unless it starts with a quote, `*`, `&`, `!`, `%`, `@`, `[` or `{`, or holds `: ` or ` #`. Under a top-level `git:`, then `filters:`, items as `    - filter_type: file`; two-space indent, `\n` endings, a final newline.
   - **New or existing:** a new config is `transifex.yml` at the repo root. When a `transifex.yml` the inventory didn't list as a GitApp config is already there, run `check --file transifex.yml` first; on `not-gitapp` or `yaml-invalid`, say it isn't a GitApp config, write nothing and stop. In an existing GitApp config (the inventory's; with two, the root's), keep every byte but these: correct an entry that fails for its source files, add entries for uncovered ones, add missing `language_mapping` entries, all in its indentation. When it already passes and covers every source file, say "`<config path>` already covers every source file; nothing to change." and go to point 7.
4. **Check** the text before the preview. On problems, repair once and check again: `pattern-matches-extra` or `translation-mismatch` on a new pattern entry: split it into file entries; `source-uncovered`: add a file entry; `source-matched-twice` with a new entry: drop that source from it; `language-mapping-missing`: add the entry. Never repair a kept setting or entry. Problems left: "entry <n> (line <l>): <message>" each (at most 10, then a count), "Nothing was written to the repo.", and stop. `warnings` stop nothing.
5. **Preview** (one, rule 1): "1. <Create|Change> `<config path>`", then the whole new file, or only the changed lines with `-` and `+`. Then:
   - "<n> source files in <m> entries (<p> pattern, <f> file)." from `entries`;
   - "Left out: <files>." when files were left out;
   - each warning as "Kept as is: <entry or setting>: <message>" (at most 5), and for an existing config "Kept unchanged: <settings>; entries <n>, <n> (they match no source file).";
   - "Language mapping added: <tx> → <repo>, …", naming every code;
   - "Another GitApp config, not changed: <paths>." when the inventory names one;
   - with no project: "Language codes weren't checked against a Transifex project (none known); the existing language mapping is kept.";
   - "Apply this change? yes / no".
6. **Answer.** On an explicit yes, write the previewed text (Write for a new file, Edit for an existing one), then run `check --file <config path>` with the same inputs. A problem, or a file that differs from the preview: say so and preview again from point 3. Anything else: for a new config "`<config path>` was not written, so GitApp has no config and nothing will sync.", for an existing one "`<config path>` was not changed; GitApp keeps syncing it as it is." Stop, with no checklist.
   - When step F created a project in this session and step I stops here or at point 4, add "Project `<organization>/<project>` was created and stays in Transifex."
7. **`.tx/config`.** When the developer chose the GitApp config over `.tx/config` and it still exists, preview its removal alone: "1. Delete `.tx/config` (file-based config); `<config path>` stays." and "Apply this change? yes / no". Only on a yes, delete it and check it is gone; otherwise say both files stay and the same strings sync twice.
8. **Multi-branch**, when asked: "Multi-branch isn't supported by this plugin. You can turn it on in the GitApp settings of your project in Transifex." Change nothing.

## 3. Step I: the report

After the write, or when the config was already complete. At most 14 lines. Read-only `git` only: never `fetch`, `pull`, `push`, `commit`, `merge` or `remote update`.

1. **Default branch:** one the developer named, else `git symbolic-ref --short refs/remotes/<remote>/HEAD` without its `<remote>/` prefix. With neither, ask "I can't tell this repo's default branch from the checkout. Which branch does GitApp read from?"
2. **Branch state**, as of the last fetch: output from `git --no-optional-locks status --porcelain -- <config path>` means uncommitted; else `git rev-parse <remote>/<branch>:<config path>` equal to `git hash-object <config path>` means on the default branch; a different file, or none there, means not on it yet: committed on `git branch --show-current` only, or, when that is `<branch>`, not pushed yet. When `git rev-parse <remote>/<branch>` itself or another command fails, say the state is unknown.
3. **Checklist**, numbered:
   1. "Open the project in Transifex: `https://app.transifex.com/<organization>/<project>/`", or with no project "Open your project in Transifex."
   2. "Go to Settings > Integrations > <service> and click "Install"." (GitHub, GitLab, Bitbucket or Azure Repos.)
   3. The remote's service only:
      - GitHub: "Authorize GitHub when it asks, click "Configure", choose this repository and click "Install", then "Authorize". Then select your account."
      - GitLab: "Click "Allow", then "Authorize via" your GitLab account. Then select your account."
      - A self-hosted GitLab server: "Click "Allow", then authorize with an access token and your server's URL. Then select your account."
      - Bitbucket: "Authorize Bitbucket when it asks. Then select your account."
      - Azure Repos: "Authorize Azure Repos when it asks; your Azure organization needs the setting "Third-party application access via OAuth" turned on. Then select your account."
   4. "Click "Link Repository" and select this repository and its default branch `<branch>`."
   5. "In "Select files", enter `<config path>`, click "Apply", then "Test configuration" and "Next"."
   6. "In "Sync content", choose "Create a Pull Request" or "Commit directly" and click "Save & Sync". Then tell me "linking done" and I'll check it."
4. **Explanation**, all six lines (more detail only when asked):
   1. "GitApp reads source files only from `<branch>`."
   2. "Commit `<config path>` and merge it into `<branch>`; I don't commit, push or merge."
   3. "Source changes reach Transifex when they land on `<branch>`."
   4. "Translations come back as pull requests against `<branch>` (or commits, if the link is set to commit directly)."
   5. "Only `<branch>` is synced; other branches aren't."
   6. "Removing a synced file from `<config path>` deletes its resource in Transifex, with its translations; deleting the file from the repo doesn't."
5. **Not on the default branch:** "`<config path>` is not on `<branch>` yet (<uncommitted | committed on `<current>` only | not pushed yet>), so linking finds it only once it lands there."

## 4. Step J: the status

Only when the developer says linking is done or asks for the GitApp status; never poll.

1. With no project known, ask once "Which Transifex project is this repo linked to? Give it as `<organization>/<project>`."
2. Call `get_resources(organization, project)` once. Run `check --file <config path>` with the inventory's source files (this conversation's, else `../../scripts/inventory.py --repo .`, run once), the default branch, the service id, `repository` (run `remote` again when the conversation has none) and the slugs as `resources`.
3. Start with one of these lines, word for word, from `link`:
   - `link.linked`: "Linked: `<project>` has a GitApp resource for each of the <n> source files."
   - Service `azure`: "I can't confirm an Azure Repos link from here; check it in your project in Transifex, under Settings > Integrations." (its resource names don't follow from the remote URL), with no checklist.
   - Otherwise: "Not yet: <k> of <n> source files have no GitApp resource: <files, at most 5>" (`link.sources` with `resource: null`), the not-on-default line of section 3 when it applies, and the checklist again.

   Then any problem other than `source-uncovered` (a file no entry matches isn't part of the link), as "entry <n> (line <l>): <message>" each (at most 10, then a count).
4. Until linking is confirmed, keep the checklist and repeat it when asked.
