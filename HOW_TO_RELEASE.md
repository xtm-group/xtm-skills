# How to release

The release owner prepares and reviews a release PR. The marketplace reads the plugin from `master`, so merging the version bump can make the release available immediately, before the GitHub release is created.

1. Merge the changes intended for the release and create a release branch from the latest `master`.
2. Run `make release-prepare VERSION=1.2.4`, replacing the example with a final version higher than the current version and the latest published release. This updates the plugin manifest and MCP header and adds a draft to `CHANGELOG.md` from commit subjects since the most recent reachable version tag. If no tag is reachable, it uses the available history. It makes no commit, tag, push or release.
3. Edit the new changelog section for users: explain changes, limitations and migration steps, remove internal or misleading entries, and verify completeness. The draft is not a substitute for review.
4. Run `make evals ARGS=--release` (model evals may incur costs), run the normal checks, and verify a clean install. Open and review a PR containing the version and changelog updates. Merge only when ready for marketplace users.
5. In GitHub Actions, select **Publish GitHub release**, choose `master` and run it. It validates the metadata, runs checks, and creates a `v<version>` tag and a GitHub release using the matching changelog section. It stops if `master` advances during verification or the tag already exists. It does not run model evals.
6. Review the GitHub release and verify a fresh marketplace install and upgrade. If release creation fails after the tag is created, inspect the tag and complete the GitHub release manually using that tag; do not move the tag.
7. Once the Anthropic directory listing is live, a person with portal access selects the same tag, reviews the scanned commit and findings, and completes publication. Record it as pending until published, and verify a fresh install and upgrade. Never move a published tag; use a new version for corrections.
