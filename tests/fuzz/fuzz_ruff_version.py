# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Fuzz Ruff version resolution from caller-owned project files."""

import io
import re
import sys
import tempfile
from contextlib import redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import ruff_version  # noqa: E402

VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
DEFAULT_TEXT = (
    "repos:\n"
    "  - repo: https://github.com/astral-sh/ruff-pre-commit\n"
    "    rev: v0.17.6\n"
    "    hooks:\n"
    "      - id: ruff\n"
)
SEEDS = (
    b'[[package]]\nname = "ruff"\nversion = "0.17.6"\n\x00\x00',
    b"a=" + b"[" * 1100 + b"]" * 1100 + b"\x00\x00",
    b'[[package]]\nname = "ruff"\nversion = "0.17.6"\n'
    b'[[package]]\nname = "ruff"\nversion = "0.17.7"\n\x00\x00',
    b"\xff\x00[dependency-groups]\ndev = ['ruff==0.17.6']\x00",
    b"\x00\x00repos:\n  - repo: https://github.com/astral-sh/ruff-pre-commit\n"
    b"    rev: v0.17.6\n    hooks:\n      - id: ruff\n",
)


def assert_version(result: object) -> None:
    """Require the documented version/source result shape."""
    assert isinstance(result, tuple) and len(result) == 2
    version, source = result
    assert isinstance(version, str) and VERSION.fullmatch(version)
    assert isinstance(source, str) and source


def _strict_stderr() -> tuple[io.BytesIO, io.TextIOWrapper]:
    raw = io.BytesIO()
    return raw, io.TextIOWrapper(raw, encoding="utf-8", errors="strict")


def check(data: bytes, root: Path) -> None:
    """Write all project sources and exercise lenient and automatic modes."""
    fields = data.split(b"\x00", 2)
    contents = fields + [b""] * (3 - len(fields))
    project = root / "project"
    project.mkdir(exist_ok=True)
    names = ("uv.lock", "pyproject.toml", ".pre-commit-config.yaml")
    for name, content in zip(names, contents, strict=True):
        (project / name).write_bytes(content)
    default = root / "action-pre-commit.yaml"
    default.write_text(DEFAULT_TEXT, encoding="utf-8")
    before = {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }

    raw, stream = _strict_stderr()
    with redirect_stderr(stream):
        result = ruff_version.resolve("", project, default)
    stream.flush()
    warning_text = raw.getvalue().decode("utf-8", "strict")
    assert_version(result)
    assert {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    } == before
    if data == SEEDS[1]:
        assert result[1] == "the action's default, its own ruff-pre-commit rev"
        assert "::warning::Ignoring the Ruff pin in uv.lock:" in warning_text

    for name, content in zip(names, contents, strict=True):
        (project / name).write_bytes(content)
    raw, stream = _strict_stderr()
    with redirect_stderr(stream):
        try:
            automatic = ruff_version.resolve("auto", project, default)
        except ValueError:
            automatic = None
    stream.flush()
    raw.getvalue().decode("utf-8", "strict")
    if automatic is not None:
        assert_version(automatic)
    assert {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    } == before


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
