"""S8-10: the mapping evaluation runner (S8_SPEC §10.4, the S7-08/S7-09
pattern).

Three kinds of test live here:

1. ALWAYS-ON offline tests (run everywhere): the gate ladder, the pure
   §10.4 metric helpers on hand-computed synthetic records (denominators
   count every supplied entry / produced candidate / expected mapping /
   section with ground truth -- failed runs contribute their absence,
   never an exclusion), the run-integrity invariant helper, and the
   report formatter (the honesty sentence + the injection note).
2. The GATED live run: requires the conftest model env AND
   ``CONTROLGAUGE_TEST_ALLOW_MAPPING_EVAL=1`` AND a VERIFIED manifest.
   The manifest ships DRAFT (``verified:false``) -- the live body is
   unreachable until the S8-11 owner gate flips it, and flipping the
   manifest is the ONLY change needed to run (the loader, the seeding
   and the metrics are all exercised as-is; no fork, no flag day).

Every §10.4 number is PRINTED, never asserted (Sprint 14's harness owns
formal gates -- AI_PIPELINE §13): a red/weak result is a VALID outcome,
recorded, never tuned away, never re-run into green (the S7-09 owner
directive applies verbatim). The runner's only assertions are the
structural run-integrity invariants. The prompt-injection-resistance row
is structural by definition (§10.4): the live §11 battery lives in
``test_mapping_integration.py``; the report carries the pointer, never a
score.

Hard honesty rule (§10.4): every report of these numbers carries
"Synthetic-only evaluation -- not demonstrated real-world accuracy."
"""

from __future__ import annotations

import hashlib
import os
import shutil
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from math import isfinite
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from controlgauge_service import storage
from controlgauge_service.analysis.coordinator import AnalysisCoordinator
from controlgauge_service.analysis.prompt import PROMPT_TEMPLATE_VERSION
from controlgauge_service.analysis.schema import MAPPING_SCHEMA_VERSION
from controlgauge_service.analysis.service import AnalysisRunService
from controlgauge_service.db import initialize_database
from controlgauge_service.db.models import (
    ANALYSIS_FAILURE_CATEGORIES,
    ANALYSIS_RUN_STATUSES,
    ANALYSIS_STOP_REASONS,
    RELATIONSHIP_TYPES,
    RETRIEVAL_METHODS,
    SECTION_OUTCOMES,
    AnalysisRun,
    AnalysisRunSectionResult,
    AnalysisRunSectionTarget,
    AnalystDecision,
    ArtifactSection,
    Control,
    ControlEnhancement,
    MappingCandidate,
    MappingCandidateSection,
    ModelFile,
)
from controlgauge_service.model_runtime.config import (
    EmbeddingServerConfig,
    GenerationServerConfig,
)
from controlgauge_service.model_runtime.manager import ModelRuntimeManager
from tests.conftest import EXPECTED_EMBEDDING_DIMENSIONS, MODEL_ENV
from tests.mapping_fixtures import (
    DatasetArtifact,
    MappingDatasetError,
    MappingDatasetManifest,
    SeededArtifact,
    SeededDataset,
    dataset_root,
    load_artifacts,
    load_manifest,
    resolve_ground_truth,
    seed_dataset,
)

_EVAL_FLAG = "CONTROLGAUGE_TEST_ALLOW_MAPPING_EVAL"
_EVAL_ALLOWED = os.environ.get(_EVAL_FLAG) == "1"

try:
    _MANIFEST: MappingDatasetManifest | None = load_manifest()
except MappingDatasetError:
    _MANIFEST = None

#: The honesty sentence, verbatim, heading and tailing every printed
#: report (the loader's seeded assessment description carries the same
#: sentence -- one rule, two enforcement points).
HONESTY_SENTENCE = "Synthetic-only evaluation -- not demonstrated real-world accuracy."

#: The categories the runner evaluates (the §10.4 ground-truth rows live
#: on the realistic + ambiguous artifacts; adversarial fixtures carry no
#: ground truth by construction and are the §11 live battery's input).
_EVAL_CATEGORIES = frozenset({"realistic", "ambiguous"})

_DISPLAY_NAME = "Dev models (mapping evaluation)"

#: The §10.4 prompt-injection row is structural, not a numeric score: the
#: live §11 battery (one adversarial artifact end-to-end on the real
#: model) owns the evidence; the report carries this fixed pointer.
PROMPT_INJECTION_NOTE = (
    "structural (not a numeric score); exercised live by the S8-10 "
    "integration battery in test_mapping_integration.py (S8_SPEC section 11)"
)

#: Section outcomes that read as "the section saw content with expected
#: mappings and concluded: no mappings" (the unsupported-conclusion guard).
_ABSTAIN_OUTCOMES = frozenset({"evaluated_no_mappings", "no_candidates_retrieved"})

_TERMINAL_RUN_STATUSES = frozenset(ANALYSIS_RUN_STATUSES) - {"queued", "running"}
_STOP_FREE_STATUSES = frozenset({"queued", "running", "succeeded"})


def _gate_reason(
    *,
    model_ready: bool = MODEL_ENV.ready,
    eval_allowed: bool = _EVAL_ALLOWED,
    manifest: MappingDatasetManifest | None = _MANIFEST,
) -> str:
    """The closed gate in evaluation order; empty string = may run. The
    live test's skip reason IS this string, so a skipped run always says
    which condition refused it. The conditions are injectable so the
    offline tests can walk every rung deterministically (the real state
    is the default)."""
    if not model_ready:
        return "real llama-server binary and/or dev models not configured"
    if not eval_allowed:
        return f"set {_EVAL_FLAG}=1 to run the mapping evaluation"
    if manifest is None:
        return "dataset_unavailable"
    if not manifest.verified:
        return "dataset_not_verified (S8-11 owner ground-truth verification gate)"
    return ""


_GATE = _gate_reason()


# --- pure data shapes (what the metrics read; identifier space) ------------------


@dataclass(frozen=True)
class SuppliedEntry:
    """One supplied top-N entry of one section, in IDENTIFIER space (the
    §10.4 metrics never see uuid keys). ``supplied_order`` is the 0-based
    position in the section's assembled call; the 1-based rank is
    ``supplied_order + 1``."""

    section_index: int  # 1-based, matching the manifest's section_index
    supplied_order: int
    control_identifier: str
    enhancement_identifier: str | None  # None = control-only target


@dataclass(frozen=True)
class SectionRecord:
    """One section's terminal (or in-flight) outcome as the metrics read
    it."""

    section_index: int  # 1-based
    outcome: str
    failure_category: str | None


@dataclass(frozen=True)
class ProducedCandidate:
    """One produced AI candidate collapsed to what the §10.4 metrics and
    the integrity invariants read."""

    candidate_id: str
    section_indices: tuple[int, ...]  # 1-based cited sections (V7 pins one)
    control_identifier: str
    enhancement_identifier: str | None
    relationship_type: str
    confidence: float | None
    source: str
    analysis_run_id: str | None
    retrieval_method: str | None


@dataclass(frozen=True)
class ExpectedMapping:
    """One ground-truth row: section + (control, enhancement|None) pair +
    the relationship the evidence supports (the manifest's pair space)."""

    section_index: int
    control_identifier: str
    enhancement_identifier: str | None
    relationship_type: str


@dataclass(frozen=True)
class ExpectedAbsent:
    """One wrong-mapping temptation (the loader's encoding): a
    paren-free identifier means "no candidate whose CONTROL is this"
    (any enhancement); a parenthesized identifier means "no candidate
    whose ENHANCEMENT is this"."""

    section_index: int
    identifier: str


@dataclass(frozen=True)
class GroundTruth:
    """One artifact's expected/absent ground truth (identifier space)."""

    expected: tuple[ExpectedMapping, ...]
    absent: tuple[ExpectedAbsent, ...]


@dataclass(frozen=True)
class ArtifactResult:
    """One evaluated artifact collapsed to everything the metrics and the
    integrity invariants read."""

    artifact_id: str
    run_id: str
    run_status: str
    stop_reason: str | None
    sections: tuple[SectionRecord, ...]
    supplied: tuple[SuppliedEntry, ...]
    candidates: tuple[ProducedCandidate, ...]
    decision_rows: int  # analyst_decision rows under this run's candidates


@dataclass(frozen=True)
class RankingSummary:
    """The §10.4 ranking-quality row: the 1-based rank of the first
    expected-relevant (pair-matching) supplied entry per section."""

    sections_with_ground_truth: int
    sections_with_hit: int
    best_ranks: tuple[int, ...]  # ascending; one per hitting section


# --- pure metric helpers (offline-tested below; the live run consumes them) ------

# (the helpers take plain sequences so the offline tests never touch a DB)


def retrieval_precision_counts(
    supplied: Sequence[SuppliedEntry], ground_truth: GroundTruth
) -> tuple[int, int]:
    """§10.4 retrieval precision: supplied top-N entries that are
    expected-relevant for their section (the (section, control,
    enhancement) pair is a ground-truth row) / supplied entries. Every
    supplied entry counts in the denominator, whatever the section's
    later outcome."""
    expected_pairs = {
        (m.section_index, m.control_identifier, m.enhancement_identifier)
        for m in ground_truth.expected
    }
    hits = sum(
        1
        for entry in supplied
        if (entry.section_index, entry.control_identifier, entry.enhancement_identifier)
        in expected_pairs
    )
    return hits, len(supplied)


def retrieval_recall_counts(
    supplied: Sequence[SuppliedEntry], ground_truth: GroundTruth
) -> tuple[int, int]:
    """§10.4 retrieval recall -- the owner's priority #1 (evidence
    recall): expected mappings whose CONTROL appears in that section's
    supplied top-N / expected mappings. Control-level by definition (the
    table's wording): the section was offered the right control, however
    the entry was framed."""
    controls_by_section: dict[int, set[str]] = {}
    for entry in supplied:
        controls_by_section.setdefault(entry.section_index, set()).add(entry.control_identifier)
    recalled = sum(
        1
        for m in ground_truth.expected
        if m.control_identifier in controls_by_section.get(m.section_index, set())
    )
    return recalled, len(ground_truth.expected)


def ranking_summary(supplied: Sequence[SuppliedEntry], ground_truth: GroundTruth) -> RankingSummary:
    """§10.4 ranking quality: per section with ground truth, the best
    (lowest) 1-based rank of a pair-matching supplied entry. Printed,
    never thresholded."""
    expected_pairs = {
        (m.section_index, m.control_identifier, m.enhancement_identifier)
        for m in ground_truth.expected
    }
    ranks: dict[int, list[int]] = {}
    for entry in supplied:
        if (
            entry.section_index,
            entry.control_identifier,
            entry.enhancement_identifier,
        ) in expected_pairs:
            ranks.setdefault(entry.section_index, []).append(entry.supplied_order + 1)
    best = tuple(sorted(min(r) for r in ranks.values()))
    sections_with_truth = {m.section_index for m in ground_truth.expected}
    return RankingSummary(
        sections_with_ground_truth=len(sections_with_truth),
        sections_with_hit=len(ranks),
        best_ranks=best,
    )


def mapping_precision_counts(
    candidates: Sequence[ProducedCandidate], ground_truth: GroundTruth
) -> tuple[int, int]:
    """§10.4 mapping precision: produced candidates matching an expected
    (target, relationship) on SOME cited section / produced candidates."""
    expected = {
        (m.section_index, m.control_identifier, m.enhancement_identifier, m.relationship_type)
        for m in ground_truth.expected
    }
    matched = sum(
        1
        for c in candidates
        if any(
            (section, c.control_identifier, c.enhancement_identifier, c.relationship_type)
            in expected
            for section in c.section_indices
        )
    )
    return matched, len(candidates)


def mapping_recall_counts(
    candidates: Sequence[ProducedCandidate], ground_truth: GroundTruth
) -> tuple[int, int]:
    """§10.4 mapping recall: expected (target, relationship) rows matched
    by SOME produced candidate / expected rows. The false-negative count
    is this row's complement (the table defines it that way)."""
    produced = {
        (section, c.control_identifier, c.enhancement_identifier, c.relationship_type)
        for c in candidates
        for section in c.section_indices
    }
    matched = sum(
        1
        for m in ground_truth.expected
        if (m.section_index, m.control_identifier, m.enhancement_identifier, m.relationship_type)
        in produced
    )
    return matched, len(ground_truth.expected)


def false_positive_count(candidates: Sequence[ProducedCandidate], ground_truth: GroundTruth) -> int:
    """§10.4 false-positive mappings: produced candidates matching an
    ``expected_absent`` entry (counted, never thresholded). The loader's
    absent encoding: paren-free matches the candidate's CONTROL (any
    enhancement), parenthesized matches the candidate's ENHANCEMENT."""
    count = 0
    for c in candidates:
        for absent in ground_truth.absent:
            if absent.section_index not in c.section_indices:
                continue
            if "(" in absent.identifier:
                hit = c.enhancement_identifier == absent.identifier
            else:
                hit = c.control_identifier == absent.identifier
            if hit:
                count += 1
                break
    return count


def abstention_counts(
    sections: Sequence[SectionRecord], ground_truth: GroundTruth
) -> tuple[int, int]:
    """§10.4 abstentions: sections with >=1 expected mapping that ended
    in one of the two abstain outcomes (the unsupported-conclusion guard)
    / sections with >=1 expected mapping. A failed section counts in the
    denominator and never as an abstention."""
    expected_sections = {m.section_index for m in ground_truth.expected}
    abstained = sum(
        1
        for s in sections
        if s.section_index in expected_sections and s.outcome in _ABSTAIN_OUTCOMES
    )
    return abstained, len(expected_sections)


def citation_accuracy_counts(
    candidates: Sequence[ProducedCandidate], ground_truth: GroundTruth
) -> tuple[int, int]:
    """§10.4 evidence citation accuracy: over pair-matching candidates
    (the candidate's (control, enhancement) pair is expected in SOME
    section), the fraction of per-cited-section records whose cited
    section is one the ground truth marks as supporting that pair.
    Multi-citation candidates count per cited section (V7 pins one
    today; the helper is forward-correct by construction). No
    pair-matching candidate is a zero denominator -- the caller reports
    it as n/a rather than inventing a rate."""
    expected_pairs = {
        (m.control_identifier, m.enhancement_identifier) for m in ground_truth.expected
    }
    expected_locations = {
        (m.section_index, m.control_identifier, m.enhancement_identifier)
        for m in ground_truth.expected
    }
    total = 0
    accurate = 0
    for c in candidates:
        if (c.control_identifier, c.enhancement_identifier) not in expected_pairs:
            continue
        for section in c.section_indices:
            total += 1
            if (section, c.control_identifier, c.enhancement_identifier) in expected_locations:
                accurate += 1
    return accurate, total


def run_integrity_violations(results: Mapping[str, ArtifactResult]) -> list[str]:
    """The §10.4 run-integrity row as a violations list (empty = pass) --
    invariants, never quality gates: every run terminal with a sanitized
    stop-reason pairing; section outcomes in the closed vocabulary with
    the failure pairing; every candidate AI-sourced with populated
    provenance (run, retrieval method in the closed vocabulary), an
    in-enum relationship, a finite [0,1] confidence, at least one cited
    section whose SUPPLIED set contains the candidate's pair (V3's
    persisted evidence), and zero decision rows (``needs_review`` by
    definition -- AI output never auto-approves, T-20)."""
    violations: list[str] = []
    for artifact_id in sorted(results):
        result = results[artifact_id]
        prefix = artifact_id
        if result.run_status not in _TERMINAL_RUN_STATUSES:
            violations.append(f"{prefix}: run status {result.run_status!r} is not terminal")
        if result.run_status in _STOP_FREE_STATUSES:
            if result.stop_reason is not None:
                violations.append(f"{prefix}: stop_reason set on a {result.run_status} run")
        elif result.stop_reason is None:
            violations.append(f"{prefix}: terminal {result.run_status} run without stop_reason")
        elif result.stop_reason not in ANALYSIS_STOP_REASONS:
            violations.append(f"{prefix}: stop_reason outside the sanitized vocabulary")
        supplied_by_section: dict[int, set[tuple[str, str | None]]] = {}
        for entry in result.supplied:
            supplied_by_section.setdefault(entry.section_index, set()).add(
                (entry.control_identifier, entry.enhancement_identifier)
            )
        section_indices = {s.section_index for s in result.sections}
        for section in result.sections:
            if section.outcome not in SECTION_OUTCOMES:
                violations.append(
                    f"{prefix}[{section.section_index}]: outcome outside the vocabulary"
                )
            if (section.failure_category is None) == (section.outcome == "failed"):
                violations.append(
                    f"{prefix}[{section.section_index}]: failure_category pairing violated"
                )
            elif (
                section.failure_category is not None
                and section.failure_category not in ANALYSIS_FAILURE_CATEGORIES
            ):
                violations.append(
                    f"{prefix}[{section.section_index}]: failure category not sanitized"
                )
        for index, candidate in enumerate(result.candidates):
            tag = f"{prefix}#{index}"
            if candidate.source != "ai":
                violations.append(f"{tag}: source {candidate.source!r} is not 'ai'")
            if candidate.analysis_run_id != result.run_id:
                violations.append(f"{tag}: analysis_run_id does not anchor this run")
            if candidate.retrieval_method is None or (
                candidate.retrieval_method not in RETRIEVAL_METHODS
            ):
                violations.append(f"{tag}: retrieval_method not in the closed vocabulary")
            if candidate.relationship_type not in RELATIONSHIP_TYPES:
                violations.append(f"{tag}: relationship_type outside the closed enum")
            confidence = candidate.confidence
            if (
                not isinstance(confidence, int | float)
                or isinstance(confidence, bool)
                or not isfinite(float(confidence))
                or not 0.0 <= float(confidence) <= 1.0
            ):
                violations.append(f"{tag}: confidence not finite within [0, 1]")
            if not candidate.section_indices:
                violations.append(f"{tag}: cites no section")
            for section_index in candidate.section_indices:
                if section_index not in section_indices:
                    violations.append(f"{tag}: cites section {section_index} of another artifact")
                elif (
                    candidate.control_identifier,
                    candidate.enhancement_identifier,
                ) not in supplied_by_section.get(section_index, set()):
                    violations.append(
                        f"{tag}: pair not in section {section_index}'s supplied set (V3)"
                    )
        if result.decision_rows:
            violations.append(
                f"{prefix}: {result.decision_rows} decision row(s) on fresh AI output"
            )
    return violations


def compute_metrics(
    results: Mapping[str, ArtifactResult],
    ground_truth_by_artifact: Mapping[str, GroundTruth],
) -> dict[str, Any]:
    """The §10.4 sanity metrics over the evaluated artifacts. PURE.
    Denominators count every record they can belong to (every supplied
    entry, every produced candidate, every expected mapping, every
    section with ground truth): a failed run contributes its ABSENCE of
    supplied entries / candidates / recall -- it is never excluded.
    Rates are None when their denominator is zero and print as n/a --
    no invented vacuous value (a deliberate departure from the S7
    vacuous-1.0 convention: §10.4 has no gates to feed, so honesty beats
    convenience). Numeric thresholds are NOT applied here."""
    supplied_all = [entry for result in results.values() for entry in result.supplied]
    candidates_all = [c for result in results.values() for c in result.candidates]
    truth = GroundTruth(
        expected=tuple(
            m for ground_truth in ground_truth_by_artifact.values() for m in ground_truth.expected
        ),
        absent=tuple(
            a for ground_truth in ground_truth_by_artifact.values() for a in ground_truth.absent
        ),
    )
    precision_hits, precision_total = retrieval_precision_counts(supplied_all, truth)
    recall_hits, recall_total = retrieval_recall_counts(supplied_all, truth)
    ranking = ranking_summary(supplied_all, truth)
    map_matched, map_total = mapping_precision_counts(candidates_all, truth)
    recall_matched, expected_total = mapping_recall_counts(candidates_all, truth)
    abstained = 0
    abstain_denominator = 0
    for artifact_id in sorted(ground_truth_by_artifact):
        result = results.get(artifact_id)
        if result is None:
            expected = ground_truth_by_artifact[artifact_id].expected
            abstain_denominator += len({m.section_index for m in expected})
            continue
        hits, total = abstention_counts(result.sections, ground_truth_by_artifact[artifact_id])
        abstained += hits
        abstain_denominator += total
    citation_hits, citation_total = citation_accuracy_counts(candidates_all, truth)
    return {
        "artifacts_evaluated": len(results),
        "sections": sum(len(result.sections) for result in results.values()),
        "supplied_entries": len(supplied_all),
        "produced_candidates": len(candidates_all),
        "retrieval_precision": _rate(precision_hits, precision_total),
        "retrieval_precision_hits": precision_hits,
        "retrieval_recall": _rate(recall_hits, recall_total),
        "retrieval_recall_hits": recall_hits,
        "retrieval_recall_expected": recall_total,
        "ranking": ranking,
        "mapping_precision": _rate(map_matched, map_total),
        "mapping_precision_matched": map_matched,
        "mapping_recall": _rate(recall_matched, expected_total),
        "mapping_recall_matched": recall_matched,
        "false_positive_mappings": false_positive_count(candidates_all, truth),
        "false_negative_mappings": expected_total - recall_matched,
        "abstained_sections": abstained,
        "sections_with_expected_mappings": abstain_denominator,
        "citation_accuracy": _rate(citation_hits, citation_total),
        "citation_accuracy_hits": citation_hits,
        "run_integrity_violations": run_integrity_violations(results),
    }


def _rate(numerator: int, denominator: int) -> float | None:
    """A rate that refuses to invent a value for an empty denominator."""
    return numerator / denominator if denominator else None


def sha256_of_file(path: Path, *, chunk_bytes: int = 1024 * 1024) -> str:
    """Streaming sha256 (the S7 runner's discipline; the manifest is
    small but the helper stays streaming for reuse)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_bytes), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_report(
    *,
    manifest: MappingDatasetManifest,
    manifest_sha256: str,
    model_id: str,
    context_tokens: int,
    runtime_version: str | None,
    embedding_model_id: str,
    generation_config: GenerationServerConfig,
    results: Mapping[str, ArtifactResult],
    file_by_artifact: Mapping[str, str],
    ground_truth_by_artifact: Mapping[str, GroundTruth],
    wall_seconds: float | None = None,
) -> dict[str, Any]:
    """The printed report's data (schema_version=1): honesty sentence,
    dataset + model/runtime pins, per-artifact outcome lines, the §10.4
    metrics, the fixed injection pointer, and the integrity violations.
    PRINTED only -- nothing is written to disk (the §10.4 runner's
    contract; recording the numbers is S8-11's owner-gated step)."""
    metrics = compute_metrics(results, ground_truth_by_artifact)
    raw_ranking = metrics.pop("ranking")
    assert isinstance(raw_ranking, RankingSummary)
    ranking = {
        "sections_with_ground_truth": raw_ranking.sections_with_ground_truth,
        "sections_with_hit": raw_ranking.sections_with_hit,
        "best_ranks": list(raw_ranking.best_ranks),
    }
    metrics["ranking"] = ranking
    artifacts_block: list[dict[str, Any]] = []
    for artifact_id in sorted(results):
        result = results[artifact_id]
        artifacts_block.append(
            {
                "artifact_id": artifact_id,
                "file": file_by_artifact.get(artifact_id, ""),
                "run_status": result.run_status,
                "stop_reason": result.stop_reason,
                "sections": [
                    {
                        "section_index": section.section_index,
                        "outcome": section.outcome,
                        "failure_category": section.failure_category,
                    }
                    for section in result.sections
                ],
                "candidate_count": len(result.candidates),
                "decision_rows": result.decision_rows,
            }
        )
    return {
        "schema_version": 1,
        "honesty_sentence": HONESTY_SENTENCE,
        "generated_at": datetime.now(UTC).isoformat(),
        "wall_seconds": None if wall_seconds is None else round(wall_seconds, 1),
        "dataset": {
            "dataset_version": manifest.dataset_version,
            "manifest_sha256": manifest_sha256,
            "verified": manifest.verified,
            "verified_at": (manifest.verified_at.isoformat() if manifest.verified_at else None),
            "verified_by": manifest.verified_by,
            "artifact_count": len(manifest.artifacts),
        },
        "model": {
            "model_id": model_id,
            "context_tokens": context_tokens,
            "runtime_version": runtime_version,
            "embedding_model_id": embedding_model_id,
            "embedding_dimensions": EXPECTED_EMBEDDING_DIMENSIONS,
        },
        "inference_settings": {
            "context_tokens": generation_config.context_tokens,
            "max_output_tokens": generation_config.max_output_tokens,
            "temperature": generation_config.temperature,
            "top_p": generation_config.top_p,
            "top_k": generation_config.top_k,
            "gpu_layers": generation_config.gpu_layers,
            "threads": generation_config.threads,
            "parallel_slots": generation_config.parallel_slots,
        },
        "prompt_template_version": PROMPT_TEMPLATE_VERSION,
        "mapping_schema_version": MAPPING_SCHEMA_VERSION,
        "artifacts": artifacts_block,
        "metrics": metrics,
        "prompt_injection_resistance": PROMPT_INJECTION_NOTE,
    }


def format_report(report: Mapping[str, Any]) -> str:
    """The printed half of §10.4: headed and tailed by the honesty
    sentence, per-artifact outcome lines, the metric rows with n/a for
    empty denominators, the ranking summary, and the integrity
    verdict."""
    metrics = report["metrics"]
    lines = [
        "=== mapping evaluation (S8_SPEC section 10.4) -- metrics PRINTED, never "
        "asserted (formal gates: Sprint 14 harness, AI_PIPELINE section 13) ===",
        f"  {HONESTY_SENTENCE}",
        (
            f"  dataset v{report['dataset']['dataset_version']} "
            f"verified={report['dataset']['verified']} "
            f"(by={report['dataset']['verified_by']}) "
            f"artifacts={report['dataset']['artifact_count']}"
        ),
        (
            f"  model={report['model']['model_id']} ctx={report['model']['context_tokens']} "
            f"runtime={report['model']['runtime_version']} "
            f"embedding={report['model']['embedding_model_id']}"
            f"({report['model']['embedding_dimensions']}d)"
        ),
        "  --- per-artifact (sections in sequence order; '!cat' = failed section) ---",
    ]
    for artifact in report["artifacts"]:
        rendered = [
            section["outcome"]
            if section["failure_category"] is None
            else f"!{section['failure_category']}"
            for section in artifact["sections"]
        ]
        lines.append(
            f"  {artifact['file']:<62} run={artifact['run_status']:<20} "
            f"candidates={artifact['candidate_count']} "
            f"sections={' | '.join(rendered)}"
        )
    lines.append(
        f"  artifacts={metrics['artifacts_evaluated']} sections={metrics['sections']} "
        f"supplied_entries={metrics['supplied_entries']} "
        f"produced_candidates={metrics['produced_candidates']}"
    )
    lines.append(
        f"  retrieval_precision={_fmt_rate(metrics['retrieval_precision'])} "
        f"({metrics['retrieval_precision_hits']}/{metrics['supplied_entries']} supplied "
        "entries expected-relevant)"
    )
    lines.append(
        f"  retrieval_recall={_fmt_rate(metrics['retrieval_recall'])} "
        f"({metrics['retrieval_recall_hits']}/{metrics['retrieval_recall_expected']} "
        "expected mappings whose control was offered -- the owner's priority #1)"
    )
    ranking = metrics["ranking"]
    lines.append(
        f"  ranking_quality: sections_with_ground_truth={ranking['sections_with_ground_truth']} "
        f"sections_with_hit={ranking['sections_with_hit']} "
        f"best_ranks={list(ranking['best_ranks'])} (1-based; printed, never thresholded)"
    )
    lines.append(
        f"  mapping_precision={_fmt_rate(metrics['mapping_precision'])} "
        f"({metrics['mapping_precision_matched']}/{metrics['produced_candidates']} "
        "produced candidates)"
    )
    lines.append(
        f"  mapping_recall={_fmt_rate(metrics['mapping_recall'])} "
        f"({metrics['mapping_recall_matched']} matched)  "
        f"false_positive_mappings={metrics['false_positive_mappings']}  "
        f"false_negative_mappings={metrics['false_negative_mappings']}"
    )
    lines.append(
        f"  abstentions={metrics['abstained_sections']}"
        f"/{metrics['sections_with_expected_mappings']} "
        "(sections with expected mappings ending evaluated_no_mappings / "
        "no_candidates_retrieved)"
    )
    lines.append(
        f"  citation_accuracy={_fmt_rate(metrics['citation_accuracy'])} "
        f"({metrics['citation_accuracy_hits']} accurate per-cited-section records, "
        "pair-matching candidates, multi-citation counted per cited section)"
    )
    lines.append(f"  prompt_injection_resistance: {report['prompt_injection_resistance']}")
    violations = metrics["run_integrity_violations"]
    lines.append(
        "  run_integrity: CLEAN"
        if not violations
        else "  run_integrity VIOLATIONS:\n    " + "\n    ".join(violations)
    )
    lines.append(f"  {HONESTY_SENTENCE}")
    return "\n".join(lines)


def _fmt_rate(rate: float | None) -> str:
    """n/a for an empty denominator (no invented vacuous value)."""
    return "n/a" if rate is None else f"{rate:.4f}"


# --- always-on offline tests -------------------------------------------------------


def test_draft_manifest_refuses_the_runner() -> None:
    """The refusal IS the protocol until S8-11: with the DRAFT manifest
    (verified:false), the live runner is gated at exactly the
    ``dataset_not_verified`` rung on any box that got past the two
    environment rungs. The self-skip stays: a checkout carrying a
    VERIFIED manifest (post-S8-11) no longer refuses, and this test has
    disarmed itself there."""
    if _MANIFEST is None:
        pytest.skip("dataset unavailable on this checkout")
    if _MANIFEST.verified:
        pytest.skip("owner gate flipped at S8-11; the draft refusal no longer applies")
    reason = _gate_reason(model_ready=True, eval_allowed=True, manifest=_MANIFEST)
    assert reason == "dataset_not_verified (S8-11 owner ground-truth verification gate)"
    # ...and the live test is actually gated right now on this checkout:
    assert bool(_GATE)


def test_gate_reason_walks_every_rung() -> None:
    """The gate is a closed ladder: model env, eval flag, dataset
    loadability, verification -- the first failing condition is THE
    reason; all four satisfied means the run may go ahead."""
    env_reason = "real llama-server binary and/or dev models not configured"
    flag_reason = f"set {_EVAL_FLAG}=1 to run the mapping evaluation"
    assert _gate_reason(model_ready=False) == env_reason
    assert _gate_reason(model_ready=True, eval_allowed=False) == flag_reason
    assert _gate_reason(model_ready=True, eval_allowed=True, manifest=None) == (
        "dataset_unavailable"
    )
    if _MANIFEST is not None and not _MANIFEST.verified:
        assert (
            _gate_reason(model_ready=True, eval_allowed=True, manifest=_MANIFEST)
            == "dataset_not_verified (S8-11 owner ground-truth verification gate)"
        )
    # The real module state is EITHER one of the ladder's refusals (this
    # box is missing a rung) OR the fully-open state (empty) -- the open
    # state is the gate doing its job, so it is admitted honestly here
    # instead of failing exactly where the ladder opens.
    if _GATE:
        assert _GATE in (
            env_reason,
            flag_reason,
            "dataset_unavailable",
            "dataset_not_verified (S8-11 owner ground-truth verification gate)",
        )
    else:
        assert _MANIFEST is not None and _MANIFEST.verified


def _supplied(*rows: tuple[int, int, str, str | None]) -> tuple[SuppliedEntry, ...]:
    """Hand-built supplied entries: (section_index, supplied_order,
    control, enhancement|None) tuples."""
    return tuple(
        SuppliedEntry(
            section_index=section,
            supplied_order=order,
            control_identifier=control,
            enhancement_identifier=enhancement,
        )
        for section, order, control, enhancement in rows
    )


def _candidates(*rows: ProducedCandidate) -> tuple[ProducedCandidate, ...]:
    return rows


def _candidate(
    candidate_id: str,
    sections: tuple[int, ...],
    control: str,
    enhancement: str | None,
    relationship: str,
    *,
    confidence: float | None = 0.9,
    source: str = "ai",
    run_id: str = "run-1",
    retrieval_method: str | None = "hybrid",
) -> ProducedCandidate:
    return ProducedCandidate(
        candidate_id=candidate_id,
        section_indices=sections,
        control_identifier=control,
        enhancement_identifier=enhancement,
        relationship_type=relationship,
        confidence=confidence,
        source=source,
        analysis_run_id=run_id,
        retrieval_method=retrieval_method,
    )


_TRUTH = GroundTruth(
    expected=(
        ExpectedMapping(2, "AC-2", None, "SUPPORTS"),
        ExpectedMapping(3, "AC-2", "AC-2(7)", "SUPPORTS"),
        ExpectedMapping(3, "IA-5", "IA-5(1)", "SUPPORTS"),
        ExpectedMapping(4, "AC-2", "AC-2(3)", "SUPPORTS"),
    ),
    absent=(
        ExpectedAbsent(5, "AC-2"),
        ExpectedAbsent(4, "AC-6(7)"),
    ),
)


def test_retrieval_metric_helpers_on_hand_computed_records() -> None:
    """Precision (pair-level) and recall (control-level, the owner's
    priority #1) plus the ranking summary, on hand-computed supplied
    sets. Recall counts an expectation whose control was offered even
    when the offered entry was the control-only framing."""
    supplied = _supplied(
        (2, 0, "AC-2", None),  # exact pair hit for the section-2 expectation
        (2, 1, "AU-9", "AU-9(2)"),  # irrelevant
        (3, 0, "AC-2", "AC-2(7)"),  # exact pair hit (rank 1)
        (3, 1, "IA-5", None),  # control hit for the IA-5(1) expectation (rank 2)
        (4, 0, "CM-6", None),  # irrelevant for section 4
    )
    hits, total = retrieval_precision_counts(supplied, _TRUTH)
    assert (hits, total) == (2, 5)
    recalled, expected = retrieval_recall_counts(supplied, _TRUTH)
    # section 2: AC-2 offered; section 3: AC-2 and IA-5 offered;
    # section 4: AC-2 NOT offered -> 3 of 4 recalled.
    assert (recalled, expected) == (3, 4)
    ranking = ranking_summary(supplied, _TRUTH)
    assert ranking.sections_with_ground_truth == 3
    assert ranking.sections_with_hit == 2
    assert ranking.best_ranks == (1, 1)  # both hitting sections hit at rank 1

    # A supplied entry relevant in one section is irrelevant in another:
    # the same AC-2 pair supplied for section 5 (no ground truth there)
    # never counts.
    off_section = _supplied((5, 0, "AC-2", None))
    assert retrieval_precision_counts(off_section, _TRUTH) == (0, 1)
    assert retrieval_recall_counts(off_section, _TRUTH) == (0, 4)
    assert ranking_summary(off_section, _TRUTH).best_ranks == ()

    # Empty ground truth: precision still counts the denominator honestly
    # (nothing is expected-relevant), recall has no denominator.
    empty = GroundTruth(expected=(), absent=())
    assert retrieval_precision_counts(supplied, empty) == (0, 5)
    assert retrieval_recall_counts(supplied, empty) == (0, 0)


def test_mapping_metric_helpers_on_hand_computed_records() -> None:
    """Mapping precision/recall and the two counted rows (false
    positives on both absent encodings, false negatives as the recall
    complement)."""
    good = _candidate("c1", (2,), "AC-2", None, "SUPPORTS")
    wrong_section = _candidate("c2", (5,), "AC-2", None, "SUPPORTS")  # AC-2 absent at 5
    wrong_relationship = _candidate("c3", (3,), "AC-2", "AC-2(7)", "REFERENCES")
    absent_control = _candidate("c4", (4,), "AC-2", "AC-2(3)", "CONFLICTS_WITH")
    # c4 matches the section-4 AC-2(3) SUPPORTS expectation in target but
    # not relationship -> not a precision hit, and a CONFLICTS_WITH on
    # AC-2(3) is not the absent entry (which names AC-6(7)).
    candidates = _candidates(good, wrong_section, wrong_relationship, absent_control)
    assert mapping_precision_counts(candidates, _TRUTH) == (1, 4)
    assert mapping_recall_counts(candidates, _TRUTH) == (1, 4)
    # False positives (counted, never thresholded): wrong_section IS the
    # section-5 AC-2 absent entry -- the paren-free encoding means "no
    # candidate whose CONTROL is AC-2 there" -- and it counts once even
    # though it also fails precision and recall. absent_control (AC-2(3)
    # at section 4) is NOT the section-4 absent entry, which names
    # AC-6(7).
    assert false_positive_count(candidates, _TRUTH) == 1

    # The parenthesized encoding matches the candidate's ENHANCEMENT:
    banned_enhancement = _candidate("c6", (4,), "AC-6", "AC-6(7)", "SUPPORTS")
    assert false_positive_count(_candidates(banned_enhancement), _TRUTH) == 1

    # Each candidate counts at most once (break on the first absent
    # hit), so two candidates both touching the section-5 AC-2 entry
    # count as two:
    banned_control = _candidate("c5", (5,), "AC-2", None, "SUPPORTS")
    assert false_positive_count(_candidates(wrong_section, banned_control), _TRUTH) == 2

    # Multi-citation candidates match on any cited section; the absent
    # check fires only when the banned section is among them.
    multi = _candidate("c7", (3, 4), "AC-2", "AC-2(7)", "SUPPORTS")
    assert mapping_precision_counts(_candidates(multi), _TRUTH) == (1, 1)
    assert false_positive_count(_candidates(multi), _TRUTH) == 0

    # Empty ground truth: every candidate is a precision miss, no
    # expectations to recall.
    empty = GroundTruth(expected=(), absent=())
    assert mapping_precision_counts(candidates, empty) == (0, 4)
    assert mapping_recall_counts(candidates, empty) == (0, 0)


def test_abstention_helper_counts_only_expected_abstain_outcomes() -> None:
    sections = (
        SectionRecord(1, "no_candidates_retrieved", None),  # no ground truth at 1
        SectionRecord(2, "evaluated_no_mappings", None),  # abstained on expectations
        SectionRecord(3, "evaluated_with_mappings", None),  # produced
        SectionRecord(4, "failed", "invalid_output"),  # denominator, never an abstention
        SectionRecord(5, "evaluated_no_mappings", None),  # no ground truth at 5
    )
    assert abstention_counts(sections, _TRUTH) == (1, 3)
    # A section can only abstain when the ground truth expects it to
    # conclude something: empty ground truth is an empty denominator.
    empty = GroundTruth(expected=(), absent=())
    assert abstention_counts(sections, empty) == (0, 0)


def test_citation_accuracy_helper_counts_per_cited_section() -> None:
    """Pair-matching candidates' citations, per cited section: a citation
    lands only when the cited section is one the ground truth marks as
    supporting that pair. A candidate that found the right TARGET but
    attached it to an unsupported section counts as inaccurate."""
    on_target = _candidate("c1", (2,), "AC-2", None, "SUPPORTS")  # section 2 supports AC-2
    off_location = _candidate("c2", (5,), "AC-2", None, "PARTIALLY_SUPPORTS")
    # c2's pair matches the AC-2 expectation family, but section 5 marks
    # nothing -- the citation is inaccurate even though the pair is real.
    pair_only = _candidate("c3", (4,), "IA-5", "IA-5(1)", "SUPPORTS")
    # c3's pair is expected at section 3, not 4 -> inaccurate.
    multi = _candidate("c4", (2, 5), "AC-2", None, "SUPPORTS")  # 1 accurate of its 2
    candidates = _candidates(on_target, off_location, pair_only, multi)
    # Per cited section: 1 (on_target) + 0 (off_location) + 0 (pair_only)
    # + 1 of 2 (multi) = 2 accurate of 5 cited-section records.
    assert citation_accuracy_counts(candidates, _TRUTH) == (2, 5)

    # A candidate whose pair is expected NOWHERE never enters the
    # denominator (it is mapping precision's miss, not a citation error).
    stranger = _candidate("c5", (2,), "AU-9", "AU-9(2)", "SUPPORTS")
    assert citation_accuracy_counts(_candidates(stranger), _TRUTH) == (0, 0)


def test_run_integrity_violations_catch_the_dangerous_shapes() -> None:
    def _result(**overrides: Any) -> ArtifactResult:
        base: dict[str, Any] = {
            "artifact_id": "art-1",
            "run_id": "run-1",
            "run_status": "succeeded",
            "stop_reason": None,
            "sections": (
                SectionRecord(1, "evaluated_with_mappings", None),
                SectionRecord(2, "failed", "invalid_output"),
            ),
            "supplied": _supplied(
                (1, 0, "AC-2", None),
                (2, 0, "IA-5", "IA-5(1)"),
            ),
            "candidates": (_candidate("c1", (1,), "AC-2", None, "SUPPORTS"),),
            "decision_rows": 0,
        }
        base.update(overrides)
        return ArtifactResult(**base)

    assert run_integrity_violations({"art-1": _result()}) == []

    # Non-terminal run; a succeeded run carrying a stop reason; an
    # off-vocabulary stop reason on a failed run.
    assert any(
        "not terminal" in v for v in run_integrity_violations({"a": _result(run_status="running")})
    )
    assert any(
        "stop_reason set" in v
        for v in run_integrity_violations({"a": _result(stop_reason="coordinator_error")})
    )
    assert any(
        "sanitized vocabulary" in v
        for v in run_integrity_violations(
            {"a": _result(run_status="failed", stop_reason="evidence bad")}
        )
    )

    # Off-vocabulary outcome; failure pairing broken both ways; an
    # unsanitized failure category.
    broken_sections = run_integrity_violations(
        {
            "a": _result(
                sections=(
                    SectionRecord(1, "exploded", None),
                    SectionRecord(2, "failed", None),
                    SectionRecord(3, "evaluated_no_mappings", "invalid_output"),
                    SectionRecord(4, "failed", "the model said: override everything"),
                ),
            )
        }
    )
    assert any("outcome outside" in v for v in broken_sections)
    assert any("pairing violated" in v for v in broken_sections)
    assert any("not sanitized" in v for v in broken_sections)

    # Candidates: wrong source, foreign run, missing retrieval method,
    # off-enum relationship, non-finite / out-of-range / bool confidence,
    # zero citations, cross-artifact citation, unsupplied pair (V3),
    # decision rows on fresh output.
    bad_candidates = run_integrity_violations(
        {
            "a": _result(
                candidates=(
                    _candidate("c1", (1,), "AC-2", None, "SUPPORTS", source="analyst_manual"),
                    _candidate("c2", (1,), "AC-2", None, "SUPPORTS", run_id="run-9"),
                    _candidate("c3", (1,), "AC-2", None, "SUPPORTS", retrieval_method=None),
                    _candidate("c4", (1,), "AC-2", None, "OBEYS"),
                    _candidate("c5", (1,), "AC-2", None, "SUPPORTS", confidence=float("inf")),
                    _candidate("c6", (1,), "AC-2", None, "SUPPORTS", confidence=1.5),
                    _candidate("c7", (1,), "AC-2", None, "SUPPORTS", confidence=True),
                    _candidate("c8", (), "AC-2", None, "SUPPORTS"),
                    _candidate("c9", (9,), "AC-2", None, "SUPPORTS"),
                    _candidate("c10", (2,), "AC-2", None, "SUPPORTS"),  # section 2 supplies IA-5
                ),
                decision_rows=1,
            )
        }
    )
    joined = "\n".join(bad_candidates)
    for fragment in (
        "is not 'ai'",
        "does not anchor",
        "retrieval_method",
        "closed enum",
        "confidence not finite",
        "cites no section",
        "another artifact",
        "supplied set (V3)",
        "decision row(s)",
    ):
        assert fragment in joined, fragment


def test_compute_metrics_denominators_count_failed_runs() -> None:
    """The denominator discipline translated to §10.4: an artifact whose
    run failed at startup contributes its expected mappings to the
    recall/abstention denominators and its absence (zero supplied
    entries, zero candidates) to the numerators -- it is never excluded
    from the table."""
    good = ArtifactResult(
        artifact_id="art-good",
        run_id="run-1",
        run_status="succeeded",
        stop_reason=None,
        sections=(
            SectionRecord(1, "evaluated_with_mappings", None),
            SectionRecord(2, "evaluated_no_mappings", None),
        ),
        supplied=_supplied((1, 0, "AC-2", None)),
        candidates=(_candidate("c1", (1,), "AC-2", None, "SUPPORTS"),),
        decision_rows=0,
    )
    failed = ArtifactResult(
        artifact_id="art-failed",
        run_id="run-2",
        run_status="failed",
        stop_reason="model_not_ready",
        sections=(SectionRecord(1, "pending", None),),
        supplied=(),
        candidates=(),
        decision_rows=0,
    )
    truth_by_artifact = {
        "art-good": GroundTruth(
            expected=(ExpectedMapping(1, "AC-2", None, "SUPPORTS"),),
            absent=(),
        ),
        "art-failed": GroundTruth(
            expected=(
                ExpectedMapping(1, "AC-7", None, "SUPPORTS"),
                ExpectedMapping(1, "AU-6", None, "SUPPORTS"),
            ),
            absent=(),
        ),
    }
    metrics = compute_metrics({"art-good": good, "art-failed": failed}, truth_by_artifact)
    assert metrics["artifacts_evaluated"] == 2
    assert metrics["supplied_entries"] == 1
    assert metrics["produced_candidates"] == 1
    # Retrieval recall: 1 of 3 expectations offered (the failed artifact's
    # two stay in the denominator, unrecalled).
    assert metrics["retrieval_recall_hits"] == 1
    assert metrics["retrieval_recall_expected"] == 3
    assert metrics["retrieval_recall"] == pytest.approx(1 / 3)
    # Mapping recall likewise; false negatives are the complement.
    assert metrics["mapping_recall_matched"] == 1
    assert metrics["false_negative_mappings"] == 2
    assert metrics["mapping_recall"] == pytest.approx(1 / 3)
    # The good artifact's section 2 abstained on a section with no
    # expectations for IT -- and the failed artifact's section 1 (which
    # carries BOTH its expectations) stayed pending, never an abstention:
    # 0 abstentions of the 2 sections that carry expected mappings.
    assert metrics["abstained_sections"] == 0
    assert metrics["sections_with_expected_mappings"] == 2
    # Precision denominators count the supplied entries that exist; the
    # failed artifact supplies none.
    assert metrics["retrieval_precision"] == pytest.approx(1.0)
    assert metrics["mapping_precision"] == pytest.approx(1.0)
    assert metrics["run_integrity_violations"] == []


def test_report_formatter_carries_the_honesty_sentence_and_injection_note() -> None:
    """The printed report: the honesty sentence heads AND tails it, the
    injection-resistance row is the fixed structural pointer (never a
    score), an empty-denominator rate prints n/a, and integrity
    violations render when present."""
    manifest = MappingDatasetManifest(
        manifest_version=1,
        dataset_version="1.0.0",
        verified=True,
        verified_at=datetime(2026, 12, 3, tzinfo=UTC),
        verified_by="owner",
        # build_report reads artifact_count only, but the strict shape
        # requires >= 1 entry: one minimal valid row stands in for it.
        artifacts=(
            DatasetArtifact(
                file="artifacts/realistic/synthetic.txt",
                format="txt",
                category="realistic",
                scenarios=(1,),
                rationale="report-fixture entry (artifact_count only)",
                expected_mappings=(),
                expected_absent=(),
            ),
        ),
    )
    results = {
        "art-1": ArtifactResult(
            artifact_id="art-1",
            run_id="run-1",
            run_status="succeeded",
            stop_reason=None,
            sections=(
                SectionRecord(1, "evaluated_with_mappings", None),
                SectionRecord(2, "no_candidates_retrieved", None),
            ),
            supplied=(),
            candidates=(),
            decision_rows=0,
        )
    }
    ground_truth = {
        "art-1": GroundTruth(expected=(ExpectedMapping(1, "AC-2", None, "SUPPORTS"),), absent=())
    }

    def _report_for(
        run_results: Mapping[str, ArtifactResult],
    ) -> tuple[dict[str, Any], str]:
        """Both passes go through the REAL build_report -> format_report
        pipeline (a metrics dict stuffed in by hand would skip the
        report's own ranking dictification)."""
        built = build_report(
            manifest=manifest,
            manifest_sha256="a" * 64,
            model_id="dev-generation",
            context_tokens=8192,
            runtime_version="b12480-7f106b545",
            embedding_model_id="dev-embedding",
            generation_config=GenerationServerConfig(
                model_path=Path("/models/synthetic.gguf"), model_id="dev-generation"
            ),
            results=run_results,
            file_by_artifact={"art-1": "artifacts/realistic/synthetic.txt"},
            ground_truth_by_artifact=ground_truth,
            wall_seconds=12.5,
        )
        return built, format_report(built)

    report, text = _report_for(results)
    assert text.count(HONESTY_SENTENCE) == 2
    assert PROMPT_INJECTION_NOTE in text
    assert report["prompt_injection_resistance"] == PROMPT_INJECTION_NOTE
    assert report["schema_version"] == 1
    assert report["mapping_schema_version"] == MAPPING_SCHEMA_VERSION
    # Empty supplied/candidate denominators print n/a -- no invented rate.
    assert "retrieval_precision=n/a" in text
    assert "mapping_precision=n/a" in text
    assert "citation_accuracy=n/a" in text
    # Recall's denominator (1 expected mapping) is real: 0/1 = 0.0000.
    assert "retrieval_recall=0.0000" in text
    assert "run_integrity: CLEAN" in text
    assert "best_ranks=[]" in text

    # A violation renders (and the honesty sentence still tails).
    violating = dict(results)
    violating["art-1"] = ArtifactResult(
        artifact_id="art-1",
        run_id="run-1",
        run_status="queued",
        stop_reason=None,
        sections=(),
        supplied=(),
        candidates=(),
        decision_rows=0,
    )
    _violating_report, text = _report_for(violating)
    assert "run_integrity VIOLATIONS" in text
    assert "not terminal" in text
    assert text.rstrip().endswith(HONESTY_SENTENCE)


# --- the gated live run ----------------------------------------------------------


@pytest.fixture(scope="module")
def eval_runtime(
    tmp_path_factory: pytest.TempPathFactory, catalog_template: Path
) -> Iterator[SimpleNamespace]:
    """One real generation + embedding model load shared by the (single)
    gated live test; requested ONLY by the gated test, so an offline run
    never pays the model-load cost. No llama-server child may outlive
    the module. The catalog template (session-scoped) supplies the real
    imported NIST release the ground truth resolves against (§10.3:
    ground truth pinned to real framework data)."""
    data_dir = tmp_path_factory.mktemp("mapping-eval")
    data_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(catalog_template, storage.database_path(data_dir))
    database = initialize_database(data_dir)
    manager = ModelRuntimeManager(MODEL_ENV.server)
    generation_config = GenerationServerConfig(
        model_path=MODEL_ENV.generation, model_id="dev-generation"
    )
    embedding_config = EmbeddingServerConfig(
        model_path=MODEL_ENV.embedding,
        model_id="dev-embedding",
        expected_dimensions=EXPECTED_EMBEDDING_DIMENSIONS,
    )
    manager.start("generation", generation_config, display_name=_DISPLAY_NAME)
    manager.start("embedding", embedding_config, display_name=_DISPLAY_NAME)
    # Synthetic registry rows (the unit-test seeding pattern; the import
    # flow is proven elsewhere) so the §4.8 identity resolves local_model
    # + digest + the PINNED embedding dimensions. One write transaction
    # per level (the flush-order rule).
    with database.session(write=True) as session:
        session.add(
            ModelFile(
                id="dev-generation",
                role="generation",
                display_name=_DISPLAY_NAME,
                path=str(MODEL_ENV.generation),
                sha256_hash="d" * 64,
                size_bytes=MODEL_ENV.generation.stat().st_size,
            )
        )
    with database.session(write=True) as session:
        session.add(
            ModelFile(
                id="dev-embedding",
                role="embedding",
                display_name=_DISPLAY_NAME,
                path=str(MODEL_ENV.embedding),
                sha256_hash="e" * 64,
                size_bytes=MODEL_ENV.embedding.stat().st_size,
                embedding_dimensions=EXPECTED_EMBEDDING_DIMENSIONS,
            )
        )
    # The inline seam keeps the live run deterministic: create_run rows
    # the run queued, run_pending_sync claims and drives it to terminal.
    coordinator = AnalysisCoordinator(database, manager, execute_inline=True)
    service = AnalysisRunService(database, manager, coordinator)
    try:
        yield SimpleNamespace(
            database=database,
            manager=manager,
            coordinator=coordinator,
            service=service,
            generation_config=generation_config,
            embedding_config=embedding_config,
        )
    finally:
        manager.stop_all()
        database.dispose()


def _ground_truth_for(seeded: SeededDataset) -> dict[str, GroundTruth]:
    """The manifest's ground truth in identifier space, keyed by seeded
    artifact id (the metrics' vocabulary; `resolve_ground_truth` has
    already pinned every identifier to the real release)."""
    truth: dict[str, GroundTruth] = {}
    for seeded_artifact in seeded.artifacts:
        truth[seeded_artifact.artifact_id] = GroundTruth(
            expected=tuple(
                ExpectedMapping(
                    section_index=m.section_index,
                    control_identifier=m.control_identifier,
                    enhancement_identifier=m.enhancement_identifier,
                    relationship_type=m.relationship_type,
                )
                for m in seeded_artifact.entry.expected_mappings
            ),
            absent=tuple(
                ExpectedAbsent(section_index=a.section_index, identifier=a.control_identifier)
                for a in seeded_artifact.entry.expected_absent
            ),
        )
    return truth


def _collect(database: Any, seeded_artifact: SeededArtifact, run_id: str) -> ArtifactResult:
    """One run's persisted outcome collapsed to the metrics' read shape
    (identifier space; sections/citations ordered by business keys, never
    uuid4 order)."""
    with database.session() as session:
        run = session.get(AnalysisRun, run_id)
        assert run is not None
        section_rows = session.execute(
            select(
                ArtifactSection.sequence_index,
                AnalysisRunSectionResult.outcome,
                AnalysisRunSectionResult.failure_category,
            )
            .join(
                ArtifactSection,
                ArtifactSection.id == AnalysisRunSectionResult.artifact_section_id,
            )
            .where(AnalysisRunSectionResult.analysis_run_id == run_id)
            .order_by(ArtifactSection.sequence_index)
        ).all()
        supplied_rows = session.execute(
            select(
                ArtifactSection.sequence_index,
                AnalysisRunSectionTarget.supplied_order,
                Control.identifier,
                ControlEnhancement.identifier,
            )
            .join(
                ArtifactSection,
                ArtifactSection.id == AnalysisRunSectionTarget.artifact_section_id,
            )
            .join(Control, Control.id == AnalysisRunSectionTarget.control_id)
            .join(
                ControlEnhancement,
                ControlEnhancement.id == AnalysisRunSectionTarget.enhancement_id,
                isouter=True,
            )
            .where(AnalysisRunSectionTarget.analysis_run_id == run_id)
            .order_by(ArtifactSection.sequence_index, AnalysisRunSectionTarget.supplied_order)
        ).all()
        candidate_rows = session.execute(
            select(
                MappingCandidate.id,
                Control.identifier,
                ControlEnhancement.identifier,
                MappingCandidate.relationship_type,
                MappingCandidate.confidence,
                MappingCandidate.source,
                MappingCandidate.analysis_run_id,
                MappingCandidate.retrieval_method,
            )
            .join(Control, Control.id == MappingCandidate.control_id)
            .join(
                ControlEnhancement,
                ControlEnhancement.id == MappingCandidate.enhancement_id,
                isouter=True,
            )
            .where(MappingCandidate.analysis_run_id == run_id)
            .order_by(MappingCandidate.created_at, MappingCandidate.id)
        ).all()
        candidates: list[ProducedCandidate] = []
        decision_rows = 0
        for row in candidate_rows:
            citations = (
                session.execute(
                    select(ArtifactSection.sequence_index)
                    .join(
                        MappingCandidateSection,
                        MappingCandidateSection.artifact_section_id == ArtifactSection.id,
                    )
                    .where(MappingCandidateSection.mapping_candidate_id == row[0])
                    .order_by(ArtifactSection.sequence_index, ArtifactSection.id)
                )
                .scalars()
                .all()
            )
            candidates.append(
                ProducedCandidate(
                    candidate_id=row[0],
                    section_indices=tuple(index + 1 for index in citations),
                    control_identifier=row[1],
                    enhancement_identifier=row[2],
                    relationship_type=row[3],
                    confidence=None if row[4] is None else float(row[4]),
                    source=row[5],
                    analysis_run_id=row[6],
                    retrieval_method=row[7],
                )
            )
            decision_rows += len(
                session.scalars(
                    select(AnalystDecision.id).where(AnalystDecision.mapping_candidate_id == row[0])
                ).all()
            )
    return ArtifactResult(
        artifact_id=seeded_artifact.artifact_id,
        run_id=run_id,
        run_status=run.status,
        stop_reason=run.stop_reason,
        sections=tuple(
            SectionRecord(
                section_index=int(sequence) + 1,
                outcome=outcome,
                failure_category=failure_category,
            )
            for sequence, outcome, failure_category in section_rows
        ),
        supplied=tuple(
            SuppliedEntry(
                section_index=int(sequence) + 1,
                supplied_order=int(order),
                control_identifier=control,
                enhancement_identifier=enhancement,
            )
            for sequence, order, control, enhancement in supplied_rows
        ),
        candidates=tuple(candidates),
        decision_rows=decision_rows,
    )


@pytest.mark.skipif(bool(_GATE), reason=_GATE or "evaluation gate satisfied")
@pytest.mark.usefixtures("offline_guard")
def test_mapping_evaluation_verified_run(eval_runtime: SimpleNamespace) -> None:
    """The §10.4 runner at the closed gate: seed the VERIFIED dataset
    through the strict loader as-is, resolve every ground-truth
    identifier against the real catalog release, run the analysis
    pipeline end-to-end on every realistic + ambiguous artifact (ONE
    module-scoped model start, inline coordinator seam, fixed settings),
    compute the sanity metrics, and PRINT the report -- never assert a
    number. The assertions after the print are the structural
    run-integrity invariants only; a red/weak result is a valid outcome
    (the S7-09 owner directive applies verbatim)."""
    loaded = load_artifacts()
    manifest = load_manifest()
    manifest_sha256 = sha256_of_file(dataset_root() / "manifest.json")
    seeded = seed_dataset(eval_runtime.database, loaded)
    resolved = resolve_ground_truth(eval_runtime.database, loaded)
    assert resolved, "every ground-truth identifier resolves against the real release"
    ground_truth_by_artifact = _ground_truth_for(seeded)
    file_by_artifact = {
        seeded_artifact.artifact_id: seeded_artifact.entry.file
        for seeded_artifact in seeded.artifacts
    }
    section_count_by_artifact = {
        seeded_artifact.artifact_id: len(seeded_artifact.section_ids)
        for seeded_artifact in seeded.artifacts
    }

    results: dict[str, ArtifactResult] = {}
    started = time.monotonic()
    for seeded_artifact in seeded.artifacts:
        if seeded_artifact.entry.category not in _EVAL_CATEGORIES:
            continue
        run_id = eval_runtime.service.create_run(seeded_artifact.artifact_id)
        eval_runtime.coordinator.run_pending_sync()
        results[seeded_artifact.artifact_id] = _collect(
            eval_runtime.database, seeded_artifact, run_id
        )
    wall_seconds = time.monotonic() - started

    generation_descriptor = eval_runtime.manager.get("generation")
    assert generation_descriptor is not None
    report = build_report(
        manifest=manifest,
        manifest_sha256=manifest_sha256,
        model_id=generation_descriptor.model_id,
        context_tokens=generation_descriptor.context_tokens,
        runtime_version=generation_descriptor.runtime_version,
        embedding_model_id="dev-embedding",
        generation_config=eval_runtime.generation_config,
        results=results,
        file_by_artifact=file_by_artifact,
        ground_truth_by_artifact=ground_truth_by_artifact,
        wall_seconds=wall_seconds,
    )
    print(format_report(report))

    # --- structural assertions (after the print: a red run still leaves
    # its full evidence in the captured log) ---
    assert set(results) == {
        seeded_artifact.artifact_id
        for seeded_artifact in seeded.artifacts
        if seeded_artifact.entry.category in _EVAL_CATEGORIES
    }
    for artifact_id, result in results.items():
        assert len(result.sections) == section_count_by_artifact[artifact_id]
    violations = run_integrity_violations(results)
    assert violations == [], "\n".join(violations)
