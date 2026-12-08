"""Analysis-run lifecycle routes (S8_SPEC §8, §2.2, §7.2-§7.4).

    POST  /artifacts/{artifact_id}/analysis-runs   §7.2 guards + atomic
                                                   create + enqueue → 202
    GET   /artifacts/{artifact_id}/analysis-runs   the artifact's runs,
                                                   newest first
    GET   /analysis-runs/{run_id}                  one run + ALL section
                                                   results (the poll shape)
    POST  /analysis-runs/{run_id}/cancellation     §7.3 cooperative cancel
    POST  /analysis-runs/{run_id}/supersession     §7.4 explicit
                                                   supersession

The run outlives the HTTP request (§2.2): create runs the §7.2 guards and
the atomic create transaction on the request thread — no model I/O, no
new deadline anywhere — and answers **202** while the coordinator's
single executor thread claims and runs it; the UI polls
`GET /analysis-runs/{id}` until a terminal status.

Response-body choices the spec leaves open (pinned here, mirroring the
closest shipped precedents):

- The 202 body is the S6 download-start precedent's poll handle only:
  ``{"analysis_run_id": "<id>"}`` (`AnalysisRunStartedOut`). The full
  `AnalysisRunOut` at creation carries nothing beyond the id — every
  model-identity column stays NULL until the claim writes it once (§7.1)
  and every section result is `pending`.
- Cancellation and supersession answer **200 with the run's full Out
  shape** (the S6 `cancel_download` precedent of returning the poll
  shape): a queued cancel already shows the terminal `cancelled` status,
  a running cancel still shows `running` (the executor honors the intent
  at the next section boundary), and a supersession shows the set
  pointer. The body is a snapshot read AFTER the action's transaction
  commits — a concurrent executor transition may make it newer than the
  action itself, which the poll loop re-reads anyway.
- The list body is the S7 history precedent's envelope:
  ``{"artifact_id": ..., "analysis_runs": [...]}``, newest first
  (`created_at DESC, id ASC` — the executor claim query's own FIFO
  order). List items are full `AnalysisRunOut` shapes: one run shape
  everywhere, never a second section-less variant to drift.
- Section results are ordered by the section's `sequence_index` (the
  coordinator's intended order), tiebreak `artifact_section_id`;
  `locator`/`sequence_index` come from an inner join that the RESTRICT
  FK on `artifact_section` guarantees, so both are non-optional, and
  `supplied_target_count` is the §3.3 audit rows' per-section count
  (0 = retrieval never ran for that section).

Error codes come from the closed `ANALYSIS_GUARD_CODES` vocabulary the
service raises; each maps to the §8 table's fixed status + message (the
canonical-UUID shape check precedes every semantic answer — the S7
`correct` guard-order lesson). Nothing from a request, the evidence, or
a model is echoed in an error (T-10); this module logs nothing.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from ..analysis import AnalysisCoordinator, AnalysisRunService
from ..analysis.errors import AnalysisGuardError
from ..db import Database
from ..db.models import (
    AnalysisRun,
    AnalysisRunSectionResult,
    AnalysisRunSectionTarget,
    Artifact,
    ArtifactSection,
)
from ..model_runtime.manager import ModelRuntimeManager
from .deps import get_analysis_coordinator, get_database, get_model_runtime
from .errors import ApiError

router = APIRouter()

#: The §8 fixed texts (the §7.2/§4.5 pinned wordings, plus the fixed texts
#: for the codes the spec leaves unpinned). `AnalysisGuardError` validates
#: its code against the closed guard vocabulary, so the lookup is total
#: for every code these five routes can raise (the S7 `_GUARD_ERRORS`
#: pattern).
_GUARD_ERRORS: dict[str, ApiError] = {
    "artifact_not_found": ApiError(404, "artifact_not_found", "The artifact was not found."),
    "run_not_found": ApiError(404, "run_not_found", "The analysis run was not found."),
    "analysis_no_text": ApiError(
        409,
        "analysis_no_text",
        "This artifact has no extracted text to analyze.",
    ),
    "analysis_framework_data_missing": ApiError(
        409,
        "analysis_framework_data_missing",
        "The assessment's framework catalog has no usable control text; import a catalog first.",
    ),
    "analysis_model_not_ready": ApiError(
        409,
        "analysis_model_not_ready",
        "Start a generation model, then run analysis.",
    ),
    "analysis_embedding_model_not_ready": ApiError(
        409,
        "analysis_embedding_model_not_ready",
        "Start an embedding model, then run analysis.",
    ),
    "analysis_run_not_cancellable": ApiError(
        409,
        "analysis_run_not_cancellable",
        "Only a queued or running analysis run can be cancelled.",
    ),
    "analysis_run_not_supersededable": ApiError(
        409,
        "analysis_run_not_supersededable",
        "Only a terminal analysis run can be superseded.",
    ),
    "analysis_run_supersession_invalid": ApiError(
        409,
        "analysis_run_supersession_invalid",
        "This analysis run cannot be superseded by that replacement run.",
    ),
}


def _canonical(value: str, error: ApiError) -> str:
    try:
        canonical = str(uuid.UUID(value))
    except ValueError:
        raise error from None
    if canonical != value:
        raise error
    return canonical


def _artifact_not_found() -> ApiError:
    return _GUARD_ERRORS["artifact_not_found"]


def _run_not_found() -> ApiError:
    return _GUARD_ERRORS["run_not_found"]


class SectionResultOut(BaseModel):
    """§8's exact `SectionResultOut` keys."""

    id: str
    artifact_section_id: str
    locator: str
    sequence_index: int
    outcome: str
    failure_category: str | None
    attempt_count: int
    started_at: datetime | None
    completed_at: datetime | None
    supplied_target_count: int


class AnalysisRunOut(BaseModel):
    """§8's exact `AnalysisRunOut` keys — the single source for the Rust
    `AnalysisRun`/`SectionResult` serde structs and the TS
    `AnalysisRunOut`/`SectionResultOut` types (the shape-sync boundary)."""

    id: str
    artifact_id: str
    status: str
    stop_reason: str | None
    superseded_by_analysis_run_id: str | None
    model_provider: str | None
    model_display_name: str | None
    model_version: str | None
    model_digest: str | None
    embedding_model_provider: str | None
    embedding_model_display_name: str | None
    embedding_model_version: str | None
    embedding_model_digest: str | None
    embedding_dimensions: int | None
    embedding_normalization: str | None
    embedding_similarity_metric: str | None
    embedding_config_version: str | None
    framework_id: str
    framework_version: str
    parser_version: str | None
    chunker_version: str
    retrieval_top_n: int
    retrieval_config_version: str
    prompt_template_version: str
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    section_results: list[SectionResultOut]


class AnalysisRunStartedOut(BaseModel):
    """The 202 body of an accepted create: the poll id only (the S6
    download-start precedent — see the module docstring)."""

    analysis_run_id: str


class AnalysisRunListOut(BaseModel):
    artifact_id: str
    analysis_runs: list[AnalysisRunOut]


class SupersessionRequest(BaseModel):
    """The §7.4 body. Shape violations (extra fields, wrong types) are
    FastAPI's generic 422 contract; existence (§7.4 step 1) precedes every
    semantic 409, and a non-canonical id is an unknown run (404)."""

    model_config = ConfigDict(extra="forbid")

    superseded_by_analysis_run_id: str


def _run_out(session: Session, run: AnalysisRun) -> AnalysisRunOut:
    """One run with ALL of its section results (§8) in the intended
    `sequence_index` order, each carrying its §3.3 supplied-target
    count. One query per part; a run's section count is small (the
    Sprint 4 chunker's ≤300-char-locator sections)."""
    section_rows = session.execute(
        select(
            AnalysisRunSectionResult,
            ArtifactSection.sequence_index,
            ArtifactSection.locator,
        )
        .join(ArtifactSection, ArtifactSection.id == AnalysisRunSectionResult.artifact_section_id)
        .where(AnalysisRunSectionResult.analysis_run_id == run.id)
        .order_by(ArtifactSection.sequence_index, ArtifactSection.id)
    ).all()
    counts: dict[str, int] = {
        artifact_section_id: int(n)
        for artifact_section_id, n in session.execute(
            select(AnalysisRunSectionTarget.artifact_section_id, func.count())
            .where(AnalysisRunSectionTarget.analysis_run_id == run.id)
            .group_by(AnalysisRunSectionTarget.artifact_section_id)
        ).all()
    }
    section_results = [
        SectionResultOut(
            id=section.id,
            artifact_section_id=section.artifact_section_id,
            locator=locator,
            sequence_index=sequence_index,
            outcome=section.outcome,
            failure_category=section.failure_category,
            attempt_count=section.attempt_count,
            started_at=section.started_at,
            completed_at=section.completed_at,
            supplied_target_count=counts.get(section.artifact_section_id, 0),
        )
        for section, sequence_index, locator in section_rows
    ]
    return AnalysisRunOut(
        id=run.id,
        artifact_id=run.artifact_id,
        status=run.status,
        stop_reason=run.stop_reason,
        superseded_by_analysis_run_id=run.superseded_by_analysis_run_id,
        model_provider=run.model_provider,
        model_display_name=run.model_display_name,
        model_version=run.model_version,
        model_digest=run.model_digest,
        embedding_model_provider=run.embedding_model_provider,
        embedding_model_display_name=run.embedding_model_display_name,
        embedding_model_version=run.embedding_model_version,
        embedding_model_digest=run.embedding_model_digest,
        embedding_dimensions=run.embedding_dimensions,
        embedding_normalization=run.embedding_normalization,
        embedding_similarity_metric=run.embedding_similarity_metric,
        embedding_config_version=run.embedding_config_version,
        framework_id=run.framework_id,
        framework_version=run.framework_version,
        parser_version=run.parser_version,
        chunker_version=run.chunker_version,
        retrieval_top_n=run.retrieval_top_n,
        retrieval_config_version=run.retrieval_config_version,
        prompt_template_version=run.prompt_template_version,
        created_at=run.created_at,
        started_at=run.started_at,
        completed_at=run.completed_at,
        section_results=section_results,
    )


def _refreshed_run_out(database: Database, run_id: str) -> AnalysisRunOut:
    """The poll shape read AFTER an action's transaction commits (a fresh
    session — never nested inside the action's write transaction)."""
    with database.session() as session:
        run = session.get(AnalysisRun, run_id)
        if run is None:  # RESTRICT FK: unreachable; fail closed
            raise _run_not_found()
        return _run_out(session, run)


DatabaseDep = Annotated[Database, Depends(get_database)]
ModelRuntimeDep = Annotated[ModelRuntimeManager, Depends(get_model_runtime)]
CoordinatorDep = Annotated[AnalysisCoordinator, Depends(get_analysis_coordinator)]


def _service(
    database: Database, runtime: ModelRuntimeManager, coordinator: AnalysisCoordinator
) -> AnalysisRunService:
    # One stateless service per request over the process-wide coordinator
    # (the `routes/classification.py` pattern).
    return AnalysisRunService(database, runtime, coordinator)


@router.post("/artifacts/{artifact_id}/analysis-runs")
async def create_analysis_run(
    artifact_id: str,
    database: DatabaseDep,
    runtime: ModelRuntimeDep,
    coordinator: CoordinatorDep,
) -> JSONResponse:
    canonical = _canonical(artifact_id, _artifact_not_found())
    service = _service(database, runtime, coordinator)

    def run() -> str:
        return service.create_run(canonical)

    try:
        # The §7.2 guards + the atomic create transaction + the enqueue
        # run off the event loop; no model I/O ever happens here (§2.2).
        run_id = await run_in_threadpool(run)
    except AnalysisGuardError as exc:
        raise _GUARD_ERRORS[exc.code] from None
    return JSONResponse(
        AnalysisRunStartedOut(analysis_run_id=run_id).model_dump(mode="json"), status_code=202
    )


@router.get("/artifacts/{artifact_id}/analysis-runs")
def list_analysis_runs(artifact_id: str, database: DatabaseDep) -> AnalysisRunListOut:
    canonical = _canonical(artifact_id, _artifact_not_found())
    with database.session() as session:
        if session.get(Artifact, canonical) is None:
            raise _artifact_not_found()
        runs = list(
            session.scalars(
                select(AnalysisRun)
                .where(AnalysisRun.artifact_id == canonical)
                .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.asc())
            ).all()
        )
        return AnalysisRunListOut(
            artifact_id=canonical, analysis_runs=[_run_out(session, run) for run in runs]
        )


@router.get("/analysis-runs/{run_id}")
def get_analysis_run(run_id: str, database: DatabaseDep) -> AnalysisRunOut:
    canonical = _canonical(run_id, _run_not_found())
    with database.session() as session:
        run = session.get(AnalysisRun, canonical)
        if run is None:
            raise _run_not_found()
        return _run_out(session, run)


@router.post("/analysis-runs/{run_id}/cancellation")
async def cancel_analysis_run(
    run_id: str,
    database: DatabaseDep,
    runtime: ModelRuntimeDep,
    coordinator: CoordinatorDep,
) -> AnalysisRunOut:
    canonical = _canonical(run_id, _run_not_found())
    service = _service(database, runtime, coordinator)

    def run() -> AnalysisRunOut:
        # ONE write transaction (queued → cancelled) or the process-local
        # intent record (running stays running) — §7.3; the endpoint never
        # touches section rows.
        service.cancel_run(canonical)
        return _refreshed_run_out(database, canonical)

    try:
        # A write transaction that can queue on the write lock: keep it
        # off the event loop like the create.
        return await run_in_threadpool(run)
    except AnalysisGuardError as exc:
        raise _GUARD_ERRORS[exc.code] from None


@router.post("/analysis-runs/{run_id}/supersession")
async def supersede_analysis_run(
    run_id: str,
    body: SupersessionRequest,
    database: DatabaseDep,
    runtime: ModelRuntimeDep,
    coordinator: CoordinatorDep,
) -> AnalysisRunOut:
    canonical = _canonical(run_id, _run_not_found())
    replacement = _canonical(body.superseded_by_analysis_run_id, _run_not_found())
    service = _service(database, runtime, coordinator)

    def run() -> AnalysisRunOut:
        # §7.4's eight checks inside ONE write transaction, committing
        # the set-once pointer; existence (step 1) precedes every
        # semantic 409.
        service.supersede_run(canonical, replacement)
        return _refreshed_run_out(database, canonical)

    try:
        return await run_in_threadpool(run)
    except AnalysisGuardError as exc:
        raise _GUARD_ERRORS[exc.code] from None
