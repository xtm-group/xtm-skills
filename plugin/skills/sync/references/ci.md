# Sync in CI

`SKILL.md` sends you here when the developer asks for a CI job that pushes source strings or pulls translations on its own. This step runs no push or pull: it writes CI config, and each file it writes is a write under rule 1.

Before writing, read the CI system the repo already uses (`.github/workflows/`, `.gitlab-ci.yml` or another) and its install and build steps. Write the job for that system with the repo's own install step; the examples below are GitHub Actions. Find the setup type the way `SKILL.md`'s GitApp and Native steps do; otherwise it is file-based.

## Every setup type

- Push source only on a push to the default branch, filtered to the source paths, never on pull requests: pull requests from forks get no secrets, and a branch push shows unreviewed strings to translators.
- Credentials come from the CI secret store, passed with `env:` on the step that needs them, never written in a file. You can't add secrets: end with each secret's name and where to add it (GitHub: Settings → Secrets and variables → Actions, or `gh secret set <NAME>`), never a value.
- No `--purge` or `--do-not-keep-translations` in CI: a delete needs the developer's yes each time.
- Say the file needs a commit and a merge into the default branch to take effect; you don't commit, push or merge.

## File-based (`tx` CLI)

Secret: `TX_TOKEN`. The install script puts `tx` in the current folder, so install outside the checkout, or a pull job commits the binary:

```yaml
on:
  push:
    branches: [<default branch>]
    paths: [<each source_file of .tx/config>]
jobs:
  push-source:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: cd "$RUNNER_TEMP" && curl -o- https://raw.githubusercontent.com/transifex/cli/master/install.sh | bash
      - run: '"$RUNNER_TEMP/tx" push'
        env:
          TX_TOKEN: ${{ secrets.TX_TOKEN }}
```

`tx push` pushes only source files and `tx pull` only translations, unless given flags. To pull on a schedule (`on: schedule`), commit the pulled files to a branch and open a pull request with `gh pr create`. That needs `permissions: contents: write, pull-requests: write` and the repo setting "Allow GitHub Actions to create and approve pull requests". A pull request opened with `GITHUB_TOKEN` starts no workflows, so the repo's checks don't run on it unless the job uses a GitHub App token or a personal access token: say so.

## Native

Secrets: `TRANSIFEX_TOKEN` and `TRANSIFEX_SECRET`. Put them on the push step only, never on the job or a build step: a bundler can inline environment variables into the app (Vite's `envPrefix`).

- JavaScript: after the install step, run `<runner> push <pattern> --no-color`, with `<runner>` and `<pattern>` as native.md finds them. A check on pull requests needs no secrets: `<runner> push <pattern> --fake --no-color` parses the code and sends nothing.
- Django: after the install step, `python manage.py transifex push` from the folder that holds `manage.py`, with the credentials in the variables the settings read.
- No pull job: the app gets translations over the air. A pull belongs in CI only when the app bundles translations for offline use.

## GitApp

No sync job: GitApp reads source from the default branch and sends translations back as pull requests or commits. Say that, and check only that the repo's pull request checks run on GitApp's pull requests: no `pull_request` branch or author filter that leaves them out.
