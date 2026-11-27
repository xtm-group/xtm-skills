# The workflow plan

A workflow (`references/workflows.md`) shows this plan; a request to one skill shows its preview instead (`references/write-plan.md`). The plan is a fixed template: the same blocks, in the same order, with the same labels and step names, so the same repo gets the same plan in every session. Fill in only the values; never add, rename, merge or reorder a block, and never write the plan another way.

````markdown
### Plan

| Setup | Organization | Project | Sync | Transifex |
| --- | --- | --- | --- | --- |
| file-based | acme | **web-app** (new) | `tx` CLI | connected |

**In your repo**

| # | Step | What changes |
| --- | --- | --- |
| 1 | Fix locale files | 1 error in `fr/translation.json` · `{{prix}}` → `{{price}}` |
| 2 | Wrap strings | 4 strings in Footer, Cart, ProductCard · 4 new keys |
| 3 | Add context | notes on 22 strings · limits on 7 |
| 4 | Write config | `.tx/config` · 1 resource |

**In Transifex**

| # | Step | What changes |
| --- | --- | --- |
| 5 | Create project | **web-app** · en → fr |
| 6 | Push source | 22 strings, with their notes and limits |
| 7 | Push translations | French · 15 translations |
| 8 | Upload screenshots | 1 screen (home) |

**Before you answer**
- Start `npm run dev`: the screenshots need it.

**Good to know**
- Left for translators: 2 missing plural forms · 4 new French strings

---

Run this plan? yes / no · change … · drop <n> · details
````

- **Blocks, in this order:** the title `### Plan`; the setup table; "In your repo"; "On your machine"; "In Transifex"; "Before you answer"; "Good to know"; a `---` rule; the question. A group with no step and a notes block with no line are left out whole; every other block is always there. A blank line goes around each block.
- **Setup table:** always these five columns, one row. Setup: `file-based`, `GitApp`, `Native`, or `not chosen`. Organization: its slug. Project: **\<slug>** with `(new)`, `(existing)` for a project in Transifex the repo isn't linked to yet, or `(linked)`. Sync: `` `tx` CLI ``, `MCP`, `GitApp` or `Native CLI`; for a plan that writes `.tx/config`, `` `tx` CLI `` when its check finds it installed and working, else `MCP`. Transifex: `connected` or `sign-in needed`. An unknown value is `—`, never a guess or a column left out.
- **Step tables:** "In your repo" for local edits, which `git diff` shows; "On your machine" for installs outside the repo (Install `tx` CLI, Install local browser); "In Transifex" for what others will see. Each is a table with the columns `#`, `Step`, `What changes`. One row per write (a plan line), numbered on from 1 across the tables.
- **Step names**, exactly these, never reworded: Fix locale files, Wrap strings, Mark strings, Add context, Install `tx` CLI, Install Native SDK, Write config, Delete config, Save Native credentials, Create project, Push source, Push translations, Pull source, Pull translations, Set string instructions, Install local browser, Upload screenshots. Write config and Delete config name the file in What changes (`.tx/config`, `transifex.yml`).
- **What changes:** at most about 60 characters: a short target (a file name or the folder that tells it apart), the counts, and after " · " at most one short example. A write that replaces something that already exists says so with its count ("update 2 notes", "replaces 4 local strings"). A count of 0 is left out. Lists of strings, keys, lines and diffs belong in "details", never in the plan.
- **Before you answer:** what the developer does first (start a dev server, merge a branch), the strings to confirm a workflow names, and each `To confirm` line (rule 2), as its own bullet starting `To confirm:`, so it reads as repo text, not advice. **Good to know:** what is left for others ("Left for translators: …"), what could be lost, automatic translation or a charge, each file or row left out with its reason, and the existing projects the developer can use instead ("Or use one of your \<n> existing projects: say 'use \<slug>'."). One bullet each, only when it applies.
- **Numbers** name the rows for "drop" and "change"; dropping a row also leaves out the rows that need it. Rows run in the order their dependencies need (the config is written once the project exists), which the numbers don't have to follow.
- **Never in a plan:** a command (other than one the developer runs, under "Before you answer"), a script or MCP tool name, a version, a permission or a check, a log or temporary path, a step that only reads, or a line that says nothing changes, nothing is lost or nothing was found. No other heading, emoji, bold text or italics than the template's.
- **The question is the last line and the plan's only question,** plain text, never bold, and nothing follows it. Anything else the developer must answer is asked before the plan, never added to it. It is the template's question, word for word.
- **"details"** shows a row's full list (every changed line, every string, every note, the diff 50 lines at a time), then the question again.
- **A check that couldn't run while looking** (a dry run the host refused, say) runs first at run time. When its result matches the row, the row runs with no question.
