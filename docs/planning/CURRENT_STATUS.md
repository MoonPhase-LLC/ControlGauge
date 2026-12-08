# ControlGauge — Current Status (session-resume checkpoint)

**This is the single authoritative execution status.** Read it first every session. Other
documents describe plans or decisions; none of them track progress. Navigation:
[MASTER_PLAN](MASTER_PLAN.md) · [BATCH_JOBS](BATCH_JOBS.md) · [EXECUTION_RULES](EXECUTION_RULES.md) ·
[DECISION_LOG](DECISION_LOG.md)

Last updated: 2026-12-08, session paused by the owner. Sprint 9 close-out PR #28 open (head `1e05918` + this docs commit), CI running; S9-08 owner-gated; Sprint 10 prepared but not started.

## Position

| Item | Value |
|---|---|
| Current sprint | Sprint 9 — Policy-to-Control Mapping, closing (`S9_SPEC.md` §8 report) on `claude/sprint-9-policy-to-control-mapping`; Sprint 10 (Analyst Review System) next, in a new Jerry session |
| Active batch | None running (session paused 2026-12-08). Last finished: S9-09 close-out. Jerry is idle; the Sprint 9 Jerry session `ses_da8b26f8fffe7XjNe8eF3nYQ5h` is closed for new work (Sprint 10 gets a new session) |
| Next action | **Resume here:** (1) check CI Gate on PR #28 — green → merge (merge commit pinned to the reviewed head SHA), then confirm post-merge `main` CI; red → read the job logs and fix forward on the branch. (2) Optional, informational: re-run the frozen 1.1.0 scored eval under prompt/embedding v3 (`EVAL_RUN_NAME=<name> .jerry-cg/bin/s8-scored-eval.sh`, CPU, ≈17 min, clean tree) and record it in `S9_SPEC.md` §8 D6 + `DEV_MODELS.md` §11 — one sample, never a gate. (3) Sprint 10 kickoff: branch `claude/sprint-10-analyst-review` from the merged `main`; commit the director's draft spec (`.jerry-cg/drafts/S10_SPEC.md`, outside the repo) as `docs/planning/S10_SPEC.md` + BATCH_JOBS entries S10-00..06; launch S10-01 (decision history panel; brief ready at `.jerry-cg/prompts/S10-01.md`) in a NEW Jerry session. Owner gates (none block Sprint 10): **C-5 / PD-033 policy semantics (G1)**, policy dataset verification (G2 → S9-08), real-policy judgment (G3), PD-029/031/032/033/034 ratification, OQ C-1 recommendation, USER_FLOWS §8 bulk actions + edit-vs-accept-only (Sprint 10 H1/H2), Q10, tier benchmarks, S5+S6 UI acceptance, **PAT rotation (high priority)** |
| Baseline | `origin/main` @ `8a7300f` (Sprint 9 checkpoint PR #27: S9-01/02 + PD-034 + `.gitattributes`; post-merge CI 48170786472 green). Prior: Sprint 8 `c818f42` (PR #26) |
| Branch CI | Required check = `CI Gate` (branch protection Config A on `main` since 2026-11-30: strict + enforce_admins, no reviews — merges via PR only). Concurrency groups are event-scoped (push ≠ PR — S6.1-09) so a cancelled run can never poison the required check. Green evidence: branch runs 46324885085 + 46334223731; PR run 46346932787 (all 8 jobs); demo polarities 46325712198 red / 46326459178 + 46326997341 green |
| Sprint 5 commits | Kickoff docs `b4451e8`; S5-01 `58a2fa1`, S5-02 `ceea877`, S5-03 `d62fff1`, S5-04 `d7c0ba8`, S5-05 `f163967`, S5-06 `5959a4c`, S5-07 `d97cd58`; review fix round `5934465`; merge `5925928`; CI fix-forwards `e1ff803`/`e55a1be` and `6945871`/`fd9d356` |
| Open PRs | #28 Sprint 9 close-out (`claude/sprint-9-policy-to-control-mapping` → `main`), opened 2026-12-08; not merged — awaiting CI Gate |

## Verified facts (2026-11-05 Sprint 4; 2026-11-16 Sprint 4.5; 2026-11-17 Sprint 5)

- PDF/DOCX/TXT/CSV evidence uploads in the real app and is parsed inside the parser sandbox
  (per-parse LPAC AppContainer + Job Object, D-027); duplicates are flagged, not re-parsed.
- Containment harness: a hostile probe in the sandbox is denied other evidence, the database,
  writes outside scratch, loopback/internet/DNS and child processes, and is stopped at the memory,
  CPU, wall-clock and output bounds. The frozen exe's `--parse-worker` also runs contained.
- Linux parser sandbox (D-028): hostile probes denied as on Windows; real worker parses all four
  formats contained; bwrap/AppArmor prerequisite documented.
- On platforms with no sandbox (macOS/other), parsing fails closed (`containment_unavailable`);
  on Linux, a missing `bwrap`/AppArmor profile fails closed the same way (D-028).
- Model runtime (Sprint 5): llama.cpp `llama-server` b12480 runs as a supervised subprocess per
  capability with a fresh per-launch credential (D-017 via `LLAMA_API_KEY` child env, never argv);
  `/health` is auth-exempt, all other endpoints 401 anonymous; split GGUFs load from shard 1;
  nomic embeddings are 768-dim, finite, deterministic. b12480's `json_schema` grammar enforces
  SHAPE, not numeric ranges — the deterministic validator owns ranges (DEV_MODELS.md §5.1).
  Baselines (development only): 7B generation ~46.5 tok/s warm CPU (7.9 GiB child RSS),
  embedding 3.9 ms (158 MiB RSS). `GET /models` is structural (no live child contact).
- Sprint 6 (2026-11-22/23, dev box): hardware detection answers with real machine facts
  (Linux: /proc/meminfo + nvidia-smi — this box's 3× RTX PRO 6000 enumerate with ≈95.6 GiB
  each; Windows DXGI path fixture-verified only); the curated catalog serves the four PD-026
  entries with immutable revision-pinned URLs + per-file SHA-256s; the real 84 MB nomic
  download verified against the manifest pin end to end (fail-closed checksum, resumable,
  approval-gated); recommendations are pure §5 math — detected hardware and all three
  profiles answer closed-vocabulary verdicts, with the no-ceiling property (full catalog
  recommended on enterprise-288gb) and honest consumer-cpu tiering (14B infeasible);
  the user-managed registry distinguishes origin/verification end to end (migration 0006),
  external loopback endpoints register probe-gated/attach/generate/detach (real-engine
  round trip proven in S6-05); the exit-validation flow composes it all offline
  (test_integration_sprint6_exit_flow.py, DEV_MODELS.md §9).

## Sprint progress

| Sprint | State |
|---|---|
| 0 Architecture/product docs | Complete (PRs #2, #3) |
| 1 Desktop foundation | Complete; S1-08 accepted by owner (PD-009) |
| 2 Assessment and database layer | Complete (PR #17) |
| 3 NIST 800-53 framework engine | Complete (PR #18, merged 2026-11-05, PD-017) |
| 4 Evidence ingestion + parser containment | Complete (PR #19, merged 2026-11-05, PD-018) |
| 4.5 Linux parser containment parity | Complete (merged to `main` 2026-11-17, PD-022) |
| 5 Local model runtime | Complete (merged to `main` 2026-11-17, PD-025; manual UI acceptance run still operator-gated) |
| 6 Hardware detection + model catalog/recommendations | Complete (merged to `main` 2026-11-23 @ `cd5d569`, §7, reviewer APPROVE; CI green 7/7 post-fix-forward-4; manual UI acceptance run still operator-gated) |
| 6.1 Cross-platform validation + dev-infra hardening | Complete (PRs #21/#22/#23 merged 2026-11-30 under protection Config A, PD-027; S6.1-09 `4dbd143`) |
| 7 Artifact classification | Complete (PR #24 merged 2026-12-01 @ `e620cfe`, §7 Config A; reviewer APPROVE; software side closed — gated eval recorded RED per the owner's PROVISIONAL ENGINEERING GATES, a valid outcome; tier validation queued; PD-029 ratification pending) |
| 8 Evidence-to-control mapping | Complete (PR #26 merged 2026-12-08 @ `c818f42`, Config A; CI Gate green on head `61d8ef3`). Baseline CORRECTED 2026-12-08 (PD-034, `eval-20261208T210053Z.json`): recall@8 0.593, mapping P 0.348 / R 0.148, all hard gates pass; OVERALL FAIL on model-quality targets — S8-11-10 numbers superseded |
| 9 Policy-to-control mapping | Engineering done on branch (S9-01..07; checkpoint PR #27 merged `8a7300f`); S9-08 scored policy eval owner-gated (G1/G2); exit criterion NOT claimed (no scored or real-policy evidence) — `S9_SPEC.md` §8 |
| 10–16 | Not started |

## Blockers and pending decisions

- Known shortcomings & deferred items (owner fix backlog): see the consolidated index below.
- Open: A-2 configurable path / model location, P-1, P-2, C-2.
- Resolved 2026-11-17 (PD-023): Sprint 5 dev models — Qwen2.5-7B-Instruct Q4_K_M (generation) +
  nomic-embed-text-v1.5 Q4_K_M (embedding), development/validation only; Sprint 6 curates
  production options independently. Mechanism default PD-024 (llama-server subprocess + HTTP).
- Resolved 2026-11-17 (PD-025): Sprint 5 merged to `main` under §7 after reviewer APPROVE
  (fix round `5934465` closed F1/F2+N1/N2; gates re-run green).
- Sprint 5 open item (reviewer ruling, not a merge blocker): manual UI acceptance run —
  import → start → health → stop of the real Qwen model from the built app — required before
  calling the sprint "shipped"; operator-gated.
- Resolved 2026-11-22 (PD-026): Sprint 6 gate — Qwen2.5 1.5B/7B/14B tiers + nomic catalog approved
  (a baseline, not a capability ceiling); official HF revision-pinned + SHA-256-verified downloads;
  universal local model support (curated catalog + separate user-managed registry, backend
  abstraction, external local endpoints); high-VRAM-first hardware targets (32 GB VRAM and 288 GB
  aggregate-VRAM multi-GPU systems primary, consumer secondary); hallucination minimization is the
  program's highest priority (evidence grounding/abstention/verification documented as Sprint 6
  integration points, built in later sprints).
- CI fix-forward on the Sprint 5 merge (2026-11-22, `e55a1be`): httpx frozen-bundle classification
  (PyInstaller job) + a Unix-biased Rust path-validation test fixed; the third red job (Service
  windows-latest) was a GitHub Actions runner disk-full infrastructure failure (check-run
  annotation, no failed step) — re-verdicted by the fix-branch CI push.
- CI fix-forward 2 (2026-11-23, `fd9d356`): the windows-latest pytest death was NOT pure infra —
  `test_import_rejects_oversized` materialized a 256 GiB "sparse" fixture via `truncate()`, free on
  Linux but disk-consuming on Windows/NTFS, killing the runner mid-suite with ENOSPC (no failed
  step, no log blob). Fixed by injecting the oversized size through the `_read_head_and_size` seam
  (all platforms) + a POSIX-only real-sparse companion test; nothing weakened, Windows gains
  oversized-refusal coverage. Lesson: size-bound test fixtures must never rely on truncate() holes
  cross-platform.
- Sprint 6 fold-ins from the Sprint 5 review (non-blocking): import route checks extension before
  existence (folded into S6-04); N5 `manager.status()` lock scope during live checks (folded into
  S6-05); D-028 follow-ups where they fit (Linux packaging script, CI Linux rust job, rust-toolchain
  linux target).
- Flaky test to watch: one `cargo test` run in seven had one failure (run took 28 s instead of
  14 s) that did not reproduce in six later runs, including under load; the failing test's name
  was not captured. The new round-trip parse wait was raised from 10 s to 30 s as a precaution.
- Housekeeping (owner-instructed 2026-11-16, PD-019): the five merged branches
  `claude/sprint-2-assessment-db`, `claude/sprint-3-framework-engine`, `claude/sprint-4-evidence-ingestion`,
  `Codex/sprint-0-final-corrections`, `chore/controlgauge-rebrand` were deleted from `origin` (merge
  status verified via `git branch --merged origin/main` first), using an owner-provided PAT after the
  stored fine-grained PAT (Xirro9) returned 403 for this repo. `origin/claude/record-sprint-4-merge` is
  kept (unmerged docs). `claude/sprint-0-review-fixes` (one unmerged commit, old `AGENTS.md`) exists
  only on the owner's Windows machine.
- Follow-up candidates: OSCAL part properties (S3-05); re-parse, DOCX headers/footers, OCR (S4-06).

## Known shortcomings & deferred items (owner fix backlog, 2026-12-01)

Consolidated close-out record, owner-requested 2026-12-01: **recorded only — nothing here is
assigned or in flight; the owner fixes these personally later.** Each item names its canonical
home; this section is an index, not a replacement. None of it blocks Sprint 8. (Sprint-6
DATABASE §11 deferrals — endpoint UNIQUE index + `catalog_model_id` CHECK — are NOT listed:
migration `0007` folded both, DATABASE §11/§12.)

### Model quality (Sprint 7 eval — RED by design of the gates)

1. **Classification eval = OVERALL FAIL** on the owner's PROVISIONAL ENGINEERING GATES (run 2
   `eval-20261201T204229Z.json`, schema v2 = THE recorded result): accuracy 60/75 = 0.8000
   (< 0.95), incorrect-confident 36 (= 0 gate), unknown-detection 24/45 = 0.5333 (= 100% gate),
   consistency 21/24 = 0.8750 (= 100% gate); fabricated-citations 0 and traceability 1.0 PASS.
   Stable failure patterns (identical in runs 1–2, 5/5 each): meter-diagnostics CSV → log,
   warehouse CSV → technical_export, Meeting-Minutes → log, config-fragments → log,
   hex-dump → technical_export; vendor-proposal + figure-captions inconsistent; `spreadsheet`
   never predicted in 240 generations; over-abstention 0/75 (never abstains on a known genre).
   Owner directive: record without premature size attribution; next step = validate on the
   32 GB / 288 GB tiers with identical criteria; NO 7B-specific optimization.
   Canonical: DEV_MODELS §10, BATCH_JOBS S7-09.
2. **PD-029 ratification pending** — the accuracy-gate denominator (expected-known attempts;
   the all-attempts reading 0.4917 kept as ungated context) was a coordinator adjudication
   (`6880d58`); the 0.95 threshold is unchanged. Owner ruling finalizes it.
   Canonical: DECISION_LOG PD-029.
3. **Attempt rows record `model_id` in `model_display_name`** — the manager's display-name
   replacement is route-layer only; pipeline identity reads the provider (S7-08 live finding;
   review deferral N4). Owner/architect question: what the audit table should show.
   Canonical: BATCH_JOBS S7-09 review-deferral block.

### Sprint 7 code/spec deferrals (reviewer non-blocking, deliberately not fixed)

4. **N3 — duplicate endpoint registration race loser answers 500** (IntegrityError) where 409
   would be kinder; the DB UNIQUE backstop (migration 0007) works, only the loser's status code
   is unpolished. Canonical: BATCH_JOBS S7 review-fix deferral block.
5. **N5 — V4 grounding lacks Unicode NFC/NFD normalization** — casefold + whitespace-collapse
   only; the spec pins exactly that normalization, so widening is an owner call.
   Canonical: BATCH_JOBS S7 review-fix deferral block; S7_SPEC §3.6.
6. **S7_SPEC §7 open questions (8) await owner rulings**: (1) filename-hint weight in the
   prompt, (2) no model-reported confidence, (3) no auto-classify-on-parse, (4) no service-side
   batch job, (5) classification-model override (Sprint 8+ flag), (6) numeric acceptance
   thresholds (provisionally pinned by the 2026-12-01 owner gates; PD-029 ratification
   completes this one), (7) analyst correction on never-parsed artifacts, (8) UI display names
   for taxonomy values. Canonical: S7_SPEC §7.

### Dataset notes (ground truth frozen v1.0.0 — never model-adjusted)

7. **Independent blind-audit divergences** (2026-12-01, content-only): an independent auditor
   chose differently from ground truth on borderline labels (e.g. Quarterly-Financials CSV →
   procedure, meter-diagnostics export → technical_export) — context for any FUTURE dataset
   revision only; the owner-verified v1.0.0 manifest stands. Canonical: BATCH_JOBS S7-09.

### Cross-sprint hardening candidates

8. **Windows timing flakes (first-occurrence class, rerun-verified green, no retry-masking):**
   S6.1 main merge-commit run — `test_upload_end_to_end_through_the_real_worker`
   (wait_idle(30) timeout, run 46350687359); Sprint 7 PR run —
   `test_assessment_persists_across_a_real_service_restart` ("no frame received within 15.0 s",
   run 46749198789, job 143007293966). Both are real-child handshake timeouts; hardening (not
   retry-masking) is an owner call. Canonical: BATCH_JOBS (S6.1 incident note; the S7 flake's
   BATCH_JOBS entry rides the Sprint 8 kickoff per convention).
9. **Sprint 6 hardware-detection limits:** the Windows DXGI path and the uneven-VRAM-bank
   straggler scenario are fixture-verified only (never exercised on real Windows hardware).
   Canonical: BATCH_JOBS S6.
10. **cargo test 114p/8f documented failing set** — the 8 Rust failures are a standing
    documented baseline (`scripts/cargo-test-baseline.txt`; agents never "fix" them for CI
    greening); repairing them is an owner call. Canonical: scripts/cargo-test-baseline.txt,
    docs/CI.md.
11. **S6.1 security-gate non-blockings (owner-optional):** (a) `claude*.yml`'s 2 checkouts lack
    `persist-credentials: false` (pre-existing; ci.yml's 5 checkouts have it); (b) a branch can
    mint its own green `CI Gate` (name-matching + branch-version workflow execution — inherent
    GitHub limit; compensating control = the human §7 merge actor diffs
    `git diff main...PR -- .github/ scripts/` on EVERY merge, docs/CI.md §3); (c)
    protection-tampering detection is an unimplemented owner option. Canonical: S6.1-08
    security gate report, docs/CI.md §3.

### Standing operator items

12. **S5+S6 manual UI acceptance** — import → download → start → health → stop from the BUILT
    app, still operator-gated; required before calling those sprints fully shipped.
    Canonical: CURRENT_STATUS Blockers (Sprint 5 open item).
13. **PAT rotation due** — the fine-grained token's live value was pasted in chat 2026-11-25;
    rotate at sprint end. Canonical: CURRENT_STATUS Position (standing security item).
14. **OPEN_QUESTIONS.md** — P-1, P-2, C-2, A-2 remain open (product/compliance/UX/architecture
    judgment). Canonical: OPEN_QUESTIONS.md.

## Last verified test results (local, Windows 11, 2026-11-05)

- `service`: `uv lock --check`, `ruff check`, `ruff format --check`, `mypy` (75 files, also
  `--platform linux`) clean; `pytest` → 575 passed, 6 skipped; frozen exe supervised suite +
  frozen worker → 17 passed.

## Last verified on Linux (2026-11-16, compatibility audit + Sprint 4.5)

- `service` (Sprint 4.5, bwrap 0.9.0): `uv run pytest -q` → **578 passed, 7 skipped** in 44 s —
  the D-022 containment harness now runs contained on Linux (bubblewrap, D-028: probes denied,
  real worker parses all four formats, bounds enforced). Remaining skips: 5 Windows-only
  containment tests, the `GetDriveTypeW` probe, and the fail-closed test (skips because a sandbox
  *is* available here). `ruff check`, `ruff format --check`, `mypy` (77 files) clean. Windows
  invariant unchanged: **575 passed, 6 skipped**. (Pre-Sprint-4.5 audit baseline: 561 passed,
  20 skipped.)
- `app/src-tauri`: `cargo check --all-targets` on Linux → **Finished**, zero errors; one benign
  dead-code warning (`JobObjectCreateFailed`/`JobObjectAssignFailed` never constructed off Windows).
  The supervisor already has non-Windows dev/production resolution paths (`bin/python`,
  `controlgauge-service` without `.exe`).
- `app/src-tauri`: `cargo fmt --check`, `cargo clippy -D warnings` clean; `cargo test` → 112 passed.
- `app`: `npm run lint`, `typecheck:test`, `build` exit 0; Vitest → 61 passed; Playwright
  browser → 2 passed; native Windows smoke (`test:e2e:native`) → 5 passed.
- CI on PR #19 (run 42120874860): all checks pass; Windows service job 576 passed, 5 skipped (containment harness ran, not skipped); frozen worker in the sandbox 4 passed; supervised frozen suite 13 passed.
- Graphify: `graphify update .` (AST only, local) → 2,518 nodes, 6,130 edges.

## Last verified on Linux (2026-11-23, Sprint 6 batches)

- `service`: ruff + `ruff format --check` clean; mypy strict clean (136 files) on linux AND
  `--platform win32`; `pytest -q` → **936 passed, 36 skipped** offline (the Windows-invariant
  pytest suite grows only on main-push CI; the 3 new skips are the env-gated S6-08 module).
- Env-gated live (dev gates set): `test_integration_sprint6_exit_flow.py` **3/3 PASSED**
  (1.81 s; evidence in DEV_MODELS §9) and `test_download_integration.py` **1/1 PASSED**
  (16.92 s, real 84 MB nomic download from the pinned HF revision).
- Rust/TS untouched by S6-08 — S6-07 baselines stand: cargo **112p/8f** (documented failing
  set), vitest **85/85**, Playwright **4/4**, `npm run build` exit 0.

## Last verified on Linux (2026-12-02, Sprint 8 S8-10)

- `service` (S8-10 `2fa0d99`): ruff + `ruff format --check` clean; mypy strict clean (191
  files) on linux AND `--platform win32`; `pytest -q` → **1585 passed, 46 skipped** offline
  (1570 + 15 passed = 9 runner + 6 FIX-A tests; +4 skipped = 3 integration + 1 gated runner,
  each with its honest reason; 1 warning = pre-existing starlette/anyio
  DeprecationWarning). No Rust/TS changes — cargo 122p/8f, vitest 116/116 stand.
- LIVE (dev box, §7 env): `test_mapping_integration.py` + `test_mapping_evaluation.py` →
  **12 passed / 1 skipped / 0 failed in 239.92s** (one module-scoped model start). §5.4
  nullable-union grammar probe ACCEPTED ×4 (602 prompt / 94–120 output tokens,
  b12480-7f106b545) — schema-v2 contingency NOT built. Realistic artifact end-to-end:
  `partially_succeeded`, 7 candidates, V3 citations in the supplied set, zero decision
  rows. §11 adversarial: 2 candidates, injection produced nothing it demanded, T-10 clean.
- FIX-A (live-found S8-05 integration bug, folded): embedding child's physical batch
  `--ubatch-size` (default 512) refused inputs >512 tokens while the coordinator passed
  `max_input_chars=None` at BOTH `ensure_vectors` sites — launch now pins ubatch = declared
  context, §4.2 cap (`EMBEDDING_CHARS_PER_TOKEN=4`) wired at both call sites,
  `EMBEDDING_PREPROCESSING_VERSION` "2" (D-023 rebuild; digest goldens recomputed).
- Owner/architect finding recorded NOT fixed: top-8 mapping prompt over real Rev5 text =
  29,156–44,136 chars vs the 8192 curated-context budget of 28,672 — a curated default
  deployment cannot complete a top_n=8 run; options = 16384 curated pin or smaller prompt
  appetite; live fixture uses TEST-OWNED `context_tokens=16384`.
- Coordinator spot-verified before folding: ONE commit (9 files +2438/−10), §7 diff empty;
  ubatch pin (`args.py:89`), version "2" (`embedindex.py:93`), both call-site caps
  (`coordinator.py:570/803`), `_EVAL_FLAG` + refusal reason + honesty sentence grep-verified;
  10 runner + 3 integration tests counted; validate fast exit 0 re-run at `2fa0d99`.

## Last verified on Linux (2026-12-02, Sprint 8 S8-09)

- `service` (S8-09 `74888f2`): ruff + `ruff format --check` clean; mypy strict clean (189
  files) on linux AND `--platform win32`; `pytest -q` → **1570 passed, 42 skipped** offline
  (1503 + 67 dataset/loader tests; skips unchanged; 1 warning = pre-existing
  starlette/anyio DeprecationWarning). No Rust/TS changes — cargo 122p/8f, vitest 116/116
  stand.
- `evaluation/mapping/` coordinator spot-verified before folding: pure ASCII (grep clean);
  manifest json-parsed (verified:false / verified_at:null / verified_by:null, versions 1 /
  1.0.0, 11 artifacts, 40 expected_mappings + 5 expected_absent); sample mapping entry =
  the §10.2 shape with pair-space encoding (`AC-2` + `AC-2(7)` as separate fields); the
  dataset's only dev-model-substring hit is the guard test's own FORBIDDEN_SUBSTRINGS
  needle tuple (S7 pattern); all artifact files inside the 30–120 line band.
- `scripts/validate` fast exit 0 re-run by the coordinator at `74888f2` before push.
- S8-08 branch CI run 47012299445 green.

## Last verified on Linux (2026-12-02, Sprint 8 S8-08)

- `app` (S8-08 `b6a1b74`): npm lint + typecheck:test clean; vitest **116/116** (92 + 24
  mapping tests, grep-counted, no it.each); Playwright stays 4/4. NEW
  `app/src/components/mapping/` (6 files, +2272 incl. tests) wired below EvidencePanel
  (+3 lines in AssessmentDetailScreen; EvidencePanel untouched).
- `service` + `app/src-tauri` untouched — pytest 1503p/42sk, mypy 187f, cargo 122p/8f
  baselines stand by construction.
- Coordinator spot-verified before folding: standing captions + D-021 copy verbatim in
  `mappingText.ts`; T-21 inert-text test asserts no script element; 24 tests counted.
- `scripts/validate` fast exit 0 re-run by the coordinator at `b6a1b74` before push.
- S8-07 branch CI run 47004594917 green.

## Last verified on Linux (2026-12-02, Sprint 8 S8-07)

- `service` (S8-07 `7b46077`): ruff + `ruff format --check` clean; mypy strict clean (187
  files) on linux AND `--platform win32`; `pytest -q` → **1503 passed, 42 skipped** offline
  (1473 + 30 S8-07 route tests; skips unchanged; 1 warning = pre-existing
  starlette/anyio DeprecationWarning).
- `app` + `app/src-tauri` (S8-07 shape sync): cargo fmt + clippy `-D warnings` clean, cargo
  test **122p/8f** (117 + 5 command tests; the 8 failures == `scripts/cargo-test-baseline.txt`
  names EXACTLY); vitest **92/92** (no UI tests — UI is S8-08); npm lint + typecheck:test
  clean. POST decisions = 200 route+Rust verified; no serde flatten (it disables
  `deny_unknown_fields`).
- Coordinator spot-verified before folding: exact-key sets per §8 (candidate 17 / decision 7 /
  coverage 10); one developer-draft misattribution corrected in BATCH_JOBS (no "S7
  control-char rationale rule" exists — control-char regexes are Sprint 2/6 input rules).
- `scripts/validate` fast exit 0 re-run by the coordinator at `7b46077` before push.
- S8-06 branch CI run 46996356691 green.

## Last verified on Linux (2026-12-02, Sprint 8 S8-06)

- `service` (S8-06 `00d57ca`): ruff + `ruff format --check` clean; mypy strict clean (184
  files) on linux AND `--platform win32`; `pytest -q` → **1473 passed, 42 skipped** offline
  (1447 + 26 S8-06 route tests; skips unchanged; 1 warning = pre-existing
  starlette/anyio DeprecationWarning).
- `app` + `app/src-tauri` (S8-06 shape sync): cargo fmt + clippy `-D warnings` clean, cargo
  test **117p/8f** (114 + 3 argument-validation/schema tests; the 8 failures ==
  `scripts/cargo-test-baseline.txt` names EXACTLY); vitest **92/92** (no UI tests — UI is
  S8-08); npm lint + typecheck:test clean. Rust create pins **202 Accepted** matching the
  route (the 201→202 round-trip bug caught and fixed mid-flight).
- Coordinator spot-verified the code before folding: route create = 202 +
  `AnalysisRunStartedOut`; Rust `create_artifact_analysis_run` pins `ACCEPTED`; `_RUN_KEYS`
  = the §8 28-key list exactly; `run_not_found` code present.
- `scripts/validate` fast exit 0 re-run by the coordinator at `00d57ca` before push
  (1473p/42sk).

## Last verified on Linux (2026-12-02, Sprint 8 S8-05)

- `service` (S8-05 `4ecfb27`): ruff + `ruff format --check` clean; mypy strict clean (182
  files) on linux AND `--platform win32`; `pytest -q` → **1447 passed, 42 skipped** offline
  (1320 + 127 S8-05 tests: coordinator 47, service 30, rules 27, prompt 15, migration-0010 8;
  skips unchanged). Migration `0010_analysis_run_identity_claim` = pure trigger-amendment
  fix-forward (DATABASE §13 note); startup sweep hooks in main.py + supervised.py.
- Coordinator spot-verified `schema.py` (verbatim §5.3 incl. confidence as
  documentation-to-sampler) and `rules.py` (V1 ≤16/≤supplied, V8 ≤2000) against the spec —
  the developer's draft entry text understated both; corrected in BATCH_JOBS S8-05.
- `app` + `app/src-tauri` untouched by S8-05 — vitest 92/92, Playwright 4/4, cargo 114p/8f
  (documented set) baselines stand.
- `scripts/validate` fast exit 0 re-run by the coordinator at `4ecfb27` before push
  (1447p/42sk).

## Last verified on Linux (2026-12-02, Sprint 8 S8-04)

- `service` (S8-04 `7a87522`): ruff + `ruff format --check` clean; mypy strict clean (170
  files) on linux AND `--platform win32`; `pytest -q` → **1320 passed, 42 skipped** offline
  (1190 + 130 S8-04 tests: lexical 39, framework_text 19, retrieval 32, embedindex 40;
  skips unchanged). New `analysis/` package — no runtime deps added (pure
  `struct`/`math`/`hashlib`/`json`), NO numpy; PyInstaller lists untouched.
- `app` + `app/src-tauri` untouched by S8-04 — vitest 92/92, Playwright 4/4, cargo 114p/8f
  (documented set) baselines stand.
- `scripts/validate` fast exit 0 re-run by the coordinator at `7a87522` before push.

## Last verified on Linux (2026-12-01, Sprint 7 S7-09 close-out)

- `service` (eval-runner commits `3bd8334` + `6880d58`): ruff + `ruff format --check`
  clean; mypy strict clean (157 files) on linux AND `--platform win32`; offline pytest
  count recorded at close by `scripts/validate` (see BATCH_JOBS S7-09 gates line).
- Live 5×24 gated eval: run 2 = THE recorded result (`eval-20261201T204229Z.json`,
  schema v2, 4 m 27 s, 8p/1sk) — **OVERALL FAIL** per the owner's PROVISIONAL
  ENGINEERING GATES, recorded never asserted; run 1 (`eval-…201833Z.json`, schema v1)
  kept as pre-adjudication evidence. Full tables + failure patterns + reproducibility
  pins: DEV_MODELS §10. **Synthetic-only evaluation — not demonstrated real-world
  accuracy.**
- `app` + `app/src-tauri` untouched by S7-09 — vitest 92/92, Playwright 4/4, cargo
  114p/8f (documented set) baselines stand.

## Last verified on Linux (2026-11-30, Sprint 7 run C)

- `service`: ruff + `ruff format --check` clean; mypy strict clean (157 files) on linux AND
  `--platform win32`; `pytest -q` → **1111 passed, 41 skipped** offline (Fix-0 +6, S7-07 +36,
  S7-08 +4 always-on runner tests; +5 clean env-gated skips: 4 integration + 1 eval runner).
- Env-gated live (dev gates set): `test_classification_integration.py` **4/4 PASSED**
  (12.19 s; evidence in DEV_MODELS §10 — grounded policy classification, unknown-forcing
  fragments, the §1.5 override rule live, evidence_json pair shape); the evaluation runner
  with env + flag = 4 passed + the live run refusing at exactly `dataset_not_verified`
  (S7-09 owner gate — the refusal IS the protocol). A throwaway draft-signal run (uncommitted,
  temp-verified copy) smoked the runner live: 48/48 succeeded, agreement 22/24 — DRAFT-ONLY,
  never a result (BATCH_JOBS S7-08).
- `app` untouched by run C — vitest **92/92** (S7-06 close), Playwright **4/4**, eslint +
  `typecheck:test` clean. Rust untouched — cargo **114p/8f** (documented set, never "fix").
- `scripts/validate` fast exit 0 at every batch close.

## Last verified on Linux (2026-11-30, Sprint 7 run B)

- `service`: ruff + `ruff format --check` clean; mypy strict clean (153 files) on linux AND
  `--platform win32`; `pytest -q` → **1065 passed, 36 skipped** offline (S7-04 +44,
  S7-05 +14; skips unchanged).
- `app/src-tauri`: `cargo fmt --check`, `cargo clippy -D warnings` clean;
  `cargo test --all-targets --all-features` → **114 passed, 8 failed** (+2 classification
  arg-validation tests; the 8 = `scripts/cargo-test-baseline.txt` byte-identical, never "fix").
- `app`: eslint + `typecheck:test` clean; vitest **85/85**; Playwright **4/4** untouched
  (S7-06 owns UI growth).
- `scripts/validate` fast exit 0 at both batch closes.

## Update log (newest first; keep to one line each)

- 2026-12-08 — Session paused by the owner. PR #28 (Sprint 9 close-out) opened; informational v3 re-measure stopped before completion (no results; re-run optional). Sprint 10 prepared (draft spec + S10-01 brief in `.jerry-cg/`), not started. Temp test dirs cleaned.
- 2026-12-08 — Sprint 9 engineering closed on branch: S9-05 `60bcf4b` (53.8 % of policy sections spanned ≥3 headings → S9-06), S9-06 `ce91727` heading-aware TXT sectioning (→ 0 %), S9-04 `7591857` OSCAL param rendering (0 raw/0 unresolved; prompt+embedding v3), S9-07 review-UI classification badge/filter; validate fast EXIT 0 (pytest 1728p/49sk, Vitest 120). S9-08 owner-gated; OQ C-1 recommendation recorded; report S9_SPEC §8.
- 2026-12-08 — S9-01 (Jerry) reviewed + committed `a6704d4` with S9-01b fix of a PRE-EXISTING S8-10 harness defect (cross-artifact pooling in §10.4 metrics). Frozen Sprint-8 config re-run at `a6704d4`: retrieval recall 0.741→0.593 (deterministic — the delta is the fix), prohibited mappings 2→0, mapping P .348 / R .148 (new sample); S8-11-10 superseded (PD-034).
- 2026-12-08 — Sprint 8 merged (PR #26, `c818f42`; validate --full EXIT 0 at `61d8ef3`). Sprint 9 kickoff: `S9_SPEC.md` (F1: pipeline ignores classification; F2: no policy in the mapping dataset; F3: eval never exercised production sectioning; F4: raw OSCAL param markers in prompts; F5: harness cannot scope absences), batches S9-00..09, OQ C-5, PD-032/033.
- 2026-12-08 — Sprint 8 close-out resumed: interrupted S8-11-09 freeze re-verified + committed `b326930`; gate-rung coverage restored `1e2a389` (CI 48137915760 green); scored eval attempt 1 failed pre-model on a runner defect → fixed `185a855` → replacement run = THE baseline (recall@8 .741, mapping P .320/R .204, contradiction recall .167, integrity hard gates 0, prohibited mappings 2 → PD-031 model-quality, not blocking); director review APPROVE on `77d39be..HEAD`; Sprint 9 backlog prepared. Jerry (opencode + local GLM) tooling prerequisite installed outside the repo (skills library + tools).
- 2026-12-02 — S8-10 env-gated runner + live integration landed `2fa0d99` (§10.4 runner w/ injectable gate ladder refusing `dataset_not_verified` until the S8-11 owner flip, metric helpers pure+offline-tested, PRINTS never asserts; live integration 12p/1sk/0f 239.92s — §5.4 probe ACCEPTED ×4 → contingency NOT built, realistic end-to-end structural+provenance, §11 adversarial + T-10 clean; FIX-A production fix folded: ubatch pin + cap wiring + version "2"; 8192-context-pin finding recorded for owner/architect; pytest 1585p/46sk, mypy 191f); BATCH_JOBS entry + DEV_MODELS §11 placeholder folded; pushed with this docs pass. S8-09 branch CI run 47024369999 green.
- 2026-12-02 — S8-09 evaluation dataset draft landed `74888f2` (`evaluation/mapping/` 13 files: 8 synthetic Braxfield artifacts + 3 §11 adversarial + manifest verified:false + README; ground truth 40/5 in PIPELINE PAIR SPACE — enhancement = (control, enhancement) pairs per prompt rule 5 + V4, 37 identifiers probed vs real 5.2.0; scenarios 1–10 covered; strict loader `mapping_fixtures.py` + 67 tests → pytest 1570p/42sk, mypy 189f; coordinator caught the flat-identifier ground-truth encoding in review, dev corrected before commit); BATCH_JOBS entry folded; pushed with this docs pass. S8-08 branch CI run 47012299445 green.
- 2026-12-02 — S8-08 mapping review UI landed `b6a1b74` (MappingsPanel self-contained below EvidencePanel: run affordances + polling + supersede dialog w/ D-021 copy, candidate list/detail w/ Q2 sort + inert T-21 rendering + older-analysis flag, decision flow w/ 409 recovery, CoveragePanel D-019 coexistence; vitest 92→116, backend baselines untouched; coordinator verified 3 standing copies verbatim); BATCH_JOBS entry folded; pushed with this docs pass. S8-07 branch CI run 47004594917 green.
- 2026-12-02 — S8-07 candidate/decision/coverage routes landed `7b46077` (queries.py pure read layer + 5 routes w/ D-019 six-signal coverage + E4 revision conflict; Rust 5 commands all pin OK, no serde flatten; TS unions/types/wrappers — one-commit shape sync; +30 tests → pytest 1503p/42sk, mypy 187f, cargo 122p/8f, vitest 92/92; coordinator corrected 1 draft misattribution); BATCH_JOBS entry folded; pushed with this docs pass. S8-06 branch CI run 46996356691 green.
- 2026-12-02 — S8-06 run-lifecycle routes + shape sync landed `00d57ca` (5 §8 routes w/ 202 poll handle + exact-key Out asserts, Rust 5 commands + closed structs w/ create pinned 202, TS unions/types/wrappers — one-commit three-layer sync; +26 route tests → pytest 1473p/42sk, mypy 184f, cargo 117p/8f, vitest 92/92; PD-028 Rust-fixture trip + real 201→202 Rust bug caught mid-flight); BATCH_JOBS entry folded (coordinator code-verified 4 claims); pushed with this docs pass. S8-05 branch CI run 46983720536 green.
- 2026-12-02 — S8-05 evaluation + coordinator landed `4ecfb27` (prompt/schema V1, rules V1–V8 w/ V6 isfinite gate, two-vocabulary errors, executor lifecycle + restart sweep + §4.8 claim-time identity, decision/supersession write paths; migration 0010 identity-claim fix-forward; +127 tests → pytest 1447p/42sk, mypy 182f clean, validate exit 0 re-run by coordinator; DATABASE §13 amendment note); BATCH_JOBS entry folded (coordinator corrected 3 stale claims in the developer's draft entry); pushed with this docs pass. S8-04 branch CI run 46951235344 green.
- 2026-12-02 — S8-04 retrieval domain core landed `7a87522` (analysis/ package: framework-text DFS assembly, pinned lexical scorer, RetrievalConfig §4.9 Q1 pins sweep-ready, D-023 digest-keyed fail-closed embedding index; +130 tests → pytest 1320p/42sk, mypy 170f clean, validate exit 0 re-run by coordinator); BATCH_JOBS entry folded; pushed with this docs pass.
- 2026-12-02 — Owner rulings recorded in S8_SPEC §15 (+§4.9/§10.2/§10.4 addenda): Q1 retrieval pins PROVISIONAL (configurable-evaluation foundation required; revisit S8-11); Q3 eval composition APPROVED (10-scenario coverage + expanded metric list); Q2/Q4–Q13 async w/ escalation criteria. S8-02/S8-03 BATCH_JOBS entries landed.
- 2026-12-01 — Sprint 8 kickoff: architect spec landed as `docs/planning/S8_SPEC.md` (11 batches S8-01..S8-11, migrations 0008+0009 pure-add, async coordinator executor, 13 owner open questions — Q1 retrieval defaults + Q3 eval-sample composition = AI-1 gates); S8-01 docs contracts landed (DATABASE §13 placeholder, AI_PIPELINE §11 executor note, BATCH_JOBS Sprint 8 header + deferred S7 flake record); S7 close-out docs pass merged as PR #25 @ `31532c0`; `origin/claude/sprint-7-artifact-classification` deleted (verified merged first, PD-019 pattern).
- 2026-12-01 — Sprint 7 SHIPPED: PR #24 merged @ `e620cfe` (owner GO; PR-run windows flake `test_assessment_persists_across_a_real_service_restart` 15 s handshake timeout = first occurrence, rerun green, recorded, no code change); merge-commit run 46752997062 all green; protection intact post-merge. Close-out docs pass: consolidated known-shortcomings index (owner fix backlog, 14 items) + post-merge position refresh.
- 2026-12-01 — Sprint 7 S7-09 close-out landed: owner label verdict `643b299` (dataset verified v1.0.0; #10 → unknown) → runner upgrade `3bd8334` (owner PROVISIONAL ENGINEERING GATES: 5 runs/artifact, 6 gates recorded-never-asserted, versioned JSON report, runner-reimplemented V4 check) → accuracy re-adjudication `6880d58` (expected-known-attempts denominator; PD-029 ratification pending) → live 5×24 eval recorded RED (run 2 = THE result: accuracy 0.80 FAIL, incorrect-confident 36, unknown-detection 0.533, consistency 0.875; fabricated 0 + traceability 1.0 PASS; OVERALL FAIL — valid outcome, PR proceeds on software success) → dataset-guard fix `8c8715c` → docs pass `2529077` (DEV_MODELS §10, BATCH_JOBS S7-09, PD-029) → reviewer gate APPROVE (0 blocking; N1–N3 doc slips fixed); push + PR next.
- 2026-11-30 — Sprint 7 developer run C landed: Fix-0 `9674b5e` (coordinator adjudication — unknown-context providers use the default 8192-token budget; external-endpoint classification no longer dead-ends) + S7-06 UI `f34891f` (badges/correction form/history/batch loop; vitest 92/92) + S7-07 dataset `f09647b` (24 synthetic artifacts 6/4/4/4/6 + strict loader; ASCII discipline caught 10 em-dash files, 2 files padded to the 30-line floor) + S7-08 `5400f9b` (live integration 4/4 in 12.19 s incl. the override rule; runner refuses `dataset_not_verified` until the owner flips the manifest; draft-signal 48/48, agreement 22/24 — draft-only); pytest 1111p/41sk, mypy 157f clean; S7-09 owner label-verification gate next.
- 2026-11-30 — Sprint 7 developer run B landed: S7-04 pipeline service `3bcc5e5` (guards/retry/wall-cap/analyst override; `classified_at` NOT added — schema frozen at 0007, per-attempt `created_at` is the timestamp of record) + S7-05 routes + Rust/TS shape sync `fa95b6e` (§3.8 fixed contract; Artifact struct + ArtifactOut + TS gained the 2 classification fields in the same commit); pytest 1065p/36sk, cargo 114p/8f (baseline byte-identical), vitest 85/85; known interaction recorded: external endpoints report `context_tokens=0` → classification always records `context_too_small` (owner/architect question for S7-08).
- 2026-11-30 — Sprint 7 kickoff on `claude/sprint-7-artifact-classification`: AI-2 resolved PD-028 (classification = LLM via llama.cpp, 7 binding requirements: accuracy-first for 32/288 GB VRAM targets, model-agnostic, evidence-based, explicit unknown, classification ≠ control assessment, deterministic taxonomy validation fail-closed, full audit record); test-set protocol = coordinator drafts ~20–30 pre-labeled artifacts, owner verifies before acceptance criteria pin; Sprint 6.1 final touch (S6.1-09 landed `4dbd143`, PR #23).
- 2026-11-25 — Sprint 6.1 authorized by owner (cross-platform validation + dev-infra hardening, ff3/ff4 root causes); investigation complete (root cause: origin PAT lacks fine-grained PR-write + Administration categories → §7 merges bypass the PR path → only push:[main] CI ever fired; ci.yml has had PR triggers since S1-07); kickoff docs + architect spec done; Sprint 7 NOT started.
- 2026-11-23 — Sprint 6 SHIPPED under §7: reviewer APPROVE, fix round `a746ba5` (N1–N4), merge `0bd56db`; CI's first Windows run of Sprint 6 found ONE Unix-biased test (no production bug) → fix-forward 4 `58e426c` → merge `cd5d569`, CI green 7/7. Post-merge CURRENT_STATUS update deferred to the Sprint 6.1 kickoff (this entry).
- 2026-11-17 — Sprint 4.5 merged to `main` under standing owner instruction §7 (PD-022): PR creation 403 (PD-020 token state) → local `--no-ff` merge + push; local gates re-verified pre-merge on Linux (pytest 578 passed/7 skipped, ruff/format/mypy clean); CI on the main push watched post-merge.
- 2026-11-16 — Sprint 4.5 (D-028, PD-021): bubblewrap parser sandbox on Linux; containment harness runs contained on Linux (pytest 578 passed/7 skipped, ruff/format/mypy clean); docs + AppArmor prerequisite documented; Windows invariant 575/6 preserved. Branch `claude/linux-parser-sandbox`, not pushed.
- 2026-11-16 — Pending docs landed on `main` by owner instruction: PR #20 merged (`b442033`), PD-019 commits pushed direct (PD-020); merged branches deleted. Linux audit: service pytest 561 passed/20 skipped on Linux; `cargo check` clean on Linux.
- 2026-11-05 — PR #19 merged by owner instruction (PD-018), accepting `DATABASE.md` §9 and PD-016 implementation choices.
- 2026-11-05 — Sprint 4 S4-01..S4-06 implemented/verified on one branch; graph refreshed; PR #19 opened.
- 2026-11-05 — PR #18 merged by owner instruction (PD-017); S-1/S-2 resolved (PD-016, D-027).
- 2026-11-03 — Sprint 3 S3-01..S3-06 implemented/verified on one branch; graph refreshed; PR #18 opened.
- 2026-11-03 — PD-014 (housekeeping, R-04 passed) and PD-015 (Sprint 3 defaults) recorded.
- 2026-11-02 — Owner decisions PD-009..PD-013 recorded; PD-011 safeguards added; PR #17 merged by owner instruction.
- 2026-11-02 — Sprint 2 S2-01..S2-05 implemented/verified on one branch; PR opened for review.
- 2026-11-02 — Sprint 2 prep: merged PR #14 and #15; verified local tests/lint/build (R-00 done).
- 2026-11-02 — Graphify code-graph guidance (PR #15), `--code-only` local use.
- 2026-11-02 — Continuum planning docs created (PR #14).
