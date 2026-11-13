# Pull translations and progress

Run them after file-sync.md's start rules and preconditions; a pull also uses its fetch.

## Pull translations

1. **Preconditions.** Run file-sync.md's Preconditions and scope steps 1 to 5.
2. **Progress.** Run `sync_files.py progress` with `{"stats": <the stats of precondition 5, as passed to `fetch`>}` on stdin. Show its whole `summary` first, word for word, every language in it even when the developer named some (such as `de 38% (3/8), fr 100% (8/8)`), as one line. Give each language's `translated`, `reviewed` and `total` strings only when the developer asks for them. A requested language the project doesn't have: say so; nothing is fetched or written for it.
3. **Languages.**
   - Named: run the fetch for them at once with no question, and show the progress, then the pull preview (step 5), in one message.
   - None named: in the same message as the progress, ask which languages ("Reply with the codes, for example `ja` or `ja, es`"). Run the fetch on the reply, with no second question.
   - Every requested language left out by the fetch (no translations yet, below `minimum_perc`): this overrides file-sync.md's fetch stop for "every file left out"; go to step 6.
4. **Compare.** Run `sync_files.py diff --fetch <folder> --op pull_translations`.
5. **Preview.** With `nothing: true`, go to step 6. Otherwise show one preview in file-sync.md's Previews format, with the first line "Pull translations from Transifex project **\<org>/\<project>**", with one line per file the pull writes or creates, `<file> (<lang>)`: its `replaced`, `added` and `dropped` counts ("new file, \<n> strings" for a file it creates), and under it only the lines that replace or drop local text, as `<key>: "<local>" → "<Transifex>"` and `removed: <key>, …`; added keys are counted, never listed. Then the notes that apply:
   - the untranslated line, for a file with `untranslated` above 0;
   - each file in `whole`, with the whole-file line;
   - the languages and files the fetch left out and why, and each file in the diff's `left_out` (`not-fetched`: a language `tx pull` skipped, or a rejected download).

   The one way to keep local text is leaving that file out (Anything else below). Then ask "Write \<N> files? yes / no" ("Write 1 file? yes / no" for one) (rule 1). On "details", `sync_files.py diff --fetch <folder> --op pull_translations --page <n> [--file <path>]` shows every changed line; the question stands.
   - **Yes:** run `sync_files.py apply --fetch <folder>` on both paths. It writes the files fetched for the preview and nothing else; never run `tx pull` into the repo. Report per file from `written`, `created` and `skipped`. Name every approved file not written with its reason (`write-failed`: the file couldn't be written). For `changed-since-preview`, the file changed after the preview: write nothing for it, run step 4 again, and show a new preview and ask for a new yes before `apply --fetch <folder> --files <path>`. Then run `clean`; `{"removed": null}` means `apply` already removed the folder: say nothing about it.
   - **Anything else:** say "No file was written." and run `clean`. A later yes approves nothing (rule 1): run the fetch again, then show a new preview and wait for its own yes. The pull writes whole files, so a request to keep some local strings is offered as leaving that file out (`apply --fetch <folder> --files <the others>`, after a new preview and yes); never edit a locale file by hand.
6. **Nothing to pull.** Show step 2's `progress` summary and lines, run first when the fetch left every language out, and each file in the diff's `left_out`, say that nothing would change, write nothing, and run `clean` when a fetch folder exists.

## Progress only

When the developer asks only for progress or status: run file-sync.md's Preconditions and scope steps 1 to 3 and 5, with no route (none is needed) and without precondition 5's `get_resources` read, then Pull translations step 2, summary first. With no route, precondition 5's `minimum_perc` condition doesn't apply: the stats are read per resource only when the developer named some of the resources. Fetch nothing, run no `sync_files.py` command but `progress`, write nothing in the repo or Transifex, and offer no pull: end after the progress lines, with no next-step line; this overrides the next-step line of file-sync.md's Start and what stays.

## Wording

Each line below is fixed text: copy it exactly, filling in only the \<placeholders>, never reworded or replaced by a heading.

- Untranslated: "\<file> (\<lang>): \<untranslated> strings have no translation in Transifex yet, so the pull would write the source text for them." For 1: "\<file> (\<lang>): 1 string has no translation in Transifex yet, so the pull would write the source text for it."
- Whole file: "\<file> is written whole (\<reason>), without a per-string comparison."
