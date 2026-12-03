"""Read queries behind the mapping-review routes (S8_SPEC §8 rows 6-10).

S8-05's `service.py` owns the route ACTIONS (the §7.2-§7.5 writes); this
module owns the route READS the §8 table adds for candidates, citations
and coverage signals (D-019). Pure reads on the caller's session — the
caller owns the transaction scope and the HTTP error mapping (the
`framework_text.py` pattern): nothing here raises, an absent row comes
back as `None` / an empty list, and no fixed error texts live here.

Every query is scoped through the artifact → assessment chain (T-16): a
candidate belongs to this assessment's coverage/list answers only when
its artifact's `assessment_id` matches — an artifact of another
assessment is indistinguishable from an unknown one.

Current-decision derivation (D-024): the current status is the
max-`revision` `AnalystDecision` row, never max-`decided_at`; a
candidate with no decision row is `needs_review` by definition and
reads as `current_decision=None` here (the route layer renders the
§7.5 default).

Coverage target universe (§8.1): every control + enhancement row of the
assessment's PINNED catalog release. A candidate pointing outside that
release (framework-legal — the 0009 trigger matches frameworks, not
releases) pairs with no target row and is represented nowhere: the
universe is the release, per the spec's "over the assessment's framework
release".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from controlgauge_service.db.models import (
    DECISION_STATUSES,
    RELATIONSHIP_TYPES,
    AnalysisRun,
    AnalysisRunSectionResult,
    AnalysisRunSectionTarget,
    AnalystDecision,
    Artifact,
    ArtifactSection,
    Assessment,
    Control,
    ControlEnhancement,
    MappingCandidate,
    MappingCandidateSection,
)

__all__ = [
    "CandidateRead",
    "CitationRead",
    "CoverageTargetRead",
    "CurrentDecisionRead",
    "candidate_citations",
    "coverage_signals",
    "get_candidate",
    "list_assessment_candidates",
]

#: §8.1's `analysis_incomplete` outcomes: a section still being worked —
#: or failed — makes every target it had supplied "analysis incomplete".
#: The §3.3 outcome vocabulary's subset the spec names.
_INCOMPLETE_SECTION_OUTCOMES = ("pending", "running", "failed")

#: Single-sourced vocabulary names (never a second copy — models.py is
#: the source, the DB CHECKs and the TS unions mirror it).
_APPROVED, _REJECTED, _NEEDS_REVIEW = DECISION_STATUSES
_SUPPORTS, _PARTIALLY_SUPPORTS, _REFERENCES, _CONFLICTS_WITH = RELATIONSHIP_TYPES


@dataclass(frozen=True)
class CurrentDecisionRead:
    """The max-revision decision row's review fields (§7.5)."""

    status: str
    revision: int
    decided_at: datetime


@dataclass(frozen=True)
class CandidateRead:
    """One candidate with its derived review state — the exact
    `MappingCandidateOut` key set (§8; the route converts 1:1)."""

    id: str
    artifact_id: str
    analysis_run_id: str | None
    source: str
    control_id: str
    control_identifier: str
    control_title: str
    enhancement_id: str | None
    enhancement_identifier: str | None
    relationship_type: str
    confidence: float | None
    reasoning_summary: str | None
    retrieval_method: str | None
    created_at: datetime
    current_decision: CurrentDecisionRead | None
    run_status: str | None
    run_superseded: bool


@dataclass(frozen=True)
class CitationRead:
    """One cited section: the detail route's `citations` entries
    (Tension A resolution), locator resolved from the immutable section
    row at read time, ordered by `sequence_index` then section id."""

    artifact_section_id: str
    locator: str


@dataclass(frozen=True)
class CoverageTargetRead:
    """One target's six independent D-019 signals — the exact
    `CoverageSignalsOut` key set (§8.1). Coexistence is the point: the
    booleans are computed independently and never collapsed."""

    control_id: str
    control_identifier: str
    enhancement_id: str | None
    enhancement_identifier: str | None
    support_present: bool
    partial_support_present: bool
    confirmed_conflict: bool
    references_only: bool
    review_pending: bool
    analysis_incomplete: bool


def _current_decision_subquery() -> Any:
    """Per-candidate max revision (0-row candidates simply never match
    the outer joins below). Built per call — a cheap immutable construct
    that keeps this module import-order-free."""
    return (
        select(
            AnalystDecision.mapping_candidate_id.label("mapping_candidate_id"),
            func.max(AnalystDecision.revision).label("max_revision"),
        )
        .group_by(AnalystDecision.mapping_candidate_id)
        .subquery()
    )


def _candidate_statement(assessment_id: str, artifact_id: str | None) -> Any:
    """The shared candidate read: target identifiers/titles from the
    immutable catalog rows, run status + supersession from the run, and
    the current decision via the max-revision join. List order is the
    S8-06 runs-list precedent: `created_at DESC, id ASC` (the UI applies
    its own §9.3 sort on top)."""
    max_revision = _current_decision_subquery()
    statement = (
        select(
            MappingCandidate,
            Control.identifier.label("control_identifier"),
            Control.title.label("control_title"),
            ControlEnhancement.identifier.label("enhancement_identifier"),
            AnalysisRun.status.label("run_status"),
            AnalysisRun.superseded_by_analysis_run_id.label("run_superseded_by"),
            AnalystDecision.status.label("decision_status"),
            AnalystDecision.revision.label("decision_revision"),
            AnalystDecision.decided_at.label("decision_decided_at"),
        )
        .join(Control, Control.id == MappingCandidate.control_id)
        .join(
            ControlEnhancement,
            ControlEnhancement.id == MappingCandidate.enhancement_id,
            isouter=True,
        )
        .join(AnalysisRun, AnalysisRun.id == MappingCandidate.analysis_run_id, isouter=True)
        .join(
            max_revision,
            max_revision.c.mapping_candidate_id == MappingCandidate.id,
            isouter=True,
        )
        .join(
            AnalystDecision,
            and_(
                AnalystDecision.mapping_candidate_id == MappingCandidate.id,
                AnalystDecision.revision == max_revision.c.max_revision,
            ),
            isouter=True,
        )
        .join(Artifact, Artifact.id == MappingCandidate.artifact_id)
        .where(Artifact.assessment_id == assessment_id)
    )
    if artifact_id is not None:
        statement = statement.where(MappingCandidate.artifact_id == artifact_id)
    return statement.order_by(MappingCandidate.created_at.desc(), MappingCandidate.id.asc())


def _candidate_read(row: Any) -> CandidateRead:
    """One joined row → the read shape. The current-decision columns are
    all-or-nothing (NOT NULL columns of one `analyst_decision` row, or
    all NULL from the outer join). `run_superseded` is the D-021 pointer
    test; an `analyst_manual` row (no run) reads as not superseded."""
    (
        candidate,
        control_identifier,
        control_title,
        enhancement_identifier,
        run_status,
        run_superseded_by,
        decision_status,
        decision_revision,
        decision_decided_at,
    ) = row
    current = None
    if (
        decision_status is not None
        and decision_revision is not None
        and decision_decided_at is not None
    ):
        current = CurrentDecisionRead(
            status=decision_status,
            revision=int(decision_revision),
            decided_at=decision_decided_at,
        )
    return CandidateRead(
        id=candidate.id,
        artifact_id=candidate.artifact_id,
        analysis_run_id=candidate.analysis_run_id,
        source=candidate.source,
        control_id=candidate.control_id,
        control_identifier=control_identifier,
        control_title=control_title,
        enhancement_id=candidate.enhancement_id,
        enhancement_identifier=enhancement_identifier,
        relationship_type=candidate.relationship_type,
        confidence=candidate.confidence,
        reasoning_summary=candidate.reasoning_summary,
        retrieval_method=candidate.retrieval_method,
        created_at=candidate.created_at,
        current_decision=current,
        run_status=run_status,
        run_superseded=run_superseded_by is not None,
    )


def list_assessment_candidates(
    session: Session, assessment: Assessment, artifact_id: str | None = None
) -> list[CandidateRead]:
    """Candidates across the assessment (T-16 scoped), optionally filtered
    to one artifact — which the route has already proven belongs to THIS
    assessment. Ordered `created_at DESC, id ASC`."""
    rows = session.execute(_candidate_statement(assessment.id, artifact_id)).all()
    return [_candidate_read(row) for row in rows]


def get_candidate(session: Session, candidate_id: str) -> CandidateRead | None:
    """One candidate's read shape, or `None` when unknown (the route
    raises the 404). A candidate id is globally unique, so the lookup is
    keyed on the id alone — no assessment scope to join through."""
    max_revision = _current_decision_subquery()
    statement = (
        select(
            MappingCandidate,
            Control.identifier.label("control_identifier"),
            Control.title.label("control_title"),
            ControlEnhancement.identifier.label("enhancement_identifier"),
            AnalysisRun.status.label("run_status"),
            AnalysisRun.superseded_by_analysis_run_id.label("run_superseded_by"),
            AnalystDecision.status.label("decision_status"),
            AnalystDecision.revision.label("decision_revision"),
            AnalystDecision.decided_at.label("decision_decided_at"),
        )
        .join(Control, Control.id == MappingCandidate.control_id)
        .join(
            ControlEnhancement,
            ControlEnhancement.id == MappingCandidate.enhancement_id,
            isouter=True,
        )
        .join(AnalysisRun, AnalysisRun.id == MappingCandidate.analysis_run_id, isouter=True)
        .join(
            max_revision,
            max_revision.c.mapping_candidate_id == MappingCandidate.id,
            isouter=True,
        )
        .join(
            AnalystDecision,
            and_(
                AnalystDecision.mapping_candidate_id == MappingCandidate.id,
                AnalystDecision.revision == max_revision.c.max_revision,
            ),
            isouter=True,
        )
        .where(MappingCandidate.id == candidate_id)
    )
    row = session.execute(statement).first()
    return None if row is None else _candidate_read(row)


def candidate_citations(session: Session, candidate_id: str) -> list[CitationRead]:
    """The detail route's `citations` (Tension A): the cited sections with
    their locators resolved from the immutable `artifact_section` rows,
    ordered by `sequence_index` then `artifact_section_id` — never uuid4
    order. The RESTRICT FK guarantees the join, so both fields are
    non-optional."""
    rows = session.execute(
        select(
            MappingCandidateSection.artifact_section_id,
            ArtifactSection.locator,
        )
        .join(ArtifactSection, ArtifactSection.id == MappingCandidateSection.artifact_section_id)
        .where(MappingCandidateSection.mapping_candidate_id == candidate_id)
        .order_by(ArtifactSection.sequence_index, ArtifactSection.id)
    ).all()
    return [
        CitationRead(artifact_section_id=section_id, locator=locator)
        for section_id, locator in rows
    ]


def _per_target_current_states(
    session: Session, assessment_id: str
) -> dict[tuple[str, str | None], list[tuple[str, str | None]]]:
    """Every assessment-scoped candidate's target pair → its current
    decision state, as `(relationship_type, current_status)` pairs where
    the status is `None` when no decision row exists (the §7.5
    `needs_review`-by-definition case)."""
    max_revision = _current_decision_subquery()
    rows = session.execute(
        select(
            MappingCandidate.control_id,
            MappingCandidate.enhancement_id,
            MappingCandidate.relationship_type,
            AnalystDecision.status.label("decision_status"),
        )
        .join(
            max_revision,
            max_revision.c.mapping_candidate_id == MappingCandidate.id,
            isouter=True,
        )
        .join(
            AnalystDecision,
            and_(
                AnalystDecision.mapping_candidate_id == MappingCandidate.id,
                AnalystDecision.revision == max_revision.c.max_revision,
            ),
            isouter=True,
        )
        .join(Artifact, Artifact.id == MappingCandidate.artifact_id)
        .where(Artifact.assessment_id == assessment_id)
    ).all()
    states: dict[tuple[str, str | None], list[tuple[str, str | None]]] = {}
    for control_id, enhancement_id, relationship_type, decision_status in rows:
        states.setdefault((control_id, enhancement_id), []).append(
            (relationship_type, decision_status)
        )
    return states


def _incomplete_targets(session: Session, assessment_id: str) -> set[tuple[str, str | None]]:
    """The target pairs some (run, section) of THIS assessment supplied
    (§3.3 rows) while that section's outcome is still `pending`/`running`
    — or `failed` (§8.1). Runs are scoped through the run's artifact →
    assessment chain like every other read."""
    rows = session.execute(
        select(
            AnalysisRunSectionTarget.control_id,
            AnalysisRunSectionTarget.enhancement_id,
        )
        .join(AnalysisRun, AnalysisRun.id == AnalysisRunSectionTarget.analysis_run_id)
        .join(
            AnalysisRunSectionResult,
            and_(
                AnalysisRunSectionResult.analysis_run_id
                == AnalysisRunSectionTarget.analysis_run_id,
                AnalysisRunSectionResult.artifact_section_id
                == AnalysisRunSectionTarget.artifact_section_id,
            ),
        )
        .join(Artifact, Artifact.id == AnalysisRun.artifact_id)
        .where(
            Artifact.assessment_id == assessment_id,
            AnalysisRunSectionResult.outcome.in_(_INCOMPLETE_SECTION_OUTCOMES),
        )
    ).all()
    return {(control_id, enhancement_id) for control_id, enhancement_id in rows}


def _signal_row(
    control: Control,
    enhancement: ControlEnhancement | None,
    states: dict[tuple[str, str | None], list[tuple[str, str | None]]],
    incomplete: set[tuple[str, str | None]],
) -> CoverageTargetRead:
    """One target's six independent booleans (§8.1, factual only):
    approved-counting per relationship, `references_only` suppressed by
    any of the three stronger signals, `review_pending` from current
    `needs_review` states INCLUDING the no-decision default, and
    `analysis_incomplete` from the supplied-target audit rows. Signals
    coexist; nothing is collapsed; no sufficiency verdict exists."""
    key = (control.id, None if enhancement is None else enhancement.id)
    target_states = states.get(key, [])
    approved_relationships = {
        relationship_type
        for relationship_type, decision_status in target_states
        if decision_status == _APPROVED
    }
    support = _SUPPORTS in approved_relationships
    partial = _PARTIALLY_SUPPORTS in approved_relationships
    conflict = _CONFLICTS_WITH in approved_relationships
    references = _REFERENCES in approved_relationships and not (support or partial or conflict)
    review_pending = any(
        decision_status is None or decision_status == _NEEDS_REVIEW
        for _, decision_status in target_states
    )
    return CoverageTargetRead(
        control_id=control.id,
        control_identifier=control.identifier,
        enhancement_id=None if enhancement is None else enhancement.id,
        enhancement_identifier=None if enhancement is None else enhancement.identifier,
        support_present=support,
        partial_support_present=partial,
        confirmed_conflict=conflict,
        references_only=references,
        review_pending=review_pending,
        analysis_incomplete=key in incomplete,
    )


def coverage_signals(session: Session, assessment: Assessment) -> list[CoverageTargetRead]:
    """The six D-019 signals per target over the assessment's pinned
    release. Row order is the framework-text snapshot's convention:
    controls by `(position, id)`, each control followed by its own
    enhancements by `(position, id)`. An assessment with no pinned
    release has an empty target universe — a fact, answered as an empty
    list (the route's 404 is only for an unknown assessment)."""
    release_id = assessment.catalog_release_id
    if release_id is None:
        return []
    controls = list(
        session.scalars(
            select(Control)
            .where(Control.catalog_release_id == release_id)
            .order_by(Control.position, Control.id)
        ).all()
    )
    enhancements = list(
        session.scalars(
            select(ControlEnhancement)
            .where(ControlEnhancement.catalog_release_id == release_id)
            .order_by(ControlEnhancement.position, ControlEnhancement.id)
        ).all()
    )
    by_control: dict[str, list[ControlEnhancement]] = {}
    for enhancement in enhancements:
        by_control.setdefault(enhancement.control_id, []).append(enhancement)
    states = _per_target_current_states(session, assessment.id)
    incomplete = _incomplete_targets(session, assessment.id)
    targets: list[CoverageTargetRead] = []
    for control in controls:
        targets.append(_signal_row(control, None, states, incomplete))
        for enhancement in by_control.get(control.id, []):
            targets.append(_signal_row(control, enhancement, states, incomplete))
    return targets
