# How to release

The marketplace reads the plugin from `master`. Merging a version bump can make the update available to marketplace users immediately, so finish the release checks before merging.

## Prepare the release

1. Merge the changes intended for the release and create a release branch from the latest `master`.
2. Run `make release-prepare VERSION=1.2.4`, replacing the example with a final version higher than the current version and the latest published release (or the current version itself, if it has never been released and has no changelog section yet). This updates the plugin manifest and MCP header and adds a draft to `CHANGELOG.md` from commit subjects since the most recent reachable version tag. If no tag is reachable, it uses the available history. It makes no commit, tag, push or release.
3. Edit the new changelog section for users: explain changes, limitations and migration steps, remove internal or misleading entries, and verify completeness. The draft is not a substitute for review.
4. Run the normal checks and verify a clean install. Open and review a PR containing the version and changelog updates. Merge only when ready for marketplace users. A release does not require running model evals; the separate PR CI job checks committed eval results without starting a model.

## Record the release on GitHub

After the PR is merged, open **Actions → Publish GitHub release**, select `master`, and click **Run workflow**. The workflow verifies the version and changelog, runs lint, tests, typechecking and plugin validation, then creates a tag such as `v1.2.4` on the checked commit and a GitHub release containing that version's changelog notes. It does not run model evals.

The tag identifies the exact code in the release, so someone can inspect or refer back to that version later. The GitHub release gives users a versioned page with the reviewed changelog, making it easier to see what changed. Neither is technically required for the marketplace to read the plugin from `master`; this project uses them to keep a durable, discoverable record of each release. This step happens after the marketplace can already see the update.

The workflow stops if `master` advances during verification or the tag already exists. If the tag is created but the release fails, inspect the tag and complete the GitHub release using that existing tag. Do not move a published tag; use a new version for corrections. Verify a fresh marketplace install and an upgrade after release.
