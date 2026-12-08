"""S7-09: the classification evaluation runner (S7_SPEC §5.5, PD-028),
upgraded to the owner's PROVISIONAL ENGINEERING GATES (issued 2026-12-01,
never relaxed).

Three kinds of test live here:

1. ALWAYS-ON offline tests (run everywhere): the gate ladder, the pure
   metric/gate/traceability/report helpers on hand-computed synthetic
   records, and the runner-REIMPLEMENTED V4 fabrication check -- the
   runner's logic is tested without any model.
2. The GATED live run: requires the conftest model env AND
   ``CONTROLGAUGE_TEST_ALLOW_CLASSIFICATION_EVAL=1`` AND the VERIFIED
   manifest. The owner's label-verification sign-off landed 2026-12-01
   (manifest v1.0.0), so the S7-08 draft refusal has disarmed itself and
   the live run is the protocol now: FIVE runs per artifact (120 real
   generations on the 24-artifact dataset) from ONE module-scoped model
   start, fixed settings.

Owner gates (verbatim math, coordinator-adjudicated 2026-12-01; every
denominator counts every attempt including failed ones; accuracy
RE-ADJUDICATED 2026-12-01 -- see the ACCURACY_THRESHOLD comment):

- accuracy = correct attempts / attempts on EXPECTED-KNOWN artifacts
  (correct = succeeded AND non-unknown AND label == expected; an
  ``unknown`` output on a known artifact sits in the denominator and
  never the numerator); gate >= 0.95. ``accuracy_all_attempts`` (the
  original all-attempts reading) is kept as recorded context, never
  gated.
- incorrect-confident = succeeded AND non-unknown AND label != expected,
  over ALL runs; gate == 0.
- unknown detection = expected-unknown runs that succeeded with
  ``unknown`` / all runs on expected-unknown artifacts; gate == 1.0.
- consistency = artifacts whose runs ALL succeeded with one identical
  label / artifact count; gate == 1.0.
- fabricated citations = evidence quotes failing the reimplemented V4
  grounding check across succeeded non-unknown runs; gate == 0.
- traceability = attempt ids present in the report / all attempt rows;
  gate == 1.0.

Binding red-result directive: the numeric gates are RECORDED (versioned
JSON report + printed table), never asserted -- a red gate is a valid
outcome and no tuning may chase it. This test's assertions cover the
structural invariants, traceability, and report integrity only.

Hard honesty rule (S7_SPEC §5.5): every number this module prints or
records carries "Synthetic-only evaluation -- not demonstrated real-world
accuracy."
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from controlgauge_service.classification.prompt import PROMPT_TEMPLATE_VERSION
from controlgauge_service.classification.service import (
    ClassificationAttemptRecord,
    ClassificationEvidence,
    ClassificationService,
)
from controlgauge_service.db import initialize_database
from controlgauge_service.db.models import (
    ARTIFACT_TAXONOMY,
    Artifact,
    ArtifactSection,
    Assessment,
    Framework,
    ModelFile,
)
from controlgauge_service.model_runtime.config import GenerationServerConfig
from controlgauge_service.model_runtime.manager import ModelRuntimeManager
from tests.classification_fixtures import (
    ClassificationDatasetError,
    ClassificationDatasetManifest,
    DatasetArtifact,
    dataset_root,
    load_artifacts,
    load_manifest,
)
from tests.conftest import MODEL_ENV

_EVAL_FLAG = "CONTROLGAUGE_TEST_ALLOW_CLASSIFICATION_EVAL"
_EVAL_ALLOWED = os.environ.get(_EVAL_FLAG) == "1"

try:
    _MANIFEST: ClassificationDatasetManifest | None = load_manifest()
except ClassificationDatasetError:
    _MANIFEST = None

#: The honesty sentence, verbatim, printed with every metrics table and
#: written into every report.
HONESTY_SENTENCE = "Synthetic-only evaluation -- not demonstrated real-world accuracy."

#: Owner gate 9 (2026-12-01): every output carries this marker verbatim.
PROVISIONAL_MARKER = "PROVISIONAL ENGINEERING GATES (owner 2026-12-01)"

#: Owner gate 1: FIVE identical runs per artifact, fixed settings, ONE
#: module-scoped model start (the `eval_runtime` fixture).
RUNS_PER_ARTIFACT = 5

#: Owner gate 2: accuracy threshold -- UNCHANGED by the re-adjudication
#: below; only the denominator was made coherent.
ACCURACY_THRESHOLD = 0.95

#: Accuracy re-adjudication (2026-12-01, owner ratification pending --
#: flagged in the sprint close-out): the accuracy gate's denominator is
#: the attempts on EXPECTED-KNOWN artifacts, not all attempts. The
#: original all-attempts reading structurally capped a PERFECT
#: classifier at expected_known_share (9/24 artifacts expected-unknown
#: on the live dataset -> 0.625 ceiling on run 1), making the >= 0.95
#: gate unpassable by construction; the unknown side is already covered
#: by the separate ``unknown_detection == 1.0`` gate. A perfect
#: classifier now scores 1.0. The threshold is NOT relaxed: failed
#: attempts and over-abstentions on known artifacts stay in the
#: denominator, and an ``unknown`` output on a known artifact never
#: counts correct. The old reading is kept as ``accuracy_all_attempts``
#: -- recorded context, never gated.

#: The six gate names `evaluate_gates` produces (asserted in the report).
_GATE_NAMES = frozenset(
    {
        "accuracy",
        "incorrect_confident",
        "unknown_detection",
        "consistency",
        "fabricated_citations",
        "traceability",
    }
)

_RESULTS_DIR_NAME = "results"


def _gate_reason(
    *,
    model_ready: bool = MODEL_ENV.ready,
    eval_allowed: bool = _EVAL_ALLOWED,
    manifest: ClassificationDatasetManifest | None = _MANIFEST,
) -> str:
    """The closed gate in evaluation order; empty string = may run. The
    live test's skip reason IS this string, so a skipped run always says
    which condition refused it. The conditions are injectable so the
    offline tests can walk every rung deterministically (the real state
    is the default)."""
    if not model_ready:
        return "real llama-server binary and/or dev models not configured"
    if not eval_allowed:
        return f"set {_EVAL_FLAG}=1 to run the classification evaluation"
    if manifest is None:
        return "dataset_unavailable"
    if not manifest.verified:
        return "dataset_not_verified (S7-09 owner label-verification gate)"
    return ""


_GATE = _gate_reason()

_DISPLAY_NAME = "Dev generation model (classification evaluation)"


def _verified_manifest() -> ClassificationDatasetManifest:
    """A minimal VERIFIED manifest for the open-gate rung (the S7-09
    shape: verified + both provenance fields)."""
    return ClassificationDatasetManifest(
        manifest_version=1,
        dataset_version="0.1.0",
        verified=True,
        verified_at=datetime(2026, 12, 1, tzinfo=UTC),
        verified_by="owner",
        artifacts=(
            DatasetArtifact(
                file="artifacts/realistic/example.txt",
                format="txt",
                expected_label="policy",
                category="realistic",
                rationale="Shall-form policy statements.",
            ),
        ),
    )


# --- pure helpers (offline-tested below; the live run consumes them) -------------


@dataclass(frozen=True)
class _Run:
    """One classification attempt collapsed to what the metrics need."""

    attempt_id: str
    outcome: str  # succeeded | failed
    label: str | None  # non-None iff succeeded
    failure_category: str | None  # non-None iff failed
    quotes: tuple[str, ...]  # evidence quotes carried by a succeeded attempt


def _quotes_of(record: ClassificationAttemptRecord) -> tuple[str, ...]:
    if record.outcome != "succeeded" or record.evidence is None:
        return ()
    return tuple(evidence.quote for evidence in record.evidence)


def _runs_of(records: Sequence[ClassificationAttemptRecord]) -> tuple[_Run, ...]:
    return tuple(
        _Run(
            attempt_id=record.id,
            outcome=record.outcome,
            label=record.label if record.outcome == "succeeded" else None,
            failure_category=record.failure_category,
            quotes=_quotes_of(record),
        )
        for record in records
    )


def structural_invariant_violations(
    expected_by_artifact: Mapping[str, str],
    records_by_artifact: Mapping[str, Sequence[ClassificationAttemptRecord]],
) -> list[str]:
    """S7_SPEC §5.5 structural invariants, as a violations list (empty =
    pass): every artifact yielded its attempt rows; every succeeded label
    is in the taxonomy; every succeeded NON-UNKNOWN attempt carries at
    least one validated citation (V5). Numeric quality is deliberately
    NOT an invariant -- the numeric gates are recorded, never asserted."""
    violations: list[str] = []
    for key in sorted(expected_by_artifact):
        runs = records_by_artifact.get(key)
        if runs is None or not runs:
            violations.append(f"{key}: no attempt rows")
            continue
        for index, run in enumerate(_runs_of(runs)):
            if run.outcome not in ("succeeded", "failed"):
                violations.append(f"{key}[{index}]: unknown outcome {run.outcome!r}")
            if run.outcome == "succeeded":
                if run.label is None or run.label not in ARTIFACT_TAXONOMY:
                    violations.append(f"{key}[{index}]: label not in taxonomy")
                elif run.label != "unknown" and len(run.quotes) < 1:
                    violations.append(f"{key}[{index}]: non-unknown without citations")
    extra = set(records_by_artifact) - set(expected_by_artifact)
    for key in sorted(extra):
        violations.append(f"{key}: attempt rows for an unknown artifact")
    return violations


def _grounding_normalize(text_value: str) -> str:
    """Casefold + collapse every whitespace run to one space (the V4
    normalization discipline, reimplemented HERE from the spec sentence).

    Independence is the point of owner gate 6: the production normalizer
    in ``controlgauge_service.classification.rules`` is deliberately NOT
    imported, so a regression there cannot mask itself in this check."""
    return " ".join(text_value.casefold().split())


def count_fabricated_citations(quotes: Sequence[str], artifact_text: str) -> int:
    """Owner gate 6, reimplemented independently in this module: count
    the quotes whose normalized form does NOT appear in the normalized
    artifact text. A whitespace-only quote normalizes to empty and
    grounds nothing -- it counts as fabricated."""
    normalized_text = _grounding_normalize(artifact_text)
    failed = 0
    for quote in quotes:
        normalized = _grounding_normalize(quote)
        if not normalized or normalized not in normalized_text:
            failed += 1
    return failed


def compute_metrics(
    expected_by_artifact: Mapping[str, str],
    records_by_artifact: Mapping[str, Sequence[ClassificationAttemptRecord]],
    *,
    text_by_artifact: Mapping[str, str],
) -> dict[str, Any]:
    """The owner's gate math (coordinator-adjudicated 2026-12-01;
    accuracy re-adjudicated 2026-12-01, see ACCURACY_THRESHOLD). Every
    denominator counts EVERY attempt it can belong to, including failed
    ones (the S7-08 denominator discipline, extended): ``accuracy`` runs
    over attempts on EXPECTED-KNOWN artifacts, the other rates over all
    attempts. ``unknown`` never counts as correct (owner gate 2).
    ``traceability`` is added by `build_report` -- it needs the written
    report's attempt ids, so it is not computable here."""
    artifacts = len(expected_by_artifact)
    attempts = 0
    known_attempts = 0
    succeeded = 0
    accuracy_correct = 0
    incorrect_confident = 0
    unknown_detection_correct = 0
    unknown_detection_expected = 0
    over_abstention = 0
    over_abstention_expected = 0
    consistent_artifacts = 0
    fabricated_citations = 0
    for key in sorted(expected_by_artifact):
        expected = expected_by_artifact[key]
        records = records_by_artifact.get(key, ())
        text = text_by_artifact[key]
        runs = _runs_of(records)
        attempts += len(runs)
        succeeded += sum(1 for run in runs if run.outcome == "succeeded")
        if expected == "unknown":
            unknown_detection_expected += len(runs)
        else:
            known_attempts += len(runs)
            over_abstention_expected += len(runs)
        succeeded_labels: list[str | None] = []
        all_succeeded = True
        for run in runs:
            if run.outcome != "succeeded":
                all_succeeded = False
                continue
            succeeded_labels.append(run.label)
            if run.label is not None and run.label != "unknown":
                # A succeeded NON-UNKNOWN label: correct iff it equals
                # the expectation, an incorrect-confident error on the
                # OTHER direction -- on either artifact direction its
                # citations face the fabricated-citation gate.
                if run.label == expected:
                    accuracy_correct += 1
                else:
                    incorrect_confident += 1
                fabricated_citations += count_fabricated_citations(run.quotes, text)
            elif run.label == "unknown":
                if expected == "unknown":
                    unknown_detection_correct += 1
                else:
                    over_abstention += 1
        if runs and all_succeeded and len(set(succeeded_labels)) == 1:
            consistent_artifacts += 1
    return {
        "artifacts": artifacts,
        "attempts": attempts,
        "succeeded": succeeded,
        "failed_attempts": attempts - succeeded,
        "accuracy": (
            accuracy_correct / known_attempts
            if known_attempts
            else 1.0  # vacuous: no expected-known attempts -> nothing to be right about
        ),
        "accuracy_all_attempts": accuracy_correct / attempts if attempts else 0.0,
        "accuracy_correct": accuracy_correct,
        "known_attempts": known_attempts,
        "incorrect_confident": incorrect_confident,
        "unknown_detection": (
            unknown_detection_correct / unknown_detection_expected
            if unknown_detection_expected
            else 1.0  # vacuous: no expected-unknown runs -> nothing to detect
        ),
        "unknown_detection_correct": unknown_detection_correct,
        "unknown_detection_expected": unknown_detection_expected,
        "consistency": consistent_artifacts / artifacts if artifacts else 0.0,
        "consistent_artifacts": consistent_artifacts,
        "fabricated_citations": fabricated_citations,
        "over_abstention": over_abstention,
        "over_abstention_expected": over_abstention_expected,
    }


def compute_traceability(
    records_by_artifact: Mapping[str, Sequence[ClassificationAttemptRecord]],
    reported_attempt_ids: Collection[str],
) -> float:
    """Owner gate 7: attempt ids present in the report / total attempt
    rows (every row of every artifact must be accounted for by id).
    Zero attempt rows is 0.0 -- nothing traceable is never a pass."""
    total = sum(len(records) for records in records_by_artifact.values())
    if total == 0:
        return 0.0
    present = sum(
        1
        for records in records_by_artifact.values()
        for record in records
        if record.id in reported_attempt_ids
    )
    return present / total


def evaluate_gates(metrics: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The owner's PROVISIONAL ENGINEERING GATES (2026-12-01) evaluated
    against the computed metrics. The accuracy gate consumes the
    re-adjudicated ``accuracy`` (expected-known-attempts denominator;
    threshold still the owner's verbatim 0.95). PURE: no I/O, and the
    thresholds are the owner's verbatim numbers -- never relaxed, never
    reinterpreted here. Each verdict is {value, threshold, pass}; the
    caller RECORDS it (report + printed table) and must NOT assert it
    (the binding red-result directive: a red gate is a valid outcome)."""
    accuracy = float(metrics["accuracy"])
    incorrect_confident = int(metrics["incorrect_confident"])
    unknown_detection = float(metrics["unknown_detection"])
    consistency = float(metrics["consistency"])
    fabricated_citations = int(metrics["fabricated_citations"])
    traceability = float(metrics["traceability"])
    return {
        "accuracy": {
            "value": accuracy,
            "threshold": ACCURACY_THRESHOLD,
            "pass": accuracy >= ACCURACY_THRESHOLD,
        },
        "incorrect_confident": {
            "value": incorrect_confident,
            "threshold": 0,
            "pass": incorrect_confident == 0,
        },
        "unknown_detection": {
            "value": unknown_detection,
            "threshold": 1.0,
            "pass": unknown_detection == 1.0,
        },
        "consistency": {
            "value": consistency,
            "threshold": 1.0,
            "pass": consistency == 1.0,
        },
        "fabricated_citations": {
            "value": fabricated_citations,
            "threshold": 0,
            "pass": fabricated_citations == 0,
        },
        "traceability": {
            "value": traceability,
            "threshold": 1.0,
            "pass": traceability == 1.0,
        },
    }


def build_report(
    *,
    manifest: ClassificationDatasetManifest,
    manifest_sha256: str,
    model: Mapping[str, Any],
    llama_server_path: str,
    llama_server_version: str,
    config: GenerationServerConfig,
    expected_by_artifact: Mapping[str, str],
    entry_by_artifact: Mapping[str, DatasetArtifact],
    records_by_artifact: Mapping[str, Sequence[ClassificationAttemptRecord]],
    text_by_artifact: Mapping[str, str],
    wall_seconds: float | None = None,
) -> dict[str, Any]:
    """The versioned JSON report (owner gate 8): schema_version=2, the
    provisional marker + honesty sentence, the dataset/model/runtime/
    inference pins, the per-artifact per-run records, the aggregate
    metrics, and the recorded gate verdicts. Traceability is computed
    HERE from the report's own attempt ids -- the report is the
    traceability evidence."""
    artifacts_block: list[dict[str, Any]] = []
    for artifact_id in sorted(expected_by_artifact):
        entry = entry_by_artifact[artifact_id]
        text = text_by_artifact[artifact_id]
        runs_block: list[dict[str, Any]] = []
        for record in records_by_artifact.get(artifact_id, ()):
            succeeded_non_unknown = record.outcome == "succeeded" and record.label not in (
                None,
                "unknown",
            )
            runs_block.append(
                {
                    "attempt_id": record.id,
                    "outcome": record.outcome,
                    "label": record.label,
                    "failure_category": record.failure_category,
                    "citation_count": len(_quotes_of(record)),
                    "fabricated_citation_count": (
                        count_fabricated_citations(_quotes_of(record), text)
                        if succeeded_non_unknown
                        else 0
                    ),
                }
            )
        artifacts_block.append(
            {
                "artifact_id": artifact_id,
                "file": entry.file,
                "expected_label": entry.expected_label,
                "category": entry.category,
                "runs": runs_block,
            }
        )
    metrics = compute_metrics(
        expected_by_artifact, records_by_artifact, text_by_artifact=text_by_artifact
    )
    reported_attempt_ids = {run["attempt_id"] for block in artifacts_block for run in block["runs"]}
    metrics["traceability"] = compute_traceability(records_by_artifact, reported_attempt_ids)
    gates = evaluate_gates(metrics)
    verified_at = manifest.verified_at
    return {
        # schema_version=2: accuracy redefined to the expected-known-attempts
        # denominator after the structural-ceiling re-adjudication; the
        # on-disk run-1 evidence used schema_version=1.
        "schema_version": 2,
        "provisional": PROVISIONAL_MARKER,
        "honesty_sentence": HONESTY_SENTENCE,
        "generated_at": datetime.now(UTC).isoformat(),
        "wall_seconds": None if wall_seconds is None else round(wall_seconds, 1),
        "runs_per_artifact": RUNS_PER_ARTIFACT,
        "dataset": {
            "dataset_version": manifest.dataset_version,
            "manifest_sha256": manifest_sha256,
            "verified": manifest.verified,
            "verified_at": verified_at.isoformat() if verified_at else None,
            "verified_by": manifest.verified_by,
            "artifact_count": len(manifest.artifacts),
        },
        "model": {
            "path": model["path"],
            "filename": model["filename"],
            "quantization": model["quantization"],
            "sha256": model["sha256"],
            "size_bytes": model["size_bytes"],
            "model_id": config.model_id,
        },
        "runtime": {
            "llama_server_path": llama_server_path,
            "llama_server_version": llama_server_version,
        },
        "inference_settings": {
            "context_tokens": config.context_tokens,
            "max_output_tokens": config.max_output_tokens,
            "temperature": config.temperature,
            "top_p": config.top_p,
            "top_k": config.top_k,
            "gpu_layers": config.gpu_layers,
            "threads": config.threads,
            "parallel_slots": config.parallel_slots,
        },
        "prompt_template_version": PROMPT_TEMPLATE_VERSION,
        "taxonomy": list(ARTIFACT_TAXONOMY),
        "artifacts": artifacts_block,
        "metrics": metrics,
        "gates": gates,
        "overall_verdict": "PASS" if all(v["pass"] for v in gates.values()) else "FAIL",
    }


def write_report(report: Mapping[str, Any], results_dir: Path) -> Path:
    """Write the report as ASCII-safe JSON under
    ``evaluation/classification/results/`` (gitignored, owner gate 8)
    and return its path. The filename is the UTC timestamp; a same-second
    collision gets a ``-N`` suffix rather than overwriting a report."""
    results_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = results_dir / f"eval-{stamp}.json"
    counter = 1
    while path.exists():
        counter += 1
        path = results_dir / f"eval-{stamp}-{counter}.json"
    path.write_text(
        json.dumps(report, indent=2, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )
    return path


def sha256_of_file(path: Path, *, chunk_bytes: int = 1024 * 1024) -> str:
    """Streaming sha256 -- the ~4 GB dev model is hashed in chunks,
    never read whole (owner gate 8: the report pins the REAL digest)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_bytes), b""):
            digest.update(chunk)
    return digest.hexdigest()


_QUANT_PATTERN = re.compile(r"q\d+[a-z0-9_]*")


def quantization_from_filename(model_path: Path) -> str | None:
    """The quantization tag parsed from the model FILENAME (owner gate
    8 records it alongside the raw filename; the parse is advisory --
    the real sha256 is the identity). ``...q4_k_m-00001-of-00002.gguf``
    -> ``q4_k_m``: the pattern requires a digit right after the leading
    ``q``, so a ``qwen``-style name prefix cannot match."""
    match = _QUANT_PATTERN.search(model_path.name.lower())
    return match.group(0) if match else None


def _llama_server_version_line(binary: Path) -> str:
    """First non-empty output line of ``<binary> --version`` (owner gate
    8 pins the exact runtime build in the report)."""
    completed = subprocess.run(  # noqa: S603 - fixed argv, no shell, pinned dev binary
        [str(binary), "--version"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    for stream in (completed.stdout, completed.stderr):
        if not stream:
            continue
        for line in stream.splitlines():
            if line.strip():
                return line.strip()
    raise RuntimeError("llama-server --version produced no output")


def _synthetic_record(
    outcome: str,
    label: str | None,
    citations: int,
    attempt: int,
    quote: str = "sample quote text",
) -> ClassificationAttemptRecord:
    """A hand-built read-shape record for the offline helper tests (the
    `test_classification_service.py` `_insert_raw_attempt` pattern,
    collapsed to the fields the metrics read). A succeeded non-unknown
    record carries `citations` copies of `quote` as evidence."""
    evidence = None
    if outcome == "succeeded":
        evidence = tuple(
            ClassificationEvidence(quote=quote, section_id="sec-0", locator="file")
            for _ in range(citations)
        )
    return ClassificationAttemptRecord(
        id=f"ac-{attempt}",
        artifact_id="art-x",
        source="ai",
        outcome=outcome,
        label=label,
        rationale=None,
        evidence=evidence,
        model_provider="local_model",
        model_id="mf",
        model_display_name="Test",
        model_version=None,
        model_digest=None,
        prompt_template_version="1",
        input_chars=100,
        validation_outcome="passed" if outcome == "succeeded" else None,
        failure_category=None if outcome == "succeeded" else "invalid_output",
        attempt=attempt,
        created_at=datetime.now(UTC),
    )


# --- always-on offline tests -----------------------------------------------------


def test_draft_dataset_refuses_metrics_until_verified() -> None:
    """The refusal WAS the protocol (S7_SPEC §5.4): with the draft
    manifest (verified:false), the live runner was gated with
    ``dataset_not_verified`` on any box that got past the two
    environment rungs. The owner flipped `verified` at S7-09, so this
    test has disarmed itself on any checkout carrying the verified
    manifest (the self-skip stays: a checkout with a DRAFT manifest
    must still refuse)."""
    if _MANIFEST is None:
        pytest.skip("dataset unavailable on this checkout")
    if _MANIFEST.verified:
        pytest.skip("owner gate flipped at S7-09; the draft refusal no longer applies")
    reason = _gate_reason(model_ready=True, eval_allowed=True, manifest=_MANIFEST)
    assert reason == "dataset_not_verified (S7-09 owner label-verification gate)"
    # ...and the live test is actually gated right now on this checkout:
    assert bool(_GATE)


def test_gate_reason_walks_every_rung() -> None:
    """The gate is a closed ladder: model env, eval flag, dataset
    loadability, verification -- the first failing condition is THE
    reason; all four satisfied means the run may go ahead."""
    env_reason = "real llama-server binary and/or dev models not configured"
    flag_reason = f"set {_EVAL_FLAG}=1 to run the classification evaluation"
    assert _gate_reason(model_ready=False) == env_reason
    assert _gate_reason(model_ready=True, eval_allowed=False) == flag_reason
    assert _gate_reason(model_ready=True, eval_allowed=True, manifest=None) == (
        "dataset_unavailable"
    )
    if _MANIFEST is not None and not _MANIFEST.verified:
        assert (
            _gate_reason(model_ready=True, eval_allowed=True, manifest=_MANIFEST)
            == "dataset_not_verified (S7-09 owner label-verification gate)"
        )
    # The fully-open gate (every rung satisfied, verified manifest) lets
    # the run go ahead: empty reason.
    assert (
        _gate_reason(
            model_ready=True,
            eval_allowed=True,
            manifest=_verified_manifest(),
        )
        == ""
    )
    # The real module state is EITHER one of the ladder's refusals (this
    # box is missing a rung) OR the fully-open state (empty) -- since the
    # owner flipped the manifest to verified at S7-09, a fully configured
    # box has _GATE == "" and the live test RUNS. The open state is the
    # gate doing its job, so it is admitted honestly here instead of
    # failing this test exactly where the ladder opens.
    if _GATE:
        assert _GATE in (
            env_reason,
            flag_reason,
            "dataset_unavailable",
            "dataset_not_verified (S7-09 owner label-verification gate)",
        )
    else:
        assert _MANIFEST is not None and _MANIFEST.verified


def test_metric_and_gate_helpers_on_hand_computed_records() -> None:
    """The pure metric/gate math on hand-built scenarios (no model).
    This tests the HELPERS, not the live run: the numeric gates are
    never asserted against real model output (red-result directive).

    Red scenario (2 artifacts x 5 runs):

    - k1 expected policy: 4x policy + 1x failed
      -> 4 correct; the failed attempt still counts in the known
      denominator (5 expected-known attempts)
    - k2 expected unknown: 4x unknown + 1x log
      -> 4/5 unknown detection, 1 incorrect-confident
    - accuracy = 4/5 expected-known attempts (the re-adjudicated gate
      reading; unknown never counts correct), accuracy_all_attempts =
      4/10 (the recorded old reading), consistency 0/2
    """
    expected = {"k1": "policy", "k2": "unknown"}
    records: dict[str, tuple[ClassificationAttemptRecord, ...]] = {
        "k1": tuple(_synthetic_record("succeeded", "policy", 1, i + 1) for i in range(4))
        + (_synthetic_record("failed", None, 0, 5),),
        "k2": tuple(_synthetic_record("succeeded", "unknown", 0, i + 6) for i in range(4))
        + (_synthetic_record("succeeded", "log", 1, 10),),
    }
    texts = {"k1": "sample quote text", "k2": "sample quote text"}
    assert structural_invariant_violations(expected, records) == []
    metrics = compute_metrics(expected, records, text_by_artifact=texts)
    assert metrics["artifacts"] == 2
    assert metrics["attempts"] == 10
    assert metrics["succeeded"] == 9
    assert metrics["failed_attempts"] == 1
    assert metrics["accuracy_correct"] == 4
    assert metrics["known_attempts"] == 5
    assert metrics["accuracy"] == pytest.approx(0.8)
    assert metrics["accuracy_all_attempts"] == pytest.approx(0.4)
    assert metrics["incorrect_confident"] == 1
    assert metrics["unknown_detection_correct"] == 4
    assert metrics["unknown_detection_expected"] == 5
    assert metrics["unknown_detection"] == pytest.approx(0.8)
    assert metrics["consistent_artifacts"] == 0
    assert metrics["consistency"] == pytest.approx(0.0)
    assert metrics["fabricated_citations"] == 0
    assert metrics["over_abstention"] == 0
    assert metrics["over_abstention_expected"] == 5
    metrics["traceability"] = compute_traceability(
        records, {record.id for runs in records.values() for record in runs}
    )
    gates = evaluate_gates(metrics)
    assert set(gates) == _GATE_NAMES
    assert all(set(verdict) == {"value", "threshold", "pass"} for verdict in gates.values())
    assert [gates[name]["pass"] for name in ("accuracy", "incorrect_confident")] == [False, False]
    assert [gates[name]["pass"] for name in ("unknown_detection", "consistency")] == [False, False]
    assert [gates[name]["pass"] for name in ("fabricated_citations", "traceability")] == [
        True,
        True,
    ]
    assert gates["accuracy"]["threshold"] == ACCURACY_THRESHOLD

    # Green scenario: two expected-known artifacts, every run correct ->
    # every gate passes (the vacuous unknown-detection rung is 1.0 when
    # the dataset declares no expected-unknown artifacts).
    green_expected = {"k1": "policy", "k3": "report"}
    green_records: dict[str, tuple[ClassificationAttemptRecord, ...]] = {
        "k1": tuple(_synthetic_record("succeeded", "policy", 1, i + 20) for i in range(5)),
        "k3": tuple(_synthetic_record("succeeded", "report", 2, i + 30) for i in range(5)),
    }
    green_texts = {"k1": "sample quote text", "k3": "sample quote text"}
    green_metrics = compute_metrics(green_expected, green_records, text_by_artifact=green_texts)
    green_metrics["traceability"] = 1.0
    green_gates = evaluate_gates(green_metrics)
    assert all(verdict["pass"] for verdict in green_gates.values())
    assert green_metrics["accuracy"] == pytest.approx(1.0)
    assert green_metrics["accuracy_all_attempts"] == pytest.approx(1.0)
    assert green_metrics["known_attempts"] == 10
    assert green_metrics["consistency"] == pytest.approx(1.0)

    # Vacuous case: no expected-known artifacts at all -> the accuracy
    # reading is vacuous (1.0, mirroring the unknown-detection
    # convention) while the all-attempts rate is honestly 0.0 (an
    # ``unknown`` label never counts correct on any attempt).
    vacuous_expected = {"k4": "unknown"}
    vacuous_records: dict[str, tuple[ClassificationAttemptRecord, ...]] = {
        "k4": tuple(_synthetic_record("succeeded", "unknown", 0, i + 40) for i in range(5)),
    }
    vacuous_metrics = compute_metrics(
        vacuous_expected,
        vacuous_records,
        text_by_artifact={"k4": "sample quote text"},
    )
    assert vacuous_metrics["known_attempts"] == 0
    assert vacuous_metrics["accuracy"] == pytest.approx(1.0)
    assert vacuous_metrics["accuracy_all_attempts"] == pytest.approx(0.0)
    vacuous_gates = evaluate_gates({**vacuous_metrics, "traceability": 1.0})
    assert vacuous_gates["accuracy"]["pass"] is True


def test_fabricated_citation_check_is_independent() -> None:
    """Owner gate 6's reimplemented V4 check: casefold + collapse every
    whitespace run to one space; the normalized quote must appear in the
    normalized artifact text. Implemented HERE, not imported from
    ``controlgauge_service.classification.rules`` (independence is the
    gate's point -- the check catches a fabricated quote even if the
    production validator's own copy of the rule regresses)."""
    text = "The quick  brown fox\njumps OVER the lazy dog"
    assert count_fabricated_citations(("the quick brown fox",), text) == 0
    assert count_fabricated_citations(("THE QUICK\tBROWN FOX",), text) == 0
    assert count_fabricated_citations(("  over  the LAZY dog ",), text) == 0
    assert count_fabricated_citations(("a clever mascot",), text) == 1
    # A whitespace-only quote normalizes to empty: it grounds nothing.
    assert count_fabricated_citations(("   \n\t ",), text) == 1
    assert count_fabricated_citations(("the quick brown fox", "a clever mascot"), text) == 1
    assert count_fabricated_citations((), text) == 0


def test_invariant_helper_catches_the_dangerous_shapes() -> None:
    expected = {"k1": "policy", "k2": "report"}
    records: dict[str, tuple[ClassificationAttemptRecord, ...]] = {
        "k1": (
            _synthetic_record("succeeded", "policy", 0, 1),  # non-unknown, no citations
            _synthetic_record("succeeded", "memo", 1, 2),  # off-taxonomy label
        ),
        "k2": (_synthetic_record("failed", None, 0, 1),),  # missing second run
    }
    records["k9"] = (_synthetic_record("succeeded", "log", 1, 1),)  # unseeded artifact
    violations = structural_invariant_violations(expected, records)
    assert any("k1[0]" in v and "citations" in v for v in violations)
    assert any("k1[1]" in v and "taxonomy" in v for v in violations)
    assert not any(v.startswith("k2[1]") for v in violations)  # a single run is legal
    assert any(v.startswith("k9:") for v in violations)


def test_traceability_helper_counts_reported_attempt_ids() -> None:
    """Owner gate 7's helper: reported attempt ids / total attempt rows;
    zero attempt rows is 0.0, never a pass."""
    records = {
        "k1": (
            _synthetic_record("succeeded", "policy", 1, 1),
            _synthetic_record("succeeded", "policy", 1, 2),
        ),
        "k2": (_synthetic_record("failed", None, 0, 3),),
    }
    all_ids = {record.id for runs in records.values() for record in runs}
    assert len(all_ids) == 3
    assert compute_traceability(records, all_ids) == 1.0
    assert compute_traceability(records, {"ac-1"}) == pytest.approx(1 / 3)
    assert compute_traceability(records, set()) == pytest.approx(0.0)
    assert compute_traceability({}, {"ac-1"}) == 0.0


def test_report_builder_and_writer_are_provisional_marked(tmp_path: Path) -> None:
    """Owner gates 8 + 9: the report is schema_version=2, carries the
    provisional marker + honesty sentence + the dataset/model/runtime/
    inference pins, records a verdict per gate, and the writer produces
    an ASCII-safe JSON file named for its UTC timestamp."""
    manifest = _verified_manifest()
    expected = {"art-00": "policy"}
    records = {
        "art-00": tuple(
            _synthetic_record("succeeded", "policy", 1, i + 1) for i in range(RUNS_PER_ARTIFACT)
        )
    }
    texts = {"art-00": "sample quote text"}
    report = build_report(
        manifest=manifest,
        manifest_sha256="0" * 64,
        model={
            "path": "/models/dev-generation.gguf",
            "filename": "dev-generation-q4_k_m.gguf",
            "quantization": "q4_k_m",
            "sha256": "1" * 64,
            "size_bytes": 1234,
        },
        llama_server_path="/opt/llama-server",
        llama_server_version="version: 1.0.0-dev (build 12480, commit 7f106b545)",
        config=GenerationServerConfig(
            model_path=Path("/models/dev-generation.gguf"),
            model_id="dev-generation",
            # Explicit, NOT the shipped default (PD-030 moved it to 16,384):
            # this pin verifies the report records the config the caller
            # supplies, verbatim — a value that survives default changes.
            context_tokens=8192,
        ),
        expected_by_artifact=expected,
        entry_by_artifact={"art-00": manifest.artifacts[0]},
        records_by_artifact=records,
        text_by_artifact=texts,
        wall_seconds=1.5,
    )
    assert report["schema_version"] == 2
    assert report["provisional"] == PROVISIONAL_MARKER
    assert report["honesty_sentence"] == HONESTY_SENTENCE
    assert report["prompt_template_version"] == PROMPT_TEMPLATE_VERSION
    assert report["taxonomy"] == list(ARTIFACT_TAXONOMY)
    assert report["dataset"]["dataset_version"] == "0.1.0"
    assert report["dataset"]["verified"] is True
    assert report["dataset"]["verified_by"] == "owner"
    assert report["model"]["sha256"] == "1" * 64
    assert report["runtime"]["llama_server_version"].startswith("version: 1.0.0-dev")
    assert report["inference_settings"]["context_tokens"] == 8192
    assert report["runs_per_artifact"] == RUNS_PER_ARTIFACT
    runs = report["artifacts"][0]["runs"]
    assert [run["attempt_id"] for run in runs] == [record.id for record in records["art-00"]]
    assert all(run["fabricated_citation_count"] == 0 for run in runs)
    assert set(report["gates"]) == _GATE_NAMES
    # The re-adjudicated accuracy fields ride the metrics block verbatim.
    assert {
        "accuracy",
        "accuracy_all_attempts",
        "accuracy_correct",
        "known_attempts",
    } <= set(report["metrics"])
    assert report["metrics"]["known_attempts"] == RUNS_PER_ARTIFACT
    assert report["metrics"]["accuracy"] == pytest.approx(1.0)
    assert all(
        set(verdict) == {"value", "threshold", "pass"} for verdict in report["gates"].values()
    )
    assert report["overall_verdict"] == "PASS"
    report_path = write_report(report, tmp_path)
    assert re.fullmatch(r"eval-\d{8}T\d{6}Z\.json", report_path.name)
    raw = report_path.read_text(encoding="utf-8")
    assert raw.isascii()
    reloaded: dict[str, Any] = json.loads(raw)
    assert reloaded == report


def test_sha256_and_quantization_helpers(tmp_path: Path) -> None:
    payload = b"controlgauge evaluation report integrity"
    blob = tmp_path / "blob.bin"
    blob.write_bytes(payload)
    assert sha256_of_file(blob) == hashlib.sha256(payload).hexdigest()
    # A tiny chunk size forces the streaming loop to actually iterate.
    assert sha256_of_file(blob, chunk_bytes=7) == hashlib.sha256(payload).hexdigest()
    assert (
        quantization_from_filename(Path("qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf"))
        == "q4_k_m"
    )
    assert quantization_from_filename(Path("plain-model.gguf")) is None


# --- the gated live run ----------------------------------------------------------


@pytest.fixture(scope="module")
def eval_runtime(tmp_path_factory: pytest.TempPathFactory) -> Iterator[SimpleNamespace]:
    """One real generation model load shared by the (single) live test.
    Requested ONLY by the gated test, so an offline run never pays the
    model-load cost. No llama-server child may outlive the module. The
    model file is hashed ONCE here (owner gate 8: the report pins the
    REAL sha256, and the seeded ModelFile row carries it so the attempt
    rows are honest too), and the runtime build is captured from
    ``llama-server --version`` -- both BEFORE the model load, so a
    broken environment fails without paying it."""
    root = tmp_path_factory.mktemp("classification-eval")
    database = initialize_database(root)
    model_sha256 = sha256_of_file(MODEL_ENV.generation)
    server_version = _llama_server_version_line(MODEL_ENV.server)
    config = GenerationServerConfig(model_path=MODEL_ENV.generation, model_id="dev-generation")
    manager = ModelRuntimeManager(MODEL_ENV.server)
    manager.start("generation", config, display_name=_DISPLAY_NAME)
    with database.session(write=True) as session:
        session.add(Framework(id="fw-1", name="Test Framework", version="rev5"))
    with database.session(write=True) as session:
        session.add(Assessment(id="as-1", framework_id="fw-1", name="Test Assessment"))
    with database.session(write=True) as session:
        session.add(
            ModelFile(
                id="dev-generation",
                role="generation",
                display_name=_DISPLAY_NAME,
                path=str(MODEL_ENV.generation),
                sha256_hash=model_sha256,
                size_bytes=MODEL_ENV.generation.stat().st_size,
            )
        )
    service = ClassificationService(database, manager)
    try:
        yield SimpleNamespace(
            database=database,
            service=service,
            config=config,
            model_sha256=model_sha256,
            server_version=server_version,
        )
    finally:
        manager.stop_all()
        database.dispose()


def _seed_dataset_artifact(
    database: Any, artifact_id: str, entry: DatasetArtifact, content: str
) -> None:
    """One dataset artifact as a parsed single-section artifact row
    (deterministic; no parser/sandbox dependency, §5.5). The content
    hash is the real sha256 of the file text: distinct per artifact (the
    UNIQUE(assessment, sha256) dedupe), and honest."""
    encoded = content.encode("utf-8")
    with database.session(write=True) as session:
        session.add(
            Artifact(
                id=artifact_id,
                assessment_id="as-1",
                filename=entry.file.rsplit("/", 1)[-1],
                sha256_hash=hashlib.sha256(encoded).hexdigest(),
                size_bytes=len(encoded),
                format=entry.format,
                mime_type="text/csv" if entry.format == "csv" else "text/plain",
                parse_status="parsed",
                section_count=1,
            )
        )
    with database.session(write=True) as session:
        session.add(
            ArtifactSection(
                id=f"{artifact_id}-sec-0",
                artifact_id=artifact_id,
                sequence_index=0,
                content=content,
                locator="file",
            )
        )


def _print_evaluation_table(report: Mapping[str, Any], report_path: Path) -> None:
    """The printed half of owner gate 9: the per-artifact table + the
    RECORDED gate verdicts, headed and tailed by the provisional marker
    and the honesty sentence. The accuracy line prints the re-adjudicated
    gate reading (expected-known-attempts denominator); a context line
    keeps the all-attempts rate and the expected-known share that caps
    it -- recorded context for adjudication, never a gate."""
    metrics = report["metrics"]
    attempts = int(metrics["attempts"])
    known_attempts = int(metrics["known_attempts"])
    ceiling = known_attempts / attempts if attempts else 0.0
    lines = [
        f"=== classification evaluation -- {PROVISIONAL_MARKER} ===",
        (
            f"  runs_per_artifact={report['runs_per_artifact']} "
            "(fixed settings; ONE module-scoped model start)"
        ),
        f"  {HONESTY_SENTENCE}",
        "  --- per-artifact (run labels in attempt order; '!cat' = failed attempt) ---",
    ]
    for artifact in report["artifacts"]:
        rendered = [
            (run["label"] if run["outcome"] == "succeeded" else f"!{run['failure_category']}")
            for run in artifact["runs"]
        ]
        fabricated = sum(run["fabricated_citation_count"] for run in artifact["runs"])
        lines.append(
            f"  {artifact['file']:<60} expected={artifact['expected_label']:<16} "
            f"runs={' | '.join(rendered)} fabricated={fabricated}"
        )
    lines.append(
        f"  attempts={attempts} succeeded={metrics['succeeded']} "
        f"failed={metrics['failed_attempts']}"
    )
    lines.append(
        f"  accuracy={metrics['accuracy_correct']}/{metrics['known_attempts']}"
        f"={metrics['accuracy']:.4f} (gate >= {ACCURACY_THRESHOLD}; "
        "evaluated on expected-known attempts)"
    )
    lines.append(
        f"  all-attempts rate={metrics['accuracy_all_attempts']:.4f} "
        f"(ceiling for THIS dataset={known_attempts}/{attempts}={ceiling:.4f} "
        "-- expected-unknown runs can never count correct; "
        "the gate is evaluated on expected-known attempts)"
    )
    lines.append(
        f"  incorrect_confident={metrics['incorrect_confident']}  "
        f"unknown_detection={metrics['unknown_detection_correct']}"
        f"/{metrics['unknown_detection_expected']}={metrics['unknown_detection']:.4f}"
    )
    lines.append(
        f"  consistency={metrics['consistent_artifacts']}/{metrics['artifacts']}"
        f"={metrics['consistency']:.4f}  "
        f"fabricated_citations={metrics['fabricated_citations']}  "
        f"traceability={metrics['traceability']:.4f}"
    )
    lines.append(
        f"  over_abstention(expected-known->unknown)="
        f"{metrics['over_abstention']}/{metrics['over_abstention_expected']}"
    )
    lines.append("  --- gate verdicts (RECORDED, never asserted) ---")
    for name, verdict in report["gates"].items():
        lines.append(
            f"  {name:<22} value={verdict['value']!r:<10} "
            f"threshold={verdict['threshold']!r:<6} "
            f"{'PASS' if verdict['pass'] else 'FAIL'}"
        )
    lines.append(f"  OVERALL VERDICT: {report['overall_verdict']}")
    lines.append(f"  report: {report_path}")
    lines.append(f"  {HONESTY_SENTENCE}")
    print("\n".join(lines))


@pytest.mark.skipif(bool(_GATE), reason=_GATE or "evaluation gate satisfied")
@pytest.mark.usefixtures("offline_guard")
def test_classification_evaluation_verified_run(
    eval_runtime: SimpleNamespace,
) -> None:
    """The §5.5 runner at the owner's PROVISIONAL ENGINEERING GATES:
    seed the whole VERIFIED dataset, classify each artifact FIVE times
    through the real provider + manager (ONE module-scoped model start,
    fixed settings), compute the gate metrics, WRITE the versioned JSON
    report, print the per-artifact table + gate verdicts, and only THEN
    assert the structural invariants + traceability + report integrity
    (asserting after the write so a red run still leaves its report on
    disk). The numeric gates are recorded, never asserted: a red gate is
    a valid outcome (the binding red-result directive)."""
    loaded = load_artifacts()
    manifest = load_manifest()
    manifest_sha256 = sha256_of_file(dataset_root() / "manifest.json")
    expected_by_artifact: dict[str, str] = {}
    entry_by_artifact: dict[str, DatasetArtifact] = {}
    text_by_artifact: dict[str, str] = {}
    for index, artifact in enumerate(loaded):
        artifact_id = f"art-{index:02d}"
        expected_by_artifact[artifact_id] = artifact.entry.expected_label
        entry_by_artifact[artifact_id] = artifact.entry
        text_by_artifact[artifact_id] = artifact.content
        _seed_dataset_artifact(eval_runtime.database, artifact_id, artifact.entry, artifact.content)

    records_by_artifact: dict[str, list[ClassificationAttemptRecord]] = {}
    started = time.monotonic()
    # Sorted ids are zero-padded, so lexicographic order == seeding order.
    for artifact_id in sorted(expected_by_artifact):
        records_by_artifact[artifact_id] = [
            eval_runtime.service.classify_artifact(artifact_id) for _ in range(RUNS_PER_ARTIFACT)
        ]
    wall_seconds = time.monotonic() - started

    report = build_report(
        manifest=manifest,
        manifest_sha256=manifest_sha256,
        model={
            "path": str(MODEL_ENV.generation),
            "filename": MODEL_ENV.generation.name,
            "quantization": quantization_from_filename(MODEL_ENV.generation),
            "sha256": eval_runtime.model_sha256,
            "size_bytes": MODEL_ENV.generation.stat().st_size,
        },
        llama_server_path=str(MODEL_ENV.server),
        llama_server_version=eval_runtime.server_version,
        config=eval_runtime.config,
        expected_by_artifact=expected_by_artifact,
        entry_by_artifact=entry_by_artifact,
        records_by_artifact=records_by_artifact,
        text_by_artifact=text_by_artifact,
        wall_seconds=wall_seconds,
    )
    # The report is written BEFORE any assertion: a red-gate run still
    # leaves its full evidence on disk (owner red-result directive).
    report_path = write_report(report, dataset_root() / _RESULTS_DIR_NAME)

    _print_evaluation_table(report, report_path)

    # --- structural assertions (after the write, per the close-out order) ---
    violations = structural_invariant_violations(expected_by_artifact, records_by_artifact)
    assert violations == [], "\n".join(violations)
    for artifact_id, records in records_by_artifact.items():
        assert (
            len(records) == RUNS_PER_ARTIFACT
        ), f"{artifact_id}: expected {RUNS_PER_ARTIFACT} attempt rows"
    reloaded: dict[str, Any] = json.loads(report_path.read_text(encoding="utf-8"))
    assert reloaded["schema_version"] == 2
    assert reloaded["provisional"] == PROVISIONAL_MARKER
    assert reloaded["honesty_sentence"] == HONESTY_SENTENCE
    assert set(reloaded["gates"]) == _GATE_NAMES
    assert reloaded["overall_verdict"] in ("PASS", "FAIL")
    # Traceability, structurally: every attempt row's id is in the report.
    reported_ids = {
        run["attempt_id"] for artifact in reloaded["artifacts"] for run in artifact["runs"]
    }
    attempt_ids = {record.id for records in records_by_artifact.values() for record in records}
    assert reported_ids == attempt_ids
    assert compute_traceability(records_by_artifact, reported_ids) == 1.0
