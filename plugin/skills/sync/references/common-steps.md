# Push translations and pull source: common steps

Read after file-sync.md, before push-translations.md or pull-source.md, whose steps name these.

## Steps

1. **Available.** First, before any connection check, Transifex read or question, check that `../../scripts/locale_check.py` (from this skill's base directory) exists; don't run it. When it doesn't, your whole reply about this operation is the unavailable line, copied exactly: say only this line, nothing about why, no file, script or check name, no other option. Then stop this operation, writing nothing; another operation the same message asked for still runs, as file-sync.md's start rules say.
2. **Setup, connection and route.** file-sync.md's preconditions 1 to 4. For a translation push on a GitApp, Native or other setup type, add the Transifex editor line after precondition 1's line.
3. **Reads.** In place of precondition 5, `get_resources(organization, project)` once; a push adds its own reads.
4. **Parse check.** Run `../../scripts/locale_check.py check --parse-only --tx-config .tx/config --files <files>` on the local files in scope as the inventory lists them (`../../scripts/inventory.py --tx-config .tx/config`, or its result from this session), and pass its output (from its file, for an overflow result) to `fetch` as `parse`. The script, never you, leaves out each file that doesn't parse and, for a push, each with a plural missing a form.

## Wording

Each line below, and each in push-translations.md and pull-source.md, is fixed text: copy it exactly, filling in only the \<placeholders>, never reworded or replaced by a heading. Fill a placeholder only from script or tool output, `.tx/config` or this session; when its value is unknown, leave out the clause that holds it (the Transifex editor line then gives `https://app.transifex.com/`).

- Unavailable, for a push: "Pushing translations isn't available in this version."; for a pull: "Pulling source strings isn't available in this version."
- Transifex editor (setup type): "Make this change in the Transifex editor: \<address>", the address being `https://app.transifex.com/<org>/<project>/` filled in and written bare: no backticks, no Markdown link.
