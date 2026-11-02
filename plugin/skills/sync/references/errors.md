# Sync failures

What to do when a step of file-sync.md, push-source.md, after-a-push.md or pull-translations.md fails. Every case writes nothing for what failed, and file-sync.md's clean-up rule still applies.

- **A `sync_files.py` result with `error`:** name the error and its fields in one line, say the fix below, run `clean` and stop the operation; after a push, say the push is not confirmed.

  | `error` | Fix |
  |---|---|
  | `bad .tx/config`, `bad .tx/config value` | The developer corrects `.tx/config` (the `resource` and `field` named). |
  | `path refused`, `shared path` | A configured path leaves the repo, goes through a link, is a secret file, or two resources share it: the developer corrects `.tx/config`. |
  | `cannot read the file` | The developer checks that file. |
  | `unknown project`, `unknown resource`, `unknown file` | Use a project from `.tx/config`, a resource id as `fetch` returns it in `resources[].id` (`[o:org:p:web-app:r:en-json]` is `web-app.en-json`), or a file from the preview. |
  | `no organization` | The `.tx/config` headers are the legacy `<project>.<resource>` form, with no organization: the connect skill's project check offers to rewrite them as `o:<organization>:p:<project>:r:<resource>`. |
  | `not a fetch folder`, `no push preview`, `no pull preview` | Start the operation again from its fetch. |
  | `temp folder inside the repo` | The system temp folder is inside the repo: say so; nothing can be fetched safely. |
  | `bad input`, `usage` | A wrong call: correct it and run it again, once. |
- **A tool error:** the connect skill's step E, naming the operation.
- **A CLI outcome** (cli-run.md step 2): file-sync.md Fetch point 2, or after-a-push.md step 1.
- **A ticket error or a stopped upload command:** after-a-push.md step 1, which says what to rerun and what to re-preview.
- **A file over the MCP size limit:** file-sync.md Fetch point 1, the size limit.
- **A file left out** (by the fetch, or in a preview's `left_out`) **or not written by `apply`:** name it with its reason, and write or send nothing for it.
