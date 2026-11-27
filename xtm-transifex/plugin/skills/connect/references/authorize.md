# Authorize (step B)

## Offer the paths

Offer both as a numbered list, each in at most two sentences, sign-in first:

1. "Sign in to Transifex in your browser: in Claude Code run `/mcp`, choose `plugin:xtm-transifex:transifex`, then Authenticate. Tell me when it's done."
2. "Or use an API token in the `TX_TOKEN` environment variable, which the `tx` CLI also reads, so a token already set there is used here too: create one at `https://app.transifex.com/user/settings/api/` and set it in your environment, never in a file in the repo. I'll add a Transifex server that reads it, after you say yes."

Set `auth_path` to `sign_in` or `token` from the answer. Only the developer sets it: here, or by saying how their own `transifex` server signs in; never a server's name.

When neither can work (sign-in unsupported or failing, and the token path impossible or failed): say that neither works, give the host's manual steps to add an HTTP MCP server at `https://mcp.transifex.ai/mcp`, and give the offline line (step E, Unreachable). Stop.

## Token path

1. Say the host may need a restart to pick up `TX_TOKEN`. When the presence check shows `TX_TOKEN` already set, ask the developer to confirm that token belongs to the account they want. Never run a command that sets the value.
2. Ask: "Have you already added a Transifex server to your MCP settings yourself? `/mcp` lists it instead of the plugin's." with these options: 1. No. 2. Yes, one named `transifex` that reads `${TX_TOKEN}`. 3. Yes, one set up another way. 4. Yes, more than one. Never open, read or edit an MCP configuration file (`.mcp.json`, the host's user config), and never run a host command that prints a server's settings, such as `claude mcp get`: a hand-added entry may hold a typed token.
3. The path ends with one server named `transifex` that reads the variable. Act on the answer:
   - **None added.** Only the plugin's sign-in entry exists. Preview this one write. In Claude Code, the command is:
     `claude mcp add --transport http -s user transifex https://mcp.transifex.ai/mcp --header 'Authorization: Bearer ${TX_TOKEN}'`
     The single quotes keep the shell from expanding the variable, so the token never reaches the config file or the conversation. On another host, give the host's manual steps to add a server named `transifex` at that URL with that header, and write nothing. After the command runs, say that the new server is loaded only after the host restarts or after it is reconnected in `/mcp`.
   - **One added, already named `transifex` and reading `${TX_TOKEN}`.** Write nothing. Give the placement and restart steps.
   - **One added, any other way.** Write nothing. Give the manual steps to keep one server named `transifex` with the URL above and the header `Authorization: Bearer ${TX_TOKEN}`: in Claude Code, the developer runs `claude mcp remove <name> -s <scope>` and then the add command above; in a project `.mcp.json`, they edit the entry by hand. Say that the new entry keeps only the URL and this header, so any other header must be added again by hand. If a token was typed into the old entry, advise rotating it in Transifex and taking the old value out; don't ask to see it.
   - **More than one added.** Write nothing. Give the manual steps to keep one, named `transifex`, that reads the variable. Step A calls only that name.

## After the developer says it's done

1. Token path: run `../../scripts/presence.py --env TX_TOKEN` and read `checks[0].set`, true or false, and nothing else. When false, say word for word "`TX_TOKEN` isn't set in this environment. Set it where you start the host, then restart the host." and stop. When the check can't run (no Python, or the script fails), skip it and don't offer a Python install for it; never check the variable another way, such as `env`, `echo` or reading a `.env` file.
2. Make step A's single call again and read its outcome here, not through step A's list:
   - Organizations came back: connected, as step A says.
   - Unreachable: as step E says.
   - Token path, anything else (no `mcp__transifex__*` tools, or the call fails): "The Transifex server doesn't see `TX_TOKEN` yet. Check that it is set in the environment you start the host from, then restart the host. If it still fails, the token may be wrong or expired." Don't start step B again.
   - Sign-in path, anything else: say the sign-in didn't complete, and offer to authenticate in `/mcp` again or the token path.

## Back to sign-in

While a server named `transifex` exists, it replaces the plugin's sign-in server, so sign-in can't work. When the developer on the token path wants to sign in instead, preview this one write: in Claude Code, `claude mcp remove transifex -s user` (for a server they added another way, give the manual steps to remove it and write nothing). After a yes, run it, say to restart the host, then offer sign-in as path 1 above says.
