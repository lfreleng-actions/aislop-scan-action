# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Tests for the aislop pre-commit hook this repository publishes.

pre-commit and prek install the repository as a Node package and put
its ``bin`` entries on the hook's PATH, so the manifest's entry, the
``bin`` map and the ``files`` list in ``package.json`` have to agree.
The wrapper tests run it beside a stub or the real aislop package.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path, PurePosixPath
from typing import NamedTuple

import pytest

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / ".pre-commit-hooks.yaml"
PACKAGE = json.loads((ROOT / "package.json").read_text())
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not on PATH")

STUB_CLI = """\
import { writeFileSync } from "node:fs";
writeFileSync(
  process.env.STUB_RECORD,
  JSON.stringify({
    argv: process.argv.slice(2),
    telemetry: process.env.AISLOP_NO_TELEMETRY ?? null,
  }),
);
process.exit(Number(process.env.STUB_STATUS ?? "0"));
"""

# Stands in for aislop-tools: records that it ran, installs a placeholder
# golangci-lint when asked to, and exits with a chosen status.
STUB_TOOLS = """\
import { appendFileSync, chmodSync, mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
appendFileSync(process.env.STUB_TOOLS_RECORD, "ran\\n");
if (process.env.STUB_TOOLS_INSTALL === "1") {
  const bin = path.join(
    path.dirname(fileURLToPath(import.meta.url)), "..", "tools", "bin",
  );
  mkdirSync(bin, { recursive: true });
  const name = process.platform === "win32" ? "golangci-lint.exe" : "golangci-lint";
  const engine = path.join(bin, name);
  writeFileSync(engine, "#!/bin/sh\\n");
  chmodSync(engine, 0o755);
}
process.exit(Number(process.env.STUB_TOOLS_STATUS ?? "0"));
"""

# Preloaded into every node process of a run to stand in for Windows,
# where aislop and its installer name the engine golangci-lint.exe.
FAKE_WIN32 = 'Object.defineProperty(process, "platform", { value: "win32" });\n'


def entry() -> str:
    """Return the ``entry`` of the ``aislop`` hook in the manifest."""
    text = MANIFEST.read_text()
    match = re.search(r"^- id: aislop\n(?:  .*\n)*?  entry: (.+)$", text, re.M)
    assert match, "no aislop hook with an entry in .pre-commit-hooks.yaml"
    return match.group(1).strip().strip("'\"")


def wrapper() -> Path:
    """Return the file the hook's entry runs, through the ``bin`` map."""
    return ROOT / PACKAGE["bin"][entry().split()[0]]


def place(tmp_path: Path) -> Path:
    """Copy the wrapper into ``tmp_path`` and return the copy."""
    copy = tmp_path / wrapper().name
    shutil.copyfile(wrapper(), copy)
    return copy


def executable(target: Path) -> None:
    """Write a placeholder executable at ``target``."""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("#!/bin/sh\n")
    target.chmod(0o755)


def stub(tmp_path: Path, *, bundled: bool, engine: str) -> Path:
    """Build a stub aislop package and return the copied wrapper.

    With ``bundled`` the package carries its own golangci-lint, named
    ``engine``, as one that ``aislop-tools`` has already provisioned.
    """
    package = tmp_path / "node_modules" / "aislop"
    package.mkdir(parents=True)
    (package / "package.json").write_text(
        json.dumps(
            {
                "name": "aislop",
                "type": "module",
                "exports": {".": "./dist/index.js"},
                "bin": {
                    "aislop": "dist/cli.js",
                    "aislop-tools": "scripts/install-tools.mjs",
                },
            }
        )
    )
    (package / "dist").mkdir()
    (package / "dist" / "index.js").write_text("export {};\n")
    (package / "dist" / "cli.js").write_text(STUB_CLI)
    (package / "scripts").mkdir()
    (package / "scripts" / "install-tools.mjs").write_text(STUB_TOOLS)
    if bundled:
        executable(package / "tools" / "bin" / engine)
    return place(tmp_path)


class Run(NamedTuple):
    """What one wrapper run against the stub did."""

    result: subprocess.CompletedProcess[str]
    record: dict[str, object] | None
    provisioned: int


def run_stub(
    tmp_path: Path,
    *args: str,
    status: int = 0,
    telemetry: str | None = None,
    bundled: bool = True,
    on_path: bool = False,
    install: bool = False,
    tools_status: int = 0,
    win32: bool = False,
) -> Run:
    """Run the wrapper against the stub and report what happened.

    PATH holds only a scratch directory, with a golangci-lint in it when
    ``on_path`` is set, so the runner's own tools cannot leak in. With
    ``win32`` every node process reports Windows as its platform and
    the engine carries the ``.exe`` name.
    """
    engine = "golangci-lint.exe" if win32 else "golangci-lint"
    script = stub(tmp_path, bundled=bundled, engine=engine)
    record = tmp_path / "record.json"
    tools = tmp_path / "tools.log"
    tools.write_text("")
    path = tmp_path / "path"
    path.mkdir()
    if on_path:
        executable(path / engine)
    env = {
        **os.environ,
        "PATH": str(path),
        "STUB_RECORD": str(record),
        "STUB_STATUS": str(status),
        "STUB_TOOLS_RECORD": str(tools),
        "STUB_TOOLS_INSTALL": "1" if install else "0",
        "STUB_TOOLS_STATUS": str(tools_status),
    }
    env.pop("AISLOP_NO_TELEMETRY", None)
    if telemetry is not None:
        env["AISLOP_NO_TELEMETRY"] = telemetry
    env.pop("NODE_OPTIONS", None)
    if win32:
        preload = tmp_path / "win32.cjs"
        preload.write_text(FAKE_WIN32)
        env["NODE_OPTIONS"] = f"--require {preload}"
    result = subprocess.run(  # noqa: S603
        [str(NODE), str(script), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    recorded = json.loads(record.read_text()) if record.exists() else None
    return Run(result, recorded, len(tools.read_text().splitlines()))


@pytest.mark.xfail(strict=True, reason="hook not yet published")
def test_pieces_agree() -> None:
    target = wrapper()
    assert target.is_file()
    assert target.suffix == ""
    relative = PurePosixPath(PACKAGE["bin"][entry().split()[0]])
    assert relative.parts[0] in PACKAGE["files"]


@needs_node
@pytest.mark.xfail(strict=True, reason="hook not yet published")
def test_wrapper_passes_arguments(tmp_path: Path) -> None:
    args = ("ci", "--human", "two words", "--", "-V")
    run = run_stub(tmp_path, *args)
    assert run.result.returncode == 0, run.result.stderr
    assert run.record is not None
    assert run.record["argv"] == list(args)


@needs_node
@pytest.mark.xfail(strict=True, reason="hook not yet published")
def test_wrapper_propagates_status(tmp_path: Path) -> None:
    assert run_stub(tmp_path, "ci", status=3).result.returncode == 3


@needs_node
@pytest.mark.xfail(strict=True, reason="hook not yet published")
@pytest.mark.parametrize("telemetry", [None, "0", ""])
def test_wrapper_disables_telemetry(tmp_path: Path, telemetry: str | None) -> None:
    run = run_stub(tmp_path, "ci", telemetry=telemetry)
    assert run.result.returncode == 0, run.result.stderr
    assert run.record is not None
    assert run.record["telemetry"] == "1"


@needs_node
@pytest.mark.xfail(strict=True, reason="hook not yet published")
@pytest.mark.parametrize("where", ["bundled", "on_path"])
def test_wrapper_keeps_present_engine(tmp_path: Path, where: str) -> None:
    run = run_stub(
        tmp_path, "ci", bundled=where == "bundled", on_path=where == "on_path"
    )
    assert run.result.returncode == 0, run.result.stderr
    assert run.provisioned == 0
    assert run.record is not None


@needs_node
@pytest.mark.xfail(strict=True, reason="hook not yet published")
@pytest.mark.parametrize("tools_status", [0, 1])
def test_wrapper_provisions_missing_engine(tmp_path: Path, tools_status: int) -> None:
    # aislop-tools exits 1 when an optional analyzer fails even though
    # golangci-lint installed, so the outcome decides, not its status.
    run = run_stub(
        tmp_path, "ci", bundled=False, install=True, tools_status=tools_status
    )
    assert run.result.returncode == 0, run.result.stderr
    assert run.provisioned == 1
    assert run.record is not None


@needs_node
@pytest.mark.xfail(strict=True, reason="hook not yet published")
def test_wrapper_fails_without_engine(tmp_path: Path) -> None:
    run = run_stub(tmp_path, "ci", bundled=False, tools_status=1)
    assert run.result.returncode == 2
    assert run.provisioned == 1
    assert run.record is None
    assert "golangci-lint" in run.result.stderr


@needs_node
@pytest.mark.xfail(strict=True, reason="hook not yet published")
@pytest.mark.parametrize("where", ["bundled", "on_path", "provisioned"])
def test_wrapper_finds_windows_engine(tmp_path: Path, where: str) -> None:
    run = run_stub(
        tmp_path,
        "ci",
        bundled=where == "bundled",
        on_path=where == "on_path",
        install=where == "provisioned",
        win32=True,
    )
    assert run.result.returncode == 0, run.result.stderr
    assert run.provisioned == (1 if where == "provisioned" else 0)
    assert run.record is not None


def package_root(binary: str) -> Path:
    """Return the aislop package directory behind an aislop binary."""
    for parent in Path(binary).resolve().parents:
        manifest = parent / "package.json"
        if manifest.is_file() and json.loads(manifest.read_text()).get("name") == (
            "aislop"
        ):
            return parent
    message = f"no aislop package.json above {binary}"
    raise AssertionError(message)


@needs_node
@pytest.mark.xfail(strict=True, reason="hook not yet published")
def test_wrapper_runs_pinned_aislop(tmp_path: Path, aislop: str) -> None:
    modules = tmp_path / "node_modules"
    modules.mkdir()
    (modules / "aislop").symlink_to(package_root(aislop), target_is_directory=True)
    script = place(tmp_path)
    # A golangci-lint on PATH keeps the wrapper from provisioning one
    # into the real package when that package has none of its own.
    path = tmp_path / "path"
    executable(path / "golangci-lint")
    env = {**os.environ, "PATH": os.pathsep.join([str(path), os.environ["PATH"]])}
    result = subprocess.run(  # noqa: S603
        [str(NODE), str(script), "-V"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == PACKAGE["dependencies"]["aislop"]
