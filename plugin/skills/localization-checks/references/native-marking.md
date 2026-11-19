# Native marking

The fixed lines and the package manager of the Native marking steps (M1 to M5). Read only on that route. Edit-loop lines not listed here are in `report.md`.

## Lines

- **Explanation:** "Native keeps your strings in the code and doesn't use your locale files. Strings already wrapped and your locale files stay as they are, nothing is deleted, and existing translations aren't moved to the Native project in this version."
- **Preview header:** "Batch <n> of <N>: marks <s> strings in <f> files with the Transifex Native SDK (<profile>)." ("1 file" for one.) With the initialization added: "Adds the SDK initialization in `<entry>`." The preview ends with "Mark <s> strings? yes / no" ("Mark 1 string? yes / no" for one), `<s>` being the strings this batch marks, each counted, also two on one line: not the number of `items`.
- **Setup only** (no string to mark): the header is "Adds the Transifex Native SDK setup in <files>." and the question "Add the SDK setup? yes / no".
- **Not marked,** one line per item: "<file>:<line> not marked: <reason>. It stays in the report."
- **Applied:** "Applied: <s> strings marked in <f> files. Strings left in the changed files: <n>." Then, once: "The app shows its source strings until it sets a language."
- **Declined:** "No file was changed; the <s> strings of this batch stay in the report."
- **Continue question:** "Continue with batch <n> of <N> (<s> strings in <f> files)? yes / no"
- **Native declined:** "No file was changed; the strings stay in the report."
- **Not offered:** "Native isn't available for <stack> in this version; I marked nothing."
- **Install line:** "1. Run `<command>` in `<folder>`: adds <packages> to `<manifest>` and installs them. It uses the network." For pip, item 1 is "`requirements.txt`: add `transifex-python>=3,<4`" and item 2 is "Run `<command>` in `<folder>`: installs it. It uses the network."
- **By hand:** "`<file>` holds a literal Transifex credential, so I didn't read or change it. Rotate that secret in Transifex and read it from the environment; then add these lines yourself:" and the reference's lines.
- **Couldn't check:** "`<file>` couldn't be checked for credentials (<reason>), so I didn't read or change it; add these lines yourself:" and the reference's lines.
- **Not installed:** "The app needs `<command>` before it builds with the SDK."
- **No package manager:** "Add <packages> to your dependencies and install them."
- **Next step:** "Next, I can set up the Native project and its credentials (connect)."

## Package manager

The nearest lock file at or above the app folder (a workspace keeps it at its root), else the app's manifest. A package counts as installed when `node_modules/<package>/package.json` exists in the app folder or a folder above it.

| Found | Manager | Command |
| --- | --- | --- |
| `package-lock.json`, or a `package.json` alone | npm | `npm install <packages>` |
| `yarn.lock`, `pnpm-lock.yaml`, `bun.lock` or `bun.lockb` | yarn, pnpm, bun | `yarn add`, `pnpm add`, `bun add` `<packages>` |
| `uv.lock`, `poetry.lock` (or `[tool.poetry]`) | uv, poetry | `uv add transifex-python`, `poetry add transifex-python` |
| `Pipfile.lock` or `Pipfile` | pipenv | `pipenv install transifex-python` |
| `requirements.txt` | pip | the `requirements.txt` line, then `<python> -m pip install "transifex-python>=3,<4"`: `<python>` is the app's `.venv`, `venv` or `env` interpreter (`<venv>/bin/python`, `<venv>\Scripts\python.exe` on Windows), else the interpreter `references/scripts.md` finds |
| none of these | none | the no package manager line |
