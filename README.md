<!--
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation
-->

# 🧹 AI Slop Scan Action

<!-- prettier-ignore-start -->
<!-- markdownlint-disable-next-line MD013 -->
[![Linux Foundation](https://img.shields.io/badge/Linux-Foundation-blue)](https://linuxfoundation.org/) [![Source Code](https://img.shields.io/badge/GitHub-100000?logo=github&logoColor=white&color=blue)](https://github.com/lfreleng-actions/aislop-scan-action) [![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
<!-- prettier-ignore-end -->

A composite GitHub Action that runs the
[aislop](https://github.com/scanaislop/aislop) AI-slop / code-quality
scanner against a repository. It installs a lock-file-verified aislop
CLI, scans the changed files or the full working tree, writes a scored
findings summary with inline annotations, and publishes SARIF to code
scanning on request.

The scan step never fails the job on findings: the `exit-code` output
carries the aislop quality-gate result so callers decide enforcement.
This keeps the action advisory by default and lets a caller (or a code
scanning ruleset) promote findings to merge-blocking later.

Deploy it across an estate from one place — an organisation required
workflow — or opt in per repository with a short caller workflow.

The action runs on Linux and macOS runners and needs Node.js 22.13.0
or newer and `jq` on the PATH. GitHub-hosted runners ship both;
self-hosted runners may need `actions/setup-node`. The action runs its
bundled Python scripts on a Python 3.12 that it provisions itself with
`actions/setup-python`, so the caller's PATH never chooses the
interpreter, and it leaves the caller's PATH and environment unchanged.

## Usage

### Run the action

Check out the repository (with full history for changes mode), then run
the action as a step:

<!-- markdownlint-disable MD013 MD046 -->

```yaml
jobs:
  aislop:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      security-events: write
    steps:
      # yamllint disable-line rule:line-length
      - uses: actions/checkout@<commit-sha>  # v7
        with:
          fetch-depth: 0
      # yamllint disable-line rule:line-length
      - uses: lfreleng-actions/aislop-scan-action@<commit-sha>  # vX.Y.Z
        with:
          scan-mode: 'changes'
          base: 'origin/${{ github.base_ref }}'
```

<!-- markdownlint-enable MD013 MD046 -->

Grant `security-events: write` and set `upload-sarif` to `'true'` to
publish results to code scanning. Drop both to keep the run advisory.
Pin the action to a commit SHA (the organisation standard) and record
the version in a trailing comment.

### Deploy across an organisation

Copy [`examples/required-workflow.yaml`](examples/required-workflow.yaml)
into your organisation's `.github` repository and reference it from an
organisation ruleset as a required workflow. GitHub then runs it across
every selected repository with no per-repository file. Pull requests
scan the changed files under `contents: read`; a separate job uploads
full-repository SARIF under `security-events: write` on default-branch
pushes.

### Opt in per repository

Copy [`examples/caller-workflow.yaml`](examples/caller-workflow.yaml)
into a repository's `.github/workflows/` directory. The single job scans
pull request changes and uploads full-repository SARIF on default-branch
pushes.

### Enforce the quality gate

The action always succeeds when the tool runs cleanly; findings land in
the summary, the annotations, and the outputs. To make findings block a
pull request, gate on the `exit-code` output in a follow-up step:

<!-- markdownlint-disable MD013 MD046 -->

```yaml
      - name: 'Enforce quality gate'
        if: steps.scan.outputs.exit-code != '0'
        run: |
          echo '::error::aislop quality gate failed'
          exit 1
```

<!-- markdownlint-enable MD013 MD046 -->

A scan can also succeed with reduced coverage, for example when the
dependency audit times out against the npm registry. The
`coverage-degraded` output flags that case so a gate can warn rather
than blame the pull request (see [Scan coverage](#scan-coverage)):

<!-- markdownlint-disable MD013 MD046 -->

```yaml
      - name: 'Flag reduced coverage'
        if: steps.scan.outputs.coverage-degraded == 'true'
        run: |
          echo '::warning::aislop ran with reduced coverage; see the Coverage section, resolve the cause, then re-run'
```

<!-- markdownlint-enable MD013 MD046 -->

## Use as a pre-commit hook

This repository also publishes aislop as a pre-commit / prek hook. Add
it to a repository's `.pre-commit-config.yaml`, pinned as for any other
hook:

<!-- markdownlint-disable MD013 MD046 -->

```yaml
  - repo: https://github.com/lfreleng-actions/aislop-scan-action
    rev: <commit or tag object SHA>  # frozen: vX.Y.Z
    hooks:
      - id: aislop
```

<!-- markdownlint-enable MD013 MD046 -->

The hook runs the aislop version this action pins in `package.json`:
moving `rev` to a new release of the action also moves aislop. It
runs `aislop ci --human` over the whole repository, judged by that
repository's `.aislop/config.yml`, and sets `AISLOP_NO_TELEMETRY=1`
whatever the caller's environment holds.

aislop lints Go with `golangci-lint`, and without it skips those checks
yet still passes. When neither the hook's environment nor the `PATH`
holds one, the hook downloads the version the pinned aislop bundles
through `aislop-tools`, once, as the action does. When that download
fails, the hook fails rather than pass a partial scan: allow access to
`github.com` and `release-assets.githubusercontent.com`, or install
`golangci-lint` on the `PATH`.

pre-commit.ci cannot run the hook, because the scan needs the network.
List `aislop` under `ci.skip`:

```yaml
ci:
  skip:
    - aislop
```

## How it works

1. The runner checks the action out at the ref a consumer pins. The
   action reads its pinned aislop version from its bundled
   `package.json` through `${{ github.action_path }}`, so that ref
   fixes the aislop version: the ref is the pin.
2. The action installs the pinned aislop CLI with `npm ci` against its
   bundled `package-lock.json`, so the integrity hashes committed in
   the lock file verify the npm download. The install lands in a
   temporary directory outside the audited workspace. The action
   retries a transient registry failure (see
   [Download resilience](#download-resilience)).
3. The action provisions the engine binaries aislop shells out to.
   It resolves a Ruff version (the project's own pin, else the
   action's default), installs that Ruff from PyPI, and has aislop
   run it with `--ruff project` in place of the partial Python engine
   aislop packages, then fetches `golangci-lint`
   for Go with the bundled `aislop-tools` installer. Without these
   binaries those engines report nothing, inflating the score. See
   [Engine binaries](#engine-binaries).
4. aislop scans the changed files (`scan-mode: changes`, compared
   against `base`) or the full working tree (`scan-mode: full`) once,
   producing a JSON report. The gate exit code becomes the `exit-code`
   output rather than failing the job. The bundled
   `scripts/aislop_sarif.py` converter derives the SARIF file from that
   report, so the two always describe the same scan; see
   [SARIF conversion](#sarif-conversion).
5. The action writes a scored findings summary to the job summary and
   emits inline annotations for the top findings. Diagnostics that
   record reduced coverage rather than a defect go to a separate
   Coverage section and a job-level warning, and the
   `coverage-degraded` output flags the run. See
   [Scan coverage](#scan-coverage).
6. When `upload-sarif` is `'true'`, the action publishes the SARIF to
   code scanning under the `aislop` category. The example workflows set
   this for default-branch pushes and keep pull request runs advisory.

## Engine binaries

aislop implements some engines itself and delegates others to external
binaries: Python formatting and linting run through `ruff`, and Go
linting through `golangci-lint`.

That failure is silent. A scan missing an engine binary does not
error; it reports zero findings for that language and returns a higher
score, which reads like a clean repository. The action provisions both
binaries before the scan and verifies the result.

### Ruff

From 0.23.0 the npm package ships its own Python engine under
`tools/python`, which reports itself as a Ruff build, and
`aislop-tools` no longer downloads Ruff. aislop runs that engine for
`ruff` whenever present, ahead of a project virtual environment and
the PATH. It implements a subset of Ruff's rules: with a common
selection such as `["E", "W", "F", "I", "B", "C4", "UP"]` it leaves
the rest unchecked and reports a repository-level
`ruff/unsupported-rules` diagnostic (a warning that lowers the score
in 0.23.x, an `info` notice with no score impact from 0.24.0). From
0.24.0, `aislop ci --ruff project` runs Ruff from a trusted `.venv` or
`venv` in the scan root, then from the PATH, and never falls back to
the packaged engine; the flag overrides a project's `lint.ruff`
setting. The install step checks whether the installed CLI's
`ci --help` mentions `--ruff`:

- **With the switch** (0.24.0 and later), the action leaves
  `tools/python` in place and passes `--ruff project` to the scan.
- **Without it** (an `aislop-version` below 0.24.0, or a CLI whose
  help the action cannot read), the action deletes `tools/python` from
  its own temporary install (a no-op before 0.23.0) and passes no
  `--ruff`, which those releases reject. aislop then resolves `ruff`
  as it did through 0.22.x: a trusted `.venv` or `venv` in the scan
  root, then the PATH, then `tools/bin`.

Either way the action selects the Ruff engine itself and scans with the
Ruff it prepared: `extra-args` rejects `--ruff` and `--ruff=*` with an
error naming the argument.

aislop runs Ruff with no rule or configuration flags, so a scan applies
the project's own Ruff configuration; the Ruff version alone can differ
from the one the project runs itself. So the action installs a real
Ruff for every scan, at the first version it finds in this order:

1. `ruff-version` set to an exact version (for example `'0.17.5'`).
2. `ruff` in the scan root's `uv.lock`.
3. An exact `ruff==X.Y.Z` pin in the `[dependency-groups]` table of
   the scan root's `pyproject.toml`.
4. The `rev` of the `https://github.com/astral-sh/ruff-pre-commit`
   entry in the scan root's `.pre-commit-config.yaml`: a tag such as
   `v0.17.6`, or the `# frozen: v0.17.6` label that pre-commit's
   `--freeze` option writes after a full commit SHA.
5. The action's default: the same entry of the action's own
   `.pre-commit-config.yaml`.

The action reads each project file from `working-directory`, never
from a parent directory. With `ruff-version` empty (the default), a
source that conflicts (two Ruff versions) or that the action cannot
read raises a warning naming it, and the action moves on to the next
source: a required check must not fail on a project's ambiguous pin.
With `ruff-version: 'auto'` such a source stops the action and asks
for an explicit version instead. A dependency group's exact Ruff pin
that carries an environment marker counts as unreadable, since the
action does not interpret markers.

The action does not parse `.pre-commit-config.yaml` as YAML. It reads
one layout, the one `pre-commit autoupdate` writes: a `- repo:` line
naming `ruff-pre-commit`, then its `rev:` line, each unquoted and with
nothing else on the line but the `# frozen:` label. An entry written
any other way, or a rev that names no release, supplies no pin, and
the action moves on to the next source without a warning. A project
that writes the entry another way sets `ruff-version`. Two entries
naming different versions conflict, like two versions in `uv.lock`.
The step log names the version and the source that supplied it.

The action installs the resolved wheel from PyPI in a temporary
environment and prepends its binary directory to `PATH` for the scan.
It does not install project dependencies or change `PATH` for later
steps. A trusted Ruff in the scan root's existing `.venv` or `venv`
still takes precedence in aislop. If the wheel install fails, the
action stops rather than scan with a different version. Set
`ruff-version` explicitly for checkouts whose Ruff pins you do not
trust.

### golangci-lint

Releases before 0.14.0 fetched `golangci-lint` from a package
`postinstall` hook; 0.14.0 moved that work into an explicit
`aislop-tools` entry point, so installing the CLI alone leaves it
absent. The action runs `aislop-tools` after `npm ci`.

Verification checks the binary on disk rather than the installer's
exit code. `aislop-tools` exits non-zero if any bundled tool fails,
including the optional .NET analyzers it fetches from `api.nuget.org`,
even when `golangci-lint` installed cleanly — so the exit code alone
cannot separate a partial failure from a total one.

A system installation counts. aislop resolves `golangci-lint` from the
PATH as well as from its bundled copy, so a runner that preinstalls it
keeps full coverage even when the download fails.

### Readiness

The report's per-engine `skipped` flag cannot stand in for this check
either: it also reads `true` when the scan scope holds no files of
that language, which is routine in `changes` mode.

When `aislop-version` selects a pre-0.14.0 release the installer is
absent, so the action skips it and checks the binary the postinstall
hook left behind.

When a required binary goes missing the action fails, naming the
languages that binary covers, and the `engines-ready` output reports
`false`. That output tracks the prepared `ruff` and `golangci-lint`;
the optional .NET analyzers can fail without changing it. Set
`require-engines` to `'false'` to downgrade a missing `golangci-lint`
to a warning and scan with reduced coverage. A failed Ruff install
fails the scan whatever `require-engines` says.

## Download resilience

A scheduled scan of an entire organisation installs aislop once per
repository, so a short outage of the npm registry or of GitHub's release
CDN can fail a share of the jobs at once. On 9 November an outage of the release
CDN failed 21 of 129 jobs of the sister zizmor scan. The action retries
downloads:

- **`npm ci`** (or `npm install` for an `aislop-version` override)
  retries a failed install. npm reuses the tarballs it already cached, so
  a retry fetches what failed.
- **`aislop-tools`** retries until `golangci-lint` is present. The
  installer gives up after three tries about a second
  apart, so the action wraps it. Rerunning is safe because it skips a
  tool already installed. The retry judges the outcome rather than the
  exit code, so a failing optional .NET analyzer download never triggers
  one.
- **Ruff wheel install** runs for every scan and retries a failed
  download from PyPI.

The schedule allows at most four retries, waiting about
10, 20, 40 and 80 seconds, each wait cut by up to a quarter at random so
that parallel jobs do not retry in step. The action stops retrying once
the next wait would take a step past 180 seconds. `scripts/retry.sh`
implements the schedule.

When retries fail, a failed aislop or Ruff install fails the step, and
a missing `golangci-lint` follows `require-engines`.

## Scan coverage

Some of what aislop does depends on services outside the runner. Its
dependency audit shells out to `npm audit`, which queries the npm
registry's advisory endpoint with the whole dependency tree; under
registry load that request can exceed aislop's audit timeout (25 s by
default). aislop records the gap as a diagnostic
(`security/dependency-audit-skipped`, severity `info`) so the report
stays honest about what it did not check.

That diagnostic is not a finding against the code, and treating it as
one turns a registry outage into a failed pull request check with a
message that blames the change. The action recognises three such
**coverage notices** by rule: `security/dependency-audit-skipped`,
`dotnet/projects-skipped` and `cppcheck/chunks-skipped`, each of
which aislop itself describes as "visibility loss, not evidence of a
defect". The list is explicit because aislop's `advisory` score-impact
tier, which these share, also holds ordinary style findings such as
`ai-slop/generic-naming`; keying off the tier would hide real
findings. The list lives in `scripts/aislop_coverage.py`, and
the action treats the notices as follows:

- The step summary lists them in a **Coverage** section, separate from
  the finding counts and tables, and the headline reads "No findings, but
  the scan ran with reduced coverage" rather than a clean pass. A
  missing engine binary appears in the same section.
- Each notice raises a job-level `::warning::` titled
  `aislop: scan coverage degraded`, even with `annotate` off,
  because it describes the run rather than a line of code.
- The `advisory-findings` output carries the notice count, and
  `coverage-degraded` reads `true` when that count is non-zero or
  when `engines-ready` is `false`.

A gate that means "the pull request adds no findings" should exclude
these from its count and surface `coverage-degraded` as a warning
instead; a clean result with reduced coverage is not conclusive.

What to do next depends on the cause, which the Coverage section
names. A dependency audit that timed out against the npm registry
clears by itself, so re-running is enough, and a repository that sees
it time out routinely can raise `security.auditTimeout`
(milliseconds) in its `.aislop/config.yml`. The others generally do
not resolve on their own: `dotnet/projects-skipped` wants the
projects restored or built, `cppcheck/chunks-skipped` wants the
underlying failure investigated, and a missing engine binary wants
the tool installed or egress opened (see
[Engine binaries](#engine-binaries)). Address the reported cause,
then re-run.

## Inputs

<!-- markdownlint-disable MD013 -->

| Name                 | Default   | Description                                                                                       |
| -------------------- | --------- | ------------------------------------------------------------------------------------------------- |
| `scan-mode`          | `changes` | Scan scope: `changes` audits files changed relative to `base`; `full` audits everything.          |
| `base`               | `""`      | Git ref changes compare against (for example `origin/main`). Empty compares to HEAD.              |
| `working-directory`  | `.`       | Path within the workspace to scan.                                                                |
| `aislop-version`     | `""`      | Override the bundled pin (for example `0.16.0`). Bypasses the bundled lock file.                  |
| `ruff-version`       | `""`      | Exact Ruff version, or `auto` (strict) or empty (lenient) to resolve the project's pin.           |
| `extra-args`         | `""`      | Raw arguments appended to the aislop call; the action rejects `--sarif`, `--format` and `--ruff`. |
| `annotate`           | `'true'`  | Emit inline annotations for the top findings: `'true'` or `'false'`.                              |
| `upload-sarif`       | `'false'` | Publish SARIF to code scanning from the action: `'true'` or `'false'`.                            |
| `require-engines`    | `'true'`  | Fail when `ruff` or `golangci-lint` go missing; `'false'` warns about `golangci-lint` and scans.  |
| `summary-repository` | `""`      | owner/repo label for step-summary links; takes effect when paired with a valid `summary-sha`.     |
| `summary-sha`        | `""`      | Commit SHA (7–40 hex digits) for step-summary links; pairs with `summary-repository`.             |

<!-- markdownlint-enable MD013 -->

## Outputs

<!-- markdownlint-disable MD013 -->

| Name                | Description                                                                                                              |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| `sarif-file`        | Absolute path to the generated SARIF file.                                                                               |
| `report-file`       | Absolute path to the generated JSON report.                                                                              |
| `score`             | aislop score (0–100); empty when the scope holds no supported files.                                                     |
| `exit-code`         | aislop quality-gate exit code: `0` passed, non-zero when the gate failed.                                                |
| `engines-ready`     | `true` when `ruff` and `golangci-lint` are both present; `false` when one is missing.                                    |
| `coverage-degraded` | `true` when the scan ran with reduced coverage (missing engine or coverage notice); see [Scan coverage](#scan-coverage). |
| `advisory-findings` | Number of coverage notices (audits or analyzers that could not run); `0` when coverage was complete.                     |

<!-- markdownlint-enable MD013 -->

## Permissions

Grant these to the calling job:

<!-- markdownlint-disable MD013 -->

| Permission               | Why                                                                      |
| ------------------------ | ------------------------------------------------------------------------ |
| `contents: read`         | Check out the repository under audit.                                    |
| `security-events: write` | Publish SARIF to code scanning when `upload-sarif` is `true`.            |
| `actions: read`          | Lets `upload-sarif` read run info on private repos (harmless on public). |

<!-- markdownlint-enable MD013 -->

The action uses the automatically provided `GITHUB_TOKEN` and needs no
extra secrets.

## Network access

Runners with a restrictive egress policy need to allow:

- `registry.npmjs.org:443` — the aislop package install.
- `pypi.org:443`, `files.pythonhosted.org:443` — the Ruff wheel
  install, which every scan runs. Blocking these makes the action
  fail.
- `github.com:443`, `release-assets.githubusercontent.com:443` — the
  `aislop-tools` installer downloads the `golangci-lint` engine binary
  from GitHub releases. Blocking these makes the action fail unless
  the runner already provides `golangci-lint` on the PATH, or
  `require-engines` is `'false'`.
- `github.com:443`, `raw.githubusercontent.com:443`,
  `release-assets.githubusercontent.com:443` — needed where the
  runner's tool cache lacks Python 3.12, so `actions/setup-python`
  downloads it. GitHub-hosted runners have it cached.
- `api.nuget.org:443` — optional. `aislop-tools` also fetches .NET
  analyzer assemblies from here. Blocking it makes `aislop-tools` exit
  non-zero, which the action tolerates: the C# engines lose coverage
  and the rest of the scan proceeds. Allow it to scan C# projects.

The action sets `AISLOP_NO_TELEMETRY=1` and `AISLOP_NO_HISTORY=1`, so
the CLI makes no telemetry calls at scan time.

## SARIF conversion

aislop writes one output format per run. Two runs, one for JSON and
one for SARIF, can disagree: a dependency audit that times out against
the registry in one run but not the other adds or drops a
`security/vulnerable-dependency` finding. The action runs aislop once,
for JSON (the richer format, carrying the score and coverage), and
converts that report to SARIF 2.1.0 with `scripts/aislop_sarif.py`.
The SARIF holds every diagnostic, coverage notices included, as
`aislop ci --sarif` would.

Because the action picks the output format itself, `extra-args`
rejects `--sarif` and `--format` with an error naming the input.

A report the converter cannot map (unreadable, `diagnostics` not a
list, a diagnostic without `rule`, `filePath` or `message`) fails the
scan step, and no partial SARIF file remains.

`tests/test_aislop_sarif.py` scans the fixture trees under
`tests/fixtures/` with the pinned aislop in both formats, passing
`--ruff project` as the action does, and requires the converted SARIF
to equal aislop's own. The testing workflow runs it
on every pull request, so an aislop bump that changes its SARIF fails
there rather than drifting. To run it locally, prepare the pinned
aislop as the testing workflow does: install it with `npm ci`, leaving
its packaged Python engine in place, run `aislop-tools`, and put the
Ruff version `scripts/ruff_version.py` resolves for this repository on
the PATH. Then point `AISLOP_BIN` at it:

```bash
AISLOP_BIN=/path/to/node_modules/.bin/aislop uv run --group dev pytest
```

`tests/test_aislop_ruff.py` runs the same aislop with `--ruff project`
and fails when it no longer invokes the `ruff` on the PATH, or reports
`ruff/unsupported-rules`, with the packaged engine in place: the switch
the action relies on.

Without `AISLOP_BIN` the tests look for the pinned version on the
`PATH` and skip the golden comparison when they do not find it.

## Version management

`package.json` pins the aislop version and `package-lock.json` locks it
with integrity hashes. Dependabot's `npm` ecosystem watches these files
and opens a pull request when a new aislop release ships. The
[pre-commit hook](#use-as-a-pre-commit-hook) follows the same
`package.json` pin.

The default Ruff follows the `astral-sh/ruff-pre-commit` rev in this
repository's own `.pre-commit-config.yaml`, so the pre-commit autoupdate that
bumps the hook also moves the default, and no second pin exists.

`package.json` can also carry npm `overrides`, each setting a floor on
a transitive dependency with a security fix, so that regenerating the
lock file cannot resolve below the patched release. Each floor stays
within the major version its parent accepts, except where no release
in that major carries the fix. The `tar` override is that exception:
aislop requires `tar@^7`, no 7.x release fixes its advisories, so the
override moves it to 8.x, and aislop's one use of it, `tar.x()` in its
tool installer, still works there. Drop an override once every parent
requires a patched version itself; drop the `tar` one once an aislop
release depends on `tar@^8`.

The update flow:

1. aislop publishes a new release.
2. Dependabot opens a pull request bumping `package.json` and
   `package-lock.json` (weekly, with a cooldown so fresh releases
   settle first).
3. A maintainer reviews and merges the bump.
4. A maintainer pushes a signed semver tag; the release-drafter and
   tag-push workflows draft and promote the GitHub release.
5. Consuming repositories bump their pinned ref (through their own
   Dependabot `github-actions` updates) to adopt the new aislop
   version.

## Security model

- **Lock file integrity.** Every run installs aislop with `npm ci`
  against the committed `package-lock.json`, so npm verifies the
  package tarball against its recorded integrity hash before anything
  executes. (aislop does not publish Sigstore build provenance; the
  lock file hash is the verification boundary.)
- **Pinned and reviewable.** The ref a consumer pins fixes the
  installed aislop version. Upgrades arrive as reviewable pull requests
  rather than tracking the latest release automatically.
- **SHA pinning.** Consumers pin this action, and the action pins
  everything it uses, to commit SHAs.
- **Least privilege.** The example workflows scan under
  `contents: read` and upload the SARIF from a job that holds
  `security-events: write`.
- **Workspace isolation.** The npm install and the scan outputs land
  in temporary directories outside the audited workspace, so the scan
  never reports on the action's own dependencies and never leaves
  untracked files in the caller's working tree. The output paths
  surface through the `sarif-file` and `report-file` outputs.

## Fuzzing

The test harnesses exercise SARIF conversion, summary rendering and
Ruff version resolution. Install Atheris separately, then run a harness
with libFuzzer options or input files:

```bash
python -m pip install atheris
python tests/fuzz/fuzz_aislop_sarif.py -runs=1000
```

The test suite replays each harness's seed corpus without Atheris.

## License

Apache-2.0. See [LICENSE](LICENSE).
