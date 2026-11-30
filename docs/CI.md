# CI and Local Validation

Infrastructure documentation for how ControlGauge is validated: the GitHub
Actions workflow (`.github/workflows/ci.yml`), the local `scripts/validate`
gate, the cargo test baseline, and the Windows-validation honesty rules.
Policy (what agents must and must not do) lives in `CLAUDE.md` and
`docs/AGENT_INSTRUCTIONS.md`; this document describes the machinery those
rules point at.

Security posture of the workflow (enforced in `ci.yml`, restated here):
read-only token (`contents: read`), `pull_request` (never
`pull_request_target`) so PR code runs without repository secrets, checkouts
with `persist-credentials: false`, no deployment, and no test that talks to
an AI service or anything evidence-bearing (the service under test binds to
loopback only).

## 1. Triggers and concurrency

| Trigger | Runs when | Why |
|---|---|---|
| `pull_request` → `main` | a PR targeting main is opened or updated | validates the merge result |
| `push` → `main` | every push/merge to main | post-merge validation of the release line |
| `push` → `claude/**` | every push to a sprint/agent branch | the pre-merge validation channel: agent pushes could not open PRs (PD-020), so branch-push CI is how work gets validated before a merge |
| `workflow_dispatch` | manual run from the Actions UI | owner can trigger a run even when the agent PAT lacks the Actions-write scope |

Concurrency: one slot per logical branch AND event — group
`ci-<event>-<PR head ref or pushed branch name>`, with `cancel-in-progress`
on every branch except `main` (a merge to main is never cancelled; a fork
branch named `main` can only park its own run in that group, never cancel
ours).

**Duplicate runs are expected and accepted.** A branch with an open PR fires
both a push run and a PR run for the same head SHA, and the event-scoped
groups mean NEITHER cancels the other — both run to completion. Rationale:
(1) the repository is public, so hosted runners are unmetered — the cost is
zero; (2) the two runs are not redundant — the push run validates the branch
head before a PR exists, the PR run validates the merge result; (3) with
`require branches up to date` enforcement (see §8) the merge ref equals the
head SHA, so they validate identical content.

**Why the groups must be event-scoped (S6.1-09, PR #22 evidence):** the
original single shared group cancelled the push run when the PR opened, and
the cancelled run's `CI Gate` voted `failure` — fail-closed by design,
skipped/cancelled ≠ passed — as a second check-run on the SAME head SHA.
Branch protection counts that failed required check, so the PR read
`mergeable_state: blocked` despite its own green PR run, and only a rerun of
the cancelled push run unblocked the merge. A cancelled run must never be
able to poison the required check on a head SHA that another run is
validating; separate groups make that structurally impossible.

## 2. Jobs and check-runs

One workflow, **8 check-runs** per run (the `python` job is a matrix and its
display name expands once per leg):

| # | Check-run name (exact display name) | Runner | What it does |
|---|---|---|---|
| 1 | `Frontend (lint, typecheck, build, Vitest)` | ubuntu-latest | `npm ci`; eslint; `npm run build` (strict tsc + Vite production build); `npm run typecheck:test`; Vitest |
| 2 | `Browser smoke (Playwright, Chromium)` | ubuntu-latest | `npm ci`; Playwright Chromium with system deps; `npm run test:e2e`; uploads diagnostics on failure |
| 3 | `Service (Python 3.11, ubuntu-latest)` | ubuntu-latest | `uv lock --check`; frozen sync; ruff check; ruff format check; strict mypy; full pytest |
| 4 | `Service (Python 3.12, ubuntu-latest)` | ubuntu-latest | same as #3 on the recommended interpreter |
| 5 | `Service (Python 3.12, windows-latest)` | windows-latest | same steps as #3 **natively on Windows** — this leg is what proves the suite's Windows invariants (e.g. that no linux-only test collects on Windows) |
| 6 | `Rust supervisor (Windows: fmt, Clippy, tests)` | windows-latest | frontend build first (Tauri's build script embeds `app/dist`); `cargo fmt --check`; `cargo clippy -D warnings`; `cargo test` (unit + real-process supervisor tests against `service/.venv`) |
| 7 | `Packaged service (Windows, PyInstaller)` | windows-latest | freeze the service exactly as the installer does and run the supervised end-to-end suite plus the frozen parser-sandbox tests against the bundle (catches missing hidden imports and dev packages leaking into the bundle) |
| 8 | `CI Gate` | ubuntu-latest | aggregator — runs `if: always()` and fails unless every mandatory job (1–7) reported `success`; **skipped ≠ passed** |

The native Windows WebView2 smoke test (`npm run test:e2e:native`) is
deliberately **not** in CI: on hosted windows-latest runners WebView2
ignores the argument overrides the test uses to open its DevTools port, so
it cannot attach (see the S1-07 status note in `docs/SPRINT_1_BACKLOG.md`).
It runs locally before merging changes to supervision or the native shell.

**Known flake class:** the windows legs include real-process supervision
timing; CI deliberately has **no auto-retry** (retry masking is a validation
weakening). A flake is a red gate; re-run it from the Actions UI and record
it as a known flake if it recurs.

## 3. Why `CI Gate` is the sole required check

Required status checks match by **exact check-run display name**. Four of
the seven functional jobs have stable names — but the `python` matrix
expands to three (`Service (Python 3.11, ubuntu-latest)`, …), and any matrix
edit (a new Python version, a renamed OS) churns those names. Branch
protection has a dangerous failure mode here: a required check that no
longer exists is treated as *satisfied*, so name churn silently unblocks the
branch.

The `ci-gate` job collapses all of that to one display name — `CI Gate` —
that must stay **byte-stable forever**. It runs `if: always()` so it reports
even when an upstream job failed, was cancelled, or was skipped, and it
fails on anything that is not exactly `success` (a cancelled or skipped
mandatory job can never look green). It is purely additive: check-runs 1–7
are unchanged.

Two maintenance rules keep the gate honest (S6.1-08 security review):

- **New mandatory job ⇒ must join `ci-gate`'s `needs:`.** The gate can only
  aggregate jobs it waits for; a future job left out of `needs:` runs ungated
  while `CI Gate` still goes green.
- **Residual risk the config cannot fix:** required checks match by NAME on the
  head SHA, and push/PR runs execute the workflow file **as it exists on the
  branch** — so a PR that rewrites `ci.yml` (gate → `exit 0`) or adds a
  same-named `CI Gate` job can mint its own passing check, and the admin PAT
  that applies protection can also delete it. Against *accidental* bypass the
  gate is sound; against an adversarial holder of the owner PAT nothing in this
  topology holds. Compensating control: the human §7 merge actor diffs
  `git diff main...PR -- .github/ scripts/validate` before EVERY merge and
  refuses workflow/gate changes that were not part of a reviewed batch.

## 4. Local validation: `scripts/validate`

One command that runs CI's checks locally with honest labeling. Run it from
anywhere inside the repository.

```sh
scripts/validate           # fast mode — every PR open/update
scripts/validate --full    # comprehensive mode
scripts/validate --help
```

| | Fast mode | Full mode adds |
|---|---|---|
| service | `uv lock --check`; ruff check + format check; strict mypy; `mypy --platform win32` `[win32 SIMULATED]`; offline pytest; seam-driven cross-platform pytest selection `[win32 SIMULATED]` | env-gated integration tests, auto-detected (below) |
| app | eslint; `typecheck:test`; Vitest | `npm run build`; Playwright browser smoke |
| rust | — | `cargo fmt --check`; `cargo clippy -D warnings`; `cargo test` **with baseline compare** (§5) |

Exit codes: `0` all green (a cargo run whose failures match the documented
baseline counts as green); `1` validation failure (including a NEW cargo
failure or `uv lock` drift); `2` environment/precondition error (not a git
repo, missing tool, bad flag) — distinct so a caller can tell "my box" from
"the code".

Preflight (both modes): resolves the repo root; runs `uv sync` if
`service/.venv` is missing and `npm ci` if `app/node_modules` is missing; if
`app/dist/index.html` is missing it creates the gitignored placeholder with
a printed warning (Tauri's build script embeds `frontendDist`, so cargo
needs the directory to exist even for `cargo test`). Fail-fast is
deliberately **not** used: sections run sequentially, every section is
tracked, and a summary table prints at the end.

**Honesty rules (hard requirement).** Every section carries an
execution-reality banner: `[linux native]` for real runs, `[win32
SIMULATED]` for `mypy --platform win32` and the seam-driven cross-platform
pytest selection (the `platform_key` / `environ` seams from S6.1-03, which
exercise Windows-shaped logic from any host). The summary always states:

```
simulated win32 type-check / dispatch tests are NOT native Windows execution
Native Windows validation = CI windows-latest jobs only. Cite the CI run ID with any merge claim.
```

When running inside GitHub Actions (`CI=true`) it also prints the run URL.

**Env-gated integration (full mode, auto-detected — never forced):** if
`CONTROLGAUGE_TEST_LLAMA_SERVER` is set, the live exit-flow
(`tests/test_integration_sprint6_exit_flow.py`) and download
(`tests/test_download_integration.py`) modules run. The download E2E
additionally needs `CONTROLGAUGE_TEST_ALLOW_DOWNLOAD=1` (it performs a real
network fetch from a pinned Hugging Face revision — the script prints a note
if that variable is unset, and the module skips cleanly without it). The
full recipe is `docs/DEV_MODELS.md` §7 (variables) and §9.3 (download E2E).
If `CONTROLGAUGE_TEST_LLAMA_SERVER` is not set the script prints:
`env-gated integration tests: skipped (env not set — recipe: docs/DEV_MODELS.md §7)`.

## 5. Cargo test baseline (`scripts/cargo-test-baseline.txt`)

On Linux dev boxes `cargo test --all-targets --all-features` fails exactly
**8 supervisor tests** (112 passed / 8 failed): 7 are Windows-only
supervision tests that drive `taskkill`/`tasklist`, and 1
(`service_api_round_trip_against_real_python_child`) carries a stale
pre-bwrap expectation on this box. All 8 **pass on windows-latest CI**. The
set is documented in `docs/planning/BATCH_JOBS.md` (S6-07/S6-08 gate lines)
and SESSION_LOG 2026-11-10; the checked-in baseline file is the mechanical,
verified capture of it (2026-11-25 @ 4c94afd) — the names existed nowhere
machine-readable before this file.

`scripts/validate --full` runs cargo test and compares the `failures:` block
of the fresh run against the baseline:

- **exact match** → green (the section passes; cargo's non-zero exit code is
  expected and is not the verdict);
- **NEW failure** (a name not in the baseline) → the diff is printed and the
  run exits `1`;
- **documented failure now passing** → loud
  `baseline stale — update scripts/cargo-test-baseline.txt` warning, run
  still exits `0` for that section (fixing a documented failure is an
  improvement, never an error);
- cargo failing **without** a `failures:` block (compile error, toolchain
  break) is always a failure, never a baseline match.

One file serves both OSes: the 8 pass on Windows, so on Windows any failure
is automatically a new failure.

**Rules:**

- **Never "fix" the 8** to make a local gate green. They are a documented
  platform/expectation artifact, not product bugs to chase.
- **Update the baseline only when a fix genuinely lands**, with batch-entry
  evidence; a name may be removed only after the test also passes in the
  native Windows CI jobs.

**Test hooks** (documented for tests; not for normal flows):
`CONTROLGAUGE_CARGO_BASELINE` overrides the baseline file path, and sourcing
`scripts/validate` exposes `extract_cargo_failures <log>` and
`compare_cargo_baseline <log>` (the script runs `main` only when executed
directly), so the compare logic can be exercised against a captured log
without re-running cargo.

## 6. Windows-validation honesty

- **Wine, WSL, Docker, and mocks are never native Windows.** Neither is
  *simulation*: the `[win32 SIMULATED]` sections of `scripts/validate` (mypy
  `--platform win32`, seam-driven dispatch/env tests) exercise Windows-shaped
  logic from another host. They are valuable and they are **preliminary
  evidence only**.
- **Native Windows validation = the CI `windows-latest` jobs** (check-runs 5,
  6, 7 above) plus the owner's local `npm run test:e2e:native` for the
  native shell.
- If native Windows validation is unavailable, **the merge gate stays
  BLOCKED — report it, never fake it** (see the fallback ladder below).

## 7. Windows CI fallback ladder

Ordered; each step is used only when the one above it is unavailable, and
only with the stated authorization:

1. **GitHub-hosted `windows-latest`** — current and default; the repo is
   public, so hosted runners are unmetered. No action needed while healthy.
2. **Authorized self-hosted Windows runner** — only on explicit owner
   authorization. Requirements: ephemeral (single-job VM, wiped after), no
   secrets in its environment, never on a machine holding evidence or
   credentials. Caveat (GitHub's own guidance): self-hosted runners are
   unsafe for public-repo fork PRs — if ever adopted, restrict the runner to
   branch pushes or require approval for fork-PR runs.
3. **Isolated Windows VM on existing infra** — owner-licensed hardware with
   snapshot-revert between runs; setup only on an explicit owner go. No
   licenses, VMs, or runner registrations without authorization.
4. **Local simulation** — `scripts/validate`'s `[win32 SIMULATED]` sections
   and seam-driven tests: preliminary evidence only; **never satisfies the
   native gate**.

Standing rule for all four: if native Windows validation is unavailable, the
merge gate stays **BLOCKED** — report, never fake.

## 8. Required checks (prepared, pending owner application — AI-2)

Branch protection on `main` is prepared but **not yet applied** (it needs
the owner's Administration token grant — decision list in the Sprint 6.1
spec, item Q-1). When applied, the required-check configuration is:

- required status check context: exactly **`CI Gate`** (§3 — keep the
  display name byte-stable);
- *require branches up to date* (`strict`) — feasible because pushes to
  `claude/**` trigger CI: when main advances, updating the stale branch is a
  push that fires a fresh run (pre-protection branches re-push — an empty
  commit suffices — to generate checks);
- `enforce_admins` — the load-bearing anti-bypass control, since agents push
  with the owner's admin PAT.

Until it is applied, merges rely on the §7 owner-authorization protocol and
CI is advisory-by-infrastructure rather than enforced-by-GitHub; the check
to cite in any merge claim is still the `CI Gate` run ID.
