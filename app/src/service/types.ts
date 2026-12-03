/**
 * Mirrors `app/src-tauri/src/supervisor::SupervisorState`'s
 * `#[serde(tag = "state", rename_all = "snake_case")]` JSON shape exactly.
 * The frontend never receives connection details (host/port/token) at any
 * state, including `ready` -- only this narrow status shape, per S1-04's
 * "smaller exposed capability" decision (see `check_service_health`'s doc
 * comment in `lib.rs`).
 */
export type SupervisorState =
  | { state: "starting" }
  | { state: "awaiting_endpoint" }
  | { state: "verifying_identity" }
  | { state: "installing_credential" }
  | { state: "ready" }
  | { state: "failed"; reason: string }
  | { state: "stopped" };

// --- Sprint 2 assessment commands --------------------------------------------
// Mirror `app/src-tauri/src/supervisor/service_api.rs` (closed schemas).

export type ReleaseSummary = { id: string; version: string; title: string };

export type FrameworkSummary = {
  id: string;
  name: string;
  version: string;
  source_reference: string | null;
  /** Controls in the current catalog release; 0 while no catalog is imported. */
  control_count: number;
  /** The catalog release new assessments are pinned to; null if none is imported. */
  current_release: ReleaseSummary | null;
};

export type FrameworkRef = { id: string; name: string; version: string };

export type Assessment = {
  id: string;
  name: string;
  description: string | null;
  framework: FrameworkRef;
  /** The catalog release this assessment is pinned to (never changes once set). */
  catalog_release: ReleaseSummary | null;
  /** ISO 8601, UTC. */
  created_at: string;
};

export type AssessmentList = {
  assessments: Assessment[];
  total: number;
  limit: number;
  offset: number;
};

export type NewAssessment = {
  name: string;
  description: string | null;
  frameworkId: string;
};

// --- Sprint 3 catalog commands ------------------------------------------------
// Official text fields (`prose`, `title`, `label`, `guidelines`, `choices`)
// are verbatim source text: render them as inert text only (SECURITY T-21).

export type CatalogPart = {
  name: string;
  label: string | null;
  title: string | null;
  prose: string | null;
  parts: CatalogPart[];
};

export type CatalogParam = {
  source_id: string;
  label: string | null;
  guidelines: string[];
  select_how_many: string | null;
  choices: string[] | null;
};

export type LinkTarget = {
  kind: "control" | "enhancement" | "part" | "family" | "resource" | "external" | "unresolved";
  id: string | null;
  control_id: string | null;
  part_label: string | null;
  identifier: string | null;
  title: string | null;
  citation: string | null;
  href: string | null;
};

export type CatalogLink = { rel: string | null; href: string; target: LinkTarget };

export type FamilyRef = { id: string; identifier: string; name: string };

export type Family = FamilyRef & { control_count: number; parts: CatalogPart[] };

export type BaselineSummary = {
  id: string;
  identifier: string;
  title: string;
  version: string | null;
  member_count: number;
  source_file_name: string;
  source_sha256: string;
  source_file_url: string | null;
};

export type CatalogRelease = {
  id: string;
  framework: FrameworkRef;
  version: string;
  title: string;
  is_current: boolean;
  imported_at: string;
  source: {
    format: string;
    format_version: string | null;
    last_modified: string | null;
    file_name: string;
    sha256: string;
    repository_url: string | null;
    release_url: string | null;
    file_url: string | null;
    tag: string | null;
    commit: string | null;
  };
  license_notice: string;
  attribution: string;
  control_count: number;
  enhancement_count: number;
  ungrouped_control_count: number;
  families: Family[];
  baselines: BaselineSummary[];
};

export type ControlSummary = {
  id: string;
  identifier: string;
  title: string;
  status: string | null;
  family_id: string | null;
  enhancement_count: number;
  baselines: string[];
};

export type ControlList = { controls: ControlSummary[]; total: number; limit: number; offset: number };

export type ControlQuery = {
  familyId: string | null;
  baselineId: string | null;
  search: string | null;
  limit: number;
  offset: number;
};

export type Enhancement = {
  id: string;
  identifier: string;
  title: string;
  status: string | null;
  baselines: string[];
  parts: CatalogPart[];
  params: CatalogParam[];
  links: CatalogLink[];
};

export type ControlDetail = {
  id: string;
  identifier: string;
  title: string;
  status: string | null;
  release: {
    id: string;
    version: string;
    title: string;
    is_current: boolean;
    attribution: string;
    framework: FrameworkRef;
  };
  family: FamilyRef | null;
  baselines: string[];
  parts: CatalogPart[];
  params: CatalogParam[];
  links: CatalogLink[];
  enhancements: Enhancement[];
};

export type ApiFieldError = { field: string; code: string; message: string };

/** `ServiceCallError` from Rust, tagged by `kind`. */
export type ServiceCallError =
  | {
      kind:
        | "service_not_ready"
        | "service_no_longer_alive"
        | "invalid_argument"
        | "request_failed"
        | "response_too_large"
        | "response_malformed"
        | "unauthorized";
    }
  | { kind: "unexpected_status"; status: number }
  | { kind: "api_error"; status: number; code: string; message: string; fields: ApiFieldError[] };

/** Shape of the authenticated `GET /health` body (`service/src/controlgauge_service/routes/health.py`). */
export type HealthResponse = {
  status: string;
  service: string;
  version: string;
};

// --- Sprint 4 evidence commands ------------------------------------------------
// `filename`, `locator` and section `content` come from uploaded evidence:
// untrusted text, rendered as inert text nodes only (SECURITY T-21).

/** `DATABASE.md` §3 extraction outcomes, plus the two in-progress states. */
export type ParseStatus =
  | "pending"
  | "parsing"
  | "parsed"
  | "partial"
  | "empty"
  | "unsupported_format"
  | "failed";

export type Artifact = {
  id: string;
  assessment_id: string;
  filename: string;
  sha256: string;
  size_bytes: number;
  format: string;
  mime_type: string;
  parse_status: ParseStatus;
  /** Fixed category (e.g. `encrypted`, `timeout`); never document text. */
  parse_detail: string | null;
  parser_version: string | null;
  section_count: number;
  uploaded_at: string;
  parsed_at: string | null;
  /** Mirrored winner of the append-only attempt history; null while unclassified (S7_SPEC §3.10). */
  classification: string | null;
  classification_source: "ai" | "analyst" | null;
};

export type UploadLimits = {
  max_file_bytes: number;
  max_files_per_batch: number;
  max_artifacts_per_assessment: number;
  max_assessment_bytes: number;
};

export type ArtifactList = {
  artifacts: Artifact[];
  total: number;
  total_bytes: number;
  limit: number;
  offset: number;
  limits: UploadLimits;
};

export type UploadResult = { artifact: Artifact; duplicate: boolean };

export type ArtifactSection = { id: string; sequence_index: number; locator: string; content: string };

export type SectionList = {
  artifact_id: string;
  sections: ArtifactSection[];
  total: number;
  limit: number;
  offset: number;
};

// --- Sprint 7 artifact classification ---------------------------------------------
// Mirror `service/src/controlgauge_service/routes/classification.py`
// (S7_SPEC §3.10). Evidence quotes and rationale come from model output /
// analyst input: untrusted text, rendered as inert text nodes only (T-21).

/** The closed document-type vocabulary (`ARTIFACT_TAXONOMY`, S7_SPEC §1.2). */
export type ClassificationLabel =
  | "policy"
  | "procedure"
  | "technical_export"
  | "report"
  | "log"
  | "spreadsheet"
  | "unknown";

/** One resolved citation; `locator` is joined from the immutable section at read time. */
export type ClassificationEvidence = {
  quote: string;
  section_id: string;
  locator: string | null;
};

/** One append-only classification attempt (succeeded or failed). */
export type ClassificationAttempt = {
  id: string;
  artifact_id: string;
  source: string;
  outcome: string;
  label: ClassificationLabel | null;
  rationale: string | null;
  evidence: ClassificationEvidence[] | null;
  model_provider: string | null;
  model_id: string | null;
  model_display_name: string | null;
  model_version: string | null;
  model_digest: string | null;
  prompt_template_version: string | null;
  input_chars: number;
  validation_outcome: string | null;
  failure_category: string | null;
  attempt: number;
  created_at: string;
};

export type ClassificationHistory = {
  artifact_id: string;
  attempts: ClassificationAttempt[];
};

// --- Sprint 8 analysis-run lifecycle ----------------------------------------------
// Mirror `service/src/controlgauge_service/routes/analysis_runs.py` (S8_SPEC
// §8): one run shape everywhere — the create answers 202 with the poll id
// only and the UI polls `getAnalysisRun` until a terminal status (§2.2).

/** The closed run statuses (`ANALYSIS_RUN_STATUSES`, S8_SPEC §3.1). */
export type AnalysisStatus =
  | "queued"
  | "running"
  | "succeeded"
  | "partially_succeeded"
  | "failed"
  | "cancelled"
  | "interrupted";

/** The closed per-section outcomes (`SECTION_OUTCOMES`, S8_SPEC §3.3). */
export type SectionOutcome =
  | "pending"
  | "running"
  | "no_candidates_retrieved"
  | "evaluated_no_mappings"
  | "evaluated_with_mappings"
  | "failed";

/**
 * One intended section of one run. `locator`/`sequence_index` come from the
 * immutable section at read time (the RESTRICT FK guarantees the join, so
 * both are non-optional); `supplied_target_count` is the §3.3 audit rows'
 * per-section count (0 = retrieval never ran for that section).
 */
export type SectionResultOut = {
  id: string;
  artifact_section_id: string;
  locator: string;
  sequence_index: number;
  outcome: SectionOutcome;
  failure_category: string | null;
  attempt_count: number;
  started_at: string | null;
  completed_at: string | null;
  supplied_target_count: number;
};

/**
 * One analysis run with ALL of its section results in the intended
 * `sequence_index` order. The model/embedding identity columns are NULL
 * until the service's claim writes them once (§7.1), so a queued run
 * carries `null` across the board. Deliberately absent from the shape (the
 * spec's exact §8 key list): `model_id`, `embedding_model_id`,
 * `catalog_release_id`, `inference_settings`.
 */
export type AnalysisRunOut = {
  id: string;
  artifact_id: string;
  status: AnalysisStatus;
  stop_reason: string | null;
  superseded_by_analysis_run_id: string | null;
  model_provider: string | null;
  model_display_name: string | null;
  model_version: string | null;
  model_digest: string | null;
  embedding_model_provider: string | null;
  embedding_model_display_name: string | null;
  embedding_model_version: string | null;
  embedding_model_digest: string | null;
  embedding_dimensions: number | null;
  embedding_normalization: string | null;
  embedding_similarity_metric: string | null;
  embedding_config_version: string | null;
  framework_id: string;
  framework_version: string;
  parser_version: string | null;
  chunker_version: string;
  retrieval_top_n: number;
  retrieval_config_version: string;
  prompt_template_version: string;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  section_results: SectionResultOut[];
};

/** The 202 body of an accepted create: the poll id only. */
export type AnalysisRunStarted = {
  analysis_run_id: string;
};

/** One artifact's run list, newest first. */
export type AnalysisRunList = {
  artifact_id: string;
  analysis_runs: AnalysisRunOut[];
};

// --- Sprint 8 mapping review -------------------------------------------------------
// Mirror `service/src/controlgauge_service/routes/mapping.py` (S8_SPEC §8 rows
// 6–10, §7.5, §8.1). The decision POST answers 200 with the created row (the
// S7 sync-write precedent); a stale `expected_revision` is the service's 409
// `decision_revision_conflict` — refetch and retry with the current revision.

/** The closed relationship vocabulary (`RELATIONSHIP_TYPES`, COMPLIANCE_MODEL §3). */
export type RelationshipType =
  | "SUPPORTS"
  | "PARTIALLY_SUPPORTS"
  | "REFERENCES"
  | "CONFLICTS_WITH";

/** The closed candidate sources (`MAPPING_SOURCES`, D-015). */
export type MappingSource = "ai" | "analyst_manual";

/** The closed retrieval provenance vocabulary (`RETRIEVAL_METHODS`, §3.5). */
export type RetrievalMethod = "hybrid" | "embedding_only" | "lexical_only" | "lexical_fallback";

/** The closed analyst decision statuses (`DECISION_STATUSES`, D-024). */
export type DecisionStatus = "approved" | "rejected" | "needs_review";

/**
 * The max-revision decision row's review fields (§7.5), or `null` on the
 * candidate when no decision row exists — the needs-review-by-definition
 * default renders as a MISSING decision, never as a needs_review row.
 */
export type CurrentDecision = {
  status: DecisionStatus;
  revision: number;
  decided_at: string;
};

/** One cited section (the detail route's `citations` entries). */
export type CitationOut = {
  artifact_section_id: string;
  locator: string;
};

/**
 * One evidence-to-control mapping candidate — exactly the service's §8 keys.
 * `confidence` is the model-reported, untrusted, display-only signal (T-20):
 * it gates no action. `run_status`/`run_superseded` join the run; an
 * `analyst_manual` row (no run) carries `null`/`false`.
 */
export type MappingCandidateOut = {
  id: string;
  artifact_id: string;
  analysis_run_id: string | null;
  source: MappingSource;
  control_id: string;
  control_identifier: string;
  control_title: string;
  enhancement_id: string | null;
  enhancement_identifier: string | null;
  relationship_type: RelationshipType;
  confidence: number | null;
  reasoning_summary: string | null;
  retrieval_method: RetrievalMethod | null;
  created_at: string;
  current_decision: CurrentDecision | null;
  run_status: AnalysisStatus | null;
  run_superseded: boolean;
};

/** The detail response: the candidate plus its cited sections in `sequence_index` order. */
export type MappingCandidateDetail = MappingCandidateOut & {
  citations: CitationOut[];
};

/** One append-only analyst decision (§7.5); the history is revision DESC. */
export type AnalystDecisionOut = {
  id: string;
  mapping_candidate_id: string;
  revision: number;
  status: DecisionStatus;
  decided_by: string;
  notes: string | null;
  decided_at: string;
};

/** One assessment's candidate list. */
export type MappingCandidateList = {
  assessment_id: string;
  candidates: MappingCandidateOut[];
};

/** The append-only decision history, revision DESC (§7.5 — never `decided_at`). */
export type DecisionHistory = {
  mapping_candidate_id: string;
  decisions: AnalystDecisionOut[];
};

/**
 * One target's six independent D-019 coverage signals (§8.1). They coexist —
 * support and conflict can both be true — nothing is collapsed, and no
 * sufficiency verdict or "coverage %" exists anywhere in the shape.
 */
export type CoverageSignalsOut = {
  control_id: string;
  control_identifier: string;
  enhancement_id: string | null;
  enhancement_identifier: string | null;
  support_present: boolean;
  partial_support_present: boolean;
  confirmed_conflict: boolean;
  references_only: boolean;
  review_pending: boolean;
  analysis_incomplete: boolean;
};

/** The per-target coverage list. */
export type CoverageSignalsList = {
  assessment_id: string;
  targets: CoverageSignalsOut[];
};

// --- Sprint 5 model management ---------------------------------------------------
// Mirror `app/src-tauri/src/supervisor/service_api.rs` (closed schemas). Model
// display names are file-derived untrusted strings: render as inert text only
// (SECURITY T-21). The machine-local `path` appears in none of these shapes
// (T-10): it is validated, hashed, and stored server-side only.

/** The two roles the service accepts for a model file. */
export type ModelRole = "generation" | "embedding";

export type ModelFile = {
  id: string;
  role: string;
  display_name: string;
  sha256: string;
  size_bytes: number;
  /** ISO 8601, UTC. */
  imported_at: string;
  last_verified_at: string | null;
  embedding_dimensions: number | null;
  embedding_normalization: string | null;
  embedding_similarity_metric: string | null;
  /** Registry distinction (S6-05): `local_import` | `catalog_download` |
   * `url_import` — curated vs user-managed, visible without reading code
   * (PD-026). */
  origin: string;
  /** `none` | `user_checksum` | `catalog_manifest` — how the content was
   * verified, if at all. */
  verification: string;
};

/**
 * Per-role runtime state. From `GET /models` (and start/stop answers) this
 * is the service's last-known state: structural, without contacting the
 * running child (Sprint 5 review F1) -- the explicit health check is the
 * live answer. Never a pid, port, path, or credential.
 */
export type RuntimeStatus = {
  state: string;
  detail_code: string | null;
  checked_at: string | null;
  model_id: string | null;
};

/** `GET /models/{id}` (same closed shape as a list entry). */
export type ModelSummary = ModelFile;

/** `POST /models/{id}/health` (same closed shape as the per-role status). */
export type ModelHealthStatus = RuntimeStatus;

export type RuntimeStates = {
  generation: RuntimeStatus | null;
  embedding: RuntimeStatus | null;
};

export type ModelInventory = {
  models: ModelFile[];
  runtime: RuntimeStates;
};

export type ModelImportResult = {
  model: ModelFile;
  /** Same content (sha256) imported for the same role answers 200, not 201. */
  duplicate: boolean;
  provenance: string;
  warning: string;
};

// --- Sprint 6 hardware detection -------------------------------------------------
// Mirror `app/src-tauri/src/supervisor/service_api.rs` (closed schemas). Machine
// facts only: no path, URL, or credential ever appears in these shapes (T-10);
// the disk figure is the free bytes *of* the model directory, never the path.

/** One detected GPU. Unknown fields are null -- never guessed, never 0. */
export type HardwareGpu = {
  vendor: string;
  name: string | null;
  vram_bytes: number | null;
};

/**
 * The closed machine-facts snapshot. An empty `gpus` list means "nothing
 * detected" -- a valid result (e.g. Linux without nvidia-smi), never an error;
 * `detection_complete` is false when any expected scalar field is unknown.
 */
export type HardwareInfo = {
  os_name: string;
  os_version: string | null;
  cpu_model: string | null;
  cpu_cores_logical: number | null;
  ram_total_bytes: number | null;
  ram_available_bytes: number | null;
  gpus: HardwareGpu[];
  model_dir_free_bytes: number | null;
  detection_complete: boolean;
  /** ISO 8601, UTC: the snapshot time, not a freshness claim. */
  detected_at: string;
};

// --- Sprint 6 secure downloads (S6-04) --------------------------------------------
// Mirror `app/src-tauri/src/supervisor/service_api.rs` (closed schemas). A
// download answer is a state machine + byte counts: the filename is the REMOTE
// artifact name (a manifest or import-URL datum), and no local path, URL, or
// credential ever appears in these shapes (SECURITY T-10).

/** The 202 body of an approved download start: the poll id only. */
export type DownloadStarted = {
  download_id: string;
};

/** One file's byte counts. `bytes_total` 0 = size not declared up front. */
export type DownloadFileProgress = {
  filename: string;
  bytes_downloaded: number;
  bytes_total: number;
};

/**
 * The structural poll answer: state machine + byte counts, without contacting
 * the model children or the network. `error_code` is set only on `failed`.
 */
export type DownloadStatus = {
  download_id: string;
  state: "pending" | "downloading" | "verifying" | "completed" | "failed" | "cancelled";
  files: DownloadFileProgress[];
  error_code: string | null;
};

// --- Sprint 6 recommendations (S6-06) ----------------------------------------------
// Mirror `app/src-tauri/src/supervisor/service_api.rs` + the service's
// `routes/recommendations.py` (closed schemas). Pure computation over the
// shipped catalog + cached hardware (or a synthetic profile): no path, URL, or
// credential ever appears (T-10).

/** The §5 footprint estimate in bytes. */
export type FootprintEstimate = {
  weights_bytes: number;
  kv_cache_bytes: number;
  runtime_overhead_bytes: number;
  total_bytes: number;
};

/**
 * One entry's feasibility for one declared role. `verdict` is the closed
 * `recommended|feasible|infeasible|unknown` vocabulary; `load_mode` the closed
 * `simultaneous|sequential` one (generation roles only); `reasons` members of
 * the fixed reason-code vocabulary.
 */
export type EntryVerdict = {
  model_id: string;
  role: string;
  verdict: "recommended" | "feasible" | "infeasible" | "unknown";
  load_mode: "simultaneous" | "sequential" | null;
  estimated: FootprintEstimate;
  reasons: string[];
};

/** One generation×embedding combination (D-023). */
export type PairVerdict = {
  generation_model_id: string;
  embedding_model_id: string;
  verdict: "simultaneous" | "sequential_only" | "infeasible";
  combined_total_bytes: number;
  reasons: string[];
};

/** The full report for one hardware source (`detected` or `profile:<id>`). */
export type RecommendationReport = {
  hardware_source: string;
  entries: EntryVerdict[];
  pairs: PairVerdict[];
};

// --- Sprint 6 catalog listing + external endpoints (S6-07) --------------------------
// Mirror `app/src-tauri/src/supervisor/service_api.rs` (closed schemas). The
// catalog entry carries the manifest's `repository_url`/`revision` (shown
// verbatim in the approval dialog) and computed content digests -- both allowed
// structural metadata; no credential ever appears (T-10).

/** One downloadable file of a catalog entry: the user approves exactly these. */
export type CatalogFile = {
  filename: string;
  size_bytes: number;
  sha256: string;
};

/**
 * One curated catalog entry with its installed state. `tier` is the closed
 * fast|balanced|accurate vocabulary (null for embedding models);
 * `evaluation_status` the closed `evaluated|evaluation_suite_pending` one.
 */
export type CatalogEntry = {
  model_id: string;
  display_name: string;
  format: string;
  backend: string;
  roles: string[];
  tier: string | null;
  recommended: boolean;
  recommendation_withheld_reason: string | null;
  context_window: number;
  curated_context_tokens: number;
  max_input_tokens: number;
  max_output_tokens: number | null;
  total_bytes: number;
  license: string;
  revision: string;
  repository_url: string;
  embedding_dimensions: number | null;
  installed: boolean;
  installed_model_ids: string[];
  evaluation_status: string;
  files: CatalogFile[];
};

/** The closed `GET /model-catalog` answer: manifest + installed state. */
export type ModelCatalog = {
  catalog_version: string;
  entries: CatalogEntry[];
};

/**
 * One registered external endpoint. `base_url_host_only` is the normalized
 * `scheme://host:port` form -- loopback by construction, with no path
 * remainder to leak (T-10). Health fields are null until first check.
 */
export type Endpoint = {
  id: string;
  display_name: string;
  backend: string;
  base_url_host_only: string;
  capabilities: string;
  /** ISO 8601, UTC. */
  registered_at: string;
  last_health_at: string | null;
  last_health_state: string | null;
  last_health_code: string | null;
};

/** The closed `GET /model-endpoints` answer. */
export type EndpointList = {
  endpoints: Endpoint[];
};

/** The 200 body of a successful attach: the role is now served by the endpoint. */
export type AttachResult = {
  role: string;
  state: string;
  model_id: string;
};
