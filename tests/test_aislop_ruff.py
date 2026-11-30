# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Guard aislop's ``--ruff project`` switch the action relies on.

aislop 0.23.0 started packaging a Python engine under ``tools/python``
that implements a subset of Ruff's rules. From 0.24.0 the action
leaves it in place and scans with ``--ruff project``, which runs Ruff
from a trusted project venv or the PATH, where the action puts the
Ruff it prepared. This test scans a small Python tree with the pinned
aislop, prepared as the action prepares it, and a recording ``ruff``
stub first on the PATH. When a future aislop stops honouring the
switch, this fails rather than the action silently scanning with
something else.
"""

import json
import os
import subprocess
from pathlib import Path

RUFF_STUB = """\
#!/bin/sh
printf '%s\\n' "$*" >> "$RUFF_LOG"
case "$1" in
  check) echo '[]' ;;
esac
"""

# The organisation's canonical selection, which the packaged engine
# only partly implements.
RUFF_CONFIG = """\
[lint]
select = ["E", "W", "F", "I", "B", "C4", "UP"]
"""


def test_aislop_runs_the_ruff_on_the_path(aislop: str, tmp_path: Path) -> None:
    package = Path(os.path.realpath(aislop)).parents[1]
    assert (package / "package.json").is_file(), f"no aislop package at {package}"
    # The switch must reach the Ruff on the PATH with the packaged
    # engine still in place, as the action leaves it.
    engine = package / "tools" / "python"
    assert engine.is_dir(), f"{engine} is missing; prepare aislop as testing.yaml does"

    stubs = tmp_path / "stubs"
    stubs.mkdir()
    ruff = stubs / "ruff"
    ruff.write_text(RUFF_STUB)
    ruff.chmod(0o755)
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "probe.py").write_text("import os\n\nprint(os.sep)\n")
    (tree / ".ruff.toml").write_text(RUFF_CONFIG)
    log = tmp_path / "ruff.log"
    env = {
        **os.environ,
        "AISLOP_NO_TELEMETRY": "1",
        "AISLOP_NO_HISTORY": "1",
        "PATH": f"{stubs}{os.pathsep}{os.environ.get('PATH', '')}",
        "RUFF_LOG": str(log),
    }
    out = subprocess.run(  # noqa: S603
        [aislop, "ci", "--ruff", "project", "--format", "json"],
        cwd=tree,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.stdout, f"aislop ci wrote nothing: {out.stderr}"
    report = json.loads(out.stdout)

    calls = log.read_text().splitlines() if log.exists() else []
    assert any(call.startswith("check ") for call in calls), calls
    assert any(call.startswith("format ") for call in calls), calls
    rules = {diagnostic["rule"] for diagnostic in report["diagnostics"]}
    assert "ruff/unsupported-rules" not in rules
