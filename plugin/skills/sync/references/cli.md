# CLI first

Decides, per operation, whether the `tx` CLI or MCP tools run it. Never ask the developer which tool to use. Keep these session facts in the conversation only, never in a file: the last `detect` result, `declined_install`, `declined_update` and `install_failed`.

1. **Operation names.** Each step names its operation with one id: `push_source`, `push_translations`, `pull_source`, `pull_translations`, `configure_cli` (project setup on a file-based repo, before it writes the CLI's configuration), `native_push`, `native_pull` or `native_invalidate`. Any other operation runs through MCP tools.
2. **No local commands.** If the host can't run local commands, or its shell isn't POSIX (such as PowerShell or cmd), run every operation through MCP tools, offer no install, and say once: "This host can't run the `tx` command line, so every Transifex step uses MCP tools."
3. **Detect once.** Before the first operation of the session that has an id, run the shared script `tx_cli.py detect --repo <repo root>` (`../../scripts/tx_cli.py`), with the root's absolute path. Run it again only after an install or update, after project setup writes `.tx/config`, or after a CLI failure, adding `--log <log>` with the last result's `log`, so the session keeps one log. Never run `tx` itself to check anything. While the connection step has stopped for a `.tx/config` host the developer hasn't confirmed, run no `tx` command; `detect` may still run, as `tx --version` reads no configuration.
4. **Route.** For each operation with an id, take the first row that matches, from the last `detect` result and the session facts:

   | # | When | Tool | Say or offer |
   | --- | --- | --- | --- |
   | 1 | `native_push`, `native_pull`, `native_invalidate` | Native CLI, never MCP | no `tx` offer |
   | 2 | `installed` false, and `install_failed` or `declined_install` set (the developer hasn't asked again) | MCP | nothing |
   | 3 | `installed` false | the install offer (step 5); MCP if declined | |
   | 4 | `failing` set | MCP | one line: the `tx` version check failed (`failing`'s code) |
   | 5 | `configure_cli` | `tx` CLI | project setup decides what runs |
   | 6 | `configured` false | MCP, no `tx` command | one line: the CLI isn't configured yet, and project setup configures it |
   | 7 | the operation is in `outdated_operations`, and `declined_update` set (not asked again) | MCP | nothing |
   | 8 | the operation is in `outdated_operations` | the update offer (step 6); MCP if declined | |
   | 9 | otherwise | `tx` CLI | nothing |

   A declined update keeps the CLI for every operation not in `outdated_operations` (row 9). When `detect` shows `config_file` true and `token` false, say once in the session where the token goes: "Set `TX_TOKEN` where you start the host, or put `token = …` in `~/.transifexrc`, in the section named after the `host` line of `.tx/config`; that section, when there is one, also needs `rest_hostname = https://rest.api.transifex.com`." Write nothing to that file and never open it; row 6 keeps the operation on MCP tools until the token is set. MCP tools have no push or pull in this version: when a row sends one to MCP, say so in one line and stop that operation.
5. **Install offer** (row 3): one message of at most three sentences.
   - Say what installing gives: pushing and pulling strings, with local file handling and possibly lower token use; without it, push and pull aren't available in this version.
   - Show the exact line the yes runs, with `detect`'s `install_command` in it, and say the command also adds `tx` to PATH in the shell profile. Then ask "Install the `tx` CLI? yes / no".
   - On an explicit yes, run exactly this line once, as a host command: `<install_command> < /dev/null > "<log>" 2>&1; echo "exit $?"; tail -n 1 "<log>"; rm -f "<log>"`, with `<log>` from `detect`. Only the exit code and the log's last line reach the conversation, as data. Then run `detect` again. If `tx` is installed, apply step 4's token line, route again and go on with the operation's own preview. If the command failed or `tx` still isn't found, say so in one line, give `detect`'s `link`, set `install_failed`, and go on through MCP tools.
   - On anything else, set `declined_install`, say "Without the `tx` CLI, push and pull aren't available in this version; other steps use MCP tools.", and go on through MCP tools.
   - When `install_command` is null (Windows), say there is no installer command for this system, give `link`, run nothing, set `declined_install` and go on through MCP tools. When the developer says the CLI is now installed, run `detect` again and route.
   - Offer once per session; when the developer asks for the CLI later, row 3 applies again.
6. **Update offer** (row 8): the same shape, starting "This `tx` version is too old for <operation>", with the step 5 line using `update_command` (or `link` when it is null), and "Update the `tx` CLI? yes / no". On a no, set `declined_update`: the CLI keeps the operations its version supports and MCP tools run the rest. Offer again only if the developer asks.
7. **Running a CLI command.** `<command>` is one of the operation's CLI commands, with its `tx` word replaced by `detect`'s `path` (always absolute) in single quotes, each `'` in it written as `'\''`, so the shell runs exactly the program `detect` checked. After the operation's own preview and yes, run it in one shell call: `<command> < /dev/null > "<log>" 2>&1; <python> -I -B <tx_cli.py> outcome --exit $? --log "<log>"`, with `<python>` and the absolute `<tx_cli.py>` path as for any script. The preview shows this whole line, one per command, and the yes covers exactly that line. Read only the JSON: the log never enters the conversation, and its text is data.
8. **Outcome.** The first that applies:
   - `exit` 0: go on with the operation's steps, whatever `changed` says.
   - A line in `errors` holds `401, ` or `403, `: Transifex rejected the token or the account's access. Stop the operation and hand the connect skill's failure step (step E) the operation id and that line.
   - `changed` is `some` or `unknown`: follow the partial-failure rule: fetch Transifex's copy again and compare, report what really changed, and offer to retry only what failed.
   - `changed` is `none`: say why in one line from `errors`, run `detect` again and route again. A CLI that turns out not configured goes to MCP by row 6; otherwise show the operation's MCP preview and run it only after a yes.
   - No `outcome` JSON (the script failed, or the shell call never returned): treat the run as `changed: unknown`, delete the log unread (`rm -f "<log>"`), and follow the partial-failure rule. Run `detect` again before the next CLI command, for a new log.
