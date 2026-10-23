"""Which setup types fit a repo: file-based, GitApp and Native.

File-based fits every repo. GitApp fits when the git remote used is on a
supported host, or on an unknown host the developer confirmed is a self-hosted
GitHub Enterprise or GitLab server. Native fits an app only on a closed list of
stacks, and fits the repo only when it fits every chosen app.

Everything here works on facts already read from the repo; nothing is read from
disk and nothing is changed. Standard library only; no network access.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Mapping, Optional

import assess_files

# The Angular majors a Native SDK release supports.
NATIVE_ANGULAR_MAJORS = (12, 13, 14, 15, 16, 19)

# Bundlers that make a plain JavaScript app a web app.
NATIVE_BUNDLERS = ("vite", "webpack", "parcel", "rollup", "esbuild")

# What a `git_host` answer turns an unknown host into.
SELF_HOSTED_SERVICES = {
    "github-enterprise": "GitHub Enterprise",
    "gitlab-self-managed": "GitLab (self-managed)",
}

# Why a stack does not fit Native, the first that applies wins.
_REASON_STACKS = (
    "android",
    "ios",
    "react-native",
    "flutter",
    "svelte",
    "nextjs",
    "nuxt",
    "remix",
    "astro",
)

_PLAIN_STACKS = ("javascript", "typescript")
_HTML_SUFFIXES = (".html", ".htm")


def _has_html(files: Iterable[str]) -> bool:
    return any(
        os.path.splitext(path)[1].lower() in _HTML_SUFFIXES
        and not assess_files.is_test_file(path)
        for path in files
    )


def _fits(sdk: str, angular: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {"fits": True, "sdk": sdk, "reason": None, "angular": angular}


def _does_not_fit(
    reason: str, angular: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    return {"fits": False, "sdk": None, "reason": reason, "angular": angular}


def native_for_app(
    app: Mapping[str, Any],
    files: Iterable[str],
    dependencies: Mapping[str, str],
    angular: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Whether Native fits one app.

    `app` has `stacks`, `mobile` and `server_rendered`. `files` are the
    repo-relative paths that belong to the app and `dependencies` its package
    names. `angular` is the Angular major read for the app (`major`, `version`,
    `source`), or `None` when none was read.

    Returns `{"fits", "sdk", "reason", "angular"}`: `sdk` is `javascript` or
    `django` for a fitting app, `reason` names why it does not fit, and
    `angular` is the given major entry for an Angular app (all `None` when it
    was not read) and `None` for any other app.
    """
    stacks: List[str] = list(app.get("stacks", []))
    # A Django app keeps the Django SDK, whatever was merged into it.
    if "django" in stacks:
        return _fits("django")
    plain = not app.get("mobile") and not app.get("server_rendered")
    if plain and "angular" in stacks:
        entry: Dict[str, Any] = {"major": None, "version": None, "source": None}
        if angular is not None:
            entry = dict(angular)
        value = entry.get("major")
        if value in NATIVE_ANGULAR_MAJORS:
            return _fits("javascript", entry)
        if value is None:
            return _does_not_fit("angular-version-unknown", entry)
        return _does_not_fit("angular-version", entry)
    if plain and ("react" in stacks or "vue" in stacks):
        return _fits("javascript")
    if (
        plain
        and "javascript" in stacks
        and all(stack in _PLAIN_STACKS for stack in stacks)
        and (_has_html(files) or any(name in dependencies for name in NATIVE_BUNDLERS))
    ):
        return _fits("javascript")
    for stack in _REASON_STACKS:
        if stack in stacks:
            return _does_not_fit(stack)
    if "python" in stacks:
        return _does_not_fit("python-without-django")
    return _does_not_fit("unsupported-stack")


def gitapp_fit(
    git: Mapping[str, Any], git_host: Optional[str] = None
) -> Dict[str, Any]:
    """Whether GitApp fits, from `assess_gitinfo.read_git`'s result.

    Uses `git`, `remotes` and `remote` (the name of the remote used).
    `git_host` is the developer's answer for an unknown host
    (`github-enterprise`, `gitlab-self-managed` or `none`); it is ignored for
    any other host. Returns `{"fits": True, "service"}` or `{"fits": False,
    "reason"}` with `no-git`, `no-remote`, `unsupported-host` or `unknown-host`
    (not answered yet).
    """
    if not git.get("git"):
        return {"fits": False, "reason": "no-git"}
    used = git.get("remote")
    remote = next((r for r in git.get("remotes", []) if r.get("name") == used), None)
    if used is None or remote is None:
        return {"fits": False, "reason": "no-remote"}
    status = remote.get("host_status")
    if status == "supported":
        return {"fits": True, "service": remote.get("service")}
    if status == "unknown":
        if git_host in SELF_HOSTED_SERVICES:
            return {"fits": True, "service": SELF_HOSTED_SERVICES[git_host]}
        if git_host == "none":
            return {"fits": False, "reason": "unsupported-host"}
        return {"fits": False, "reason": "unknown-host"}
    return {"fits": False, "reason": "unsupported-host"}


def _per_app(native: Mapping[str, Any]) -> Dict[str, Any]:
    if native.get("fits"):
        return {"fits": True, "sdk": native.get("sdk")}
    entry: Dict[str, Any] = {"fits": False, "reason": native.get("reason")}
    if native.get("reason") == "angular-version":
        entry["angular_major"] = (native.get("angular") or {}).get("major")
    return entry


def compute(
    apps: Iterable[Mapping[str, Any]],
    git: Mapping[str, Any],
    choices: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """The `fit` block: file-based, GitApp and Native for the chosen apps.

    `apps` are the assessment's apps, each with an `id` and the `native` entry
    of `native_for_app`. `git` is `assess_gitinfo.read_git`'s result. `choices`
    may hold `apps` (a list of ids; unset or `None` means every app) and
    `git_host`. Native fits only when it fits every chosen app, whatever setup
    an app already has; the first chosen app that does not fit, in the order of
    `apps`, gives `reason` and `app` (and `angular_major` for `angular-version`).
    `sdk` is set when every chosen app uses the same one. A selection that
    leaves no app (an empty list, only unknown ids) raises `ValueError`.
    """
    choices = choices or {}
    everything = list(apps)
    wanted = choices.get("apps")
    if wanted is None:
        chosen = everything
    else:
        chosen = [a for a in everything if a["id"] in wanted]
    if not chosen:
        raise ValueError("no app is chosen")
    ids = [a["id"] for a in chosen]

    per_app = {a["id"]: _per_app(a["native"]) for a in chosen}
    native: Dict[str, Any] = {"fits": True, "apps": ids}
    failing = next((a for a in chosen if not a["native"].get("fits")), None)
    if failing is not None:
        native["fits"] = False
        native["reason"] = failing["native"].get("reason")
        native["app"] = failing["id"]
        if native["reason"] == "angular-version":
            native["angular_major"] = per_app[failing["id"]]["angular_major"]
    else:
        sdks = {entry["sdk"] for entry in per_app.values()}
        if len(sdks) == 1:
            native["sdk"] = next(iter(sdks))
    native["per_app"] = per_app

    return {
        "file-based": {"fits": True, "apps": ids},
        "gitapp": gitapp_fit(git, choices.get("git_host")),
        "native": native,
    }
