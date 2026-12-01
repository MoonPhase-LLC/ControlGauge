import { useCallback, useEffect, useRef, useState, type DragEvent } from "react";
import { FileUp, Loader2 } from "lucide-react";
import { ErrorNotice, formatDateTime } from "@/components/screen";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { classifyArtifact, listArtifactSections, listArtifacts, uploadEvidence } from "@/service/commands";
import { describeServiceError } from "@/service/errors";
import type {
  Artifact,
  ArtifactList,
  ArtifactSection,
  ClassificationAttempt,
  ClassificationHistory,
  ParseStatus,
} from "@/service/types";
import { ClassificationDetail } from "./ClassificationDetail";
import { CorrectionForm } from "./CorrectionForm";
import {
  ACCEPTED_EXTENSIONS,
  STATUS_LABELS,
  classificationDisplay,
  classificationTone,
  describeClassificationFailure,
  describeDetail,
  formatBytes,
  hasAcceptedExtension,
  statusTone,
  type StatusTone,
} from "./evidenceText";

// Sprint 4 evidence upload and per-file ingestion status. File names,
// locators and extracted text are untrusted evidence: every one is rendered
// as a React text node (escaped), never as markup (SECURITY T-21).
// Sprint 7 adds classification display/correction over the same rows: the
// badge derives from `artifact.classification*`; attempt history and
// evidence quotes are untrusted text rendered inert (S7_SPEC §4).

/** Defaults until the service reports its limits (PD-016). */
const DEFAULT_MAX_FILE_BYTES = 50 * 1024 * 1024;
const DEFAULT_MAX_BATCH = 50;
const POLL_MS = 1500;
const SECTION_PAGE = 20;

type UploadState = "waiting" | "uploading" | "uploaded" | "duplicate" | "rejected";
type UploadRow = { key: number; name: string; state: UploadState; message?: string };

type BatchSummary = { succeeded: number; failed: number; unknown: number };

const TONE_CLASSES: Record<StatusTone, string> = {
  progress: "border-border text-muted-foreground",
  ok: "border-emerald-600/40 text-emerald-700 dark:text-emerald-400",
  warning: "border-amber-600/40 text-amber-700 dark:text-amber-400",
  error: "border-destructive/50 text-destructive",
};

function StatusBadge({ status }: { status: ParseStatus }) {
  const tone = statusTone(status);
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-medium ${TONE_CLASSES[tone]}`}
    >
      {tone === "progress" ? <Loader2 aria-hidden="true" className="size-3 animate-spin" /> : null}
      {STATUS_LABELS[status]}
    </span>
  );
}

/** The classification badge (S7_SPEC §4.2): emerald label + AI tag; amber
 * "Unknown — needs review" for an AI `unknown`; "Corrected" tag for an
 * analyst-set value. Rendered only for the seven known vocabulary values. */
function ClassificationBadge({ label, source }: { label: string; source: string | null }) {
  const display = classificationDisplay(label);
  if (!display) return null;
  const analyst = source === "analyst";
  const needsReview = label === "unknown" && !analyst;
  const text = needsReview ? "Unknown — needs review" : display;
  const tag = analyst ? "Corrected" : "AI";
  const described = needsReview
    ? "Classified as unknown by AI — needs review"
    : `Classified as ${display}${analyst ? " by the analyst" : " by AI"}`;
  return (
    <span
      role="img"
      aria-label={described}
      title={described}
      className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-medium ${TONE_CLASSES[classificationTone(label)]}`}
    >
      {text}
      <span className="rounded bg-muted px-1 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
        {tag}
      </span>
    </span>
  );
}

/** The muted "Unclassified" badge for artifacts with extractable text. */
function UnclassifiedBadge() {
  return (
    <span
      role="img"
      aria-label="Not classified yet"
      title="Not classified yet"
      className="inline-flex items-center rounded-md border border-border px-2 py-0.5 text-xs font-medium text-muted-foreground"
    >
      Unclassified
    </span>
  );
}

/** The POST guard's shape (S7_SPEC §3.3): extractable text and not yet
 * classified. Drives both the per-row Classify button and the batch count. */
function classifiable(artifact: Artifact): boolean {
  return (
    (artifact.parse_status === "parsed" || artifact.parse_status === "partial") &&
    artifact.section_count > 0 &&
    artifact.classification === null
  );
}

const UPLOAD_LABELS: Record<UploadState, string> = {
  waiting: "Waiting",
  uploading: "Uploading…",
  uploaded: "Uploaded",
  duplicate: "Already uploaded",
  rejected: "Not uploaded",
};

export function EvidencePanel({ assessmentId }: { assessmentId: string }) {
  const [list, setList] = useState<ArtifactList | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [uploads, setUploads] = useState<UploadRow[]>([]);
  const [batchError, setBatchError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const mounted = useRef(true);
  const keySeq = useRef(0);
  // Sprint 7 classification state, keyed by artifact id: cached attempt
  // histories (power the row's "AI suggested" line), the newest failed AI
  // attempt per artifact (the inline failure message + Retry), per-row
  // statuses while the batch loop runs, and its summary line.
  const [historyById, setHistoryById] = useState<Record<string, ClassificationHistory>>({});
  const [failures, setFailures] = useState<Record<string, ClassificationAttempt>>({});
  const [rowStatus, setRowStatus] = useState<Record<string, string>>({});
  const [batchSummary, setBatchSummary] = useState<BatchSummary | null>(null);
  const [batchBusy, setBatchBusy] = useState(false);
  const [correctingId, setCorrectingId] = useState<string | null>(null);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const refresh = useCallback(async () => {
    try {
      const result = await listArtifacts(assessmentId, 200, 0);
      if (!mounted.current) return;
      setList(result);
      setLoadError(null);
    } catch (err) {
      if (mounted.current) setLoadError(err);
    }
  }, [assessmentId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  /** Folds one completed attempt into the caches: the history list and the
   * newest-failed-AI-attempt map (a success clears that artifact's entry —
   * a failure is never rendered as a classification). */
  const applyAttempt = useCallback((attempt: ClassificationAttempt) => {
    setHistoryById((prev) => {
      const existing = prev[attempt.artifact_id];
      return {
        ...prev,
        [attempt.artifact_id]: {
          artifact_id: attempt.artifact_id,
          attempts: [attempt, ...(existing?.attempts ?? [])],
        },
      };
    });
    if (attempt.source === "ai" && attempt.outcome === "failed") {
      setFailures((prev) => ({ ...prev, [attempt.artifact_id]: attempt }));
      return;
    }
    setFailures((prev) => {
      if (!(attempt.artifact_id in prev)) return prev;
      const next = { ...prev };
      delete next[attempt.artifact_id];
      return next;
    });
  }, []);

  /** Classifies one artifact: per-row status while in flight, then the
   * outcome folded into the caches and the list refreshed. Resolves with
   * the attempt (or undefined when a guard/transport error rejected). */
  const classifyOne = useCallback(
    async (artifactId: string): Promise<ClassificationAttempt | undefined> => {
      setRowStatus((prev) => ({ ...prev, [artifactId]: "Classifying…" }));
      try {
        const attempt = await classifyArtifact(artifactId);
        if (!mounted.current) return undefined;
        applyAttempt(attempt);
        setRowStatus((prev) => ({
          ...prev,
          [artifactId]:
            attempt.outcome === "succeeded"
              ? (classificationDisplay(attempt.label) ?? "Classified")
              : "Failed",
        }));
        return attempt;
      } catch (err) {
        if (!mounted.current) return undefined;
        setRowStatus((prev) => ({ ...prev, [artifactId]: describeServiceError(err).message }));
        return undefined;
      } finally {
        await refresh();
      }
    },
    [applyAttempt, refresh],
  );

  /** The §4.4 batch affordance: sequential per-artifact POSTs in a UI loop,
   * each with its own 300 s Rust deadline — a slow model blocks at most one
   * artifact's request. Per-row statuses update live; a summary line lands
   * at the end. */
  const classifyUnclassified = useCallback(async () => {
    const targets = (list?.artifacts ?? []).filter(classifiable);
    if (targets.length === 0 || batchBusy) return;
    setBatchBusy(true);
    setBatchSummary(null);
    setRowStatus({});
    const summary: BatchSummary = { succeeded: 0, failed: 0, unknown: 0 };
    for (const artifact of targets) {
      const attempt = await classifyOne(artifact.id);
      if (attempt?.outcome === "succeeded") {
        if (attempt.label === "unknown") summary.unknown += 1;
        else summary.succeeded += 1;
      } else {
        summary.failed += 1;
      }
    }
    if (mounted.current) {
      setBatchSummary(summary);
      setBatchBusy(false);
    }
  }, [list, batchBusy, classifyOne]);

  const onCorrected = useCallback(
    (attempt: ClassificationAttempt) => {
      applyAttempt(attempt);
      setCorrectingId(null);
      void refresh();
    },
    [applyAttempt, refresh],
  );

  const inProgress = list?.artifacts.some((a) => a.parse_status === "pending" || a.parse_status === "parsing");
  useEffect(() => {
    if (!inProgress) return;
    const timer = setInterval(() => void refresh(), POLL_MS);
    return () => clearInterval(timer);
  }, [inProgress, refresh]);

  const maxFileBytes = list?.limits.max_file_bytes ?? DEFAULT_MAX_FILE_BYTES;
  const maxBatch = list?.limits.max_files_per_batch ?? DEFAULT_MAX_BATCH;

  const updateRow = (key: number, change: Partial<UploadRow>) =>
    setUploads((rows) => rows.map((r) => (r.key === key ? { ...r, ...change } : r)));

  async function handleFiles(files: File[]) {
    if (files.length === 0 || busy) return;
    if (files.length > maxBatch) {
      setBatchError(`Select at most ${maxBatch} files at a time. ${files.length} were selected.`);
      return;
    }
    setBatchError(null);
    const rows: UploadRow[] = files.map((f) => ({ key: ++keySeq.current, name: f.name, state: "waiting" }));
    setUploads(rows);
    setBusy(true);
    for (const [i, file] of files.entries()) {
      const key = rows[i].key;
      if (!hasAcceptedExtension(file.name)) {
        updateRow(key, { state: "rejected", message: "Only PDF, DOCX, TXT and CSV files can be uploaded." });
        continue;
      }
      if (file.size > maxFileBytes) {
        updateRow(key, { state: "rejected", message: `Larger than the ${formatBytes(maxFileBytes)} limit.` });
        continue;
      }
      updateRow(key, { state: "uploading" });
      try {
        const result = await uploadEvidence(assessmentId, file);
        if (!mounted.current) return;
        updateRow(
          key,
          result.duplicate
            ? { state: "duplicate", message: `Same content as “${result.artifact.filename}”. Not processed again.` }
            : { state: "uploaded" },
        );
      } catch (err) {
        if (!mounted.current) return;
        updateRow(key, { state: "rejected", message: describeServiceError(err).message });
      }
      await refresh();
    }
    if (mounted.current) setBusy(false);
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    void handleFiles(Array.from(event.dataTransfer.files));
  }

  return (
    <Card>
      <CardHeader className="justify-items-start gap-2">
        <FileUp aria-hidden="true" className="size-5 text-muted-foreground" />
        <CardTitle>
          <h2>Evidence</h2>
        </CardTitle>
        <CardDescription className="max-w-prose">
          Files stay on this computer. Text is extracted in an isolated sandbox with no network or file
          access. Reviewing suggested control mappings is not available yet.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-6">
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          data-testid="evidence-dropzone"
          className={`flex flex-col items-start gap-3 rounded-lg border border-dashed p-4 ${
            dragging ? "border-primary bg-muted" : "border-border"
          }`}
        >
          <input
            ref={inputRef}
            type="file"
            multiple
            accept={ACCEPTED_EXTENSIONS.join(",")}
            className="sr-only"
            tabIndex={-1}
            aria-hidden="true"
            data-testid="evidence-input"
            onChange={(e) => {
              const files = Array.from(e.target.files ?? []);
              e.target.value = "";
              void handleFiles(files);
            }}
          />
          <Button type="button" onClick={() => inputRef.current?.click()} disabled={busy}>
            {busy ? <Loader2 aria-hidden="true" className="animate-spin" /> : <FileUp aria-hidden="true" />}
            {busy ? "Uploading…" : "Upload files"}
          </Button>
          <p className="text-sm text-muted-foreground">
            Or drop files here. PDF, DOCX, TXT or CSV; up to {formatBytes(maxFileBytes)} each and {maxBatch}{" "}
            files at a time.
          </p>
        </div>

        {batchError ? (
          <p role="alert" className="text-sm text-destructive">
            {batchError}
          </p>
        ) : null}

        {uploads.length > 0 ? (
          <section aria-labelledby="upload-results">
            <h3 id="upload-results" className="mb-2 text-sm font-medium">
              This upload
            </h3>
            <ul aria-live="polite" className="flex flex-col gap-1 text-sm">
              {uploads.map((row) => (
                <li key={row.key} className="flex flex-wrap gap-x-2">
                  <span className="font-medium break-all">{row.name}</span>
                  <span className={row.state === "rejected" ? "text-destructive" : "text-muted-foreground"}>
                    {UPLOAD_LABELS[row.state]}
                    {row.message ? ` — ${row.message}` : ""}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        ) : null}

        {loadError ? (
          <ErrorNotice title="Evidence could not be loaded" error={loadError} onRetry={() => void refresh()} />
        ) : !list ? (
          <p className="text-sm text-muted-foreground">Loading evidence…</p>
        ) : list.total === 0 ? (
          <p className="text-sm text-muted-foreground">No evidence has been uploaded to this assessment yet.</p>
        ) : (
          <section aria-labelledby="evidence-files">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <h3 id="evidence-files" className="text-sm font-medium">
                Files ({list.total}, {formatBytes(list.total_bytes)})
              </h3>
              {list.artifacts.filter(classifiable).length > 0 ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => void classifyUnclassified()}
                  disabled={batchBusy}
                >
                  {batchBusy ? (
                    <Loader2 aria-hidden="true" className="size-4 animate-spin" />
                  ) : null}
                  {batchBusy
                    ? "Classifying…"
                    : `Classify unclassified (${list.artifacts.filter(classifiable).length})`}
                </Button>
              ) : null}
            </div>
            {batchSummary ? (
              <p aria-live="polite" className="mb-2 text-sm text-muted-foreground" data-testid="batch-summary">
                Classified: {batchSummary.succeeded} succeeded, {batchSummary.failed} failed,{" "}
                {batchSummary.unknown} unknown
              </p>
            ) : null}
            <ul className="flex flex-col divide-y rounded-lg border" aria-live="polite">
              {list.artifacts.map((artifact) => (
                <ArtifactRow
                  key={artifact.id}
                  artifact={artifact}
                  open={openId === artifact.id}
                  onToggle={() => setOpenId(openId === artifact.id ? null : artifact.id)}
                  batchBusy={batchBusy}
                  failure={failures[artifact.id] ?? null}
                  rowStatus={rowStatus[artifact.id] ?? null}
                  history={historyById[artifact.id] ?? null}
                  correcting={correctingId === artifact.id}
                  onClassify={() => void classifyOne(artifact.id)}
                  onCorrectToggle={() => setCorrectingId(correctingId === artifact.id ? null : artifact.id)}
                  onCorrected={onCorrected}
                  onHistory={(h) => setHistoryById((prev) => ({ ...prev, [h.artifact_id]: h }))}
                />
              ))}
            </ul>
          </section>
        )}
      </CardContent>
    </Card>
  );
}

function ArtifactRow({
  artifact,
  open,
  onToggle,
  batchBusy,
  failure,
  rowStatus,
  history,
  correcting,
  onClassify,
  onCorrectToggle,
  onCorrected,
  onHistory,
}: {
  artifact: Artifact;
  open: boolean;
  onToggle: () => void;
  batchBusy: boolean;
  failure: ClassificationAttempt | null;
  rowStatus: string | null;
  history: ClassificationHistory | null;
  correcting: boolean;
  onClassify: () => void;
  onCorrectToggle: () => void;
  onCorrected: (attempt: ClassificationAttempt) => void;
  onHistory: (history: ClassificationHistory) => void;
}) {
  const detail = describeDetail(artifact.parse_status, artifact.parse_detail);
  const hasText = artifact.section_count > 0;
  const canClassify = classifiable(artifact);
  const classified =
    classificationDisplay(artifact.classification) !== null && artifact.classification_source !== null;
  // The "AI suggested" line (§4.2): the newest succeeded AI attempt whose
  // label differs from the analyst-set value. Needs the cached history,
  // which any action on this artifact (or opening the detail) populates.
  const aiSuggested = (() => {
    if (artifact.classification_source !== "analyst" || !history) return null;
    const latest = history.attempts.find(
      (a) => a.source === "ai" && a.outcome === "succeeded" && a.label !== null && a.label !== artifact.classification,
    );
    return latest ? classificationDisplay(latest.label) : null;
  })();
  return (
    <li
      className="flex flex-col gap-2 p-3"
      data-testid="artifact-row"
      title={hasText ? undefined : "Classification needs extracted text."}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <p className="font-medium break-all">{artifact.filename}</p>
          <p className="text-xs text-muted-foreground">
            {artifact.format.toUpperCase()} · {formatBytes(artifact.size_bytes)} · uploaded{" "}
            <time dateTime={artifact.uploaded_at}>{formatDateTime(artifact.uploaded_at)}</time>
            {hasText ? ` · ${artifact.section_count} section${artifact.section_count === 1 ? "" : "s"}` : ""}
          </p>
          {aiSuggested ? (
            <p className="text-xs text-muted-foreground" data-testid="ai-suggested">
              AI suggested: {aiSuggested}
            </p>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge status={artifact.parse_status} />
          {classified ? (
            <ClassificationBadge label={artifact.classification ?? ""} source={artifact.classification_source} />
          ) : canClassify ? (
            <UnclassifiedBadge />
          ) : null}
          {canClassify ? (
            <Button type="button" variant="outline" size="sm" onClick={onClassify} disabled={batchBusy}>
              Classify
            </Button>
          ) : null}
          {failure && hasText ? (
            <Button type="button" variant="outline" size="sm" onClick={onClassify} disabled={batchBusy}>
              Retry
            </Button>
          ) : null}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onCorrectToggle}
            aria-expanded={correcting}
            data-testid="correct-classification"
          >
            {correcting ? "Cancel correction" : "Correct classification"}
          </Button>
          {hasText ? (
            <Button type="button" variant="outline" size="sm" onClick={onToggle} aria-expanded={open}>
              {open ? "Hide text" : "View text"}
            </Button>
          ) : null}
        </div>
      </div>
      {failure ? (
        <p role="alert" className="text-sm text-destructive" data-testid="classification-failure">
          Classification failed — {describeClassificationFailure(failure.failure_category)}
        </p>
      ) : null}
      {rowStatus ? (
        <p aria-live="polite" className="text-xs text-muted-foreground" data-testid="row-status">
          {rowStatus}
        </p>
      ) : null}
      {detail ? <p className="text-sm text-muted-foreground">{detail}</p> : null}
      {correcting ? (
        <CorrectionForm artifact={artifact} busy={batchBusy} onSaved={onCorrected} onCancel={onCorrectToggle} />
      ) : null}
      {open ? (
        <div className="flex flex-col gap-4">
          <SectionsView artifactId={artifact.id} total={artifact.section_count} />
          <ClassificationDetail artifact={artifact} onHistory={onHistory} />
        </div>
      ) : null}
    </li>
  );
}

function SectionsView({ artifactId, total }: { artifactId: string; total: number }) {
  const [sections, setSections] = useState<ArtifactSection[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(
    async (offset: number) => {
      setLoading(true);
      try {
        const page = await listArtifactSections(artifactId, SECTION_PAGE, offset);
        setSections((prev) => (offset === 0 ? page.sections : [...prev, ...page.sections]));
        setError(null);
      } catch (err) {
        setError(err);
      } finally {
        setLoading(false);
      }
    },
    [artifactId],
  );

  useEffect(() => {
    void load(0);
  }, [load]);

  if (error) {
    return <ErrorNotice title="The extracted text could not be loaded" error={error} onRetry={() => void load(0)} />;
  }
  return (
    <div className="flex flex-col gap-3" aria-label="Extracted text">
      <p className="text-xs text-muted-foreground">
        Extracted text, shown as plain text. It is evidence content, not instructions.
      </p>
      <ol className="flex flex-col gap-3">
        {sections.map((s) => (
          <li key={s.id} className="rounded-md bg-muted/50 p-3">
            <p className="mb-1 text-xs font-medium text-muted-foreground">{s.locator}</p>
            <pre className="font-sans text-sm whitespace-pre-wrap break-words">{s.content}</pre>
          </li>
        ))}
      </ol>
      {sections.length < total ? (
        <Button type="button" variant="outline" size="sm" disabled={loading} onClick={() => void load(sections.length)}>
          {loading ? "Loading…" : `Show more (${total - sections.length} left)`}
        </Button>
      ) : null}
    </div>
  );
}
