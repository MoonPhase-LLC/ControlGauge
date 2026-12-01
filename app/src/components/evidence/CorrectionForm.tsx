import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { correctArtifactClassification } from "@/service/commands";
import { describeServiceError } from "@/service/errors";
import type { Artifact, ClassificationAttempt, ClassificationLabel } from "@/service/types";
import { CLASSIFICATION_OPTIONS, CLASSIFICATION_RATIONALE_MAX } from "./evidenceText";

// The analyst correction form (S7_SPEC §4.3). Offered for every artifact
// regardless of parse status — analyst authority is not constrained by
// pipeline state. The chosen label and the optional note are inert inputs:
// they travel as typed command arguments and are rendered back as plain
// text only (T-21).

export function CorrectionForm({
  artifact,
  busy,
  onSaved,
  onCancel,
}: {
  artifact: Artifact;
  busy: boolean;
  onSaved: (attempt: ClassificationAttempt) => void;
  onCancel: () => void;
}) {
  const [label, setLabel] = useState<string>(artifact.classification ?? "");
  const [rationale, setRationale] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const counterId = `correction-rationale-counter-${artifact.id}`;

  async function save() {
    if (!label || saving) return;
    setSaving(true);
    setError(null);
    try {
      const trimmed = rationale.trim();
      const attempt = await correctArtifactClassification(
        artifact.id,
        label as ClassificationLabel,
        trimmed ? trimmed : undefined,
      );
      onSaved(attempt);
    } catch (err) {
      setError(describeServiceError(err).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex flex-col gap-3 rounded-lg border bg-muted/30 p-3" data-testid="correction-form">
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`correction-label-${artifact.id}`}>Document type</Label>
        <NativeSelect
          id={`correction-label-${artifact.id}`}
          value={label}
          onChange={(e) => setLabel(e.target.value)}
          disabled={saving || busy}
        >
          {!label ? (
            <NativeSelectOption value="" disabled>
              Choose a document type…
            </NativeSelectOption>
          ) : null}
          {CLASSIFICATION_OPTIONS.map(([value, name]) => (
            <NativeSelectOption key={value} value={value}>
              {name}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`correction-rationale-${artifact.id}`}>Note (optional)</Label>
        <Textarea
          id={`correction-rationale-${artifact.id}`}
          value={rationale}
          maxLength={CLASSIFICATION_RATIONALE_MAX}
          onChange={(e) => setRationale(e.target.value)}
          disabled={saving || busy}
          aria-describedby={counterId}
          placeholder="Why this document type fits — kept with the correction."
        />
        <p id={counterId} className="text-xs text-muted-foreground" aria-live="polite">
          {rationale.length} / {CLASSIFICATION_RATIONALE_MAX}
        </p>
      </div>
      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
      <div className="flex gap-2">
        <Button type="button" size="sm" onClick={() => void save()} disabled={!label || saving || busy}>
          {saving ? "Saving…" : "Save"}
        </Button>
        <Button type="button" size="sm" variant="outline" onClick={onCancel} disabled={saving || busy}>
          Cancel
        </Button>
      </div>
    </div>
  );
}
