# GitApp setup: push and pull

`SKILL.md` sends you here when the repo's setup is GitApp. Run no push, pull, fetch or `tx` command, and write nothing. `<branch>` is the default branch: one the developer named, else `git symbolic-ref --short refs/remotes/origin/HEAD` without its `origin/` prefix, else "your default branch". Never run `git fetch`, `pull`, `push`, `commit` or `merge`.

Say, in at most 6 lines, each quoted line exactly, filling in only the `<placeholders>`:
1. "With GitApp, nothing is pushed or pulled from your editor: Transifex syncs with your Git host."
2. "GitApp reads source files only from `<branch>`. Commit your changes and merge them into `<branch>`; I don't commit, push or merge."
3. "Translations come back as pull requests against `<branch>` (or commits, if the link is set to commit directly)."
4. Only when a translation push or a source pull was asked for: "Pushing translations or pulling source isn't available with GitApp."
5. Only for a translation push, the Transifex editor line of common-steps.md: "Make this change in the Transifex editor: <address>", the address being `https://app.transifex.com/<org>/<project>/` written bare (no backticks, no link), or `https://app.transifex.com/` when the project is unknown.
6. "To check the GitApp link, ask the connect skill for the GitApp status; translation progress is in your project in Transifex."
