# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Fuzz summary rendering and its workflow annotations."""

import base64
import io
import json
import sys
import tempfile
from collections.abc import Sequence
from contextlib import redirect_stdout
from pathlib import Path
from posixpath import basename
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import aislop_coverage  # noqa: E402
import aislop_summary  # noqa: E402
from aislop_context import Context  # noqa: E402

COVERAGE_RULES = {
    "security/dependency-audit-skipped",
    "dotnet/projects-skipped",
    "cppcheck/chunks-skipped",
}
LEVELS = {
    "error": "\u26d4 Error",
    "warning": "\u26a0\ufe0f Warning",
    "info": "\u2139\ufe0f Info",
}
ANNOTATION_LEVELS = {"error": "error", "warning": "warning", "info": "notice"}
SEEDS = (
    b'{"diagnostics":[{"line":Infinity}]}',
    b'{"diagnostics":[{"rule":1},{"rule":"a"}]}',
    b'{"diagnostics":[{"rule":[1]}]}',
    b'{"diagnostics":[{"filePath":5}]}',
    b'{"diagnostics":[{"filePath":"x|y\\nz","message":"a\\rb","rule":"r","line":-3}]}',
    b'{"diagnostics":[{"rule":"r\\ud800","message":"m\\udfff","filePath":"f"}]}',
    b'{"diagnostics":[{"rule":"security/dependency-audit-skipped",'
    b'"message":"m|x\\ry","help":"h\\nz"}]}',
    b'{"diagnostics":[{"rule":"r:a,b","filePath":"f,one:two","message":"m"}]}',
    base64.b64decode(
        "eyJkaWFnbm9zdGljcyI6W3sicnVsZSI6InN8fHxcXFxcXFxcXFxcXFxcXFxcXFxc"
        "XFxcXFxcXFxcXFxcfHx8fHx8fCJ9XX0="
    ),
    b'{"diagnostics":[{"rule":"r\\fvalue"}]}',
    b'{"diagnostics":[' + b"[" * 1100 + b"0" + b"]" * 1100 + b"]}",
)


def _text(value: object) -> str:
    """Independently make a JSON value safe to display as one text value."""
    if isinstance(value, str):
        text = value
    elif value is None:
        text = "None"
    elif isinstance(value, bool):
        text = "True" if value else "False"
    elif isinstance(value, int):
        try:
            text = str(value)
        except ValueError:
            text = "[integer]"
    elif isinstance(value, float):
        text = repr(value)
    else:
        text = "[non-string]"
    return text.encode("utf-8", "replace").decode("utf-8")


def _single_line(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ")


def _table_cell(value: str) -> str:
    cell = []
    backslashes = 0
    for char in _single_line(value):
        if char == "|" and backslashes % 2 == 0:
            cell.append("\\")
        cell.append(char)
        backslashes = backslashes + 1 if char == "\\" else 0
    return "".join(cell)


def _diagnostics(data: dict[str, Any]) -> list[dict[str, Any]]:
    raw = data.get("diagnostics")
    if not isinstance(raw, list):
        return []
    expected: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        raw_line = item.get("line")
        line = None
        if raw_line is not None:
            try:
                parsed = int(raw_line)
                line = parsed if parsed > 0 else None
            except (TypeError, ValueError, OverflowError):
                pass
        expected.append(
            {
                "engine": _text(item.get("engine", "?")),
                "rule": _text(item.get("rule", "?")),
                "level": _text(item.get("severity", "warning")),
                "msg": _text(item.get("message", "")).strip(),
                "help": _text(item.get("help") or "").strip(),
                "file": _text(item.get("filePath", "")),
                "line": line,
            }
        )
    order = {"error": 0, "warning": 1, "info": 2}
    expected.sort(
        key=lambda item: (
            order.get(item["level"], 99),
            item["rule"],
            item["file"],
            item["line"] or 0,
        )
    )
    return expected


def _pipes(row: str) -> int:
    count = 0
    backslashes = 0
    for char in row:
        if char == "\\":
            backslashes += 1
        else:
            if char == "|" and backslashes % 2 == 0:
                count += 1
            backslashes = 0
    return count


def _property(value: str) -> str:
    return (
        value.replace("%", "%25")
        .replace("\r", "%0D")
        .replace("\n", "%0A")
        .replace(":", "%3A")
        .replace(",", "%2C")
    )


def _data(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _expected(data: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    diagnostics = _diagnostics(data)
    findings = [item for item in diagnostics if item["rule"] not in COVERAGE_RULES]
    notices = [item for item in diagnostics if item["rule"] in COVERAGE_RULES]

    finding_rows = []
    for item in findings:
        level = item["level"]
        label = _table_cell(LEVELS.get(level, level))
        file = _single_line(item["file"])
        short = basename(file) or file
        short = _table_cell(short)
        location_label = short + (f":{item['line']}" if item["line"] else "")
        location = f"`{location_label}`" if file else ""
        message = _table_cell(item["msg"])
        if len(message) > 200:
            message = message[:197] + "..."
        engine = _table_cell(item["engine"])
        rule = _table_cell(item["rule"])
        row = f"| {label} | `{engine}` | `{rule}` | {location} | {message} |"
        finding_rows.append(row)

    coverage_rows = []
    annotation_lines = []
    for item in notices:
        detail = item["msg"] or item["rule"]
        if item["help"]:
            detail = f"{detail}: {item['help']}"
        raw_detail = _single_line(detail)
        escaped_detail = _table_cell(raw_detail)
        coverage_rows.append(f"| `{_table_cell(item['rule'])}` | {escaped_detail} |")
        warning = "::warning title=aislop%3A scan coverage degraded::" + _data(
            f"{item['rule']}: {raw_detail}"
        )
        annotation_lines.append(warning)

    for item in findings:
        level = ANNOTATION_LEVELS.get(item["level"], "warning")
        parts = []
        if item["file"]:
            parts.append(f"file={_property(item['file'])}")
        if item["line"]:
            parts.append(f"line={item['line']}")
        parts.append(f"title={_property('aislop: ' + item['rule'])}")
        message = item["msg"].replace("\n", " ").strip() or item["rule"]
        annotation_lines.append(f"::{level} {','.join(parts)}::{_data(message)}")
    return finding_rows, coverage_rows, annotation_lines


def assert_contract(
    data: dict[str, Any],
    finding_rows: Sequence[str],
    coverage_rows: Sequence[str],
    annotation_output: str,
) -> None:
    """Require one complete table row and annotation per input diagnostic."""
    expected_findings, expected_coverage, expected_annotations = _expected(data)
    assert list(finding_rows) == expected_findings
    assert list(coverage_rows) == expected_coverage
    for row in [*finding_rows, *coverage_rows]:
        assert "\r" not in row and "\n" not in row
        assert _pipes(row) == (6 if row in expected_findings else 3)
    assert "\r" not in annotation_output
    actual_annotations = annotation_output[:-1].split("\n") if annotation_output else []
    assert all(line.startswith("::") for line in actual_annotations)
    assert actual_annotations == expected_annotations


def _capture(data: dict[str, Any]) -> str:
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="utf-8", errors="strict")
    findings, coverage = aislop_coverage.partition(aislop_summary._normalise(data))
    with redirect_stdout(stream):
        aislop_coverage.emit_warnings(coverage)
        aislop_summary._emit_annotations(findings, len(findings))
    stream.flush()
    return raw.getvalue().decode("utf-8", "strict")


def check(data: bytes, root: Path) -> None:
    """Load a report, render both tables, and check its emitted commands."""
    path = root / "report.json"
    path.write_bytes(data)
    report = aislop_summary._load_report(path)
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        assert report is None
        return
    if not isinstance(parsed, dict):
        assert report is None
        return
    assert isinstance(report, dict)
    assert report == parsed
    findings, coverage = aislop_coverage.partition(aislop_summary._normalise(report))
    context: Context = {
        "json_path": path,
        "top_n": len(findings),
        "scope": "",
        "annotate": False,
        "engines_ready": True,
        "summary_path": None,
        "repo": "",
        "sha": "",
        "short_sha": "",
        "server": "",
    }
    finding_table = aislop_summary._render_findings_table(findings, context)
    coverage_table = aislop_coverage.render(coverage, True)
    finding_rows = [line for line in finding_table if line.startswith("|")][2:]
    coverage_rows = [line for line in coverage_table if line.startswith("|")][2:]
    assert_contract(parsed, finding_rows, coverage_rows, _capture(report))


def start() -> None:
    """Start libFuzzer with the in-memory regression corpus."""
    import atheris

    atheris.instrument_all()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        corpus = root / "corpus"
        corpus.mkdir()
        for index, seed in enumerate(SEEDS):
            (corpus / f"seed-{index}").write_bytes(seed)
        args = sys.argv[1:]
        if not any(Path(argument).is_file() for argument in args):
            args = [*args, str(corpus)]
        atheris.Setup([sys.argv[0], *args], lambda data: check(data, root))
        atheris.Fuzz()


if __name__ == "__main__":
    start()
