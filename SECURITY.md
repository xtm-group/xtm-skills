# Security

## Reporting a vulnerability

Report it privately through GitHub's [private vulnerability reporting](https://github.com/xtm-group/transifex-localization-skills/security/advisories/new). Please do not open a public issue.

## Scope

In scope is the plugin in `plugin/`: the skills and the scripts that run on users' machines. The dev tooling, the evals and the tests are out of scope.

## Supported versions

Only the latest version on `master` is supported.

## Vulnerability scanning

CI scans the dev dependencies in `uv.lock` and the Playwright version the screenshot reader installs. It does not scan Playwright's own dependencies, which are resolved when it installs, or the Chromium build it downloads. Both change only when the Playwright version is bumped.
