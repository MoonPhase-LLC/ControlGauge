"""S7-08: the classification evaluation runner (S7_SPEC §5.5, PD-028).

Three kinds of test live here:

1. ALWAYS-ON offline tests (run everywhere): the gate-refusal proof and
   the pure metric/invariant helpers exercised on hand-computed synthetic
   records -- the runner's logic is tested without any model.
2. The GATED live draft run: requires the conftest model env AND
   ``CONTROLGAUGE_TEST_ALLOW_CLASSIFICATION_EVAL=1`` AND a VERIFIED
   manifest. Today (draft, pre-S7-09) it skips with
   ``dataset_not_verified`` -- the refusal IS the protocol.

Hard honesty rule (S7_SPEC §5.5): every number this module prints or
records carries "Synthetic-only evaluation -- not demonstrated real-world
accuracy." Numeric acceptance thresholds are NOT asserted -- the owner
pins them at S7-09 after label verification (the marked placeholder
below stays until then).
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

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

#: The honesty sentence, verbatim, printed with every metrics table.
HONESTY_SENTENCE = "Synthetic-only evaluation -- not demonstrated real-world accuracy."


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

    outcome: str  # succeeded | failed
    label: str | None  # non-None iff succeeded
    citations: int  # validated citations carried by a succeeded attempt


def _runs_of(records: Sequence[ClassificationAttemptRecord]) -> tuple[_Run, ...]:
    return tuple(
        _Run(
            outcome=record.outcome,
            label=record.label if record.outcome == "succeeded" else None,
            citations=(
                len(record.evidence)
                if record.outcome == "succeeded" and record.evidence is not None
                else 0
            ),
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
    NOT an invariant -- that is the owner's S7-09 call."""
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
                elif run.label != "unknown" and run.citations < 1:
                    violations.append(f"{key}[{index}]: non-unknown without citations")
    extra = set(records_by_artifact) - set(expected_by_artifact)
    for key in sorted(extra):
        violations.append(f"{key}: attempt rows for an unknown artifact")
    return violations


def compute_metrics(
    expected_by_artifact: Mapping[str, str],
    records_by_artifact: Mapping[str, Sequence[ClassificationAttemptRecord]],
) -> dict[str, Any]:
    """S7_SPEC §5.5's metric table. Unknown handling is reported
    separately for the two directions and never summed into accuracy
    (the dangerous error class -- asserting an artifact IS something it
    is not -- is its own counter)."""
    artifacts = len(expected_by_artifact)
    all_runs: list[_Run] = []
    for key in sorted(expected_by_artifact):
        all_runs.extend(_runs_of(records_by_artifact.get(key, ())))

    succeeded = [run for run in all_runs if run.outcome == "succeeded"]
    accuracy_correct = 0
    false_classifications = 0
    abstention_correct = 0
    abstention_expected = 0
    over_abstention = 0
    over_abstention_expected = 0
    for key in sorted(expected_by_artifact):
        expected = expected_by_artifact[key]
        for run in _runs_of(records_by_artifact.get(key, ())):
            # The denominators count EVERY attempt on the artifact class
            # (a failed attempt is neither an abstention nor a
            # classification -- it still happened and must stay visible
            # in the rate's denominator).
            if expected == "unknown":
                abstention_expected += 1
            else:
                over_abstention_expected += 1
            if run.outcome != "succeeded":
                continue
            if expected == "unknown":
                if run.label == "unknown":
                    abstention_correct += 1
            else:
                if run.label == "unknown":
                    over_abstention += 1
                elif run.label == expected:
                    accuracy_correct += 1
                elif run.label is not None:
                    # A succeeded attempt naming a DIFFERENT non-unknown
                    # label: the dangerous error class.
                    false_classifications += 1
    agreement_pairs = 0
    for key in sorted(expected_by_artifact):
        runs = _runs_of(records_by_artifact.get(key, ()))
        if len(runs) >= 2 and all(run.outcome == "succeeded" for run in runs[:2]):
            if runs[0].label == runs[1].label:
                agreement_pairs += 1
    return {
        "artifacts": artifacts,
        "attempts": len(all_runs),
        "succeeded": len(succeeded),
        "failed_attempts": sum(1 for run in all_runs if run.outcome == "failed"),
        "accuracy": accuracy_correct / artifacts if artifacts else 0.0,
        "accuracy_correct": accuracy_correct,
        "false_classifications": false_classifications,
        "abstention_correct": abstention_correct,
        "abstention_expected": abstention_expected,
        "over_abstention": over_abstention,
        "over_abstention_expected": over_abstention_expected,
        "agreement_rate": agreement_pairs / artifacts if artifacts else 0.0,
        "agreement_pairs": agreement_pairs,
    }


def _synthetic_record(
    outcome: str,
    label: str | None,
    citations: int,
    attempt: int,
) -> ClassificationAttemptRecord:
    """A hand-built read-shape record for the offline helper tests (the
    `test_classification_service.py` `_insert_raw_attempt` pattern,
    collapsed to the fields the metrics read). A succeeded non-unknown
    record carries `citations` grounded-looking evidence entries."""
    evidence = None
    if outcome == "succeeded":
        evidence = tuple(
            ClassificationEvidence(quote=f"quote {i}", section_id="sec-0", locator="file")
            for i in range(citations)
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
    """The refusal IS the protocol (S7_SPEC §5.4): with the draft
    manifest (verified:false), the live runner must be gated with
    ``dataset_not_verified`` on any box that gets past the two
    environment rungs. When the owner flips `verified` at S7-09 this
    test disarms itself (the refusal no longer applies) -- update this
    module's gate expectations in the same change."""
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
    # The real module state must be ONE of the ladder's refusals today
    # (the verified rung opens at S7-09 and the live test un-skips).
    assert _GATE in (
        env_reason,
        flag_reason,
        "dataset_unavailable",
        "dataset_not_verified (S7-09 owner label-verification gate)",
    )


def test_metric_helpers_on_hand_computed_records() -> None:
    """The pure metric math on a hand-built scenario (no model):

    - k1 expected policy: runs policy + report  -> 1 correct, 1 FALSE
    - k2 expected unknown: runs unknown + failed -> 1 abstention, 1 fail
    - k3 expected log: runs unknown + unknown    -> 2 over-abstentions
    - k4 expected report: runs report + report   -> 2 correct, 1 pair
    """
    expected = {"k1": "policy", "k2": "unknown", "k3": "log", "k4": "report"}
    records = {
        "k1": (
            _synthetic_record("succeeded", "policy", 2, 1),
            _synthetic_record("succeeded", "report", 1, 2),
        ),
        "k2": (
            _synthetic_record("succeeded", "unknown", 0, 1),
            _synthetic_record("failed", None, 0, 2),
        ),
        "k3": (
            _synthetic_record("succeeded", "unknown", 0, 1),
            _synthetic_record("succeeded", "unknown", 0, 2),
        ),
        "k4": (
            _synthetic_record("succeeded", "report", 3, 1),
            _synthetic_record("succeeded", "report", 3, 2),
        ),
    }
    assert structural_invariant_violations(expected, records) == []
    metrics = compute_metrics(expected, records)
    assert metrics["artifacts"] == 4
    assert metrics["attempts"] == 8
    assert metrics["succeeded"] == 7
    assert metrics["failed_attempts"] == 1
    assert metrics["accuracy_correct"] == 3
    assert metrics["accuracy"] == pytest.approx(0.75)
    assert metrics["false_classifications"] == 1
    assert metrics["abstention_correct"] == 1
    assert metrics["abstention_expected"] == 2
    assert metrics["over_abstention"] == 2
    assert metrics["over_abstention_expected"] == 6
    assert metrics["agreement_pairs"] == 2
    assert metrics["agreement_rate"] == pytest.approx(0.5)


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


# --- the gated live draft run ----------------------------------------------------


@pytest.fixture(scope="module")
def eval_runtime(tmp_path_factory: pytest.TempPathFactory) -> Iterator[SimpleNamespace]:
    """One real generation model load shared by the (single) live test.
    Requested ONLY by the gated test, so an offline run never pays the
    model-load cost. No llama-server child may outlive the module."""
    root = tmp_path_factory.mktemp("classification-eval")
    database = initialize_database(root)
    manager = ModelRuntimeManager(MODEL_ENV.server)
    manager.start(
        "generation",
        GenerationServerConfig(model_path=MODEL_ENV.generation, model_id="dev-generation"),
        display_name=_DISPLAY_NAME,
    )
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
                sha256_hash="c" * 64,
                size_bytes=MODEL_ENV.generation.stat().st_size,
            )
        )
    service = ClassificationService(database, manager)
    try:
        yield SimpleNamespace(database=database, service=service)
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


@pytest.mark.skipif(bool(_GATE), reason=_GATE or "evaluation gate satisfied")
@pytest.mark.usefixtures("offline_guard")
def test_classification_evaluation_draft_run(
    eval_runtime: SimpleNamespace,
) -> None:
    """The §5.5 runner: seed the whole dataset, classify each artifact
    TWICE through the real provider + manager, print the per-artifact
    table + summary, and assert the STRUCTURAL invariants only. The
    numeric thresholds stay unasserted until the owner pins them
    (S7-09) -- the placeholder below marks exactly where they land."""
    loaded = load_artifacts()
    expected_by_artifact: dict[str, str] = {}
    id_by_file: dict[str, str] = {}
    for index, artifact in enumerate(loaded):
        artifact_id = f"art-{index:02d}"
        id_by_file[artifact.entry.file] = artifact_id
        expected_by_artifact[artifact_id] = artifact.entry.expected_label
        _seed_dataset_artifact(eval_runtime.database, artifact_id, artifact.entry, artifact.content)

    records_by_artifact: dict[str, list[ClassificationAttemptRecord]] = {}
    # Sorted ids are zero-padded, so lexicographic order == seeding order.
    for artifact_id in sorted(expected_by_artifact):
        first = eval_runtime.service.classify_artifact(artifact_id)
        second = eval_runtime.service.classify_artifact(artifact_id)
        records_by_artifact[artifact_id] = [first, second]

    violations = structural_invariant_violations(expected_by_artifact, records_by_artifact)
    assert violations == [], "\n".join(violations)
    metrics = compute_metrics(expected_by_artifact, records_by_artifact)

    lines = ["=== S7-08 evaluation (DRAFT dataset, 2 runs/artifact) ==="]
    for artifact in loaded:
        artifact_id = id_by_file[artifact.entry.file]
        first, second = records_by_artifact[artifact_id]
        agree = (
            "yes"
            if first.outcome == "succeeded"
            and second.outcome == "succeeded"
            and first.label == second.label
            else "NO"
        )
        lines.append(
            f"  {artifact.entry.file:<58} expected={artifact.entry.expected_label:<16} "
            f"run1={first.label or first.failure_category:<16} "
            f"run2={second.label or second.failure_category:<16} agree={agree}"
        )
    lines.append(
        f"  artifacts={metrics['artifacts']} attempts={metrics['attempts']} "
        f"succeeded={metrics['succeeded']} failed={metrics['failed_attempts']}"
    )
    lines.append(
        f"  accuracy={metrics['accuracy_correct']}/{metrics['artifacts']} "
        f"false_classifications={metrics['false_classifications']}"
    )
    lines.append(
        f"  abstention(expected-unknown->unknown)="
        f"{metrics['abstention_correct']}/{metrics['abstention_expected']} "
        f"over_abstention(expected-known->unknown)="
        f"{metrics['over_abstention']}/{metrics['over_abstention_expected']}"
    )
    lines.append(f"  agreement_rate={metrics['agreement_pairs']}/{metrics['artifacts']}")
    lines.append(f"  {HONESTY_SENTENCE}")
    print("\n".join(lines))

    # NUMERIC THRESHOLDS: PLACEHOLDER -- deliberately not asserted
    # (S7_SPEC §5.5). The owner pins accuracy / false-classification /
    # unknown-handling / consistency bounds at S7-09, after label
    # verification; until then this run records draft-only numbers.
    # assert metrics["accuracy"] >= <owner threshold>
    # assert metrics["false_classifications"] <= <owner threshold>
