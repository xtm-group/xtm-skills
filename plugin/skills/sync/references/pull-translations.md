# Pull translations and progress

Run them after file-sync.md's start rules and preconditions; a pull also uses its fetch.

## Pull translations

1. **Preconditions.** Run file-sync.md's Preconditions and scope steps 1 to 5.
2. **Progress.** Run `sync_files.py progress` with `{"stats": <the stats of precondition 5, as passed to `fetch`>}` on stdin. Show its whole `summary` first, word for word, every language in it even when the developer named some (such as `de 38% (3/8), fr 100% (8/8)`), then one line per language with its `translated`, `reviewed` and `total` strings, as given. A requested language the project doesn't have: say so; nothing is fetched or written for it.
3. **Languages.**
   - Named: run the fetch for them at once with no question, and show the progress, then the pull preview (step 5), in one message.
   - None named: in the same message as the progress, ask which languages ("Reply with the codes, for example `ja` or `ja, es`"), and say that their files are then fetched into a temporary folder outside the repo to build the preview, and that nothing in the repo changes before the preview's yes. Run the fetch on the reply, with no second question.
   - Every requested language left out by the fetch (no translations yet, below `minimum_perc`): this overrides file-sync.md's fetch stop for "every file left out"; go to step 6.
4. **Compare.** Run `sync_files.py diff --fetch <folder> --op pull_translations`.
5. **Preview.** With `nothing: true`, go to step 6. Otherwise open with the fetch line, then show, as one numbered write per file:
   - per language, the files the pull writes or creates, each with the count of strings it changes (replaced, added or dropped);
   - under the pull heading, up to 20 changed lines in all with the local and the Transifex text, keys only local (which the pull drops) and only in Transifex (which it adds) included;
   - for a file with `untranslated` above 0, the untranslated line, and those lines (`untranslated: true`) marked "(same as the source text)";
   - each file in `whole` with its reason, written whole without a per-string comparison;
   - the languages and files the fetch left out and why, and each file in the diff's `left_out` (`not-fetched`: a language `tx pull` skipped, or a rejected download).

   The preview holds these items alone: its changed lines already show each local text the pull replaces, and the one way to keep local text is leaving that file out (Anything else below). Then ask "Apply these N changes? yes / no" (rule 1). On request, `sync_files.py diff --fetch <folder> --op pull_translations --page <n> [--file <path>]` shows every changed line; the question stands.
   - **Yes:** run `sync_files.py apply --fetch <folder>` on both paths. It writes the files fetched for the preview and nothing else; never run `tx pull` into the repo. Report per file from `written`, `created` and `skipped`. Name every approved file not written with its reason (`write-failed`: the file couldn't be written). For `changed-since-preview`, the file changed after the preview: write nothing for it, run step 4 again, and show a new preview and ask for a new yes before `apply --fetch <folder> --files <path>`. Then run `clean`, unless `apply` already removed the folder.
   - **Anything else:** say "No file was written." and run `clean`. A later yes approves nothing (rule 1): run the fetch again, then show a new preview and wait for its own yes. The pull writes whole files, so a request to keep some local strings is offered as leaving that file out (`apply --fetch <folder> --files <the others>`, after a new preview and yes); never edit a locale file by hand.
6. **Nothing to pull.** Show step 2's `progress` summary and lines, run first when the fetch left every language out, and each file in the diff's `left_out`, say that nothing would change, write nothing, and run `clean` when a fetch folder exists.

## Progress only

When the developer asks only for progress or status: run file-sync.md's Preconditions and scope steps 1 to 3 and 5, with no route (none is needed) and without precondition 5's `get_resources` read, then Pull translations step 2, summary first. With no route, precondition 5's `minimum_perc` condition doesn't apply: the stats are read per resource only when the developer named some of the resources. Fetch nothing, run no `sync_files.py` command but `progress`, write nothing in the repo or Transifex, and offer no pull: end after the progress lines, with no next-step line; this overrides the next-step line of file-sync.md's Start and what stays.

## Wording

Each line below is fixed text: copy it exactly, filling in only the \<placeholders>, never reworded or replaced by a heading.

- Changed line: `<file> · <key> · "<local>" → "<Transifex>"`, `→ (removed)` for a key the pull drops, and `(new) → "<Transifex>"` for a key it adds. No label. When `lines_more` is non-zero, end that file's lines with "and \<n> more".
- Pull heading: "These local strings would be replaced:" followed by the lines.
- Untranslated: "\<file>: \<untranslated> of these strings would get the same text as the local source, so they may not be translated in Transifex yet.", and for a count of 1: "\<file>: 1 of these strings would get the same text as the local source, so it may not be translated in Transifex yet."
