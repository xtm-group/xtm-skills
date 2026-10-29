# Creating a Transifex project

Step F point 6 of `references/project.md` sends you here when the developer chose a new project. "Point 6.n" is a point of this file; any other step or point is one of `references/project.md`.

6.1. When `create_project` isn't among the connection's tools, or has no `type` argument and the setup type is Native, say creating this project from the editor isn't available on this connection, offer an existing project or creating it in Transifex, and create nothing. Otherwise ask in one message for the name, proposing the repo root folder's name, and the target languages, proposing those of the chosen apps' locale files (with none found, no proposal). Say, without asking: "Type: <file-based|Native>. Source: <code>, from your locale files."

6.2. Run the config check for a new project, with `"text": null`. A `languages` problem: ask to pick one of its `candidates`, type a Transifex code, or leave the language out. A language left out in point 6.1, 6.2 or 6.4 stays out of `repo_targets` in every later config check.

6.3. Unconfirmed call: `create_project(organization, name, source_language, target_languages)`. Add `type: "native"` only for the Native setup type; pass no other argument.

6.4. Act on the result:
- `confirmation_required`: show this preview word for word, filling only the values from `summary`: "1. Create Transifex project `<name>` (`<slug>`) in `<organization>`: type <file-based|Native>, source `<s>`, targets `<t, …>`, <visibility>. Other settings: API defaults." Add one line per code the check matched in another form (`pt-br → pt_BR`). Then "Apply this change? yes / no".
- `validation` on `target_languages` or `source_language`, with `suggestions`: exactly one suggestion that matches by the match rule is used, and point 6.3 repeats with no question. Otherwise ask: pick a suggestion, type a Transifex code, or leave the language out; then repeat point 6.3.
- `conflict`: "A project named `<value>` already exists in `<organization>` (`<existing_project>`)." Offer: 1. "Use it" (step F point 4 with that slug); 2. "Choose another name", then point 6.3.
- `permission`: step F point 3.4, with the error's `required_access`.
- Any other error: say which step failed, with the error's `message` and `next_step`, and create nothing.

6.5. On an explicit yes, call again with exactly the same arguments plus `confirm: true` and the `confirmation_id`. If any argument would change, make a new unconfirmed call and show a new preview instead.
- Success: keep the project and go to step G.
- `conflict` with `created_by_this_confirmation: true`: the project was created by this yes; use it and make no new call. With `false`: as `conflict` in point 6.4.
- `validation` on `confirmation_id` (expired or unknown): new unconfirmed call, new preview, new yes.
- An error naming `existing_project` with `field: target_languages`, whatever its category: the project exists without its target languages. When `retryable` is true, first repeat the confirmed call once, with the same arguments and `confirmation_id`; on success, go on as "Success" above. Otherwise, or when the repeat doesn't succeed (any error, a `conflict` included), say the target languages can be added in the project's language settings in Transifex, and continue with it at step F point 4.
- `permission`: say nothing was created, then step F point 3.4.

6.6. On anything but a yes: "The project was not created; nothing was written." Stop the setup.

6.7. Call no other write tool on the project, during or after creation.
