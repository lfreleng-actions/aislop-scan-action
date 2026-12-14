# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Copilot <223556219+Copilot@users.noreply.github.com>
"""Read environment configuration for the aislop summary."""

import os
import re
from pathlib import Path
from typing import TypedDict


class Context(TypedDict):
    json_path: Path
    top_n: int
    scope: str
    annotate: bool
    engines_ready: bool
    summary_path: str | None
    server: str
    repo: str
    sha: str
    short_sha: str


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


def read_context() -> Context:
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
