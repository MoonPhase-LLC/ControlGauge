import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { CLASSIFICATION_LABELS } from "@/components/evidence/evidenceText";
import type { Artifact, DecisionStatus, MappingCandidateOut, RelationshipType } from "@/service/types";
import { CandidateDetail, ClassificationBadge } from "./CandidateDetail";
import {
  ANALYSIS_STATUS_LABELS,
  CAPTION_AUTHORITY,
  CAPTION_CONFIDENCE,
  DECISION_STATUS_LABELS,
  RELATIONSHIP_LABELS,
  TONE_CLASSES,
  UNCLASSIFIED_FILTER_VALUE,
  confidenceText,
  decisionTone,
  evidenceTypeLabel,
  relationshipTone,
  runIdPrefix,
} from "./mappingText";

// The §9.3 candidate review list: one row per suggested mapping with the
// fixed relationship/decision badges and the standing captions, filterable
// by artifact and decision status. Identifiers, titles and run ids are
// structural metadata; the reasoning detail stays behind the expansion.

/** The Q2 default sort: needs-review first, then newest, id as tiebreak. */
function sortCandidates(candidates: MappingCandidateOut[]): MappingCandidateOut[] {
  const needsReview = (c: MappingCandidateOut): boolean =>
    c.current_decision === null || c.current_decision.status === "needs_review";
  return [...candidates].sort((a, b) => {
    const na = needsReview(a) ? 0 : 1;
    const nb = needsReview(b) ? 0 : 1;
    if (na !== nb) return na - nb;
    if (a.created_at !== b.created_at) return a.created_at < b.created_at ? 1 : -1;
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
  });
}

export function CandidateSection({
  artifacts,
  candidates,
  onChanged,
}: {
  artifacts: Artifact[];
  candidates: MappingCandidateOut[];
  /** Called after any decision write so the panel can re-list everything. */
  onChanged: () => void;
}) {
  const [artifactFilter, setArtifactFilter] = useState("");
  const [decisionFilter, setDecisionFilter] = useState("");
  const [evidenceTypeFilter, setEvidenceTypeFilter] = useState("");
  const [openId, setOpenId] = useState<string | null>(null);

  /** Candidate id -> source artifact's stored classification (S9-07). */
  const classificationById = useMemo(
    () => new Map(artifacts.map((artifact) => [artifact.id, artifact.classification])),
    [artifacts],
  );

  const sorted = useMemo(() => sortCandidates(candidates), [candidates]);
  const filtered = sorted.filter((c) => {
    if (artifactFilter !== "" && c.artifact_id !== artifactFilter) return false;
    if (
      decisionFilter !== "" &&
      (c.current_decision?.status ?? "needs_review") !== (decisionFilter as DecisionStatus)
    )
      return false;
    if (evidenceTypeFilter !== "") {
      const classification = classificationById.get(c.artifact_id) ?? null;
      if (evidenceTypeFilter === UNCLASSIFIED_FILTER_VALUE) return classification === null;
      return classification === evidenceTypeFilter;
    }
    return true;
  });

  /** The evidence types actually present among the listed candidates'
   * artifacts, in taxonomy order, with "Unclassified" last (S9-07). */
  const evidenceTypeOptions = useMemo(() => {
    const present = new Set<string>();
    for (const candidate of candidates) {
      const classification = classificationById.get(candidate.artifact_id) ?? null;
      present.add(classification ?? UNCLASSIFIED_FILTER_VALUE);
    }
    const ordered = Object.keys(CLASSIFICATION_LABELS).filter((value) => present.has(value));
    if (present.has(UNCLASSIFIED_FILTER_VALUE)) ordered.push(UNCLASSIFIED_FILTER_VALUE);
    return ordered;
  }, [candidates, classificationById]);

  /** The empty-state subject: the active evidence type's display name. */
  const evidenceTypeEmptyLabel =
    evidenceTypeFilter === ""
      ? null
      : evidenceTypeLabel(
          evidenceTypeFilter === UNCLASSIFIED_FILTER_VALUE ? null : evidenceTypeFilter,
        );

  return (
    <section aria-labelledby="mapping-candidates" className="flex flex-col gap-3">
      <h3 id="mapping-candidates" className="text-sm font-medium">
        Suggested mappings ({candidates.length})
      </h3>
      <p className="text-sm text-muted-foreground">{CAPTION_AUTHORITY}</p>
      <p className="text-sm text-muted-foreground">{CAPTION_CONFIDENCE}</p>

      {candidates.length > 0 ? (
        <div className="flex flex-wrap items-center gap-3">
          <NativeSelect
            aria-label="Filter by artifact"
            value={artifactFilter}
            onChange={(e) => setArtifactFilter(e.target.value)}
          >
            <NativeSelectOption value="">All artifacts</NativeSelectOption>
            {artifacts.map((artifact) => (
              <NativeSelectOption key={artifact.id} value={artifact.id}>
                {artifact.filename}
              </NativeSelectOption>
            ))}
          </NativeSelect>
          <NativeSelect
            aria-label="Filter by decision"
            value={decisionFilter}
            onChange={(e) => setDecisionFilter(e.target.value)}
          >
            <NativeSelectOption value="">All decisions</NativeSelectOption>
            {(Object.entries(DECISION_STATUS_LABELS) as [DecisionStatus, string][]).map(
              ([value, label]) => (
                <NativeSelectOption key={value} value={value}>
                  {label}
                </NativeSelectOption>
              ),
            )}
          </NativeSelect>
          <NativeSelect
            aria-label="Filter by evidence type"
            value={evidenceTypeFilter}
            onChange={(e) => setEvidenceTypeFilter(e.target.value)}
          >
            <NativeSelectOption value="">All</NativeSelectOption>
            {evidenceTypeOptions.map((value) => (
              <NativeSelectOption key={value} value={value}>
                {evidenceTypeLabel(value === UNCLASSIFIED_FILTER_VALUE ? null : value)}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </div>
      ) : null}

      {candidates.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No mappings have been suggested yet. Run an analysis above, then review what it finds.
        </p>
      ) : filtered.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {evidenceTypeEmptyLabel !== null
            ? `No candidates from ${evidenceTypeEmptyLabel} evidence.`
            : "No mappings match the current filters."}
        </p>
      ) : (
        <ul className="flex flex-col divide-y rounded-lg border">
          {filtered.map((candidate) => (
            <li key={candidate.id} className="flex flex-col gap-2 p-3" data-testid="candidate-row">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0">
                  <p className="font-medium">
                    <span data-testid="candidate-identifier">
                      {candidate.enhancement_identifier ?? candidate.control_identifier}
                    </span>
                    <span className="ml-2 text-sm font-normal text-muted-foreground">
                      {candidate.control_title}
                    </span>
                  </p>
                  <p className="text-xs text-muted-foreground" data-testid="candidate-meta">
                    {confidenceText(candidate.confidence)}
                    {candidate.confidence !== null ? " · " : ""}
                    {runLinkage(candidate)}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <ClassificationBadge
                    classification={classificationById.get(candidate.artifact_id) ?? null}
                  />
                  <RelationshipBadge relationship={candidate.relationship_type} />
                  <DecisionBadge decision={candidate.current_decision} />
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => setOpenId(openId === candidate.id ? null : candidate.id)}
                    aria-expanded={openId === candidate.id}
                  >
                    {openId === candidate.id ? "Hide review" : "Review"}
                  </Button>
                </div>
              </div>
              {openId === candidate.id ? (
                <CandidateDetail
                  candidate={candidate}
                  onChanged={onChanged}
                  classification={classificationById.get(candidate.artifact_id) ?? null}
                />
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** The §9.3 run linkage: run id prefix + run status, or the manual-entry
 * note for a candidate with no run (analyst rows carry null here). */
function runLinkage(candidate: MappingCandidateOut): string {
  if (candidate.analysis_run_id === null) return "Analyst-added";
  const runStatus = candidate.run_status ? ANALYSIS_STATUS_LABELS[candidate.run_status] : null;
  return `Run ${runIdPrefix(candidate.analysis_run_id)} · ${runStatus ?? "unknown state"}`;
}

export function RelationshipBadge({ relationship }: { relationship: RelationshipType }) {
  return (
    <span
      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium ${TONE_CLASSES[relationshipTone(relationship)]}`}
    >
      {RELATIONSHIP_LABELS[relationship]}
    </span>
  );
}

/** The current decision badge (§9.5): a missing decision row renders as the
 * needs-review-by-definition default, never as a needs_review row. */
export function DecisionBadge({
  decision,
}: {
  decision: MappingCandidateOut["current_decision"];
}) {
  const label = decision ? DECISION_STATUS_LABELS[decision.status] : "Needs review";
  const tone = decision ? decisionTone(decision.status) : "warning";
  return (
    <span
      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium ${TONE_CLASSES[tone]}`}
    >
      {label}
    </span>
  );
}
