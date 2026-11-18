# After a push

Starts on the yes to push-source.md's preview, never on a later yes to a preview that got a no (rule 1), and uses its re-preview and wording. It adds no write that yes did not cover. A translation push uses only the steps that push-translations.md's After the yes names, with the changes it gives.

## Steps

0. **Re-check.** Before anything is applied, run `sync_files.py diff --fetch <folder> --op push_source` again (with the approvals of push-source.md steps 4 and 5) and compare each file's `sha256` in `commands.mcp.upload_source` with the preview's. When any file differs, run none of the approved commands, and re-preview every resource of the preview.
1. **Run.**
   - **CLI path.** Run the lines of `commands.cli` in order, each as cli-run.md step 1 says, with no second question: the yes covered them. Read each line's `outcome` as cli-run.md step 2 does, and after a line that fails, run no later line.
     - An `errors` line holding `401, ` or `403, `: the connect skill's step E with the operation, and the operation stops.
     - A non-zero exit with `changed: none`: that line pushed nothing. On the first line nothing was pushed: re-preview every resource on the MCP path. On a later line an earlier line pushed: go to step 5.
     - `changed: some` or `unknown`, or no `outcome`: go to step 5.
   - **MCP path.**
     1. For each call of the preview, call `upload_source` again with the same arguments plus `confirm: true` and that call's kept `confirmation_id`. It returns `tickets_issued`: per file `transfer_id`, `resource`, `path`, `ticket_url`, `command` and `expires_at`.
     2. Run each `command` at once, exactly as given, from the repo root, with no second question: the yes covers it. Never edit a command. A command that carries `-H "Authorization: Bearer $TX_TOKEN"` is run as given: the shell expands the variable, and you never print or read its value (rule 8).
     3. Read each command's output: the file's result JSON (`status` `done`, `failed` or `processing`, `counts`, `parse_errors`, `error`, `next_step`), then its last line, `HTTP <status>`. Read both: a zero exit alone is not success.
     4. A command that printed no JSON result (connection lost), or ended `HTTP 408`: run it once more. Nothing was applied and the ticket is kept, so it is still the approved upload. If it fails again, the file is a failed file for step 5.
     4a. A command that ended `HTTP 401` with `wrong_credential`: nothing was applied, the MCP connection still holds, and running it again would send the same token, so run no later command of this push. Run the presence check (`presence.py --env TX_TOKEN`, as rule 8 says). Not set: say "`TX_TOKEN` isn't set in this environment. Set it where you start the host, then restart the host." Set: say the token in this shell isn't the one the Transifex server was started with, and ask the developer to set the token it should use in `TX_TOKEN` where rule 8 says to place a token, then restart the host. Then go to step 5 (Partial push) with this file and the files not yet sent as failed files.
     5. `ticket_used`: call `get_transfer_status` with that `transfer_id`, because the file was already sent.
     6. `ticket_expired`, or a confirmed call refused (confirmation expired, arguments changed, or tickets already issued): nothing more is sent under this yes. Re-preview the resources not sent.
     7. `too_large` or `hash_mismatch`: the file changed after the preview. It is a failed file for step 5.
2. **Poll.** While any file is `processing`, poll `get_transfer_status` with those ids, one call for all. On the CLI path the CLI waits itself.
3. **Check.** Run the fetch again for the pushed resources (`sync_files.py fetch --op push_source --after <folder>`, then file-sync.md's Fetch steps); it covers the resources the push created too. Then run exactly `sync_files.py diff --fetch <new folder> --op push_source --after <folder> [--failed <paths>]` as a command of its own, never chained with `&&` or `;` to `check` or any other command, with no `--replace-edited` or `--allow-empty`: it reads them from `<folder>`. `<paths>` are the comma-separated paths of the files whose upload failed: step 5's failed files, and the source files of a CLI line that failed with `changed: none`. Report per resource what it says:
   - `failed`: name its upload's error, and nothing else for that resource;
   - counts: the strings added, changed and removed as Transifex now holds them and, of the changed ones, those in `kept` (only resources pushed without the replace flag), shown as this exact line, never reworded or replaced by a heading: "Kept in Transifex (edited in its editor): \<keys>.";
   - `whole`: push-source.md's whole-file line, so there is no per-string check;
   - `not_fetched`: the push of that resource is not confirmed;
   - `unreadable`: Transifex's copy doesn't parse (the reason given), so the push of that resource is not confirmed.

   Never report the CLI's output or exit code as the result. When the second fetch can't be made, say the push is not confirmed.
4. **Mismatch.** When `ok` is false, name the resources `not_fetched` or `unreadable` and the strings in `not_applied` (for a resource pushed with the replace flag, a string still holding Transifex's text is there), and offer to re-preview only those resources.
5. **Partial push.** When the CLI outcome is `changed: some` or `unknown`, a CLI line failed after an earlier one pushed, a file's result is `failed` or carries an `error`, a command failed again after its rerun, or polling ended with files `processing`: step 3's check says per resource what reached Transifex. Report it, and offer to re-preview only the resources that did not reach it.
6. Only after reading step 3's result, run `clean` for each fetch folder, each in its own command, never chained to the check or another command. Leave automatic translation unmentioned here: push-source.md's line belongs to the preview. End with one line per resource, naming each `held` or `empties` resource left out as not pushed, then the next-step or hand-off line of file-sync.md's Start and what stays, and stop: no operation chains from here.

## Wording

Each line below is fixed text: copy it exactly, filling in only the \<placeholders>, never reworded or replaced by a heading.

- When `not_applied_more` is non-zero, end that list with "and \<n> more".
