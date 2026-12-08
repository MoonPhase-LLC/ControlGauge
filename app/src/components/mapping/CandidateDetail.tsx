import { useCallback, useEffect, useRef, useState } from "react";
import { ErrorNotice } from "@/components/screen";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  decideMappingCandidate,
  getMappingCandidate,
  listArtifactAnalysisRuns,
} from "@/service/commands";
import { asServiceCallError, describeServiceError } from "@/service/errors";
import type {
  AnalysisRunOut,
  DecisionStatus,
  MappingCandidateDetail,
  MappingCandidateOut,
} from "@/service/types";
import {
  DECISION_NOTES_MAX,
  DECISION_STATUS_LABELS,
  OLDER_ANALYSIS_COPY,
  REVISION_CONFLICT_COPY,
  TONE_CLASSES,
  evidenceTypeLabel,
  providerKind,
  runIdPrefix,
} from "./mappingText";
import { classificationTone } from "@/components/evidence/evidenceText";

// The expanded candidate detail (S8_SPEC §9.3/§9.5): the reasoning summary
// and cited-section locators are model output — inert plain text only, never
// markup (T-21). The provenance line joins the candidate's run against the
// artifact's run list (the frozen §8 candidate shape carries only
// `run_status`/`run_superseded`, so display name / framework / prompt /
// top-N come from `AnalysisRunOut`). Citations carry locator only in that
// shape — the blockquoted plain text IS the locator; section content is not
// re-fetched here.

function isRevisionConflict(err: unknown): boolean {
  const e = asServiceCallError(err);
  return e?.kind === "api_error" && e.code === "decision_revision_conflict";
}

/** The S9-07 factual evidence-type badge: the source artifact's stored
 * classification in the evidence UI's display name ("Unclassified" when
 * none). Says what the document was classified AS — never what that type
 * proves (OQ C-5 stays with the owner). */
export function ClassificationBadge({ classification }: { classification: string | null }) {
  return (
    <span
      data-testid="candidate-classification"
      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium ${TONE_CLASSES[classificationTone(classification)]}`}
    >
      {evidenceTypeLabel(classification)}
    </span>
  );
}

export function CandidateDetail({
  candidate,
  onChanged,
  classification = null,
}: {
  candidate: MappingCandidateOut;
  /** Called after a recorded decision so the panel re-lists everything. */
  onChanged: () => void;
  /** The source artifact's stored classification (S9-07 badge in the
   * detail header); the review list always supplies it. */
  classification?: string | null;
}) {
  const [detail, setDetail] = useState<MappingCandidateDetail | null>(null);
  const [detailError, setDetailError] = useState<unknown>(null);
  const [run, setRun] = useState<AnalysisRunOut | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const load = useCallback(async () => {
    try {
      const result = await getMappingCandidate(candidate.id);
      if (!mounted.current) return;
      setDetail(result);
      setDetailError(null);
    } catch (err) {
      if (mounted.current) setDetailError(err);
    }
  }, [candidate.id]);

  useEffect(() => {
    void load();
  }, [load]);

  // Provenance join: the artifact's run list, filtered to this candidate's
  // run. A miss (never expected — the FK is RESTRICT) degrades to a reduced
  // line rather than an error.
  useEffect(() => {
    let cancelled = false;
    if (candidate.analysis_run_id === null) return;
    listArtifactAnalysisRuns(candidate.artifact_id)
      .then((list) => {
        if (cancelled || !mounted.current) return;
        setRun(list.analysis_runs.find((r) => r.id === candidate.analysis_run_id) ?? null);
      })
      .catch(() => {
        if (mounted.current) setRun(null);
      });
    return () => {
      cancelled = true;
    };
  }, [candidate.analysis_run_id, candidate.artifact_id]);

  if (detailError) {
    return (
      <ErrorNotice
        title="The mapping detail could not be loaded"
        error={detailError}
        onRetry={() => void load()}
      />
    );
  }

  const reasoning = detail?.reasoning_summary ?? candidate.reasoning_summary;
  const citations = detail?.citations ?? [];
  const superseded = (detail ?? candidate).run_superseded;

  return (
    <div className="flex flex-col gap-3" aria-label="Mapping detail" data-testid="candidate-detail">
      <div className="flex flex-wrap items-center gap-2" data-testid="candidate-detail-header">
        <ClassificationBadge classification={classification} />
      </div>
      {superseded ? (
        <div
          role="note"
          data-testid="older-analysis-flag"
          className="rounded-md border border-amber-600/40 bg-amber-500/5 p-2 text-sm text-amber-700 dark:text-amber-400"
        >
          <p className="font-medium">Older analysis</p>
          <p>{OLDER_ANALYSIS_COPY}</p>
        </div>
      ) : null}

      {reasoning ? (
        <div className="flex flex-col gap-1">
          <p className="text-xs font-medium text-muted-foreground">Why this mapping was suggested</p>
          {/* Inert plain text (T-21): a React text node, never markup. */}
          <p className="text-sm whitespace-pre-wrap break-words" data-testid="reasoning-summary">
            {reasoning}
          </p>
        </div>
      ) : null}

      {citations.length > 0 ? (
        <div className="flex flex-col gap-2">
          <p className="text-xs font-medium text-muted-foreground">Cited sections</p>
          <ul className="flex flex-col gap-2">
            {citations.map((citation) => (
              <li key={citation.artifact_section_id} className="rounded-md bg-muted/50 p-2">
                <blockquote className="border-l-2 pl-2 text-sm whitespace-pre-wrap break-words">
                  {citation.locator}
                </blockquote>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {candidate.analysis_run_id !== null ? (
        <p className="text-xs text-muted-foreground" data-testid="run-provenance">
          {provenanceLine(candidate, run)}
        </p>
      ) : null}

      <DecisionForm candidate={candidate} onChanged={onChanged} />
    </div>
  );
}

/** The §9.3 provenance line. Falls back to the run-id prefix and the
 * candidate's own retrieval method when the run join found nothing. */
function provenanceLine(candidate: MappingCandidateOut, run: AnalysisRunOut | null): string {
  const parts = [`Run ${runIdPrefix(candidate.analysis_run_id ?? "")}`];
  if (run) {
    const kind = providerKind(run.model_provider);
    parts.push(`model ${run.model_display_name ?? "unidentified"}`);
    if (kind) parts.push(kind);
    parts.push(`framework ${run.framework_version}`);
    parts.push(`prompt v${run.prompt_template_version}`);
  }
  if (candidate.retrieval_method) parts.push(`retrieval ${candidate.retrieval_method}`);
  if (run) parts.push(`top-${run.retrieval_top_n}`);
  return parts.join(" · ");
}

/**
 * The §9.5 decision affordance: three explicit statuses plus optional notes
 * (≤2000, live counter), each write carrying the candidate's current
 * `revision` as `expected_revision`. On the service's 409
 * `decision_revision_conflict` the candidate is refetched and the conflict
 * is announced — the analyst's draft stays on screen and nothing is
 * resubmitted silently.
 */
function DecisionForm({
  candidate,
  onChanged,
}: {
  candidate: MappingCandidateOut;
  onChanged: () => void;
}) {
  const [notes, setNotes] = useState("");
  const [deciding, setDeciding] = useState(false);
  const [conflict, setConflict] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const counterId = `decision-notes-counter-${candidate.id}`;
  const mounted = useRef(true);
  // The candidate's current revision (0 = no decision row yet) — refreshed
  // from the service whenever a write conflicts.
  const [revision, setRevision] = useState(candidate.current_decision?.revision ?? 0);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const currentLabel = candidate.current_decision
    ? DECISION_STATUS_LABELS[candidate.current_decision.status]
    : DECISION_STATUS_LABELS.needs_review;

  async function decide(status: DecisionStatus) {
    if (deciding) return;
    setDeciding(true);
    setConflict(false);
    setActionError(null);
    const trimmed = notes.trim();
    try {
      const decision = await decideMappingCandidate(
        candidate.id,
        status,
        trimmed ? trimmed : null,
        revision,
      );
      if (!mounted.current) return;
      // The created row carries revision = max + 1; a follow-up decision
      // from this open form carries it forward.
      setRevision(decision.revision);
      onChanged();
    } catch (err) {
      if (!mounted.current) return;
      if (isRevisionConflict(err)) {
        // Someone else decided first: refetch, adopt the current revision,
        // and tell the analyst — never resubmit, never overwrite.
        try {
          const fresh = await getMappingCandidate(candidate.id);
          if (!mounted.current) return;
          setRevision(fresh.current_decision?.revision ?? 0);
        } catch {
          // The refetch failing leaves the stale revision; the next write
          // simply conflicts again and re-informs.
        }
        setConflict(true);
      } else {
        setActionError(err);
      }
    } finally {
      if (mounted.current) setDeciding(false);
    }
  }

  return (
    <div
      data-testid="decision-form"
      className="flex flex-col gap-2 rounded-lg border bg-muted/30 p-3"
    >
      <p className="text-sm font-medium">Your decision</p>
      <p className="text-xs text-muted-foreground" data-testid="decision-current">
        Current status: {currentLabel} (revision {revision})
      </p>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`decision-notes-${candidate.id}`}>Notes (optional)</Label>
        <Textarea
          id={`decision-notes-${candidate.id}`}
          value={notes}
          maxLength={DECISION_NOTES_MAX}
          onChange={(e) => setNotes(e.target.value)}
          disabled={deciding}
          aria-describedby={counterId}
          placeholder="Why this decision — kept with the decision record."
        />
        <p id={counterId} className="text-xs text-muted-foreground" aria-live="polite">
          {notes.length} / {DECISION_NOTES_MAX}
        </p>
      </div>
      {conflict ? (
        <p role="alert" className="text-sm text-destructive" data-testid="decision-conflict">
          {REVISION_CONFLICT_COPY}
        </p>
      ) : null}
      {actionError !== null ? (
        <p role="alert" className="text-sm text-destructive">
          {describeServiceError(actionError).message}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          size="sm"
          onClick={() => void decide("approved")}
          disabled={deciding}
        >
          {deciding ? "Saving…" : "Approve"}
        </Button>
        <Button
          type="button"
          size="sm"
          variant="destructive"
          onClick={() => void decide("rejected")}
          disabled={deciding}
        >
          Reject
        </Button>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => void decide("needs_review")}
          disabled={deciding}
        >
          Needs review
        </Button>
      </div>
    </div>
  );
}
