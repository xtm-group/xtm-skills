"""Unit tests for the setup types that fit a repo: file-based, GitApp and Native."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import assess_fit
import assess_gitinfo
import assess_stacks
import pytest
from assess_helpers import write_files

MOBILE = ("android", "ios", "react-native", "flutter")
SERVER = ("nextjs", "nuxt", "remix", "astro")


def app(
    stacks: List[str],
    *,
    app_id: str = "root",
    path: str = ".",
    files: Optional[List[str]] = None,
    deps: Optional[Dict[str, str]] = None,
    angular: Optional[Dict[str, Any]] = None,
    server_rendered: Optional[bool] = None,
) -> Dict[str, Any]:
    """An app as the assessment stores it, with its `native` entry computed."""
    entry: Dict[str, Any] = {
        "id": app_id,
        "path": path,
        "stacks": stacks,
        "mobile": any(s in MOBILE for s in stacks),
        "server_rendered": (
            any(s in SERVER for s in stacks)
            if server_rendered is None
            else server_rendered
        ),
    }
    entry["native"] = assess_fit.native_for_app(entry, files or [], deps or {}, angular)
    return entry


def native(
    stacks: List[str],
    *,
    files: Optional[List[str]] = None,
    deps: Optional[Dict[str, str]] = None,
    angular: Optional[Dict[str, Any]] = None,
    server_rendered: Optional[bool] = None,
) -> Dict[str, Any]:
    entry = app(
        stacks,
        files=files,
        deps=deps,
        angular=angular,
        server_rendered=server_rendered,
    )
    result: Dict[str, Any] = entry["native"]
    return result


def major(value: Optional[int]) -> Dict[str, Any]:
    if value is None:
        return {"major": None, "version": None, "source": None}
    return {"major": value, "version": f"{value}.0.0", "source": "package.json"}


# -- Native, one app: every row of the table ----------------------------------


@pytest.mark.parametrize("stacks", [["javascript", "react"], ["javascript", "vue"]])
def test_react_and_vue_fit_with_the_javascript_sdk(stacks: List[str]) -> None:
    result = native(stacks)
    assert result["fits"] is True
    assert result["sdk"] == "javascript"
    assert result["reason"] is None


def test_typescript_react_fits() -> None:
    assert native(["javascript", "typescript", "react"])["fits"] is True


def test_a_fitting_app_has_no_angular_entry_unless_it_is_angular() -> None:
    assert native(["javascript", "react"])["angular"] is None


@pytest.mark.parametrize("value", [12, 13, 14, 15, 16, 19])
def test_angular_fits_on_the_supported_majors(value: int) -> None:
    result = native(["javascript", "angular"], angular=major(value))
    assert result["fits"] is True
    assert result["sdk"] == "javascript"
    assert result["angular"] == major(value)


@pytest.mark.parametrize("value", [11, 17, 18, 20, 21])
def test_angular_on_another_major_gives_angular_version(value: int) -> None:
    result = native(["javascript", "angular"], angular=major(value))
    assert result["fits"] is False
    assert result["sdk"] is None
    assert result["reason"] == "angular-version"
    assert result["angular"]["major"] == value


def test_angular_with_an_unread_major_gives_angular_version_unknown() -> None:
    result = native(["javascript", "angular"], angular=major(None))
    assert result["fits"] is False
    assert result["reason"] == "angular-version-unknown"


def test_angular_with_no_major_entry_is_unknown_too() -> None:
    result = native(["javascript", "angular"])
    assert result["fits"] is False
    assert result["reason"] == "angular-version-unknown"


def test_the_supported_angular_majors() -> None:
    assert assess_fit.NATIVE_ANGULAR_MAJORS == (12, 13, 14, 15, 16, 19)


def test_plain_javascript_with_an_html_file_fits() -> None:
    result = native(["javascript"], files=["index.html", "src/main.js"])
    assert result["fits"] is True
    assert result["sdk"] == "javascript"


@pytest.mark.parametrize("bundler", ["vite", "webpack", "parcel", "rollup", "esbuild"])
def test_plain_javascript_with_a_bundler_fits(bundler: str) -> None:
    result = native(
        ["javascript", "typescript"],
        files=["src/main.ts"],
        deps={bundler: "package.json"},
    )
    assert result["fits"] is True
    assert result["sdk"] == "javascript"


def test_a_node_command_line_package_does_not_fit() -> None:
    result = native(
        ["javascript"],
        files=["bin/cli.js", "src/index.js"],
        deps={"commander": "package.json"},
    )
    assert result["fits"] is False
    assert result["reason"] == "unsupported-stack"


def test_an_html_file_in_a_test_folder_does_not_make_a_web_app() -> None:
    result = native(["javascript"], files=["tests/page.html", "src/index.js"])
    assert result["fits"] is False


@pytest.mark.parametrize(
    "name", ["index.htm", "public/INDEX.HTM", "public/Index.Html", "index.html"]
)
def test_an_html_file_of_any_spelling_makes_a_web_app(name: str) -> None:
    result = native(["javascript"], files=[name, "src/main.js"])
    assert result["fits"] is True
    assert result["sdk"] == "javascript"


@pytest.mark.parametrize("name", ["tests/page.htm", "src/__tests__/Page.HTM"])
def test_an_htm_file_in_a_test_folder_does_not_make_a_web_app(name: str) -> None:
    result = native(["javascript"], files=[name, "src/index.js"])
    assert result["fits"] is False


def test_a_framework_with_a_bundler_is_not_plain_javascript() -> None:
    result = native(
        ["javascript", "svelte"],
        files=["src/App.svelte"],
        deps={"vite": "package.json", "svelte": "package.json"},
    )
    assert result["fits"] is False
    assert result["reason"] == "svelte"


def test_django_fits_with_the_django_sdk() -> None:
    result = native(["python", "django"])
    assert result["fits"] is True
    assert result["sdk"] == "django"


def test_a_django_app_with_a_react_app_merged_in_uses_the_django_sdk() -> None:
    result = native(["javascript", "react", "python", "django"])
    assert result["fits"] is True
    assert result["sdk"] == "django"


def test_a_django_app_with_a_vue_or_plain_javascript_merged_in_uses_django() -> None:
    assert native(["javascript", "vue", "python", "django"])["sdk"] == "django"
    assert native(["javascript", "python", "django"])["sdk"] == "django"


def test_a_django_app_with_a_merged_mobile_folder_fits_with_the_django_sdk() -> None:
    stacks = ["javascript", "react-native", "python", "django"]
    entry = app(stacks)
    assert entry["mobile"] is True
    assert entry["native"]["fits"] is True
    assert entry["native"]["sdk"] == "django"


def test_a_django_app_with_a_server_rendered_folder_merged_in_uses_django() -> None:
    result = native(["javascript", "nextjs", "python", "django"])
    assert result["fits"] is True
    assert result["sdk"] == "django"


@pytest.mark.parametrize(
    ("stacks", "reason"),
    [
        (["android"], "android"),
        (["ios"], "ios"),
        (["javascript", "react", "react-native"], "react-native"),
        (["flutter"], "flutter"),
        (["javascript", "svelte"], "svelte"),
        (["javascript", "react", "nextjs"], "nextjs"),
        (["javascript", "vue", "nuxt"], "nuxt"),
        (["javascript", "react", "remix"], "remix"),
        (["javascript", "astro"], "astro"),
        (["python"], "python-without-django"),
        (["python", "flask"], "python-without-django"),
        (["python", "fastapi"], "python-without-django"),
        (["rails"], "unsupported-stack"),
        (["other"], "unsupported-stack"),
        ([], "unsupported-stack"),
    ],
    ids=[
        "android",
        "ios",
        "react-native",
        "flutter",
        "svelte",
        "nextjs",
        "nuxt",
        "remix",
        "astro",
        "python",
        "flask",
        "fastapi",
        "rails",
        "other",
        "no-stack",
    ],
)
def test_every_other_stack_names_its_reason(stacks: List[str], reason: str) -> None:
    result = native(stacks)
    assert result["fits"] is False
    assert result["sdk"] is None
    assert result["reason"] == reason


def test_the_reason_is_the_first_of_the_list() -> None:
    # android comes before react-native, and svelte before nextjs
    assert native(["android", "react-native"])["reason"] == "android"
    assert native(["svelte", "nextjs"], server_rendered=True)["reason"] == "svelte"


def test_sveltekit_is_svelte_not_server_rendered_in_the_reason() -> None:
    result = native(["javascript", "svelte"], server_rendered=True)
    assert result["fits"] is False
    assert result["reason"] == "svelte"


def test_native_for_app_changes_nothing_it_is_given() -> None:
    entry = {
        "id": "root",
        "path": ".",
        "stacks": ["javascript"],
        "mobile": False,
        "server_rendered": False,
    }
    files = ["index.html"]
    deps = {"vite": "package.json"}
    assess_fit.native_for_app(entry, files, deps, None)
    assert files == ["index.html"]
    assert deps == {"vite": "package.json"}
    assert "native" not in entry


# -- GitApp --------------------------------------------------------------------


def git(
    host: Optional[str] = "github.com", *, name: str = "origin", repo: bool = True
) -> Dict[str, Any]:
    """The read of a repo with one remote, in `assess_gitinfo.read_git`'s shape."""
    if not repo:
        return {"git": False, "remotes": [], "remote": None, "flags": ["no-git"]}
    if host is None:
        return {"git": True, "remotes": [], "remote": None, "flags": ["no-remote"]}
    remote = {"name": name, "url_host": host, **assess_gitinfo.host_info(host)}
    return {"git": True, "remotes": [remote], "remote": name, "flags": []}


@pytest.mark.parametrize(
    ("host", "service"),
    [
        ("github.com", "GitHub"),
        ("gitlab.com", "GitLab"),
        ("bitbucket.org", "Bitbucket"),
        ("dev.azure.com", "Azure DevOps"),
        ("contoso.visualstudio.com", "Azure DevOps"),
    ],
)
def test_a_supported_host_fits_with_the_service_name(host: str, service: str) -> None:
    assert assess_fit.gitapp_fit(git(host)) == {"fits": True, "service": service}


def test_a_supported_host_ignores_a_git_host_answer() -> None:
    result = assess_fit.gitapp_fit(git("github.com"), "gitlab-self-managed")
    assert result == {"fits": True, "service": "GitHub"}


def test_no_git_folder_gives_no_git() -> None:
    assert assess_fit.gitapp_fit(git(repo=False)) == {
        "fits": False,
        "reason": "no-git",
    }


def test_no_remote_gives_no_remote() -> None:
    assert assess_fit.gitapp_fit(git(None)) == {"fits": False, "reason": "no-remote"}


@pytest.mark.parametrize("host", ["codeberg.org", "gitea.com", "git.sr.ht"])
def test_a_listed_unsupported_host_gives_unsupported_host(host: str) -> None:
    assert assess_fit.gitapp_fit(git(host)) == {
        "fits": False,
        "reason": "unsupported-host",
    }


def test_a_remote_with_no_host_is_unsupported() -> None:
    entry = git("github.com")
    entry["remotes"][0].update(assess_gitinfo.host_info(None))
    entry["remotes"][0]["url_host"] = None
    assert assess_fit.gitapp_fit(entry)["reason"] == "unsupported-host"


def test_an_unknown_host_not_yet_asked_gives_unknown_host() -> None:
    assert assess_fit.gitapp_fit(git("git.example.com")) == {
        "fits": False,
        "reason": "unknown-host",
    }


def test_an_unknown_host_on_a_github_enterprise_answer_fits() -> None:
    assert assess_fit.gitapp_fit(git("git.example.com"), "github-enterprise") == {
        "fits": True,
        "service": "GitHub Enterprise",
    }


def test_an_unknown_host_on_a_gitlab_self_managed_answer_fits() -> None:
    assert assess_fit.gitapp_fit(git("git.example.com"), "gitlab-self-managed") == {
        "fits": True,
        "service": "GitLab (self-managed)",
    }


def test_an_unknown_host_answered_none_is_unsupported() -> None:
    assert assess_fit.gitapp_fit(git("git.example.com"), "none") == {
        "fits": False,
        "reason": "unsupported-host",
    }


def test_the_remote_used_is_the_one_that_counts() -> None:
    entry = git("git.example.com", name="origin")
    other = {"name": "mirror", "url_host": "github.com"}
    other.update(assess_gitinfo.host_info("github.com"))
    entry["remotes"].append(other)
    assert assess_fit.gitapp_fit(entry)["reason"] == "unknown-host"
    entry["remote"] = "mirror"
    assert assess_fit.gitapp_fit(entry) == {"fits": True, "service": "GitHub"}


def test_gitapp_fit_changes_nothing_it_is_given() -> None:
    entry = git("git.example.com")
    before = repr(entry)
    assess_fit.gitapp_fit(entry, "github-enterprise")
    assert repr(entry) == before


# -- the whole fit --------------------------------------------------------------


def test_file_based_fits_every_repo_and_lists_the_chosen_apps() -> None:
    apps = [app(["android"]), app(["rails"], app_id="api", path="api")]
    result = assess_fit.compute(apps, git(repo=False))
    assert result["file-based"] == {"fits": True, "apps": ["root", "api"]}


def test_a_single_react_app_fits_all_three_types() -> None:
    apps = [app(["javascript", "react"])]
    result = assess_fit.compute(apps, git("github.com"))
    assert result["file-based"]["fits"] is True
    assert result["gitapp"] == {"fits": True, "service": "GitHub"}
    assert result["native"] == {
        "fits": True,
        "apps": ["root"],
        "sdk": "javascript",
        "per_app": {"root": {"fits": True, "sdk": "javascript"}},
    }


def test_gitapp_follows_the_git_host_choice() -> None:
    apps = [app(["javascript", "react"])]
    unknown = git("git.example.com")
    assert assess_fit.compute(apps, unknown)["gitapp"]["reason"] == "unknown-host"
    result = assess_fit.compute(apps, unknown, {"git_host": "github-enterprise"})
    assert result["gitapp"] == {"fits": True, "service": "GitHub Enterprise"}
    result = assess_fit.compute(apps, unknown, {"git_host": "none"})
    assert result["gitapp"] == {"fits": False, "reason": "unsupported-host"}


def test_a_lone_android_app_does_not_fit_native_even_with_a_setup() -> None:
    # A supported `.tx/config` is not an input: it does not change the fit.
    apps = [app(["android"])]
    result = assess_fit.compute(apps, git("github.com"))
    assert result["native"]["fits"] is False
    assert result["native"]["reason"] == "android"
    assert result["native"]["app"] == "root"
    assert result["native"]["per_app"] == {"root": {"fits": False, "reason": "android"}}
    assert result["file-based"]["fits"] is True
    assert result["gitapp"]["fits"] is True


def react_and_svelte() -> List[Dict[str, Any]]:
    return [
        app(["javascript", "react"], app_id="web", path="web"),
        app(["javascript", "svelte"], app_id="admin", path="admin"),
    ]


def test_native_does_not_fit_with_both_apps_chosen() -> None:
    result = assess_fit.compute(react_and_svelte(), git("github.com"))
    native_fit = result["native"]
    assert native_fit["fits"] is False
    assert native_fit["reason"] == "svelte"
    assert native_fit["app"] == "admin"
    assert native_fit["apps"] == ["web", "admin"]
    assert native_fit["per_app"] == {
        "web": {"fits": True, "sdk": "javascript"},
        "admin": {"fits": False, "reason": "svelte"},
    }
    assert "sdk" not in native_fit


def test_native_fits_once_only_the_react_app_is_chosen() -> None:
    result = assess_fit.compute(
        react_and_svelte(), git("github.com"), {"apps": ["web"]}
    )
    assert result["native"]["fits"] is True
    assert result["native"]["apps"] == ["web"]
    assert result["native"]["sdk"] == "javascript"
    assert result["native"]["per_app"] == {"web": {"fits": True, "sdk": "javascript"}}
    assert result["file-based"]["apps"] == ["web"]


def test_an_android_app_with_a_react_app_blocks_native_until_it_is_dropped() -> None:
    # The Android app has a supported setup; the React app has none. Both
    # chosen: Native does not fit, and the reason is the Android app's.
    apps = [
        app(["android"], app_id="mobile", path="mobile"),
        app(["javascript", "react"], app_id="web", path="web"),
    ]
    both = assess_fit.compute(apps, git("github.com"), {"apps": ["mobile", "web"]})
    assert both["native"]["fits"] is False
    assert both["native"]["reason"] == "android"
    assert both["native"]["app"] == "mobile"
    only_web = assess_fit.compute(apps, git("github.com"), {"apps": ["web"]})
    assert only_web["native"]["fits"] is True
    assert only_web["native"]["apps"] == ["web"]


def test_with_no_choice_every_app_is_chosen() -> None:
    result = assess_fit.compute(react_and_svelte(), git("github.com"), {"apps": None})
    assert result["native"]["apps"] == ["web", "admin"]
    result = assess_fit.compute(react_and_svelte(), git("github.com"), {})
    assert result["native"]["apps"] == ["web", "admin"]


def test_a_chosen_id_that_is_not_an_app_is_ignored() -> None:
    result = assess_fit.compute(
        react_and_svelte(), git("github.com"), {"apps": ["web", "gone"]}
    )
    assert result["native"]["apps"] == ["web"]


@pytest.mark.parametrize("wanted", [[], ["typo"]])
def test_a_selection_that_leaves_no_app_is_an_error(wanted: List[str]) -> None:
    with pytest.raises(ValueError):
        assess_fit.compute(react_and_svelte(), git("github.com"), {"apps": wanted})


def test_an_angular_app_that_also_has_react_is_checked_for_its_angular_major() -> None:
    mixed = app(
        ["javascript", "react", "angular"],
        angular={"major": 17, "version": "17.1.0", "source": "package.json"},
    )
    assert mixed["native"]["fits"] is False
    assert mixed["native"]["reason"] == "angular-version"


def test_the_first_app_that_does_not_fit_is_in_assessment_order() -> None:
    apps = [
        app(["javascript", "react"], app_id="a", path="a"),
        app(["ios"], app_id="b", path="b"),
        app(["android"], app_id="c", path="c"),
    ]
    result = assess_fit.compute(apps, git("github.com"), {"apps": ["c", "b", "a"]})
    assert result["native"]["app"] == "b"
    assert result["native"]["reason"] == "ios"


def test_an_unsupported_angular_major_keeps_its_major_in_the_reason() -> None:
    apps = [app(["javascript", "angular"], angular=major(18))]
    result = assess_fit.compute(apps, git("github.com"))
    native_fit = result["native"]
    assert native_fit["fits"] is False
    assert native_fit["reason"] == "angular-version"
    assert native_fit["angular_major"] == 18
    assert native_fit["app"] == "root"
    assert native_fit["per_app"]["root"] == {
        "fits": False,
        "reason": "angular-version",
        "angular_major": 18,
    }


def test_an_unread_angular_major_has_no_major_in_the_reason() -> None:
    apps = [app(["javascript", "angular"], angular=major(None))]
    native_fit = assess_fit.compute(apps, git("github.com"))["native"]
    assert native_fit["reason"] == "angular-version-unknown"
    assert "angular_major" not in native_fit
    assert native_fit["per_app"]["root"] == {
        "fits": False,
        "reason": "angular-version-unknown",
    }


def test_two_fitting_apps_with_different_sdks_name_each_in_per_app() -> None:
    apps = [
        app(["javascript", "react"], app_id="web", path="web"),
        app(["python", "django"], app_id="api", path="api"),
    ]
    native_fit = assess_fit.compute(apps, git("github.com"))["native"]
    assert native_fit["fits"] is True
    assert native_fit["per_app"] == {
        "web": {"fits": True, "sdk": "javascript"},
        "api": {"fits": True, "sdk": "django"},
    }
    assert "sdk" not in native_fit


def test_two_apps_sharing_one_sdk_report_it_once() -> None:
    apps = [
        app(["javascript", "react"], app_id="web", path="web"),
        app(["javascript", "react"], app_id="admin", path="admin"),
    ]
    native_fit = assess_fit.compute(apps, git("github.com"))["native"]
    assert native_fit["fits"] is True
    assert native_fit["sdk"] == "javascript"


def test_compute_changes_nothing_it_is_given() -> None:
    apps = react_and_svelte()
    choices: Dict[str, Any] = {"apps": ["web"], "git_host": None}
    before = (repr(apps), repr(choices))
    assess_fit.compute(apps, git("github.com"), choices)
    assert (repr(apps), repr(choices)) == before


# -- together with the stack detection ---------------------------------------------


def test_detected_react_and_svelte_monorepo_fits_as_chosen(tmp_path: Path) -> None:
    write_files(
        tmp_path,
        {
            "package.json": '{"workspaces": ["web", "admin"]}',
            "web/package.json": '{"dependencies": {"react": "18", "react-intl": "6"}}',
            "web/src/App.jsx": "export const A = () => null;\n",
            "admin/package.json": (
                '{"dependencies": {"svelte": "4", "svelte-i18n": "4"}}'
            ),
            "admin/src/App.svelte": "<p>Hi</p>\n",
        },
    )
    files = [
        "package.json",
        "web/package.json",
        "web/src/App.jsx",
        "admin/package.json",
        "admin/src/App.svelte",
    ]
    found = assess_stacks.detect(tmp_path, files)
    owned = assess_stacks.assign_files(found["apps"], files)
    for entry in found["apps"]:
        entry["native"] = assess_fit.native_for_app(
            entry, owned[entry["id"]], found["dependencies"][entry["id"]], None
        )
    result = assess_fit.compute(found["apps"], git("github.com"))
    assert result["native"]["fits"] is False
    assert result["native"]["reason"] == "svelte"
    assert result["native"]["app"] == "admin"
    only_react = assess_fit.compute(found["apps"], git("github.com"), {"apps": ["web"]})
    assert only_react["native"]["fits"] is True


def test_detected_angular_app_uses_the_major_from_its_package(tmp_path: Path) -> None:
    write_files(
        tmp_path,
        {
            "package.json": '{"dependencies": {"@angular/core": "^17.1.0"}}',
            "src/main.ts": "export {};\n",
        },
    )
    found = assess_stacks.detect(tmp_path, ["package.json", "src/main.ts"])
    entry = found["apps"][0]
    angular = assess_stacks.angular_major(tmp_path, entry["path"])
    entry["native"] = assess_fit.native_for_app(
        entry, ["src/main.ts"], found["dependencies"][entry["id"]], angular
    )
    assert entry["native"]["reason"] == "angular-version"
    assert entry["native"]["angular"]["major"] == 17
