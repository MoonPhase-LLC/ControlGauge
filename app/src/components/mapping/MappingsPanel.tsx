import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Loader2, Waypoints } from "lucide-react";
import { ErrorNotice } from "@/components/screen";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import {
  cancelAnalysisRun,
  createArtifactAnalysisRun,
  getAssessmentCoverageSignals,
  listArtifactAnalysisRuns,
  listArtifacts,
  listAssessmentMappingCandidates,
  supersedeAnalysisRun,
} from "@/service/commands";
import { describeServiceError } from "@/service/errors";
import type {
  AnalysisRunOut,
  AnalysisStatus,
  Artifact,
  CoverageSignalsOut,
  MappingCandidateOut,
} from "@/service/types";
import { CandidateSection } from "./CandidateSection";
import { CoveragePanel } from "./CoveragePanel";
import {
  ANALYSIS_STATUS_LABELS,
  TONE_CLASSES,
  analysisStatusTone,
  describeFailureCategory,
  describeStopReason,
  isReplacementStatus,
  isSectionDone,
  isTerminalStatus,
  runIdPrefix,
  SUPERSEDE_COPY,
  type Tone,
} from "./mappingText";

// Sprint 8 mapping review (S8_SPEC §9): run affordances, candidate review,
// and coverage signals for one assessment. Model names, section locators and
// reasoning summaries are untrusted text: rendered as React text nodes /
// plain blockquotes, never as markup (SECURITY T-21, the evidence/ rule).
//
// SELF-CONTAINED PANEL (documented interpretation of §9.2's "per artifact row
// in EvidencePanel or the MappingsPanel artifact list"): the panel fetches
// the assessment's artifacts itself and renders its own artifact list with
// the run affordances, so `EvidencePanel` stays untouched. Terminal-run
// "candidate count" has no field in `AnalysisRunOut` (the S8-07 surface is
// frozen): it is derived CLIENT-SIDE by grouping
// `list_assessment_mapping_candidates` rows by `analysis_run_id`.

/** Same polling idiom (and interval) as the evidence panel's ingest loop. */
const POLL_MS = 1500;
const ARTIFACT_PAGE = 200;

function StatusBadge({ status }: { status: AnalysisStatus }) {
  const tone = analysisStatusTone(status);
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-medium ${TONE_CLASSES[tone as Tone]}`}
    >
      {tone === "progress" ? <Loader2 aria-hidden="true" className="size-3 animate-spin" /> : null}
      {ANALYSIS_STATUS_LABELS[status]}
    </span>
  );
}

/** The analyzable shape of the create guard (§7.2.1): extracted text exists. */
function analyzable(artifact: Artifact): boolean {
  return (
    (artifact.parse_status === "parsed" || artifact.parse_status === "partial") &&
    artifact.section_count > 0
  );
}

export function MappingsPanel({ assessmentId }: { assessmentId: string }) {
  const [loaded, setLoaded] = useState(false);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [runsByArtifact, setRunsByArtifact] = useState<Record<string, AnalysisRunOut[]>>({});
  const [candidates, setCandidates] = useState<MappingCandidateOut[]>([]);
  const [coverage, setCoverage] = useState<CoverageSignalsOut[]>([]);
  // Per-artifact action errors (analyze/cancel/supersede), surfaced through
  // the shared service-error wording.
  const [actionErrors, setActionErrors] = useState<Record<string, unknown>>({});
  const [analyzingId, setAnalyzingId] = useState<string | null>(null);
  const [supersedingRun, setSupersedingRun] = useState<AnalysisRunOut | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const refresh = useCallback(async () => {
    try {
      const artifactList = await listArtifacts(assessmentId, ARTIFACT_PAGE, 0);
      const runLists = await Promise.all(
        artifactList.artifacts.map((a) => listArtifactAnalysisRuns(a.id)),
      );
      const [candidateList, coverageList] = await Promise.all([
        listAssessmentMappingCandidates(assessmentId),
        getAssessmentCoverageSignals(assessmentId),
      ]);
      if (!mounted.current) return;
      setArtifacts(artifactList.artifacts);
      setRunsByArtifact(
        Object.fromEntries(artifactList.artifacts.map((a, i) => [a.id, runLists[i].analysis_runs])),
      );
      setCandidates(candidateList.candidates);
      setCoverage(coverageList.targets);
      setLoadError(null);
      setLoaded(true);
    } catch (err) {
      if (mounted.current) setLoadError(err);
    }
  }, [assessmentId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // The in-flight poll: while any run is queued/running, re-list everything
  // on the shared interval (the evidence ingest-loop idiom) — runs advance,
  // and candidate rows/counts follow the terminal runs.
  const anyInFlight = useMemo(
    () =>
      Object.values(runsByArtifact).some((runs) =>
        runs.some((r) => r.status === "queued" || r.status === "running"),
      ),
    [runsByArtifact],
  );
  useEffect(() => {
    if (!anyInFlight) return;
    const timer = setInterval(() => void refresh(), POLL_MS);
    return () => clearInterval(timer);
  }, [anyInFlight, refresh]);

  /** Client-side §9.2 candidate count: group the assessment's candidate rows
   * by their run id (no per-run count exists in the frozen S8-07 surface). */
  const candidateCountByRun = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const candidate of candidates) {
      if (candidate.analysis_run_id) {
        counts[candidate.analysis_run_id] = (counts[candidate.analysis_run_id] ?? 0) + 1;
      }
    }
    return counts;
  }, [candidates]);

  const analyze = useCallback(
    async (artifactId: string) => {
      if (analyzingId) return;
      setAnalyzingId(artifactId);
      setActionErrors((prev) => {
        if (!(artifactId in prev)) return prev;
        const next = { ...prev };
        delete next[artifactId];
        return next;
      });
      try {
        // 202 accepted: the poll id only — the refresh below re-lists the
        // queued run and the in-flight interval takes over from there.
        await createArtifactAnalysisRun(artifactId);
        if (!mounted.current) return;
        await refresh();
      } catch (err) {
        if (mounted.current) setActionErrors((prev) => ({ ...prev, [artifactId]: err }));
      } finally {
        if (mounted.current) setAnalyzingId(null);
      }
    },
    [analyzingId, refresh],
  );

  const cancel = useCallback(
    async (artifactId: string, runId: string) => {
      try {
        await cancelAnalysisRun(runId);
        if (!mounted.current) return;
        await refresh();
      } catch (err) {
        if (mounted.current) setActionErrors((prev) => ({ ...prev, [artifactId]: err }));
      }
    },
    [refresh],
  );

  const supersede = useCallback(
    async (artifactId: string, runId: string, supersededByAnalysisRunId: string) => {
      try {
        await supersedeAnalysisRun(runId, supersededByAnalysisRunId);
        if (!mounted.current) return;
        setSupersedingRun(null);
        await refresh();
      } catch (err) {
        if (mounted.current) {
          setSupersedingRun(null);
          setActionErrors((prev) => ({ ...prev, [artifactId]: err }));
        }
      }
    },
    [refresh],
  );

  return (
    <Card>
      <CardHeader className="justify-items-start gap-2">
        <Waypoints aria-hidden="true" className="size-5 text-muted-foreground" />
        <CardTitle>
          <h2>Mappings</h2>
        </CardTitle>
        <CardDescription className="max-w-prose">
          Analyze an artifact to suggest evidence-to-control mappings, then review every
          suggestion below. Suggestions never change coverage on their own — only your explicit
          decisions do.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-6">
        {loadError ? (
          <ErrorNotice title="Mappings could not be loaded" error={loadError} onRetry={() => void refresh()} />
        ) : !loaded ? (
          <p className="text-sm text-muted-foreground">Loading mappings…</p>
        ) : (
          <>
            <section aria-labelledby="mapping-artifacts">
              <h3 id="mapping-artifacts" className="mb-2 text-sm font-medium">
                Analysis runs
              </h3>
              {artifacts.length === 0 ? (
                <p className="text-sm text-muted-foreground">
                  No evidence has been uploaded to this assessment yet.
                </p>
              ) : (
                <ul className="flex flex-col divide-y rounded-lg border" aria-live="polite">
                  {artifacts.map((artifact) => (
                    <ArtifactMappingsRow
                      key={artifact.id}
                      artifact={artifact}
                      runs={runsByArtifact[artifact.id] ?? []}
                      candidateCountByRun={candidateCountByRun}
                      analyzing={analyzingId === artifact.id}
                      superseding={supersedingRun}
                      onAnalyze={() => void analyze(artifact.id)}
                      onCancel={(runId) => void cancel(artifact.id, runId)}
                      onSupersedeOpen={setSupersedingRun}
                      onSupersede={(runId, replacementId) =>
                        void supersede(artifact.id, runId, replacementId)
                      }
                      onSupersedeClose={() => setSupersedingRun(null)}
                    />
                  ))}
                </ul>
              )}
              {artifacts.map((artifact) =>
                actionErrors[artifact.id] ? (
                  <p
                    key={`error-${artifact.id}`}
                    role="alert"
                    className="mt-2 text-sm text-destructive"
                  >
                    {describeServiceError(actionErrors[artifact.id]).message}
                  </p>
                ) : null,
              )}
            </section>

            <CandidateSection
              artifacts={artifacts}
              candidates={candidates}
              onChanged={() => void refresh()}
            />

            <CoveragePanel targets={coverage} />
          </>
        )}
      </CardContent>
    </Card>
  );
}

function ArtifactMappingsRow({
  artifact,
  runs,
  candidateCountByRun,
  analyzing,
  superseding,
  onAnalyze,
  onCancel,
  onSupersedeOpen,
  onSupersede,
  onSupersedeClose,
}: {
  artifact: Artifact;
  runs: AnalysisRunOut[];
  candidateCountByRun: Record<string, number>;
  analyzing: boolean;
  /** The run whose supersede dialog is open (null when none or another row's). */
  superseding: AnalysisRunOut | null;
  onAnalyze: () => void;
  onCancel: (runId: string) => void;
  onSupersedeOpen: (run: AnalysisRunOut) => void;
  onSupersede: (runId: string, supersededByAnalysisRunId: string) => void;
  onSupersedeClose: () => void;
}) {
  const canAnalyze = analyzable(artifact);
  // The service returns runs newest-first; preserve that order.
  const inFlight = runs.filter((r) => r.status === "queued" || r.status === "running");
  const terminal = runs.filter((r) => isTerminalStatus(r.status));
  return (
    <li className="flex flex-col gap-2 p-3" data-testid="mapping-artifact-row">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <p className="font-medium break-all">{artifact.filename}</p>
          <p className="text-xs text-muted-foreground">
            {artifact.format.toUpperCase()} · {artifact.section_count} section
            {artifact.section_count === 1 ? "" : "s"}
          </p>
        </div>
        <span title={canAnalyze ? undefined : "Analysis needs extracted text."}>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={onAnalyze}
            disabled={!canAnalyze || analyzing}
          >
            {analyzing ? <Loader2 aria-hidden="true" className="size-4 animate-spin" /> : null}
            {analyzing ? "Starting…" : "Analyze"}
          </Button>
        </span>
      </div>

      {inFlight.map((run) => (
        <RunChip key={run.id} run={run} onCancel={() => onCancel(run.id)} />
      ))}

      {terminal.length > 0 ? (
        <ul className="flex flex-col gap-1" aria-label={`Analysis runs for ${artifact.filename}`}>
          {terminal.map((run) => (
            <TerminalRunLine
              key={run.id}
              run={run}
              candidateCount={candidateCountByRun[run.id] ?? 0}
              replacements={terminal.filter(
                (other) => other.id !== run.id && isReplacementStatus(other.status),
              )}
              supersedeOpen={superseding?.id === run.id}
              onSupersedeOpen={() => onSupersedeOpen(run)}
              onSupersede={onSupersede}
              onSupersedeClose={onSupersedeClose}
            />
          ))}
        </ul>
      ) : null}
    </li>
  );
}

/** The §9.2 in-flight chip: queued/running + section progress + Cancel. */
function RunChip({ run, onCancel }: { run: AnalysisRunOut; onCancel: () => void }) {
  const done = run.section_results.filter((s) => isSectionDone(s.outcome)).length;
  const total = run.section_results.length;
  return (
    <div
      data-testid="run-chip"
      className="flex flex-wrap items-center gap-2 rounded-md bg-muted/50 px-2 py-1.5 text-sm"
    >
      <Loader2 aria-hidden="true" className="size-3.5 animate-spin text-muted-foreground" />
      <span className="font-medium">{ANALYSIS_STATUS_LABELS[run.status]}</span>
      <span className="text-muted-foreground">
        {done}/{total} sections
      </span>
      <Button type="button" variant="ghost" size="sm" className="ml-auto" onClick={onCancel}>
        Cancel
      </Button>
    </div>
  );
}

/** One terminal run: status badge, fixed stop-reason wording, client-derived
 * candidate count, per-section failure wording, supersede affordance. */
function TerminalRunLine({
  run,
  candidateCount,
  replacements,
  supersedeOpen,
  onSupersedeOpen,
  onSupersede,
  onSupersedeClose,
}: {
  run: AnalysisRunOut;
  candidateCount: number;
  replacements: AnalysisRunOut[];
  supersedeOpen: boolean;
  onSupersedeOpen: () => void;
  onSupersede: (runId: string, supersededByAnalysisRunId: string) => void;
  onSupersedeClose: () => void;
}) {
  const stopReason = describeStopReason(run.stop_reason);
  const failedSections = run.section_results.filter((s) => s.outcome === "failed");
  const canSupersede =
    isReplacementStatus(run.status) && run.superseded_by_analysis_run_id === null;
  return (
    <li className="flex flex-col gap-1 rounded-md bg-muted/30 px-2 py-1.5" data-testid="terminal-run">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <StatusBadge status={run.status} />
        {stopReason ? <span className="text-muted-foreground">{stopReason}</span> : null}
        <span className="ml-auto text-xs text-muted-foreground" data-testid="run-candidate-count">
          {candidateCount === 0 ? "No candidates" : `${candidateCount} candidate${candidateCount === 1 ? "" : "s"}`}
        </span>
        {canSupersede ? (
          <Button type="button" variant="outline" size="sm" onClick={onSupersedeOpen}>
            Supersede…
          </Button>
        ) : run.superseded_by_analysis_run_id ? (
          <span className="text-xs text-muted-foreground">
            Superseded by run {runIdPrefix(run.superseded_by_analysis_run_id)}
          </span>
        ) : null}
      </div>
      {failedSections.map((section) => (
        <p key={section.id} className="text-xs text-muted-foreground" data-testid="section-failure">
          Section {section.sequence_index + 1} — {describeFailureCategory(section.failure_category)}
        </p>
      ))}
      {supersedeOpen ? (
        <SupersedeDialog
          run={run}
          replacements={replacements}
          onConfirm={onSupersede}
          onCancel={onSupersedeClose}
        />
      ) : null}
    </li>
  );
}

/**
 * The §9.2 supersede confirmation dialog: the selector lists the artifact's
 * terminal runs the service would accept as the replacement (§7.4.4 —
 * succeeded/partially_succeeded only, never the run itself); confirming
 * restates the D-021 copy before anything is sent.
 */
function SupersedeDialog({
  run,
  replacements,
  onConfirm,
  onCancel,
}: {
  run: AnalysisRunOut;
  replacements: AnalysisRunOut[];
  onConfirm: (runId: string, supersededByAnalysisRunId: string) => void;
  onCancel: () => void;
}) {
  const [selected, setSelected] = useState("");
  const titleId = `supersede-title-${run.id}`;

  return (
    <div
      role="dialog"
      aria-labelledby={titleId}
      data-testid="supersede-dialog"
      className="flex flex-col gap-2 rounded-lg border bg-muted/30 p-3"
    >
      <p id={titleId} className="text-sm font-medium">
        Supersede run {runIdPrefix(run.id)}
      </p>
      <p className="text-sm text-muted-foreground">{SUPERSEDE_COPY}</p>
      <div className="flex flex-col gap-1.5">
        <NativeSelect
          aria-label="Replacement run"
          value={selected}
          onChange={(e) => setSelected(e.target.value)}
        >
          <NativeSelectOption value="" disabled>
            Choose the replacement run…
          </NativeSelectOption>
          {replacements.map((replacement) => (
            <NativeSelectOption key={replacement.id} value={replacement.id}>
              Run {runIdPrefix(replacement.id)} · {ANALYSIS_STATUS_LABELS[replacement.status]}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </div>
      <div className="flex gap-2">
        <Button
          type="button"
          size="sm"
          onClick={() => onConfirm(run.id, selected)}
          disabled={!selected}
        >
          Supersede run
        </Button>
        <Button type="button" size="sm" variant="outline" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}
