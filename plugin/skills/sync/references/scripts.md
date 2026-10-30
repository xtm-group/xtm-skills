# Running scripts

## Find Python

Do it before the first script and reuse the result for the session.

1. Try `python3`, then `py -3` (the Windows launcher), then `python`, each with `-c "import sys; print(sys.version_info >= (3, 9))"`.
2. The first that prints `True` is the interpreter. A command that fails, prints `False`, or opens the Windows Store placeholder doesn't count.

## If none works

1. Say so and show the install command for the system:
   - Windows: `winget install Python.Python.3.13`.
   - macOS: `xcode-select --install`, or `brew install python` when Homebrew is present.
   - Linux: the package manager's `python3` package, for example `sudo apt install python3`.
2. The install is a write: run it only after the preview and an explicit yes, then find Python again.
3. On a no, stop the step that needed the script, say what was not done, and don't do the script's work by other means.

## Run

- Run each script as `<interpreter> -I -B <path> <args>`. Never read a script into context.
- Quote `<path>` and every argument with single quotes, each `'` in `<path>` written as `'\''`. A command line a reference writes out in full (`--exit $?`) is run as written there. Never pass a path or name from the repo that holds a single quote: name it in one line and skip it.
- Build `<path>` as an absolute path from this skill's base directory, the folder holding its `SKILL.md`: `scripts/<name>` for this skill's scripts, `../../scripts/<name>` for shared ones. Never run a script relative to the working directory.
- Each script prints exactly one JSON value of at most 4 KB. A larger result goes to a file, and the script prints the file's path and counts. On failure it prints a JSON value with `error` and exits non-zero.
