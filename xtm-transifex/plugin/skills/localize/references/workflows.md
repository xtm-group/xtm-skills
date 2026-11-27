# Workflows

How a workflow chains the steps the other skills own. A workflow looks first, then shows one plan of every write, and runs the whole plan on one yes. Each row of a chain starts one skill, which runs its own parts with its own checks and CLI or MCP path; under the plan it asks nothing unless a stop condition applies.

Contents:
- [How a workflow runs](#how-a-workflow-runs)
- [The plan](#the-plan)
- [A repo not on Transifex](#a-repo-not-on-transifex)
- [A connected repo](#a-connected-repo)
- [Day 2](#day-2)
- [What is passed on](#what-is-passed-on)
- [Dependencies](#dependencies)
- [Fixed wording](#fixed-wording)

## How a workflow runs

1. **Chain.** Take the chain of the workflow for the app's setup type, with the rows whose "Runs when" holds. With no setup type yet, the type comes first (the plan and choice of the `localize` skill).
2. **Look first.** Start each row's skill to look, in order, as its Workflow hand-off says: it runs only its reads and the checks of the changes it would make (diffs checked, Transifex tools called without `confirm`), writes nothing, asks only what the Look section of `references/write-plan.md` allows, and hands back its plan line: what it would write, with counts. A row that needs an earlier row's write (the source push needs the project) plans from what that write will create. Show no report, preview or question of your own while looking, except Day 2's own lines. A row that hands back no plan line is no stopping point: go on to the next row's look in the same turn. Each `To confirm` line a step finds while looking (rule 2) goes under the plan's "Before you answer", as its own bullet starting `To confirm:`.
3. **The plan.** Show it once (The plan) and wait. On the developer's explicit yes, the plan is approved; "run 1 to 3" approves only those lines, and a line that needs one left out doesn't run (Dependencies). "details" shows a row as `references/workflow-plan.md` says, then the question again. On "change …", "drop \<n>", "use \<slug>" or "also wrap \<key>", look again only where it changes, leave out the rows that need a dropped one (Dependencies), and show the new plan. On a no, run nothing and say "Nothing was changed." A new request is a no to the plan, then starts its skill (rule 8). A question about the plan gets its answer, then the plan's question again; so does anything else.
4. **Run.** After the yes, your first tool call starts the skill of the first approved row (the host's skill tool when it has one, else reading that skill's SKILL.md), never an Edit, Write or MCP write. Start each approved row's skill again, one start per row, in order, under the approved plan, as `references/write-plan.md` says. Never make a row's writes yourself, outside its skill. Run every row of the plan: nothing but step 5 (A no or a failure) ends the run early, so never stop because the run is long or uses many tokens.
5. **A no or a failure.** When a stopped write gets a no, or a step fails after its own failure handling (for example connect's failed connection, or sync's partial push): say the stop line (Fixed wording) and run none of the steps that depend on it, directly or through others (Dependencies). Steps that don't depend on it go on. When no step can run, end with the summary.
6. **End.** The summary (Fixed wording): one line per plan line, none merged with another, in the plan's order, each with a note of at most 80 characters from the step's own report; for a Transifex result, what that step already confirmed, for example "18 strings in Transifex, checked". Make no new call for the summary. With local edits, the `git diff` line of `references/write-plan.md`'s Report. When a step was declined or failed, add the resume line. When the request also asked for a CI job, add the CI job line (Fixed wording) after the plan lines, before the `git diff` line. When the Upload screenshots step kept keys whose text its screenshots don't show, ask the Hidden notes question last, after every other line, copying it exactly from the Hidden notes line of localization-context's screenshots Wording. A yes starts localization-context's notes steps for those keys, outside the plan, with their own preview and yes.
7. **Interrupted session.** An approved plan lasts only for this conversation. Rebuild the state from the repo and Transifex (`.tx/config` by rule 7's `tx_config.py read`, `transifex.yml`, the marked or wrapped files, `git status`, MCP reads), never from memory, and show a new plan for the steps not done.

## The plan

The plan of `references/workflow-plan.md`, every value from the looking, approved and run as `references/write-plan.md` says. What a workflow adds:
- **Title** `### Plan`, the setup type and the organization in its setup table.
- **What translators get.** Ask the Translator context question once (Fixed wording), as a message of its own, once the setup type is fixed (chosen, named, or the only one that fits) and before the first row's look. Wait for the answer, then look. Never ask it in the plan or after it: the plan's own question is the only question it ends with. On a yes, every part that can apply is planned like any step: notes and limits proposed from the code while looking, as an Add context row for what the source files hold and a Set string instructions row, after the push, for what goes to Transifex (Which offers), each with its counts; screenshots as one Upload screenshots row after the push, naming the screens. When the connection turns out to lack `upload_screenshot`, the screenshots get no row, and "Good to know" says why. The developer drops any of them in the plan. On a no, none gets a line or a mention.
- **A CI job** the request also asks for gets no plan row and no promise while looking: the plan says the CI job line (Fixed wording) under "Good to know".
- **Strings to confirm** that the content check left go under "Before you answer": "Not wrapped unless you say 'also wrap \<key>': \<keys>".

## A repo not on Transifex

| Step | Skill · what it runs | Kind | Runs when |
| --- | --- | --- | --- |
| Assessment and plan | localize · the assessment, the plan and the setup type choice | answer | always (ran before the chain) |
| Content check | localization-checks · its whole run: the locale file check and fixes, then the strings in code with their wrapping or, on Native, the Native explanation, marking and SDK install | plan | always |
| Connection | connect · connection, sign-in, account | answer | not connected in this session |
| Project setup | connect · project (with the Native type check on Native), then the type's config: `.tx/config`, GitApp config or Native credentials | plan | always |
| Context before the push | localization-context for the files only | plan | the source can hold notes or limits (Which offers), after a yes to the Translator context question |
| Sync | sync · source push, then translation push: on a project this workflow creates, every translation file the assessment found; on an existing one, the translation files the fixes changed; on Native, the Native CLI install and Native push | plan | file-based or Native |
| Context in Transifex | localization-context for Transifex only | plan | the source push was made, the format lacks a notes or a limit field (Which offers), after a yes to the Translator context question |
| Screenshots | localization-context · screenshots: capture, match and upload | plan | the source push was made, an app with screens, the connection has `upload_screenshot`, after a yes to the Translator context question |

- **Parts reported by their skills.** The workflow starts each skill once and records the status of each part it reports ("Fix locale files: declined", "Wrap strings: done") for the summary. After a no to the fixes, the content check still goes on to the strings in code, as that skill says.
- **No framework** on file-based or GitApp: the workflow ends after the locale file fixes and the strings report, with the content check's `needs-framework` route line and the summary: there is nothing to push.
- **GitApp:** the flow ends with the GitApp config's linking checklist and default-branch explanation. Context before the push writes its notes and limits before the commit. With no source push, when Context in Transifex or Screenshots would apply, "Good to know" says the Context later line (Fixed wording).
- **Which offers.** By the source format the assessment reported:

  | Source format | Holds | Offers |
  | --- | --- | --- |
  | Structured JSON, XLIFF 1.2 | notes and limits | before the push only |
  | PO, XLIFF 2.0, Android XML, YAML, ARB, STRINGS, XCSTRINGS, RESX | notes only | both: the second for the limits |
  | Key-value JSON, and any other format (STRINGSDICT, PROPERTIES, Chrome JSON, …) | neither | after the push only |
  | Native (the marked calls' `_comment`, `_charlimit`) | notes and limits | before the push only |

  The Translator context question decides whether these run; the table decides where.
- **Trial.** When the developer says they signed up, connect repeats its connection call once and the workflow goes on with the organization.

## A connected repo

| Step | Skill · what it runs | Kind | Runs when |
| --- | --- | --- | --- |
| Assessment | localize · the assessment and "Continue in this project?" | answer | always |
| Connection | connect · connection and organization | answer | not connected |
| Access check | connect · the access check of a linked repo only | read | always |
| Config removal | connect · the removal of the config not kept | plan | both a `.tx/config` and a GitApp config are present |

- On a passed access check, run the Config removal row when it is in the chain, then ask the Translator context question (Fixed wording) as a message of its own, before the summary. On a yes, start localization-context for notes, instructions and limits, then for screenshots when they can apply. There is no plan here: each runs as if asked for alone, with its own preview and yes. On a no, or when those steps end, end with the summary and the connected-repo end line for the setup type (Fixed wording), then run nothing.
- A failed access check is connect's own question, and a language difference is its mismatch question; the workflow waits for either as an answer step, and a relink chosen there runs only its own preview and yes. A no there is recorded as "Access check: declined", and the workflow ends with the summary and its resume line.
- This workflow asks no setup-type, organization, project or language question of its own.

## Day 2

1. **Assessment, silently.** Reuse the assessment of this conversation, or run the inventory in a new session (`localize` step 4). Don't show the assessment: say only "Linked to `<org>/<project>` (<setup type>).", then ask the Translator context question (Fixed wording) before point 2.
2. **Changed files.**
   - With a git work tree and `git` on PATH: run `git status --porcelain -z --untracked-files=all` with `GIT_TERMINAL_PROMPT=0` set, and keep the locale files of the inventory and the code files of the kinds the content check's strings search reads; plus, when a source push is asked, the source files `.tx/config` names. Never run a `git` command that reaches the network. After an earlier check in this session, use the same command: files checked earlier and unchanged since may be checked again.
   - When that lists none of these files, or only translation files, and the developer asked for a check ("check my new strings"), add the files of the last commit, for the content check only (point 4): `git --no-pager log --no-walk -m --first-parent --name-only --diff-filter=d --format=%h -z HEAD`. It prints the short hash, then a line break and the files it added or changed (a merge commit gives the files it brought in); apply the same filter, and say "Checking the files of your last commit `<short hash>`."; the plan says it again under "Good to know": "Checked the files of your last commit `<short hash>`." They are never changed translation files for point 5's translation push. When it prints nothing or fails (no commit yet), it adds nothing.
   - Without git: every locale file of the inventory, no code file.
   - More than 100 paths: run the whole content check instead. No changed file: say "No changed locale or code files to check" and go to the next step.
3. **Plan from counts.** While looking, each sync operation runs up to its `diff` and plans from its counts, as the sync skill's own workflow rules say; a row with no counts is not a plan line, and the plan keeps the template's layout and question.
4. **Content check of the changed files:** start localization-checks with the changed files of point 2; its locale file and strings steps say how it checks only those. Its fixes and wrapping are plan lines like any other.
5. **By setup type:**

   | Setup | Steps after the check |
   | --- | --- |
   | File-based | source push when a push was asked (it pulls nothing first and says Transifex keeps the strings edited in its editor) → translation push for the languages of the changed translation files, when translation files changed → translation pull for the languages named, when asked → source pull, when asked |
   | GitApp | the default-branch explanation: the developer merges, and GitApp syncs. No push or pull is run. |
   | Native | Native push when a push was asked → when a pull was asked, "Pull translations" left out as "translations reach the app over the air" (nothing runs) |

6. **Context,** after a yes to point 1's question: add the three Context rows of A repo not on Transifex to the chain, with their "Runs when" and Dependencies, planned for the source files of point 2. Context before the push goes after the Content check, before Sync and the GitApp explanation. With no source push in the chain (GitApp, or no push asked), when Context in Transifex or Screenshots would apply, say the Context later line (Fixed wording): under the plan's "Good to know", or as the last line when there is no plan.
7. **The chain:**

   | Step | Skill · what it runs | Kind | Runs when |
   | --- | --- | --- | --- |
   | Assessment | localize · point 1 | read | always |
   | Content check | localization-checks · the content check, given the changed files (point 4) | plan | point 2 lists files, or more than 100 |
   | Sync | sync · the operations asked, in the order of point 5 | plan | file-based or Native, an operation asked |
   | GitApp explanation | connect · the GitApp default-branch explanation | read | GitApp |

"Push" in the developer's words is the source push on file-based and the Native push on Native, and always brings the translation push when translation files changed. An operation asked for that doesn't fit the setup type is named in its left-out line (Fixed wording) before the first step, never dropped silently.

## What is passed on

| To step | From | What |
| --- | --- | --- |
| every step | the assessment | the assessment and the developer's answers, in the conversation |
| project, config, credentials | connection | the organization, in the conversation |
| config, pushes, credentials, Native push | project setup | `<org>/<project>`, its source and target languages |
| translation push | the assessment or the fixes (a repo not on Transifex, as the Sync row says), the changed files (day 2) | those translation files, as the push's languages and resources: no "which files?" question |
| translation pull | the developer's request | the languages named: no language question |
| every `tx` operation | the `tx` CLI check | `detect` once, and a declined install kept for the session |
| content check (day 2) | changed files | the files to check (day 2, point 2) |
| summary | each step | its result line, from the step's own report and the confirmations it already made |

## Dependencies

When a step is declined or fails, the steps that depend on it, directly or through others, don't run. A row dropped from the plan, or left out of a partial yes, counts as declined: a dropped locale file fix is a declined one, so the new plan leaves out Connection, Project setup and Sync with it. A step skipped because its "Runs when" didn't hold blocks nothing, and a dependency on a row that isn't in the chain is dropped.

| Chain | Step | Depends on |
| --- | --- | --- |
| A repo not on Transifex | Connection | Content check: no declined or failed locale file fix and, on Native, no no to the Native explanation or the marking |
| A repo not on Transifex | Project setup | Content check (as for Connection); Connection |
| A repo not on Transifex | Context before the push | Content check (as for Connection) |
| A repo not on Transifex | Sync | Content check (as for Connection); Project setup, its config included. Not on Context before the push: after a failed context step, go on to the push |
| A repo not on Transifex | Context in Transifex | Content check (as for Connection); Sync, its source push |
| A repo not on Transifex | Screenshots | Content check (as for Connection); Sync, its source push |
| A connected repo | Access check | Connection |
| A connected repo | Config removal | Access check |
| Day 2 | Sync | Content check: no declined or failed locale file fix. Inside the sync run, a declined or stopped source push stops nothing else: the translation push and the pulls the developer asked for still run |

The SDK install and the Native credentials block nothing, context included: the operations that need them check their own preconditions, and the Native push stops on missing credentials.

## Fixed wording

- Translator context question: "Add context for translators? Notes on what each string is and where it appears, character limits where your code shows one, and screenshots of your app's screens help translators get each string right the first time, with fewer review rounds. yes / no" Name only the parts that can apply. Ask it once per conversation: an answer given earlier in this conversation stands. A request that already asks for notes, instructions, limits or screenshots gets no question: it is a yes to the parts it names, and only those.
- Context later: "Instructions, limits the format can't hold and screenshots can be added once <GitApp has synced your merge | the source strings are pushed>; ask for them then.", the first on GitApp, the second otherwise. Name only the parts that can apply.
- Hand-off, under the plan: one line per plan line done, "<n>. <step>: <result>." While looking, say nothing between steps.
- `<Step>` in these lines is the plan row's step name and number as the plan shows them (`references/workflow-plan.md`); a step with no plan row (Connection, Access check) uses its chain name.
- Stop: "<Step> was <declined | not completed: <reason>>, so I stopped the steps that need it."
- Left out (day 2): "<Step>: not run, <reason>.", where the reason is "Native keeps the strings in code, so there are no files to push or pull" (a source pull or translation push on Native), "translations reach the app over the air" (a translation pull on Native), "GitApp syncs after you merge to the default branch" (any push or pull on GitApp), or "this repo isn't set up for Native" (a Native push or pull elsewhere).
- Connected-repo end, by setup type:
  - file-based: "Next: the day-2 flow (check the changed files, push them, pull translations). Say when you want to start."
  - GitApp: "Next: the day-2 flow (check the changed files; after you merge them to the default branch, GitApp syncs). Say when you want to start."
  - Native: "Next: the day-2 flow (check the changed files, then the Native push). Say when you want to start."
- Summary: the heading "Done", then one line per plan line, "<n>. <Step>: <done | skipped | declined | failed | not run>, <note>", then "Review the local edits with `git diff`." when a step edited local files, then the Transifex link line of `references/write-plan.md`'s Report when a step wrote to Transifex.
- Resume: "To resume, say: continue from <first declined or failed step>."
- CI job: "A CI job is not part of this plan; ask for it next."
