# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Replay fuzz corpus inputs without requiring the fuzzing engine."""

import importlib.util
import shutil
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent
FUZZ = ROOT / "tests" / "fuzz"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, FUZZ / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sarif_corpus(tmp_path: Path) -> None:
    module = load("fuzz_aislop_sarif")
    for seed in module.SEEDS:
        module.check(seed, tmp_path)


def test_summary_corpus(tmp_path: Path) -> None:
    module = load("fuzz_aislop_summary")
    for seed in module.SEEDS:
        module.check(seed, tmp_path)


def test_ruff_corpus(tmp_path: Path) -> None:
    module = load("fuzz_ruff_version")
    for seed in module.SEEDS:
        module.check(seed, tmp_path)


def test_each_oracle_rejects_a_wrong_result(tmp_path: Path) -> None:
    sarif = load("fuzz_aislop_sarif")
    report = {
        "cliVersion": "1",
        "diagnostics": [{"rule": "r", "filePath": "a.py", "message": "m", "line": 2}],
    }
    with pytest.raises(AssertionError):
        sarif._assert_sarif(report, {})
    actual = sarif.aislop_sarif.to_sarif(report)
    result = actual["runs"][0]["results"][0]
    physical = result["locations"][0]["physicalLocation"]
    physical["artifactLocation"]["uri"] = "wrong.py"
    with pytest.raises(AssertionError):
        sarif._assert_sarif(report, actual)
    physical["artifactLocation"]["uri"] = "a.py"
    physical["region"]["startLine"] = 3
    with pytest.raises(AssertionError):
        sarif._assert_sarif(report, actual)

    summary = load("fuzz_aislop_summary")
    with pytest.raises(AssertionError):
        summary.assert_contract({"diagnostics": []}, ["| wrong |"], [], "")

    ruff = load("fuzz_ruff_version")
    with pytest.raises(AssertionError):
        ruff.assert_version(("not-a-version", "source"))
    with pytest.raises(AssertionError):
        ruff.assert_resolution(
            ("9.9.9", "fabricated source"),
            ("0.17.6", f"uv.lock in {tmp_path / 'project'}"),
        )


def test_harness_discovery_literal_is_limited_to_harness_files() -> None:
    if not (ROOT / ".git").exists() or shutil.which("git") is None:
        pytest.skip("no Git metadata")
    result = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.py"],
        cwd=ROOT,
        capture_output=True,
    )
    if result.returncode != 0:
        pytest.skip("no Git metadata")
    paths = [ROOT / path.decode() for path in result.stdout.split(b"\0") if path]
    literal = "import " + "atheris"
    matches = {
        path.relative_to(ROOT).as_posix()
        for path in paths
        if literal in path.read_text(encoding="utf-8")
    }
    assert matches == {
        "tests/fuzz/fuzz_aislop_sarif.py",
        "tests/fuzz/fuzz_aislop_summary.py",
        "tests/fuzz/fuzz_ruff_version.py",
    }
