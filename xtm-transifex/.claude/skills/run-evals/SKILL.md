---
name: run-evals
description: Runs, reruns and checks the plugin's eval cases, reads their reports and adds a case. Use when asked to run the evals, rerun failed cases, check eval results, read an eval report or add an eval case in this repo.
---

Read `evals/README.md` first: it holds the setup, the rules for results and thresholds, and how to add a case.

To add or edit a case, follow the guide's "Add a case": check that the change needs a case and that none already reaches the behaviour, then run it once (what CI needs). Advice, not a CI rule: run a case you add with `ARGS="--repeat 3"` and commit it only when all three runs pass, to catch a flaky case; a case you only tune needs one pass.

Every command is a `make` target. `make evals` takes `CASE=<skill>/<behaviour>`, `SKILL=<skill>` and `ARGS`; with none it runs what `make evals-check` lists; and `ARGS=--list` shows what would run without a model session.

```
make evals                      # what CI would fail on
make evals CASE=<skill>/<behaviour> ARGS=--list
make evals-rerun-failed         # the failed runs of the last run
make evals-rerun-failed RUN=evals/runs/<utc>
make evals-check                # what CI runs, no model
```

A run starts a real session on the developer's account or API key and costs money. Run `make evals ARGS=--list` first, say what would run and its cost, and start the run once the developer agrees. The login lives in `.env`, which you leave unread; `make evals-setup` reports whether one is set.
