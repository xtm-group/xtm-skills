# tx-skills

Transifex localization skills for AI coding agents.

Work in progress. Install and usage instructions come with the first release.

## What the plugin measures

The plugin sends no telemetry of its own. Its MCP server entry adds one header to every request your agent makes to the Transifex MCP server: `X-Transifex-Plugin: transifex/<version>`. It holds only the plugin's name and version. The token server the plugin adds for you if you choose an API token sends no such header, so its requests are not counted.

### What the Transifex MCP server logs

The Transifex MCP server writes one log record for each tool call it receives, from any client, with or without the plugin. A record holds only these fields:

- the tool's name, for example `get_projects`;
- the organization and project ids, taken only from the tool's `organization` and `project` arguments, or from the project the tool created;
- the client app's name, from its User-Agent, for example `claude-code`;
- the sign-in type: OAuth or API token;
- the outcome: success, waiting for your confirmation, or error, with the error's class (for example `not_found`, `permission` or `validation`), never its message;
- with the plugin's header: the plugin's name and version.

The log keeps the time each record was written. Other requests, such as listing the tools, and requests the server refuses before a tool runs, such as an OAuth sign-in it can't verify or one over the rate limit, are not logged. A call whose API token Transifex rejects is logged as an `authentication` error.

Nothing else from a request goes into this record: no other argument, no string text, file content, file path or repo content, no credential or token, and no user name or email. A header value that isn't a valid plugin marker is ignored and never logged.

Only records with a plugin version count as plugin use.

### Install counts, and what isn't counted

Install counts come from this repository's statistics, and from the plugin marketplace's if the plugin is listed there.

Not marked, and not counted as plugin use: a Transifex MCP server you added yourself, and requests made by the `tx` CLI or the Transifex Native CLIs. Pushes and pulls made with the `tx` CLI, including the ones the plugin's sync skill runs, are therefore not part of these counts.
