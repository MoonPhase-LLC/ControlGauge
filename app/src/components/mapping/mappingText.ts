import type { AnalysisStatus, DecisionStatus, RelationshipType, SectionOutcome } from "@/service/types";
import { classificationDisplay } from "@/components/evidence/evidenceText";

// Plain-language wording for the mapping-review UI (S8_SPEC §9), mirroring
// `evidenceText.ts`. Every code below is a fixed service category — sanitized
// structural metadata only, never evidence, prompt, or model-output content
// (T-10). Unknown values are impossible (DB CHECK) but are still never shown
// raw: they fall back to generic text.

/**
 * The closed stop-reason vocabulary (`ANALYSIS_STOP_REASONS`,
 * `service/src/controlgauge_service/db/models.py`). The service's TS shape
 * carries `stop_reason: string | null` without its own union, so this tuple
 * is the UI's pinned copy — the message map below is exhaustive over it and
 * the test suite keeps the two in sync.
 */
export const ANALYSIS_STOP_REASONS = [
  "model_not_ready",
  "embedding_model_not_ready",
  "embedding_index_unavailable",
  "framework_data_missing",
  "cancelled_by_user",
  "service_restart",
  "coordinator_error",
] as const;

/**
 * The closed per-section failure vocabulary (`ANALYSIS_FAILURE_CATEGORIES`,
 * `service/src/controlgauge_service/db/models.py`) — the classification
 * attempt categories plus the framework-data and embedding categories the
 * run lifecycle adds.
 */
export const ANALYSIS_FAILURE_CATEGORIES = [
  "model_not_ready",
  "framework_data_missing",
  "invalid_output",
  "request_timeout",
  "transport_error",
  "child_exited",
  "server_error",
  "auth_rejected",
  "context_too_small",
  "input_too_long",
  "embedding_index_unavailable",
  "embedding_failed",
] as const;

/** Badge tones shared by every mapping badge (a superset of the evidence
 * panel's four: terminal-but-neutral states render muted). */
export type Tone = "progress" | "ok" | "warning" | "error" | "muted";

export const TONE_CLASSES: Record<Tone, string> = {
  progress: "border-border text-muted-foreground",
  ok: "border-emerald-600/40 text-emerald-700 dark:text-emerald-400",
  warning: "border-amber-600/40 text-amber-700 dark:text-amber-400",
  error: "border-destructive/50 text-destructive",
  muted: "border-border text-muted-foreground",
};

/** Display names for the seven run statuses (§9.2's fixed badge set). */
export const ANALYSIS_STATUS_LABELS: Record<AnalysisStatus, string> = {
  queued: "Queued",
  running: "Running",
  succeeded: "Succeeded",
  partially_succeeded: "Partial",
  failed: "Failed",
  cancelled: "Cancelled",
  interrupted: "Interrupted",
};

export function analysisStatusTone(status: AnalysisStatus): Tone {
  switch (status) {
    case "queued":
    case "running":
      return "progress";
    case "succeeded":
      return "ok";
    case "partially_succeeded":
    case "interrupted":
      return "warning";
    case "failed":
      return "error";
    default:
      return "muted";
  }
}

/** The four terminal statuses — a run stops being polled / acted on here. */
const TERMINAL_STATUSES: readonly AnalysisStatus[] = [
  "succeeded",
  "partially_succeeded",
  "failed",
  "cancelled",
  "interrupted",
];

export function isTerminalStatus(status: AnalysisStatus): boolean {
  return TERMINAL_STATUSES.includes(status);
}

/** The statuses the supersession endpoint accepts as a replacement (§7.4.4). */
export function isReplacementStatus(status: AnalysisStatus): boolean {
  return status === "succeeded" || status === "partially_succeeded";
}

const STOP_REASONS: Record<(typeof ANALYSIS_STOP_REASONS)[number], string> = {
  model_not_ready: "The generation model was not available.",
  embedding_model_not_ready: "The embedding model was not available.",
  embedding_index_unavailable: "The embedding index could not be prepared.",
  framework_data_missing: "The assessment's framework catalog has no usable control text.",
  cancelled_by_user: "Cancelled by the analyst.",
  service_restart: "The local service restarted before the run finished.",
  coordinator_error: "The analysis coordinator reported an internal error.",
};

/** Fixed plain-language wording for a run's `stop_reason` — never a raw code
 * (T-10). Null before any stop; unknown values fall back to generic text. */
export function describeStopReason(reason: string | null): string | null {
  if (!reason) return null;
  return (
    (STOP_REASONS as Record<string, string>)[reason] ?? "The run stopped before completing."
  );
}

const FAILURE_CATEGORIES: Record<(typeof ANALYSIS_FAILURE_CATEGORIES)[number], string> = {
  model_not_ready: "The generation model is not running.",
  framework_data_missing: "The framework catalog has no usable control text for this section.",
  invalid_output: "The model returned an unusable answer, and the retry did not help.",
  request_timeout: "Analysis took longer than the time limit.",
  transport_error: "The analysis model could not be reached.",
  child_exited: "The analysis model stopped unexpectedly.",
  server_error: "The analysis service reported an internal error.",
  auth_rejected: "The analysis model rejected its credentials.",
  context_too_small: "The model's context window is too small for this section.",
  input_too_long: "The section text exceeded what the model can process.",
  embedding_index_unavailable: "The embedding index could not be prepared.",
  embedding_failed: "Section text could not be embedded.",
};

/** Fixed plain-language wording for a section's `failure_category` — never a
 * raw code, never section content (T-10). */
export function describeFailureCategory(category: string | null): string {
  if (!category) return "The section could not be analyzed.";
  return (
    (FAILURE_CATEGORIES as Record<string, string>)[category] ??
    "The section could not be analyzed."
  );
}

/** Display names for the four relationship values, with their fixed badge
 * tones (§9.3: "4 fixed tones"). */
export const RELATIONSHIP_LABELS: Record<RelationshipType, string> = {
  SUPPORTS: "Supports",
  PARTIALLY_SUPPORTS: "Partially supports",
  REFERENCES: "References",
  CONFLICTS_WITH: "Conflicts with",
};

export function relationshipTone(relationship: RelationshipType): Tone {
  switch (relationship) {
    case "SUPPORTS":
      return "ok";
    case "PARTIALLY_SUPPORTS":
      return "warning";
    case "REFERENCES":
      return "muted";
    case "CONFLICTS_WITH":
      return "error";
  }
}

/** Display names for the three decision statuses (§9.3's badge wording). */
export const DECISION_STATUS_LABELS: Record<DecisionStatus, string> = {
  approved: "Approved",
  rejected: "Rejected",
  needs_review: "Needs review",
};

export function decisionTone(status: DecisionStatus): Tone {
  switch (status) {
    case "approved":
      return "ok";
    case "rejected":
      return "error";
    default:
      return "warning";
  }
}

/** Display names for the six per-section outcomes (progress facts, §3.3). */
export const SECTION_OUTCOME_LABELS: Record<SectionOutcome, string> = {
  pending: "Pending",
  running: "Analyzing",
  no_candidates_retrieved: "No mappings retrieved",
  evaluated_no_mappings: "No mappings found",
  evaluated_with_mappings: "Mappings found",
  failed: "Failed",
};

/** The per-section outcomes that count as done for the §9.2 progress chip
 * (`x/y sections`): every outcome except the two in-progress ones. */
export function isSectionDone(outcome: SectionOutcome): boolean {
  return outcome !== "pending" && outcome !== "running";
}

/** Optional note cap, mirroring `service.routes.mapping`'s §7.5 body bound. */
export const DECISION_NOTES_MAX = 2000;

// --- Standing captions (§9.3, COMPLIANCE_MODEL §4 wording discipline) --------

/** Rendered verbatim at the top of the candidate review list. */
export const CAPTION_AUTHORITY =
  "AI suggestions are never authoritative — every mapping requires an explicit analyst decision.";

/** Rendered verbatim beside the confidence display. */
export const CAPTION_CONFIDENCE =
  "Confidence is a model-reported, untrusted signal. It never gates any action.";

/** The standing "Older analysis" flag copy (§9.3, D-021 verbatim). */
export const OLDER_ANALYSIS_COPY =
  "Based on a superseded analysis run. Re-confirm, replace, or withdraw this decision; coverage is not silently revoked.";

/** The revision-conflict message (§9.5). */
export const REVISION_CONFLICT_COPY =
  "This mapping changed while you were deciding — review the current state.";

/** The supersede confirmation dialog's D-021 restatement (§9.2). */
export const SUPERSEDE_COPY =
  "The older run's approved mappings keep counting toward coverage and stay flagged “older analysis”.";

// --- Small formatting helpers -------------------------------------------------

/** The shortened run id used in run linkage and provenance lines (§9.3). */
export function runIdPrefix(id: string): string {
  return id.slice(0, 8);
}

/** "local model" | "external endpoint" for the two closed provider kinds. */
export function providerKind(provider: string | null): string | null {
  if (provider === "local_model") return "local model";
  if (provider === "external_endpoint") return "external endpoint";
  return null;
}

/**
 * The confidence display (§9.3): the model-reported value verbatim with the
 * fixed "(model-reported)" qualifier — display-only, gates nothing (T-20).
 */
export function confidenceText(confidence: number | null): string | null {
  if (confidence === null) return null;
  return `confidence ${confidence} (model-reported)`;
}

// --- S9-07: factual evidence-type labels on mapping candidates -----------------

/** The filter/badge sentinel for an artifact with no stored
 * classification. Not a member of the classification vocabulary (DB
 * CHECK), so it can never collide with a real value. */
export const UNCLASSIFIED_FILTER_VALUE = "unclassified";

/**
 * The factual evidence-type label for an artifact's stored classification:
 * the evidence UI's display name (`evidenceText.classificationDisplay`),
 * or "Unclassified" when the artifact carries none. Factual only — it says
 * what the document was classified AS, never what that type proves (OQ C-5
 * stays with the owner).
 */
export function evidenceTypeLabel(classification: string | null | undefined): string {
  return classificationDisplay(classification ?? null) ?? "Unclassified";
}
