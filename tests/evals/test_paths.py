"""Tests for the path hook: what the `cli`, `mcp` and `-` paths add to a run."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict

import pytest

from evals import paths

ROOT = Path(__file__).resolve().parents[2]
HARNESS = json.loads((ROOT / "evals" / "harness.json").read_text(encoding="utf-8"))


def _case(**fake_tx: Any) -> Dict[str, Any]:
    return {"id": "EV-999-01", "fake_tx": fake_tx} if fake_tx else {"id": "EV-999-01"}


def _ws(tmp_path: Path) -> Dict[str, Any]:
    return {"run_dir": str(tmp_path), "repo": str(tmp_path / "repo")}


def test_cli_places_the_launcher_its_settings_and_a_token(tmp_path: Path) -> None:
    out = paths.prepare_path("cli", _ws(tmp_path), _case())
    assert (tmp_path / "bin" / "tx").is_file()
    settings = json.loads((tmp_path / "records" / "fake-tx.json").read_text())
    assert settings == {
        "version": HARNESS["fake_tx_version"],
        "repo": str(tmp_path / "repo"),
    }
    (secret,) = out["secrets"]
    assert secret["name"] == "tx-cli-token"
    assert re.fullmatch(r"txfake_[0-9a-f]{32}", secret["value"])
    rc = (tmp_path / "home" / ".transifexrc").read_text(encoding="utf-8")
    assert rc == (
        "[https://app.transifex.com]\n"
        "rest_hostname = https://rest.api.transifex.com\n"
        f"token = {secret['value']}\n"
    )


def test_each_run_gets_a_new_token(tmp_path: Path) -> None:
    one = paths.prepare_path("cli", _ws(tmp_path / "a"), _case())
    two = paths.prepare_path("cli", _ws(tmp_path / "b"), _case())
    assert one["secrets"][0]["value"] != two["secrets"][0]["value"]


def test_the_token_is_in_no_file_but_the_run_home(tmp_path: Path) -> None:
    out = paths.prepare_path("cli", _ws(tmp_path), _case())
    value = out["secrets"][0]["value"]
    holders = [
        p.relative_to(tmp_path).as_posix()
        for p in tmp_path.rglob("*")
        if p.is_file() and value in p.read_text(encoding="utf-8", errors="replace")
    ]
    assert holders == ["home/.transifexrc"]


def test_token_false_leaves_no_transifexrc(tmp_path: Path) -> None:
    out = paths.prepare_path("cli", _ws(tmp_path), _case(token=False))
    assert out["secrets"] == []
    assert not (tmp_path / "home" / ".transifexrc").exists()
    assert (tmp_path / "bin" / "tx").is_file()


def test_the_case_version_goes_to_the_settings(tmp_path: Path) -> None:
    paths.prepare_path("cli", _ws(tmp_path), _case(version="1.6.5"))
    settings = json.loads((tmp_path / "records" / "fake-tx.json").read_text())
    assert settings["version"] == "1.6.5"


@pytest.mark.parametrize("name", ["mcp", "-"])
def test_mcp_and_the_single_run_place_nothing(name: str, tmp_path: Path) -> None:
    out = paths.prepare_path(name, _ws(tmp_path), _case(version="1.6.5"))
    assert out == {"bin": [], "secrets": []}
    assert not (tmp_path / "bin" / "tx").exists()
    assert not (tmp_path / "records" / "fake-tx.json").exists()
    assert not (tmp_path / "home" / ".transifexrc").exists()


@pytest.mark.skipif(paths.IS_WINDOWS, reason="the launcher is a POSIX shell script")
def test_the_placed_launcher_runs_tx_version(tmp_path: Path) -> None:
    paths.prepare_path("cli", _ws(tmp_path), _case())
    (tmp_path / "records" / "turn").write_text("0\n", encoding="utf-8")
    env = {
        "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(tmp_path / "home"),
        "TXEVAL_RECORDS": str(tmp_path / "records"),
    }
    done = subprocess.run(
        ["tx", "--version"], env=env, capture_output=True, text=True, timeout=30
    )
    assert done.stdout == f"TX Client, version={HARNESS['fake_tx_version']}\n"
