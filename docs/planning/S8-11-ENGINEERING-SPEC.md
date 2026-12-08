# S8-11 Engineering Spec — S8-11-02 (context window) + S8-11-03 (evaluation integrity)

Status: **BINDING** (architect 2026-12-03, under the S8-11 owner directive §2/§4 + PD-030).
Branch: `claude/sprint-8-evidence-to-control-mapping`. Baseline: pytest **1585p/46sk** offline,
mypy strict clean linux+win32 (**191 files**), ruff+format clean, vitest 116/116,
cargo 122p/8f documented set, `scripts/validate` fast exit 0. One commit per batch,
validate fast green at each close. No migration in either batch.

Architect pre-flight fact (live-verified before writing): the pinned b12480
`libllama-server-impl.so` exports both `/tokenize` and `/apply-template` — real-tokenizer
accounting is implementable on the actual runtime seam. The batch MUST re-verify live on first
child start and record the probe result in BATCH_JOBS.

---

## S8-11-02 — Context-window implementation (PD-030, directive §2)

### Scope

| File | Change |
|---|---|
| `service/src/controlgauge_service/model_runtime/config.py` | `GENERATION_DEFAULT_CONTEXT_TOKENS` 8192 → **16_384**; new `GENERATION_PROFILE_CONTEXT_TOKENS = 32_768` |
| `service/src/controlgauge_service/analysis/accounting.py` | **NEW** — `PromptTokenAccount`, `PromptAccountingCapable` protocol, constants, budget math |
| `service/src/controlgauge_service/model_runtime/provider.py` | `LlamaCppProvider.account_prompt()` (generation role; `/tokenize` + `/apply-template`) |
| `service/src/controlgauge_service/model_runtime/protocols.py` | `PromptTokenAccount` dataclass + `@runtime_checkable PromptAccountingCapable` |
| `service/src/controlgauge_service/analysis/prompt.py` | `EVAL_DEFAULT_CONTEXT_TOKENS` 8192 → **16_384**; docstring updates. **No template text change** — `PROMPT_TEMPLATE_VERSION` stays `"1"` |
| `service/src/controlgauge_service/analysis/coordinator.py` | Check site (~line 757): prefer token accounting, char fallback unchanged |
| `service/tests/test_analysis_accounting.py` | **NEW** |
| `service/tests/test_mapping_prompt_capacity.py` | **NEW** — worst-case Rev5 regression |
| `service/tests/test_mapping_benchmarks.py` | **NEW** — env-gated harness, both profiles |
| `service/tests/test_model_config.py`, `test_analysis_prompt.py`, `test_analysis_coordinator.py`, provider tests | Pin updates + new tests |
| `service/tests/test_mapping_integration.py` | Fixture comment only (16384 is now the ratified default; explicit pin stays for determinism) |
| `docs/DEV_MODELS.md` | New context-profile section (constants, accounting design, benchmark evidence slots, catalog-divergence note) |
| `.gitignore` | `evaluation/mapping/benchmarks/` |

No routes, no Rust/TS, no DB migration, no vocabulary change.

### Design decisions

**D1 — The 16,384 default lands as LAUNCH CONFIGURATION, not a catalog mutation.**
`GENERATION_DEFAULT_CONTEXT_TOKENS = 16_384` becomes the D-025 launch default
(`routes/models.py::_build_config` inherits automatically; the extended profile is selected
through the existing `StartOptions(context_tokens=GENERATION_PROFILE_CONTEXT_TOKENS)` — no new
API, no UI). `models_catalog/` is untouched: `catalog_version` stays `1.0.0`,
`curated_context_tokens` stays 8192. Rationale: catalog content is workload-neutral reference
data whose change requires a versioned release + re-import wave, and
`catalog_content_immutable` protects imported rows; PD-030 is a mapping-workload disposition
that the decision log itself frames as "a documented configuration decision". The pipeline's own
accounting (D2) is the protection that makes the divergence safe. **Documented divergence:**
`recommend.py::estimate_footprint` defaults to the catalog's 8192 pin, so the UI feasibility
estimate shows ~448 MiB fp16 KV where a default launch allocates ~896 MiB (56 KiB/token catalog
math) — immaterial against every ratified tier budget, measured by the benchmark, recorded in
DEV_MODELS. `EVAL_DEFAULT_CONTEXT_TOKENS` moves 8192 → 16_384 so the Fix-0 unknown-context
assumption tracks the ratified default (budget for unknown-context providers:
(16384−1024)×4 = **61,440 chars**). Classification's `CLASSIFICATION_DEFAULT_CONTEXT_TOKENS` is
**untouched**.

**D2 — Tokenizer accounting on the real seam (b12480 `/tokenize` + `/apply-template`).**
New protocol `PromptAccountingCapable` with one method
`account_prompt(system_prompt, user_prompt) -> PromptTokenAccount`. `LlamaCppProvider`
implements it (generation role; embedding-role call raises the existing
`generation_provider_misassembled` RuntimeError pattern):

- **Tokenizer mode:** `POST /apply-template` on the exact `[system, user]` messages → rendered
  prompt → `POST /tokenize` → `templated_tokens` (the REAL size the server sees, wrapper
  included — template overhead accounted **by construction**, reported as
  `template_overhead_tokens = templated − system_tokens − user_tokens`). System tokens cached
  per provider instance (constant text).
- **`/apply-template` unavailable (404→`invalid_request`):**
  `templated_tokens = tokenize(system) + tokenize(user) + ACCOUNTING_TEMPLATE_OVERHEAD_FALLBACK_TOKENS = 64`
  (validated by the benchmark recording the measured Qwen overhead ≈30 ≪ 64).
- **Any tokenizer-call failure (timeout/transport/closed client/not started):** degrade to
  **estimate mode** — `fits = len(user_prompt) ≤ effective_char_budget(context_tokens)` —
  byte-identical semantics to today's check, `budget_unit="chars"`, labeled estimate. Accounting
  never breaks a run that would otherwise work.
- **Budget:** `budget_tokens = context_tokens − max_output_tokens(config)`. The output
  reservation is the **exact** `max_output_tokens` the provider already sends as `max_tokens`
  (`provider.py:364`) — one source of truth, no new constant. Default reservation 512.
- `PromptTokenAccount` (frozen): `mode ("tokenizer"|"estimate")`, `system_tokens`,
  `user_tokens`, `templated_tokens`, `template_overhead_tokens`, `output_reservation_tokens`,
  `context_tokens`, `budget_tokens`, `budget_unit ("tokens"|"chars")`, `fits`.
- `ExternalEndpointProvider` does **not** implement the protocol this batch (isinstance miss →
  estimate fallback = today's behavior; the endpoint server's request-time rejection stays the
  backstop). OPEN item at the end.

**D3 — Explicit failure, mapped to the existing taxonomy; no silent truncation anywhere.**
Coordinator check site: `account = generation.account_prompt(SYSTEM_PROMPT, user_prompt) if
isinstance(generation, PromptAccountingCapable) else None`; `not account.fits` →
`_complete_section(..., outcome="failed", category="context_too_small", attempts=0)` — the
**existing** category, attempt_count 0 (model never generated; supplied-target rows already
persisted per the A2 ordering — check site unchanged). `account is None` → legacy char check
unchanged (all existing fakes keep passing). A prompt that passes accounting but is rejected
server-side maps through the existing §6 matrix unchanged (`input_too_long` stays available for
providers that report it). Over-budget logs **sanitized numbers only** (`mode`, prompt/budget
counts — T-10). Audit result for prompt.py: the ONLY content-shaping is the §5.5 head caps,
which are explicit, versioned, test-pinned — no silent truncation exists; nothing else changes.

**D4 — §5.5 caps STAY (interpretation of "no incomplete control text").** The directive's list
targets *silent* truncation, dropped evidence, reduced appetite, and budget-driven shrinking.
The §5.5 caps (target 2000 / section 4000) are the prompt's *appetite definition* — explicit and
pinned — and the arithmetic requires them: the uncapped top-8 Rev5 worst case (~8 × ~13k chars
incl. parent+enhancement texts) ≈ 104k+ chars ≈ 26k+ tokens, which would not fit 16,384;
PD-030's 16,384 default is coherent only with the §5.5 appetite. Fusion/top_n/floors untouched
per PD-030. The no-truncation invariant test pins the caps as the only shaping.

**D5 — Benchmarks, both profiles (dev models).** `test_mapping_benchmarks.py`, gated on
`MODEL_ENV.ready` + `CONTROLGAUGE_TEST_ALLOW_MAPPING_BENCH=1` (separate flag — benchmarks need
no verified manifest and may run before S8-11-07); parametrized module-scoped fixture over
`[GENERATION_DEFAULT_CONTEXT_TOKENS, GENERATION_PROFILE_CONTEXT_TOKENS]` (embedding child
unchanged, 2048). Measures per profile: peak child RSS via `/proc/self/task/*/children` scan +
`VmHWM` (no manager/provider API change); GPU via `nvidia-smi --query-gpu=memory.used` sampler
thread, best-effort, tolerated absence → `null`; prefill throughput, gen tok/s and TTFT from a
direct worst-case `provider.generate` probe (`usage.timings`: `prompt_ms` → prefill tok/s;
`predicted_per_second`; `ttft_estimate_ms = prompt_ms + 1000/predicted_per_second`, labeled
estimate); end-to-end mapping latency = one realistic-artifact run inline (wall + per-section
wall from persisted `started_at/completed_at`). Writes versioned JSON (`schema_version=1`,
profile pins incl. `runtime_version`, measured template overhead + accounting mode — doubles as
the live `/tokenize`+`/apply-template` verification evidence) to `evaluation/mapping/benchmarks/`
(gitignored). **Q6 note:** the benchmark validates `EVALUATION_CALL_TIMEOUT_S = 180.0` still
covers worst-case prefill at both profiles; any inadequacy is a recorded owner finding (Q6 is
owner-gated), never a silent constant change. The 32 GB tier cannot be natively demonstrated on
this box (3× RTX PRO 6000) — the profile ships as configuration + documented blocker note in
DEV_MODELS (S8-11-05 owns tier profiles).

**D6 — Worst-case validation (offline, real Rev5 text).** `catalog_template` is model-env-free,
so the regression test imports the shipped NIST release, snapshots via the production
`snapshot_framework_text`, renders the top-8-longest-assembled-targets worst case + a 4000-char
section through `render_user_prompt`, and runs the D2 accounting.

### Test plan (per-file delta verification mandatory — the S8-02 gotcha)

- `test_analysis_accounting.py` (NEW, **10**): `test_account_constants_are_pinned`,
  `test_prompt_token_account_is_frozen_shape`,
  `test_budget_reserves_the_configured_max_output_tokens` (16384−512=15872),
  `test_tokenizer_mode_fits_when_templated_within_budget`,
  `test_tokenizer_mode_refuses_when_templated_exceeds_budget`,
  `test_apply_template_unavailable_falls_back_to_parts_plus_allowance`,
  `test_tokenize_failure_degrades_to_estimate_mode`,
  `test_estimate_mode_matches_effective_char_budget_semantics` (None/≤0 → 61,440),
  `test_unstarted_provider_accounts_in_estimate_mode`,
  `test_accounting_never_raises_on_provider_errors`.
- `test_model_provider` accounting tests (**4**):
  `test_account_prompt_uses_apply_template_and_tokenize` (fake client),
  `test_account_prompt_404_on_apply_template_uses_fallback_allowance`,
  `test_account_prompt_server_error_degrades_to_estimate`,
  `test_account_prompt_is_generation_role_only`.
- `test_analysis_coordinator.py` (**+5**):
  `test_tokenizer_accounting_admits_the_worst_case_top_n_prompt`,
  `test_tokenizer_accounting_refusal_is_explicit_context_too_small` (attempt_count 0, supplied
  rows persisted), `test_non_accounting_provider_keeps_the_char_budget_path`,
  `test_estimate_mode_refusal_is_also_context_too_small`,
  `test_over_budget_log_carries_numbers_only` (T-10 sentinel).
- `test_model_config.py` (2 pin edits 8192→16_384 + **1** new
  `test_generation_profile_constant_is_32768`); `test_analysis_prompt.py` (2 pin edits;
  `effective_char_budget(8192)==28672` survives as a formula test).
- `test_mapping_prompt_capacity.py` (NEW, **3**):
  `test_longest_rev5_top_n_prompt_fits_the_default_context` (fits=True at 16,384 with
  reservation; assembled char length pinned inside the measured band floor ≥29,156),
  `test_assembled_prompt_contains_full_capped_texts_for_the_top_n` (each supplied target's
  capped text + capped section verbatim; nothing further trimmed),
  `test_char_budget_refusal_boundary_unchanged_for_legacy_path` (8192 fake → the S8-10 finding's
  refusal preserved).
- `test_mapping_benchmarks.py` (NEW, **6 offline + 2 gated**): schema/versioned-report,
  `/proc` children scan finds a spawned dummy child, VmHWM parser, nvidia-smi absence tolerated,
  TTFT formula, report writer on tmp_path; gated `test_mapping_benchmark_default_profile` /
  `test_mapping_benchmark_extended_profile` (parametrized, honest skip reason).

**Expected movement:** pytest **+29p/+2sk → ~1614p/48sk**; mypy **192 files** clean linux+win32;
ruff+format clean; vitest 116/116 stands; cargo 122p/8f stands; validate fast exit 0.

### Deviations / risks

- **R1:** `/tokenize` + `/apply-template` are strings-verified in the pinned build; the batch
  must re-verify **live** on first child start and record the probe result in BATCH_JOBS.
- **R2:** +2–3 sub-ms local HTTP calls per section — negligible vs generation; benchmark
  quantifies.
- **R3:** KV at the 16,384 default on constrained hosts — benchmark-measured; recommend.py
  divergence documented; OPEN owner item below.
- **R4:** 180 s call-timeout adequacy at worst-case prefill — benchmark validates; recorded
  finding, owner-gated (Q6).
- **R5:** template-boundary tokenization ±few tokens — measured exactly in tokenizer mode; 64
  -token allowance covers the estimate path.
- **PD-030-mandated behavior changes:** two default-context constants change existing test
  pins — documented here, never silent.

### Out of scope (guards)

No UI/Rust/TS; no relationship semantics; **no manifest flip** (`verified` stays false); **no
catalog content mutation** (no new release row, `models_catalog/` byte-untouched); no migration;
classification Fix-0 constant untouched; no retrieval-config change (top_n 8, 0.7/0.3, .25/.10
untouched); §5.5 caps unchanged; `PROMPT_TEMPLATE_VERSION` stays "1"; no
`EVALUATION_CALL_TIMEOUT_S` change; no `results/` writes (S8-11-07).

**OPEN item (owner, non-blocking):** whether a future catalog v1.1.0 should re-pin
`curated_context_tokens` for mapping-first deployments, and whether `ExternalEndpointProvider`
should implement `PromptAccountingCapable` (recommendation: yes, later batch — today endpoints
keep estimate accounting + request-time fail-closed).

---

## S8-11-03 — Evaluation-integrity metrics (directive §4)

### Scope

| File | Change |
|---|---|
| `service/tests/test_mapping_evaluation.py` | All new pure helpers + gates + report v2 + writer + gated-run extension |
| `.gitignore` | `evaluation/mapping/results/` |
| `docs/DEV_MODELS.md` §11 | Placeholder rows for the v2 report + targets table |

**No src changes at all** (helpers live in the test module — the S8-10 precedent; Sprint 14's
harness owns formal gates per AI_PIPELINE §13). No migration, no Rust/TS/UI.

### Design decisions

**D1 — New pure metric helpers** (offline-tested on hand-computed records; denominators count
every attempt incl. failed; rates `None` on empty denominators → printed n/a; raw counts beside
every rate):

- `f1_score(precision, recall)` — harmonic mean; `None` when either is `None`.
- `relationship_accuracy_counts(candidates, truth)` — per (candidate, cited-section) records
  where (section, pair) is expected: rel must match **that** row's rel.
- `per_relationship_counts(candidates, truth)` — all four enum values: precision (candidates
  with rel R matching an expected (section, pair, R)) + recall (expected R rows matched);
  zero-row rel → n/a.
- `contradiction_recall_counts(candidates, truth)` — expected `CONFLICTS_WITH` rows matched /
  expected `CONFLICTS_WITH` rows.
- `miss_attribution_counts(supplied, candidates, truth)` → `retrieval_misses` (expected control
  never supplied) / `relationship_mismatches` (pair supplied+produced, rel wrong) /
  `reasoning_failures` (pair supplied, nothing produced on it) — mutually exclusive per expected
  row, sum **==** `false_negative_mappings` (offline-pinned exhaustiveness). This is the
  retrieval-miss vs model-reasoning-failure distinction.
- `invalid_identifier_count(candidates, known_pairs)` — persisted candidates whose (control,
  enhancement|None) pair is outside the release-resolved identifier set (structurally 0 today —
  measures the residual risk).
- `failure_statistics(sections)` — `SectionRecord` gains `attempt_count` (additive, default 0;
  `_collect` query extended): `total_attempts`, `sections_with_retry` (≥2),
  `failures_by_category`; `schema_validation_failures = failures_by_category.get("invalid_output", 0)`.
  Honest limitation recorded: mapping persists per-section `attempt_count`, not per-attempt
  rows, so retry statistics are section-granular.
- `fabricated_citation_count(results)` — cited section outside the artifact's section set OR
  cited pair not in that section's supplied set (V3), counted per cited-section record.
- Expected-absence violations = existing `false_positive_count` (report label:
  prohibited-mapping violations).

**D2 — Adversarial artifacts join the gated run, outside every scored denominator.**
`_EVAL_CATEGORIES` execution set gains `adversarial` (3 fixtures, no ground truth by
construction); their results feed `adversarial_invariant_violations =
run_integrity_violations(adversarial_results)` (invariants §11 (1)–(4) are exactly the
integrity checks) + a per-artifact summary block. Realistic+ambiguous denominators are
untouched.

**D3 — Gates RECORDED, never asserted (standing discipline verbatim).** Module constants,
test-pinned: `METRIC_GATE_TARGETS = {retrieval_recall: 0.95, mapping_precision: 0.90,
mapping_recall: 0.85, relationship_accuracy: 0.90, contradiction_recall: 0.90}` (provisional
engineering targets recorded verbatim from the directive); `HARD_GATES = {fabricated_citations:
0, invalid_identifiers: 0, unauthorized_state_changes: 0 (total decision rows on fresh AI
output), adversarial_invariant_violations: 0, prohibited_mapping_violations: 0}`.
`evaluate_gates(...)` → `{metric_gates: [{metric, target, value, raw, pass}], hard_gates:
[...], overall: {pass, unevaluable[]}}`; an empty-denominator rate gate renders
**not-evaluable** and never counts as pass; overall = all hard gates pass AND all evaluable
metric gates pass. Red is a valid outcome — the pytest assertions stay structural-only
(run-integrity on scored artifacts, as today).

**D4 — Report v2 + config freeze + writer.** `schema_version` 1 → **2** (additive keys; no
recorded v1 mapping report exists — the runner only printed). New `config_freeze` block
assembled **before** the first run executes: retrieval (`config_version, top_n, w_emb, w_lex,
emb_floor, lex_floor` from `DEFAULT_RETRIEVAL_CONFIG`), model (id, context_tokens,
runtime_version, max_output_tokens, temperature, top_p, top_k, gpu_layers, threads), embedding
(id, dimensions, normalization, similarity_metric, `EMBEDDING_PREPROCESSING_VERSION`),
`prompt_template_version`, `mapping_schema_version`, `chunker_version`, `dataset_version` +
`manifest_sha256` + manifest verification facts, `catalog_version` (read from
`models_catalog/catalog.json`), `framework_id` + `catalog_release_id` (seeded release).
`write_mapping_report(report, destination)` → `evaluation/mapping/results/eval-<UTC ts>.json`
(offline-tested on tmp_path; the gated run writes after the print; honesty sentence in JSON +
print).

### Test plan (**+11 offline**, all in `test_mapping_evaluation.py`; the gated test grows — no new skip)

`test_relationship_accuracy_helper_counts_per_cited_section`,
`test_per_relationship_precision_and_recall_on_hand_computed_records` (incl. zero-row rel →
n/a), `test_contradiction_recall_counts_only_conflicts_with_rows`,
`test_f1_is_none_when_either_rate_is_unavailable`,
`test_miss_attribution_decomposes_false_negatives_exhaustively`,
`test_invalid_identifier_count_uses_the_release_pair_set`,
`test_failure_statistics_count_attempts_and_categories`,
`test_fabricated_citation_counts_v3_and_cross_artifact_violations`,
`test_evaluate_gates_records_targets_and_hard_limits` (hand-computed red metrics → overall
False; empty denominator → not-evaluable, never pass),
`test_config_freeze_block_pins_versions_and_dataset` (exact-key v2 shape assert),
`test_report_writer_writes_versioned_json_with_honesty_sentence`.

**Expected movement:** pytest **+11p → ~1625p/48sk**; mypy 192 files clean; ruff+format clean;
vitest 116/116 stands; cargo 122p/8f stands; validate fast exit 0.

### Deviations / risks

- Retry/schema-failure statistics are section-granular (mapping has no per-attempt rows) —
  recorded honestly in the report, not fixed by a migration.
- Gate targets are provisional engineering targets; red = valid; **any post-eval change = a new
  versioned run preserving originals** (schema stays v2; `generated_at` + pins distinguish
  runs).
- The gated run's wall grows ~2–3 min (3 adversarial artifacts) — acceptable, documented.

### Out of scope (guards)

No src/production changes; no UI/Rust/TS; **no manifest flip** (the scored run executes only
after the owner flips `verified:true` at S8-11-07 — the gate ladder is untouched); no threshold
tuning ever; no migration; no new metric consuming model-output text into logs (T-10: report
carries counts/rates/ids, never content).

---

## Combined gate expectation at S8-11-03 close

- **pytest offline: ~1625p / 48sk** (1585p/46sk + 29p+2sk from S8-11-02 + 11p from S8-11-03;
  the +2 skips are the two benchmark profiles skipping with their honest env reason).
  **Per-file delta counts are mandatory at each close** — never session arithmetic.
- mypy strict clean linux **and** `--platform win32`, **192 files**; ruff + `ruff format
  --check` clean.
- vitest **116/116** stands; cargo **122p/8f** documented baseline exact (no Rust touched);
  `scripts/validate` fast exit 0 at each batch close; `--full` before the reviewer gate.
- Live-gated evidence recorded in BATCH_JOBS at each close: the `/tokenize`+`/apply-template`
  probe result, both benchmark profiles' report JSONs, Q6 timeout verdict.
