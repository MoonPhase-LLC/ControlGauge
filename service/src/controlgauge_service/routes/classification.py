"""Artifact classification routes (S7_SPEC §3.8–§3.10).

    POST  /artifacts/{id}/classification   classify one artifact (long op)
    PATCH /artifacts/{id}/classification   analyst correction (fast write)
    GET   /artifacts/{id}/classification   append-only attempt history

A completed pipeline attempt — succeeded **or** failed — answers **200**
with the attempt record, so the UI batch loop reads per-artifact outcomes
without exception handling per row (the upload-loop pattern). Only the
§3.3 pre-call guards are HTTP errors, mapped to the fixed §3.8
statuses/messages. Nothing from a request, a model, or the database is
echoed in an error (T-10); the attempt rows are the audit trail, so this
module logs nothing.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from ..classification import (
    ClassificationAttemptRecord,
    ClassificationGuardError,
    ClassificationService,
)
from ..classification.rules import CLASSIFICATION_RATIONALE_MAX
from ..db import Database
from ..db.models import ARTIFACT_TAXONOMY, Artifact
from ..model_runtime.manager import ModelRuntimeManager
from .deps import get_database, get_model_runtime
from .errors import ApiError

router = APIRouter()

#: The §3.8 fixed texts. `ClassificationGuardError` validates its code
#: against the closed guard vocabulary, so the lookup is total.
_GUARD_ERRORS: dict[str, ApiError] = {
    "artifact_not_found": ApiError(404, "artifact_not_found", "The artifact was not found."),
    "classification_no_text": ApiError(
        409,
        "classification_no_text",
        "This artifact has no extracted text to classify.",
    ),
    "classification_model_not_ready": ApiError(
        409,
        "classification_model_not_ready",
        "Start a generation model, then classify.",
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
    return ApiError(404, "artifact_not_found", "The artifact was not found.")


class ClassificationEvidenceOut(BaseModel):
    quote: str
    section_id: str
    locator: str | None


class ClassificationAttemptOut(BaseModel):
    id: str
    artifact_id: str
    source: str
    outcome: str
    label: str | None
    rationale: str | None
    evidence: list[ClassificationEvidenceOut] | None
    model_provider: str | None
    model_id: str | None
    model_display_name: str | None
    model_version: str | None
    model_digest: str | None
    prompt_template_version: str | None
    input_chars: int
    validation_outcome: str | None
    failure_category: str | None
    attempt: int
    created_at: datetime


class ClassificationHistoryOut(BaseModel):
    artifact_id: str
    attempts: list[ClassificationAttemptOut]


class CorrectionRequest(BaseModel):
    """The PATCH body. Shape violations (missing label, extra fields,
    wrong types) are FastAPI's 422 contract; the two semantic checks the
    §3.8 table names — off-vocabulary label, overbound rationale — are
    raised in the route so they carry their fixed codes."""

    model_config = ConfigDict(extra="forbid")

    label: str
    rationale: str | None = None


def _to_out(record: ClassificationAttemptRecord) -> ClassificationAttemptOut:
    evidence: list[ClassificationEvidenceOut] | None = None
    if record.evidence is not None:
        evidence = [
            ClassificationEvidenceOut(
                quote=item.quote, section_id=item.section_id, locator=item.locator
            )
            for item in record.evidence
        ]
    return ClassificationAttemptOut(
        id=record.id,
        artifact_id=record.artifact_id,
        source=record.source,
        outcome=record.outcome,
        label=record.label,
        rationale=record.rationale,
        evidence=evidence,
        model_provider=record.model_provider,
        model_id=record.model_id,
        model_display_name=record.model_display_name,
        model_version=record.model_version,
        model_digest=record.model_digest,
        prompt_template_version=record.prompt_template_version,
        input_chars=record.input_chars,
        validation_outcome=record.validation_outcome,
        failure_category=record.failure_category,
        attempt=record.attempt,
        created_at=record.created_at,
    )


def _guard_error(exc: ClassificationGuardError) -> ApiError:
    return _GUARD_ERRORS[exc.code]


DatabaseDep = Annotated[Database, Depends(get_database)]
ModelRuntimeDep = Annotated[ModelRuntimeManager, Depends(get_model_runtime)]


@router.post("/artifacts/{artifact_id}/classification")
async def classify_artifact(
    artifact_id: str, database: DatabaseDep, runtime: ModelRuntimeDep
) -> ClassificationAttemptOut:
    canonical = _canonical(artifact_id, _artifact_not_found())
    # One stateless service per request (the `routes/models.py` pattern).
    service = ClassificationService(database, runtime)

    def run() -> ClassificationAttemptRecord:
        return service.classify_artifact(canonical)

    try:
        # The long op (a full model round trip) runs off the event loop.
        record = await run_in_threadpool(run)
    except ClassificationGuardError as exc:
        raise _guard_error(exc) from None
    return _to_out(record)


@router.patch("/artifacts/{artifact_id}/classification")
async def correct_classification(
    artifact_id: str, body: CorrectionRequest, database: DatabaseDep, runtime: ModelRuntimeDep
) -> ClassificationAttemptOut:
    # Existence before the semantic 422s — the §3.3 guard order POST uses:
    # a bad label on a missing artifact answers 404 artifact_not_found,
    # not 422. Read-only peek; the write path re-checks the artifact
    # inside its transaction, so this cannot widen what `correct` accepts.
    canonical = _canonical(artifact_id, _artifact_not_found())
    with database.session() as session:
        if session.get(Artifact, canonical) is None:
            raise _artifact_not_found()
    if body.label not in ARTIFACT_TAXONOMY:
        raise ApiError(
            422,
            "classification_label_invalid",
            "The classification label is not one of the allowed values.",
            fields=[{"field": "label", "code": "invalid"}],
        )
    if body.rationale is not None and len(body.rationale) > CLASSIFICATION_RATIONALE_MAX:
        raise ApiError(422, "rationale_too_long", "The rationale is longer than 500 characters.")
    service = ClassificationService(database, runtime)

    def run() -> ClassificationAttemptRecord:
        return service.correct(canonical, label=body.label, rationale=body.rationale)

    try:
        # A write transaction that can queue on the write lock: keep it
        # off the event loop like the POST.
        record = await run_in_threadpool(run)
    except ClassificationGuardError as exc:
        raise _guard_error(exc) from None
    return _to_out(record)


@router.get("/artifacts/{artifact_id}/classification")
def classification_history(
    artifact_id: str, database: DatabaseDep, runtime: ModelRuntimeDep
) -> ClassificationHistoryOut:
    canonical = _canonical(artifact_id, _artifact_not_found())
    service = ClassificationService(database, runtime)
    try:
        records = service.history(canonical)
    except ClassificationGuardError as exc:
        raise _guard_error(exc) from None
    return ClassificationHistoryOut(
        artifact_id=canonical, attempts=[_to_out(record) for record in records]
    )
