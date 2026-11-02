# Pull source

Read file-sync.md and common-steps.md first; common-steps.md step 1 runs before anything else, and step 1 below says the order of the rest.

## Steps

1. **Available, setup, connection and route.** common-steps.md steps 1 and 2, in that order.
2. **Reads and parse check.** common-steps.md steps 3 and 4, on the source files.
3. **Fetch.** Run the Fetch steps with `--op pull_source [--resources <ids>]`: it fetches Transifex's source files only.
4. **Compare.** Run `sync_files.py diff --fetch <folder> --op pull_source`.
5. **Preview.** For the files left out, read errors.md for their left-out lines. With `nothing: true`, show the files left out with their lines first, when there are any, then the nothing-to-pull line, run `clean` and stop. Otherwise open with the fetch line, then show one preview:
   - per source file: its count of source strings that change, and up to 20 changed lines in all with the source pull line; when `lines_more` is non-zero, end them with "and \<n> more";
   - before the question, the replace warning: the heading, then per file the keys of `replaced` and of `dropped`, each key of `dropped` marked "(removed)", then the push-source-first sentence; or, when `warning.count` is 0, the no-replace line;
   - for a file with `notes` above 0, the notes line;
   - each file left out (`left_out` of the fetch and the diff) with its left-out line, and `fetched-unparseable` with the Transifex-copy line;
   - the numbered writes: one per file in `files`, the fetched source file copied into the repo, on both paths.

   A file left out never stops the preview: say its left-out line exactly as errors.md gives it, with no suggestion, option, question or git or shell command after it, and go on with the other files; stop only when every file is left out.

   Then ask "Apply these N changes? yes / no" (rule 1), N being the numbered writes. On request, `sync_files.py diff --fetch <folder> --op pull_source --page <n> [--file <path>]` lists every changed line, and with `--warning` the replaced and removed strings with both texts; the question stands.
   - **Yes:** read pull-translations.md and run its step 5's yes, `apply` included, with this file's step 4 in place of its step 4. The report states only what `apply` returned: the files `written` or `created`, and each file `skipped` with its reason. Say nothing about any other file or its strings, local or in Transifex.
   - **Anything else:** say "No file was written." and run `clean`. A later yes approves nothing (rule 1): start again from step 3, with a new preview and its own yes.
6. End with the next-step or hand-off line of file-sync.md's Start and what stays, and stop.

## Wording

Each line below is fixed text: copy it exactly, filling in only the \<placeholders>, never reworded or replaced by a heading.

- Source pull line: `<file> · <key> · added | changed | removed · "<local>" → "<Transifex>"`, with `(none)` in place of the local text of an added key and of the Transifex text of a removed one.
- Replace warning heading: "Pulling source would replace or remove these local source strings:"; per file its keys, a key Transifex doesn't hold marked "(removed)"; then "Push source first to keep your text: it sends it to Transifex, which keeps its own text only for strings edited in its editor unless you approve replacing them there." None: "No local source string would be replaced or removed."
- Notes: "\<file>: the pull replaces or removes the local developer notes of \<n> strings." \<n> is its `notes`; for 1: "\<file>: the pull replaces or removes the local developer notes of 1 string."
- Transifex copy: "Transifex's copy of \<file> doesn't parse, so it is left out and the local file is kept."
- Nothing to pull: "Nothing to pull: the source files I compared already match Transifex."
