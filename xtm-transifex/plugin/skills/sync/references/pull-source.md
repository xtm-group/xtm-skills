# Pull source

Read file-sync.md and common-steps.md first.

## Steps

1. **Setup, connection and route.** common-steps.md step 1.
2. **Reads and parse check.** common-steps.md steps 2 and 3, on the source files.
3. **Fetch.** Run the Fetch steps with `--op pull_source [--resources <ids>]`: it fetches Transifex's source files only.
4. **Compare.** Run `sync_files.py diff --fetch <folder> --op pull_source`.
5. **Preview.** For the files left out, read errors.md for their left-out lines. With `nothing: true`, show the files left out with their lines first, when there are any, then the nothing-to-pull line, run `clean` and stop. Otherwise show one preview in file-sync.md's Previews format, with the first line "Pull source from Transifex project **\<org>/\<project>**", with one line per source file: its counts of strings added (`added`), changed and removed (the keys in `replaced` and `dropped`), and under it the keys of `replaced` as `<key>: "<local>" → "<Transifex>"` and the keys of `dropped` as `removed: <key>, …`; added keys go on one `added:` line. Then the notes that apply:
   - the push-first line, when `warning.count` is above 0;
   - for a file with `notes` above 0, the notes line;
   - each file left out (`left_out` of the fetch and the diff) with its left-out line, and `fetched-unparseable` with the Transifex-copy line.

   A file left out never stops the preview: say its left-out line exactly as errors.md gives it, with no suggestion, option, question or git or shell command after it, and go on with the other files; stop only when every file is left out.

   Then ask "Write \<N> files? yes / no" ("Write 1 file? yes / no" for one) (rule 1), N being the files in `files`. On "details", `sync_files.py diff --fetch <folder> --op pull_source --page <n> [--file <path>]` lists every changed line, and with `--warning` the replaced and removed strings with both texts; the question stands.
   - **Yes:** read pull-translations.md and run its step 5's yes, `apply` included, with this file's step 4 in place of its step 4. The report states only what `apply` returned: the files `written` or `created`, and each file `skipped` with its reason. Say nothing about any other file or its strings, local or in Transifex.
   - **Anything else:** say "No file was written." and run `clean`. A later yes approves nothing (rule 1): start again from step 3, with a new preview and its own yes.
6. End with the next-step or hand-off line of file-sync.md's Start and what stays, and stop.

## Wording

Each line below is fixed text: copy it exactly, filling in only the \<placeholders>, never reworded or replaced by a heading.

- Push first: "To keep your local text instead, push source first."
- Notes: "\<file>: the pull replaces or removes the local developer notes of \<n> strings." \<n> is its `notes`; for 1: "\<file>: the pull replaces or removes the local developer notes of 1 string."
- Transifex copy: "Transifex's copy of \<file> doesn't parse, so it is left out and the local file is kept."
- Nothing to pull: "Nothing to pull: the source files I compared already match Transifex."
