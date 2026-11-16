---
name: run-evals
description: Runs, reruns and checks the plugin's eval cases, reads their reports and adds a case. Use when asked to run the evals, rerun failed cases, check or re-stamp eval results, read an eval report or add an eval case in this repo.
---

Read `evals/README.md` first: it holds the setup, the rules for results and thresholds, and how to add a case.

Every command is a `make` target. `make evals` and `make evals-skip-run` take `CASE=<skill>/<behaviour>` or `SKILL=<skill>`; only `make evals` takes `ARGS`, and `ARGS=--list` shows what would run without a model session.

```
make evals                      # the stale and new cases
make evals CASE=<skill>/<behaviour> ARGS=--list
make evals-rerun-failed         # the failed runs of the last run
make evals-rerun-failed RUN=evals/runs/<utc>
make evals-check                # what CI runs, no model
make evals-skip-run SKILL=<skill>
```

A run starts a real session on the developer's account or API key and costs money. Run `make evals ARGS=--list` first, say what would run and its cost, and start the run once the developer agrees. The login lives in `.env`, which you leave unread; `make evals-setup` reports whether one is set.
