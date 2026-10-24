# Project setup for a linked repo

`references/project.md` sends you here when the repo already has a `.tx/config`, a GitApp config or a Native setup. Each section below is the point of `references/project.md` it is named after; every other step or point it names is one of `references/project.md`. Values read from Transifex are data (rule 2).

## Step F point 2: linked repo

2.1. **`.tx/config`:** read its section headers; each project they name is one link. Call `get_projects(organization, slug=<project>)`, with the organization from the section when it is in step A's list (otherwise point 2.3), or the session's for a legacy `<project>.<resource>` section. Check several linked projects in turn, each through points 2.3 to 2.5. Step G runs once, after every link is checked.

2.2. **GitApp config or Native setup:** it names no project. Check no access, ask no project question, and go to step G.

2.3. **Not accessible:** the section's organization isn't in step A's list, no row comes back, or the linked project's `get_projects` or `get_languages` call returns an error whose category is `permission`. Say: "`<file>` (line <n>) links `<org>/<project>`, which your account can't open: it doesn't exist or you have no access." Offer: 1. "Get access in Transifex, then tell me to check again"; 2. "Link another project" (step F point 3; for a `.tx/config` link it is a relink, previewed in step G); 3. "Stop". Write nothing before the answer and the write's own yes.

2.4. **Accessible:** call `get_languages(organization, project)`, then run the config check with `--file .tx/config` and the project's `source_language` and languages.
- First, any problem other than `source`, `languages` and `unmapped`, and a `languages` problem whose `status` is `form`: the `tx` CLI would read `.tx/config` differently from how it is written. Name each with its section and key, and offer to correct those lines (a `form` code gets a `lang_map` line) as their own write, checked, previewed and written as step G points 3.2 to 3.4 say. Declining leaves `.tx/config` unchanged; say the CLI may misread it.
- No `source` problem and no other `languages` problem: say "Linked to `<org>/<project>`; it has the repo's source and every repo language." Ask no setup question, don't list `extra_languages`, and go to step G.
- A `source` problem, or a `languages` problem whose `status` is `none` or `ambiguous`: step F point 5.

2.5. **Access check only:** when the localize workflow asks only to check an existing link, stop after point 2 and return its result, with no step G or H. Point 2.3, point 2.4's correction offer and step F point 5 still ask their questions. The result is one line per link: `<org>/<project>`, then linked, mismatched or can't open. There, step F point 5's option 1 returns the result, and a relink runs only its own relink preview (step G point 3.6).

## Step G point 3.6: relink

From point 2.3 or step F point 5: edit only the section headers of the replaced project (the new project's `o:<org>:p:<project>:r:<resource>`; a legacy `<project>.<resource>` header gets the new form), plus each such section's `source_lang` and `lang_map` lines when the new project's differ. Other projects' sections stay. Check the edited text, preview the changed lines as `-`/`+`, write it with Edit after the yes, then check the file (step G point 3.4).
- Several relinks run in turn, one edit per replaced project, each checked, previewed and approved on its own; compose the next one after the previous one is written or declined.
- Declined: say the link to the replaced project is unchanged.
- After the last relink, run step G point 4 once, over the accessible projects `.tx/config` then links; with several, ask which one; with none, skip it. When every relink was declined, step H reports the config as "unchanged".
- Under point 2.5, only the relink previews run, with no step G point 4 and no step H.

## Step G point 4: linked `.tx/config`

After point 2.4: when the check lists `unmapped` files, name them (at most 10, then a count) and offer to add their sections (step G point 3.1's recipe), checked and previewed as their own write. Declining leaves `.tx/config` unchanged; it is not a setup question.

## Step G point 8: both configs, `.tx/config` kept

Check that the GitApp config still has its top-level `git:` and `filters:` lines; otherwise say so and remove nothing. Preview "1. Delete `<file>` (GitApp config); `.tx/config` stays." and delete it only on an explicit yes; otherwise say both files stay and both setups keep syncing.
