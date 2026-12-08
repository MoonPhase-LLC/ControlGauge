# ControlGauge — Proposed Data Model

Status: Sprint 0 draft. Proposes an initial schema shape for discussion; **no migrations are
created in Sprint 0**. Implementation (Sprint 2) should treat this as a strong starting point,
subject to the usual migration discipline once real migrations exist (`AGENT_INSTRUCTIONS.md`
rule 8).

## 1. Entity-Relationship Diagram

```mermaid
erDiagram
    FRAMEWORK ||--o{ CONTROL_FAMILY : contains
    FRAMEWORK ||--o{ CONTROL : "contains (ungrouped)"
    CONTROL_FAMILY ||--o{ CONTROL : contains
    CONTROL ||--o{ CONTROL_ENHANCEMENT : has
    FRAMEWORK ||--o{ ASSESSMENT : "used by"
    ASSESSMENT ||--o{ ARTIFACT : contains
    ASSESSMENT ||--o{ ASSESSMENT_CONTROL_SCOPE : "scopes"
    CONTROL ||--o{ ASSESSMENT_CONTROL_SCOPE : "in scope of"
    ARTIFACT ||--o{ ARTIFACT_SECTION : "chunked into"
    ARTIFACT ||--o{ ANALYSIS_RUN : "analyzed by"
    ANALYSIS_RUN ||--o{ ANALYSIS_RUN_SECTION_RESULT : "records outcome per"
    ARTIFACT_SECTION ||--o{ ANALYSIS_RUN_SECTION_RESULT : "outcome recorded in"
    ANALYSIS_RUN }o--o| ANALYSIS_RUN : "superseded by"
    ANALYSIS_RUN ||--o{ MAPPING_CANDIDATE : produces
    ARTIFACT_SECTION ||--o{ MAPPING_CANDIDATE_SECTION : "cited via"
    MAPPING_CANDIDATE ||--o{ MAPPING_CANDIDATE_SECTION : cites
    CONTROL ||--o{ MAPPING_CANDIDATE : "target of"
    CONTROL_ENHANCEMENT ||--o{ MAPPING_CANDIDATE : "target of"
    MAPPING_CANDIDATE ||--o{ ANALYST_DECISION : "decided by"

    FRAMEWORK {
        string id PK
        string name
        string version
        string source_reference
    }
    CONTROL_FAMILY {
        string id PK
        string framework_id FK
        string identifier
        string name
    }
    CONTROL {
        string id PK
        string framework_id FK
        string family_id FK "nullable — Control may attach directly to Framework"
        string identifier
        string title
        text official_text
    }
    CONTROL_ENHANCEMENT {
        string id PK
        string control_id FK
        string identifier
        string title
        text official_text
    }
    ASSESSMENT {
        string id PK
        string framework_id FK
        string name
        string description
        datetime created_at
    }
    ASSESSMENT_CONTROL_SCOPE {
        string assessment_id FK
        string control_id FK
        string enhancement_id FK "nullable"
    }
    ARTIFACT {
        string id PK
        string assessment_id FK
        string filename
        string sha256_hash
        string mime_type
        string classification
        string classification_source
        string parse_status
        datetime uploaded_at
    }
    ARTIFACT_SECTION {
        string id PK
        string artifact_id FK
        int sequence_index
        text content
        string locator
    }
    ANALYSIS_RUN {
        string id PK
        string artifact_id FK
        string status "queued|running|succeeded|partially_succeeded|failed|cancelled|interrupted"
        string stop_reason "nullable, sanitized run-level stop category"
        string superseded_by_analysis_run_id FK "nullable, self-referencing"
        string model_provider
        string model_identifier
        string model_version
        string model_digest
        string embedding_model_identifier
        string embedding_model_version
        string embedding_model_digest
        int embedding_dimensions
        string embedding_normalization
        string embedding_similarity_metric
        string embedding_config_version
        string framework_id FK
        string framework_version
        string parser_version
        string chunker_version
        string prompt_template_version
        text inference_settings
        datetime started_at
        datetime completed_at
    }
    ANALYSIS_RUN_SECTION_RESULT {
        string id PK
        string analysis_run_id FK
        string artifact_section_id FK
        string outcome "pending|running|no_candidates_retrieved|evaluated_no_mappings|evaluated_with_mappings|failed"
        string failure_category "nullable, sanitized"
        int attempt_count
        datetime started_at
        datetime completed_at
    }
    MAPPING_CANDIDATE {
        string id PK
        string artifact_id FK
        string analysis_run_id FK "nullable — required when source=ai"
        string source
        string control_id FK
        string enhancement_id FK
        string relationship_type
        float confidence
        text reasoning_summary
        string retrieval_method
        datetime created_at
    }
    MAPPING_CANDIDATE_SECTION {
        string mapping_candidate_id FK
        string artifact_section_id FK
    }
    ANALYST_DECISION {
        string id PK
        string mapping_candidate_id FK
        int revision "monotonic per mapping_candidate_id; authoritative ordering"
        string status
        string decided_by
        text notes
        datetime decided_at
    }
```

Note: `MAPPING_CANDIDATE_SECTION` is the join table for the many-to-many between a Mapping
Candidate and the Artifact Sections it cites (a candidate may cite more than one section).

## 2. Entity Notes

### framework / control_family / control / control_enhancement
Loaded from `/frameworks/<id>/` data files (see `ARCHITECTURE.md` §8), not user-editable through
the app in V0.1. `identifier` is the framework-native identifier (e.g. `AC-2`); `id` is an
internal surrogate key so the schema never assumes identifier format. `official_text` is verbatim
framework language — never modified by the app or by AI. `control.family_id` is **nullable**: a
Control may belong to a Control Family or attach directly to its Framework via the denormalized
`control.framework_id` (`DECISIONS.md` D-016) — this keeps the schema from forcing a future
framework without family-level grouping into NIST's two-level shape. When `family_id` is set, its
`control_family.framework_id` must match `control.framework_id` (application-layer check; a
composite FK is the stricter option if SQLite's support for it is acceptable).

### assessment / assessment_control_scope
`assessment` is the top-level container. `framework_id` fixed to NIST 800-53 Rev. 5 in V0.1 (single
row in `framework` table), but the FK exists so the schema doesn't need to change when a second
framework is added. `assessment_control_scope` is normally **empty** in V0.1 (implicit "all
controls in the assessment's framework are in scope"); explicit rows only exist if/when
`OPEN_QUESTIONS.md` P-1 is resolved to allow baseline/subset selection at assessment creation. Gap
computation (`COMPLIANCE_MODEL.md` §2 "Finding / Gap") must check this table when rows exist for an
assessment and fall back to "every control in the framework" when they don't, rather than assuming
one mode unconditionally.

### artifact
`sha256_hash` is unique-checked within an assessment to support duplicate detection
(`USER_FLOWS.md` §5). `classification` is nullable until classification runs; `classification_source`
(`ai` vs. `analyst`) records whether the current value is AI-assigned or analyst-corrected.
`parse_status`: `pending` / `parsing` / `parsed` / `partial` / `empty` / `unsupported_format` /
`failed` — see "Extraction Outcomes" below (this expands the original four-value set, which had no
way to represent a file that parsed but yielded no usable text, a partially-successful extraction
with some sections recovered, or a file whose format isn't actually supported despite passing the
initial upload filter).

### analysis_run
One row per analysis attempt against an artifact (`COMPLIANCE_MODEL.md` "AnalysisRun",
`DECISIONS.md` D-012/D-013, revised by D-020/D-021/D-023). `status` is a pure execution-progress
value — `queued` / `running` / `succeeded` / `partially_succeeded` / `failed` / `cancelled` /
`interrupted` — persisted coordinator state (D-025). Creation atomically inserts the queued run
and a `pending` section-result row for every intended section; the set is nonempty and immutable.
Completion is calculated against that full set. `stop_reason` records sanitized run-level failures
or stop events; queued/running/cancelled/interrupted cannot be inferred from terminal section results.
`superseded_by_analysis_run_id` is a **separate**, nullable self-referencing FK recording an
explicit replacement relationship; it is never inferred from a rerun simply having started, and a
`failed`/`cancelled` replacement must never populate it on the prior run. Carries the immutable
configuration-identity fields (generation model + embedding model identities, framework/parser/
chunker/prompt versions — D-023 requires the embedding model's identity and index configuration be
recorded separately from the generation model's) so they aren't duplicated per `mapping_candidate`
row. A later run against the same artifact does not delete or mutate an earlier run's rows — the
mapping candidates an earlier run produced remain queryable for audit purposes regardless of
supersession, and still count toward current coverage unless an analyst explicitly reconsiders them
(`COMPLIANCE_MODEL.md` §2 "Finding / Gap" — older-analysis handling).

### analysis_run_section_result
One row per (`analysis_run_id`, `artifact_section_id`) recording that section's own evaluation
outcome within the run (D-020/D-025): `pending` / `running` / `no_candidates_retrieved` /
`evaluated_no_mappings` / `evaluated_with_mappings` / `failed`, a sanitized `failure_category`,
`attempt_count`, and timing. Rows are created for all intended sections before work starts, not
only for attempted sections. Their section IDs/content remain immutable for the run; re-chunking
creates new section rows without replacing historical citations. The coordinator persists run
transitions in transactions using these results and explicit lifecycle events, following
`COMPLIANCE_MODEL.md`'s completion rules. Candidate writes and their completed section result must
commit together; unfinished rows remain visible after a stop. A run cannot succeed while any
intended row is pending/running/failed. Explicit cancellation/interruption takes precedence over
success-count aggregation; queued runs remain queued until started or cancelled.

### artifact_section
`locator` is a human-meaningful pointer back into the source document (e.g. page number, heading
path, CSV row range) so the review UI can show "where in the document" beyond just the id.

### mapping_candidate
Immutable once created (`COMPLIANCE_MODEL.md` §4). `source`: `ai` or `analyst_manual`
(`DECISIONS.md` D-015). When `source = ai`, `analysis_run_id` is required, its `artifact_id` must
match this row's own `artifact_id` (`COMPLIANCE_MODEL.md` §8 invariant 2), and provenance fields
(`model_*`, framework/parser/prompt versions) live on the referenced `analysis_run`, not duplicated
here. When `source = analyst_manual`, `analysis_run_id`, `confidence`, and `retrieval_method` are
null — there is no run or model behind a manually-created mapping. Re-running analysis on an
artifact creates a new `analysis_run` and new `mapping_candidate` rows rather than mutating old
ones — old candidates remain for audit trail even if their run is later explicitly superseded via
`analysis_run.superseded_by_analysis_run_id` (`DECISIONS.md` D-021). A new candidate never inherits
an approval from an older run's analogous candidate — it always starts `needs_review`.

### analyst_decision
Deterministically append-only: rows are only ever inserted, never updated or deleted. Current
status for a mapping candidate = the decision row with the **highest `revision`** for that
`mapping_candidate_id` — `revision` is a monotonically increasing integer assigned inside the write
transaction, with a uniqueness constraint on (`mapping_candidate_id`, `revision`); ordering is never
by `decided_at`, since wall-clock timestamps can collide or move backward across clock changes
(`DECISIONS.md` D-024). A write is expected to state the revision it's extending; a write against a
stale expected-revision is rejected (optimistic concurrency), so two concurrent decision submissions
on the same candidate cannot silently overwrite each other. `decided_at` remains as descriptive
audit metadata only. `decided_by` is a stable **local, unverified** identity — in V0.1 single-user,
likely a fixed local placeholder value, explicitly documented as carrying no real authentication
assurance; revisit if multi-user is ever built.

## 3. Extraction Outcomes

`artifact.parse_status` values and their meaning (addresses the gap where the original four-value
set couldn't distinguish these outcomes):

- `pending` — uploaded, not yet parsed.
- `parsing` — in progress.
- `parsed` — text extraction fully succeeded.
- `partial` — extraction succeeded for some but not all of the document (e.g. some pages/sections
  failed within otherwise-usable limits); the artifact is still analyzable on its recovered
  sections, and the partial-extraction condition must be visible to the user, not silently hidden.
- `empty` — parsing succeeded mechanically but produced no extractable text (e.g. a scanned-image
  PDF with no OCR in V0.1's scope, or a genuinely empty file) — a valid, non-error outcome distinct
  from `failed`, but one that means no analysis can run on this artifact until content exists.
- `unsupported_format` — the file passed initial upload filtering (extension/MIME sniff) but the
  parser determined it cannot actually process the content (e.g. a corrupted container, or a format
  variant outside what the chosen library supports) — distinct from `failed`, which implies the
  parser attempted and errored, versus this, which means parsing was never meaningfully attempted.
- `failed` — parsing was attempted and errored (crash, timeout, resource-limit exceeded, corruption
  the parser couldn't recover from).

## 4. Deliberately Not Modeled in V0.1 (see `COMPLIANCE_MODEL.md`)

- `policy` / `policy_statement` as first-class tables — deferred; "policy" is an `artifact`
  classification value in V0.1. No policy versioning/lifecycle/authoring subsystem.
- A separate `finding` / `gap` table — computed at query time from `control` + `mapping_candidate`
  + `analyst_decision` (+ `assessment_control_scope` where present), not persisted. See
  `COMPLIANCE_MODEL.md` §2 "derived view vs. future Finding" for why this is deliberately not a
  persisted entity in V0.1.
- Any table representing "this control is compliant" — no such concept exists in this model.
- Arbitrary-depth nested control grouping — `control_family` is one optional level, not a
  general recursive hierarchy (`DECISIONS.md` D-016, `OPEN_QUESTIONS.md` A-5).

## 5. Constraints and Indexes (starting points)

- `artifact.assessment_id` + `artifact.sha256_hash`: unique index (duplicate detection scope is
  per-assessment, not global — cross-assessment duplicate detection is out of scope for V0.1 and
  would risk the cross-assessment contamination concern in `SECURITY.md` T-16).
- `mapping_candidate.artifact_id`, `mapping_candidate.control_id`: indexed — both "mappings for
  this artifact" and "mappings for this control" are core query paths (artifact review and control
  review screens respectively).
- `mapping_candidate.analysis_run_id`: indexed; nullable, required when `source = 'ai'` (enforce via
  a `CHECK` constraint: `source = 'ai' AND analysis_run_id IS NOT NULL` OR
  `source = 'analyst_manual' AND analysis_run_id IS NULL`).
- `analysis_run.artifact_id`: indexed — "all analysis attempts for this artifact," including
  superseded ones, is a core provenance/audit query.
- `analysis_run.superseded_by_analysis_run_id`: indexed; nullable self-referencing FK, set only by
  an explicit action (`DECISIONS.md` D-021), never implied by a rerun merely starting.
- `analysis_run_section_result`: unique index on (`analysis_run_id`, `artifact_section_id`);
  each section belongs to the run's artifact. The rows snapshot all intended work at run creation.
- `analysis_run.superseded_by_analysis_run_id`: when set, references a completed replacement for
  the same artifact, never itself; cycles are rejected by walking the replacement chain inside the
  write transaction. Only `succeeded` or explicitly selected `partially_succeeded` replacements
  are allowed. These are separately enforced invariants, not properties of a plain self-FK.
- `analyst_decision`: unique index on (`mapping_candidate_id`, `revision`); current status is the
  row with the max `revision` per candidate, not the max `decided_at` (`DECISIONS.md` D-024).
  Writes should be guarded by an expected-revision check (optimistic concurrency) at the application
  layer, since SQLite has no native "compare-and-swap on next sequence value" primitive.
- Foreign keys enforced (SQLite `PRAGMA foreign_keys = ON`) on every connection — not assumed
  enabled by default. This includes `artifact.assessment_id` → `assessment.id`, which prevents an
  artifact from referencing a nonexistent/wrong assessment row.
- **Individual foreign keys do not by themselves compose into full isolation** (`DECISIONS.md`
  D-024) — the following are explicit, separately-enforced invariants, not assumptions that FKs
  alone provide them:
  - **Cross-framework invariant** (`COMPLIANCE_MODEL.md` §8 invariant 2): `mapping_candidate.
    control_id`'s framework must match `mapping_candidate.artifact_id`'s `assessment.framework_id`.
    Spans two separate FK chains, so enforce via a `CHECK`/trigger comparing denormalized
    `framework_id` columns, or an application-layer invariant enforced at write time in every code
    path that creates a `mapping_candidate` — not an assumption that "of course they'll always
    match," since a second framework is explicitly planned future work.
  - **Section-ownership invariant**: every `mapping_candidate_section.artifact_section_id` must
    belong to the same `artifact_id` as the `mapping_candidate_section.mapping_candidate_id`'s own
    `artifact_id` — a plain FK on each column doesn't prevent citing a section from a *different*
    artifact than the one the candidate is about.
  - **Run-ownership invariant**: for `source = 'ai'` rows, `mapping_candidate.analysis_run_id`'s
    `artifact_id` must match `mapping_candidate.artifact_id`.
  - **Enhancement-ownership invariant**: `mapping_candidate.enhancement_id`, when set, must belong
    to `mapping_candidate.control_id`.
  - **Scope-framework invariant**: `assessment_control_scope` entries must belong to the
    assessment's own framework.
  - **Citation uniqueness**: unique index on (`mapping_candidate_id`, `artifact_section_id`) in
    `mapping_candidate_section` — no duplicate citation of the same section by the same candidate.
  - `control.family_id`, when non-null, must reference a `control_family` whose `framework_id`
    matches `control.framework_id` — same cross-chain caveat.

## 6. Migrations

None created in Sprint 0, per instructions. Once implementation begins, schema changes must go
through versioned migrations (e.g. Alembic, given SQLAlchemy) — no ad hoc schema edits against a
running local database, since assessment data must survive app upgrades.

Sprint 2 implemented this: `service/src/controlgauge_service/migrations/` (Alembic), applied
automatically at service startup (`service/README.md` "Local database").

## 7. Sprint 2 implementation notes and deviations (approved by owner 2026-11-02, PD-010)

Implemented in Sprint 2 (migration `0002_framework_assessment`): `framework`, `control_family`,
`control`, `control_enhancement`, `assessment`. Not yet created: `assessment_control_scope`
(P-1 deferred, PD-006; its absence equals the documented "implicit all controls" default) and
all evidence/analysis/mapping/decision tables (Sprints 4, 8, 10).

Additions beyond the ERD above — constraints only, no new concepts:

- **Uniqueness:** `framework(name, version)`, `control_family(framework_id, identifier)`,
  `control(framework_id, identifier)`, `control_enhancement(control_id, identifier)`.
- **Family/framework consistency:** implemented as the composite foreign key that §2 names as
  the stricter option: `control(family_id, framework_id)` → `control_family(id, framework_id)`.
  A NULL `family_id` leaves it unenforced (SQLite MATCH SIMPLE), which is the "ungrouped" case.
- **Nullability:** `official_text` is nullable on `control`/`control_enhancement` (e.g. withdrawn
  controls; the Sprint 3 source decides), `framework.source_reference` and
  `assessment.description` are nullable.
- **Checks:** non-blank `framework.id/name/version` and `assessment.name`; `assessment.name` ≤ 200
  and `description` ≤ 2000 characters (same limits the API validates).
- **Keys and time:** string surrogate keys (`assessment.id` is a UUID4; `framework.id` is the
  stable id from its `framework.json`, e.g. `nist-800-53-rev5`). `created_at` is stored as UTC.
- **Delete behavior:** every foreign key is `ON DELETE RESTRICT`; nothing deletes rows in V0.1.
- **Indexes:** FK columns plus `assessment.created_at` (list ordering).

Framework rows come from `frameworks/<id>/framework.json`, synced at startup by
`framework_catalog.py`; control content is imported from Sprint 3 on (§8).

## 8. Sprint 3 implementation notes and deviations (accepted with PR #18, PD-017)

Migration `0003_catalog_releases` (S3-02) implements PD-013's version-preservation requirement by
scoping all framework content to an imported **catalog release**. Deviations from §1, for owner
review in the Sprint 3 PR:

- **New `catalog_release`** (one imported version of a framework's catalog): `framework_id`,
  `version` (the source's own version, e.g. `5.2.0`), `title`, and provenance -- source format and
  format version, source last-modified, file name, **SHA-256**, repository/release/file URLs,
  upstream tag and commit, license notice, attribution -- plus `is_current` (the release new
  assessments are pinned to; a partial unique index allows at most one per framework) and
  `imported_at`. Unique `(framework_id, version)`.
- **Release-scoped content.** `control_family`, `control` and `control_enhancement` gain
  `catalog_release_id`, `source_id` (the identifier inside the source document) and `position`
  (source order); `control`/`control_enhancement` gain `status` (the source's lifecycle status
  verbatim, e.g. `withdrawn`). Uniqueness moves from per-framework to per-release
  (`(catalog_release_id, identifier)` and `(catalog_release_id, source_id)`). Composite foreign
  keys keep a family, control and enhancement in the same release, and the release in the same
  framework, as the control (the §2 family/framework rule, now per release). These three tables
  were empty after Sprint 2; the migration refuses to run if they are not.
- **`official_text` replaced by `control_part`.** The source's text is structured (statements with
  lettered/numbered items, guidance, and further parts), so it is stored as a tree of parts rather
  than one flattened string: `name` (the source's part name), `source_id`, `label`, `title`,
  verbatim `prose` (including the source's own parameter-insertion markers), `parent_id`,
  `position`, and exactly one owner (`family_id`, `control_id` or `enhancement_id`; a family can
  carry introductory text). Nothing is rewritten or flattened.
- **New `control_parameter`** (parameters the text refers to: `source_id`, `label`, verbatim
  `guidelines` and `choices` as JSON lists, `select_how_many`), **`control_link`** (`rel` and
  `href` verbatim, resolved within the release at read time) and **`catalog_resource`** (the
  source's reference documents: title, citation, first URL).
- **New `baseline` / `baseline_member`** (PD-015): control selections published with the release
  (e.g. Low/Moderate/High/Privacy), stored as reference data with their own file name and SHA-256.
  Assessments are **not** scoped by them; `assessment_control_scope` is still not created (P-1).
- **`assessment.catalog_release_id`** (nullable): the release an assessment uses, set at creation to
  the framework's current release. A composite foreign key keeps it within the assessment's own
  framework. Assessments created before any catalog existed are pinned once, at the first import.
- **Immutability triggers** (schema-level, so they bind every writer): any `UPDATE` of imported
  content (`control_family`, `control`, `control_enhancement`, `control_part`,
  `control_parameter`, `control_link`, `catalog_resource`, `baseline`, `baseline_member`) aborts
  with `catalog_content_immutable`; an `UPDATE` of `catalog_release` that changes anything but
  `is_current` aborts the same way; changing an assessment's `catalog_release_id` once it is set
  aborts with `assessment_catalog_release_pinned`. Deletes were already refused by the
  `ON DELETE RESTRICT` foreign keys for any referenced row.

A new catalog version is imported **beside** existing releases, never over them; the importer
refuses a source whose hash differs from an already-imported release of the same version
(`release_conflict`). See `service/README.md` "Framework catalogs".

## 9. Sprint 4 implementation notes and deviations (accepted with PR #19, PD-018)

Migration `0004_artifacts` creates `artifact` and `artifact_section`. Differences from §1
(accepted with PR #19):

- **`artifact` additions:** `size_bytes`, `format` (`pdf`/`docx`/`txt`/`csv`, from the extension
  and content sniff), `parse_detail` (a fixed category explaining a non-`parsed` outcome, e.g.
  `encrypted`, `page_limit`, `timeout`; never document text), `parser_version` (provenance for
  later analysis runs), `section_count`, `parsed_at`. `filename` is the cleaned display name
  (≤ 255 characters) and is never used as a path; the file itself is stored as
  `evidence/<assessment id>/<sha256>.bin` beside the database.
- **Checks:** non-blank `filename`; 64-character `sha256_hash`; known `format`, `parse_status`
  (the §3 values plus `pending`/`parsing`) and `classification_source`; non-negative sizes,
  counts and indexes. Unique `(assessment_id, sha256_hash)` is the duplicate rule (§5).
- **`artifact_section`:** as §1, plus unique `(artifact_id, sequence_index)` and `locator`
  ≤ 300 characters (page, heading path, line or row range).
- **Triggers:** `trg_artifact_identity_fixed` refuses changing an artifact's id, assessment,
  name, hash, size or format; `trg_artifact_section_immutable` refuses any update of a section.
  Status columns still change through the ingestion lifecycle. Re-parsing an artifact is not
  implemented in Sprint 4.
- **Not yet:** classification values (Sprint 7), analysis runs and mappings (Sprint 8+),
  deletion/retention (S-5/T-17, Sprint 13).

See also: `COMPLIANCE_MODEL.md` for the conceptual model this schema implements, `ARCHITECTURE.md`
§5 for database ownership rules.

## 10. Sprint 5 implementation notes (migration `0005_model_files`, S5-05)

Migration `0005_model_files` creates one table, `model_file` — the persisted record of a
user-imported GGUF model file (`docs/MODEL_RUNTIME.md` §7). It exists so the model-management
screen can list imported models across app restarts (`USER_FLOWS.md` §12) and so the
learn-and-pinned embedding dimension (S5-04) survives restarts. Deviation from the Sprint 5
spec's column list: none.

- **Columns:** `id` (UUID4 string, PK); `role` (`generation`/`embedding`); `display_name`
  (cleaned display text, ≤ 255 characters, **never used as a path** — same rule as
  `artifact.filename`); `path` (the machine-local absolute path as imported); `sha256_hash`
  (64 hex characters); `size_bytes` (BIGINT, ≥ 0); `imported_at`; `last_verified_at` (set on
  re-import of the same content); `embedding_dimensions` (learn-and-pinned, NULL until the
  model's first successful embed); `embedding_normalization` / `embedding_similarity_metric`
  (D-025 reserved, NULL in Sprint 5, CHECK-constrained to `none`/`l2` and
  `cosine`/`dot_product`).
- **Checks:** non-blank `display_name`; 64-character `sha256_hash`; known `role`; non-negative
  `size_bytes` and `embedding_dimensions`. Unique `(sha256_hash, role)` is the duplicate rule:
  the same file may serve as a generation model and as an embedding model, but the same
  content cannot be imported twice for one role (a re-import refreshes `path` and
  `last_verified_at` instead of adding a row). No foreign keys; no delete route in Sprint 5.
- **`path` is machine-local by design** and the database is the one sanctioned place for it:
  it contains the OS user name, is never logged, and is never returned by any API response
  (`ModelFileOut` has no `path` column). The model runtime reads it directly from the record
  when the user explicitly starts the model. llama-server remains a full-privilege native
  parser of the untrusted file — the accepted residual behind the fixed T-08 import warning
  (`SECURITY.md` T-08), with checksum verification against a pinned manifest arriving with the
  Sprint 6 catalog.
- **Dimension pinning:** the first successful embed after a start pins the server-observed
  dimensionality into `embedding_dimensions`; later starts pass it as
  `expected_dimensions`, so dimension drift is refused (`embedding_dimension_mismatch`).

## 11. Sprint 6 implementation notes (migration `0006_model_registry`, S6-05)

Migration `0006_model_registry` (`down_revision = "0005_model_files"`) persists the curated-catalog
vs user-managed-registry distinction (`docs/MODEL_RUNTIME.md` §3.1) and external-endpoint
provenance:

- **`model_file` gains:** `origin` (String 32, NOT NULL, server_default `'local_import'`) and
  `verification` (String 32, NOT NULL, server_default `'none'`), CHECKs
  `origin IN ('local_import','catalog_download','url_import')` and
  `verification IN ('none','user_checksum','catalog_manifest')`. Existing rows backfill via the
  defaults.
- **New `model_source`** (1:1 with `model_file`): `id` (uuid PK), `model_file_id` (String 64,
  NOT NULL, UNIQUE, FK → `model_file.id` ON DELETE RESTRICT), `origin` (same CHECK),
  `catalog_model_id` (String 100, nullable), `source_url` (Text, nullable), `revision`
  (String 40 hex, nullable), `license_notice` (String 2000, nullable), `files_json` (Text,
  NOT NULL, default `'[]'` — a JSON array of `{filename, sha256, size_bytes}` covering **all**
  files of a model, e.g. both shards of a split GGUF), `created_at`, `updated_at`. Backfill: one
  row per existing `model_file` (`origin='local_import'`, `files_json` from that row's own
  hash/size, `filename = PurePath(path).name`).
- **New `external_endpoint`**: `id` (uuid PK), `display_name` (String 255, not-blank/length
  CHECKs — cleaned on write like model display names), `backend` (CHECK
  `('llama_cpp','openai_compatible')`), `base_url` (Text NOT NULL — loopback-validated at the
  write path), `capabilities` (CHECK `('generation','embedding','both')`), `registered_at`
  (NOT NULL), `last_health_at` (nullable), `last_health_state` (nullable, CHECK
  `('ready','unhealthy','unreachable')`), `last_health_code` (String 64, nullable). **No
  credential column** — V0.1 registers unauthenticated loopback endpoints only; whether/where to
  store endpoint credentials is an owner decision (`OPEN_QUESTIONS.md`, not invented here).
- Hardware detection results are **deliberately not** in this migration: machine facts are
  cached as JSON in the data dir (`hardware.json`, `MODEL_RUNTIME.md` §4), never in the
  assessment database.

Implementation notes (S6-05):

- **Deterministic recreate, not in-place ALTER:** SQLite cannot add a CHECK-constrained column
  with `ALTER TABLE`, so the migration rebuilds `model_file` via
  `_recreate_model_file(with_registry_columns=...)`, reused by upgrade and downgrade. The CHECK
  expressions are built lazily inside the migration (`_model_file_0005_constraints()`) —
  `op.f()` proxies only exist while a migration is running, so module-import-time construction
  fails.
- **ORM agreement is verified:** `alembic check` at head confirms the ORM (`db/models.py`) and the
  migrated schema agree, including `ModelSource.model_file_id` carrying its uniqueness on the
  column (no separate unique index) and the `external_endpoint` backend/capabilities query index.
- **Backfill is 1:1 and self-describing:** every pre-existing `model_file` row gets a
  `model_source` row with `origin='local_import'`, `verification` per the 0005 defaults, and
  `files_json` describing exactly its own file (`filename = PurePath(path).name`, own sha256 and
  size). Legacy per-shard imports therefore each describe one file, while new catalog downloads
  register one primary row whose `files_json` spans every shard.
- **Installed-state semantics (`GET /model-catalog`):** content identity remains the SHA-256. An
  entry is installed when every declared digest is covered across registration rows — one
  multi-shard registration or several legacy per-shard rows both qualify; a partial shard set
  lists its row via `installed_model_ids` but is not installed. A malformed `files_json` fails
  closed to "covers nothing"; `catalog_model_id` is provenance metadata, never the matching key.
- **`external_endpoint.base_url` is stored normalized** to `scheme://host:port` (host loopback
  only: `127.0.0.1`, `::1`, `localhost`; scheme `http` only; no userinfo/path/query/fragment
  survives the write-path validation), so the API can echo a host-only form with nothing
  sensitive to leak (T-10).
- **No delete route for models or endpoints in Sprint 6** (documented not-implemented item,
  `planning/BATCH_JOBS.md`): the `model_source → model_file` FK is ON DELETE RESTRICT, making row
  deletion a designed two-step operation deferred to a later batch. Endpoint credentials are not
  stored (`OPEN_QUESTIONS.md` A-6).
- **Deferred tightening (reviewer hygiene notes, 2026-11-23):** the `catalog_model_id` format
  (`^[a-z0-9][a-z0-9.-]*$`, ≤100 chars) is enforced at the manifest-loader/API validation layer,
  not as a DB CHECK, and external-endpoint duplicate prevention is application-level (a 409
  before the probe), which leaves an app-level TOCTOU window. A UNIQUE index on the endpoint
  identity column plus CHECK constraints for both are planned with the next migration that
  touches these tables — folded into migration `0007_artifact_classification` (§12).

## 12. Sprint 7 implementation notes (migration `0007_artifact_classification`, S7-02)

Migration `0007_artifact_classification` (`down_revision = "0006_model_registry"`) adds:

- **New `artifact_classification`** — the append-only per-attempt audit record (PD-028 #7): `id`
  (UUID4 string PK), `artifact_id` (FK → `artifact.id` ON DELETE RESTRICT), `source`
  (`'ai'`/`'analyst'`), `outcome` (`'succeeded'`/`'failed'`), `label` (taxonomy value, NULL iff
  failed), `rationale` (≤500), `evidence_json` (≤64k; a JSON array of `{quote, section_id}`),
  model identity fields (`model_provider`, `model_id`, `model_display_name`, `model_version`,
  `model_digest` — plain columns, deliberately **no FKs to the model tables** so the audit
  survives future model-management deletes, the D-013 `analysis_run` precedent),
  `prompt_template_version`, `input_chars`, `validation_outcome` (`'passed'`/`'rejected'`),
  `failure_category` (fixed sanitized vocabulary, set iff failed), `attempt` (per-artifact
  monotonic, 1-based, `UNIQUE (artifact_id, attempt)`), `created_at`. Named CHECK constraints
  (`acs_*`) pair label/outcome, failure/outcome, and the model-field sets per source.
- **`artifact` tightened (table rebuild):** `classification`, when non-NULL, must be one of the
  seven taxonomy values (`classification_known`), and `classification`/`classification_source`
  are NULL together or non-NULL together (`classification_pairing`). No backfill — every existing
  row has `classification IS NULL`; the migration asserts this fail-closed and refuses to run
  otherwise (never silently rewrites). The `trg_artifact_identity_fixed` trigger is dropped
  before the swap and recreated identically after.
- **Folded §11 item N2** (per coordinator directive — 0007 is the next schema-touching migration):
  `CREATE UNIQUE INDEX uq_external_endpoint_backend_base_url_capabilities ON external_endpoint
  (backend, base_url, capabilities)` — the database-level backstop that closes the endpoint
  duplicate TOCTOU window; the application-level 409 pre-probe stays as the better-UX first line.
  The index covers the duplicate rule's **full scope** — the same triple the pre-probe checks —
  so it backstops exactly the shipped rule: one registration per capability set per server is
  still legal, two identical registrations are not. (The S7-01 placeholder sketched a
  `base_url`-only index; a backstop narrower than its rule would outlaw the legal
  different-capability-set registration that `test_register_duplicate_conflict` pins, so the
  index was widened to the rule's scope when S7-02 landed.)
- **Folded §11 item N4:** `model_source` is rebuilt with
  `CHECK (catalog_model_id IS NULL OR (length(catalog_model_id) <= 100 AND catalog_model_id GLOB
  '[a-z0-9][a-z0-9.-]*'))` (SQLite `GLOB` is case-sensitive and whole-string, exactly the anchored
  pattern); the manifest-loader/API-layer validation stays — defense in depth, not replacement.

## 13. Sprint 8 implementation notes (migrations `0008_analysis_runs` + `0009_mapping_candidates`, S8-02/S8-03)

Both migrations are **pure additions** — no existing table is rebuilt, no temp-park recipe is
triggered. Binding design: `docs/planning/S8_SPEC.md` §3; every closed vocabulary is
single-sourced as a tuple in `db/models.py` (the migrations, the validator and the TS constant
mirror import the tuples — never a second copy).

**`0008_analysis_runs`** (`down_revision = "0007_artifact_classification"`):

- **`analysis_run`** — one evidence-to-control execution over one artifact. D-020 `status`
  (CHECK `analysis_run_status_known`); sanitized `stop_reason` (CHECK
  `analysis_run_stop_reason_known`) paired with status (CHECK
  `analysis_run_stop_reason_pairing`: NULL iff `queued`/`running`/`succeeded`); positive
  `embedding_dimensions` and `retrieval_top_n` CHECKs. D-013 configuration identity for BOTH
  model roles per D-023 — plain identity strings, no FKs to the model tables (provenance must
  survive model-management deletes); D-021 nullable self-referencing `superseded_by_analysis_run_id`
  (FK RESTRICT). Indexes: artifact, (status, created_at) for claim/sweep, supersession pointer.
- **`analysis_run_section_result`** — one row per intended section, snapshotted `pending` at run
  creation (D-025). UNIQUE (run, section) makes a duplicate section result a database refusal
  (D8); outcome/failure-category CHECKs paired (`failed` ⟺ category set), `attempt_count >= 0`.
- **`analysis_run_section_target`** — the per-section supplied-candidate set, persisted BEFORE any
  LLM call — the auditable ground truth for out-of-set rejection and D-019's per-target
  analysis-incomplete signal. Two partial UNIQUE indexes (control-only / enhancement-only) give
  the two identities disjoint, NULL-correct uniqueness.
- **`embedding_vector`** — the D-023 index store, keyed by embedding-config digest; UNIQUE
  (digest, kind, id); CHECKs pin the subject kind, positive dimension, and the release pairing
  (catalog subjects carry `catalog_release_id`, section subjects never). Vectors from different
  configurations are never compared — a digest mismatch means rebuild + purge, fail-closed, no
  degraded mode.

**`0009_mapping_candidates`** (`down_revision = "0008_analysis_runs"`):

- **`mapping_candidate`** — one mapping awaiting analyst review. CHECKs: `source` ∈
  `MAPPING_SOURCES`; `relationship_type` ∈ `RELATIONSHIP_TYPES`; the D-015 pairing
  `mapping_candidate_source_pairing` (`ai` rows require run + confidence ∈ [0.0, 1.0] +
  retrieval method, `analyst_manual` rows require all three NULL); `reasoning_summary ≤ 2000`;
  `retrieval_method` ∈ `RETRIEVAL_METHODS` when set. The confidence RANGE is owned by the
  deterministic validator at the application layer (S8-05) — the grammar never enforces numeric
  ranges — the pairing CHECK is the database backstop. Indexes: artifact, control, enhancement,
  run (the two core review queries + provenance reads).
- **`mapping_candidate_section`** — one evidence citation. The composite PK
  (candidate, section) IS the D-024 #6 citation uniqueness (the spec allows "composite PK or
  unique index"; the PK form gives the same refusal set and the join table needs a primary key
  for the ORM); `ix_mapping_candidate_section_section` serves reverse lookups.
- **`analyst_decision`** — the append-only D-024 history. CHECKs: `status` ∈ `DECISION_STATUSES`,
  `revision >= 1`, `notes ≤ 2000`; UNIQUE (candidate, revision) `uq_analyst_decision_revision` is
  the backstop behind the `expected_revision` optimistic-concurrency write path. Current status
  is the max-`revision` row, never max-`decided_at` (descriptive audit metadata only);
  `decided_by` carries the fixed UNVERIFIED `LOCAL_ANALYST_ID` placeholder.

**Documented deviations from the §1 ERD field list:** `analysis_run.created_at` added (queued ≠
started); run-level `model_display_name`/`embedding_model_provider`/`embedding_model_display_name`
added (the S7 `model_display_name = model_id` lesson applied at the run level); `retrieval_top_n`
/ `retrieval_config_version` added (retrieval configuration is part of run reproducibility);
`catalog_release_id` added (Sprint 3 release scoping — `framework_version` alone is not the
identity of the evaluated text); two tables beyond the ERD (`analysis_run_section_target`,
`embedding_vector`).

**Enforcement triggers** bind every writer (the 0007/0003 immutability-trigger precedent; RAISE
messages name the rule, never row content, T-10):

| Trigger | Migration | Invariant |
|---|---|---|
| `trg_analysis_run_identity_fixed` | 0008, amended by 0010 | D-013 run configuration identity — immutable FROM THE CLAIM onward (§7.1): one-time NULL→value write + same-value no-ops permitted; value→different and value→NULL refused (lifecycle columns stay mutable) |
| `trg_analysis_run_supersession` | 0008 | D-021 supersession pointer set-once, never self-referential |
| `trg_section_result_same_artifact` / `trg_section_target_same_artifact` | 0008 | D-024 #6 / D-025: the section belongs to the run's artifact |
| `trg_mapping_candidate_framework_match` | 0009 | D-024 #3: the target control's framework equals the artifact's assessment framework (cross-chain; covers the enhancement path transitively) |
| `trg_mapping_candidate_enhancement_ownership` | 0009 | D-024 #4: the enhancement belongs to `control_id` |
| `trg_mapping_candidate_run_ownership` | 0009 | D-024 #2: an `ai` row's run analyzed the candidate's artifact |
| `trg_candidate_section_same_artifact` | 0009 | D-024 #1 / T-16: the cited section belongs to the candidate's artifact |
| `trg_mapping_candidate_immutable` | 0009 | COMPLIANCE_MODEL §4: candidates are immutable once created (no-op UPDATEs stay legal — the WHEN-changed discipline) |
| `trg_analyst_decision_append_only` (+ `_delete`) | 0009 | D-005/D-024: decisions are insert-only |

The four cross-chain/same-artifact triggers use the 0008 EXISTS-guard style: they fire only when
BOTH referenced rows exist and the invariant is violated, so a missing referenced row falls
through to the FK check and reports the accurate foreign-key failure. SQLite triggers are
single-event (no `UPDATE OR DELETE` grammar), so the append-only rule is two trigger objects
sharing one message — the UPDATE arm carries the spec's name, `_delete` is the
grammar-necessitated companion. The service layer re-checks the same invariants inside its write
transactions (the 0007 N2 pattern: app-level first line, DB backstop).

**S8-05 amendment — migration `0010_analysis_run_identity_claim` (2026-12-02):** 0008's
`trg_analysis_run_identity_fixed` refused ANY identity-column change, which also refused the spec
§7.1 one-time NULL→value identity claim at the queued→running transition — the S8-02 trigger was
stricter than §3.1's "identity is immutable from then on". 0010 is a pure fix-forward trigger
amendment: drop + recreate `trg_analysis_run_identity_fixed` with per-column WHEN — a one-time
NULL→value claim and same-value no-ops are permitted; value→different-value and value→NULL remain
refused; `id`/`created_at` keep any-change refusal. Downgrade restores 0008's trigger verbatim;
the duplicated trigger tuple carries a sync comment pinned by test (importlib of both migration
modules). No table, column, or data change — 0009 remains the head schema shape (0008+0009 tables
are byte-identical before and after).
