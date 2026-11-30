# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Shared fixtures: the pinned aislop the tests that run it need."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PINNED = json.loads((ROOT / "package.json").read_text())["dependencies"]["aislop"]


def _version(binary: str) -> str:
    """Return the version an aislop binary reports."""
    out = subprocess.run([binary, "-V"], capture_output=True, text=True, check=True)
    return out.stdout.strip()


@pytest.fixture(scope="session")
def aislop() -> str:
    """Path to the pinned aislop binary, or skip the tests that run it.

    ``AISLOP_BIN`` names it; with that set, a missing binary or another
    version fails instead, so CI cannot pass by skipping. Otherwise the
    PATH may provide it.
    """
    explicit = os.environ.get("AISLOP_BIN")
    if explicit:
        if not os.access(explicit, os.X_OK):
            pytest.fail(f"AISLOP_BIN={explicit} is not an executable file")
        found = _version(explicit)
        if found != PINNED:
            pytest.fail(f"AISLOP_BIN is aislop {found}; package.json pins {PINNED}")
        return explicit
    binary = shutil.which("aislop") or ""
    if not binary:
        pytest.skip("aislop is not installed; set AISLOP_BIN to run this test")
    found = _version(binary)
    if found != PINNED:
        pytest.skip(f"aislop on PATH is {found}; this test needs {PINNED}")
    return binary
