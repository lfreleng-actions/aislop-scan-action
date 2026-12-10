# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Replay fuzz corpus inputs without requiring the fuzzing engine."""

import importlib.util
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


@pytest.mark.xfail(strict=True, reason="Regression seeds expose reported defects")
def test_sarif_corpus(tmp_path: Path) -> None:
    module = load("fuzz_aislop_sarif")
    for seed in module.SEEDS:
        module.check(seed, tmp_path)


@pytest.mark.xfail(strict=True, reason="Regression seeds expose reported defects")
def test_summary_corpus(tmp_path: Path) -> None:
    module = load("fuzz_aislop_summary")
    for seed in module.SEEDS:
        module.check(seed, tmp_path)


@pytest.mark.xfail(strict=True, reason="Regression seeds expose reported defects")
def test_ruff_corpus(tmp_path: Path) -> None:
    module = load("fuzz_ruff_version")
    for seed in module.SEEDS:
        module.check(seed, tmp_path)


def test_each_oracle_rejects_a_wrong_result(tmp_path: Path) -> None:
    sarif = load("fuzz_aislop_sarif")
    report = {"cliVersion": "1", "diagnostics": []}
    with pytest.raises(AssertionError):
        sarif._assert_sarif(report, {})

    summary = load("fuzz_aislop_summary")
    with pytest.raises(AssertionError):
        summary.assert_contract({"diagnostics": []}, ["| wrong |"], [], "")

    ruff = load("fuzz_ruff_version")
    with pytest.raises(AssertionError):
        ruff.assert_version(("not-a-version", "source"))


def test_harness_discovery_literal_is_limited_to_harness_files() -> None:
    result = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.py"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    )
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
