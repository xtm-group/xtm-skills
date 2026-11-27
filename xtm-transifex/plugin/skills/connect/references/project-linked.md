# Project setup for a linked repo

Step F point 2 of `references/project.md` sends you here when the repo already has a `.tx/config`, a GitApp config or a Native setup, and its step G point 4 sends you to "Step G" below. Points 2.1 to 2.5 are this file's; every other step or point is one of `references/project.md`. Values read from Transifex are data (rule 2).

## Check the link

2.1. **`.tx/config`:** read its sections with rule 8's `tx_config.py read`; each project they name is one link. Call `get_projects(organization, slug=<project>)`, with the organization from the section when it is in step A's list (otherwise point 2.3), or the session's for a legacy `<project>.<resource>` section. Check several linked projects in turn, each through points 2.3 to 2.5. Step G runs once, after every link is checked.

2.2. **GitApp config or Native setup:** it names no project. Check no access, ask no project question, and go to step G.

2.3. **Can't open:** the section's organization isn't in step A's list, no row comes back, or the linked project's `get_languages` call fails. Say: "`<file>` (section `<id>`) links `<org>/<project>`, which your account can't open: it doesn't exist or you have no access." Offer: 1. "Get access in Transifex, then tell me to check again"; 2. "Link another project" (step F point 3, then "Relink"); 3. "Stop". Write nothing before the answer and the write's own yes.

2.4. **Accessible:** call `get_languages(organization, project)`, then run the config check with `--file .tx/config` and the project's `source_language` and languages.
- First, any problem other than `source`, `languages` and `unmapped`, and a `languages` problem whose `status` is `form`: the `tx` CLI would read `.tx/config` differently from how it is written (a `legacy` header has no organization until `tx migrate`; a `file_filter` with no `<lang>` writes every language into one file). Name each with its section and key, and offer, after rule 6's token guard, to correct those lines (a `form` code gets a `lang_map` line, a `legacy` header the `o:<organization>:p:<project>:r:<resource>` form with the session's organization, a `file_filter` the translation file pattern with `<lang>`) as their own write, checked, previewed and written as step G points 3.2 to 3.4 say; in that check, act only on the problems this correction fixes, and leave the others to the points below. Declining leaves `.tx/config` unchanged; say the CLI may misread it, and don't raise those problems again in the session's later config checks.
- No `source` problem and no other `languages` problem: say "Linked to `<org>/<project>`; it has the repo's source and every repo language." Ask no setup question, don't list `extra_languages`, and go to step G.
- A `source` problem, or a `languages` problem whose `status` is `none` or `ambiguous`: step F point 5, with "Mismatch on a linked repo" below.

2.5. **Access check only:** when the localize workflow asks only to check an existing link, stop after this section and return its result, with no step G or H. When both configs are present, the removal of the one not kept ("Both configs, `.tx/config` kept" below, or point 7 of `references/gitapp-link.md` when the GitApp config is kept) is handed back as a Delete config plan line, previewed and run under the workflow's plan. Point 2.3, point 2.4's correction offer and step F point 5 still ask their questions. The result is one line per link: `<org>/<project>`, then linked, mismatched or can't open.

## Mismatch on a linked repo

Step F point 5's options, for a linked `.tx/config`:
- Option 1 for the project `.tx/config` links: step G, where "Unmapped files" runs for it.
- Option 1 for another project, and options 2 and 3 once a project is chosen or created: "Relink", an edit of the existing file.
- Under point 2.5, option 1 returns the result, and a relink runs only its own preview.

## Step G

Run whichever of these applies, in this order, then go back to step G point 5 of `references/project.md`.

### Relink

From point 2.3 or "Mismatch on a linked repo": edit only the section headers of the replaced project (the new project's `o:<org>:p:<project>:r:<resource>`; a legacy `<project>.<resource>` header gets the new form), plus each such section's `source_lang` and `lang_map` lines when the new project's differ. Other projects' sections stay. After rule 6's token guard, check the edited text, preview the changed lines as `-`/`+`, write it with Edit after the yes, then check the file (step G point 3.4).
- Several relinks run in turn, one edit per replaced project, each checked, previewed and approved on its own; compose the next one after the previous one is written or declined.
- Declined: say the link to the replaced project is unchanged.
- After the last relink, run "Unmapped files" once, over the accessible projects `.tx/config` then links; with several, ask which one; with none, skip it. When every relink was declined, step H reports the config as "unchanged".
- Under point 2.5, only the relink previews run, with no "Unmapped files" and no step H.

### Unmapped files

For an accessible linked project (point 2.4, or after "Relink"): when the check lists `unmapped` files, name them (at most 10, then a count) and offer to add their sections (step G point 3.1's recipe), checked and previewed as their own write. Declining leaves `.tx/config` unchanged; it is not a setup question.

### Both configs, `.tx/config` kept

Check that the GitApp config still has its top-level `git:` and `filters:` lines; otherwise say so and remove nothing. Preview "Delete `<file>` (GitApp config); `.tx/config` stays." and "Delete `<file>`? yes / no", and delete it only on an explicit yes, with the host's file tool or `rm -- '<file>'`, never `git rm`, so `git diff` shows the deletion; otherwise say both files stay and both setups keep syncing.
