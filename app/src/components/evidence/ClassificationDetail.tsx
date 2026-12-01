import { useCallback, useEffect, useRef, useState } from "react";
import { ErrorNotice, formatDateTime } from "@/components/screen";
import { listClassificationHistory } from "@/service/commands";
import type { Artifact, ClassificationAttempt, ClassificationHistory } from "@/service/types";
import {
  classificationDisplay,
  classificationProviderKind,
  describeClassificationFailure,
} from "./evidenceText";

// The expanded classification detail (S7_SPEC §4.2), rendered under the
// existing sections view. Every quote, rationale, and model name is
// untrusted text: rendered as React text nodes / plain blockquotes, never
// as markup (SECURITY T-21) — the same rule as section text.

const SOURCE_WORDS: Record<string, string> = {
  ai: "AI",
  analyst: "Analyst",
};

function sourceWord(source: string | null): string {
  if (source && source in SOURCE_WORDS) return SOURCE_WORDS[source];
  return "Unknown source";
}

function outcomeWord(outcome: string): string {
  return outcome === "succeeded" ? "Succeeded" : "Failed";
}

function validationWord(attempt: ClassificationAttempt): string | null {
  if (attempt.validation_outcome === "passed") return "Validated";
  if (attempt.validation_outcome === "rejected") return "Rejected by validation";
  if (attempt.outcome === "failed") return describeClassificationFailure(attempt.failure_category);
  return null;
}

function AttemptLine({ attempt }: { attempt: ClassificationAttempt }) {
  const label = classificationDisplay(attempt.label);
  // One text node for the whole line: the history is plain text, and a
  // single node keeps screen-reader output coherent.
  const line =
    `#${attempt.attempt} · ${sourceWord(attempt.source)} · ${outcomeWord(attempt.outcome)}` +
    (label ? ` · ${label}` : "") +
    (attempt.outcome === "failed"
      ? ` — ${describeClassificationFailure(attempt.failure_category)}`
      : "") +
    (attempt.outcome === "succeeded" && attempt.source === "analyst" && attempt.rationale
      ? ` — “${attempt.rationale}”`
      : "");
  return (
    <li className="text-sm">
      {line}{" "}
      <time dateTime={attempt.created_at} className="text-xs text-muted-foreground">
        {formatDateTime(attempt.created_at)}
      </time>
    </li>
  );
}

export function ClassificationDetail({
  artifact,
  onHistory,
}: {
  artifact: Artifact;
  /** Reports the fetched history to the row (powers the "AI suggested" line). */
  onHistory?: (history: ClassificationHistory) => void;
}) {
  const [history, setHistory] = useState<ClassificationHistory | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const result = await listClassificationHistory(artifact.id);
      if (!mounted.current) return;
      setHistory(result);
      setError(null);
      onHistory?.(result);
    } catch (err) {
      if (mounted.current) setError(err);
    } finally {
      if (mounted.current) setLoading(false);
    }
    // onHistory is a cache write, not a data dependency.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [artifact.id]);

  useEffect(() => {
    void load();
  }, [load]);

  if (error) {
    return (
      <ErrorNotice
        title="The classification history could not be loaded"
        error={error}
        onRetry={() => void load()}
      />
    );
  }

  const attempts = history?.attempts ?? [];
  const currentLabel = classificationDisplay(artifact.classification);
  // The model line comes from the newest attempt that carries model identity
  // (the latest AI try — analyst rows have none).
  const modelAttempt = attempts.find((a) => a.model_display_name !== null) ?? null;
  const providerKind = modelAttempt ? classificationProviderKind(modelAttempt.model_provider) : null;
  const validation = modelAttempt ? validationWord(modelAttempt) : null;

  return (
    <div className="flex flex-col gap-3" aria-label="Classification" data-testid="classification-detail">
      <div className="flex flex-col gap-1">
        <p className="text-sm">
          <span className="font-medium">Document type:</span>{" "}
          {currentLabel ? `${currentLabel} (${sourceWord(artifact.classification_source)})` : "Not classified"}
        </p>
        {modelAttempt ? (
          <p className="text-sm text-muted-foreground">
            Model: {modelAttempt.model_display_name}
            {providerKind ? ` · ${providerKind}` : ""}
            {modelAttempt.model_version ? ` · ${modelAttempt.model_version}` : ""}
            {validation ? ` · ${validation}` : ""}
          </p>
        ) : null}
        {modelAttempt?.prompt_template_version ? (
          <p className="text-xs text-muted-foreground">Prompt template v{modelAttempt.prompt_template_version}</p>
        ) : null}
      </div>

      {attempts[0]?.rationale ? (
        <div className="flex flex-col gap-1">
          <p className="text-xs font-medium text-muted-foreground">
            {attempts[0].source === "analyst" ? "Analyst note" : "Model rationale"}
          </p>
          <p className="text-sm whitespace-pre-wrap break-words">{attempts[0].rationale}</p>
        </div>
      ) : null}

      {attempts[0]?.evidence && attempts[0].evidence.length > 0 ? (
        <div className="flex flex-col gap-2">
          <p className="text-xs font-medium text-muted-foreground">Evidence cited by the model</p>
          <ul className="flex flex-col gap-2">
            {attempts[0].evidence.map((item, index) => (
              <li key={`${item.section_id}-${index}`} className="rounded-md bg-muted/50 p-2">
                {item.locator ? <p className="mb-1 text-xs text-muted-foreground">{item.locator}</p> : null}
                <blockquote className="border-l-2 pl-2 text-sm whitespace-pre-wrap break-words">
                  {item.quote}
                </blockquote>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="flex flex-col gap-1">
        <p className="text-xs font-medium text-muted-foreground">Attempts</p>
        {loading && attempts.length === 0 ? (
          <p className="text-sm text-muted-foreground">Loading history…</p>
        ) : attempts.length === 0 ? (
          <p className="text-sm text-muted-foreground">No classification has been attempted yet.</p>
        ) : (
          <ul className="flex flex-col gap-1">
            {attempts.map((attempt) => (
              <AttemptLine key={attempt.id} attempt={attempt} />
            ))}
          </ul>
        )}
      </div>

      <p className="text-xs text-muted-foreground">
        Classification describes the document type only. It is not an assessment of compliance.
      </p>
    </div>
  );
}
