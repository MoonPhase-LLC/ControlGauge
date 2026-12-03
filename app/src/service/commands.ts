import { invoke } from "@tauri-apps/api/core";
import type {
  AnalysisRunList,
  AnalysisRunOut,
  AnalysisRunStarted,
  AnalystDecisionOut,
  Artifact,
  ArtifactList,
  Assessment,
  AssessmentList,
  AttachResult,
  CatalogRelease,
  ClassificationAttempt,
  ClassificationHistory,
  ClassificationLabel,
  ControlDetail,
  ControlList,
  ControlQuery,
  CoverageSignalsList,
  DecisionHistory,
  DecisionStatus,
  DownloadStarted,
  DownloadStatus,
  Endpoint,
  EndpointList,
  FrameworkSummary,
  HealthResponse,
  HardwareInfo,
  MappingCandidateDetail,
  MappingCandidateList,
  ModelCatalog,
  ModelHealthStatus,
  ModelImportResult,
  ModelInventory,
  ModelRole,
  ModelSummary,
  NewAssessment,
  RecommendationReport,
  RuntimeStatus,
  SectionList,
  SupervisorState,
  UploadResult,
} from "./types";

// Typed wrappers around the Tauri commands the frontend uses (registered in
// `app/src-tauri/src/lib.rs`). None returns, nor accepts, any connection
// detail: every authenticated request happens entirely in Rust. Data
// commands reject with a `ServiceCallError` object (see `types.ts`).

/** Read-only snapshot of the supervisor state. Safe to call at any time. */
export function getServiceStatus(): Promise<SupervisorState> {
  return invoke<SupervisorState>("get_service_status");
}

/**
 * Performs one authenticated `GET /health` round trip in Rust. Rejects with
 * a fixed, non-secret error code string (e.g. `service_not_ready`).
 */
export function checkServiceHealth(): Promise<HealthResponse> {
  return invoke<HealthResponse>("check_service_health");
}

export async function listFrameworks(): Promise<FrameworkSummary[]> {
  const result = await invoke<{ frameworks: FrameworkSummary[] }>("list_frameworks");
  return result.frameworks;
}

export function listAssessments(limit: number, offset: number): Promise<AssessmentList> {
  return invoke<AssessmentList>("list_assessments", { limit, offset });
}

export function getAssessment(id: string): Promise<Assessment> {
  return invoke<Assessment>("get_assessment", { id });
}

export function createAssessment(input: NewAssessment): Promise<Assessment> {
  return invoke<Assessment>("create_assessment", { input });
}

export function getCatalogRelease(id: string): Promise<CatalogRelease> {
  return invoke<CatalogRelease>("get_catalog_release", { id });
}

export function listCatalogControls(releaseId: string, query: ControlQuery): Promise<ControlList> {
  return invoke<ControlList>("list_catalog_controls", { releaseId, query });
}

export function getControl(id: string): Promise<ControlDetail> {
  return invoke<ControlDetail>("get_control", { id });
}

// --- Sprint 4 evidence ---------------------------------------------------------

/**
 * Sends one user-selected file to Rust as a raw IPC body (never a path). The
 * display name travels percent-encoded in an IPC header; Rust validates both
 * and the service stores the file by hash and parses it in its sandbox.
 */
export async function uploadEvidence(assessmentId: string, file: File): Promise<UploadResult> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  return invoke<UploadResult>("upload_evidence", bytes, {
    headers: { "x-assessment-id": assessmentId, "x-filename": encodeURIComponent(file.name) },
  });
}

export function listArtifacts(assessmentId: string, limit: number, offset: number): Promise<ArtifactList> {
  return invoke<ArtifactList>("list_artifacts", { assessmentId, limit, offset });
}

export function getArtifact(id: string): Promise<Artifact> {
  return invoke<Artifact>("get_artifact", { id });
}

export function listArtifactSections(id: string, limit: number, offset: number): Promise<SectionList> {
  return invoke<SectionList>("list_artifact_sections", { id, limit, offset });
}

// --- Sprint 7 classification commands ---------------------------------------------
// A completed attempt (succeeded or failed) resolves; only the pre-call
// guards reject (S7_SPEC §3.8). The batch loop in the UI reads per-artifact
// outcomes without exception handling per row.

/** Classifies one artifact: a long op (a full model round trip). */
export function classifyArtifact(artifactId: string): Promise<ClassificationAttempt> {
  return invoke<ClassificationAttempt>("classify_artifact", { artifactId });
}

/** Persists the analyst correction: a fast service-side write. */
export function correctArtifactClassification(
  artifactId: string,
  label: ClassificationLabel,
  rationale?: string,
): Promise<ClassificationAttempt> {
  return invoke<ClassificationAttempt>("correct_artifact_classification", {
    artifactId,
    label,
    rationale: rationale ?? null,
  });
}

/** The append-only attempt history, newest first. */
export function listClassificationHistory(artifactId: string): Promise<ClassificationHistory> {
  return invoke<ClassificationHistory>("list_classification_history", { artifactId });
}

// --- Sprint 8 analysis-run lifecycle commands --------------------------------------
// Creating a run answers 202 with the poll id only — the service's
// coordinator executes it off the request thread, so the UI polls
// `getAnalysisRun` until a terminal status (S8_SPEC §2.2). Cancel and
// supersede answer the run's poll shape; everything uses the standard
// request timeout.

/** Creates one analysis run: guards + atomic create on the request thread, execution async. */
export function createArtifactAnalysisRun(artifactId: string): Promise<AnalysisRunStarted> {
  return invoke<AnalysisRunStarted>("create_artifact_analysis_run", { artifactId });
}

/** One artifact's runs, newest first. */
export function listArtifactAnalysisRuns(artifactId: string): Promise<AnalysisRunList> {
  return invoke<AnalysisRunList>("list_artifact_analysis_runs", { artifactId });
}

/** One run + all section results — the poll shape. */
export function getAnalysisRun(runId: string): Promise<AnalysisRunOut> {
  return invoke<AnalysisRunOut>("get_analysis_run", { runId });
}

/**
 * Requests cancellation (§7.3): a queued run is cancelled by the endpoint
 * itself, a running run keeps running until the executor honors the intent
 * at the next section boundary. A terminal run rejects with 409.
 */
export function cancelAnalysisRun(runId: string): Promise<AnalysisRunOut> {
  return invoke<AnalysisRunOut>("cancel_analysis_run", { runId });
}

/** Supersedes one terminal run with a successful replacement of the same artifact (§7.4). */
export function supersedeAnalysisRun(
  runId: string,
  supersededByAnalysisRunId: string,
): Promise<AnalysisRunOut> {
  return invoke<AnalysisRunOut>("supersede_analysis_run", {
    runId,
    supersededByAnalysisRunId,
  });
}

// --- Sprint 8 mapping-review commands ----------------------------------------------
// Reads + the §7.5 decision write. The decision POST answers 200 with the
// created row (the S7 sync-write precedent); a stale `expectedRevision`
// rejects with the service's 409 `decision_revision_conflict` — refetch and
// retry with the current revision.

/**
 * One assessment's candidates across all its artifacts (T-16 scoped),
 * optionally filtered to one artifact that must belong to THIS assessment —
 * any other filter value is the service's `artifact_not_found` 404.
 */
export function listAssessmentMappingCandidates(
  assessmentId: string,
  artifactId?: string,
): Promise<MappingCandidateList> {
  return invoke<MappingCandidateList>("list_assessment_mapping_candidates", {
    assessmentId,
    artifactId: artifactId ?? null,
  });
}

/** One candidate plus its cited sections in `sequence_index` order. */
export function getMappingCandidate(candidateId: string): Promise<MappingCandidateDetail> {
  return invoke<MappingCandidateDetail>("get_mapping_candidate", { candidateId });
}

/**
 * Records the analyst decision (§7.5): one optimistic-concurrency write
 * answering the created row. A stale `expectedRevision` rejects with 409.
 */
export function decideMappingCandidate(
  candidateId: string,
  status: DecisionStatus,
  notes: string | null,
  expectedRevision: number,
): Promise<AnalystDecisionOut> {
  return invoke<AnalystDecisionOut>("decide_mapping_candidate", {
    candidateId,
    status,
    notes,
    expectedRevision,
  });
}

/** The candidate's append-only decision history, revision DESC (§7.5). */
export function listMappingCandidateDecisions(candidateId: string): Promise<DecisionHistory> {
  return invoke<DecisionHistory>("list_mapping_candidate_decisions", { candidateId });
}

/** The assessment's six D-019 coverage signals per target (§8.1). */
export function getAssessmentCoverageSignals(assessmentId: string): Promise<CoverageSignalsList> {
  return invoke<CoverageSignalsList>("get_assessment_coverage_signals", { assessmentId });
}

// --- Sprint 5 model management ---------------------------------------------------

/**
 * Imports a local GGUF file chosen through the native file dialog. The path
 * exists only to be forwarded to Rust and on to the service (which
 * re-validates it, sniff-validates the container, and hashes the file): it is
 * stored server-side and never appears in any response (SECURITY T-10).
 * `role` must be a known `ModelRole`; the service re-validates everything.
 */
export function importModel(path: string, role: ModelRole): Promise<ModelImportResult> {
  return invoke<ModelImportResult>("import_model", { path, role });
}

export function listModels(): Promise<ModelInventory> {
  return invoke<ModelInventory>("list_models");
}

export function getModel(id: string): Promise<ModelSummary> {
  return invoke<ModelSummary>("get_model", { id });
}

/**
 * Starts the model for its recorded role (supervised stop-then-start). The
 * service answers only after the load finished -- up to minutes for a 7B
 * model on CPU, so callers must keep the busy state up throughout.
 */
export function startModel(id: string): Promise<RuntimeStatus> {
  return invoke<RuntimeStatus>("start_model", { id });
}

export function stopModel(id: string): Promise<RuntimeStatus> {
  return invoke<RuntimeStatus>("stop_model", { id });
}

/**
 * One bounded real capability check for the model. An `unhealthy` answer is
 * a resolved status, not a rejection; only transport/service failures reject.
 */
export function checkModelHealth(id: string): Promise<ModelHealthStatus> {
  return invoke<ModelHealthStatus>("check_model_health", { id });
}

// --- Sprint 6 hardware detection ---------------------------------------------------

/**
 * The last detected hardware (structural: served from the service's cache when
 * present). A cold cache triggers one fresh detection, which may run the
 * platform's own bounded local probes; the explicit re-detect is
 * `refreshHardware` -- staleness is never fixed by re-getting.
 */
export function getHardware(): Promise<HardwareInfo> {
  return invoke<HardwareInfo>("get_hardware");
}

/** Explicit re-detection: always runs the probes and rewrites the service cache. */
export function refreshHardware(): Promise<HardwareInfo> {
  return invoke<HardwareInfo>("refresh_hardware");
}

// --- Sprint 6 recommendations (S6-06) -----------------------------------------------

/**
 * The hardware-aware recommendation report for THIS machine (pure
 * computation over the shipped catalog + the service's cached hardware
 * snapshot). Structural: never contacts a model child or the network.
 */
export function getRecommendations(): Promise<RecommendationReport> {
  return invoke<RecommendationReport>("get_recommendations");
}

/**
 * The same math on a synthetic profile (the 32 GB / 288 GB owner
 * targets). Unknown profile ids are a service 404 `profile_unknown`.
 */
export function getProfileRecommendations(profileId: string): Promise<RecommendationReport> {
  return invoke<RecommendationReport>("get_profile_recommendations", { profileId });
}

// --- Sprint 6 catalog listing + external endpoints (S6-07) ---------------------------

/**
 * The curated catalog with installed state (manifest + one local DB read on
 * the service side -- structural, no network).
 */
export function getModelCatalog(): Promise<ModelCatalog> {
  return invoke<ModelCatalog>("get_model_catalog");
}

/** Every registered external endpoint (structural: a local DB read). */
export async function listEndpoints(): Promise<Endpoint[]> {
  const result = await invoke<EndpointList>("list_endpoints");
  return result.endpoints;
}

/**
 * Registers an external endpoint. Loopback-only is enforced on both sides
 * (client-side pre-check + service validation); no credential field exists.
 */
export function registerEndpoint(args: {
  displayName: string;
  backend: string;
  baseUrl: string;
  capabilities: string;
}): Promise<Endpoint> {
  return invoke<Endpoint>("register_endpoint", {
    displayName: args.displayName,
    backend: args.backend,
    baseUrl: args.baseUrl,
    capabilities: args.capabilities,
  });
}

/**
 * One bounded real health check. An `unreachable`/`unhealthy` answer is a
 * resolved status, not a rejection; only transport/service failures reject.
 */
export function checkEndpointHealth(endpointId: string): Promise<Endpoint> {
  return invoke<Endpoint>("check_endpoint_health", { endpointId });
}

/**
 * Attaches the endpoint to a role (generation or embedding). The role must be
 * one of the endpoint's declared capabilities.
 */
export function attachEndpoint(endpointId: string, role: ModelRole): Promise<AttachResult> {
  return invoke<AttachResult>("attach_endpoint", { endpointId, role });
}

/** Removes the registration. An endpoint in active use must be stopped first. */
export async function deleteEndpoint(endpointId: string): Promise<void> {
  await invoke<Record<string, unknown>>("delete_endpoint", { endpointId });
}

// --- Sprint 6 secure downloads (S6-04) ----------------------------------------------

/**
 * Starts downloading a curated-catalog entry. This POST IS the user's approval
 * (the UI confirms first); the transfer runs in the service's background and
 * is polled structurally with `getDownloadStatus`.
 */
export function startCatalogDownload(modelId: string): Promise<DownloadStarted> {
  return invoke<DownloadStarted>("start_catalog_download", { modelId });
}

/**
 * Structural poll of a download: state machine + byte counts, never a path
 * (SECURITY T-10). Answers immediately from the service's in-memory records.
 */
export function getDownloadStatus(downloadId: string): Promise<DownloadStatus> {
  return invoke<DownloadStatus>("get_download_status", { downloadId });
}

/**
 * Requests cancellation; the worker stops at the next chunk boundary and the
 * resumable `.part` is retained. Cancelling a terminal download is a no-op
 * returning its status.
 */
export function cancelDownload(downloadId: string): Promise<DownloadStatus> {
  return invoke<DownloadStatus>("cancel_download", { downloadId });
}

/**
 * Starts a direct-URL model download (this POST IS the approval). Either an
 * expected checksum (enforced against the computed digest before anything is
 * registered) or the explicit `acknowledgeUnverified` acknowledgment is
 * required (PD-026); progress is polled with `getDownloadStatus`.
 */
export function importModelUrl(args: {
  url: string;
  role: ModelRole;
  displayName?: string;
  expectedSha256?: string;
  acknowledgeUnverified?: boolean;
}): Promise<DownloadStarted> {
  return invoke<DownloadStarted>("import_model_url", {
    url: args.url,
    role: args.role,
    displayName: args.displayName ?? null,
    expectedSha256: args.expectedSha256 ?? null,
    acknowledgeUnverified: args.acknowledgeUnverified ?? false,
  });
}
