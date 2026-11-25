# Transifex Localization Skills

Harvest context from your app so translators can see where strings appear and what constraints apply. From Claude Code, you can capture screenshots mapped to strings, add translator notes and character limits, check locale files, and sync source strings and translations with Transifex. The skills also guide you through connecting your Git repository (GitHub, GitLab, Bitbucket or Azure Repos) in Transifex, so translation pull requests can go through your existing CI/CD checks.

The first public release is [v1.0.0](https://github.com/xtm-group/transifex-localization-skills/releases/tag/v1.0.0).

## Quickstart

You’ll need Claude Code, Python 3.9 or later on your PATH, and a [Transifex account](https://www.transifex.com/). The locale-file scripts use Python’s standard library.

1. Open Claude Code in your app’s repository and run these commands inside the session:

   ```text
   /plugin marketplace add xtm-group/transifex-localization-skills
   /plugin install transifex@transifex-localization-skills
   ```

2. Run `/mcp`, select `plugin:transifex:transifex`, and choose **Authenticate**. Finish signing in in your browser.
3. Try **“Check my locale files and summarize any issues. Don’t change any files.”**

To set up the full workflow, ask **“Localize this app with Transifex.”** Claude inspects the repository, shows the setup options that fit, and asks which one you want and whether to include context for translators. It then presents a plan for your approval. You can approve the whole plan, approve selected steps, or skip a step.

The marketplace install bundles the skills and configures the Transifex MCP server. `xtm-group/transifex-localization-skills` is the GitHub repository and `transifex-localization-skills` is the marketplace name used in the install command.

## Example prompts

- “Push the source strings to Transifex.”
- “How far along are the translations?”
- “Pull the German and French translations.”
- “Add screenshots of the checkout pages for translators.”

## Skills

| Skill | What it does |
| --- | --- |
| `localize` | Assesses the repository, explains applicable setup options, and coordinates the approved workflow. |
| `localization-checks` | Checks locale files for issues such as invalid syntax, placeholder mismatches, plural issues, and keys missing from the source. Finds hard-coded strings and can wrap them using the app’s i18n framework. |
| `connect` | Helps you authenticate, create or link a Transifex project, and configure the selected setup. |
| `sync` | Pushes and pulls source strings and translations, reports translation progress, and explains sync errors. |
| `localization-context` | Adds context for translators through notes, character limits, string instructions, or screenshots mapped to strings. |
| `feedback` | Drafts a GitHub issue for a bug report or feature request and asks for approval before posting. |

## Setup options

| Setup | When to use it |
| --- | --- |
| **File-based** | Your app stores strings in locale files and you want to push and pull them on demand. The optional [Transifex CLI](https://github.com/transifex/cli) runs these operations locally. The MCP server also supports file sync. |
| **Git integration (GitApp)** | The skill guides you through setting up the Git integration in Transifex for GitHub, GitLab (including self-managed), Bitbucket or Azure Repos. Once connected, Transifex reads source files from your repository and opens pull requests with translations. |
| **Native** | Your app uses the Transifex Native SDK or is eligible for a new Native setup. Push strings from code with the Native SDK CLI and deliver translations to the app over the air. Review and approve the diff before Claude marks strings in your code. |

Screenshot capture uses a local Chromium installation (about 690 MB) and a POSIX shell. On Windows, use Git Bash for this step.

## Locale-file checks

| Check method | Formats |
| --- | --- |
| **Parser-backed** | JSON, Structured JSON, ARB, YAML, PO, Android XML, XLIFF |
| **Best effort, using the agent’s file reading** | Apple `.strings` and `.stringsdict`, `.xcstrings`, RESX, `.properties`, Chrome JSON, PHP arrays |

The skills can wrap hard-coded strings for i18next, react-intl, vue-i18n, Angular i18n, and Django gettext.

## Approvals and data handling

- Review proposed file edits as diffs and proposed Transifex changes before approving them. The workflow flags sync operations that could overwrite local edits or changes in Transifex.
- The skills treat repository files, Transifex content, and tool output as inputs to analyze. They use a helper to inspect `.tx/config` with credentials omitted and to check whether `TX_TOKEN` is set without printing its value.
- Depending on the workflow you approve, source strings, translations, and translator context such as screenshots may be sent to Transifex.
- The skills send no independent telemetry. The bundled MCP configuration sends the plugin name and version in the `X-Transifex-Plugin` header. For each tool call, the Transifex MCP server logs the tool name, organization and project IDs, client app, authentication type, outcome, error class when applicable, and plugin name and version when provided. These log records exclude translation text, file and repository contents, paths, credentials, and user names or email addresses.

## Authentication with an API token

Browser sign-in is the default. For token-based authentication, [create a Transifex API token](https://app.transifex.com/user/settings/api/), set it as `TX_TOKEN` in the environment where you launch the agent, and ask the agent to connect using a token. Configure your MCP client to send the header `Authorization: Bearer ${TX_TOKEN}`. Keep the token value out of prompts and checked-in configuration.

## Updates and troubleshooting

To update the plugin, refresh the marketplace and then update the plugin. Run these commands from your shell:

```sh
claude plugin marketplace update transifex-localization-skills
claude plugin update transifex@transifex-localization-skills
```

Restart your session to apply the update.

- **Plugin missing from `/plugin`** — Check whether `transifex-localization-skills` appears under **Marketplaces** and whether `transifex` is enabled for your installation scope.
- **MCP server missing from `/mcp`** — Confirm the plugin is enabled, then reload plugins or start a new session.
- **Locale-file checks fail to start** — Check that Python 3.9 or later is on the PATH used to launch Claude Code.

See [Claude Code’s plugin documentation](https://code.claude.com/docs/en/plugins/install) for help with installation scopes and updates.

## Other agents

Claude Code is the tested client. Manual setup on another agent requires support for `SKILL.md` skills, HTTP MCP servers, local command execution, and file editing.

1. Clone `https://github.com/xtm-group/transifex-localization-skills.git`.
2. Load the skills from `plugin/skills/` using your agent’s instructions. Keep the `plugin/` directory intact so the skills can find their companion scripts.
3. Add an HTTP MCP server named `transifex` at `https://mcp.transifex.ai/mcp` and authenticate.

To update a manual installation, pull the latest changes and start a new agent session.

## Feedback and support

Ask **“Send feedback about the Transifex skills”** to draft an issue. The skill shows you the draft and can submit it with an authenticated GitHub CLI after you approve. You can also open an issue directly. [GitHub Issues](https://github.com/xtm-group/transifex-localization-skills/issues)

For Transifex account or billing questions, visit [Transifex Help](https://help.transifex.com/).

## Development

From the repository root, use `make install`, `make lint`, and `make test` to install development dependencies and run local checks. Launch Claude Code with `claude --plugin-dir ./plugin` to try local changes. See [the eval guide](evals/README.md) for workflow evaluation.

## License

[Apache License 2.0](LICENSE)
### Publishing a release

Engineering owns the release. Prepare a PR that updates `plugin/.claude-plugin/plugin.json`
and the `X-Transifex-Plugin` header in `plugin/.mcp.json` to the same final
version greater than the latest published version, with release notes and any
migration information. Run the full release
evals (`make evals ARGS=--release`) and verify a clean install before merging.
Because this marketplace uses `./plugin` on `master`, merging the version bump
can make the build available to marketplace users immediately.

After merging, an engineer with permission to run workflows starts **Publish
GitHub release** from `master` in GitHub Actions. It checks the version and MCP
header, runs lint, tests, typechecking and plugin validation, then creates a
GitHub release and a `v<version>` tag on the exact checked commit. The workflow
uses generated release notes; review and edit them to include user-visible changes,
limitations and migration steps. It does not run model evals or publish to the
Anthropic directory. If the tag already exists or `master` advances during verification, it stops.
If creating the release fails after the tag is created, inspect the tag and
complete the GitHub release manually using that existing tag.

Once the Anthropic directory listing is live, the release owner or another person
with portal access changes its tracked tag to the same `v<version>`, checks the
scanned commit and findings, and completes any required publish or review steps.
Record the directory as pending until published. Verify a fresh install and an
upgrade through each live channel, including authentication, a read-only locale
check and translation progress. Anthropic publication may be delayed; the previous
directory version remains live until the update is published. Do not move an
existing tag: release a new version for corrections.
