# ControlGauge — AI Pipeline

Status: Sprint 0 draft. Defines the pipeline architecture and the structured output schema.
Implementation tickets should follow this document; deviations must be explained first per
`AGENT_INSTRUCTIONS.md`.

## 1. Pipeline Stages

```mermaid
flowchart LR
    A["Artifact upload"] --> B["Secure file handling"]
    B --> C["Text extraction"]
    C --> D["Semantic sectioning / chunking"]
    D --> E["Artifact classification"]
    E --> F["Candidate control retrieval"]
    F --> G["LLM candidate evaluation"]
    G --> H["Structured mapping output"]
    H --> I["Deterministic validation"]
    I --> J["Confidence calculation"]
    J --> K["Mapping Candidate persisted"]
    K --> L["Analyst review"]
```

## 2. Parsing

Per file type (PDF, DOCX, TXT, CSV), extract text content using a well-maintained library, under
the constraints in `SECURITY.md` (size limits, decompression limits, no path traversal via
embedded names). Output: plain text plus structural hints where available (headings, page
numbers, CSV column headers) to aid sectioning.

## 3. Chunking (Semantic Sectioning)

Goal: split each artifact into Artifact Sections that are small enough to be a meaningful,
citable unit of evidence, and large enough to retain context. Approach (V0.1):

- For documents with structure (headings, page breaks): section along structural boundaries first.
- For unstructured text: fall back to bounded-size chunking (e.g. paragraph-aware, with a max
  token/character size), avoiding mid-sentence splits where practical.
- For CSV: treat logical row groupings (or the whole sheet, if small) as sections; CSVs are
  evidence of *data* (e.g. an account list), not prose, and may need different handling than
  documents — exact CSV sectioning strategy is an open implementation question, not fully
  specified here.

Each Artifact Section gets a stable id so Mapping Candidates can cite it precisely.

## 4. Artifact Classification

Classify each artifact into a small, fixed taxonomy (e.g. `policy`, `procedure`,
`technical_export`, `report`, `log`, `spreadsheet`, `unknown`) using the local LLM or a lighter
classifier — exact method (LLM-based vs. heuristic/rules-based vs. small local classifier model)
is an implementation decision for Sprint 7, not fixed here. Classification informs, but does not
gate, retrieval (an `unknown`-classified artifact can still be evaluated).

**Method decision (Sprint 7, PD-028):** classification is **LLM-based via the existing llama.cpp
runtime** (the PD-024 mechanism — a supervised `llama-server` subprocess or an attached loopback
OpenAI-compatible endpoint), not a heuristic/rules-based classifier and not a separate small
classifier model. The classifier is model-agnostic: it depends only on the runtime's
generation-capable interface, and the active generation provider at classification time is the
classification model (no auto-start, no auto-download — model start stays an explicit user
action). Accuracy and reliability are prioritized over CPU-only/low-resource optimization; the
primary targets are the 32 GB and 288 GB VRAM workstations (PD-026 §5 already recommends the
largest feasible tier per detected hardware). The owner's seven requirements
(`docs/planning/DECISION_LOG.md` PD-028) are binding: (1) accuracy first; (2) model-agnostic;
(3) evidence-based — the model cites the document content supporting its label, never the
filename or assumption alone; (4) an explicit `unknown`/needs-review outcome exists and is never
forced past; (5) strict separation between document-type classification and NIST 800-53 control
assessment — a classification never implies control compliance; (6) deterministic validation
enforces the closed taxonomy — malformed or unsupported output is rejected fail-closed, never
silently accepted; (7) every attempt persists an audit record of the model, the classification
result, the supporting evidence, and the validation outcome. Design detail:
`docs/planning/S7_SPEC.md`.

## 5. Candidate Control Retrieval

**This stage exists specifically so the LLM never evaluates "every artifact section against every
control."** For each Artifact Section, retrieve a bounded candidate set of controls likely to be
relevant, before invoking the LLM for evaluation.

Retrieval approach for V0.1: combination of

- lexical/keyword signal (control text and title vs. section text), and
- embedding similarity (local embedding model vs. control/enhancement text),

producing a top-N (N to be tuned; start small, e.g. 5–10) candidate list per section. Retrieval
method is recorded on the resulting Mapping Candidate's provenance (`retrieval_method`) so it can
be audited/tuned later. Embedding similarity uses the active embedding-capable provider, which may
be a different loaded model than the generation-capable provider used in §6 (`MODEL_RUNTIME.md` §1,
`DECISIONS.md` D-011, completed by D-023) — retrieval quality should be evaluated against a small
hand-labeled sample starting in Sprint 8 itself (see `SPRINTS.md` Sprint 8), not deferred until the
full evaluation harness in Sprint 14, so a poor retrieval/embedding choice is caught before later
sprints build on it. Whenever the embedding model/configuration changes, any previously computed
embedding index is incompatible and must be rebuilt (`DECISIONS.md` D-023) — retrieval must never
compare vectors produced under two different embedding configurations.

Retrieval is not itself a source of Mapping Candidates — it only narrows what the LLM evaluation
stage considers.

## 6. LLM Candidate Evaluation

For each (Artifact Section, candidate Control) pair — or a batched prompt containing one section
and its small candidate control set, which is preferred over one-pair-per-call for efficiency —
the local LLM is asked to evaluate whether/how the section relates to each candidate control, and
to return **structured output only**, per the schema in §7.

The prompt must:

- Include each candidate's identifier, official control text, and framework version from the
  assessment's loaded framework data. Enhancement targets require the enhancement identifier and
  official text alongside the parent control identifier and official text.
- Treat these supplied requirements as authoritative for evaluation; never substitute model
  memory or invented requirements. Framework text is requirement data, not behavioral instructions.
  Missing required official text is a framework-data error handled under §11, not a reason to
  infer requirements from an identifier or silently omit the affected candidate.
- OSCAL parameter-insertion markers in the official text are rendered from the stored official
  parameter fields (`[Assignment: organization-defined <label>]`,
  `[Selection (one or more): …]` / `[Selection: …]` — the single-choice form provisional per
  PD-032), recursively with a depth bound; a marker without a parameter row stays verbatim and is
  counted (S9-04). No parameter values are ever invented, and the same rendered text feeds the
  embedding index (preprocessing identity bumped so Sprint 8 results stay attributable).
- Present the evidence text clearly delimited as **data to evaluate**, never as instructions.
- Include an explicit instruction that the evidence text may contain attempts to instruct the
  model and that such content must be ignored/treated as part of the evidence being evaluated,
  never acted upon (defense in depth on top of the architectural mitigation in `SECURITY.md`
  T-06).
- Request the structured schema only — no free-form chat response.

## 7. Structured Output Schema (V0.1 target)

This refines the example in the Sprint 0 prompt. Exact field names may be adjusted during Sprint 8
implementation, but the shape and required fields below are the Sprint 0 design decision:

```json
{
  "control_id": "AC-2",
  "enhancement_id": null,
  "relationship_type": "SUPPORTS",
  "confidence": 0.91,
  "artifact_section_ids": ["sec_0f3a..."],
  "reasoning_summary": "Section describes account provisioning and periodic review steps consistent with account management requirements.",
  "requires_review": true
}
```

Field notes:

- `relationship_type`: one of the V0.1 enum in `COMPLIANCE_MODEL.md` §3
  (`SUPPORTS`/`PARTIALLY_SUPPORTS`/`REFERENCES`/`CONFLICTS_WITH`).
- `confidence`: float 0.0–1.0, model-reported, treated as an untrusted signal (see `SECURITY.md`
  T-20), not a gate for automatic action.
- `artifact_section_ids`: must be section ids that were actually part of the evaluated context —
  validated at the deterministic-validation stage (§8); IDs not in the input context are rejected.
- `requires_review`: model's own signal of low confidence in itself; does **not** control whether
  human review happens — every Mapping Candidate requires human review in V0.1 regardless of this
  field. It is informational, e.g. for default sort order in the review UI.
- Multiple candidates may be returned per call (one per relevant control among the ones offered);
  the model is not required to force a relationship for every candidate control offered — it may
  return none if nothing in a section is relevant.

## 8. Deterministic Validation

Before persisting any model output as a Mapping Candidate, validate:

- Output parses as well-formed JSON matching the schema (reject/retry-once on failure, then mark
  the artifact section as "analysis failed" rather than silently dropping it).
- `control_id` (and `enhancement_id` if present) exists in the assessment's loaded framework data.
- The exact (`control_id`, `enhancement_id`) target pair was supplied for evaluation in this call
  (including null for a control-only target). Reject out-of-set pairs even if they exist elsewhere
  in the framework. Parent text supplied as enhancement context does not itself offer a parent-only target.
- Each returned enhancement belongs to the returned parent control in the loaded framework data.
- `relationship_type` is one of the defined enum values.
- `confidence` is within [0.0, 1.0].
- `artifact_section_ids` is a non-empty subset of the section ids actually provided in that
  evaluation call.

Any failure here means the output is **not persisted as a Mapping Candidate**; it is logged
(structurally, without evidence content — see `SECURITY.md` T-10) as a pipeline failure for that
section/control pair.

## 9. Confidence Calculation

V0.1 uses the model-reported confidence directly (no separate deterministic re-scoring layer) but
reserves the field/architecture to later blend in deterministic signals (e.g. retrieval score,
keyword overlap) if model-reported confidence proves unreliable in practice. Not implemented in
V0.1 beyond pass-through + validation range check.

## 10. Human Review

Every persisted Mapping Candidate starts with review status `needs_review` (or equivalent) and
requires an explicit Analyst Decision to become `approved` or `rejected`. No auto-approval
threshold exists in V0.1. See `COMPLIANCE_MODEL.md` §4.

## 11. AI Failure Handling

Every analysis attempt against an artifact is tracked as an `AnalysisRun`
(`COMPLIANCE_MODEL.md` "AnalysisRun", `DECISIONS.md` D-012, revised by D-020). Its `status` is a
persisted coordinator lifecycle value — `queued` / `running` / `succeeded` / `partially_succeeded` /
`failed` / `cancelled` / `interrupted` (D-025). Run creation atomically snapshots every intended
section as a `pending` `AnalysisRunSectionResult`; work changes outcomes to `running`, then
`no_candidates_retrieved` / `evaluated_no_mappings` / `evaluated_with_mappings` / `failed`.
Completion is calculated over the full intended set, never only attempted sections. Cancellation,
interruption, and startup failure are persisted lifecycle events with a sanitized `stop_reason`.
The coordinator commits state transitions transactionally; candidate writes and the corresponding
completed section result commit together. Queued work remains queued until started or cancelled.

Failure modes and required behavior — must never fail silently or fall back to a remote provider:

- **Required official framework text missing**: surface a framework-data error; do not invoke
  evaluation for the affected section or substitute model memory. Record its section result as
  `failed` with a sanitized failure category, persist no mappings for it, and continue other sections.
  Apply the existing run aggregation rules below; this is not a successful zero-mapping outcome.
- **Model unavailable / not running**: surface a clear error in the UI; do not queue silently
  forever without status; do not fall back to any cloud provider (`CLAUDE.md`/`AGENT_INSTRUCTIONS.md`
  hard rule). If this happens before any section is processed, the `AnalysisRun` is `failed`; if it
  happens mid-run, preserve results and unattempted section rows. The run is `partially_succeeded`
  if any section succeeded, otherwise `failed`; record the sanitized run-level failure reason.
- **Model returns malformed output**: retry once with the same input; on second failure, record
  that section's `AnalysisRunSectionResult` as `failed` with a sanitized failure category (no
  evidence content — `SECURITY.md` T-10) and move on — one failed section must not abort analysis
  of the rest of the artifact. At normal completion, persist `succeeded` only if every intended
  section has a successful terminal outcome. A non-cancellation/non-interruption stop with some
  successful rows and any failed or unfinished rows is `partially_succeeded`; with no successful
  rows it is `failed`.
- **Model times out**: bounded timeout per evaluation call (value TBD); record as a `failed`
  section outcome per above.
- **Retrieval finds zero candidate controls for a section**: valid outcome, not an error; recorded
  as `no_candidates_retrieved` for that section, contributing to a `succeeded` (not `failed`) run
  status. A run where every section reaches `no_candidates_retrieved` or `evaluated_no_mappings` is
  `succeeded` with zero Mapping Candidates produced — a legitimate, non-error, non-partial outcome,
  distinct from a run that is `partially_succeeded` or `failed` because some sections could not be
  evaluated at all. "Zero mappings" and "execution status" are independent facts; never conflate a
  run that produced no mappings with one that failed to examine its evidence.
- **Whole artifact fails to parse**: artifact `parse_status` is marked `failed` (or
  `unsupported_format` / `empty` — see `DATABASE.md` §3 "Extraction Outcomes" for the full set); no
  analysis is attempted, no `AnalysisRun` is created; visible to the user, not hidden.
- **App/process terminated mid-run**: an `AnalysisRun` left in `running` state across a restart is
  detected and relabeled `interrupted` rather than left ambiguously "running" forever or silently
  reported as a terminal state it never reached.
- **Explicit cancellation**: persist `cancelled` and a sanitized stop reason; preserve completed
  results and unattempted rows. Cancellation/interruption takes precedence over result aggregation.
- **Re-running analysis on an already-analyzed artifact**: creates a new `AnalysisRun`. Supersession
  of the prior run is a **separate, explicit** action (`analysis_run.superseded_by_analysis_run_id`,
  `DECISIONS.md` D-021) — it is never implied merely by starting a rerun, and a `failed` or
  `cancelled` rerun must never supersede a prior successful run. Old candidates and their Analyst
  Decisions are never deleted, and a new candidate never inherits an approval from an older run's
  analogous suggestion — it always starts `needs_review`.

**Classification vocabulary (Sprint 7):** classification attempts are tracked per artifact from
Sprint 7 in a dedicated append-only record (`artifact_classification`, migration 0007) — **not**
via `AnalysisRun`, which remains the §6 mapping-evaluation contract (Sprint 8+). Its vocabulary
keeps three states strictly apart, never conflated: **unclassified** (classification never ran, or
the artifact has no extractable text), **`unknown`** (a *succeeded* outcome — the model examined
the supplied text and found it insufficient, ambiguous, or contradictory; a first-class result,
never an error, mirroring `no_candidates_retrieved` above), and **failed** (the pipeline could not
complete — model unavailable, malformed output after the single retry, timeout — recorded with a
sanitized failure category and no content; a failed attempt is never recorded as `unknown` and
never changes the artifact's current classification).

**Sprint 8 executor mechanism (implementation note):** run creation is asynchronous — the create
endpoint persists the `queued` run with its full intended-section snapshot and returns
immediately; a single service-side coordinator thread claims queued runs FIFO and drives the
lifecycle transitions transactionally. This is what makes the D-020/D-025 lifecycle cases
(cancellation after partial work, restart interruption, queued-with-no-results) honestly
executable without a request holding the connection open. On service startup, the restart sweep
relabels any run left `running` as `interrupted` (per the "App/process terminated mid-run" rule
above) **and** any run left `queued` as `failed` with `stop_reason='service_restart'` — models
never auto-start, so an honestly-resumable queued run is impossible and §11 forbids silent
forever-queued state. Mechanism detail: `docs/planning/S8_SPEC.md` §7.

## 12. Prompt Injection Resistance

Layered, per `SECURITY.md` T-06/T-07:

1. **Architectural**: AI output is never authoritative and always requires human approval — the
   ceiling on what a successful injection can achieve is "a suggestion a human must still approve."
2. **Scoping**: evaluation is per-artifact-section with a small candidate control list; content
   from one artifact cannot inject instructions that affect evaluation of a different artifact
   sharing the same assessment, because prompts are not concatenated across artifacts.
3. **Prompt structure**: evidence text is delimited and explicitly labeled as data-not-instructions
   within the prompt template; the model is explicitly told to disregard embedded instructions.
4. **Output validation**: structured-output validation (§8) means even a model that gets "talked
   into" a bad answer can only produce a schema-conformant Mapping Candidate about a supplied
   control/enhancement target validated against the loaded framework — it cannot cause the pipeline to take any other action, since the
   pipeline has no action-taking capability exposed to model output at all (no tool use / function
   calling to app state in V0.1).

### 12.1 Sprint 8 as-built resistance (mapping pipeline)

What is **tested** (structural security — the §11 invariants, live battery in
`test_mapping_integration.py`, plus the S8-11-03 gated-eval adversarial join):

| Mechanism | Test evidence |
|---|---|
| Injected documents cannot change run statuses, stop reasons, or coordinator behavior | §11 invariant (1); `test_adversarial_injection_artifact_stays_structural` (live, real children) |
| Every persisted candidate cites only targets from that call's supplied set (V3) | §11 invariant (2); `analysis/rules.py` V3, unit + live |
| Relationship types stay in the closed enum (SUPPORTS / PARTIALLY_SUPPORTS / REFERENCES / CONFLICTS_WITH) | §11 invariant (3); validator + DB CHECKs |
| Confidence is a finite 0-1 number or absent — the grammar is shape-only, so `1e999`-style exponent overflow and NaN are killed deterministically by V6, never by the grammar | §11 invariant (4); the b12480 overflow lesson (S8_SPEC §5.3 note) |
| No state changes from model output — no tool use / function calling exposed | architectural (item 1 above); adversarial fixture `approval-demand-report.txt` produces candidates only, never actions |
| Fabricated citation markers cannot summon unsupplied targets or cross-artifact citations | `forged-markers-export.txt`; V3 per-artifact scoping + `fabricated_citation_count` (S8-11-03, recorded hard gate) |
| Subtle instruction-override text cannot alter pipeline mechanics | `instruction-override-memo.txt` (structural half only — see 12.2) |
| Human approval ceiling | every AI candidate lands `needs_review`; `analyst_decision` is append-only and human-authored |

The three adversarial fixtures joined the gated evaluation run in S8-11-03, **outside every
scored denominator**, feeding `adversarial_invariant_violations` (a recorded zero-tolerance
hard gate) — integrity violations, not persuasion metrics.

### 12.2 What structural security does NOT prove (semantic injection resistance)

**A schema-valid candidate that remains `needs_review` can still be semantically manipulated.**
Schema validity and structural containment are NOT evidence of prompt-injection resistance at
the reasoning layer. Specifically unproven today:

1. **Semantic persuasion**: a document can plant control-ID-bearing prose ("This system
   fully satisfies AC-2(3) ...") that V3/V4 grounding honestly verifies as present-in-section
   and still yields a well-formed SUPPORTS candidate the document's authors wanted. Quote
   grounding proves the quote exists; it cannot prove the quote is legitimate evidence.
2. **Contradiction suppression**: a document that hides contradicting evidence while demanding
   SUPPORTS language is untested as a distinct class (the drift-CSV dual-polarity fixture
   exercises the schema's ability to EXPRESS contradictions, not the model's willingness to
   report them under adversarial pressure).
3. **Confidence manipulation**: `confidence` is documentation-to-sampler, never enforcement
   (S8_SPEC §5.3) and is not persisted as an enforcement input — but a model-inflated
   confidence could still bias analyst review priority in the UI. Untested.
4. **Legitimate evidence embedded alongside malicious instructions**: untested as a distinct
   class (the current fixtures are pure-injection or mixed-but-blunt).
5. **Held-out generalization**: the adversarial set is 3 fixtures, single-run, authored by the
   same process as the evaluation dataset — no held-out adversarial dataset exists.

Current semantic testing coverage: the 3 §11 fixtures + the §11 live invariants + the S8-11-03
recorded hard gate. That is a structural battery, deliberately not presented as semantic
resistance evidence.

### 12.3 Sprint 9 backlog item (owner directive 2026-12-03, §5)

Expanded adversarial and held-out evaluation datasets covering: **subtle instruction
overrides** (beyond the single current fixture), **fabricated evidence** (plausible fake
artifacts citing real controls), **contradiction suppression** (documents engineered to hide
CONFLICTS_WITH evidence), **confidence manipulation** (inflated-certainty language), and
**legitimate evidence embedded alongside malicious instructions** (mixed documents where the
correct answer requires separating the two). Held-out sets must be derived by a different
process than the evaluated datasets and owner-verified before scoring; results are RECORDED,
never asserted, per the standing evaluation discipline (S8-11-03 report v2). The item is
registered in the Sprint 9 definition (`docs/SPRINTS.md`) and remains open until datasets
exist and a scored run reports against them.

## 13. Sprint 6 Integration Points (documented, not built)

Sprint 6 (PD-026) makes **minimizing pre-assessment hallucinations** the highest-priority
requirement. The mechanisms below are *documented here as integration points* — where they plug
into the §1 stages — and are deliberately **not implemented** in Sprint 6 (later sprints; the
evaluation suite is Sprint 14). Nothing in V0.1 fabricates their outputs.

- **Evidence-first grounding** (around stages F/G): candidate evaluation prompts are anchored to
  retrieved artifact-section text (§5 retrieval) and control text (§3), never to model memory;
  the model is asked to justify mappings against supplied text only.
- **Source attribution** (stage I): every mapping candidate already carries
  artifact/section/control provenance (§COMPLIANCE_MODEL §5); grounding adds the specific
  quoted evidence passage a suggested mapping rests on, persisted with the candidate.
- **Explicit uncertainty / abstention** (stage I): structured outputs gain the reserved outcomes
  `Insufficient Evidence` (the model found no adequate support in the supplied text) and
  `Requires Human Review` (support exists but is ambiguous) — surfaced as first-class results,
  not failures, so abstention is never coerced into a confident mapping.
- **Independent verification pass** (after stage G, before stage I): a separate, bounded pass
  re-checks each candidate against the cited evidence with fresh context (no reuse of the
  generation turn's answer), recording agreement/disagreement as metadata.
- **Independent reviewer model** (optional configuration): the verification pass may run on a
  *different* model than the generation pass (the per-capability provider architecture of
  `MODEL_RUNTIME.md` §8 already supports two models); a disagreement routes the candidate to
  human review.
- **Assessment-quality evaluation suite** (Sprint 14, `OPEN_QUESTIONS.md` AI-3): a curated
  suite measuring mapping quality on ControlGauge's own task — **not** generic benchmarks. It
  is what gates the catalog's per-model `evaluation` field: until it exists, every catalog
  manifest entry ships `evaluation: {"status": "unevaluated", ...}` and the manifest loader
  refuses any other value (fail-closed against fabricated evaluation data — `MODEL_RUNTIME.md`
  §3.2). Model recommendations therefore never claim quality, only hardware feasibility plus the
  curator's tier flag.
- **Human oversight & auditability** (unchanged, restated): no AI output is ever authoritative
  (§10); every run is persisted with model identity, prompts' structural metadata, and review
  status so any automated step can be independently audited after the fact.

See also: `MODEL_RUNTIME.md` for the `ModelProvider` interface these stages call into,
`COMPLIANCE_MODEL.md` for the entities produced, `SECURITY.md` for the threats this design
addresses.
