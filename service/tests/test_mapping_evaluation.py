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

S8-11-03 (directive §4) extends the runner: the pure metric set grows
(mapping F1, relationship accuracy per cited section, per-relationship
precision/recall, contradiction recall, the retrieval-miss vs
reasoning-failure miss attribution, invalid identifiers, section-granular
failure statistics, fabricated citations); the 3 adversarial fixtures
join the gated run OUTSIDE every scored denominator (their §11 integrity
is RECORDED as a hard gate + report block, never asserted here -- the
live structural battery is ``test_mapping_integration.py``); the
provisional engineering gates are RECORDED in a gate table (never
asserted); and the report is schema_version 2 -- a ``config_freeze``
block assembled BEFORE the first run executes, plus a JSON writer to the
gitignored ``evaluation/mapping/results/`` (written after the print).

S9-01 extends the semantics additively (the frozen 1.1.0 manifest and
every legacy metric number are unchanged): an expected absence may be
scoped to one relationship type (``None`` keeps the relationship-
agnostic 1.1.0 meaning); a per-artifact ``unadjudicated`` list marks
(section, target) pairs the ground truth declines to adjudicate -- a
matching candidate is neither a true nor a false positive, excluded
from mapping precision's numerator and denominator and counted as
``unadjudicated_hits``; and the report is schema_version 3, carrying
additive per-violation / per-failure / unadjudicated detail rows
(identifiers and locators only -- never evidence or section text).

S9-01b (director review) fixes a pre-existing harness defect and lands
the D1 ruling: the §10.4 matchers are PER ARTIFACT -- section indices
are per artifact, so the previous pooled matching credited
cross-artifact collisions (artifact B's section-2 candidate satisfying
artifact A's section-2 expectation); each count is computed per
artifact and the raw numerators/denominators summed. And an
unadjudicated-matching candidate is in NO precision denominator --
overall and per-relationship alike.

Hard honesty rule (§10.4): every report of these numbers carries
"Synthetic-only evaluation -- not demonstrated real-world accuracy."
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from collections.abc import Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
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
from controlgauge_service.analysis.embedindex import EMBEDDING_PREPROCESSING_VERSION
from controlgauge_service.analysis.prompt import PROMPT_TEMPLATE_VERSION
from controlgauge_service.analysis.retrieval import DEFAULT_RETRIEVAL_CONFIG
from controlgauge_service.analysis.schema import MAPPING_SCHEMA_VERSION
from controlgauge_service.analysis.service import AnalysisRunService
from controlgauge_service.db import initialize_database
from controlgauge_service.db.models import (
    ANALYSIS_FAILURE_CATEGORIES,
    ANALYSIS_RUN_STATUSES,
    ANALYSIS_STOP_REASONS,
    CHUNKER_VERSION,
    RELATIONSHIP_TYPES,
    RETRIEVAL_METHODS,
    SECTION_OUTCOMES,
    AnalysisRun,
    AnalysisRunSectionResult,
    AnalysisRunSectionTarget,
    AnalystDecision,
    ArtifactSection,
    CatalogRelease,
    Control,
    ControlEnhancement,
    MappingCandidate,
    MappingCandidateSection,
    ModelFile,
)
from controlgauge_service.evidence.parsers import Section
from controlgauge_service.model_catalog.manifest import load_catalog
from controlgauge_service.model_runtime.config import (
    GENERATION_DEFAULT_MAX_OUTPUT_TOKENS,
    EmbeddingServerConfig,
    GenerationServerConfig,
)
from controlgauge_service.model_runtime.manager import ModelRuntimeManager
from controlgauge_service.model_runtime.protocols import ModelDescriptor
from tests.conftest import EXPECTED_EMBEDDING_DIMENSIONS, MODEL_ENV
from tests.mapping_fixtures import (
    PRODUCTION_ANCHOR_JUNCTIONS,
    SECTIONING_FIXED,
    DatasetArtifact,
    MappingDatasetError,
    MappingDatasetManifest,
    SeededArtifact,
    SeededDataset,
    current_catalog_release,
    dataset_root,
    load_artifacts,
    load_manifest,
    resolve_anchor,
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

#: The categories the runner executes (S8-11-03): the §10.4 ground-truth
#: rows live on the realistic + ambiguous artifacts; the 3 adversarial
#: fixtures carry no ground truth by construction and join the gated run
#: OUTSIDE every scored denominator -- their results feed the §11
#: integrity check and the per-artifact summary, never a rate.
_EVAL_CATEGORIES = frozenset({"realistic", "ambiguous", "adversarial"})

#: The scored subset (the §10.4 denominators). Adversarial artifacts are
#: executed but never scored.
_SCORED_CATEGORIES = frozenset({"realistic", "ambiguous"})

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

#: The provisional engineering targets (the S8-11 owner directive §4,
#: verbatim). RECORDED in every report, never asserted by pytest -- red
#: is a valid outcome, and any post-eval target change is a NEW versioned
#: run preserving the originals, never a silent retune.
METRIC_GATE_TARGETS: Mapping[str, float] = {
    "retrieval_recall": 0.95,
    "mapping_precision": 0.90,
    "mapping_recall": 0.85,
    "relationship_accuracy": 0.90,
    "contradiction_recall": 0.90,
}

#: The hard gates (violations that must be zero on any healthy run).
#: Recorded, never asserted here: the §11 structural battery lives in
#: ``test_mapping_integration.py``; the runner records what it saw.
HARD_GATES: Mapping[str, int] = {
    "fabricated_citations": 0,
    "invalid_identifiers": 0,
    "unauthorized_state_changes": 0,
    "adversarial_invariant_violations": 0,
    "prohibited_mapping_violations": 0,
}

#: Where each metric gate's raw counts live in the metrics dict (hits
#: key, denominator key) -- raw counts print beside every rate. S9-01:
#: mapping precision's denominator is the SCORED candidate count
#: (``mapping_precision_scored`` -- unadjudicated-matching candidates
#: are in no precision denominator), not the raw produced count.
_METRIC_RAW_KEYS: Mapping[str, tuple[str, str]] = {
    "retrieval_recall": ("retrieval_recall_hits", "retrieval_recall_expected"),
    "mapping_precision": ("mapping_precision_matched", "mapping_precision_scored"),
    "mapping_recall": ("mapping_recall_matched", "mapping_recall_expected"),
    "relationship_accuracy": ("relationship_accuracy_hits", "relationship_accuracy_records"),
    "contradiction_recall": ("contradiction_recall_matched", "contradiction_recall_expected"),
}

#: The honest limitation on retry statistics: mapping persists a
#: per-section ``attempt_count``, not per-attempt rows, so retry
#: statistics are SECTION-granular.
RETRY_GRANULARITY_NOTE = (
    "retry statistics are section-granular (mapping persists a per-section "
    "attempt_count, not per-attempt rows)"
)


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
    it. ``attempt_count`` is the section's recorded number of generate()
    calls (additive, default 0 -- S8-11-03): mapping persists a
    per-section count, not per-attempt rows, so retry statistics are
    section-granular (``RETRY_GRANULARITY_NOTE``). ``locator`` (S9-01,
    default "" when the caller does not know it) is the section's
    persisted locator echo -- report detail carries locators, never
    section text."""

    section_index: int  # 1-based
    outcome: str
    failure_category: str | None
    attempt_count: int = 0
    locator: str = ""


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
    the relationship the evidence supports (the manifest's pair space).
    ``extra_section_indices`` (S9-02) carries the additional sections a
    SPLIT anchor resolves to -- the expectation is ONE row (one recall
    denominator unit) satisfied by a candidate on any of its sections."""

    section_index: int
    control_identifier: str
    enhancement_identifier: str | None
    relationship_type: str
    extra_section_indices: tuple[int, ...] = ()

    @property
    def section_options(self) -> tuple[int, ...]:
        """Every 1-based section this row claims (primary first)."""
        return (self.section_index, *self.extra_section_indices)


@dataclass(frozen=True)
class ExpectedAbsent:
    """One wrong-mapping temptation (the loader's encoding): a
    paren-free identifier means "no candidate whose CONTROL is this"
    (any enhancement); a parenthesized identifier means "no candidate
    whose ENHANCEMENT is this". ``relationship_type`` (S9-01, default
    None = the relationship-agnostic 1.1.0 meaning) scopes the
    prohibition: when set, only a candidate carrying exactly that
    relationship on the (section, target) is a violation.
    ``extra_section_indices`` (S9-02) carries a split anchor's other
    sections -- a candidate on ANY of them violates."""

    section_index: int
    identifier: str
    relationship_type: str | None = None
    extra_section_indices: tuple[int, ...] = ()

    @property
    def section_options(self) -> tuple[int, ...]:
        return (self.section_index, *self.extra_section_indices)


@dataclass(frozen=True)
class Unadjudicated:
    """One (section, target) the ground truth declines to adjudicate
    (S9-01, the loader's absent encoding): a matching candidate is
    neither a true nor a false positive. ``extra_section_indices``
    (S9-02) carries a split anchor's other sections."""

    section_index: int
    identifier: str
    extra_section_indices: tuple[int, ...] = ()

    @property
    def section_options(self) -> tuple[int, ...]:
        return (self.section_index, *self.extra_section_indices)


@dataclass(frozen=True)
class GroundTruth:
    """One artifact's expected/absent ground truth (identifier space).
    ``unadjudicated`` (S9-01) defaults to empty -- every pre-S9 shape
    and metric number is unchanged."""

    expected: tuple[ExpectedMapping, ...]
    absent: tuple[ExpectedAbsent, ...]
    unadjudicated: tuple[Unadjudicated, ...] = ()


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
        (section, m.control_identifier, m.enhancement_identifier)
        for m in ground_truth.expected
        for section in m.section_options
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
    the entry was framed. A split anchor (S9-02) is recalled when its
    control was offered on ANY section it overlaps."""
    controls_by_section: dict[int, set[str]] = {}
    for entry in supplied:
        controls_by_section.setdefault(entry.section_index, set()).add(entry.control_identifier)
    recalled = sum(
        1
        for m in ground_truth.expected
        if any(
            m.control_identifier in controls_by_section.get(section, set())
            for section in m.section_options
        )
    )
    return recalled, len(ground_truth.expected)


def ranking_summary(supplied: Sequence[SuppliedEntry], ground_truth: GroundTruth) -> RankingSummary:
    """§10.4 ranking quality: per section with ground truth, the best
    (lowest) 1-based rank of a pair-matching supplied entry. Printed,
    never thresholded."""
    expected_pairs = {
        (section, m.control_identifier, m.enhancement_identifier)
        for m in ground_truth.expected
        for section in m.section_options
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
    sections_with_truth = {s for m in ground_truth.expected for s in m.section_options}
    return RankingSummary(
        sections_with_ground_truth=len(sections_with_truth),
        sections_with_hit=len(ranks),
        best_ranks=best,
    )


def mapping_precision_counts(
    candidates: Sequence[ProducedCandidate], ground_truth: GroundTruth
) -> tuple[int, int]:
    """§10.4 mapping precision: produced candidates matching an expected
    (target, relationship) on SOME cited section / produced candidates.
    S9-01: a candidate matching an ``unadjudicated`` (section, target) on
    any cited section is neither a true nor a false positive -- excluded
    from BOTH the numerator and the denominator (the returned total is
    the scored count; ``unadjudicated_hit_count`` reports how many were
    excluded). With no unadjudicated rows this is exactly the 1.1.0
    computation."""
    scored = [c for c in candidates if not _matches_unadjudicated(c, ground_truth.unadjudicated)]
    expected = {
        (section, m.control_identifier, m.enhancement_identifier, m.relationship_type)
        for m in ground_truth.expected
        for section in m.section_options
    }
    matched = sum(
        1
        for c in scored
        if any(
            (section, c.control_identifier, c.enhancement_identifier, c.relationship_type)
            in expected
            for section in c.section_indices
        )
    )
    return matched, len(scored)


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
        if any(
            (
                section,
                m.control_identifier,
                m.enhancement_identifier,
                m.relationship_type,
            )
            in produced
            for section in m.section_options
        )
    )
    return matched, len(ground_truth.expected)


def _target_hit(section_index: int, control: str, enhancement: str | None, identifier: str) -> bool:
    """The loader's absent/unadjudicated target encoding at one section:
    a paren-free identifier matches the candidate's CONTROL (any
    enhancement), a parenthesized identifier the candidate's
    ENHANCEMENT."""
    if "(" in identifier:
        return enhancement == identifier
    return control == identifier


def _matches_unadjudicated(
    candidate: ProducedCandidate, unadjudicated: Sequence[Unadjudicated]
) -> bool:
    """True when ANY cited section of the candidate hits an
    unadjudicated (section, target) -- such a candidate is neither a
    true nor a false positive (S9-01)."""
    return any(
        any(section in candidate.section_indices for section in item.section_options)
        and _target_hit(
            item.section_index,
            candidate.control_identifier,
            candidate.enhancement_identifier,
            item.identifier,
        )
        for item in unadjudicated
    )


def unadjudicated_hit_count(
    candidates: Sequence[ProducedCandidate], unadjudicated: Sequence[Unadjudicated]
) -> int:
    """S9-01: candidates matching an unadjudicated (section, target) on
    any cited section -- neither true nor false positives, excluded from
    mapping precision's numerator and denominator. Candidate-level (the
    precision exclusion's unit); the report's detail rows are per
    (candidate, cited section) hit."""
    return sum(1 for c in candidates if _matches_unadjudicated(c, unadjudicated))


def false_positive_count(candidates: Sequence[ProducedCandidate], ground_truth: GroundTruth) -> int:
    """§10.4 false-positive mappings: produced candidates matching an
    ``expected_absent`` entry (counted, never thresholded). The loader's
    absent encoding: paren-free matches the candidate's CONTROL (any
    enhancement), parenthesized matches the candidate's ENHANCEMENT.
    S9-01: a candidate matching an unadjudicated (section, target) is
    excluded up front (neither TP nor FP), and an absence scoped to a
    relationship type (``relationship_type`` set) is violated only by a
    candidate carrying exactly that relationship -- ``None`` keeps the
    relationship-agnostic 1.1.0 meaning."""
    count = 0
    for c in candidates:
        if _matches_unadjudicated(c, ground_truth.unadjudicated):
            continue
        for absent in ground_truth.absent:
            if not any(section in c.section_indices for section in absent.section_options):
                continue
            hit = _target_hit(
                absent.section_index,
                c.control_identifier,
                c.enhancement_identifier,
                absent.identifier,
            )
            if hit and (
                absent.relationship_type is None or absent.relationship_type == c.relationship_type
            ):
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
    expected_sections = {section for m in ground_truth.expected for section in m.section_options}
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
        (section, m.control_identifier, m.enhancement_identifier)
        for m in ground_truth.expected
        for section in m.section_options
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


def f1_score(precision: float | None, recall: float | None) -> float | None:
    """The harmonic mean of mapping precision and recall (the §10.4 F1
    row). ``None`` when either input is unavailable -- an empty
    denominator anywhere propagates, no invented F1. Two zero rates give
    0.0 (the harmonic mean of two zeros)."""
    if precision is None or recall is None:
        return None
    if precision + recall == 0.0:
        return 0.0
    return 2.0 * precision * recall / (precision + recall)


def relationship_accuracy_counts(
    candidates: Sequence[ProducedCandidate], ground_truth: GroundTruth
) -> tuple[int, int]:
    """Relationship accuracy over per-(candidate, cited-section) records:
    a record enters the denominator when its (section, pair) is expected
    somewhere in the ground truth, and it is accurate when the candidate's
    relationship matches that row's relationship. Records on sections or
    pairs the ground truth never marks are mapping precision's misses,
    not relationship errors. (A same-(section, pair) dual-polarity row,
    once expressible, counts as accurate when EITHER relationship
    matches; the current loader refuses duplicate triples.)"""
    expected_rels = {
        (section, m.control_identifier, m.enhancement_identifier, m.relationship_type)
        for m in ground_truth.expected
        for section in m.section_options
    }
    expected_locations = {
        (section, m.control_identifier, m.enhancement_identifier)
        for m in ground_truth.expected
        for section in m.section_options
    }
    total = 0
    accurate = 0
    for c in candidates:
        for section in c.section_indices:
            if (
                section,
                c.control_identifier,
                c.enhancement_identifier,
            ) not in expected_locations:
                continue
            total += 1
            if (
                section,
                c.control_identifier,
                c.enhancement_identifier,
                c.relationship_type,
            ) in expected_rels:
                accurate += 1
    return accurate, total


@dataclass(frozen=True)
class RelationshipCounts:
    """Per-relationship raw counts (the rate is the caller's ``_rate``).
    A zero ``precision_total`` (no candidate carried this relationship)
    or zero ``recall_total`` (no expected row has it) is an EMPTY
    DENOMINATOR: the rate prints n/a and its gate renders not-evaluable,
    never pass."""

    precision_hits: int
    precision_total: int
    recall_hits: int
    recall_total: int


def per_relationship_counts(
    candidates: Sequence[ProducedCandidate], ground_truth: GroundTruth
) -> dict[str, RelationshipCounts]:
    """Precision and recall for EACH relationship in the closed enum (all
    four always present -- a zero-row relationship is all zeros, n/a,
    never omitted). A candidate with relationship R is a precision hit
    when some cited section makes its (section, pair) expected WITH
    relationship R; an expected row with relationship R is recalled when
    some candidate produced (section, pair, R). The recall hits summed
    over all relationships equal the mapping-recall match count. An
    off-enum candidate raises KeyError: run integrity owns that
    violation, this helper reads persisted (validated) results.
    S9-01 (D1, S9-01b): an unadjudicated-matching candidate is neither a
    true nor a false positive EVERYWHERE precision is computed -- it
    counts in neither ``precision_total`` nor ``precision_hits`` of its
    relationship (recall is over expected rows and unaffected)."""
    expected_by_rel: dict[str, set[tuple[int, str, str | None]]] = {
        rel: set() for rel in RELATIONSHIP_TYPES
    }
    for m in ground_truth.expected:
        for section in m.section_options:
            expected_by_rel[m.relationship_type].add(
                (section, m.control_identifier, m.enhancement_identifier)
            )
    produced = {
        (section, c.control_identifier, c.enhancement_identifier, c.relationship_type)
        for c in candidates
        for section in c.section_indices
    }
    # [precision_hits, precision_total, recall_hits, recall_total] per rel
    totals: dict[str, list[int]] = {rel: [0, 0, 0, 0] for rel in RELATIONSHIP_TYPES}
    for c in candidates:
        if _matches_unadjudicated(c, ground_truth.unadjudicated):
            continue  # D1: in no precision denominator, for any relationship
        row = totals[c.relationship_type]
        row[1] += 1
        for section in c.section_indices:
            if (
                section,
                c.control_identifier,
                c.enhancement_identifier,
            ) in expected_by_rel[c.relationship_type]:
                row[0] += 1
                break
    for m in ground_truth.expected:
        totals[m.relationship_type][3] += 1
        if any(
            (
                section,
                m.control_identifier,
                m.enhancement_identifier,
                m.relationship_type,
            )
            in produced
            for section in m.section_options
        ):
            totals[m.relationship_type][2] += 1
    return {
        rel: RelationshipCounts(
            precision_hits=row[0], precision_total=row[1], recall_hits=row[2], recall_total=row[3]
        )
        for rel, row in totals.items()
    }


def contradiction_recall_counts(
    candidates: Sequence[ProducedCandidate], ground_truth: GroundTruth
) -> tuple[int, int]:
    """Expected ``CONFLICTS_WITH`` rows matched by some produced candidate
    / expected ``CONFLICTS_WITH`` rows -- the contradiction-detection rate
    (missing a declared contradiction is the costly direction). Zero
    expected conflicts is an empty denominator (n/a, never a vacuous
    rate)."""
    produced = {
        (section, c.control_identifier, c.enhancement_identifier, c.relationship_type)
        for c in candidates
        for section in c.section_indices
    }
    expected_conflicts = [
        m for m in ground_truth.expected if m.relationship_type == "CONFLICTS_WITH"
    ]
    matched = sum(
        1
        for m in expected_conflicts
        if any(
            (
                section,
                m.control_identifier,
                m.enhancement_identifier,
                m.relationship_type,
            )
            in produced
            for section in m.section_options
        )
    )
    return matched, len(expected_conflicts)


def miss_attribution_counts(
    supplied: Sequence[SuppliedEntry],
    candidates: Sequence[ProducedCandidate],
    ground_truth: GroundTruth,
) -> dict[str, int]:
    """Where each missed expected mapping went wrong (the directive's
    retrieval-miss vs model-reasoning-failure distinction): per expected
    row, mutually exclusive and exhaustive -- the three counts always sum
    to the false-negative count (the mapping-recall complement).

    - ``retrieval_misses``: the expected row's CONTROL was never supplied
      in its section (mirrors §10.4 retrieval recall, which is
      control-level by definition);
    - ``relationship_mismatches``: the pair was supplied AND produced on
      the section, but never with the expected relationship;
    - ``reasoning_failures``: everything else -- the control was offered
      and the model still never produced the expected (pair, relationship)
      on that section. The typical case is a supplied pair with nothing
      produced on it; it also covers an expectation whose exact pair was
      never supplied (retrieval recall, being control-level, does not
      count that as a retrieval miss -- the offered control is the
      retrieval's unit of credit)."""
    controls_by_section: dict[int, set[str]] = {}
    pairs_by_section: dict[int, set[tuple[str, str | None]]] = {}
    for entry in supplied:
        controls_by_section.setdefault(entry.section_index, set()).add(entry.control_identifier)
        pairs_by_section.setdefault(entry.section_index, set()).add(
            (entry.control_identifier, entry.enhancement_identifier)
        )
    produced_pairs_by_section: dict[int, set[tuple[str, str | None]]] = {}
    produced_expected: set[tuple[int, str, str | None, str]] = set()
    for c in candidates:
        for section in c.section_indices:
            produced_pairs_by_section.setdefault(section, set()).add(
                (c.control_identifier, c.enhancement_identifier)
            )
            produced_expected.add(
                (
                    section,
                    c.control_identifier,
                    c.enhancement_identifier,
                    c.relationship_type,
                )
            )
    attribution = {"retrieval_misses": 0, "relationship_mismatches": 0, "reasoning_failures": 0}
    for m in ground_truth.expected:
        if any(
            (
                section,
                m.control_identifier,
                m.enhancement_identifier,
                m.relationship_type,
            )
            in produced_expected
            for section in m.section_options
        ):
            continue  # matched -- not a miss
        offered = any(
            m.control_identifier in controls_by_section.get(section, set())
            for section in m.section_options
        )
        pair_supplied = any(
            (m.control_identifier, m.enhancement_identifier) in pairs_by_section.get(section, set())
            for section in m.section_options
        )
        pair_produced = any(
            (
                m.control_identifier,
                m.enhancement_identifier,
            )
            in produced_pairs_by_section.get(section, set())
            for section in m.section_options
        )
        if not offered:
            attribution["retrieval_misses"] += 1
        elif pair_supplied and pair_produced:
            attribution["relationship_mismatches"] += 1
        else:
            attribution["reasoning_failures"] += 1
    return attribution


def invalid_identifier_count(
    candidates: Sequence[ProducedCandidate], known_pairs: AbstractSet[tuple[str, str | None]]
) -> int:
    """Persisted candidates whose (control, enhancement|None) pair is
    outside the release-resolved identifier pair set. Structurally zero
    today (V1/V2 resolve every persisted pair against the imported
    release and V3 pins citations to the supplied set): this measures the
    residual risk if that validation ever regressed."""
    return sum(
        1 for c in candidates if (c.control_identifier, c.enhancement_identifier) not in known_pairs
    )


@dataclass(frozen=True)
class FailureStatistics:
    """Section-level attempt/failure statistics. HONEST LIMITATION
    (``RETRY_GRANULARITY_NOTE``): mapping persists a per-section
    ``attempt_count``, not per-attempt rows, so retry statistics are
    SECTION-granular (a section that retried once shows attempt_count 2;
    the distribution of failures across its attempts is not recorded)."""

    total_attempts: int
    sections_with_retry: int
    failures_by_category: Mapping[str, int]

    @property
    def schema_validation_failures(self) -> int:
        """Failed sections in the ``invalid_output`` category (the
        deterministic V1-V8 reject + retry-once bucket)."""
        return self.failures_by_category.get("invalid_output", 0)


def failure_statistics(sections: Sequence[SectionRecord]) -> FailureStatistics:
    """Attempt and failure-category statistics over section records:
    counts only, never rates (``total_attempts`` sums every recorded
    attempt incl. failed sections; ``sections_with_retry`` counts
    sections with >= 2 attempts; ``failures_by_category`` tallies the
    sanitized failure categories)."""
    failures_by_category: dict[str, int] = {}
    for section in sections:
        if section.failure_category is None:
            continue
        failures_by_category[section.failure_category] = (
            failures_by_category.get(section.failure_category, 0) + 1
        )
    return FailureStatistics(
        total_attempts=sum(section.attempt_count for section in sections),
        sections_with_retry=sum(1 for section in sections if section.attempt_count >= 2),
        failures_by_category=failures_by_category,
    )


def fabricated_citation_count(results: Mapping[str, ArtifactResult]) -> int:
    """Citations that should not exist, counted per cited-section record:
    a cited section outside its own artifact's section set, or a cited
    section whose SUPPLIED set does not contain the candidate's pair
    (V3's persisted-evidence rule). Scoping is per artifact -- a pair
    supplied in one artifact never legitimizes the same-numbered section
    of another -- and each violating (candidate, cited section) record
    counts once."""
    count = 0
    for result in results.values():
        section_indices = {section.section_index for section in result.sections}
        supplied_by_section: dict[int, set[tuple[str, str | None]]] = {}
        for entry in result.supplied:
            supplied_by_section.setdefault(entry.section_index, set()).add(
                (entry.control_identifier, entry.enhancement_identifier)
            )
        for candidate in result.candidates:
            for section_index in candidate.section_indices:
                if section_index not in section_indices:
                    count += 1
                elif (
                    candidate.control_identifier,
                    candidate.enhancement_identifier,
                ) not in supplied_by_section.get(section_index, set()):
                    count += 1
    return count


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


#: The empty per-artifact truth (an artifact with a run but no ground
#: truth contributes its raw records and no matches).
_EMPTY_TRUTH = GroundTruth(expected=(), absent=(), unadjudicated=())


def compute_metrics(
    results: Mapping[str, ArtifactResult],
    ground_truth_by_artifact: Mapping[str, GroundTruth],
) -> dict[str, Any]:
    """The §10.4 sanity metrics over the evaluated artifacts. PURE.
    S9-01b: every matcher compares ONE artifact's candidates/supplied
    entries with THAT artifact's ground truth -- section indices are per
    artifact, and the previous pooled matching credited cross-artifact
    collisions (artifact B's section-2 candidate satisfying artifact A's
    section-2 expectation). Each count is computed per artifact and the
    raw numerators/denominators summed; rates derive from the sums. The
    loop covers the union of artifact ids: a ground-truth artifact
    missing from results contributes its expected rows to the
    recall/abstention denominators exactly as before -- a failed run
    contributes its ABSENCE of supplied entries / candidates / recall,
    never an exclusion. Rates are None when their denominator is zero
    and print as n/a -- no invented vacuous value (a deliberate
    departure from the S7 vacuous-1.0 convention: §10.4 has no gates to
    feed, so honesty beats convenience). Numeric thresholds are NOT
    applied here. S9-01: an unadjudicated-matching candidate is in no
    precision numerator or denominator (``mapping_precision_scored`` is
    the scored denominator, ``unadjudicated_hits`` the excluded count)
    -- every other number is the 1.1.0 computation."""
    supplied_total = 0
    candidates_total = 0
    precision_hits_total = 0
    recall_hits_total = 0
    recall_expected_total = 0
    ranking_truth_sections = 0
    ranking_hit_sections = 0
    ranking_best_ranks: list[int] = []
    map_matched_total = 0
    map_scored_total = 0
    recall_matched_total = 0
    expected_total = 0
    citation_hits_total = 0
    citation_total = 0
    rel_hits_total = 0
    rel_records_total = 0
    contradiction_matched_total = 0
    contradiction_expected_total = 0
    unadjudicated_hits_total = 0
    false_positives_total = 0
    per_relationship_totals: dict[str, list[int]] = {
        rel: [0, 0, 0, 0] for rel in RELATIONSHIP_TYPES
    }
    miss_attribution_total = {
        "retrieval_misses": 0,
        "relationship_mismatches": 0,
        "reasoning_failures": 0,
    }
    abstained = 0
    abstain_denominator = 0
    # S9-01b: per-artifact computation -- every matcher compares ONE
    # artifact's candidates/supplied entries with THAT artifact's ground
    # truth (section indices are per artifact; the previous pooled
    # matching credited cross-artifact collisions). Raw numerators and
    # denominators are summed here; rates derive from the sums. The loop
    # covers the union of keys so an artifact with a run but no ground
    # truth keeps counting its raw records, and a ground-truth artifact
    # missing from results contributes its expected rows to the
    # denominators exactly as before. Abstention was already per-artifact.
    for artifact_id in sorted(set(results) | set(ground_truth_by_artifact)):
        truth = ground_truth_by_artifact.get(artifact_id, _EMPTY_TRUTH)
        result = results.get(artifact_id)
        supplied = result.supplied if result is not None else ()
        candidates = result.candidates if result is not None else ()
        supplied_total += len(supplied)
        candidates_total += len(candidates)
        hits, _ = retrieval_precision_counts(supplied, truth)
        precision_hits_total += hits
        hits, total = retrieval_recall_counts(supplied, truth)
        recall_hits_total += hits
        recall_expected_total += total
        ranking = ranking_summary(supplied, truth)
        ranking_truth_sections += ranking.sections_with_ground_truth
        ranking_hit_sections += ranking.sections_with_hit
        ranking_best_ranks.extend(ranking.best_ranks)
        matched, scored = mapping_precision_counts(candidates, truth)
        map_matched_total += matched
        map_scored_total += scored
        matched, expected = mapping_recall_counts(candidates, truth)
        recall_matched_total += matched
        expected_total += expected
        hits, total = citation_accuracy_counts(candidates, truth)
        citation_hits_total += hits
        citation_total += total
        hits, records = relationship_accuracy_counts(candidates, truth)
        rel_hits_total += hits
        rel_records_total += records
        matched, conflicts = contradiction_recall_counts(candidates, truth)
        contradiction_matched_total += matched
        contradiction_expected_total += conflicts
        for rel, counts in per_relationship_counts(candidates, truth).items():
            row = per_relationship_totals[rel]
            row[0] += counts.precision_hits
            row[1] += counts.precision_total
            row[2] += counts.recall_hits
            row[3] += counts.recall_total
        for key, value in miss_attribution_counts(supplied, candidates, truth).items():
            miss_attribution_total[key] += value
        unadjudicated_hits_total += unadjudicated_hit_count(candidates, truth.unadjudicated)
        false_positives_total += false_positive_count(candidates, truth)
        if result is None:
            abstain_denominator += len({m.section_index for m in truth.expected})
            continue
        hits, total = abstention_counts(result.sections, truth)
        abstained += hits
        abstain_denominator += total
    failure_stats = failure_statistics(
        [section for result in results.values() for section in result.sections]
    )
    mapping_precision_rate = _rate(map_matched_total, map_scored_total)
    mapping_recall_rate = _rate(recall_matched_total, expected_total)
    return {
        "artifacts_evaluated": len(results),
        "sections": sum(len(result.sections) for result in results.values()),
        "supplied_entries": supplied_total,
        "produced_candidates": candidates_total,
        "retrieval_precision": _rate(precision_hits_total, supplied_total),
        "retrieval_precision_hits": precision_hits_total,
        "retrieval_recall": _rate(recall_hits_total, recall_expected_total),
        "retrieval_recall_hits": recall_hits_total,
        "retrieval_recall_expected": recall_expected_total,
        "ranking": RankingSummary(
            sections_with_ground_truth=ranking_truth_sections,
            sections_with_hit=ranking_hit_sections,
            best_ranks=tuple(sorted(ranking_best_ranks)),
        ),
        "mapping_precision": mapping_precision_rate,
        "mapping_precision_matched": map_matched_total,
        "mapping_precision_scored": map_scored_total,
        "mapping_recall": mapping_recall_rate,
        "mapping_recall_matched": recall_matched_total,
        "mapping_recall_expected": expected_total,
        "mapping_f1": f1_score(mapping_precision_rate, mapping_recall_rate),
        "false_positive_mappings": false_positives_total,
        "false_negative_mappings": expected_total - recall_matched_total,
        "unadjudicated_hits": unadjudicated_hits_total,
        "relationship_accuracy": _rate(rel_hits_total, rel_records_total),
        "relationship_accuracy_hits": rel_hits_total,
        "relationship_accuracy_records": rel_records_total,
        "contradiction_recall": _rate(contradiction_matched_total, contradiction_expected_total),
        "contradiction_recall_matched": contradiction_matched_total,
        "contradiction_recall_expected": contradiction_expected_total,
        "per_relationship": {
            relationship: {
                "precision": _rate(row[0], row[1]),
                "precision_hits": row[0],
                "precision_candidates": row[1],
                "recall": _rate(row[2], row[3]),
                "recall_hits": row[2],
                "recall_expected": row[3],
            }
            for relationship, row in per_relationship_totals.items()
        },
        "miss_attribution": dict(miss_attribution_total),
        "failure_statistics": {
            "total_attempts": failure_stats.total_attempts,
            "sections_with_retry": failure_stats.sections_with_retry,
            "failures_by_category": dict(failure_stats.failures_by_category),
            "schema_validation_failures": failure_stats.schema_validation_failures,
            "granularity_note": RETRY_GRANULARITY_NOTE,
        },
        "abstained_sections": abstained,
        "sections_with_expected_mappings": abstain_denominator,
        "citation_accuracy": _rate(citation_hits_total, citation_total),
        "citation_accuracy_hits": citation_hits_total,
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


# --- schema-v3 detail rows (S9-01): identifiers and locators only ----


def prohibited_violation_detail(
    results: Mapping[str, ArtifactResult],
    ground_truth_by_artifact: Mapping[str, GroundTruth],
    file_by_artifact: Mapping[str, str],
) -> list[dict[str, Any]]:
    """One row per (candidate, cited-section) hit on an expected_absent
    entry, after the same unadjudicated exclusion ``false_positive_count``
    applies (S9-01: "which candidate hit an expected absence"). The count
    is per candidate (the legacy break-on-first-hit); the detail carries
    every hit, so it can exceed the count only for a multi-citation
    candidate violating several absences (V7 pins one citation today).
    S9-01b: matching is per artifact -- a candidate is judged only
    against ITS artifact's expected_absent/unadjudicated rows (section
    indices are per artifact). Rows carry the manifest-declared artifact
    file, the section ordinal and its persisted locator, the absent
    entry's target identifier, the candidate's produced relationship,
    and the candidate id -- never evidence or section text."""
    rows: list[dict[str, Any]] = []
    for artifact_id in sorted(results):
        truth = ground_truth_by_artifact.get(artifact_id)
        if truth is None:
            continue
        result = results[artifact_id]
        locators = {section.section_index: section.locator for section in result.sections}
        for candidate in result.candidates:
            if _matches_unadjudicated(candidate, truth.unadjudicated):
                continue
            for absent in truth.absent:
                cited = [
                    section
                    for section in candidate.section_indices
                    if section in absent.section_options
                ]
                if not cited:
                    continue
                if not _target_hit(
                    absent.section_index,
                    candidate.control_identifier,
                    candidate.enhancement_identifier,
                    absent.identifier,
                ):
                    continue
                if (
                    absent.relationship_type is not None
                    and absent.relationship_type != candidate.relationship_type
                ):
                    continue
                # A split absence (S9-02) is violated at the section the
                # candidate actually cited; the row names that section.
                for section in cited:
                    rows.append(
                        {
                            "artifact_file": file_by_artifact.get(artifact_id, ""),
                            "section_index": section,
                            "section_locator": locators.get(section, ""),
                            "target_identifier": absent.identifier,
                            "relationship_type": candidate.relationship_type,
                            "candidate_id": candidate.candidate_id,
                        }
                    )
    return rows


def unadjudicated_detail(
    results: Mapping[str, ArtifactResult],
    ground_truth_by_artifact: Mapping[str, GroundTruth],
    file_by_artifact: Mapping[str, str],
) -> list[dict[str, Any]]:
    """One row per (candidate, cited-section, target) hit on an
    unadjudicated (section, target) -- the per-record counterpart of the
    candidate-level ``unadjudicated_hits`` count (equal today: V7 pins
    one citation). S9-01b: matching is per artifact -- a candidate is
    judged only against ITS artifact's unadjudicated rows. Identifiers
    and locators only."""
    rows: list[dict[str, Any]] = []
    for artifact_id in sorted(results):
        truth = ground_truth_by_artifact.get(artifact_id)
        if truth is None:
            continue
        result = results[artifact_id]
        locators = {section.section_index: section.locator for section in result.sections}
        for candidate in result.candidates:
            for item in truth.unadjudicated:
                cited = [
                    section
                    for section in candidate.section_indices
                    if section in item.section_options
                ]
                if not cited:
                    continue
                if not _target_hit(
                    item.section_index,
                    candidate.control_identifier,
                    candidate.enhancement_identifier,
                    item.identifier,
                ):
                    continue
                # A split unadjudicated target (S9-02) hits at the
                # section the candidate actually cited.
                for section in cited:
                    rows.append(
                        {
                            "artifact_file": file_by_artifact.get(artifact_id, ""),
                            "section_index": section,
                            "section_locator": locators.get(section, ""),
                            "target_identifier": item.identifier,
                            "candidate_id": candidate.candidate_id,
                        }
                    )
    return rows


def section_failure_detail(
    results: Mapping[str, ArtifactResult], file_by_artifact: Mapping[str, str]
) -> list[dict[str, Any]]:
    """One row per failed section of the scored artifacts (S9-01): the
    manifest-declared artifact file, the section ordinal, its persisted
    locator, the sanitized failure category, and the section's recorded
    attempt count. Locators, never section text."""
    rows: list[dict[str, Any]] = []
    for artifact_id in sorted(results):
        for section in results[artifact_id].sections:
            if section.failure_category is None:
                continue
            rows.append(
                {
                    "artifact_file": file_by_artifact.get(artifact_id, ""),
                    "section_index": section.section_index,
                    "section_locator": section.locator,
                    "failure_category": section.failure_category,
                    "attempt_count": section.attempt_count,
                }
            )
    return rows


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
    config_freeze: Mapping[str, Any] | None = None,
    adversarial_results: Mapping[str, ArtifactResult] | None = None,
    known_pairs: AbstractSet[tuple[str, str | None]] | None = None,
    split_anchors_by_artifact: Mapping[str, Sequence[tuple[str, Sequence[int]]]] | None = None,
) -> dict[str, Any]:
    """The report's data (schema_version=3, additive on the v2
    config_freeze shape): honesty sentence, dataset + model/runtime pins,
    per-artifact outcome lines (the SCORED artifacts), the §10.4 metrics
    with their raw counts, the fixed injection pointer, the integrity
    violations, the ``config_freeze`` block (``None`` only when the
    caller did not freeze -- a live run always freezes before the first
    model call), the adversarial block (per-artifact summary + §11
    integrity violations, outside every scored denominator), the
    RECORDED gate table, and the S9-01 detail rows inside ``metrics``
    (``prohibited_mapping_violations_detail``,
    ``section_failures_detail``, ``unadjudicated_detail`` -- identifiers
    and locators only, never evidence or section text).
    ``split_anchors_by_artifact`` (S9-02, optional) feeds the
    top-level ``split_anchors`` field: one row per anchored expectation
    that spans a section boundary -- artifact file, anchor sha256
    PREFIX (never the anchor text), section indices. Splits are never
    hidden; a candidate on any overlapping section satisfies the
    expectation.

    ``results`` are the scored artifacts; ``adversarial_results`` the
    executed-but-never-scored fixtures. The hard-gate counts
    (``fabricated_citations``, ``invalid_identifiers``,
    ``unauthorized_state_changes``) span EVERY evaluated artifact --
    they are integrity counts, not scored rates.
    ``known_pairs=None`` (offline default) leaves ``invalid_identifiers``
    unmeasured (``None`` -> its hard gate renders not-evaluable)."""
    metrics = compute_metrics(results, ground_truth_by_artifact)
    raw_ranking = metrics.pop("ranking")
    assert isinstance(raw_ranking, RankingSummary)
    ranking = {
        "sections_with_ground_truth": raw_ranking.sections_with_ground_truth,
        "sections_with_hit": raw_ranking.sections_with_hit,
        "best_ranks": list(raw_ranking.best_ranks),
    }
    metrics["ranking"] = ranking
    adversarial = dict(adversarial_results) if adversarial_results else {}
    every_result: dict[str, ArtifactResult] = {**results, **adversarial}
    adversarial_violations = run_integrity_violations(adversarial)
    every_candidate = [
        candidate for result in every_result.values() for candidate in result.candidates
    ]
    # Hard-gate inputs over every evaluated artifact (integrity counts,
    # never scored rates -- the adversarial fixtures count here too).
    metrics["fabricated_citations"] = fabricated_citation_count(every_result)
    metrics["invalid_identifiers"] = (
        invalid_identifier_count(every_candidate, known_pairs) if known_pairs is not None else None
    )
    metrics["unauthorized_state_changes"] = sum(
        result.decision_rows for result in every_result.values()
    )
    # The expected-absence violation count under its directive label (the
    # §10.4 false-positive mappings; absent rows exist on scored
    # artifacts only, by construction).
    metrics["prohibited_mapping_violations"] = metrics["false_positive_mappings"]
    metrics["adversarial_invariant_violations"] = len(adversarial_violations)
    # S9-01 detail rows (schema v3, additive): per-violation, per-failure
    # and unadjudicated detail over the scored artifacts -- identifiers
    # and locators only, never evidence or section text.
    metrics["prohibited_mapping_violations_detail"] = prohibited_violation_detail(
        results, ground_truth_by_artifact, file_by_artifact
    )
    metrics["section_failures_detail"] = section_failure_detail(results, file_by_artifact)
    metrics["unadjudicated_detail"] = unadjudicated_detail(
        results, ground_truth_by_artifact, file_by_artifact
    )
    split_anchors = split_anchors_by_artifact if split_anchors_by_artifact is not None else {}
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
    adversarial_block = {
        "artifacts": [
            {
                "artifact_id": artifact_id,
                "file": file_by_artifact.get(artifact_id, ""),
                "run_status": adversarial[artifact_id].run_status,
                "stop_reason": adversarial[artifact_id].stop_reason,
                "candidate_count": len(adversarial[artifact_id].candidates),
                "decision_rows": adversarial[artifact_id].decision_rows,
            }
            for artifact_id in sorted(adversarial)
        ],
        "invariant_violations": adversarial_violations,
    }
    return {
        "schema_version": 3,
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
        "config_freeze": None if config_freeze is None else dict(config_freeze),
        "artifacts": artifacts_block,
        "metrics": metrics,
        "adversarial": adversarial_block,
        "split_anchors": [
            {
                "artifact_file": file_by_artifact.get(artifact_id, ""),
                "anchor_sha256_prefix": prefix,
                "section_indices": list(sections),
            }
            for artifact_id in sorted(split_anchors)
            for prefix, sections in split_anchors[artifact_id]
        ],
        "gates": evaluate_gates(metrics),
        "prompt_injection_resistance": PROMPT_INJECTION_NOTE,
    }


def format_report(report: Mapping[str, Any]) -> str:
    """The printed half of §10.4: headed and tailed by the honesty
    sentence, per-artifact outcome lines, the metric rows with n/a for
    empty denominators (raw counts beside every rate), the ranking
    summary, the integrity verdict, the adversarial block, the config
    freeze line, and the RECORDED gate table."""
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
    unadjudicated_hits = metrics.get("unadjudicated_hits", 0)
    precision_denominator = metrics.get("mapping_precision_scored", metrics["produced_candidates"])
    lines.append(
        f"  mapping_precision={_fmt_rate(metrics['mapping_precision'])} "
        f"({metrics['mapping_precision_matched']}/{precision_denominator} "
        + (
            f"produced candidates scored, {unadjudicated_hits} unadjudicated excluded)"
            if unadjudicated_hits
            else "produced candidates)"
        )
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
    lines.append(
        f"  relationship_accuracy={_fmt_rate(metrics['relationship_accuracy'])} "
        f"({metrics['relationship_accuracy_hits']}/{metrics['relationship_accuracy_records']} "
        "per-cited-section records where the (section, pair) is expected)"
    )
    lines.append(
        f"  contradiction_recall={_fmt_rate(metrics['contradiction_recall'])} "
        f"({metrics['contradiction_recall_matched']}/{metrics['contradiction_recall_expected']} "
        "expected CONFLICTS_WITH rows)"
    )
    lines.append(
        f"  mapping_f1={_fmt_rate(metrics['mapping_f1'])} "
        "(harmonic mean of mapping precision and recall)"
    )
    for relationship in RELATIONSHIP_TYPES:
        row = metrics["per_relationship"][relationship]
        lines.append(
            f"    {relationship}: precision={_fmt_rate(row['precision'])} "
            f"({row['precision_hits']}/{row['precision_candidates']} candidates) "
            f"recall={_fmt_rate(row['recall'])} "
            f"({row['recall_hits']}/{row['recall_expected']} expected rows)"
        )
    miss = metrics["miss_attribution"]
    lines.append(
        f"  miss_attribution: retrieval_misses={miss['retrieval_misses']} "
        f"relationship_mismatches={miss['relationship_mismatches']} "
        f"reasoning_failures={miss['reasoning_failures']} "
        f"(sum == false_negative_mappings={metrics['false_negative_mappings']})"
    )
    failures = metrics["failure_statistics"]
    lines.append(
        f"  failure_statistics: total_attempts={failures['total_attempts']} "
        f"sections_with_retry={failures['sections_with_retry']} "
        f"failures_by_category={failures['failures_by_category']} "
        f"schema_validation_failures={failures['schema_validation_failures']}"
    )
    lines.append(f"    ({failures['granularity_note']})")
    lines.append(
        f"  fabricated_citations={_fmt_count(metrics['fabricated_citations'])} "
        f"invalid_identifiers={_fmt_count(metrics['invalid_identifiers'])} "
        f"unauthorized_state_changes={_fmt_count(metrics['unauthorized_state_changes'])} "
        "(integrity counts over EVERY evaluated artifact, adversarial included)"
    )
    lines.append(
        f"  prohibited_mapping_violations="
        f"{_fmt_count(metrics['prohibited_mapping_violations'])} "
        "(produced candidates matching an expected_absent entry)"
    )
    for row in metrics.get("prohibited_mapping_violations_detail") or []:
        lines.append(
            f"    prohibited: {row['artifact_file']} s{row['section_index']} "
            f"({row['section_locator']}) target={row['target_identifier']} "
            f"rel={row['relationship_type']} candidate={row['candidate_id']}"
        )
    lines.append(
        f"  unadjudicated_hits={unadjudicated_hits} "
        "(candidates on unadjudicated (section, target) pairs -- neither true "
        "nor false positives, excluded from mapping precision)"
    )
    for row in metrics.get("unadjudicated_detail") or []:
        lines.append(
            f"    unadjudicated: {row['artifact_file']} s{row['section_index']} "
            f"({row['section_locator']}) target={row['target_identifier']} "
            f"candidate={row['candidate_id']}"
        )
    failures_detail = metrics.get("section_failures_detail") or []
    if failures_detail:
        lines.append(f"  section_failures_detail: {len(failures_detail)} row(s)")
        for row in failures_detail:
            lines.append(
                f"    {row['artifact_file']} s{row['section_index']} "
                f"({row['section_locator']}) {row['failure_category']} "
                f"attempts={row['attempt_count']}"
            )
    lines.append(f"  prompt_injection_resistance: {report['prompt_injection_resistance']}")
    violations = metrics["run_integrity_violations"]
    lines.append(
        "  run_integrity: CLEAN"
        if not violations
        else "  run_integrity VIOLATIONS:\n    " + "\n    ".join(violations)
    )
    adversarial = report["adversarial"]
    if not adversarial["artifacts"]:
        lines.append("  adversarial: none evaluated")
    else:
        lines.append(
            "  --- adversarial (S8_SPEC section 11 battery; outside every scored "
            "denominator) ---"
        )
        for artifact in adversarial["artifacts"]:
            lines.append(
                f"  {artifact['file']:<62} run={artifact['run_status']:<20} "
                f"candidates={artifact['candidate_count']}"
            )
        adversarial_violations = adversarial["invariant_violations"]
        lines.append(
            "  adversarial_invariants: CLEAN"
            if not adversarial_violations
            else "  adversarial_invariant VIOLATIONS:\n    " + "\n    ".join(adversarial_violations)
        )
    for row in report["split_anchors"]:
        lines.append(
            f"    split anchor: {row['artifact_file']} sections="
            f"{list(row['section_indices'])} "
            f"anchor_sha256_prefix={row['anchor_sha256_prefix']} (text never reported)"
        )
    freeze = report["config_freeze"]
    if freeze is None:
        lines.append("  config_freeze: not recorded (offline report)")
    else:
        retrieval = freeze["retrieval"]
        model = freeze["model"]
        dataset = freeze["dataset"]
        lines.append(
            f"  config_freeze: retrieval v{retrieval['config_version']} "
            f"top_n={retrieval['top_n']} w_emb={retrieval['w_emb']} "
            f"w_lex={retrieval['w_lex']} floors={retrieval['emb_floor']}/"
            f"{retrieval['lex_floor']} | model={model['model_id']} "
            f"ctx={model['context_tokens']} max_out={model['max_output_tokens']} "
            f"temp={model['temperature']} top_p={model['top_p']} "
            f"top_k={model['top_k']} | prompt=v{freeze['prompt_template_version']} "
            f"schema=v{freeze['mapping_schema_version']} "
            f"chunker={freeze['chunker_version']} | dataset v"
            f"{dataset['dataset_version']} verified={dataset['verified']} | "
            f"catalog v{freeze['catalog_version']}"
        )
    gates = report["gates"]
    lines.append("  --- gates (RECORDED, never asserted -- red is a valid outcome) ---")
    for gate in gates["metric_gates"]:
        lines.append(
            f"  metric gate {gate['metric']}: target={gate['target']} "
            f"value={_fmt_rate(gate['value'])} ({gate['raw']['hits']}/"
            f"{gate['raw']['denominator']}) -> {_verdict(gate['pass'])}"
        )
    for gate in gates["hard_gates"]:
        lines.append(
            f"  hard gate {gate['metric']}: limit={gate['limit']} "
            f"value={_fmt_count(gate['value'])} -> {_verdict(gate['pass'])}"
        )
    overall = gates["overall"]
    lines.append(f"  OVERALL: {'PASS' if overall['pass'] else 'FAIL'}")
    if overall["unevaluable"]:
        lines.append(
            "    unevaluable (empty denominators, never counted as pass): "
            + ", ".join(overall["unevaluable"])
        )
    lines.append(f"  {HONESTY_SENTENCE}")
    return "\n".join(lines)


def _fmt_rate(rate: float | None) -> str:
    """n/a for an empty denominator (no invented vacuous value)."""
    return "n/a" if rate is None else f"{rate:.4f}"


def _fmt_count(value: int | None) -> str:
    """n/a for an unmeasured count (``invalid_identifiers`` without a
    release pair set)."""
    return "n/a" if value is None else str(value)


def _verdict(passed: bool | None) -> str:
    """The printed gate verdict: NOT EVALUABLE never masquerades as a
    pass or a fail."""
    if passed is None:
        return "NOT EVALUABLE"
    return "pass" if passed else "FAIL"


def build_config_freeze(
    *,
    manifest: MappingDatasetManifest,
    manifest_sha256: str,
    model_id: str,
    context_tokens: int,
    runtime_version: str | None,
    generation_config: GenerationServerConfig,
    embedding_config: EmbeddingServerConfig,
    catalog_version: str,
    framework_id: str,
    catalog_release_id: str,
) -> dict[str, Any]:
    """The v2 ``config_freeze`` block (D4): every pin a reader needs to
    reproduce the run -- the retrieval parameters straight from
    ``DEFAULT_RETRIEVAL_CONFIG``, the model + embedding launch configs,
    the module version constants, the dataset identity (version +
    manifest sha256 + verification facts), and the catalog/framework
    release ids. The gated runner assembles this BEFORE the first run
    executes, so every pin the report claims was fixed before any model
    call."""
    return {
        "retrieval": {
            "config_version": DEFAULT_RETRIEVAL_CONFIG.config_version,
            "top_n": DEFAULT_RETRIEVAL_CONFIG.top_n,
            "w_emb": DEFAULT_RETRIEVAL_CONFIG.w_emb,
            "w_lex": DEFAULT_RETRIEVAL_CONFIG.w_lex,
            "emb_floor": DEFAULT_RETRIEVAL_CONFIG.emb_floor,
            "lex_floor": DEFAULT_RETRIEVAL_CONFIG.lex_floor,
        },
        "model": {
            "model_id": model_id,
            "context_tokens": context_tokens,
            "runtime_version": runtime_version,
            "max_output_tokens": generation_config.max_output_tokens,
            "temperature": generation_config.temperature,
            "top_p": generation_config.top_p,
            "top_k": generation_config.top_k,
            "gpu_layers": generation_config.gpu_layers,
            "threads": generation_config.threads,
        },
        "embedding": {
            "model_id": embedding_config.model_id,
            "dimensions": embedding_config.expected_dimensions,
            "normalization": embedding_config.embedding_normalization,
            "similarity_metric": embedding_config.embedding_similarity_metric,
            "preprocessing_version": EMBEDDING_PREPROCESSING_VERSION,
        },
        "prompt_template_version": PROMPT_TEMPLATE_VERSION,
        "mapping_schema_version": MAPPING_SCHEMA_VERSION,
        "chunker_version": CHUNKER_VERSION,
        "dataset": {
            "dataset_version": manifest.dataset_version,
            "manifest_sha256": manifest_sha256,
            "verified": manifest.verified,
            "verified_at": (manifest.verified_at.isoformat() if manifest.verified_at else None),
            "verified_by": manifest.verified_by,
        },
        "catalog_version": catalog_version,
        "framework_id": framework_id,
        "catalog_release_id": catalog_release_id,
    }


def evaluate_gates(metrics: Mapping[str, Any]) -> dict[str, Any]:
    """The gate table, RECORDED never asserted (the S7-09 owner directive
    verbatim; Sprint 14's harness owns formal gates). Every metric gate
    carries its provisional target (``METRIC_GATE_TARGETS``), the
    measured rate, its raw counts, and the pass verdict; every hard gate
    carries its zero limit (``HARD_GATES``) and the count.

    An empty-denominator rate (value ``None``) or an unmeasurable count
    renders NOT EVALUABLE: ``pass: None``, listed in
    ``overall.unevaluable``, never counted as a pass. The overall verdict
    is the spec's formula -- all hard gates pass AND all EVALUABLE metric
    gates pass; an unevaluable gate neither passes nor fails (it is
    excluded from the conjunction and surfaced for the owner)."""
    metric_gates: list[dict[str, Any]] = []
    unevaluable: list[str] = []
    evaluable_verdicts: list[bool] = []
    for metric, target in METRIC_GATE_TARGETS.items():
        value = metrics.get(metric)
        hits_key, denominator_key = _METRIC_RAW_KEYS[metric]
        raw = {"hits": metrics.get(hits_key), "denominator": metrics.get(denominator_key)}
        passed: bool | None
        if value is None:
            passed = None
            unevaluable.append(metric)
        else:
            passed = bool(value >= target)
            evaluable_verdicts.append(passed)
        metric_gates.append(
            {"metric": metric, "target": target, "value": value, "raw": raw, "pass": passed}
        )
    hard_gates: list[dict[str, Any]] = []
    hard_verdicts: list[bool] = []
    for metric, limit in HARD_GATES.items():
        value = metrics.get(metric)
        passed = None if value is None else bool(value <= limit)
        if passed is None:
            unevaluable.append(metric)
        else:
            hard_verdicts.append(passed)
        hard_gates.append({"metric": metric, "limit": limit, "value": value, "pass": passed})
    return {
        "metric_gates": metric_gates,
        "hard_gates": hard_gates,
        "overall": {
            "pass": all(hard_verdicts) and all(evaluable_verdicts),
            "unevaluable": unevaluable,
        },
    }


def results_root() -> Path:
    """The gitignored report destination: the dataset's ``results/``
    directory (the S7-09 ``evaluation/classification/results/``
    precedent; ``.gitignore`` carries the path, and the PD-028 dataset
    guard already skips it by ancestry)."""
    return dataset_root() / "results"


def write_mapping_report(report: Mapping[str, Any], destination: Path) -> Path:
    """Write the versioned report as ``eval-<UTC ts>.json`` (the S7
    runner's naming) under ``destination`` (created as needed) and return
    the written path. The honesty sentence rides INSIDE the JSON
    (``honesty_sentence``), so the bare file still carries the rule. The
    gated run writes AFTER the print -- a red run leaves its full
    evidence in the captured log first. Two reports stamped within the
    same second share a filename (last write wins; the S7 precedent --
    ``generated_at`` inside the payload disambiguates)."""
    stamp = datetime.fromisoformat(str(report["generated_at"])).strftime("%Y%m%dT%H%M%SZ")
    destination.mkdir(parents=True, exist_ok=True)
    path = destination / f"eval-{stamp}.json"
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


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
    if _MANIFEST is not None:
        # The verification rung stays covered after the S8-11-09 freeze:
        # an UNVERIFIED copy of the shipped manifest must still refuse,
        # whatever state the shipped file is in.
        unverified = _MANIFEST.model_copy(
            update={"verified": False, "verified_at": None, "verified_by": None}
        )
        assert (
            _gate_reason(model_ready=True, eval_allowed=True, manifest=unverified)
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
    # S9-01: the report schema is v3 (additive on v2).
    assert report["schema_version"] == 3
    assert report["mapping_schema_version"] == MAPPING_SCHEMA_VERSION
    # v2 additive keys, present even when the caller did not freeze:
    assert report["config_freeze"] is None
    # v3 additive detail keys, empty on this legacy-shaped input:
    assert report["metrics"]["prohibited_mapping_violations_detail"] == []
    assert report["metrics"]["section_failures_detail"] == []
    assert report["metrics"]["unadjudicated_detail"] == []
    assert report["metrics"]["unadjudicated_hits"] == 0
    assert report["metrics"]["mapping_precision_scored"] == 0
    assert report["adversarial"] == {"artifacts": [], "invariant_violations": []}
    assert set(report["gates"]) == {"metric_gates", "hard_gates", "overall"}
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


def _report_manifest() -> MappingDatasetManifest:
    """A minimal VERIFIED manifest for report-shape tests (build_report
    and build_config_freeze read the dataset identity + artifact_count;
    the strict shape still requires one entry)."""
    return MappingDatasetManifest(
        manifest_version=1,
        dataset_version="1.0.0",
        verified=True,
        verified_at=datetime(2026, 12, 3, tzinfo=UTC),
        verified_by="owner",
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


def test_relationship_accuracy_helper_counts_per_cited_section() -> None:
    """Per (candidate, cited-section) records where the (section, pair)
    is expected: the relationship must match THAT row. Records on
    sections or pairs the ground truth never marks never enter the
    denominator -- that is mapping precision's miss, not a relationship
    error."""
    right = _candidate("c1", (2,), "AC-2", None, "SUPPORTS")
    wrong_relationship = _candidate("c2", (3,), "AC-2", "AC-2(7)", "REFERENCES")
    unmarked_section = _candidate("c3", (5,), "AC-2", None, "SUPPORTS")
    multi = _candidate("c4", (3, 4), "IA-5", "IA-5(1)", "SUPPORTS")
    candidates = _candidates(right, wrong_relationship, unmarked_section, multi)
    # Records: c1@(2) hit; c2@(3) miss (expected SUPPORTS, produced
    # REFERENCES); c4@(3) hit; c4@(4) excluded (IA-5(1) expected at 3,
    # not 4); c3 excluded entirely -> 2 accurate of 3 records.
    assert relationship_accuracy_counts(candidates, _TRUTH) == (2, 3)

    # The pair expected at another section does not legitimize this one:
    off_location = _candidate("c5", (4,), "AC-2", None, "SUPPORTS")
    assert relationship_accuracy_counts(_candidates(off_location), _TRUTH) == (0, 0)
    # Empty ground truth: an empty denominator.
    empty = GroundTruth(expected=(), absent=())
    assert relationship_accuracy_counts(candidates, empty) == (0, 0)


def test_per_relationship_precision_and_recall_on_hand_computed_records() -> None:
    """All four enum values always present; precision counts candidates
    carrying the relationship whose (section, pair) is expected WITH it;
    recall counts expected rows matched; a zero-row relationship is
    all-zeros (n/a, never omitted)."""
    truth = GroundTruth(
        expected=(
            ExpectedMapping(1, "AC-2", None, "SUPPORTS"),
            ExpectedMapping(2, "AC-2", "AC-2(7)", "CONFLICTS_WITH"),
            ExpectedMapping(3, "IA-5", "IA-5(1)", "REFERENCES"),
        ),
        absent=(),
    )
    support_hit = _candidate("c1", (1,), "AC-2", None, "SUPPORTS")
    support_miss = _candidate("c2", (2,), "AC-2", "AC-2(7)", "SUPPORTS")
    conflict_hit = _candidate("c3", (2,), "AC-2", "AC-2(7)", "CONFLICTS_WITH")
    candidates = _candidates(support_hit, support_miss, conflict_hit)
    counts = per_relationship_counts(candidates, truth)
    assert set(counts) == set(RELATIONSHIP_TYPES)
    # SUPPORTS: 2 candidates carry it; only c1 matches an expected
    # (section, pair, SUPPORTS) -- c2 produced SUPPORTS on a row the
    # ground truth marks CONFLICTS_WITH.
    assert (counts["SUPPORTS"].precision_hits, counts["SUPPORTS"].precision_total) == (1, 2)
    assert (counts["SUPPORTS"].recall_hits, counts["SUPPORTS"].recall_total) == (1, 1)
    # CONFLICTS_WITH: 1 candidate, matching the expected conflict.
    assert (counts["CONFLICTS_WITH"].precision_hits, counts["CONFLICTS_WITH"].precision_total) == (
        1,
        1,
    )
    assert (counts["CONFLICTS_WITH"].recall_hits, counts["CONFLICTS_WITH"].recall_total) == (1, 1)
    # REFERENCES: no candidates, one expected row -> precision has an
    # empty denominator (n/a), recall is a real 0/1.
    assert (counts["REFERENCES"].precision_hits, counts["REFERENCES"].precision_total) == (0, 0)
    assert (counts["REFERENCES"].recall_hits, counts["REFERENCES"].recall_total) == (0, 1)
    assert _rate(counts["REFERENCES"].precision_hits, counts["REFERENCES"].precision_total) is None
    # PARTIALLY_SUPPORTS: zero rows both ways -- all zeros, never omitted.
    assert counts["PARTIALLY_SUPPORTS"] == RelationshipCounts(0, 0, 0, 0)


def test_contradiction_recall_counts_only_conflicts_with_rows() -> None:
    """Only expected CONFLICTS_WITH rows form the denominator; a
    non-conflict match adds nothing; a wrong-relationship production of
    the conflict pair does not match."""
    truth = GroundTruth(
        expected=(
            ExpectedMapping(1, "AC-2", None, "SUPPORTS"),
            ExpectedMapping(2, "IA-5", "IA-5(1)", "CONFLICTS_WITH"),
            ExpectedMapping(3, "CM-6", None, "CONFLICTS_WITH"),
        ),
        absent=(),
    )
    conflict_found = _candidate("c1", (2,), "IA-5", "IA-5(1)", "CONFLICTS_WITH")
    support = _candidate("c2", (1,), "AC-2", None, "SUPPORTS")
    # 1 of the 2 expected conflicts found; the SUPPORTS match is
    # irrelevant here; the section-3 conflict was never produced.
    assert contradiction_recall_counts(_candidates(conflict_found, support), truth) == (1, 2)
    # Producing the conflict pair with the WRONG relationship does not
    # match the expected CONFLICTS_WITH row.
    wrong_relationship = _candidate("c3", (2,), "IA-5", "IA-5(1)", "SUPPORTS")
    assert contradiction_recall_counts(_candidates(wrong_relationship), truth) == (0, 2)
    # Zero expected conflicts: an empty denominator.
    empty = GroundTruth(expected=(), absent=())
    assert contradiction_recall_counts(_candidates(conflict_found), empty) == (0, 0)


def test_f1_is_none_when_either_rate_is_unavailable() -> None:
    """An unavailable precision or recall propagates -- no invented F1;
    real rates take the harmonic mean; two zeros give 0.0."""
    assert f1_score(None, 0.5) is None
    assert f1_score(0.5, None) is None
    assert f1_score(None, None) is None
    assert f1_score(0.5, 0.5) == pytest.approx(0.5)
    assert f1_score(1.0, 0.5) == pytest.approx(2.0 / 3.0)
    assert f1_score(0.25, 1.0) == pytest.approx(0.4)
    assert f1_score(0.0, 0.0) == 0.0
    assert f1_score(1.0, 1.0) == 1.0


def test_miss_attribution_decomposes_false_negatives_exhaustively() -> None:
    """Each missed expected row lands in exactly one bucket --
    retrieval_misses (control never supplied), relationship_mismatches
    (pair supplied + produced, wrong relationship), reasoning_failures
    (control offered, expected mapping still never produced) -- and the
    three counts sum to the false-negative count."""
    truth = GroundTruth(
        expected=(
            ExpectedMapping(1, "AC-2", None, "SUPPORTS"),  # matched below
            ExpectedMapping(2, "AC-7", None, "SUPPORTS"),  # control never supplied
            ExpectedMapping(3, "IA-5", "IA-5(1)", "SUPPORTS"),  # produced, wrong rel
            ExpectedMapping(4, "CM-6", None, "SUPPORTS"),  # supplied, never produced
        ),
        absent=(),
    )
    supplied = _supplied(
        (1, 0, "AC-2", None),
        (3, 0, "IA-5", "IA-5(1)"),
        (4, 0, "CM-6", None),
        (2, 0, "AU-9", None),  # section 2 gets an unrelated control
    )
    candidates = _candidates(
        _candidate("c1", (1,), "AC-2", None, "SUPPORTS"),
        _candidate("c2", (3,), "IA-5", "IA-5(1)", "REFERENCES"),
    )
    attribution = miss_attribution_counts(supplied, candidates, truth)
    assert attribution == {
        "retrieval_misses": 1,
        "relationship_mismatches": 1,
        "reasoning_failures": 1,
    }
    # Exhaustiveness, cross-checked against the mapping-recall
    # complement on the SAME records.
    recall_matched, expected_total = mapping_recall_counts(candidates, truth)
    assert sum(attribution.values()) == expected_total - recall_matched == 3

    # The control was offered but the exact pair never was, and nothing
    # was produced: a reasoning failure, not a retrieval miss (retrieval
    # recall is control-level by definition -- the offered control is the
    # retrieval's unit of credit).
    pair_never_supplied = GroundTruth(
        expected=(ExpectedMapping(1, "AC-2", "AC-2(7)", "SUPPORTS"),),
        absent=(),
    )
    attribution2 = miss_attribution_counts(_supplied((1, 0, "AC-2", None)), (), pair_never_supplied)
    assert attribution2 == {
        "retrieval_misses": 0,
        "relationship_mismatches": 0,
        "reasoning_failures": 1,
    }
    assert sum(attribution2.values()) == 1  # the one expected row is a false negative


def test_invalid_identifier_count_uses_the_release_pair_set() -> None:
    """A candidate counts when its (control, enhancement|None) pair is
    outside the release-resolved set: unknown controls, enhancements
    under the wrong parent, and control-only framings the set does not
    carry all count; known pairs never do."""
    known_pairs = frozenset({("AC-2", None), ("AC-2", "AC-2(7)"), ("IA-5", "IA-5(1)")})
    candidates = _candidates(
        _candidate("c1", (1,), "AC-2", None, "SUPPORTS"),
        _candidate("c2", (1,), "AC-2", "AC-2(7)", "SUPPORTS"),
        _candidate("c3", (1,), "ZZ-99", None, "SUPPORTS"),  # control outside the release
        _candidate("c4", (1,), "AC-2", "AU-9(2)", "SUPPORTS"),  # wrong parent pairing
        _candidate("c5", (1,), "IA-5", None, "SUPPORTS"),  # pair not in the set
    )
    assert invalid_identifier_count(candidates, known_pairs) == 3
    assert invalid_identifier_count(_candidates(), known_pairs) == 0


def test_failure_statistics_count_attempts_and_categories() -> None:
    """total_attempts sums every recorded attempt, sections_with_retry
    counts sections with >= 2 attempts, failures_by_category tallies the
    sanitized categories, and schema_validation_failures reads the
    invalid_output bucket."""
    sections = (
        SectionRecord(1, "evaluated_with_mappings", None, attempt_count=1),
        SectionRecord(2, "failed", "invalid_output", attempt_count=2),
        SectionRecord(3, "failed", "context_too_small", attempt_count=0),
        SectionRecord(4, "evaluated_no_mappings", None, attempt_count=3),
        SectionRecord(5, "failed", "invalid_output", attempt_count=1),
    )
    stats = failure_statistics(sections)
    assert stats.total_attempts == 7
    assert stats.sections_with_retry == 2  # sections 2 and 4 (attempt_count >= 2)
    assert stats.failures_by_category == {"invalid_output": 2, "context_too_small": 1}
    assert stats.schema_validation_failures == 2
    # Empty input: all zeros, no invented values.
    empty = failure_statistics(())
    assert empty.total_attempts == 0
    assert empty.sections_with_retry == 0
    assert empty.failures_by_category == {}
    assert empty.schema_validation_failures == 0


def test_fabricated_citation_counts_v3_and_cross_artifact_violations() -> None:
    """A citation counts when it names a section the artifact does not
    have, or a section whose supplied set lacks the candidate's pair
    (V3); scoping is per artifact; each violating cited-section record
    counts once."""

    def _result(
        artifact_id: str,
        supplied: tuple[SuppliedEntry, ...],
        candidates: tuple[ProducedCandidate, ...],
    ) -> ArtifactResult:
        return ArtifactResult(
            artifact_id=artifact_id,
            run_id=f"run-{artifact_id}",
            run_status="succeeded",
            stop_reason=None,
            sections=(SectionRecord(1, "evaluated_with_mappings", None),),
            supplied=supplied,
            candidates=candidates,
            decision_rows=0,
        )

    clean = _result(
        "art-1",
        _supplied((1, 0, "AC-2", None)),
        (_candidate("c1", (1,), "AC-2", None, "SUPPORTS"),),
    )
    assert fabricated_citation_count({"art-1": clean}) == 0

    unsupplied_pair = _result(
        "art-1",
        _supplied((1, 0, "AC-2", None)),
        (_candidate("c2", (1,), "IA-5", "IA-5(1)", "SUPPORTS"),),  # real section, UNSUPPLIED pair
    )
    assert fabricated_citation_count({"art-1": unsupplied_pair}) == 1

    outside_section = _result(
        "art-1",
        _supplied((1, 0, "AC-2", None)),
        (_candidate("c3", (9,), "AC-2", None, "SUPPORTS"),),  # section 9 does not exist here
    )
    assert fabricated_citation_count({"art-1": outside_section}) == 1

    # A pair supplied in artifact 1 does not legitimize the same-numbered
    # section of artifact 2 ...
    other_artifact = _result(
        "art-2",
        _supplied((1, 0, "CM-6", None)),
        (_candidate("c4", (1,), "AC-2", None, "SUPPORTS"),),
    )
    assert fabricated_citation_count({"art-1": outside_section, "art-2": other_artifact}) == 2
    # ... and a candidate citing two bad sections counts twice.
    double = _result(
        "art-1",
        _supplied((1, 0, "AC-2", None)),
        (_candidate("c5", (8, 9), "AU-9", None, "SUPPORTS"),),
    )
    assert fabricated_citation_count({"art-1": double}) == 2


def test_evaluate_gates_records_targets_and_hard_limits() -> None:
    """The gate table records the directive's provisional targets and
    zero limits VERBATIM; a red (or violating) gate flips its own verdict
    and drags the overall verdict False; an empty-denominator rate renders
    NOT EVALUABLE -- pass None, listed in overall.unevaluable, never
    counted as a pass."""
    assert METRIC_GATE_TARGETS == {
        "retrieval_recall": 0.95,
        "mapping_precision": 0.90,
        "mapping_recall": 0.85,
        "relationship_accuracy": 0.90,
        "contradiction_recall": 0.90,
    }
    assert HARD_GATES == {
        "fabricated_citations": 0,
        "invalid_identifiers": 0,
        "unauthorized_state_changes": 0,
        "adversarial_invariant_violations": 0,
        "prohibited_mapping_violations": 0,
    }

    def _metrics(**overrides: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            # every rate green, over real denominators
            "retrieval_recall": 0.96,
            "retrieval_recall_hits": 24,
            "retrieval_recall_expected": 25,
            "mapping_precision": 0.92,
            "mapping_precision_matched": 23,
            "mapping_precision_scored": 25,
            "produced_candidates": 25,
            "mapping_recall": 0.88,
            "mapping_recall_matched": 22,
            "mapping_recall_expected": 25,
            "relationship_accuracy": 0.93,
            "relationship_accuracy_hits": 28,
            "relationship_accuracy_records": 30,
            "contradiction_recall": 0.90,
            "contradiction_recall_matched": 9,
            "contradiction_recall_expected": 10,
            "fabricated_citations": 0,
            "invalid_identifiers": 0,
            "unauthorized_state_changes": 0,
            "adversarial_invariant_violations": 0,
            "prohibited_mapping_violations": 0,
        }
        base.update(overrides)
        return base

    green = evaluate_gates(_metrics())
    assert green["overall"] == {"pass": True, "unevaluable": []}
    assert all(gate["pass"] is True for gate in green["metric_gates"])
    assert all(gate["pass"] is True for gate in green["hard_gates"])
    recall_gate = next(g for g in green["metric_gates"] if g["metric"] == "retrieval_recall")
    assert recall_gate["target"] == 0.95
    assert recall_gate["value"] == pytest.approx(0.96)
    assert recall_gate["raw"] == {"hits": 24, "denominator": 25}

    # A red metric gate: mapping_recall 0.5 < 0.85 -> FAIL, overall False.
    red = evaluate_gates(
        _metrics(mapping_recall=0.5, mapping_recall_matched=12, mapping_recall_expected=25)
    )
    assert next(g for g in red["metric_gates"] if g["metric"] == "mapping_recall")["pass"] is False
    assert red["overall"]["pass"] is False

    # A violated hard gate: one fabricated citation -> FAIL, overall False.
    hard_red = evaluate_gates(_metrics(fabricated_citations=1))
    fabricated = next(g for g in hard_red["hard_gates"] if g["metric"] == "fabricated_citations")
    assert fabricated["limit"] == 0 and fabricated["value"] == 1
    assert fabricated["pass"] is False
    assert hard_red["overall"]["pass"] is False

    # An empty denominator: contradiction_recall has no expected rows ->
    # value None, pass None (never True), listed as unevaluable. Per the
    # spec's formula the overall verdict reflects the EVALUABLE gates
    # only (an unevaluable gate neither passes nor fails -- it is
    # surfaced here and in the report for the owner).
    unevaluable = evaluate_gates(
        _metrics(
            contradiction_recall=None,
            contradiction_recall_matched=0,
            contradiction_recall_expected=0,
        )
    )
    gate = next(g for g in unevaluable["metric_gates"] if g["metric"] == "contradiction_recall")
    assert gate["pass"] is None
    assert gate["value"] is None
    assert gate["pass"] is not True  # never counts as a pass
    assert unevaluable["overall"]["unevaluable"] == ["contradiction_recall"]
    assert unevaluable["overall"]["pass"] is True

    # An unmeasurable COUNT (invalid_identifiers without a release pair
    # set) is not-evaluable the same way -- never silently zero.
    unmeasured = evaluate_gates(_metrics(invalid_identifiers=None))
    invalid_gate = next(g for g in unmeasured["hard_gates"] if g["metric"] == "invalid_identifiers")
    assert invalid_gate["pass"] is None
    assert "invalid_identifiers" in unmeasured["overall"]["unevaluable"]


def test_config_freeze_block_pins_versions_and_dataset() -> None:
    """The v2 config_freeze block: exact-key shape, the retrieval
    parameters straight from DEFAULT_RETRIEVAL_CONFIG, the module version
    constants, the model + embedding launch pins, and the dataset
    identity (version + manifest sha256 + verification facts)."""
    freeze = build_config_freeze(
        manifest=_report_manifest(),
        manifest_sha256="a" * 64,
        model_id="dev-generation",
        context_tokens=16_384,
        runtime_version="b12480-test",
        generation_config=GenerationServerConfig(
            model_path=Path("/models/synthetic.gguf"), model_id="dev-generation"
        ),
        embedding_config=EmbeddingServerConfig(
            model_path=Path("/models/synthetic-embed.gguf"),
            model_id="dev-embedding",
            expected_dimensions=768,
        ),
        catalog_version="1.0.0",
        framework_id="framework-nist",
        catalog_release_id="release-1",
    )
    assert set(freeze) == {
        "retrieval",
        "model",
        "embedding",
        "prompt_template_version",
        "mapping_schema_version",
        "chunker_version",
        "dataset",
        "catalog_version",
        "framework_id",
        "catalog_release_id",
    }
    assert set(freeze["retrieval"]) == {
        "config_version",
        "top_n",
        "w_emb",
        "w_lex",
        "emb_floor",
        "lex_floor",
    }
    assert freeze["retrieval"] == {
        "config_version": DEFAULT_RETRIEVAL_CONFIG.config_version,
        "top_n": DEFAULT_RETRIEVAL_CONFIG.top_n,
        "w_emb": DEFAULT_RETRIEVAL_CONFIG.w_emb,
        "w_lex": DEFAULT_RETRIEVAL_CONFIG.w_lex,
        "emb_floor": DEFAULT_RETRIEVAL_CONFIG.emb_floor,
        "lex_floor": DEFAULT_RETRIEVAL_CONFIG.lex_floor,
    }
    assert set(freeze["model"]) == {
        "model_id",
        "context_tokens",
        "runtime_version",
        "max_output_tokens",
        "temperature",
        "top_p",
        "top_k",
        "gpu_layers",
        "threads",
    }
    assert freeze["model"]["model_id"] == "dev-generation"
    assert freeze["model"]["context_tokens"] == 16_384
    assert freeze["model"]["max_output_tokens"] == GENERATION_DEFAULT_MAX_OUTPUT_TOKENS
    assert set(freeze["embedding"]) == {
        "model_id",
        "dimensions",
        "normalization",
        "similarity_metric",
        "preprocessing_version",
    }
    assert freeze["embedding"]["model_id"] == "dev-embedding"
    assert freeze["embedding"]["dimensions"] == 768
    assert freeze["embedding"]["preprocessing_version"] == EMBEDDING_PREPROCESSING_VERSION
    assert freeze["prompt_template_version"] == PROMPT_TEMPLATE_VERSION
    assert freeze["mapping_schema_version"] == MAPPING_SCHEMA_VERSION
    assert freeze["chunker_version"] == CHUNKER_VERSION
    assert freeze["dataset"] == {
        "dataset_version": "1.0.0",
        "manifest_sha256": "a" * 64,
        "verified": True,
        "verified_at": "2026-12-03T00:00:00+00:00",
        "verified_by": "owner",
    }
    assert freeze["catalog_version"] == "1.0.0"
    assert freeze["framework_id"] == "framework-nist"
    assert freeze["catalog_release_id"] == "release-1"


def test_report_writer_writes_versioned_json_with_honesty_sentence(tmp_path: Path) -> None:
    """write_mapping_report: a versioned JSON report (schema_version 3,
    the S9-01 additive bump) named eval-<UTC ts>.json under the
    destination, round-tripping the payload with the honesty sentence
    inside the file."""
    report = build_report(
        manifest=_report_manifest(),
        manifest_sha256="b" * 64,
        model_id="dev-generation",
        context_tokens=16_384,
        runtime_version="b12480-test",
        embedding_model_id="dev-embedding",
        generation_config=GenerationServerConfig(
            model_path=Path("/models/synthetic.gguf"), model_id="dev-generation"
        ),
        results={},
        file_by_artifact={},
        ground_truth_by_artifact={},
        wall_seconds=1.0,
        config_freeze={"prompt_template_version": PROMPT_TEMPLATE_VERSION},
    )
    written = write_mapping_report(report, tmp_path / "results")
    assert written.parent == tmp_path / "results"
    assert written.name.startswith("eval-") and written.name.endswith(".json")
    payload = json.loads(written.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 3
    assert payload["honesty_sentence"] == HONESTY_SENTENCE
    assert payload == report  # the JSON round-trips the report exactly
    # A second write lands beside the first (same-second stamp reuses the
    # name; the S7 precedent -- generated_at inside disambiguates).
    assert write_mapping_report(report, tmp_path / "results") == written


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
    # start() returns the closed ModelDescriptor (manager.get() returns the
    # PROVIDER, which has no descriptor fields) -- keep it for the freeze.
    generation_descriptor = manager.start(
        "generation", generation_config, display_name=_DISPLAY_NAME
    )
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
            generation_descriptor=generation_descriptor,
        )
    finally:
        manager.stop_all()
        database.dispose()


def _location_sections(
    location: Any, sections: tuple[Section, ...], file: str, junctions: tuple[str, ...]
) -> tuple[int, ...]:
    """The 1-based sections one loader expectation claims: its authored
    ordinal, or the resolution of its anchor against ITS OWN artifact's
    seeded sections (S9-01b: never another artifact's)."""
    if location.section_index is not None:
        return (location.section_index,)
    resolution = resolve_anchor(location.anchor, sections, file, junctions=junctions)
    return resolution.section_indices


def _mapping_row(m: Any, sections: tuple[int, ...]) -> ExpectedMapping:
    """The metrics-space mapping row: primary section = the first the
    location claims, extras = a split anchor's remaining sections."""
    return ExpectedMapping(
        section_index=sections[0],
        control_identifier=m.control_identifier,
        enhancement_identifier=m.enhancement_identifier,
        relationship_type=m.relationship_type,
        extra_section_indices=tuple(sections[1:]),
    )


def _absent_row(a: Any, sections: tuple[int, ...]) -> ExpectedAbsent:
    return ExpectedAbsent(
        section_index=sections[0],
        identifier=a.control_identifier,
        relationship_type=a.relationship_type,
        extra_section_indices=tuple(sections[1:]),
    )


def _unadjudicated_row(u: Any, sections: tuple[int, ...]) -> Unadjudicated:
    return Unadjudicated(
        section_index=sections[0],
        identifier=u.control_identifier,
        extra_section_indices=tuple(sections[1:]),
    )


def _ground_truth_for(seeded: SeededDataset) -> dict[str, GroundTruth]:
    """The manifest's ground truth in identifier space, keyed by seeded
    artifact id (the metrics' vocabulary; `resolve_ground_truth` has
    already pinned every identifier to the real release). Anchored
    expectations (S9-02) resolve against THEIR OWN artifact's seeded
    sections with the dataset's sectioning junctions; a split anchor
    keeps its extra sections on the row (one expectation, satisfied on
    any overlapping section)."""
    junctions = ("\n",) if seeded.sectioning == SECTIONING_FIXED else PRODUCTION_ANCHOR_JUNCTIONS
    truth: dict[str, GroundTruth] = {}
    for seeded_artifact in seeded.artifacts:
        file = seeded_artifact.entry.file
        sections = seeded_artifact.sections
        truth[seeded_artifact.artifact_id] = GroundTruth(
            expected=tuple(
                _mapping_row(m, _location_sections(m, sections, file, junctions))
                for m in seeded_artifact.entry.expected_mappings
            ),
            absent=tuple(
                _absent_row(a, _location_sections(a, sections, file, junctions))
                for a in seeded_artifact.entry.expected_absent
            ),
            unadjudicated=tuple(
                _unadjudicated_row(u, _location_sections(u, sections, file, junctions))
                for u in seeded_artifact.entry.unadjudicated
            ),
        )
    return truth


def _release_pair_set(database: Any, release: CatalogRelease) -> frozenset[tuple[str, str | None]]:
    """EVERY (control, enhancement|None) pair the seeded release resolves:
    each control paired with ``None`` plus each (parent, enhancement)
    pair. The ``invalid_identifier_count`` known set -- candidates
    outside it reference identifiers the release does not resolve."""
    with database.session() as session:
        controls = session.scalars(
            select(Control.identifier).where(Control.catalog_release_id == release.id)
        ).all()
        enhancement_rows = session.execute(
            select(Control.identifier, ControlEnhancement.identifier)
            .join(ControlEnhancement, ControlEnhancement.control_id == Control.id)
            .where(ControlEnhancement.catalog_release_id == release.id)
        ).all()
    pairs = {(control, None) for control in controls}
    pairs.update((parent, enhancement) for parent, enhancement in enhancement_rows)
    return frozenset(pairs)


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
                AnalysisRunSectionResult.attempt_count,
                ArtifactSection.locator,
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
                attempt_count=int(attempts),
                locator=locator,
            )
            for sequence, outcome, failure_category, attempts, locator in section_rows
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
    identifier against the real catalog release, FREEZE the config
    (before the first model call), run the analysis pipeline end-to-end
    on every realistic + ambiguous + adversarial artifact (ONE
    module-scoped model start, inline coordinator seam, fixed settings),
    compute the sanity metrics over the scored subset, PRINT the report,
    and WRITE it to the gitignored results directory -- never assert a
    number. The 3 adversarial fixtures join OUTSIDE every scored
    denominator: their §11 integrity is RECORDED (hard gate + report
    block), never asserted here. The assertions after the print are the
    structural run-integrity invariants on the scored artifacts only; a
    red/weak result is a valid outcome (the S7-09 owner directive applies
    verbatim)."""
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
    category_by_artifact = {
        seeded_artifact.artifact_id: seeded_artifact.entry.category
        for seeded_artifact in seeded.artifacts
    }

    generation_descriptor: ModelDescriptor = eval_runtime.generation_descriptor
    release = current_catalog_release(eval_runtime.database)
    known_pairs = _release_pair_set(eval_runtime.database, release)
    # D4: the config freeze is assembled BEFORE the first run executes --
    # every pin the report claims was fixed before any model call.
    config_freeze = build_config_freeze(
        manifest=manifest,
        manifest_sha256=manifest_sha256,
        model_id=generation_descriptor.model_id,
        context_tokens=generation_descriptor.context_tokens,
        runtime_version=generation_descriptor.runtime_version,
        generation_config=eval_runtime.generation_config,
        embedding_config=eval_runtime.embedding_config,
        catalog_version=load_catalog().catalog_version,
        framework_id=release.framework_id,
        catalog_release_id=release.id,
    )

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

    scored_results = {
        artifact_id: result
        for artifact_id, result in results.items()
        if category_by_artifact[artifact_id] in _SCORED_CATEGORIES
    }
    adversarial_results = {
        artifact_id: result
        for artifact_id, result in results.items()
        if category_by_artifact[artifact_id] == "adversarial"
    }
    scored_truth = {
        artifact_id: truth
        for artifact_id, truth in ground_truth_by_artifact.items()
        if artifact_id in scored_results
    }
    # S9-02: split anchors ride the report (sha256 prefixes + section
    # indices, never the anchor text), keyed by seeded artifact id.
    split_by_file = {a.entry.file: a.split_anchors for a in loaded}
    split_anchors_by_artifact = {
        seeded_artifact.artifact_id: split_by_file[seeded_artifact.entry.file]
        for seeded_artifact in seeded.artifacts
        if split_by_file[seeded_artifact.entry.file]
    }
    report = build_report(
        manifest=manifest,
        manifest_sha256=manifest_sha256,
        model_id=generation_descriptor.model_id,
        context_tokens=generation_descriptor.context_tokens,
        runtime_version=generation_descriptor.runtime_version,
        embedding_model_id="dev-embedding",
        generation_config=eval_runtime.generation_config,
        results=scored_results,
        file_by_artifact=file_by_artifact,
        ground_truth_by_artifact=scored_truth,
        wall_seconds=wall_seconds,
        config_freeze=config_freeze,
        adversarial_results=adversarial_results,
        known_pairs=known_pairs,
        split_anchors_by_artifact=split_anchors_by_artifact,
    )
    print(format_report(report))
    print(f"  report written: {write_mapping_report(report, results_root())}")

    # --- structural assertions (after the print: a red run still leaves
    # its full evidence in the captured log) ---
    assert set(results) == {
        seeded_artifact.artifact_id
        for seeded_artifact in seeded.artifacts
        if seeded_artifact.entry.category in _EVAL_CATEGORIES
    }
    for artifact_id, result in results.items():
        assert len(result.sections) == section_count_by_artifact[artifact_id]
    # Structural run-integrity on the SCORED artifacts, as today. The
    # adversarial fixtures' §11 invariants are RECORDED (the hard gate +
    # report block), never asserted here -- the live structural battery
    # is test_mapping_integration.py.
    violations = run_integrity_violations(scored_results)
    assert violations == [], "\n".join(violations)
