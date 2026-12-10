# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Fuzz the documented JSON-report-to-SARIF conversion contract."""

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import aislop_sarif  # noqa: E402

SEEDS = (
    b'{"cliVersion":"1","diagnostics":[]}',
    b'{"cliVersion":"1","diagnostics":[{"rule":"r","filePath":"f","message":"m","line":'
    + b"9" * 5000
    + b"}]}",
    b'{"cliVersion":"1","diagnostics":[],"extra":['
    + b"[" * 1100
    + b"0"
    + b"]" * 1100
    + b"]}",
    b'{"cliVersion":"1","diagnostics":[{"rule":"r","filePath":"f","message":"m","help":["x"]}]}',
    b'{"cliVersion":"1","diagnostics":[{"rule":"a","filePath":"a.py","message":"first"},'
    b'{"rule":"b","filePath":"b.py","message":"second"}]}',
    b'{"cliVersion":"1","diagnostics":[{"rule":"r","filePath":"f","message":"m","changeContext":NaN}]}',
)
VALID = (SEEDS[0], SEEDS[3], SEEDS[4])


def _assert_sarif(report: object, actual: object) -> None:
    """Check result ordering, rule references, positions, and text types."""
    assert isinstance(report, dict)
    diagnostics = report.get("diagnostics")
    assert isinstance(diagnostics, list)
    assert isinstance(actual, dict)
    runs = actual.get("runs")
    assert isinstance(runs, list) and len(runs) == 1
    run = runs[0]
    assert isinstance(run, dict)
    tool = run.get("tool")
    assert isinstance(tool, dict)
    driver = tool.get("driver")
    assert isinstance(driver, dict)
    rules = driver.get("rules")
    results = run.get("results")
    assert isinstance(rules, list)
    assert isinstance(results, list) and len(results) == len(diagnostics)

    expected_rules: list[str] = []
    rule_indices: dict[str, int] = {}
    for diagnostic in diagnostics:
        assert isinstance(diagnostic, dict)
        rule = diagnostic.get("rule")
        assert isinstance(rule, str)
        if rule not in rule_indices:
            rule_indices[rule] = len(expected_rules)
            expected_rules.append(rule)
    assert len(rules) == len(expected_rules)
    for rule, expected in zip(rules, expected_rules, strict=True):
        assert isinstance(rule, dict) and rule.get("id") == expected

    for diagnostic, result in zip(diagnostics, results, strict=True):
        assert isinstance(diagnostic, dict) and isinstance(result, dict)
        rule = diagnostic["rule"]
        assert result.get("ruleId") == rule
        assert type(result.get("ruleIndex")) is int
        index = result["ruleIndex"]
        assert 0 <= index < len(rules) and rules[index]["id"] == rule
        message = result.get("message")
        assert isinstance(message, dict)
        assert message.get("text") == diagnostic["message"]
        locations = result.get("locations")
        assert isinstance(locations, list) and len(locations) == 1
        location = locations[0]
        assert isinstance(location, dict)
        physical = location.get("physicalLocation")
        assert isinstance(physical, dict)
        artifact = physical.get("artifactLocation")
        assert isinstance(artifact, dict)
        assert artifact.get("uri") == diagnostic["filePath"].replace(os.sep, "/")
        region = physical.get("region")
        assert isinstance(region, dict)
        for key in ("startLine", "startColumn"):
            expected = diagnostic.get("line" if key == "startLine" else "column", 0)
            assert type(expected) is int
            assert type(region.get(key)) is int and region[key] == max(expected, 1)

    pending: list[object] = [actual]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            for key, child in value.items():
                if key == "text":
                    assert isinstance(child, str)
                pending.append(child)
        elif isinstance(value, list):
            pending.extend(value)
    json.dumps(actual, allow_nan=False)


def check(data: bytes, root: Path) -> None:
    """Run load_report and check successful conversions against the input."""
    path = root / "report.json"
    path.write_bytes(data)
    try:
        report = aislop_sarif.load_report(path)
    except aislop_sarif.ReportError as error:
        assert data not in VALID, "a known-valid report must load"
        assert path.name in str(error)
        return
    expected_report = json.loads(data.decode("utf-8"))
    try:
        actual = aislop_sarif.to_sarif(report)
    except aislop_sarif.ReportError:
        assert data not in VALID, "a known-valid report must convert"
        return
    _assert_sarif(expected_report, actual)


def start() -> None:
    """Start libFuzzer with the in-memory regression corpus."""
    import atheris

    atheris.instrument_all()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        corpus = root / "corpus"
        work = root / "work"
        corpus.mkdir()
        work.mkdir()
        for index, seed in enumerate(SEEDS):
            (corpus / f"seed-{index}").write_bytes(seed)
        args = sys.argv[1:]
        if not any(Path(argument).is_file() for argument in args):
            args = [*args, str(corpus)]
        atheris.Setup([sys.argv[0], *args], lambda data: check(data, work))
        atheris.Fuzz()


if __name__ == "__main__":
    start()
