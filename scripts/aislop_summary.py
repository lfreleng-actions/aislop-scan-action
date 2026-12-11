# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Summarise an aislop JSON report for the GitHub Actions step summary.

Read the aislop JSON report at ``$AISLOP_JSON`` and write a
human-readable markdown summary to ``$GITHUB_STEP_SUMMARY``. Also emit
a compact listing to stdout and, when annotations are enabled,
``::warning``/``::error``/``::notice`` workflow commands for the top
findings so they surface as inline PR annotations.

Diagnostics that record reduced coverage rather than a defect are
rendered separately by ``aislop_coverage`` and kept out of the
finding counts.

Configuration comes from the environment:

* ``AISLOP_JSON``     path to the aislop JSON report (required)
* ``AISLOP_TOP_N``    max findings to detail and annotate (default 10)
* ``AISLOP_SCOPE``    scope label shown in the summary header
* ``AISLOP_ANNOTATE`` emit workflow-command annotations when ``true``
* ``AISLOP_ENGINES_READY`` ``false`` when an engine binary is missing
"""

import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from posixpath import basename
from typing import Any
from urllib.parse import quote

import aislop_coverage
from wf_commands import escape_wf_data, escape_wf_property

LEVEL_LABEL = {
    "error": "\u26d4 Error",
    "warning": "\u26a0\ufe0f Warning",
    "info": "\u2139\ufe0f Info",
}
LEVEL_ORDER = ["error", "warning", "info"]
WARN_CMD = {"error": "error", "warning": "warning", "info": "notice"}
MAX_MSG_LEN = 200

Finding = dict[str, Any]


def _display(value: object) -> str:
    """Render an untrusted JSON scalar without recursing into containers."""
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
    """Keep an untrusted value on one rendered line."""
    return value.replace("\r", " ").replace("\n", " ")


def _table_cell(value: str) -> str:
    """Keep an untrusted value inside one Markdown table cell."""
    cell: list[str] = []
    backslashes = 0
    for char in _single_line(value):
        if char == "|" and backslashes % 2 == 0:
            cell.append("\\")
        cell.append(char)
        backslashes = backslashes + 1 if char == "\\" else 0
    return "".join(cell)


def _render_link(file: str, line: int | None, repo: str, sha: str, server: str) -> str:
    """Render a path:line link with the basename as visible text."""
    if not file:
        return ""
    short = _table_cell(basename(file) or file)
    label = short + (f":{line}" if line else "")
    if not repo or not sha:
        return f"`{label}`"
    anchor = f"#L{line}" if line else ""
    url = f"{server}/{repo}/blob/{sha}/{quote(file)}{anchor}"
    return f"[`{label}`]({url})"


def _load_report(json_path: Path) -> dict[str, Any] | None:
    """Load the aislop JSON report; return None when unreadable."""
    try:
        with json_path.open(encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def _normalise(data: dict[str, Any]) -> list[Finding]:
    """Extract and sort the diagnostics from an aislop report.

    aislop reports ``line: 0`` for whole-file findings; normalise that
    to ``None`` so summaries and annotations omit the meaningless
    location.
    """
    findings: list[Finding] = []
    diags = data.get("diagnostics")
    if not isinstance(diags, list):
        diags = []
    for diag in diags:
        if not isinstance(diag, dict):
            continue
        raw_line = diag.get("line")
        line: int | None = None
        if raw_line is not None:
            try:
                parsed_line = int(raw_line)
                line = parsed_line if parsed_line > 0 else None
            except (TypeError, ValueError, OverflowError):
                line = None
        findings.append(
            {
                "engine": _display(diag.get("engine", "?")),
                "rule": _display(diag.get("rule", "?")),
                "level": _display(diag.get("severity", "warning")),
                "msg": _display(diag.get("message", "")).strip(),
                "help": _display(diag.get("help") or "").strip(),
                "file": _display(diag.get("filePath", "")),
                "line": line,
            }
        )

    def sort_key(f: Finding) -> tuple[int, str, str, int]:
        try:
            idx = LEVEL_ORDER.index(f["level"])
        except ValueError:
            idx = 99
        return (idx, f["rule"], f["file"], f["line"] or 0)

    findings.sort(key=sort_key)
    return findings


def _int_env(name: str, default: int) -> int:
    """Read an integer from the environment; fall back on bad input."""
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


# The repo segment must not be all dots ("." / "..") so a "valid"
# override can never URL-normalise into a different blob-link path.
# Owner: alphanumeric with inner hyphens/underscores (underscores
# appear in Enterprise Managed User logins); no dots, no leading or
# trailing separator. Repo: must not be all dots ("." / "..") so a
# "valid" override can never URL-normalise into a different
# blob-link path.
_REPO_RE = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9_-]*[A-Za-z0-9])?"
    r"/(?!\.+$)[A-Za-z0-9._-]+$"
)
_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


def _label_overrides() -> tuple[str, str]:
    """Read and validate the summary label override pair.

    ``AISLOP_REPOSITORY`` and ``AISLOP_SHA`` override the ambient
    GitHub values so summaries can label a checkout of a different
    repository (for example in an organisation-wide scan matrix).
    The pair applies atomically and each value must be well formed
    (``owner/repo``; 7-40 hex-digit SHA): a partial or malformed
    override would mislabel the summary or break its links, so it is
    ignored with a warning.
    """
    repo = os.environ.get("AISLOP_REPOSITORY", "").strip()
    sha = os.environ.get("AISLOP_SHA", "").strip()
    if not repo and not sha:
        return "", ""
    if not (_REPO_RE.match(repo) and _SHA_RE.match(sha)):
        print(
            "::warning::AISLOP_REPOSITORY and AISLOP_SHA must be set"
            " together as owner/repo and a 7-40 hex-digit commit SHA;"
            " ignoring the override"
        )
        return "", ""
    return repo, sha


def _read_context() -> dict[str, Any]:
    """Collect configuration and repository context from the env."""
    repo_override, sha_override = _label_overrides()
    sha = sha_override or os.environ.get("GITHUB_SHA", "")
    return {
        "json_path": Path(os.environ["AISLOP_JSON"]),
        "top_n": _int_env("AISLOP_TOP_N", 10),
        "scope": os.environ.get("AISLOP_SCOPE", ""),
        "annotate": os.environ.get("AISLOP_ANNOTATE", "") == "true",
        # Unset means the caller did not run the provisioning step;
        # only an explicit 'false' marks the engines as missing.
        "engines_ready": os.environ.get("AISLOP_ENGINES_READY", "true") != "false",
        "summary_path": os.environ.get("GITHUB_STEP_SUMMARY"),
        "server": os.environ.get("GITHUB_SERVER_URL", "https://github.com"),
        "repo": repo_override or os.environ.get("GITHUB_REPOSITORY", ""),
        "sha": sha,
        "short_sha": sha[:7] if sha else "?",
    }


def _render_header(
    data: dict[str, Any], total: int, degraded: bool, ctx: dict[str, Any]
) -> list[str]:
    """Render the score line, scan context, and finding totals."""
    counts = data.get("summary")
    if not isinstance(counts, dict):
        counts = {}
    score = data.get("score")
    label = data.get("label", "")
    out: list[str] = []
    if score is None:
        out.append("Score: not scoreable (no supported files in scope)")
    else:
        out.append(f"Score: **{score}/100** ({label})")
    out.append("")
    out.append(f"`{ctx['repo']}@{ctx['short_sha']}`")
    if ctx["scope"]:
        out.append(f"scope: {ctx['scope']}")
    out.append(f"cli: `aislop {data.get('cliVersion', '?')}`")
    out.append("")
    if total == 0 and not degraded:
        out.append("No findings \u2705")
    elif total == 0:
        out.append(
            "No findings, but the scan ran with reduced coverage \u26a0\ufe0f"
            " (see Coverage below)"
        )
    else:
        out.append(
            f"{total} finding(s): "
            f"{counts.get('errors', 0)} error(s), "
            f"{counts.get('warnings', 0)} warning(s); "
            f"{counts.get('fixable', 0)} auto-fixable "
            f"across {counts.get('files', 0)} file(s) \u26a0\ufe0f"
        )
    out.append("")
    return out


def _render_engines(data: dict[str, Any], coverage: list[Finding]) -> list[str]:
    """Render the per-engine issue and skip table.

    aislop's per-engine issue counts include coverage notices, so
    subtract them by engine; otherwise a run reading "No findings"
    would still show one Security issue.
    """
    engines = data.get("engines")
    if not isinstance(engines, dict) or not engines:
        return []
    notices: Counter[str] = Counter(item["engine"] for item in coverage)
    out = ["## Engines", "", "| Engine | Issues | Skipped |"]
    out.append("| --- | ---: | --- |")
    for name, eng in engines.items():
        if not isinstance(eng, dict):
            eng = {}
        issues = eng.get("issues", 0)
        if isinstance(issues, int):
            issues = max(issues - notices.get(name, 0), 0)
        skipped = "yes" if eng.get("skipped") else "no"
        out.append(f"| `{name}` | {issues} | {skipped} |")
    out.append("")
    return out


def _render_breakdowns(
    level_counts: Counter[str], rule_counts: Counter[str]
) -> list[str]:
    """Render the counts-by-severity and counts-by-rule tables."""
    out = ["## Counts by severity", "", "| Severity | Count |"]
    out.append("| --- | ---: |")
    for lvl in LEVEL_ORDER:
        if lvl in level_counts:
            out.append(f"| {LEVEL_LABEL.get(lvl, lvl)} | {level_counts[lvl]} |")
    out.extend(["", "## Counts by rule", "", "| Rule | Count |"])
    out.append("| --- | ---: |")
    for rid, n in rule_counts.most_common():
        out.append(f"| `{rid}` | {n} |")
    out.append("")
    return out


def _render_findings_table(findings: list[Finding], ctx: dict[str, Any]) -> list[str]:
    """Render the detail table for the top findings."""
    total = len(findings)
    shown = findings[: ctx["top_n"]]
    extra = total - len(shown)
    heading = f"## Top {len(shown)} findings"
    if extra > 0:
        heading += f" (of {total}; {extra} more in the report)"
    out = [heading, ""]
    out.append("| Severity | Engine | Rule | Location | Message |")
    out.append("| --- | --- | --- | --- | --- |")
    for f in shown:
        level = f["level"]
        if not isinstance(level, str):
            level = "warning"
        lvl_label = _table_cell(LEVEL_LABEL.get(level, level))
        msg = _table_cell(f["msg"])
        if len(msg) > MAX_MSG_LEN:
            msg = msg[: MAX_MSG_LEN - 3] + "..."
        loc = _render_link(f["file"], f["line"], ctx["repo"], ctx["sha"], ctx["server"])
        engine = _table_cell(f["engine"])
        rule = _table_cell(f["rule"])
        out.append(f"| {lvl_label} | `{engine}` | `{rule}` | {loc} | {msg} |")
    return out


def _print_console(
    data: dict[str, Any],
    findings: list[Finding],
    coverage: list[Finding],
    level_counts: Counter[str],
    rule_counts: Counter[str],
    top_n: int,
) -> None:
    """Print a compact grouped listing to the job log."""
    print("::group::aislop summary")
    by_level = {LEVEL_LABEL.get(k, k): v for k, v in level_counts.items()}
    print(
        f"Score: {data.get('score')}  label: {data.get('label', '')}  "
        f"total: {len(findings)}  by-level: {by_level}  "
        f"rules: {len(rule_counts)}  coverage notices: {len(coverage)}"
    )
    for f in findings[:top_n]:
        lvl_label = LEVEL_LABEL.get(f["level"], f["level"])
        loc_str = f["file"] + (f":{f['line']}" if f["line"] else "")
        print(f"  {lvl_label}  {f['rule']:<28}  {loc_str}")
    for item in coverage:
        print(
            f"  \u26a0\ufe0f coverage  {item['rule']:<28}  {aislop_coverage.detail(item)}"
        )
    print("::endgroup::")


def _emit_annotations(findings: list[Finding], top_n: int) -> None:
    """Emit workflow-command annotations for the top findings.

    The commands keep the full rule id in the title since GitHub shows
    them out of context (for example in PR file annotations). Property
    values follow GitHub's workflow-command escaping rules so ``,``
    and ``:`` in titles or paths cannot break the format.
    """
    for f in findings[:top_n]:
        cmd = WARN_CMD.get(f["level"], "warning")
        parts = []
        if f["file"]:
            parts.append(f"file={escape_wf_property(f['file'])}")
        if f["line"]:
            parts.append(f"line={f['line']}")
        ann_title = f"aislop: {f['rule']}"
        parts.append(f"title={escape_wf_property(ann_title)}")
        msg = f["msg"].replace("\n", " ").strip() or f["rule"]
        print(f"::{cmd} {','.join(parts)}::{escape_wf_data(msg)}")


def _write(lines: list[str], summary_path: str | None) -> None:
    """Append the rendered markdown lines to the step summary file."""
    if not summary_path:
        return
    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def summarise() -> int:
    """Read the aislop report and write the summary; return exit code."""
    ctx = _read_context()
    title = "# \U0001f9f9 AI Slop Scan"
    if ctx["repo"]:
        title += f": {ctx['repo']}"
    out = [title, ""]

    data = _load_report(ctx["json_path"])
    if data is None:
        out.append("aislop produced no readable JSON report \u26a0\ufe0f")
        out.append("")
        out.append("Check the scan step log for tool errors.")
        _write(out, ctx["summary_path"])
        print("aislop summary: no readable JSON report")
        return 0

    findings, coverage = aislop_coverage.partition(_normalise(data))
    degraded = bool(coverage) or not ctx["engines_ready"]
    total = len(findings)
    level_counts: Counter[str] = Counter(f["level"] for f in findings)
    rule_counts: Counter[str] = Counter(f["rule"] for f in findings)

    out.extend(_render_header(data, total, degraded, ctx))
    out.extend(aislop_coverage.render(coverage, ctx["engines_ready"]))
    out.extend(_render_engines(data, coverage))
    if total > 0:
        out.extend(_render_breakdowns(level_counts, rule_counts))
        out.extend(_render_findings_table(findings, ctx))
    _write(out, ctx["summary_path"])

    _print_console(data, findings, coverage, level_counts, rule_counts, ctx["top_n"])
    aislop_coverage.emit_warnings(coverage)
    if ctx["annotate"]:
        _emit_annotations(findings, ctx["top_n"])
    return 0


if __name__ == "__main__":
    sys.exit(summarise())
