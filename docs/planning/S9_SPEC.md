# Sprint 9 Implementation Spec — Policy-to-Control Mapping

Authority: `docs/SPRINTS.md` Sprint 9 (objective, deliverables, exit criteria — binding); the
autonomous development directive (owner, 2026-12-08, §5 Sprint 9, §6, §11, §15); the Sprint-8
final owner directive §12 (prepared backlog, recorded in `SPRINTS.md`); `DECISIONS.md` D-004;
`OPEN_QUESTIONS.md` C-1. Live position: `CURRENT_STATUS.md`. Batches: `BATCH_JOBS.md` S9-*.
Author: director (Claude), 2026-12-08. Status: **Active** (provisional choices are marked and
owner-vetoable; nothing here is an owner ruling unless it cites one).

## 0. Question Sprint 9 answers

Is a policy document adequately served by the generic Sprint 8 pipeline (D-004), and where it is
not, what is the smallest documented extension that fixes a *demonstrated* gap? No separate
policy engine is built without evidence that it is warranted (directive §5). Every specialised
behaviour must cite the finding that required it.

## 1. Starting facts (verified 2026-12-08 at `c818f42`)

| # | Fact | Evidence |
|---|---|---|
| F1 | The mapping pipeline ignores `artifact.classification` entirely: policies already take the generic path, as D-004 intends. | `grep -i classification service/src/controlgauge_service/analysis/` = 0 hits |
| F2 | The verified mapping dataset (1.1.0, frozen) contains **no policy-classified artifact**: 7 realistic (procedures, exports, logs, a report), 1 ambiguous checklist, 3 adversarial. Sprint 8 measured nothing about policies. | `evaluation/mapping/manifest.json` |
| F3 | Production TXT sectioning groups lines into ≈4,000-char windows (`SECTION_TARGET_CHARS`) and ignores headings; DOCX sectioning is heading-aware (heading path in the locator). The mapping evaluation seeds fixed **15-line blocks** instead, so the production sectioner was never evaluated. Policies are heading-structured, so a 4 kB window can hold several unrelated policy statements (multi-topic sections dilute retrieval, which is capped at top-8 per section). | `evidence/parsers.py` `parse_txt`/`parse_docx`; `tests/mapping_fixtures.py` `SECTION_LINES = 15` |
| F4 | Official control text reaches the prompt with raw OSCAL insertion markers (`{{ insert: param, ac-02_odp.01 }}`), never rendered. Policies are where organisations *define* those parameter values (e.g. "90 days"), so the model sees an opaque id exactly where a policy would match. The catalog already stores each parameter's official `label`, `guidelines`, `select_how_many`, `choices` (`control_parameter`). | `framework_text.py` module doc; `db/models.py` `ControlParameter`; S8 close-out backlog item 8 |
| F5 | The evaluation harness cannot (a) say which candidate hit an expected absence, (b) scope an absence to one relationship type, or (c) distinguish "unadjudicated" from "wrong". Policies naturally *reference* many controls, so without (b)/(c) a policy evaluation would score legitimate REFERENCES as violations (the S8-11-10 ambiguity, PD-031). | `tests/mapping_fixtures.py` `ExpectedAbsent`; PD-031 |
| F6 | Classification taxonomy defines `policy` = "a governing document that states rules, requirements, or commitments an organization must follow"; the classification dataset has 2 realistic/ambiguous policy fixtures. | `classification/taxonomy.py`; `evaluation/classification/manifest.json` |

## 2. Scope

### 2.1 In scope (each traces to F1–F6 or to a SPRINTS.md deliverable)

1. **Evaluation semantics needed to judge policies honestly** (F5; backlog items 2–3):
   relationship-scoped expected absences, an explicit `unadjudicated` outcome excluded from
   precision denominators, and per-violation / per-failure detail in the report. Additive and
   backward compatible: the frozen 1.1.0 manifest loads unchanged (sha256 unchanged) and the
   S8-11-10 metrics recompute identically from the same inputs.
2. **Sectioning-independent ground truth + production-parser seeding** (F3): ground truth may
   anchor an expectation to a unique text span (`anchor`) instead of a section ordinal; a dataset
   declares `sectioning: "fixed_lines_15"` (default — the 1.1.0 convention) or `"production"`
   (seed through the real `parse_txt`/`parse_docx`). Anchors resolve to whichever section
   contains them; an anchor split across sections is reported, never silently credited.
3. **Policy evaluation dataset** (F2; SPRINTS.md deliverable): a separate DRAFT manifest under
   `evaluation/mapping-policy/` (the frozen S8 dataset is not touched), synthetic policies only.
   Ships `verified:false`; the scored run is refused until the owner verifies it (human gate G2).
4. **OSCAL parameter rendering in framework text** (F4; backlog item 8): render insertion
   markers from the official parameter data using the SP 800-53 presentation convention
   (`[Assignment: organization-defined <label>]`, `[Selection (<how-many>): <choice>; <choice>]`),
   never inventing values; version identity bumps (framework-text/embedding preprocessing and
   prompt identity) so S8 results stay attributable. Owner-vetoable (PD-032).
5. **Policy sectioning characterisation** (F3): deterministic measurement, over the policy
   fixtures, of how the production parsers section policies (statements per section, headings
   split, anchors split). A heading-aware TXT section boundary is implemented **only if** the
   characterisation shows anchors split or multi-topic sections at a rate the spec's threshold
   names (§5, S9-05) — otherwise documented as not warranted.
6. **Policy evidence in the review UI** (SPRINTS.md Claude Code responsibility, "if needed"):
   show the artifact's classification on mapping candidates and allow filtering by it. Factual
   label only — no product-authored claim about what a policy proves.
7. **Close-out**: policy-specific deficiencies documented; OQ C-1 recommendation (does D-004 hold
   for V0.1?) with evidence; Sprint 9 report.

### 2.2 Explicit non-goals

- No separate policy engine, no Policy / Policy Statement entities (D-004 stands unless S9-07
  evidence says otherwise — and then it is a recommendation to the owner, not an implementation).
- No requirement/obligation extraction stage in Sprint 9 unless S9-05/S9-06 findings demonstrate
  that section-level mapping fails policies in a way extraction would fix; if so it is scoped as
  a proposal (directive §5: "where justified").
- No change to the frozen 1.1.0 dataset, its ground truth, or any threshold.
- No compliance determinations; candidates stay `needs_review`. A policy is never presented as
  proof of implementation.
- Prepared-backlog items not listed in §2.1 are allocated in §7, not built here.

## 3. Human-gated items (identified, never self-approved)

| Gate | What | Blocks | Preparatory work done by Sprint 9 |
|---|---|---|---|
| G1 | **Policy relationship semantics** (OQ C-5, new): how a policy's "shall" statement relates to (a) the family's `-1` *Policy and Procedures* control and (b) the operational control whose parameter it defines. Compliance interpretation → owner. | Verification of the policy dataset (G2); not engineering | Provisional labelling rule PD-033 (below) applied to the DRAFT ground truth, so the owner reviews concrete cases |
| G2 | **Policy dataset verification** (`verified:true` flip) | The scored policy run (S9-08) | Dataset, rationale per expectation, blind-audit packet |
| G3 | **Real policy documents** judged by the owner (SPRINTS.md human responsibility) | Exit criterion "useful candidates" on *real* policies | Synthetic evaluation + a run procedure the owner can execute locally on their own documents (no data leaves the box) |
| G4 | PD-032 (parameter rendering), PD-033 (provisional policy semantics) ratification | Nothing (reversible, owner-vetoable) | Decision entries with rationale |

**PD-033 provisional labelling rule (owner-vetoable; applied only to DRAFT ground truth):**
a policy statement that establishes an organisational requirement *addressing an identifiable
control requirement element* is labelled **SUPPORTS** for that element of the family's `-1`
control (policy content) and **REFERENCES** for the operational control it governs, unless the
text also contains direct implementation evidence (then the ratified §2 definitions apply as for
any artifact). An exception/waiver clause that contradicts an applicable requirement the same
document establishes is **CONFLICTS_WITH**. Rationale: the ratified SUPPORTS definition requires
direct evidence that the requirement element is *addressed*; a policy addresses the policy
element directly but only states intent for the operational element. Rejected alternative:
SUPPORTS for the operational control (would let intent count as implementation coverage, which
D-019/REFERENCES semantics forbid). This rule is exactly what G1 asks the owner to confirm.

## 4. Security-sensitive areas

- Framework-text rendering (S9-04) touches what the model is told is official text: render only
  from stored official parameter fields; markers with no parameter row stay verbatim and are
  counted; no product-authored wording inside the official-text block; provenance version bump.
- Dataset files are untrusted text: policy fixtures may include embedded instructions (one
  adversarial policy fixture is required); the loader stays strict (`extra="forbid"`, bounded).
- Evaluation report detail (S9-01) must not copy evidence text into reports beyond identifiers,
  locators and anchor hashes (reports are gitignored, but logs are not to carry evidence).
- No evidence, fixture text or findings to any external service; Jerry runs with the `cg` profile
  (no web tools, no remote MCP, push blocked).

## 5. Batches (execution order; one Jerry session for the whole sprint)

Each batch entry in `BATCH_JOBS.md` carries: id, objective, dependencies, allowed files,
required behaviour, non-goals, security requirements, acceptance criteria, test commands,
required evidence. Summary:

| Batch | Owner | Depends | Objective |
|---|---|---|---|
| S9-00 | Director | — | This spec, batches, status reconciliation, PD-032/033 + OQ C-4 entries |
| S9-01 | Jerry | S9-00 | Evaluation semantics: relationship-scoped absences, `unadjudicated`, per-violation/per-failure report detail (report schema v3, additive) |
| S9-02 | Jerry | S9-01 | Anchor-based ground truth + `sectioning` mode (fixed_lines_15 default / production) |
| S9-03 | Jerry (draft) + Director (blind audit) | S9-02 | Policy DRAFT dataset `evaluation/mapping-policy/` (≥6 policies incl. 1 DOCX-shaped, 1 adversarial, 1 exception-clause conflict, 1 reference-heavy program policy, 1 placeholder/TBD draft) |
| S9-04 | Jerry | S9-00 | OSCAL parameter rendering in framework text + version bumps (PD-032) |
| S9-05 | Jerry | S9-02, S9-03 | Policy sectioning characterisation (deterministic, no model). Threshold for building heading-aware TXT boundaries: ≥1 anchor split across sections **or** ≥25 % of policy sections spanning ≥3 top-level headings |
| S9-06 | Jerry | S9-05 | Conditional: heading-aware TXT sectioning (only if S9-05 meets the threshold; otherwise a recorded "not warranted" with numbers) |
| S9-07 | Jerry | S9-00 | Review UI: classification shown on mapping candidates + filter (Vitest + Playwright where the shell allows) |
| S9-08 | Director | G2 + S9-01..06 | Scored policy evaluation (only after owner verification); until then the DRAFT is not run for scores |
| S9-09 | Director | all | Close-out: policy deficiencies, OQ C-1 recommendation, docs, PR, merge |

Ordering note: GLM has one inference slot — Jerry batches run strictly sequentially in the one
Sprint 9 session; the director reviews batch N while Jerry starts batch N+1 only when files do
not overlap (S9-04 and S9-07 are file-disjoint from S9-01..03).

## 6. Acceptance criteria (sprint level)

1. S9-01..07 merged-quality: tests for every new behaviour; `scripts/validate` fast green; CI Gate
   green on the PR head; no test deleted or weakened; frozen 1.1.0 manifest sha256 unchanged.
2. The S8-11-10 metrics recompute identically under the S9-01 harness from the same report inputs
   (regression guard, asserted on a synthetic fixture, not by re-running the model).
3. Policy DRAFT dataset loads strictly, every expectation carries a rationale, every anchor is
   unique and resolves under both sectioning modes (or is reported as split).
4. Parameter rendering: every insertion marker in the pinned catalog either renders from its
   parameter row or is counted as unresolved; rendered text is reproducible and versioned.
5. Exit criterion (SPRINTS.md) is claimed only to the extent evidence supports it: on synthetic
   policies after G2; on real policies only after G3. Otherwise recorded as open with what remains.

## 7. Allocation of the remaining prepared backlog (proposal, owner-vetoable)

| Backlog item (SPRINTS.md Sprint 9 list) | Proposed home | Why |
|---|---|---|
| 1 Dual-polarity evidence representation | Sprint 10 (analyst review) | Touches persistence/API/UI decisions the review system owns |
| 4 Expanded + held-out datasets (general) | Sprint 14 (evaluation harness) | Harness sprint; Sprint 9 adds the policy set only |
| 5 Semantic prompt-injection resistance | Sprint 13 (security hardening) | Security sprint; Sprint 9 keeps one adversarial policy fixture |
| 6 Evidence provenance + temporal validity | Sprint 12 (gap analysis) | Currency of evidence feeds coverage/gap signals |
| 7 Assessment-objective coverage | Sprint 12 | Objective-level coverage is a gap-analysis concern |
| 9 Cross-section / cross-artifact reasoning | Sprint 11 (knowledge graph) | Graph relationships are the natural substrate; cross-artifact contradiction (policy says X, export shows not-X) is OQ C-4 — owner scope decision, not retrofitted into the per-section pipeline (D-014) |
| 10 Tier benchmarks + inference performance | Sprint 14 / 16 | Needs clean hardware runs (owner hardware for 32/288 GB) |
| 2, 3, 8 | **Sprint 9** (S9-01, S9-04) | Required to evaluate policies honestly |

## 8. Session and tooling

- One Jerry (opencode + local GLM) session for Sprint 9 (owner rule 2026-12-08), profile `cg`
  (no web, no remote MCP, git push blocked); the director pushes, opens PRs and merges.
- Skills relevant to this sprint (Jerry selects via `skill-router`): `python-testing-patterns`,
  `hypothesis` (anchor resolution properties), `sqlite-integrity`, `llm-evaluation`,
  `local-ai-privacy-guard`, `sp-verification-before-completion`.

## 8. Close-out report (director, 2026-12-08)

### What landed (branch `claude/sprint-9-policy-to-control-mapping`)

| Batch | Commit | Result |
|---|---|---|
| S9-01 (+01b) | `a6704d4` | Harness semantics: relationship-scoped absences, `unadjudicated` rows, report schema v3. Review found a pre-existing S8-10 defect (cross-artifact pooling in the §10.4 metrics) → fixed per artifact; Sprint-8 baseline re-measured (PD-034) |
| S9-02 | `fb50469` | Anchor-based ground truth (unique 12–300-char spans) + `sectioning: production` mode using the real parsers; split anchors reported |
| — | `f603e6b` | `.gitattributes` `evaluation/** -text`: frozen datasets byte-identical on Windows checkouts (test unchanged) |
| S9-03 (+03b/c) | `2b4eafe` | Policy DRAFT dataset `evaluation/mapping-policy/` (5 TXT + 1 DOCX, 1 adversarial; 33 mappings / 3 absences / 4 unadjudicated; rationale on every row; 29 rows tagged PD-033); `verified:false` |
| S9-05 | `60bcf4b` | Characterisation: 53.8 % of production policy sections spanned ≥3 top-level headings (threshold 25 %) → S9-06 |
| S9-06 | `ce91727` | Heading-aware TXT sectioning (≥3 top-level headings; otherwise byte-identical legacy mode); `cg-parsers/2`, `sprint9-heading-aware-v1`. Policy DRAFT: 13 → 46 sections, ≥3-heading sections 53.8 % → 0 % |
| S9-04 | `7591857` | OSCAL parameter rendering from official label/choices only (PD-032); pinned catalog 0 raw markers left / 0 unresolved; prompt + embedding preprocessing versions 2 → 3 |
| S9-07 | this close-out commit | Review UI: factual classification badge + "Evidence type" filter on mapping candidates |

### Acceptance criteria (§6)

1. Met on the dev box: `scripts/validate` fast EXIT 0 (pytest 1728 passed / 49 skipped, Vitest 120/120); no test deleted or weakened; frozen 1.1.0 manifest `7121861a…` unchanged. CI Gate on the PR head is the merge gate.
2. Met for what it guards: `test_mapping_eval_semantics.py` recomputes every shared metric identically on a synthetic fixture. Multi-artifact inputs differ by design — that is the PD-034 pooling fix, not a regression.
3. Met: the DRAFT loads strictly, every expectation has a rationale, every anchor resolves under both sectioning modes, 0 split anchors (before and after S9-06).
4. Met: every insertion marker renders or is counted; rendering is deterministic and versioned.
5. **Not claimed.** SPRINTS.md's exit criterion ("useful candidates for policy documents") has no scored evidence yet: the synthetic policy run waits on G2, real policies on G3.

### Policy-specific deficiencies (open, with owner or sprint)

- **D1 — the pipeline still ignores classification.** Policies get the same retrieval and prompt as any evidence (F1). Deliberate: what a policy should be scored against is C-5. Owner (G1).
- **D2 — policy relationship labels are provisional** (PD-033, C-5). Owner (G1).
- **D3 — no scored policy measurement** (S9-08 blocked on G2) **and no real-policy judgment** (G3). Owner.
- **D4 — heading detection is narrow by design:** numbered `N. Title` and markdown `#`/`##` in TXT only. Roman numerals, "Section A:" and ALL-CAPS headings (excluded — log lines would trip them) fall back to 4,000-char paragraph sections. PDF sectioning was not changed in Sprint 9. Candidate for Sprint 14 dataset work once real policy formats are known (G3).
- **D5 — single-choice `[Selection: …]` rendering is provisional** (PD-032, 36 catalog params). Owner (G4).
- **D6 — the corrected Sprint-8 baseline (PD-034) was measured on prompt/embedding preprocessing v2.** S9-04 moved both to v3, so that baseline is not reproducible on current code; it stays attributable through its recorded identity. An informational re-measure on the frozen 1.1.0 dataset under v3 is still to do (one sample; not a gate): started at session end 2026-12-08, stopped by the director before completion, no results — re-run next session.
- Cross-artifact contradiction (C-4) → Sprint 11; dual polarity → Sprint 10; temporal validity and assessment objectives → Sprint 12 (§7).

### OQ C-1

Recommendation recorded in `OPEN_QUESTIONS.md`: keep D-004's deferral (policy = Artifact + classification). Owner decides.

### Owner gates carried forward (none blocks Sprint 10)

G1 C-5/PD-033 · G2 policy dataset verification → S9-08 · G3 real-policy judgment · G4 PD-032/PD-033 ratification · PD-029/031/034 ratification · Q10 · tier benchmarks · S5+S6 UI acceptance · PAT rotation (high priority).
