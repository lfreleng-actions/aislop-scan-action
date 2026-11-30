# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
"""Tests for the steps of action.yaml that provision aislop's engines.

Three steps do network work: ``Install aislop`` (``npm ci``),
``Prepare Ruff`` (a Ruff wheel from PyPI) and ``Provision engine
binaries`` (``aislop-tools``, which downloads golangci-lint from
GitHub release assets). Each test extracts the step's script from
action.yaml, so it runs the code the action runs, and executes it the
way the runner does, with stub ``npm``, ``pip`` and ``aislop-tools``
programs that fail a set number of times. The retry waits are set to
zero, so the tests do not sleep.
"""

import re
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import ruff_version

ROOT = Path(__file__).resolve().parent.parent
ACTION = ROOT / "action.yaml"

NO_WAIT = {"RETRY_BASE_DELAY": "0", "RETRY_JITTER_PCT": "0"}
RUFF_STEP = "Prepare Ruff"


def step_script(name: str) -> str:
    """Return the ``run`` script of the named step in action.yaml."""
    lines = ACTION.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if f"- name: '{name}'" in line)
    run = next(
        i for i in range(start, len(lines)) if re.match(r"^\s+run: \|", lines[i])
    )
    indent = len(lines[run]) - len(lines[run].lstrip())
    body: list[str] = []
    for line in lines[run + 1 :]:
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            break
        body.append(line)
    return textwrap.dedent("\n".join(body)) + "\n"


def write_executable(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def run_step(
    tmp_path: Path, name: str, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    script = tmp_path / "step.sh"
    script.write_text(step_script(name))
    stubs = tmp_path / "stubs"
    stubs.mkdir(exist_ok=True)
    full = {
        # System tools only: a ruff or golangci-lint elsewhere on the
        # PATH would count as a system installation.
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "GITHUB_OUTPUT": str(tmp_path / "github_output"),
        "RUNNER_TEMP": str(tmp_path),
        "ACTION_PATH": str(ROOT),
        "RUFF_BIN_DIR": "",
        **NO_WAIT,
        **env,
    }
    return subprocess.run(  # noqa: S603
        ["/bin/bash", "--noprofile", "--norc", "-e", "-o", "pipefail", str(script)],
        capture_output=True,
        text=True,
        env=full,
        cwd=tmp_path,
        check=False,
    )


def outputs(tmp_path: Path) -> dict[str, str]:
    path = tmp_path / "github_output"
    result: dict[str, str] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep:
                result[key] = value
    return result


def step_env_names(name: str) -> set[str]:
    """Return the variable names a step declares in its ``env`` block."""
    lines = ACTION.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if f"- name: '{name}'" in line)
    names: set[str] = set()
    in_env = False
    for line in lines[start + 1 :]:
        if re.match(r"^    - ", line):
            break
        if re.match(r"^      env:\s*$", line):
            in_env = True
        elif in_env:
            match = re.match(r"^        ([A-Z_]+):", line)
            if match is None:
                in_env = False
            else:
                names.add(match.group(1))
    return names


@pytest.mark.parametrize(
    "name", ["Install aislop", RUFF_STEP, "Provision engine binaries"]
)
def test_steps_that_source_the_helper_declare_the_action_path(name: str) -> None:
    # The harness above supplies ACTION_PATH, so it would hide a step
    # that forgot to declare it; the runner supplies only what env lists.
    assert "retry.sh" in step_script(name)
    assert "ACTION_PATH" in step_env_names(name)


# --- Install aislop ------------------------------------------------------

NPM_STUB = """\
#!/bin/sh
state="${STUB_STATE}/npm-runs"
runs=$(cat "${state}" 2>/dev/null || echo 0)
runs=$((runs + 1))
echo "${runs}" > "${state}"
if [ "${runs}" -le "${NPM_FAILURES}" ]; then
  echo "npm error code E504" >&2
  exit 1
fi
mkdir -p node_modules/.bin
cat > node_modules/.bin/aislop << 'EOF'
#!/bin/sh
if [ "$1" = 'ci' ]; then
  printf '%s\\n' "${AISLOP_HELP}"
  exit "${AISLOP_HELP_EXIT:-0}"
fi
echo 0.20.0
EOF
chmod +x node_modules/.bin/aislop
if [ "${NPM_ENGINE}" = 'true' ]; then
  engine=node_modules/aislop/tools/python/linux-x64
  mkdir -p "${engine}"
  printf '#!/bin/sh\\n' > "${engine}/aislop-python"
  chmod +x "${engine}/aislop-python"
fi
"""


HELP_WITH_SWITCH = "Options:\n  --changes\n  --ruff <mode>  project or packaged\n"
HELP_WITHOUT_SWITCH = "Options:\n  --changes\n  --base <ref>\n"


def run_install(
    tmp_path: Path,
    failures: int,
    engine: bool = False,
    help_text: str = HELP_WITHOUT_SWITCH,
    help_exit: int = 0,
) -> subprocess.CompletedProcess[str]:
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    write_executable(tmp_path / "stubs" / "npm", NPM_STUB)
    return run_step(
        tmp_path,
        "Install aislop",
        {
            "STUB_STATE": str(state),
            "NPM_FAILURES": str(failures),
            "NPM_ENGINE": "true" if engine else "false",
            "AISLOP_HELP": help_text,
            "AISLOP_HELP_EXIT": str(help_exit),
            "VERSION": "0.20.0",
            "LOCKED": "true",
        },
    )


def npm_runs(tmp_path: Path) -> int:
    return int((tmp_path / "state" / "npm-runs").read_text())


def test_install_runs_npm_once_when_the_registry_answers(tmp_path: Path) -> None:
    proc = run_install(tmp_path, failures=0)
    assert proc.returncode == 0, proc.stderr
    assert npm_runs(tmp_path) == 1
    assert outputs(tmp_path)["aislop"].endswith("node_modules/.bin/aislop")


def test_install_retries_a_registry_outage(tmp_path: Path) -> None:
    proc = run_install(tmp_path, failures=3)
    assert proc.returncode == 0, proc.stderr
    assert npm_runs(tmp_path) == 4
    assert outputs(tmp_path)["aislop"].endswith("node_modules/.bin/aislop")


def test_install_gives_up_after_four_retries(tmp_path: Path) -> None:
    proc = run_install(tmp_path, failures=99)
    assert proc.returncode != 0
    assert npm_runs(tmp_path) == 5


def test_install_retries_the_unlocked_install_too(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    write_executable(tmp_path / "stubs" / "npm", NPM_STUB)
    proc = run_step(
        tmp_path,
        "Install aislop",
        {
            "STUB_STATE": str(state),
            "NPM_FAILURES": "2",
            "NPM_ENGINE": "false",
            "VERSION": "0.20.0",
            "LOCKED": "false",
        },
    )
    assert proc.returncode == 0, proc.stderr
    assert npm_runs(tmp_path) == 3


@pytest.mark.xfail(strict=True, reason="ruff-switch output not yet reported")
def test_install_keeps_the_packaged_engine_when_aislop_has_the_switch(
    tmp_path: Path,
) -> None:
    # From 0.24.0 aislop selects the Ruff itself (--ruff project), so
    # the packaged engine stays in place.
    proc = run_install(tmp_path, failures=0, engine=True, help_text=HELP_WITH_SWITCH)
    assert proc.returncode == 0, proc.stderr
    result = outputs(tmp_path)
    workdir = Path(result["workdir"])
    assert (workdir / "node_modules" / "aislop" / "tools" / "python").is_dir()
    assert result["ruff-switch"] == "true"


@pytest.mark.xfail(strict=True, reason="ruff-switch output not yet reported")
@pytest.mark.parametrize(
    ("engine", "help_exit"),
    [(True, 0), (False, 0), (True, 1)],
    ids=["packaged", "absent", "unreadable-help"],
)
def test_install_removes_the_packaged_engine_without_the_switch(
    tmp_path: Path, engine: bool, help_exit: int
) -> None:
    # Before 0.24.0 aislop runs this engine for ruff whenever it is
    # executable and has no switch to choose another; releases before
    # 0.23.0 ship no such directory, so its absence is fine. Help text
    # that cannot be read counts as no switch.
    help_text = "" if help_exit else HELP_WITHOUT_SWITCH
    proc = run_install(
        tmp_path, failures=0, engine=engine, help_text=help_text, help_exit=help_exit
    )
    assert proc.returncode == 0, proc.stderr
    result = outputs(tmp_path)
    workdir = Path(result["workdir"])
    assert (workdir / "node_modules" / ".bin" / "aislop").exists()
    assert not (workdir / "node_modules" / "aislop" / "tools" / "python").exists()
    assert result["ruff-switch"] == "false"


# --- Provision engine binaries ------------------------------------------

TOOLS_STUB = """\
#!/bin/sh
state="${STUB_STATE}/tools-runs"
runs=$(cat "${state}" 2>/dev/null || echo 0)
runs=$((runs + 1))
echo "${runs}" > "${state}"
if [ "${runs}" -ge "${TOOLS_WORK_FROM}" ]; then
  bin="${WORKDIR}/node_modules/aislop/tools/bin"
  mkdir -p "${bin}"
  for tool in ${TOOLS_DELIVER}; do
    printf '#!/bin/sh\\n' > "${bin}/${tool}"
    chmod +x "${bin}/${tool}"
  done
fi
exit "${TOOLS_EXIT}"
"""


def run_engines(
    tmp_path: Path,
    work_from: int,
    require: str = "true",
    exit_code: int = 1,
    prepared: bool = True,
    deliver: str = "golangci-lint",
) -> subprocess.CompletedProcess[str]:
    """Run the engine step; aislop-tools delivers ``deliver`` from run
    ``work_from`` on, and the Ruff step's binary exists if ``prepared``."""
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    workdir = tmp_path / "work"
    write_executable(workdir / "node_modules" / ".bin" / "aislop-tools", TOOLS_STUB)
    ruff_bin = workdir / "ruff-bin"
    if prepared:
        write_executable(ruff_bin / "ruff", "#!/bin/sh\n")
    return run_step(
        tmp_path,
        "Provision engine binaries",
        {
            "STUB_STATE": str(state),
            "WORKDIR": str(workdir),
            "REQUIRE": require,
            "TOOLS_WORK_FROM": str(work_from),
            "TOOLS_EXIT": str(exit_code),
            "TOOLS_DELIVER": deliver,
            "RUFF_BIN_DIR": str(ruff_bin),
            "AISLOP_NO_TELEMETRY": "1",
        },
    )


def tools_runs(tmp_path: Path) -> int:
    return int((tmp_path / "state" / "tools-runs").read_text())


def test_engines_run_the_installer_once_when_it_succeeds(tmp_path: Path) -> None:
    proc = run_engines(tmp_path, work_from=1, exit_code=0)
    assert proc.returncode == 0, proc.stderr
    assert tools_runs(tmp_path) == 1
    assert outputs(tmp_path)["ready"] == "true"


def test_a_nonzero_exit_with_both_binaries_present_is_not_retried(
    tmp_path: Path,
) -> None:
    # aislop-tools exits non-zero when an optional .NET analyzer fails to
    # download even though golangci-lint installed: the outcome, not the
    # exit status, decides.
    proc = run_engines(tmp_path, work_from=1, exit_code=1)
    assert proc.returncode == 0, proc.stderr
    assert tools_runs(tmp_path) == 1
    assert outputs(tmp_path)["ready"] == "true"


def test_engines_retry_until_the_binaries_arrive(tmp_path: Path) -> None:
    proc = run_engines(tmp_path, work_from=4)
    assert proc.returncode == 0, proc.stderr
    assert tools_runs(tmp_path) == 4
    assert outputs(tmp_path)["ready"] == "true"


def test_engines_give_up_after_four_retries_and_fail_when_required(
    tmp_path: Path,
) -> None:
    proc = run_engines(tmp_path, work_from=99, require="true")
    assert proc.returncode == 1
    assert tools_runs(tmp_path) == 5
    assert "engine binaries missing" in proc.stdout
    assert outputs(tmp_path)["ready"] == "false"


def test_engines_give_up_after_four_retries_and_warn_when_optional(
    tmp_path: Path,
) -> None:
    proc = run_engines(tmp_path, work_from=99, require="false")
    assert proc.returncode == 0, proc.stderr
    assert tools_runs(tmp_path) == 5
    assert "::warning::" in proc.stdout
    assert outputs(tmp_path)["ready"] == "false"


def test_engines_report_only_the_languages_actually_missing(tmp_path: Path) -> None:
    # Only the prepared ruff is present: the note names golangci-lint
    # and Go, not Python.
    proc = run_engines(tmp_path, work_from=1, require="false", deliver="")
    assert proc.returncode == 0, proc.stderr
    assert "missing: golangci-lint. Go findings" in proc.stdout
    assert "Python" not in proc.stdout.split("missing:")[1]


def test_engines_are_ready_with_the_prepared_ruff_and_golangci_lint(
    tmp_path: Path,
) -> None:
    proc = run_engines(tmp_path, work_from=1, exit_code=0)
    assert proc.returncode == 0, proc.stderr
    assert "engine binary ready: ruff (Python, prepared)" in proc.stdout
    assert "engine binary ready: golangci-lint (Go, bundled)" in proc.stdout
    assert outputs(tmp_path)["ready"] == "true"


def test_engines_retry_aislop_tools_for_golangci_lint_alone(
    tmp_path: Path,
) -> None:
    # From 0.23.0 aislop-tools never delivers ruff, and a ruff it or the
    # runner supplies is not the prepared one. Waiting for it would
    # spend every retry; only golangci-lint decides, and the missing
    # prepared ruff is reported.
    write_executable(tmp_path / "stubs" / "ruff", "#!/bin/sh\n")
    proc = run_engines(
        tmp_path,
        work_from=1,
        require="false",
        exit_code=0,
        prepared=False,
        deliver="ruff golangci-lint",
    )
    assert proc.returncode == 0, proc.stderr
    assert tools_runs(tmp_path) == 1
    assert "missing: ruff. Python findings" in proc.stdout
    assert outputs(tmp_path)["ready"] == "false"


RUFF_INSTALLER_STUB = """\
#!/bin/bash
set -eu
if [ "$2" = '-m' ] && [ "$3" = 'venv' ]; then
    mkdir -p "$4/bin"
    cp "$0" "$4/bin/python"
    exit 0
fi
if [ "$2" != '-m' ] || [ "$3" != 'pip' ]; then
    exec "$REAL_PYTHON" "$@"
fi
printf '%s\\n' "$@" > "$INSTALL_DIR/pip-args"
if [ "$INSTALL_FAILS" = 'true' ]; then
    exit 1
fi
printf '#!/bin/sh\\necho "project $*"\\n' > "${0%/*}/ruff"
chmod +x "${0%/*}/ruff"
"""


LOCK_RUFF = 'name = "ruff"\nversion = "0.17.5"'
LOCK_OTHER = 'name = "other"\nversion = "1.2.3"'
# The action's default: its own ruff-pre-commit rev, whatever that is.
DEFAULT = "default"


def ruff_hooks(rev: str) -> str:
    return (
        "repos:\n"
        "  - repo: https://github.com/astral-sh/ruff-pre-commit\n"
        f"    rev: {rev}\n"
        "    hooks:\n"
        "      - id: ruff\n"
    )


def default_ruff() -> str:
    return ruff_version.precommit_pin(ROOT / ".pre-commit-config.yaml")


@pytest.mark.parametrize(
    ("requested", "lock", "groups", "hooks", "wanted"),
    [
        (
            "0.17.6",
            LOCK_RUFF,
            """dev = ['ruff==0.17.4; python_version >= "3.10"']""",
            ruff_hooks("v0.17.2"),
            "0.17.6",
        ),
        (
            "auto",
            LOCK_RUFF,
            """dev = ['ruff==0.17.4; python_version >= "3.10"']""",
            ruff_hooks("v0.17.2"),
            "0.17.5",
        ),
        (
            "auto",
            LOCK_OTHER,
            'dev = ["Ruff == 0.17.4"]',
            ruff_hooks("v0.17.2"),
            "0.17.4",
        ),
        pytest.param(
            "auto",
            LOCK_OTHER,
            """dev = ['ruff>=0.17.4; python_version >= "3.10"']""",
            ruff_hooks("v0.17.2"),
            "0.17.2",
            id="auto-pre-commit",
        ),
        pytest.param(
            "auto",
            LOCK_OTHER,
            """dev = ['ruff>=0.17.4; python_version >= "3.10"']""",
            "",
            DEFAULT,
            id="auto-default",
        ),
        pytest.param(
            "auto",
            LOCK_OTHER,
            """dev = ['ruff==0.17.6; python_version >= "3.10"']""",
            "",
            None,
            id="marker-pin-without-ruff-lock",
        ),
        pytest.param(
            "auto",
            "",
            """dev = ["ruff==0.17.4"]
lint = ['Ruff ( == 0.17.4 ) ; sys_platform == "linux"']
""",
            "",
            None,
            id="plain-and-marker-pins",
        ),
        pytest.param("", LOCK_RUFF, "", "", "0.17.5", id="empty-lock"),
        pytest.param("", LOCK_OTHER, "", "", DEFAULT, id="empty-default"),
        pytest.param(
            "",
            LOCK_OTHER,
            """dev = ['ruff==0.17.6; python_version >= "3.10"']""",
            ruff_hooks("v0.17.2"),
            "0.17.2",
            id="empty-skips-a-marker-pin",
        ),
        ("ruff @ https://example.invalid", "", "", "", None),
        (
            "auto",
            LOCK_RUFF + '\n[[package]]\nname = "ruff"\nversion = "0.17.6"',
            'dev = ["ruff==0.17.4"]',
            "",
            None,
        ),
        ("0.17.5", "", "", "", None),
    ],
)
def test_prepare_ruff(
    tmp_path: Path,
    requested: str,
    lock: str,
    groups: str,
    hooks: str,
    wanted: str | None,
) -> None:
    project = tmp_path / "nested project"
    project.mkdir()
    (project / "uv.lock").write_text(f"[[package]]\n{lock}\n")
    (project / "pyproject.toml").write_text(f"[dependency-groups]\n{groups}\n")
    (project / ".pre-commit-config.yaml").write_text(hooks)
    # Pins in the parent must not override inputs from working-directory.
    (tmp_path / "uv.lock").write_text(
        '[[package]]\nname = "ruff"\nversion = "0.17.3"\n'
    )
    (tmp_path / ".pre-commit-config.yaml").write_text(ruff_hooks("v0.17.3"))
    install = tmp_path / "install"
    install.mkdir()
    installer = tmp_path / "stubs" / "installer"
    write_executable(installer, RUFF_INSTALLER_STUB)
    proc = run_step(
        tmp_path,
        RUFF_STEP,
        {
            "RUFF_VERSION": requested,
            "SCAN_DIR": str(project),
            "INSTALL_DIR": str(install),
            "PYTHON": str(installer),
            "REAL_PYTHON": sys.executable,
            "INSTALL_FAILS": "true" if requested == "0.17.5" else "false",
        },
    )
    assert (proc.returncode == 0) == (wanted is not None), proc.stderr
    ruff_bin = outputs(tmp_path).get("bin", "")
    if wanted:
        if wanted == DEFAULT:
            wanted = default_ruff()
        assert Path(ruff_bin).is_relative_to(install)
        assert sorted(path.name for path in Path(ruff_bin).iterdir()) == ["ruff"]
        pip_args = (install / "pip-args").read_text().splitlines()
        assert pip_args[-1] == f"ruff=={wanted}"
        assert "--no-deps" in pip_args
        assert "--only-binary=:all:" in pip_args
    else:
        assert not ruff_bin
        if requested == "auto":
            assert "set ruff-version" in proc.stderr
            assert not (install / "pip-args").exists()


# aislop resolves ruff from the PATH before its bundled copy; the stub
# does the same and records which executable handled each engine.
AISLOP_SCAN_STUB = """\
#!/bin/sh
set -eu
ruff="$(command -v ruff || echo "$BUNDLED_RUFF")"
"$ruff" check >> "$RUFF_LOG"
"$ruff" format >> "$RUFF_LOG"
echo '{"cliVersion": "0.22.1", "score": 100, "diagnostics": []}'
"""


@pytest.mark.parametrize(
    ("requested", "wanted"),
    [
        ("0.17.5", "0.17.5"),
        ("auto", "0.17.4"),
        pytest.param("", "0.17.4", id="empty"),
    ],
)
def test_scan_uses_the_prepared_ruff(
    tmp_path: Path, requested: str, wanted: str
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (project / "uv.lock").write_text('[[package]]\nname = "ruff"\nversion = "0.17.4"\n')
    install = tmp_path / "install"
    install.mkdir()
    write_executable(tmp_path / "stubs" / "installer", RUFF_INSTALLER_STUB)
    prepared = run_step(
        tmp_path,
        RUFF_STEP,
        {
            "RUFF_VERSION": requested,
            "SCAN_DIR": str(project),
            "INSTALL_DIR": str(install),
            "PYTHON": str(tmp_path / "stubs" / "installer"),
            "REAL_PYTHON": sys.executable,
            "INSTALL_FAILS": "false",
        },
    )
    assert prepared.returncode == 0, prepared.stderr
    assert (install / "pip-args").read_text().splitlines()[-1] == f"ruff=={wanted}"
    ruff_bin = outputs(tmp_path)["bin"]

    # Both a system ruff on the PATH and a bundled one are present, so
    # the scan reaches the prepared copy only through the step's PATH.
    write_executable(tmp_path / "stubs" / "ruff", '#!/bin/sh\necho "system $*"\n')
    bundled = tmp_path / "bundled" / "ruff"
    write_executable(bundled, '#!/bin/sh\necho "bundled $*"\n')
    aislop = tmp_path / "aislop"
    write_executable(aislop, AISLOP_SCAN_STUB)
    log = tmp_path / "ruff.log"
    proc = run_step(
        tmp_path,
        "Run aislop scan (advisory)",
        {
            "AISLOP_BIN": str(aislop),
            "SCAN_MODE": "full",
            "BASE": "",
            "WORKDIR": str(project),
            "EXTRA_ARGS": "",
            "ENGINES_READY": "true",
            "PYTHON": sys.executable,
            "RUFF_BIN_DIR": ruff_bin,
            "BUNDLED_RUFF": str(bundled),
            "RUFF_LOG": str(log),
        },
    )
    assert proc.returncode == 0, proc.stderr
    assert log.read_text().splitlines() == ["project check", "project format"]


# Records the arguments the scan passes, one per line.
AISLOP_ARGS_STUB = """\
#!/bin/sh
printf '%s\\n' "$@" > "$ARGS_LOG"
echo '{"cliVersion": "0.24.0", "score": 100, "diagnostics": []}'
"""


@pytest.mark.parametrize(
    ("switch", "wanted"),
    [
        pytest.param(
            "true",
            ["ci", "--changes", "--base", "origin/main", "--ruff", "project"],
            marks=pytest.mark.xfail(strict=True, reason="--ruff not yet passed"),
            id="with-switch",
        ),
        pytest.param(
            "false", ["ci", "--changes", "--base", "origin/main"], id="without"
        ),
    ],
)
def test_scan_selects_project_ruff_with_the_switch(
    tmp_path: Path, switch: str, wanted: list[str]
) -> None:
    aislop = tmp_path / "aislop"
    write_executable(aislop, AISLOP_ARGS_STUB)
    log = tmp_path / "args.log"
    proc = run_step(
        tmp_path,
        "Run aislop scan (advisory)",
        {
            "AISLOP_BIN": str(aislop),
            "SCAN_MODE": "changes",
            "BASE": "origin/main",
            "WORKDIR": str(tmp_path),
            "EXTRA_ARGS": "",
            "ENGINES_READY": "true",
            "PYTHON": sys.executable,
            "RUFF_SWITCH": switch,
            "ARGS_LOG": str(log),
        },
    )
    assert proc.returncode == 0, proc.stderr
    assert log.read_text().splitlines() == wanted


@pytest.mark.xfail(strict=True, reason="--ruff not yet rejected")
@pytest.mark.parametrize("switch", ["true", "false"])
@pytest.mark.parametrize(
    ("extra_args", "named"),
    [("--ruff packaged", "--ruff"), ("--ruff=packaged", "--ruff=packaged")],
    ids=["separate", "joined"],
)
def test_scan_rejects_ruff_in_extra_args(
    tmp_path: Path, switch: str, extra_args: str, named: str
) -> None:
    # The action selects the Ruff engine itself, whether or not aislop
    # has the switch, so a caller cannot choose the packaged engine.
    aislop = tmp_path / "aislop"
    write_executable(aislop, AISLOP_ARGS_STUB)
    log = tmp_path / "args.log"
    proc = run_step(
        tmp_path,
        "Run aislop scan (advisory)",
        {
            "AISLOP_BIN": str(aislop),
            "SCAN_MODE": "changes",
            "BASE": "origin/main",
            "WORKDIR": str(tmp_path),
            "EXTRA_ARGS": extra_args,
            "ENGINES_READY": "true",
            "PYTHON": sys.executable,
            "RUFF_SWITCH": switch,
            "ARGS_LOG": str(log),
        },
    )
    assert proc.returncode != 0
    assert f"::error::extra-args must not select the Ruff engine ('{named}')" in (
        proc.stdout
    )
    assert not log.exists()
