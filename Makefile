# Eval runs read .env (copy .env.example, or run `make evals-setup`); only the
# targets that start a session get the login.
-include .env
evals evals-rerun-failed: export CLAUDE_CODE_OAUTH_TOKEN := $(CLAUDE_CODE_OAUTH_TOKEN)
evals evals-rerun-failed: export ANTHROPIC_API_KEY := $(ANTHROPIC_API_KEY)

.PHONY: install lint format test coverage evals evals-rerun-failed evals-check evals-setup release-prepare

release-prepare:
	@uv run python tools/prepare_release.py prepare "$(VERSION)"

install:
	uv sync --locked

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff check --fix .
	uv run ruff format .

# PYTEST_ARGS="-n 0" runs the tests one after another, for debugging
PYTEST_ARGS ?= -n auto

test:
	uv run pytest $(PYTEST_ARGS)

# The tests with branch coverage of plugin/ and tools/: lists the files with
# missed lines and fails below the floor in pyproject.toml. Run the whole
# suite: a partial run fails it. CI measures everywhere except 3.9.
coverage:
	uv run pytest $(PYTEST_ARGS) --cov

# Run eval cases against the plugin and write evals/runs/<utc>/report.json. A
# failed run is retried only with ARGS="--retries N" (none by default), and a
# case that passes is recorded in evals/results/. With no CASE or SKILL only what
# evals-check would fail on runs: a case added or edited since origin/master, and a gate case whose run keys changed (with --release or --repeat, every case).
#   make evals                      # what evals-check lists
#   make evals CASE=<name>          # one case: <skill>/<behaviour>
#   make evals CASE="<name> <name>" # several
#   make evals SKILL=<skill>        # a skill's cases
#   make evals BASE=<ref>           # compare with <ref>, as evals-check does
#   make evals ARGS="--repeat 3"    # any other run_evals.py option
evals:
	uv run python tools/run_evals.py $(foreach c,$(CASE),--case $(c)) $(foreach s,$(SKILL),--skill $(s)) $(if $(BASE),--base $(BASE)) $(ARGS)

# Run only the failed and error cases of the last run (or of RUN) and write
# the new results into that run's report.json.
#   make evals-rerun-failed
#   make evals-rerun-failed RUN=evals/runs/<utc>
evals-rerun-failed:
	uv run python tools/run_evals.py --rerun-failed$(if $(RUN),=$(RUN))

# Without a model run: list what CI would fail on, with the command to run it
# (exit 1 when there is something). Compares with origin/master; BASE=<ref> changes it.
#   make evals-check
#   make evals-check ARGS=--stale   # every stale case, not only what CI checks
evals-check:
	uv run python tools/run_evals.py check$(if $(BASE), --base $(BASE)) $(ARGS)

# Create .env from .env.example when missing and say what is left to fill in.
evals-setup:
	@[ -f .env ] || { cp .env.example .env; echo "Created .env from .env.example."; }
	@key=$$(grep -c '^ANTHROPIC_API_KEY=.' .env); tok=$$(grep -c '^CLAUDE_CODE_OAUTH_TOKEN=.' .env); \
	if [ "$$key" -gt 0 ] && [ "$$tok" -gt 0 ]; then \
		echo "Both are set in .env: the API key is used (Claude Code prefers it)."; \
	elif [ "$$key" -gt 0 ]; then \
		echo "Evals will bill the API key in .env."; \
	elif [ "$$tok" -gt 0 ]; then \
		echo "Evals will run on your Claude account (the token in .env)."; \
	else \
		echo "Fill in one value in .env:"; \
		echo "  1. In a normal terminal (not inside Claude Code) run: claude setup-token"; \
		echo "  2. Sign in with your Claude account in the browser."; \
		echo "  3. Copy the printed sk-ant-oat... token into .env as CLAUDE_CODE_OAUTH_TOKEN=<token>"; \
		echo "  Never commit or share it. Or set ANTHROPIC_API_KEY=<key> to use API billing."; \
	fi
