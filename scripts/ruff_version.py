# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Resolve the Ruff version to install for a scan.

The sources, in order: an exact ``ruff-version`` request; ``ruff`` in
the scan root's ``uv.lock``; an exact ``ruff==X.Y.Z`` pin in its
``pyproject.toml`` dependency groups; the ``astral-sh/ruff-pre-commit``
entry of its ``.pre-commit-config.yaml``; and, as the default, the same
entry of the action's own ``.pre-commit-config.yaml``.

``auto`` stops on a conflicting or unreadable project source. An empty
request warns about it instead and goes on to the next source, so a
default scan never fails on a project's ambiguous pin. The default
source must always yield a version: when it does not, the action is
broken, and the script says so.
"""

import argparse
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import cast

VERSION = r"[0-9]+\.[0-9]+\.[0-9]+"
GROUP_PIN = re.compile(
    rf"ruff\s*(?:==\s*({VERSION})|\(\s*==\s*({VERSION})\s*\))",
    re.IGNORECASE,
)
PRE_COMMIT = ".pre-commit-config.yaml"
# The adjacent repo and rev lines as pre-commit autoupdate writes them.
# This is a line pattern, as pre-commit's own rev rewriting is, not a
# YAML reader: the version often sits in the "# frozen:" comment that
# --freeze writes after the commit SHA, which a YAML parser discards.
# ruff-pre-commit tags equal Ruff versions. Any other spelling of the
# entry is not read.
HOOK_PIN = re.compile(
    r"^ *- +repo: +https://github\.com/astral-sh/ruff-pre-commit(?:\.git)? *\r?\n"
    rf" +rev: +(?:v?({VERSION})|[0-9a-f]{{40}} +# *frozen: +v?({VERSION})) *\r?$",
    re.MULTILINE,
)


class ActionDefect(Exception):
    """The action's own default Ruff version cannot be read."""


def _string_keyed_dict(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    result: dict[str, object] = {}
    for key, item in cast(dict[object, object], value).items():
        if not isinstance(key, str):
            return None
        result[key] = item
    return result


def read_toml(path: Path) -> dict[str, object]:
    # Older Ruff releases classify tomllib as third-party by default.
    import tomllib

    try:
        with path.open("rb") as stream:
            data: object = tomllib.load(stream)
    except FileNotFoundError:
        return {}
    table = _string_keyed_dict(data)
    if table is None:
        raise ValueError("expected a TOML table")
    return table


def unique_version(versions: set[str]) -> str:
    if len(versions) > 1:
        # repr keeps a line break from starting a workflow command line.
        names = ", ".join(repr(version) for version in sorted(versions))
        raise ValueError(f"names more than one Ruff version ({names})")
    return next(iter(versions), "")


def lock_pin(root: Path) -> str:
    raw_packages = read_toml(root / "uv.lock").get("package", [])
    if not isinstance(raw_packages, list):
        raise ValueError("expected [[package]] entries")
    locked: set[str] = set()
    for raw_entry in cast(list[object], raw_packages):
        entry = _string_keyed_dict(raw_entry)
        if entry is None:
            raise ValueError("expected [[package]] entries")
        name = entry.get("name")
        version = entry.get("version")
        if name == "ruff" and isinstance(version, str):
            locked.add(version)
    version = unique_version(locked)
    if version and not re.fullmatch(VERSION, version):
        raise ValueError(f"Ruff version {version!r} is not an exact X.Y.Z")
    return version


def group_pin(root: Path) -> str:
    raw_groups = read_toml(root / "pyproject.toml").get("dependency-groups", {})
    groups = _string_keyed_dict(raw_groups)
    if groups is None:
        raise ValueError("expected dependency groups to be arrays")
    pinned: set[str] = set()
    for raw_requirements in groups.values():
        if not isinstance(raw_requirements, list):
            raise ValueError("expected dependency groups to be arrays")
        requirements = cast(list[object], raw_requirements)
        for requirement in requirements:
            if not isinstance(requirement, str):
                continue
            specifier, separator, _ = requirement.partition(";")
            if match := GROUP_PIN.fullmatch(specifier.strip()):
                if separator:
                    raise ValueError("an exact Ruff pin has an environment marker")
                pinned.add(match[1] or match[2])
    return unique_version(pinned)


def precommit_pin(path: Path) -> str:
    """Return the Ruff version the ruff-pre-commit entries of path pin."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    return unique_version({tag or frozen for tag, frozen in HOOK_PIN.findall(text)})


def project_sources() -> list[tuple[str, Callable[[Path], str]]]:
    return [
        ("uv.lock", lock_pin),
        ("pyproject.toml dependency groups", group_pin),
        (
            f"{PRE_COMMIT} ruff-pre-commit rev",
            lambda root: precommit_pin(root / PRE_COMMIT),
        ),
    ]


def resolve(requested: str, root: Path, default: Path) -> tuple[str, str]:
    """Return the Ruff version for the scan and the source that set it."""
    if requested not in ("", "auto"):
        if not re.fullmatch(VERSION, requested):
            raise ValueError(
                "use an exact Ruff version (X.Y.Z), set ruff-version to auto, "
                "or leave it empty"
            )
        return requested, "ruff-version input"
    for name, read in project_sources():
        try:
            version = read(root)
        except (OSError, ValueError, RecursionError) as error:
            if requested == "auto":
                raise ValueError(
                    f"{name}: {error}; set ruff-version to an exact version"
                ) from error
            print(
                f"::warning::Ignoring the Ruff pin in {name}: {error}. "
                "Set ruff-version to choose a version.",
                file=sys.stderr,
            )
            continue
        if version:
            return version, f"{name} in {root}"
    try:
        version = precommit_pin(default)
    except (OSError, ValueError, RecursionError) as error:
        raise ActionDefect(f"{default}: {error}") from error
    if not version:
        raise ActionDefect(f"{default} pins no ruff-pre-commit release")
    return version, "the action's default, its own ruff-pre-commit rev"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("requested")
    parser.add_argument("root", type=Path)
    parser.add_argument(
        "default", type=Path, help="the action's own .pre-commit-config.yaml"
    )
    args = parser.parse_args()
    try:
        version, source = resolve(args.requested, args.root, args.default)
    except ActionDefect as error:
        parser.exit(
            1,
            f"{parser.prog}: error: cannot read the default Ruff version, "
            f"a defect in the action: {error}\n",
        )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"Using Ruff {version} (from {source})", file=sys.stderr)
    print(version)


if __name__ == "__main__":
    main()
