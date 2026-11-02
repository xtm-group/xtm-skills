"""Tests for the engine the fake `tx` applies pushes and pulls with."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Dict, Optional

import pytest
from evals.fakes import kvjson, txconfig, txengine

ROOT = Path(__file__).resolve().parents[2]
NOW = "2026-02-01T00:00:00Z"
LATER = "2026-02-02T00:00:00Z"
CONFIG = """[main]
host = https://app.transifex.com

[o:eval-org:p:web-app:r:en-json]
file_filter = src/locales/<lang>.json
source_file = src/locales/en.json
source_lang = en
type = KEYVALUEJSON
"""


def _linked() -> Dict[str, Any]:
    path = ROOT / "evals" / "stub-states" / "shop-linked.json"
    data: Dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _project(state: Dict[str, Any]) -> Dict[str, Any]:
    project: Dict[str, Any] = state["organizations"][0]["projects"][0]
    return project


def _resource(state: Dict[str, Any]) -> Dict[str, Any]:
    resource: Dict[str, Any] = _project(state)["resources"][0]
    return resource


def _string(state: Dict[str, Any], key: str) -> Dict[str, Any]:
    return next(s for s in _resource(state)["strings"] if s["key"] == key)


def _file(pairs: Dict[str, str]) -> bytes:
    return kvjson.render(list(pairs.items()))


def _en(state: Dict[str, Any]) -> Dict[str, str]:
    return {s["key"]: s["source"] for s in _resource(state)["strings"]}


def _opts(**extra: Any) -> Dict[str, Any]:
    return {"replace_edited": False, "keep_translations": False, "now": NOW, **extra}


# Per-file source push


def test_source_push_adds_updates_and_removes() -> None:
    state = _linked()
    pairs = _en(state)
    pairs["nav.home"] = "Start"
    del pairs["cart.empty"]
    pairs["profile.title"] = "Profile"
    out = txengine.push_source_file(
        _project(state), {"resource": "en-json"}, _file(pairs), _opts()
    )
    assert out["counts"] == {"created": 1, "updated": 1, "deleted": 1, "skipped": 0}
    assert out["created_resource"] is False
    assert out["parse_errors"] == []
    assert _en(state) == pairs
    home = _string(state, "nav.home")
    assert home["updated"] == NOW and home["translations"] == {}
    assert _resource(state)["updated"] == NOW


def test_source_push_keeps_translations_when_asked() -> None:
    state = _linked()
    pairs = dict(_en(state), **{"nav.home": "Start"})
    txengine.push_source_file(
        _project(state),
        {"resource": "en-json"},
        _file(pairs),
        _opts(keep_translations=True),
    )
    assert set(_string(state, "nav.home")["translations"]) == {"fr", "de"}


def test_source_push_keeps_a_string_edited_in_transifex() -> None:
    state = _linked()
    _string(state, "nav.home").update(source="Home page", source_edited=True)
    pairs = dict(_en(state), **{"nav.home": "Home"})
    out = txengine.push_source_file(
        _project(state), {"resource": "en-json"}, _file(pairs), _opts()
    )
    assert out["counts"] == {"created": 0, "updated": 0, "deleted": 0, "skipped": 1}
    assert _string(state, "nav.home")["source"] == "Home page"


def test_source_push_replaces_an_edited_string_when_asked() -> None:
    state = _linked()
    _string(state, "nav.home").update(source="Home page", source_edited=True)
    pairs = dict(_en(state), **{"nav.home": "Home"})
    out = txengine.push_source_file(
        _project(state),
        {"resource": "en-json"},
        _file(pairs),
        _opts(replace_edited=True),
    )
    assert out["counts"]["updated"] == 1
    entry = _string(state, "nav.home")
    assert entry["source"] == "Home" and entry["source_edited"] is False


def test_source_push_creates_a_new_resource() -> None:
    state = _linked()
    target = {
        "new_resource": {
            "slug": "extra-json",
            "name": "extra.json",
            "i18n_format": "KEYVALUEJSON",
        }
    }
    out = txengine.push_source_file(
        _project(state), target, _file({"a": "A", "b": "B"}), _opts()
    )
    assert out["created_resource"] is True and out["resource"] == "extra-json"
    assert out["counts"]["created"] == 2
    new = _project(state)["resources"][1]
    assert (new["slug"], new["name"], new["i18n_format"]) == (
        "extra-json",
        "extra.json",
        "KEYVALUEJSON",
    )
    assert [s["key"] for s in new["strings"]] == ["a", "b"]


def test_the_same_source_bytes_twice_change_nothing_the_second_time() -> None:
    state = _linked()
    data = _file(dict(_en(state), **{"nav.home": "Start"}))
    project = _project(state)
    txengine.push_source_file(project, {"resource": "en-json"}, data, _opts())
    after = copy.deepcopy(state)
    out = txengine.push_source_file(
        project, {"resource": "en-json"}, data, _opts(now=LATER)
    )
    assert out["counts"] == {"created": 0, "updated": 0, "deleted": 0, "skipped": 0}
    assert state == after


# Per-file translation push


def test_translation_push_counts_created_and_updated() -> None:
    state = _linked()
    resource = _resource(state)
    data = _file({"checkout.title": "Kasse", "nav.home": "Anfang"})
    out = txengine.push_translation_file(resource, "de", data, {"now": NOW})
    assert out["counts"] == {"created": 1, "updated": 1}
    assert _string(state, "checkout.title")["translations"]["de"]["text"] == "Kasse"
    assert _string(state, "nav.home")["translations"]["de"]["updated"] == NOW
    assert resource["updated"] == NOW


def test_a_reviewers_translation_push_overwrites_a_reviewed_translation() -> None:
    state = _linked()
    data = _file({"greeting": "Salut, {name} !"})
    opts = {"now": NOW, "reviewer": True}
    out = txengine.push_translation_file(_resource(state), "fr", data, opts)
    assert out["counts"] == {"created": 0, "updated": 1}
    greeting = _string(state, "greeting")["translations"]["fr"]
    assert (greeting["text"], greeting["reviewed"], greeting["proofread"]) == (
        "Salut, {name} !",
        False,
        False,
    )


def test_translation_push_leaves_a_reviewed_translation_as_it_is() -> None:
    state = _linked()
    greeting = _string(state, "greeting")["translations"]["fr"]
    before = copy.deepcopy(greeting)
    data = _file({"greeting": "Salut, {name} !"})
    out = txengine.push_translation_file(_resource(state), "fr", data, {"now": NOW})
    assert out["counts"] == {"created": 0, "updated": 0}
    assert greeting == before


def test_translation_push_counts_no_skip_for_empty_values_and_unknown_keys() -> None:
    state = _linked()
    before = copy.deepcopy(state)
    data = _file({"checkout.title": "", "no.such.key": "x"})
    out = txengine.push_translation_file(_resource(state), "de", data, {"now": NOW})
    assert out["counts"] == {"created": 0, "updated": 0}
    assert state == before


def test_translation_push_of_invalid_json_changes_nothing() -> None:
    state = _linked()
    before = copy.deepcopy(state)
    data = b'{\n  "a" "x"\n}\n'
    out = txengine.push_translation_file(_resource(state), "de", data, {"now": NOW})
    assert out["counts"] is None
    assert [error["line"] for error in out["parse_errors"]] == [2]
    assert state == before


@pytest.mark.parametrize("data", [b'{"a": {"b": "c"}}', b"[]", b'{"a": 1}'])
def test_a_file_that_is_not_a_flat_object_of_strings_is_unsupported(
    data: bytes,
) -> None:
    state = _linked()
    before = copy.deepcopy(state)
    with pytest.raises(kvjson.UnsupportedFormat):
        txengine.push_source_file(
            _project(state), {"resource": "en-json"}, data, _opts()
        )
    assert state == before


def test_the_same_translation_bytes_twice_change_nothing_the_second_time() -> None:
    state = _linked()
    data = _file({"checkout.title": "Kasse"})
    txengine.push_translation_file(_resource(state), "de", data, {"now": NOW})
    after = copy.deepcopy(state)
    out = txengine.push_translation_file(_resource(state), "de", data, {"now": LATER})
    assert out["counts"] == {"created": 0, "updated": 0}
    assert state == after


def test_the_per_file_pushes_read_no_file_and_no_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = _linked()

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("read a file or the clock")

    for name in ("builtins.open", "io.open", "os.open", "os.stat", "time.time"):
        monkeypatch.setattr(name, refuse)
    data = _file(dict(_en(state), **{"nav.home": "Start"}))
    txengine.push_source_file(_project(state), {"resource": "en-json"}, data, _opts())
    data = _file({"nav.home": "Maison"})
    txengine.push_translation_file(_resource(state), "fr", data, _opts())


# Folder pushes


def _repo(tmp_path: Path, files: Optional[Dict[str, Dict[str, str]]] = None) -> Path:
    repo = tmp_path / "repo"
    (repo / ".tx").mkdir(parents=True)
    (repo / ".tx" / "config").write_text(CONFIG, encoding="utf-8")
    locales = repo / "src" / "locales"
    locales.mkdir(parents=True)
    for lang, pairs in (files or {}).items():
        (locales / f"{lang}.json").write_bytes(_file(pairs))
    return repo


def _config(repo: Path) -> txconfig.Config:
    return txconfig.load(repo)


def _push_opts(**extra: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "resources": [],
        "replace_edited": False,
        "keep_translations": False,
        "skip_errors": False,
        "languages": [],
        "now": NOW,
    }
    base.update(extra)
    return base


def test_push_source_creates_a_missing_resource_with_its_name_and_type(
    tmp_path: Path,
) -> None:
    state = _linked()
    _project(state)["resources"] = []
    repo = _repo(tmp_path, {"en": {"a": "A"}})
    config = repo / ".tx" / "config"
    config.write_text(
        config.read_text(encoding="utf-8") + "resource_name = Main\n",
        encoding="utf-8",
    )
    txengine.push_source(state, repo, _config(repo), _push_opts())
    new = _project(state)["resources"][0]
    assert (new["slug"], new["name"], new["i18n_format"]) == (
        "en-json",
        "Main",
        "KEYVALUEJSON",
    )


def test_push_source_reports_a_parse_error(tmp_path: Path) -> None:
    state = _linked()
    before = copy.deepcopy(state)
    repo = _repo(tmp_path)
    (repo / "src" / "locales" / "en.json").write_text("{", encoding="utf-8")
    out = txengine.push_source(state, repo, _config(repo), _push_opts())
    assert out["exit"] == 1
    assert out["resources"] == ["web-app.en-json"]
    assert out["messages"] == ["web-app.en-json - parse error in src/locales/en.json"]
    assert state == before
    skipped = txengine.push_source(
        state, repo, _config(repo), _push_opts(skip_errors=True)
    )
    assert skipped["exit"] == 0


def test_push_source_without_the_file_gives_the_cli_open_error(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    out = txengine.push_source(_linked(), repo, _config(repo), _push_opts())
    assert out["messages"] == [
        "web-app.en-json - open src/locales/en.json: no such file or directory"
    ]
    assert out["exit"] == 1


def test_push_translations_to_a_missing_resource_fails_as_the_cli_does(
    tmp_path: Path,
) -> None:
    state = _linked()
    _project(state)["resources"] = []
    repo = _repo(tmp_path, {"fr": {"nav.home": "Maison"}})
    out = txengine.push_translations(state, repo, _config(repo), _push_opts())
    assert out["resources"] == [] and out["exit"] == 1
    assert out["messages"] == [
        "web-app.en-json - You are attempting to push translations for a resource "
        "that doesn't exist yet"
    ]


def test_push_translations_sends_only_the_named_languages(tmp_path: Path) -> None:
    state = _linked()
    repo = _repo(
        tmp_path,
        {
            "en": _en(state),
            "fr": {"nav.home": "Maison"},
            "de": {"nav.home": "Anfang"},
        },
    )
    out = txengine.push_translations(
        state, repo, _config(repo), _push_opts(languages=["fr"])
    )
    assert out["messages"] == ["web-app.en-json [fr] - Done"]
    assert _string(state, "nav.home")["translations"]["fr"]["text"] == "Maison"
    assert _string(state, "nav.home")["translations"]["de"]["text"] == "Startseite"


def test_push_translations_with_l_adds_a_missing_language(tmp_path: Path) -> None:
    state = _linked()
    repo = _repo(tmp_path, {"en": _en(state), "it": {"nav.home": "Inizio"}})
    out = txengine.push_translations(
        state, repo, _config(repo), _push_opts(languages=["it"])
    )
    assert "it" in _project(state)["languages"]
    assert out["messages"] == ["web-app.en-json [it] - Done"]
    without = _linked()
    txengine.push_translations(without, repo, _config(repo), _push_opts())
    assert "it" not in _project(without)["languages"]


@pytest.mark.parametrize(
    "user, text, reviewed",
    [
        ({"username": "eval-user", "can_review": ["fr"]}, "Salut, {name} !", False),
        ({"username": "eval-user", "can_review": ["de"]}, "Bonjour, {name} !", True),
        ({"username": "eval-user"}, "Bonjour, {name} !", True),
    ],
    ids=["a reviewer of the language", "a reviewer of another", "no reviewer"],
)
def test_push_translations_overwrites_reviewed_text_only_for_a_reviewer(
    tmp_path: Path, user: Dict[str, Any], text: str, reviewed: bool
) -> None:
    state = _linked()
    state["user"] = user
    repo = _repo(tmp_path, {"en": _en(state), "fr": {"greeting": "Salut, {name} !"}})
    out = txengine.push_translations(state, repo, _config(repo), _push_opts())
    assert out["messages"] == ["web-app.en-json [fr] - Done"]
    greeting = _string(state, "greeting")["translations"]["fr"]
    assert (greeting["text"], greeting["reviewed"]) == (text, reviewed)


def test_the_folder_pushes_leave_the_state_the_per_file_pushes_leave(
    tmp_path: Path,
) -> None:
    folder = _linked()
    en = dict(_en(folder), **{"nav.home": "Start"})
    fr = {"nav.home": "Maison", "checkout.title": ""}
    repo = _repo(tmp_path, {"en": en, "fr": fr})
    txengine.push_source(folder, repo, _config(repo), _push_opts())
    txengine.push_translations(folder, repo, _config(repo), _push_opts())
    per_file = _linked()
    txengine.push_source_file(
        _project(per_file), {"resource": "en-json"}, _file(en), _opts()
    )
    txengine.push_translation_file(_resource(per_file), "fr", _file(fr), _opts())
    assert folder == per_file


def test_the_folder_pushes_name_their_resources(tmp_path: Path) -> None:
    state = _linked()
    repo = _repo(tmp_path, {"en": _en(state)})
    with pytest.raises(txconfig.ArgumentError):
        txengine.push_source(
            state, repo, _config(repo), _push_opts(resources=["web-app.nope"])
        )


# Render and pull


LINKED_LOCALES = ROOT / "evals" / "fixtures" / "shop-linked" / "src" / "locales"


def test_render_of_linked_de_equals_the_fixture_file() -> None:
    out = txengine.render(_resource(_linked()), "de", "default")
    assert out == (LINKED_LOCALES / "de.json").read_bytes()


def _rendered(mode: str, lang: str = "fr") -> Dict[str, str]:
    data = txengine.render(_resource(_linked()), lang, mode)
    return {key: value for key, value, _ in kvjson.parse(data)}


def test_render_modes_fill_or_empty_what_the_mode_leaves_out() -> None:
    en = _en(_linked())
    assert _rendered("default", "de")["checkout.title"] == en["checkout.title"]
    assert _rendered("sourceastranslation", "de")["checkout.title"] == "Checkout"
    reviewed = _rendered("reviewed")
    assert reviewed["greeting"] == "Bonjour, {name} !"
    assert reviewed["nav.home"] == en["nav.home"]
    assert _rendered("proofread")["greeting"] == en["greeting"]
    assert _rendered("onlytranslated", "de")["checkout.title"] == ""
    only = _rendered("onlyreviewed")
    assert only["app.title"] == "Boutique en ligne" and only["nav.home"] == ""
    assert set(_rendered("onlyproofread").values()) == {""}


@pytest.mark.parametrize("mode", ["translator", "untranslated", "nonsense"])
def test_render_refuses_the_modes_it_does_not_model(mode: str) -> None:
    with pytest.raises(txconfig.Unsupported):
        txengine.render(_resource(_linked()), "fr", mode)


def _pull_opts(**extra: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "source": False,
        "translations": True,
        "languages": [],
        "all": False,
        "resources": [],
        "mode": "default",
        "minimum_perc": -1,
        "disable_overwrite": False,
        "skip_errors": False,
        "now": NOW,
    }
    base.update(extra)
    return base


def test_pull_writes_the_named_languages_only(tmp_path: Path) -> None:
    state = _linked()
    repo = _repo(tmp_path, {"en": _en(state), "fr": {}, "de": {}})
    out = txengine.pull(state, repo, _config(repo), _pull_opts(languages=["de"]))
    assert out["messages"] == ["web-app.en-json [de] - Done"]
    assert out["files"] == ["src/locales/de.json"]
    assert (repo / "src/locales/de.json").read_bytes() == (
        LINKED_LOCALES / "de.json"
    ).read_bytes()
    assert (repo / "src/locales/fr.json").read_bytes() == b"{}\n"


def test_pull_skips_a_missing_local_file_unless_asked(tmp_path: Path) -> None:
    state = _linked()
    repo = _repo(tmp_path, {"en": _en(state), "fr": {}})
    out = txengine.pull(state, repo, _config(repo), _pull_opts())
    assert (
        "web-app.en-json [de] - File was not found locally, skipping" in out["messages"]
    )
    assert not (repo / "src/locales/de.json").exists()
    for extra in ({"all": True}, {"languages": ["de"]}):
        txengine.pull(state, repo, _config(repo), _pull_opts(**extra))
        assert (repo / "src/locales/de.json").is_file()
        (repo / "src/locales/de.json").unlink()


def test_pull_minimum_perc_skips_with_the_real_message(tmp_path: Path) -> None:
    state = _linked()
    repo = _repo(tmp_path, {"en": _en(state), "fr": {}, "de": {}})
    out = txengine.pull(state, repo, _config(repo), _pull_opts(minimum_perc=80))
    assert out["messages"] == [
        "web-app.en-json [de] - Minimum translation completion threshold not "
        "satisfied, skipping",
        "web-app.en-json [fr] - Done",
    ]
    reviewed = txengine.pull(
        state, repo, _config(repo), _pull_opts(minimum_perc=50, mode="reviewed")
    )
    assert all("threshold" in line for line in reviewed["messages"])


def test_pull_minimum_perc_falls_back_to_the_config_value(tmp_path: Path) -> None:
    state = _linked()
    repo = _repo(tmp_path, {"en": _en(state), "fr": {}, "de": {}})
    config = repo / ".tx" / "config"
    config.write_text(
        config.read_text(encoding="utf-8") + "minimum_perc = 80\n", encoding="utf-8"
    )
    out = txengine.pull(state, repo, _config(repo), _pull_opts())
    assert "threshold" in out["messages"][0]


def test_pull_disable_overwrite_skips_existing_files(tmp_path: Path) -> None:
    state = _linked()
    repo = _repo(tmp_path, {"en": _en(state), "fr": {}, "de": {}})
    out = txengine.pull(state, repo, _config(repo), _pull_opts(disable_overwrite=True))
    assert out["messages"] == [
        "web-app.en-json [de] - Disable overwrite enabled, skipping",
        "web-app.en-json [fr] - Disable overwrite enabled, skipping",
    ]
    assert out["files"] == []


def test_source_pull_writes_the_source_strings(tmp_path: Path) -> None:
    state = _linked()
    _string(state, "nav.home")["source"] = "Home page"
    repo = _repo(tmp_path, {"en": _en(_linked())})
    out = txengine.pull(
        state, repo, _config(repo), _pull_opts(source=True, translations=False)
    )
    assert out["resources"] == ["web-app.en-json"]
    assert out["messages"] == ["web-app.en-json [source] - Done"]
    pairs = {
        k: v for k, v, _ in kvjson.parse((repo / "src/locales/en.json").read_bytes())
    }
    assert pairs["nav.home"] == "Home page"


def test_source_pull_keeps_the_file_with_disable_overwrite(tmp_path: Path) -> None:
    state = _linked()
    repo = _repo(tmp_path, {"en": {"a": "A"}})
    opts = _pull_opts(source=True, translations=False, disable_overwrite=True)
    out = txengine.pull(state, repo, _config(repo), opts)
    assert out["messages"] == [
        "web-app.en-json [source] - Disable overwrite enabled, skipping"
    ]
    assert out["files"] == []


MISSING = """
[o:eval-org:p:gone:r:en-json]
file_filter = other/<lang>.json
source_file = other/en.json
source_lang = en
type = KEYVALUEJSON
"""


def test_pull_goes_on_past_a_missing_resource(tmp_path: Path) -> None:
    state = _linked()
    repo = _repo(tmp_path, {"en": _en(state), "fr": {}, "de": {}})
    (repo / ".tx" / "config").write_text(CONFIG + MISSING, encoding="utf-8")
    out = txengine.pull(state, repo, _config(repo), _pull_opts(languages=["de"]))
    assert out["files"] == ["src/locales/de.json"]
    assert out["resources"] == ["web-app.en-json"]
    assert "gone.en-json - Resource gone.en-json does not exist" in out["messages"]
    assert out["exit"] == 0


def test_push_source_goes_on_after_a_missing_project(tmp_path: Path) -> None:
    state = _linked()
    repo = _repo(tmp_path, {"en": _en(state)})
    (repo / ".tx" / "config").write_text(CONFIG + MISSING, encoding="utf-8")
    out = txengine.push_source(state, repo, _config(repo), _push_opts())
    assert out["messages"] == [
        "web-app.en-json - Done",
        "gone.en-json - project eval-org/gone does not exist",
    ]
    assert out["resources"] == ["web-app.en-json"]
    assert out["exit"] == 1
