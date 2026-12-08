# ControlGauge — Open Questions

Status: Sprint 0. These require human product-owner judgment and were deliberately **not**
answered by invented behavior during Sprint 0. Agents should not silently resolve these — surface
them again if blocked by one, and check here before assuming an answer.

Update this file as questions are resolved (move to `docs/DECISIONS.md` as an ADR, or note the
resolution inline and mark Resolved) or as new ones surface during implementation.

## Product

- P-1: Should V0.1 support NIST baseline selection (Low/Moderate/High) or a control subset at
  assessment creation, or is every control always in scope? (`USER_FLOWS.md` §4)
  *Sprint 2 (owner, PD-006): baseline-selection UI deferred; Sprint 2 assessments have no
  explicit scope. The question itself stays open.*
- P-2: Can assessments be cloned/templated in V0.1, or is each assessment created from scratch?
  (`USER_FLOWS.md` §4) *Sprint 2 (owner, PD-006): cloning deferred; each assessment is created
  from scratch. The question itself stays open.*
- P-3: What is the actual target list of "recommended" GGUF models for the initial catalog, and
  who curates/maintains it over time? (`MODEL_RUNTIME.md` §3, `SPRINTS.md` Sprint 6)
  *Resolved 2026-11-22 (owner, PD-026): initial catalog = Qwen2.5-Instruct 1.5B/7B/14B Q4_K_M
  tiers + nomic-embed-text-v1.5 Q4_K_M from official HF repos — a convenience baseline, not a
  capability ceiling; curation/maintenance rides the in-repo versioned manifest per release, and a
  separate user-managed registry accepts arbitrary compatible models.*

## Compliance

- C-1: Is a "policy" ever going to need to be a first-class entity distinct from a generic
  Artifact in V0.1, or does `DECISIONS.md` D-004's deferral hold for the full V0.1 scope? Revisit
  after real policy documents are tested in Sprint 9.
  **Director recommendation (Sprint 9 close-out, 2026-12-08 — not a resolution):** keep D-004's
  deferral for V0.1 — a policy stays an Artifact with `classification = "policy"`. Evidence: every
  Sprint 9 change worked without a policy entity — heading-aware sectioning keys on document
  structure, not type (S9-06); the review UI tells policies apart through the existing
  classification field (S9-07); provisional policy labelling (PD-033) is a per-candidate
  relationship choice, not an entity property. What would reopen it: an answer to C-5 that needs
  policy lifecycle data (approval date, owner, review cycle, supersession) — that belongs with
  evidence currency in Sprint 12 and would start as artifact metadata. Caveat: no real policy
  document has been tested yet (G3), so the question's own trigger is still unmet.
- C-2: Does gap analysis need to account for NIST baseline/applicability (tying back to P-1), or
  does V0.1 gap analysis naively assume every framework control is in scope? (`USER_FLOWS.md` §11,
  `SPRINTS.md` Sprint 12)
- C-3: What is the authoritative source for NIST SP 800-53 Rev. 5 control text to be loaded in
  Sprint 3, and are there licensing/attribution requirements to satisfy? (`SPRINTS.md` Sprint 3)
  **Resolved (owner, 2026-11-02, PD-012):** `usnistgov/oscal-content` release v1.5.0 (NIST SP
  800-53 Release 5.2.0, OSCAL JSON); public domain in the US, CC0 1.0 worldwide. Preserve NIST
  attribution, license notice, upstream version, source URL, tag/commit and file hash; do not
  imply NIST endorsement.
- C-4: Is cross-artifact contradiction analysis (e.g. "a policy claims MFA is required but a
  separate technical export shows accounts without MFA") a real V0.1-or-soon-after product
  requirement, given it's a genuinely valuable compliance use case? An architectural review found
  the Sprint 8 pipeline design (per-artifact-section evaluation, no cross-artifact prompt
  concatenation) does not support it, and `CONFLICTS_WITH` was narrowed to a single-section
  comparison against a control's stated requirement (`DECISIONS.md` D-014). If cross-artifact
  contradiction is wanted, it needs its own scoped design (a second retrieval/evaluation pass
  comparing artifacts pairwise or via a shared summary layer) — not something to retrofit silently
  into the existing per-section pipeline. (`COMPLIANCE_MODEL.md` §3, `AI_PIPELINE.md` §12)
- C-5: How does a policy's "shall" statement relate to controls? (a) The control family's `-1`
  *Policy and Procedures* control, and (b) the operational control whose requirement or
  organization-defined parameter the statement governs (e.g. "accounts unused for 90 days are
  disabled" vs AC-2(3)). Raised by Sprint 9 (`docs/planning/S9_SPEC.md` §3 G1). Provisional
  labelling rule for DRAFT ground truth only: PD-033 (SUPPORTS for the `-1` policy element,
  REFERENCES for the governed operational control unless the text also carries direct
  implementation evidence). Owner confirmation required before the policy dataset is verified.

## UX

- U-1: What is the exact first-launch privacy disclosure copy and flow, and is it skippable on
  return visits? (`USER_FLOWS.md` §1)
- U-2: How often should hardware re-detection run automatically, if at all, versus only on
  explicit user request? (`USER_FLOWS.md` §2)
- U-3: Can an analyst edit a Mapping Candidate's relationship type/confidence, or only
  approve/reject the AI's characterization as-is? (`USER_FLOWS.md` §8)
- U-4: Is bulk approve/reject required for V0.1, given potentially large numbers of candidates
  per assessment? (`USER_FLOWS.md` §8)
- U-5: What graph rendering library/approach should be used, and what are acceptable performance
  targets (node count, interaction latency)? (`USER_FLOWS.md` §10, `SPRINTS.md` Sprint 11)
- U-6: What deletion/retention semantics are expected for assessments and evidence — hard delete,
  soft delete, or a retention window — given the audit-trail requirements elsewhere in the
  product? (`USER_FLOWS.md` §5, `SECURITY.md` T-17)
- U-7: V0.1 no longer computes an automatic "evidence sufficiency" verdict at all — it reports
  independent factual Coverage Signals instead (`DECISIONS.md` D-019, `COMPLIANCE_MODEL.md`
  "Coverage Signals"), so there is no computed field left to override. The open question is now:
  should V0.1 (or a near-term follow-up) add an explicit, human-authored "this control is
  adequately addressed" decision — with its own rationale and append-only history, analogous to an
  Analyst Decision — or is showing the raw signals (support/partial/conflict/references/pending/
  incomplete) and leaving any holistic judgment entirely outside the tool sufficient for V0.1? Such
  a decision would need its own audit trail if added, so it's worth a deliberate product call rather
  than adding it opportunistically.

## Architecture

- A-1: **Resolved by D-018/D-025:** the child binds loopback port 0 and reports the bound port over
  private inherited pipes/handles. Startup verifies the endpoint before delivering the session
  token over that channel and releasing it to the frontend. S1-04/S1-09 validate the Windows
  implementation; fixed-vs-dynamic allocation and environment-variable IPC are no longer open.
- A-2: Where are models and the SQLite database stored on disk, and is either path
  user-configurable? (`USER_FLOWS.md` §3, §12)
  **Partially resolved (owner, 2026-11-02, `planning/DECISION_LOG.md` PD-006):** the SQLite
  database lives in the OS per-user, machine-local app-data directory
  (`%LOCALAPPDATA%\ControlGauge` on Windows; see `service/README.md`). A user-configurable path is
  deferred. Model storage location remains open (Sprint 5).
- A-3: What is the packaging strategy for bundling the Python runtime inside the Tauri app for
  distribution (Sprint 16), and does the chosen approach affect earlier sprints' assumptions?
  Flagged as the top technical risk in `DECISIONS.md` D-001. The Sprint 1 spike
  (`SPRINT_1_BACKLOG.md` S1-09, `PACKAGING.md`) validated a PyInstaller `--onedir` service in an
  NSIS installer on a clean Windows machine, but the final production packaging approach is still
  an open Sprint 16 decision.
- A-4: Should the local frontend↔service IPC transport eventually move from TCP-over-loopback to
  an OS-native local transport (named pipe on Windows, Unix domain socket elsewhere) for stronger
  isolation than a shared-secret token over HTTP, or is TCP-over-loopback plus the shared-secret
  token (`DECISIONS.md` D-009) sufficient for V0.1? The shared-secret approach was chosen as the
  minimal fix that closes the authentication gap without a bigger transport change; revisit if a
  future security review finds it insufficient.
- A-5: Should the Framework → Control hierarchy be generalized beyond the current "Family is
  optional, one level" fix (`DECISIONS.md` D-016) to support arbitrary-depth nested control
  groupings, once a second framework's real data is available to inform the actual shape needed?
  Deliberately not attempted in V0.1 with only one framework implemented — designing a general
  hierarchy against a single example risks guessing wrong.
- A-6: Should user-registered external endpoints (`model_endpoint` table, Sprint 6) ever support
  authentication, and if so where are those credentials stored? V0.1 deliberately registers
  unauthenticated loopback endpoints only — the table has **no credential column** (fail-closed:
  an endpoint requiring Bearer auth simply fails its health probe with `auth_rejected`), and the
  service's own model-server credential (`DECISIONS.md` D-017) is per-launch and never persisted.
  Persisting user-supplied endpoint credentials would introduce the first long-lived secret in
  the database and needs a deliberate design (keychain integration vs encrypted-at-rest column vs
  never storing them) before any UI offers it. Owner decision; not invented in Sprint 6.

## AI

- AI-1: What retrieval top-N and any confidence/similarity thresholds should Sprint 8 start with,
  and how will they be tuned? (`AI_PIPELINE.md` §5)
- AI-2: Should classification (`AI_PIPELINE.md` §4) be LLM-based, a lighter heuristic/rules
  classifier, or a small dedicated local classifier model? Affects Sprint 7 scope and possibly
  requires its own small model.
  **Resolved (owner, 2026-11-30, PD-028):** LLM-based via the existing llama.cpp runtime —
  model-agnostic, evidence-based (cited document content, not filenames), explicit
  unknown/needs-review outcome, strict separation from control assessment, deterministic
  taxonomy validation with fail-closed rejection, full audit record. Test set: coordinator
  drafts ~20–30 pre-labeled artifacts; owner verifies labels before acceptance criteria pin.
- AI-3: What is the required/target evaluation methodology and quality bar for Sprint 14's
  evaluation harness, given no existing benchmark? Who creates the hand-labeled evaluation set?

## Security

- S-1: Which mechanism will satisfy D-022's required parser permission and resource restrictions
  against T-01/T-02/T-03, and what are its performance/complexity tradeoffs? The required properties
  are fixed; only mechanism selection remains open. Decide and demonstrate it in Sprint 4 (D-010).
  **Resolved (owner, 2026-11-05, PD-016):** per-parse less-privileged AppContainer in a Job
  Object, demonstrated by the Sprint 4 containment harness (`DECISIONS.md` D-027).
- S-2: What are the concrete maximum file size and file count limits for evidence upload? (T-04)
  **Resolved (owner, 2026-11-05, PD-016):** 50 MB per file; 50 files per upload batch; 1,000
  artifacts and 2 GB per assessment; DOCX inflated size 200 MB total, ratio 100:1, 10,000 zip
  entries; 2,000 PDF pages; 200,000 CSV rows and 500 columns; 10 MB extracted text per file;
  worker 1 GB memory, 60 s CPU, 120 s wall clock. Source of truth:
  `service/src/controlgauge_service/evidence/limits.py`.
- S-3: Is at-rest encryption of the SQLite database required for V0.1 given the sensitivity of
  the data it may contain, or explicitly deferred with that risk accepted for V0.1? (T-12)
- S-4: What is the exact model checksum/manifest verification mechanism, and who maintains and
  hosts the pinned model catalog referenced in `MODEL_RUNTIME.md` §3/§6? (T-08)
  *Resolved 2026-11-22 (owner, PD-026): official Hugging Face pinned to exact revisions with
  approved per-file SHA-256s, fail-closed verification, explicit user approval, provenance/license
  recorded; external imports (local files / direct URLs) with user-supplied expected checksums and
  a clear curated-vs-user-managed distinction; no self-hosted distribution for V0.1.*
- S-5: Is dependency/SCA (software composition analysis) scanning required in CI for V0.1? (T-13)

---

When a question is resolved, update the relevant doc(s) it's cross-referenced from, remove or
mark it Resolved here, and add an ADR to `docs/DECISIONS.md` if the resolution is architecturally
significant.
