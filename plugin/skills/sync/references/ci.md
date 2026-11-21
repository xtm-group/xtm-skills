# Sync in CI

`SKILL.md` sends you here when the developer asks for a CI job that pushes source strings or pulls translations on its own. This step runs no push or pull: it writes CI config, and each file it writes is a write under rule 1.

Before writing, read the CI system the repo already uses (`.github/workflows/`, `.gitlab-ci.yml` or another) and its install and build steps. Write the job for that system with the repo's own install step; the examples below are GitHub Actions. Find the setup type the way `SKILL.md`'s GitApp and Native steps do; otherwise it is file-based.

## Every setup type

- `<default branch>` is the branch the developer named. Otherwise, before the preview, run `git symbolic-ref --short refs/remotes/origin/HEAD` once: the branch is its output without the `origin/` prefix, and when it fails, ask which branch. Never assume `main`.
- Push source only on a push to the default branch, filtered to the source paths and the sync config (`.tx/config`, or the Native app's `package.json`), never on pull requests: pull requests from forks get no secrets, and a branch push shows unreviewed strings to translators.
- One run at a time, `concurrency: {group: <job>, cancel-in-progress: false}`: two merges close together never let the older commit's push land last.
- When the commands run from a folder other than the repo root (the folder that holds `.tx/config`, or native.md's app folder), set `working-directory:` on each step to it and start each `paths` entry with it: `paths` are read from the repo root.
- Credentials come from the CI secret store, passed with `env:` on the step that needs them, never written in a file. You can't add secrets: end with each secret's name and where to add it (GitHub: Settings → Secrets and variables → Actions, or `gh secret set <NAME>`), never a value. A token pasted in chat is "the token you pasted" in every reply, the refusal and the rotation advice included: rule 8 applies.
- Say the file needs a commit and a merge into the default branch to take effect; you don't commit, push or merge.

## File-based (`tx` CLI)

Secret: `TX_TOKEN`. A CI runner has no `~/.transifexrc`, so `tx` sends `TX_TOKEN` to `https://rest.api.transifex.com` unless `TX_HOSTNAME` or `--hostname` names another host; `.tx/config`'s `[main] host` doesn't change it there. Before writing, check the job you write and the repo's existing workflows: a `TX_HOSTNAME` or `--hostname` with a host other than `https://rest.api.transifex.com` stops this step unless the developer confirmed that host by name.

`tx push` sends only source files, and each upload deletes from Transifex every string that is no longer in that source file, with its translations, with no preview in CI. Say so in the reply, naming the source files the job watches.

Install a pinned `tx` release, checked against its SHA-256 from the release's `checksums.txt`, outside the checkout, or a pull job commits the binary: the job holds `TX_TOKEN`, so it never runs a script or binary that can change under it.

```yaml
on:
  push:
    branches: [<default branch>]
    paths: [.tx/config, <each source_file of .tx/config>]
permissions: {contents: read}
concurrency: {group: transifex-push, cancel-in-progress: false}
jobs:
  push-source:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: |
          curl -fsSLo tx.tgz https://github.com/transifex/cli/releases/download/v1.6.17/tx-linux-amd64.tar.gz
          echo '002dec5b9e71248a7e6a0808118e9da940205828d5a33ce88e04bb57a967164d  tx.tgz' | sha256sum -c -
          tar xzf tx.tgz tx
        working-directory: ${{ runner.temp }}
      - run: '"$RUNNER_TEMP/tx" push'
        env:
          TX_TOKEN: ${{ secrets.TX_TOKEN }}
```

To pull on a schedule, run `tx pull -f`: a fresh checkout makes every local file look newer than Transifex's, so a plain `tx pull` skips them all. Add `-a` when the developer wants languages that have no local file yet. The job commits to one branch, force-pushes it, and opens a pull request only when none is open for it:

```yaml
on:
  schedule:
    - cron: '0 3 * * *'
permissions: {contents: write, pull-requests: write}
concurrency: {group: transifex-pull, cancel-in-progress: false}
jobs:
  pull-translations:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: |
          curl -fsSLo tx.tgz https://github.com/transifex/cli/releases/download/v1.6.17/tx-linux-amd64.tar.gz
          echo '002dec5b9e71248a7e6a0808118e9da940205828d5a33ce88e04bb57a967164d  tx.tgz' | sha256sum -c -
          tar xzf tx.tgz tx
        working-directory: ${{ runner.temp }}
      - run: '"$RUNNER_TEMP/tx" pull -f'
        env:
          TX_TOKEN: ${{ secrets.TX_TOKEN }}
      - run: |
          test -n "$(git status --porcelain)" || exit 0
          git config user.name 'github-actions[bot]'
          git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
          git switch -C transifex-translations
          git add -A
          git commit -m 'Update translations from Transifex'
          git push -f origin transifex-translations
          open=$(gh pr list --head transifex-translations --json number --jq length)
          [ "$open" = 0 ] || exit 0
          gh pr create --fill --base <default branch>
        env:
          GH_TOKEN: ${{ github.token }}
```

That needs the repo setting "Allow GitHub Actions to create and approve pull requests". A pull request opened with `GITHUB_TOKEN` starts no workflows, so the repo's checks don't run on it unless the job uses a GitHub App token or a personal access token: say so.

## Native

Secrets: `TRANSIFEX_TOKEN` and `TRANSIFEX_SECRET`. Put them on the push step only, never on the job or a build step: a bundler can inline environment variables into the app (Vite's `envPrefix`).

- JavaScript: after the install step, run `<runner> push <pattern> --no-color`, with `<runner>` and `<pattern>` as native.md finds them, in a step whose `working-directory:` is the app folder instead of native.md's `( cd … )` form. A check on pull requests needs no secrets: `<runner> push <pattern> --fake --no-color` parses the code and sends nothing.
- Django: after the install step, `python manage.py transifex push` with `working-directory:` the folder that holds `manage.py`, with the credentials in the variables the settings read.
- No `--purge` or `--do-not-keep-translations` in CI: a delete needs the developer's yes each time.
- No pull job: the app gets translations over the air. A pull belongs in CI only when the app bundles translations for offline use.

## GitApp

No sync job: GitApp reads source from the default branch and sends translations back as pull requests or commits. Say that, and check only that the repo's pull request checks run on GitApp's pull requests: no `pull_request` branch or author filter that leaves them out.
