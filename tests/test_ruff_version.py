# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Tests for scripts/ruff_version.py, the Ruff version resolution.

Each test runs the script as action.yaml does, against a scan root
built in a temporary directory and a stand-in for the action's own
``.pre-commit-config.yaml`` that pins 9.9.9, so the default is
recognisable.
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "ruff_version.py"
DEFAULT = "9.9.9"
RUFF_REPO = "https://github.com/astral-sh/ruff-pre-commit"

pytestmark = pytest.mark.xfail(strict=True, reason="resolver lands next")


def hooks(*revs: str, repo: str = RUFF_REPO) -> str:
    text = "---\nrepos:\n"
    for rev in revs:
        text += f"  - repo: {repo}\n    rev: {rev}\n    hooks:\n      - id: ruff\n"
    return text


def resolve(
    tmp_path: Path, requested: str, default: str | None = None
) -> subprocess.CompletedProcess[str]:
    config = tmp_path / "action" / ".pre-commit-config.yaml"
    config.parent.mkdir(exist_ok=True)
    config.write_text(hooks(f"v{DEFAULT}") if default is None else default)
    return subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-I",
            str(SCRIPT),
            "--",
            requested,
            str(tmp_path / "project"),
            str(config),
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def project(tmp_path: Path, **files: str) -> Path:
    root = tmp_path / "project"
    root.mkdir(exist_ok=True)
    names = {
        "lock": "uv.lock",
        "groups": "pyproject.toml",
        "hooks": ".pre-commit-config.yaml",
    }
    for key, text in files.items():
        (root / names[key]).write_text(text)
    return root


def lock(*versions: str) -> str:
    return "".join(
        f'[[package]]\nname = "ruff"\nversion = "{version}"\n' for version in versions
    )


def groups(*requirements: str) -> str:
    listed = ", ".join(f"'{requirement}'" for requirement in requirements)
    return f"[dependency-groups]\ndev = [{listed}]\n"


SHA = "9026c9127e153371d7a78dfcb0c45ae2046a3d10"


@pytest.mark.parametrize(
    ("text", "wanted"),
    [
        pytest.param(hooks("v0.17.6"), "0.17.6", id="tag"),
        pytest.param(hooks("0.17.6"), "0.17.6", id="tag-without-v"),
        pytest.param(hooks(f"{SHA}  # frozen: v0.17.6"), "0.17.6", id="frozen"),
        pytest.param(hooks(f"{SHA} #frozen: 0.17.6"), "0.17.6", id="frozen-without-v"),
        pytest.param(hooks("v0.17.6", repo=f"{RUFF_REPO}.git"), "0.17.6", id="git"),
        pytest.param(
            hooks("v0.17.6").replace("\n", "\r\n"), "0.17.6", id="crlf-line-endings"
        ),
        pytest.param(hooks("v0.17.6", SHA), "0.17.6", id="one-entry-pins-nothing"),
    ],
)
def test_pre_commit_forms(tmp_path: Path, text: str, wanted: str) -> None:
    project(tmp_path, hooks=text)
    proc = resolve(tmp_path, "auto")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == f"{wanted}\n"


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(hooks(SHA), id="commit-without-label"),
        pytest.param(hooks("main"), id="branch"),
        pytest.param(hooks("main  # frozen: v0.17.6"), id="branch-with-frozen-label"),
        pytest.param(hooks("9026c91  # frozen: v0.17.6"), id="short-commit"),
        pytest.param(hooks("v0.17.6rc1"), id="pre-release-tag"),
        pytest.param(hooks("'v0.17.6'"), id="quoted-rev"),
        pytest.param(hooks("v0.17.6", repo=f'"{RUFF_REPO}"'), id="quoted-repo"),
        pytest.param(
            hooks("v0.17.6").replace("  - repo", "  # - repo"), id="commented-out"
        ),
        pytest.param(
            f"repos: [{{repo: {RUFF_REPO}, rev: v0.17.6, hooks: []}}]\n",
            id="flow-style",
        ),
        pytest.param(
            f"repos:\n  - rev: v0.17.6\n    repo: {RUFF_REPO}\n", id="rev-first"
        ),
        pytest.param(hooks("v0.17.6", repo=f"{RUFF_REPO}-fork"), id="another-repo"),
    ],
)
@pytest.mark.parametrize("requested", ["", "auto"])
def test_other_pre_commit_spellings_are_not_read(
    tmp_path: Path, requested: str, text: str
) -> None:
    project(tmp_path, hooks=text)
    proc = resolve(tmp_path, requested)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == f"{DEFAULT}\n"
    assert "::warning::" not in proc.stderr


@pytest.mark.parametrize(
    ("requested", "files", "wanted", "source"),
    [
        (
            "0.17.1",
            {
                "lock": lock("0.17.2"),
                "groups": groups("ruff==0.17.3"),
                "hooks": hooks("v0.17.4"),
            },
            "0.17.1",
            "ruff-version input",
        ),
        (
            "",
            {
                "lock": lock("0.17.2"),
                "groups": groups("ruff==0.17.3"),
                "hooks": hooks("v0.17.4"),
            },
            "0.17.2",
            "uv.lock",
        ),
        (
            "auto",
            {"groups": groups("ruff==0.17.3"), "hooks": hooks("v0.17.4")},
            "0.17.3",
            "pyproject.toml dependency groups",
        ),
        ("", {"hooks": hooks("v0.17.4")}, "0.17.4", ".pre-commit-config.yaml"),
        ("auto", {}, DEFAULT, "the action's default"),
        ("", {}, DEFAULT, "the action's default"),
    ],
)
def test_sources_take_precedence_in_order(
    tmp_path: Path, requested: str, files: dict[str, str], wanted: str, source: str
) -> None:
    project(tmp_path, **files)
    proc = resolve(tmp_path, requested)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == f"{wanted}\n"
    assert f"Using Ruff {wanted} (from {source}" in proc.stderr


# Each conflicting or unreadable source, with a later source that the
# lenient default goes on to.
BROKEN = [
    pytest.param(
        {"lock": lock("0.17.2", "0.17.3"), "hooks": hooks("v0.17.4")},
        "uv.lock",
        "0.17.4",
        id="uv.lock-conflict",
    ),
    pytest.param(
        {"lock": "[[package]\n", "hooks": hooks("v0.17.4")},
        "uv.lock",
        "0.17.4",
        id="uv.lock-unreadable",
    ),
    pytest.param(
        {
            "groups": groups("ruff==0.17.2", "Ruff (==0.17.3)"),
            "hooks": hooks("v0.17.4"),
        },
        "pyproject.toml dependency groups",
        "0.17.4",
        id="groups-conflict",
    ),
    pytest.param(
        {"hooks": hooks("v0.17.2", f"{SHA}  # frozen: v0.17.3")},
        ".pre-commit-config.yaml",
        DEFAULT,
        id="pre-commit-conflict",
    ),
]


def test_a_conflicting_version_cannot_inject_a_workflow_command(
    tmp_path: Path,
) -> None:
    project(
        tmp_path,
        lock=lock("0.17.2", "0.17.3\\n::add-mask::ruff\\n"),
        hooks=hooks("v0.17.4"),
    )
    proc = resolve(tmp_path, "")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "0.17.4\n"
    assert not [line for line in proc.stderr.splitlines() if line.startswith("::add")]
    assert "::add-mask::" in proc.stderr


@pytest.mark.parametrize(("files", "source", "_next"), BROKEN)
def test_auto_stops_on_a_broken_source(
    tmp_path: Path, files: dict[str, str], source: str, _next: str
) -> None:
    project(tmp_path, **files)
    proc = resolve(tmp_path, "auto")
    assert proc.returncode == 2
    assert proc.stdout == ""
    assert source in proc.stderr
    assert "set ruff-version to an exact version" in proc.stderr


@pytest.mark.parametrize(("files", "source", "_next"), BROKEN)
def test_the_default_warns_about_a_broken_source_and_goes_on(
    tmp_path: Path, files: dict[str, str], source: str, _next: str
) -> None:
    project(tmp_path, **files)
    proc = resolve(tmp_path, "")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == f"{_next}\n"
    (warning,) = [line for line in proc.stderr.splitlines() if "::warning::" in line]
    assert source in warning


def test_a_parent_configuration_is_ignored(tmp_path: Path) -> None:
    (tmp_path / "uv.lock").write_text(lock("0.17.2"))
    (tmp_path / "pyproject.toml").write_text(groups("ruff==0.17.3"))
    (tmp_path / ".pre-commit-config.yaml").write_text(hooks("v0.17.4"))
    project(tmp_path)
    proc = resolve(tmp_path, "auto")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == f"{DEFAULT}\n"


@pytest.mark.parametrize(
    "default",
    [hooks("main"), hooks("v1.0.0", "v1.0.1"), ""],
    ids=["no-release", "conflict", "empty"],
)
@pytest.mark.parametrize("requested", ["", "auto"])
def test_an_unusable_default_is_a_defect_in_the_action(
    tmp_path: Path, requested: str, default: str
) -> None:
    project(tmp_path)
    proc = resolve(tmp_path, requested, default=default)
    assert proc.returncode == 1
    assert proc.stdout == ""
    assert "a defect in the action" in proc.stderr


def test_the_repository_configuration_pins_an_exact_ruff(tmp_path: Path) -> None:
    # The action's default comes from this file: an edit that loses the
    # pin must fail here rather than in a caller's scan.
    project(tmp_path)
    proc = resolve(tmp_path, "", default=(ROOT / ".pre-commit-config.yaml").read_text())
    assert proc.returncode == 0, proc.stderr
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+\n", proc.stdout)
