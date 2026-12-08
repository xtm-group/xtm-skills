# Sync failures

What to do when a step of file-sync.md, push-source.md, after-a-push.md, pull-translations.md, common-steps.md, push-translations.md or pull-source.md fails, and how to name a file left out. Every case writes nothing for what failed, and file-sync.md's clean-up rule still applies.

- **A `sync_files.py` result with `error`:** name the error and its fields in one line, say the fix below, run `clean` and stop the operation; after a push, say the push is not confirmed.

  | `error` | Fix |
  |---|---|
  | `bad .tx/config`, `bad .tx/config value` | The developer corrects `.tx/config` at the `line`, `resource` and `field` named, those given. |
  | `parse check incomplete` | With `count`: the parse check named only \<named> of the \<count> files it didn't check: push or pull fewer files at a time. With `passed`: the check passed fewer files than the push sends with their source files: run it again with the translation files chosen and their source files in `--files`, then the fetch, once. |
  | `path refused`, `shared path` | A configured path leaves the repo, goes through a link, is a secret file, or two resources share it: the developer corrects `.tx/config`. |
  | `cannot read the file` | The developer checks that file. |
  | `unknown project`, `unknown resource`, `unknown file` | Use a project from `.tx/config`, a resource id as `fetch` returns it in `resources[].id` (`[o:org:p:web-app:r:en-json]` is `web-app.en-json`), or a file from the preview. |
  | `no organization` | The `.tx/config` headers are the legacy `<project>.<resource>` form, with no organization: the connect skill's project check offers to rewrite them as `o:<organization>:p:<project>:r:<resource>`. |
  | `not a fetch folder`, `no push preview`, `no pull preview` | Start the operation again from its fetch. |
  | `temp folder inside the repo` | The system temp folder is inside the repo: say so; nothing can be fetched safely. |
  | `bad input`, `usage` | A wrong call: correct it and run it again, once. |
- **A tool error:** the connect skill's step E, naming the operation.
- **A tool the step needs missing from the connection:** name the operation and the tool, say so, run `clean` and stop.
- **A CLI outcome** (cli-run.md step 2): file-sync.md Fetch point 2, or after-a-push.md step 1.
- **A ticket error or a stopped upload command:** after-a-push.md step 1, which says what to rerun and what to re-preview.
- **A file over the MCP size limit:** file-sync.md Fetch point 1, the size limit.
- **A file left out** (by the fetch, or in a preview's `left_out`) **or not written by `apply`:** name it with its reason (for a translation push or a source pull, its left-out line below), write or send nothing for it, and go on with the other files in the same preview: no question, suggestion, option or git or shell command about it. Stop only when every file is left out.

## Left-out lines

Fixed text: copy each line exactly, filling in only the \<placeholders>, one line per file; never reword, merge or summarize them. Nothing follows them: no suggestion, option, question or command. By the `reason` of a `left_out` entry, of `fetch` or `diff`, the line is "\<file>: \<why>, so it is left out.", with \<why>:

- `not-fetched`: "I couldn't fetch it from Transifex";
- `over-limit`: file-sync.md's size-limit line instead;
- `unsupported-format` or `no-parser`: "it is in a format I can't compare, so I can't list what this would overwrite or lose in it"; then, for a translation push, common-steps.md's Transifex editor line, once for all such files;
- `plural-missing`: "it can't be pushed yet: Transifex would reject \<n> of its plurals for \<lang> (for example \<key>)", \<n> being its `keys` and \<key> its first `sample`; with no `sample`, leave out " (for example \<key>)";
- `plural-source-plain`: "it can't be pushed yet: \<n> of its plurals translate a source string that is plain text, which Transifex refuses (for example \<key>)", \<n> being its `keys` and \<key> its first `sample`; with no `sample`, leave out " (for example \<key>)";
- `unparseable` or `file-parse`: "it doesn't parse: fix it first"; then the parse check's errors for it, when it gave any;
- `duplicate-key`: "a key appears twice in it: fix it first";
- `fetched-unparseable`: "Transifex's copy of it doesn't parse, so I can't compare it" (a source pull says pull-source.md's Transifex copy line instead);
- `unlisted-content`: "it holds values that aren't strings, such as numbers or booleans, that Transifex's copy lacks, and the pull would remove them";
- `shared-file`: "`.tx/config` maps \<langs> to this one file, so one language would overwrite another", \<langs> being its `languages`;
- `ambiguous-language`: "the `tx` CLI's push of \<lang> would also send \<other>", \<other> being the other paths of its `files`;
- `not-checked`: "it wasn't checked (\<reason>)", \<reason> being its `check_reason`;
- `yaml-unsupported`: "it is valid, but this version can't compare it";
- `not-in-project`: "\<lang> isn't a language of this project";
- `new-resource`: "it isn't in Transifex yet: push source first";
- `missing`: "it doesn't exist in the repo";
- `unsafe-path`: "its path in `.tx/config` isn't safe to use";
- `symlink`: "it is a link, which I don't follow";
- `no-lang`: "its `file_filter` in `.tx/config` has no `<lang>`";
- `lang-map`: "its `lang_map` in `.tx/config` can't be read";
- `symlinked-folder`: "its `file_filter` in `.tx/config` goes through a linked folder, which I don't follow";
- `no-source-file`: "`.tx/config` gives it no source file";
- any other code: the code itself.
