"""Mapping-review routes: candidates, decisions, coverage (S8_SPEC §8
rows 6-10, §7.5, §8.1).

    GET  /assessments/{assessment_id}/mapping-candidates   candidates across
                                                           the assessment
                                                           (filter: artifact_id)
    GET  /mapping-candidates/{candidate_id}                one candidate plus
                                                           its cited sections
    POST /mapping-candidates/{candidate_id}/decisions      §7.5 optimistic-
                                                           concurrency write
    GET  /mapping-candidates/{candidate_id}/decisions      append-only history,
                                                           revision DESC
    GET  /assessments/{assessment_id}/coverage-signals     the six D-019
                                                           signals per target

Choices the spec leaves open, pinned here (the batch's documented
deviations):

- POST decisions answers **200 with the created `AnalystDecisionOut`** —
  the S7 sync-write precedent (POST/PATCH classification return the Out
  model with the default 200; only §2.2's async run create earned 202).
  The body is the created row, revision = previous max + 1.
- Every list answer is one closed object, never a bare array (the S7
  history + S8-06 list envelope precedents): `{"assessment_id",
  "candidates"}`, `{"mapping_candidate_id", "decisions"}` and
  `{"assessment_id", "targets"}`.
- Candidate list order: `created_at DESC, id ASC` (the S8-06 runs-list
  precedent; the UI applies its own §9.3 sort on top). Citations order:
  the cited section's `sequence_index`, tiebreak `artifact_section_id` —
  never uuid4 order. History order: `revision DESC` (§7.5 — never
  `decided_at`, which is descriptive audit metadata only, D-024).
- Coverage target universe (§8.1): every control + enhancement row of
  the assessment's PINNED release (`assessment.catalog_release_id`),
  ordered controls by `(position, id)`, each control followed by its own
  enhancements by `(position, id)` (the framework-text snapshot's
  convention). An assessment with no pinned release has an empty
  universe — a fact, answered 200 with an empty list; the 404 is only
  for an unknown assessment. A candidate pointing outside the pinned
  release (framework-legal — the 0009 trigger matches frameworks, not
  releases) pairs with no target row and is represented nowhere.
- The `artifact_id` filter is validated canonical and must exist AND
  belong to THIS assessment (T-16): any other value is the same
  `artifact_not_found` 404 — an artifact of another assessment is
  indistinguishable from an unknown one.
- The 409 conflict body names the rule and the current revision (§7.5).
  The revision is re-read AFTER the failed write: decisions are
  append-only max+1, so the reported value can only be current-or-newer,
  never stale-lower. No other writer's content (status, notes) is echoed.

The decision write wraps the landed `AnalysisRunService.record_decision`
(ONE `BEGIN IMMEDIATE` inside; the service raises the fixed codes) and
shares its deps with the S8-06 write routes — without a wired
coordinator both decision routes answer 503 `analysis_unavailable`,
while the candidate/coverage reads never touch it and always answer.
Canonical-UUID shape checks precede every semantic answer (the S7
`correct` guard-order lesson). Nothing from a request, the evidence, or
a model is echoed in an error (T-10); this module logs nothing.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..analysis import AnalysisCoordinator, AnalysisRunService
from ..analysis.errors import AnalysisGuardError
from ..analysis.queries import (
    CandidateRead,
    CoverageTargetRead,
    candidate_citations,
    coverage_signals,
    get_candidate,
    list_assessment_candidates,
)
from ..db import Database
from ..db.models import DECISION_NOTES_MAX, AnalystDecision, Artifact, Assessment
from ..model_runtime.manager import ModelRuntimeManager
from .deps import get_analysis_coordinator, get_database, get_model_runtime
from .errors import ApiError

router = APIRouter()

#: The §8 fixed texts. `assessment_not_found` mirrors the Sprint 2
#: assessments router's wording; the candidate/conflict codes map the
#: `AnalysisGuardError` codes the landed service raises (the S7/S8-06
#: `_GUARD_ERRORS` pattern — the lookup is total for every code the
#: decision write can raise).
_GUARD_ERRORS: dict[str, ApiError] = {
    "assessment_not_found": ApiError(404, "assessment_not_found", "The assessment was not found."),
    "candidate_not_found": ApiError(
        404, "candidate_not_found", "The mapping candidate was not found."
    ),
    "artifact_not_found": ApiError(404, "artifact_not_found", "The artifact was not found."),
    # `decision_revision_conflict` is deliberately absent: its 409 body
    # carries the templated `_CONFLICT_MESSAGE` (rule + current revision,
    # §7.5), built in `_conflict_error` — never a single fixed text.
}

#: §7.5: the conflict body "names the rule and the current revision".
#: The revision is formatted in (server-side counter, never request or
#: evidence content — T-10-safe); the rule is the sentence itself.
_CONFLICT_MESSAGE = (
    "This mapping changed since you loaded it (current revision {revision}); "
    "refetch and try again."
)


def _canonical(value: str, error: ApiError) -> str:
    try:
        canonical = str(uuid.UUID(value))
    except ValueError:
        raise error from None
    if canonical != value:
        raise error
    return canonical


def _assessment_not_found() -> ApiError:
    return _GUARD_ERRORS["assessment_not_found"]


def _candidate_not_found() -> ApiError:
    return _GUARD_ERRORS["candidate_not_found"]


def _artifact_not_found() -> ApiError:
    return _GUARD_ERRORS["artifact_not_found"]


class CurrentDecisionOut(BaseModel):
    """The §8 current-decision sub-shape: the max-revision row's review
    fields (`null` on the route when no decision row exists — the §7.5
    `needs_review`-by-definition default renders as a missing decision,
    not as a needs_review row)."""

    status: str
    revision: int
    decided_at: datetime


class CitationOut(BaseModel):
    """One cited section (the detail route's Tension-A extension)."""

    artifact_section_id: str
    locator: str


class MappingCandidateOut(BaseModel):
    """§8's exact `MappingCandidateOut` keys — the single source for the
    Rust `MappingCandidate`/`CurrentDecision` serde structs and the TS
    `MappingCandidateOut`/`CurrentDecision` types (the shape-sync
    boundary). `run_status`/`run_superseded` join the run; an
    `analyst_manual` row (no run) carries `null` / `false`."""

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
    current_decision: CurrentDecisionOut | None
    run_status: str | None
    run_superseded: bool


class MappingCandidateDetailOut(MappingCandidateOut):
    """The detail route's response: `MappingCandidateOut` plus the cited
    sections in `sequence_index` order (Tension A resolution — the list
    route stays plain; the §8 route table's "cited sections (id +
    locator)" purpose text lands here and only here)."""

    citations: list[CitationOut]


class AnalystDecisionOut(BaseModel):
    """§8's exact `AnalystDecisionOut` keys — the created row (POST) and
    one history entry (GET)."""

    id: str
    mapping_candidate_id: str
    revision: int
    status: str
    decided_by: str
    notes: str | None
    decided_at: datetime


class CoverageSignalsOut(BaseModel):
    """§8's exact per-target `CoverageSignalsOut` keys — the six
    independent D-019 booleans, never collapsed, no sufficiency verdict,
    no "coverage %" anywhere."""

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


class MappingCandidateListOut(BaseModel):
    assessment_id: str
    candidates: list[MappingCandidateOut]


class DecisionHistoryOut(BaseModel):
    mapping_candidate_id: str
    decisions: list[AnalystDecisionOut]


class CoverageSignalsListOut(BaseModel):
    assessment_id: str
    targets: list[CoverageSignalsOut]


#: The §7.5 body vocabulary, spelled exactly as `DECISION_STATUSES`
#: ships it (drift is pinned by a route test that reflects on this
#: Literal). Off-vocabulary values are the generic 422 contract, like
#: every other body-shape violation.
DecisionStatusBody = Literal["approved", "rejected", "needs_review"]


class DecisionRequest(BaseModel):
    """The §7.5 body. Shape violations (extra fields, wrong types, notes
    over 2000) are FastAPI's generic 422 contract; the ONE semantic
    answer this route owns is the 409 revision conflict."""

    model_config = ConfigDict(extra="forbid")

    status: DecisionStatusBody
    notes: str | None = Field(default=None, max_length=DECISION_NOTES_MAX)
    expected_revision: int


def _candidate_out(read: CandidateRead) -> MappingCandidateOut:
    current = None
    if read.current_decision is not None:
        current = CurrentDecisionOut(
            status=read.current_decision.status,
            revision=read.current_decision.revision,
            decided_at=read.current_decision.decided_at,
        )
    return MappingCandidateOut(
        id=read.id,
        artifact_id=read.artifact_id,
        analysis_run_id=read.analysis_run_id,
        source=read.source,
        control_id=read.control_id,
        control_identifier=read.control_identifier,
        control_title=read.control_title,
        enhancement_id=read.enhancement_id,
        enhancement_identifier=read.enhancement_identifier,
        relationship_type=read.relationship_type,
        confidence=read.confidence,
        reasoning_summary=read.reasoning_summary,
        retrieval_method=read.retrieval_method,
        created_at=read.created_at,
        current_decision=current,
        run_status=read.run_status,
        run_superseded=read.run_superseded,
    )


def _decision_out(record: Any) -> AnalystDecisionOut:
    return AnalystDecisionOut(
        id=record.id,
        mapping_candidate_id=record.mapping_candidate_id,
        revision=record.revision,
        status=record.status,
        decided_by=record.decided_by,
        notes=record.notes,
        decided_at=record.decided_at,
    )


def _coverage_out(read: CoverageTargetRead) -> CoverageSignalsOut:
    return CoverageSignalsOut(
        control_id=read.control_id,
        control_identifier=read.control_identifier,
        enhancement_id=read.enhancement_id,
        enhancement_identifier=read.enhancement_identifier,
        support_present=read.support_present,
        partial_support_present=read.partial_support_present,
        confirmed_conflict=read.confirmed_conflict,
        references_only=read.references_only,
        review_pending=read.review_pending,
        analysis_incomplete=read.analysis_incomplete,
    )


DatabaseDep = Annotated[Database, Depends(get_database)]
ModelRuntimeDep = Annotated[ModelRuntimeManager, Depends(get_model_runtime)]
CoordinatorDep = Annotated[AnalysisCoordinator, Depends(get_analysis_coordinator)]


def _service(
    database: Database, runtime: ModelRuntimeManager, coordinator: AnalysisCoordinator
) -> AnalysisRunService:
    # One stateless service per request over the process-wide coordinator
    # (the `routes/analysis_runs.py` pattern).
    return AnalysisRunService(database, runtime, coordinator)


def _resolved_artifact_filter(
    session: Session, artifact_id: str | None, assessment_id: str
) -> str | None:
    """The list route's `artifact_id` filter: canonical, existing, and
    belonging to THIS assessment (T-16) — every other value is the same
    `artifact_not_found` 404."""
    if artifact_id is None:
        return None
    canonical = _canonical(artifact_id, _artifact_not_found())
    artifact = session.get(Artifact, canonical)
    if artifact is None or artifact.assessment_id != assessment_id:
        raise _artifact_not_found()
    return canonical


@router.get("/assessments/{assessment_id}/mapping-candidates")
def list_assessment_mapping_candidates(
    assessment_id: str, database: DatabaseDep, artifact_id: str | None = None
) -> MappingCandidateListOut:
    canonical = _canonical(assessment_id, _assessment_not_found())
    with database.session() as session:
        assessment = session.get(Assessment, canonical)
        if assessment is None:
            raise _assessment_not_found()
        artifact = _resolved_artifact_filter(session, artifact_id, canonical)
        candidates = list_assessment_candidates(session, assessment, artifact)
    return MappingCandidateListOut(
        assessment_id=canonical, candidates=[_candidate_out(read) for read in candidates]
    )


@router.get("/mapping-candidates/{candidate_id}")
def get_mapping_candidate(candidate_id: str, database: DatabaseDep) -> MappingCandidateDetailOut:
    canonical = _canonical(candidate_id, _candidate_not_found())
    with database.session() as session:
        read = get_candidate(session, canonical)
        if read is None:
            raise _candidate_not_found()
        citations = candidate_citations(session, canonical)
    return MappingCandidateDetailOut(
        **_candidate_out(read).model_dump(),
        citations=[
            CitationOut(artifact_section_id=c.artifact_section_id, locator=c.locator)
            for c in citations
        ],
    )


@router.post("/mapping-candidates/{candidate_id}/decisions")
async def decide_mapping_candidate(
    candidate_id: str,
    body: DecisionRequest,
    database: DatabaseDep,
    runtime: ModelRuntimeDep,
    coordinator: CoordinatorDep,
) -> AnalystDecisionOut:
    canonical = _canonical(candidate_id, _candidate_not_found())
    service = _service(database, runtime, coordinator)

    def run() -> AnalystDecisionOut:
        try:
            # ONE BEGIN IMMEDIATE inside (§7.5): max-revision read,
            # conflict refusal, revision = max + 1 insert under the
            # fixed LOCAL_ANALYST_ID placeholder identity.
            record = service.record_decision(
                canonical,
                status=body.status,
                notes=body.notes,
                expected_revision=body.expected_revision,
            )
        except AnalysisGuardError as exc:
            if exc.code == "decision_revision_conflict":
                raise _conflict_error(database, canonical) from None
            raise _GUARD_ERRORS[exc.code] from None
        return _decision_out(record)

    # A write transaction that can queue on the write lock: keep it off
    # the event loop (the S8-06 write-route pattern).
    return await run_in_threadpool(run)


def _conflict_error(database: Database, candidate_id: str) -> ApiError:
    """The §7.5 409: the rule + the current revision, re-read AFTER the
    failed write (append-only max+1 — the value can only be
    current-or-newer). No other writer's status or notes is echoed."""
    with database.session() as session:
        current = session.scalar(
            select(func.max(AnalystDecision.revision)).where(
                AnalystDecision.mapping_candidate_id == candidate_id
            )
        )
    revision = int(current or 0)
    return ApiError(409, "decision_revision_conflict", _CONFLICT_MESSAGE.format(revision=revision))


@router.get("/mapping-candidates/{candidate_id}/decisions")
def list_mapping_candidate_decisions(
    candidate_id: str,
    database: DatabaseDep,
    runtime: ModelRuntimeDep,
    coordinator: CoordinatorDep,
) -> DecisionHistoryOut:
    """The append-only history, revision DESC (§7.5 — never
    `decided_at`). Routed through the landed `decision_history` read so
    the §7.5 pair has one implementation; it shares the decision write's
    deps, so an unwired coordinator answers 503 here too (the analyst-
    decision capability, not the route, is what needs the coordinator)."""
    canonical = _canonical(candidate_id, _candidate_not_found())
    service = _service(database, runtime, coordinator)
    try:
        history = service.decision_history(canonical)
    except AnalysisGuardError as exc:
        raise _GUARD_ERRORS[exc.code] from None
    return DecisionHistoryOut(
        mapping_candidate_id=canonical, decisions=[_decision_out(record) for record in history]
    )


@router.get("/assessments/{assessment_id}/coverage-signals")
def get_assessment_coverage_signals(
    assessment_id: str, database: DatabaseDep
) -> CoverageSignalsListOut:
    canonical = _canonical(assessment_id, _assessment_not_found())
    with database.session() as session:
        assessment = session.get(Assessment, canonical)
        if assessment is None:
            raise _assessment_not_found()
        targets = coverage_signals(session, assessment)
    return CoverageSignalsListOut(
        assessment_id=canonical, targets=[_coverage_out(read) for read in targets]
    )
