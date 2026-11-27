"""Script output contract check.

Dev tooling; never shipped. `check_script_output` judges the raw stdout and exit
code of one run. `check_contract` runs every shipped entry-point script on its
`tests/contract/` cases and finds modules that no test imports. `check_samples`
runs the sample scripts in `tests/fixtures/scripts/` and compares each with the
reason its file name promises. The CLI follows the same contract: it prints the combined value as one
compact JSON line, or `{"error": "findings", ...}` and exit 1 when it has
findings.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_SCRIPTS = Path(__file__).resolve().parents[2] / "plugin" / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from script_result import fail, ok, run  # noqa: E402

MAX_BYTES = 4096
TIMEOUT_SECONDS = 30
_ENTRY = re.compile(r"^if\s+__name__\s*==\s*[\"']__main__[\"']\s*:", re.MULTILINE)

Result = Dict[str, Any]


def check_script_output(stdout: bytes, exit_code: int) -> Result:
    """Return `{"ok": True}` or `{"ok": False, "reason": ...}`."""
    try:
        text = stdout.decode("utf-8")
    except UnicodeDecodeError:
        return {"ok": False, "reason": "not-utf8"}
    if len(stdout) > MAX_BYTES:
        return {"ok": False, "reason": "too-large"}
    stripped = text.strip()
    decoder = json.JSONDecoder()
    try:
        value, end = decoder.raw_decode(stripped)
    except ValueError:
        for line in stripped.splitlines():
            try:
                json.loads(line)
            except ValueError:
                continue
            if line.strip().startswith(("{", "[")):
                return {"ok": False, "reason": "extra-text"}
        return {"ok": False, "reason": "not-json"}
    if stripped[end:].strip():
        return {"ok": False, "reason": "extra-text"}
    has_error = isinstance(value, dict) and "error" in value
    if exit_code != 0:
        if not (isinstance(value, dict) and isinstance(value.get("error"), str)):
            return {"ok": False, "reason": "error-without-field"}
    elif has_error:
        return {"ok": False, "reason": "error-with-zero-exit"}
    return {"ok": True}


def _run(
    script: Path, args: List[str], stdin: str, cwd: Path
) -> Tuple[Optional[bytes], int]:
    """Run a script with `-I -B`; return (stdout, exit code), stdout None on timeout."""
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(script), *args],
            input=stdin.encode("utf-8"),
            cwd=str(cwd),
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, -1
    return proc.stdout, proc.returncode


def run_sample(script: Path) -> Result:
    """Run one script with no arguments and judge its output."""
    stdout, code = _run(script, [], "", script.parent)
    if stdout is None:
        return {"ok": False, "reason": "timeout"}
    return check_script_output(stdout, code)


def check_samples(samples: Path) -> Result:
    """Each `sample_ok_*.py` must pass; `sample_bad_<reason>.py` must give that reason."""
    findings: List[Result] = []
    files = sorted(samples.glob("sample_*.py")) if samples.is_dir() else []
    for script in files:
        stem = script.stem[len("sample_") :]
        if stem.startswith("bad_"):
            expected: Result = {
                "ok": False,
                "reason": stem[len("bad_") :].replace("_", "-"),
            }
        else:
            expected = {"ok": True}
        got = run_sample(script)
        if got != expected:
            findings.append(
                {
                    "rule": "sample-mismatch",
                    "path": script.name,
                    "message": f"expected {json.dumps(expected)}, got {json.dumps(got)}",
                }
            )
    return {"samples": len(files), "findings": findings}


def _scripts(root: Path) -> List[Tuple[str, Path]]:
    """Every `.py` file in the two script folders, with its contract group."""
    plugin = root / "plugin"
    found: List[Tuple[str, Path]] = [
        ("shared", p) for p in sorted((plugin / "scripts").glob("*.py"))
    ]
    for folder in sorted((plugin / "skills").glob("*/scripts")):
        found += [(folder.parent.name, p) for p in sorted(folder.glob("*.py"))]
    return found


def _test_sources(root: Path) -> List[str]:
    tests = root / "tests"
    fixtures = tests / "fixtures"
    sources: List[str] = []
    for path in sorted(tests.rglob("*.py")):
        if fixtures in path.parents:
            continue
        sources.append(path.read_text(encoding="utf-8", errors="replace"))
    return sources


def _imports(name: str, sources: List[str]) -> bool:
    pattern = re.compile(
        rf"^[ \t]*(?:from[ \t]+{re.escape(name)}[ \t]+import\b|import[ \t]+{re.escape(name)}\b)",
        re.MULTILINE,
    )
    return any(pattern.search(text) for text in sources)


def _case_findings(root: Path, rel: str, script: Path, case_file: Path) -> List[Result]:
    def finding(rule: str, message: str) -> Result:
        return {"rule": rule, "path": rel, "message": message}

    try:
        cases = json.loads(case_file.read_text(encoding="utf-8"))
        if not isinstance(cases, list) or not cases:
            raise ValueError("expected a non-empty list of cases")
        for case in cases:
            if case.get("expect") not in ("ok", "error"):
                raise ValueError('"expect" must be "ok" or "error"')
    except (OSError, ValueError, AttributeError) as exc:
        return [finding("bad-case-file", f"{case_file.name}: {exc}")]
    out: List[Result] = []
    for number, case in enumerate(cases, 1):
        stdout, code = _run(
            script,
            [str(a) for a in case.get("args", [])],
            str(case.get("stdin", "")),
            root / str(case.get("cwd", ".")),
        )
        if stdout is None:
            out.append(finding("bad-output", f"case {number}: timed out"))
            continue
        verdict = check_script_output(stdout, code)
        if not verdict["ok"]:
            out.append(finding("bad-output", f"case {number}: {verdict['reason']}"))
        elif (case["expect"] == "ok") != (code == 0):
            out.append(
                finding(
                    "bad-output",
                    f"case {number}: expected {case['expect']}, exit code was {code}",
                )
            )
    return out


def check_contract(root: Path) -> Result:
    """Check every shipped script under `root`; `scripts` counts the entry points."""
    findings: List[Result] = []
    entries = 0
    sources = _test_sources(root)
    for group, script in _scripts(root):
        rel = script.relative_to(root).as_posix()
        if _ENTRY.search(script.read_text(encoding="utf-8", errors="replace")):
            entries += 1
            case_rel = f"tests/contract/{group}/{script.stem}.json"
            case_file = root / case_rel
            if not case_file.is_file():
                findings.append(
                    {
                        "rule": "no-case-file",
                        "path": rel,
                        "message": f"entry-point script has no case file: {case_rel}",
                    }
                )
            else:
                findings += _case_findings(root, rel, script, case_file)
        elif not _imports(script.stem, sources):
            findings.append(
                {
                    "rule": "module-not-tested",
                    "path": rel,
                    "message": f"no test imports module {script.stem}",
                }
            )
    return {"scripts": entries, "findings": findings}


def main(argv: Optional[List[str]] = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    root = Path(args[0] if args else ".").resolve()
    contract = check_contract(root)
    samples = check_samples(root / "tests" / "fixtures" / "scripts")
    result = {
        "scripts": contract["scripts"],
        "samples": samples["samples"],
        "findings": contract["findings"] + samples["findings"],
    }
    if result["findings"]:
        fail("findings", **result)
    ok(result)


if __name__ == "__main__":
    run(main)
