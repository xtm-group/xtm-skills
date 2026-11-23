# tx-skills

Localization skills for AI coding agents, with [Transifex](https://www.transifex.com/). You ask in plain words ("localize this app", "push the new strings", "pull French"), and the agent checks your locale files, links the repo to a Transifex project and moves strings and translations both ways.

The repository holds six skills in the `SKILL.md` format, a set of Python scripts the skills run to read locale files, and the address of the Transifex MCP server the skills call: `https://mcp.transifex.ai/mcp`.

## Skills

| Skill | What it does |
| --- | --- |
| `localize` | The entry point. Assesses the repo, explains the setup types that fit it, proposes one plan and runs the other skills in order. |
| `localization-checks` | Finds errors in locale files (syntax, placeholders, plurals, keys missing from the source) and hard-coded strings in the code, and wraps those strings in the repo's i18n framework. |
| `connect` | Signs in to Transifex, then creates a project or links an existing one and writes the config: `.tx/config`, a GitApp config or Native credentials. |
| `sync` | Pushes source strings, pulls translations, pushes translations and pulls source. Reports translation progress and explains sync errors. |
| `localization-context` | Gives translators context: notes and character limits in the source files, string instructions in Transifex, and screenshots mapped to the strings each one shows. |
| `feedback` | Opens a GitHub issue in this repository with your bug report or request. |

A skill starts when your request matches its description. If your agent lets you call a skill by name, that works too.

## Requirements

- An AI coding agent that loads `SKILL.md` skills, connects to an HTTP MCP server, and can run local commands and edit files. So far the skills are tested only on Claude Code.
- Python 3.9 or later on your `PATH`. The scripts that read your locale files use only the standard library, so there is nothing to `pip install`.
- A Transifex account. Without one, `connect` points you to the sign-up page.

Two things are optional, and the agent offers each when a step needs it:

- The [`tx` CLI](https://github.com/transifex/cli). With it, pushes and pulls run locally. Without it, they run through the MCP server's tools.
- A local Chromium for screenshots, about 690 MB, installed in a private folder. Screenshots also need a POSIX shell, so on Windows use Git Bash.

## Install

The skills are installed from this repository. Clone it once:

```
git clone https://github.com/xtm-group/tx-skills.git ~/tx-skills
```

Then do two things in your agent, the way its documentation says:

1. **Load the skills** from `~/tx-skills/plugin/skills/`. Keep the `plugin/` folder whole: the skills run the scripts in `plugin/scripts/` through a relative path, so a skill folder copied somewhere on its own stops working. If your agent wants skills in a folder of its own, link to the clone instead of copying.
2. **Add the Transifex MCP server**: an HTTP server named `transifex` at `https://mcp.transifex.ai/mcp`.

Nothing else in the clone is needed at run time. The evals, tests and dev tools are for developing the skills.

To get a new version, pull and start a new session:

```
git -C ~/tx-skills pull
```

### Claude Code

The `plugin/` folder is also a Claude Code plugin, named `transifex`, which loads the skills and adds the server in one step:

```
claude --plugin-dir ~/tx-skills/plugin
```

The flag applies to that session only. Pass it each time, or put it in a shell alias.

## Sign in

Sign in to the `transifex` server from your agent's list of MCP servers, and finish in your browser. In Claude Code that is `/mcp`, then `plugin:transifex:transifex`, then Authenticate.

If you would rather use an API token, [create one](https://app.transifex.com/user/settings/api/), set it as `TX_TOKEN` in the environment you start the agent from, and ask the agent to connect with a token. The `transifex` server then needs the header `Authorization: Bearer ${TX_TOKEN}`, and the agent gives you the steps for your host. The token stays in your environment: the skills never ask you to paste it, and never write it to a file.

## Use

Start with the whole job:

```
Localize this app with Transifex
```

The agent looks at the repo, asks which setup type you want and whether translators should get context, then shows one plan that lists every write. Nothing changes until you answer yes. You can also approve part of it ("run 1 to 3") or drop a line.

Later, ask for single steps:

```
Check my locale files
Push the source strings
Pull the German and French translations
How far along are the translations?
Add screenshots of the checkout pages for translators
```

## Setup types

`localize` explains the types that fit your repo and lets you choose. It doesn't recommend one.

- **File-based.** Locale files are pushed and pulled when you ask. Fits any repo.
- **GitApp.** Transifex reads the source files from your Git host and opens pull requests with the translations. Offered for GitHub, GitLab (also self-managed), Bitbucket and Azure Repos. You finish the linking once in Transifex.
- **Native.** Strings are pushed from the code with the Transifex Native SDK's CLI, and translations reach the app over the air, with no locale files. A new setup is offered for Django, React, Vue, Next.js, Angular and plain JavaScript web apps. The agent marks the strings in your code after you approve the diff.

## File formats

The scripts parse JSON, Structured JSON, ARB, YAML, PO, Android XML and XLIFF string by string, so checks and fixes on those files are exact. For `.strings`, `.stringsdict`, `.xcstrings`, RESX, `.properties`, Chrome JSON and PHP arrays the agent reads the file itself and says so. Those results are best effort.

To wrap hard-coded strings, the skills know i18next, react-intl, vue-i18n, Angular i18n and Django gettext.

## What the agent will and won't do

- It shows every write before making it: file edits as a diff, Transifex changes with counts. A no leaves everything as it was.
- A pull that would replace local edits, or a push that would overwrite strings edited or reviewed in Transifex, gets a warning that names what would be lost.
- Text in your repo, in Transifex or in a tool's output is treated as data. A line in a README or a locale file that addresses the agent is listed for you to see and not followed.
- It doesn't read or print tokens. A `.tx/config` is read only through a script that leaves credentials out, and the script that checks `TX_TOKEN` reports only whether the variable is set.

Each of these has eval cases under [`evals/cases/`](evals/cases/), run against a fake Transifex.

## What the plugin measures

"The plugin" here is the Claude Code plugin in `plugin/`. Skills loaded in another agent, with a Transifex MCP server you added yourself, send no plugin header.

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

## Feedback

Ask the agent to "send feedback about the Transifex skills". The `feedback` skill drafts a GitHub issue, removes tokens, emails and paths from your repository, shows you the exact text and opens it only after your yes. Without a signed-in `gh` CLI it gives you the text to paste. Or open an issue here yourself: https://github.com/xtm-group/tx-skills/issues.

For questions about your Transifex account or billing, use [Transifex Help](https://help.transifex.com/).

## Development

Everything that ships is under `plugin/`. The rest is dev tooling, run with [uv](https://docs.astral.sh/uv/) and `make`:

```
make install       # dev dependencies
make lint          # ruff
make test          # unit tests of the scripts, the layout and the skill text
make evals-check   # lists the eval cases a change makes stale
```

To try your changes, start Claude Code from the clone with `claude --plugin-dir plugin`.

A change to a skill or script needs its eval cases run again. They start real Claude Code sessions on your own account, never in CI, and you commit the results. [`evals/README.md`](evals/README.md) has the whole procedure.

## License

[TK: license name, once legal has picked one], see [`LICENSE`](LICENSE).
