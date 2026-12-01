"""The classification pipeline service (S7_SPEC §3.2, §3.3, §3.7, §3.11).

One entry point per route action: `classify_artifact` (the full pipeline),
`correct` (the analyst correction write), `history` (the append-only
read). Guards run in §3.3 order and raise `ClassificationGuardError`
BEFORE any attempt row exists — those are the only exceptions the routes
map to HTTP errors. Every completed pipeline try (succeeded or failed)
persists exactly one append-only `artifact_classification` row in its own
`BEGIN IMMEDIATE` transaction and is RETURNED, never raised: a failed
attempt is a 200 answer with a `failed` record (§3.8).

Retry matrix (§3.7, fixed): a deterministic-validation rejection or a
provider `schema_validation_failed`/`invalid_output` is retried ONCE with
the same input; every other failure (timeout, transport, child death,
auth, oversized input/context) is recorded honestly and never retried.
The service wall cap is a monotonic deadline computed at pipeline start;
a retry that cannot finish inside it records `request_timeout`.

T-10: nothing here logs, and every persisted failure field is a fixed
sanitized category — never a path, a prompt, or model output text.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from controlgauge_service.db import Database
from controlgauge_service.db.models import (
    ARTIFACT_TAXONOMY,
    Artifact,
    ArtifactClassification,
    ArtifactSection,
    ModelFile,
)
from controlgauge_service.model_runtime.errors import ModelRuntimeError
from controlgauge_service.model_runtime.manager import ModelRuntimeManager
from controlgauge_service.model_runtime.protocols import GenerationCapable

from .errors import ClassificationError, ClassificationGuardError
from .input import ClassificationInput, assemble_classification_input
from .prompt import PROMPT_TEMPLATE_VERSION, SYSTEM_PROMPT, render_user_prompt
from .rules import (
    CLASSIFICATION_RATIONALE_MAX,
    ClassificationValidationError,
    validate_classification_output,
)
from .schema import CLASSIFICATION_JSON_SCHEMA

__all__ = [
    "CLASSIFICATION_CALL_TIMEOUT_S",
    "CLASSIFICATION_MAX_GENERATION_ATTEMPTS",
    "CLASSIFICATION_SERVICE_WALL_CAP_S",
    "ClassificationAttemptRecord",
    "ClassificationEvidence",
    "ClassificationService",
]

#: Per-call provider deadline (§3.7): covers prefill of ≤24k chars plus
#: ~200 output tokens on CPU, including the 14B tier on the 32 GB target.
CLASSIFICATION_CALL_TIMEOUT_S = 120.0
#: Monotonic service wall cap (§3.7): computed once at pipeline start; a
#: retry that cannot finish inside it records `request_timeout`.
CLASSIFICATION_SERVICE_WALL_CAP_S = 240.0
#: Initial try + one retry (AI_PIPELINE §8 retry-once precedent).
CLASSIFICATION_MAX_GENERATION_ATTEMPTS = 2

#: Provider codes retried once with the same input (§3.7 matrix). The
#: deterministic validator's own rejection is the other retryable case.
_RETRYABLE_RUNTIME_CODES = frozenset({"schema_validation_failed", "invalid_output"})

#: ModelRuntimeError code -> sanitized failure category (§3.7/§3.8).
#: `not_loaded` maps to `model_not_ready` per the matrix; everything
#: `generate()` can raise is listed. A code outside this table (a
#: contract violation by a provider) fails closed into `server_error` —
#: never a raw code, never content (T-10).
_RUNTIME_CODE_TO_FAILURE_CATEGORY: dict[str, str] = {
    "request_timeout": "request_timeout",
    "transport_error": "transport_error",
    "child_exited": "child_exited",
    "server_error": "server_error",
    "auth_rejected": "auth_rejected",
    "input_too_long": "input_too_long",
    "not_loaded": "model_not_ready",
}
_UNMAPPED_FAILURE_CATEGORY = "server_error"


@dataclass(frozen=True)
class ClassificationEvidence:
    """One resolved citation: the stored `{quote, section_id}` pair plus
    the `artifact_section` locator joined at READ time (§2.1 — sections
    are immutable, so the join is stable; the locator itself is never
    stored)."""

    quote: str
    section_id: str
    locator: str | None


@dataclass(frozen=True)
class ClassificationAttemptRecord:
    """The read shape of one persisted attempt row (`S7_SPEC` §3.2): the
    row's columns with `evidence_json` parsed and locators resolved. The
    route layer converts this to `ClassificationAttemptOut` verbatim."""

    id: str
    artifact_id: str
    source: str
    outcome: str
    label: str | None
    rationale: str | None
    evidence: tuple[ClassificationEvidence, ...] | None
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


@dataclass(frozen=True)
class _ModelIdentity:
    """The plain identity columns every `ai` attempt row carries
    (`acs_model_fields` requires them NOT NULL even on failed rows), plus
    the context window the input budget derives from (§3.4)."""

    provider_kind: str  # 'local_model' | 'external_endpoint'
    model_id: str
    display_name: str
    version: str | None
    digest: str | None
    context_tokens: int


class ClassificationService:
    """Owns the classification pipeline for one database + runtime
    manager. Stateless besides those two references; handlers construct
    it per request (the `routes/models.py` dependency pattern)."""

    def __init__(self, database: Database, manager: ModelRuntimeManager) -> None:
        self._database = database
        self._manager = manager

    # --- entry points ------------------------------------------------------------

    def classify_artifact(self, artifact_id: str) -> ClassificationAttemptRecord:
        """The full pipeline for one artifact (§1.1). Guards first (§3.3
        order); every completed try is persisted and returned."""
        artifact_id, filename, sections = self._artifact_and_sections(
            artifact_id, require_text=True
        )
        provider = self._generation_provider()
        return self._classify(artifact_id, filename, sections, provider)

    def correct(
        self, artifact_id: str, *, label: str, rationale: str | None
    ) -> ClassificationAttemptRecord:
        """The analyst correction (§1.5, §3.11): one analyst-sourced
        succeeded row, no model fields, artifact columns updated in the
        same transaction. Allowed regardless of parse status (§3.10) —
        analyst authority is not constrained by pipeline state. The label
        and rationale checks here are defense in depth: the route owns
        the HTTP contract (§3.8), a direct service caller must never be
        able to persist an off-vocabulary value."""
        if label not in ARTIFACT_TAXONOMY:
            raise ValueError("classification label is not in the taxonomy")
        if rationale is not None and len(rationale) > CLASSIFICATION_RATIONALE_MAX:
            raise ValueError("rationale is longer than 500 characters")
        artifact_id, _filename, _sections = self._artifact_and_sections(
            artifact_id, require_text=False
        )
        return self._persist_attempt(
            artifact_id,
            source="analyst",
            outcome="succeeded",
            label=label,
            rationale=rationale,
            evidence_json=None,
            model_provider=None,
            model_id=None,
            model_display_name=None,
            model_version=None,
            model_digest=None,
            prompt_template_version=None,
            input_chars=0,
            validation_outcome=None,
            failure_category=None,
            apply_to_artifact=True,
        )

    def history(self, artifact_id: str) -> list[ClassificationAttemptRecord]:
        """The append-only attempt history, newest first (§3.10). Order
        is the per-artifact attempt number — the D-024 no-clock-trust
        ordering; `created_at` rides along for display only."""
        with self._database.session() as session:
            if session.get(Artifact, artifact_id) is None:
                raise ClassificationGuardError("artifact_not_found")
            rows: Any = session.scalars(
                select(ArtifactClassification)
                .where(ArtifactClassification.artifact_id == artifact_id)
                .order_by(ArtifactClassification.attempt.desc())
            ).all()
            locators = self._locator_map(session, _cited_section_ids(rows))
            return [_to_record(row, locators) for row in rows]

    # --- guards (§3.3; no attempt row is ever written here) ----------------------

    def _artifact_and_sections(
        self, artifact_id: str, *, require_text: bool
    ) -> tuple[str, str, list[tuple[str, str, str]]]:
        """Guard 1 (artifact exists) and, for classification, guard 2
        (extractable text). Returns the identity/inputs the pipeline
        needs; sections are immutable so reading them here is stable."""
        with self._database.session() as session:
            artifact = session.get(Artifact, artifact_id)
            if artifact is None:
                raise ClassificationGuardError("artifact_not_found")
            if require_text and (
                artifact.parse_status not in ("parsed", "partial") or artifact.section_count <= 0
            ):
                raise ClassificationGuardError("classification_no_text")
            sections: list[tuple[str, str, str]] = [
                (row[0], row[1], row[2])
                for row in session.execute(
                    select(ArtifactSection.id, ArtifactSection.locator, ArtifactSection.content)
                    .where(ArtifactSection.artifact_id == artifact_id)
                    .order_by(ArtifactSection.sequence_index)
                ).all()
            ]
            return artifact_id, artifact.filename, sections

    def _generation_provider(self) -> GenerationCapable:
        """Guard 3 (model ready) via `peek_status` — structural, no I/O
        under any lock (Sprint 5 review F1) — then the provider capture.
        `unhealthy` proceeds: the pipeline will record an honest failed
        attempt if the child is truly gone (§3.3)."""
        status = self._manager.peek_status("generation")
        if status.state not in ("ready", "unhealthy"):
            raise ClassificationGuardError("classification_model_not_ready")
        provider = self._manager.get("generation")
        if provider is None:
            # The role was emptied between the structural peek and this
            # capture (a concurrent stop/switch won the race). The model
            # is not ready NOW, so the fixed guard answer is the honest
            # one — and no valid `ai` attempt row exists without the
            # model identity `acs_model_fields` requires.
            raise ClassificationGuardError("classification_model_not_ready")
        # Only a generation-capable provider can occupy the generation
        # role (the manager's start/attach contract); the manager's
        # static type is the wider ManagedProvider.
        return cast(GenerationCapable, provider)

    # --- pipeline (§1.1 steps, §3.7 retry/deadlines) -----------------------------

    def _classify(
        self,
        artifact_id: str,
        filename: str,
        sections: Sequence[tuple[str, str, str]],
        provider: GenerationCapable,
    ) -> ClassificationAttemptRecord:
        deadline = time.monotonic() + CLASSIFICATION_SERVICE_WALL_CAP_S
        identity = self._model_identity(provider)
        try:
            assembled = assemble_classification_input(
                sections, filename, context_tokens=identity.context_tokens
            )
        except ClassificationError as exc:
            # `context_too_small` is the only category assembly raises
            # (§3.4); never retried, no call is made.
            return self._persist_failure(
                artifact_id,
                identity,
                input_chars=0,
                category=exc.category,
                validation_outcome=None,
            )
        supplied = {chunk.section_id: chunk.text for chunk in assembled.chunks}
        user_prompt = render_user_prompt(assembled.filename, assembled.chunks)

        tries_left = CLASSIFICATION_MAX_GENERATION_ATTEMPTS
        while True:
            tries_left -= 1
            record, retryable = self._generation_try(
                artifact_id, provider, identity, assembled, supplied, user_prompt, deadline
            )
            if record.outcome == "succeeded" or not retryable or tries_left == 0:
                return record

    def _generation_try(
        self,
        artifact_id: str,
        provider: GenerationCapable,
        identity: _ModelIdentity,
        assembled: ClassificationInput,
        supplied: dict[str, str],
        user_prompt: str,
        deadline: float,
    ) -> tuple[ClassificationAttemptRecord, bool]:
        """One generation try: deadline check -> call -> deterministic
        validation -> exactly one persisted row. Returns the record and
        whether §3.7 allows a retry after it."""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            # The wall cap is spent (a retry that cannot even start, or
            # an assembly that outran it): one honest `request_timeout`
            # row, never retried.
            return (
                self._persist_failure(
                    artifact_id,
                    identity,
                    input_chars=assembled.total_chars,
                    category="request_timeout",
                    validation_outcome=None,
                ),
                False,
            )
        try:
            # The call timeout is the per-call budget shrunk to what the
            # wall cap still allows (§3.7).
            structured = provider.generate(
                user_prompt,
                CLASSIFICATION_JSON_SCHEMA,
                timeout_s=min(CLASSIFICATION_CALL_TIMEOUT_S, remaining),
                system_prompt=SYSTEM_PROMPT,
            )
        except ModelRuntimeError as exc:
            retryable = exc.code in _RETRYABLE_RUNTIME_CODES
            category = (
                "invalid_output"
                if retryable
                else _RUNTIME_CODE_TO_FAILURE_CATEGORY.get(exc.code, _UNMAPPED_FAILURE_CATEGORY)
            )
            return (
                self._persist_failure(
                    artifact_id,
                    identity,
                    input_chars=assembled.total_chars,
                    category=category,
                    # The model produced output and a validation gate
                    # (provider schema) rejected it — §2.1's `rejected`,
                    # same bucket as a deterministic rejection (§3.7).
                    validation_outcome="rejected" if retryable else None,
                ),
                retryable,
            )
        try:
            label = validate_classification_output(structured.data, supplied=supplied)
        except ClassificationValidationError:
            return (
                self._persist_failure(
                    artifact_id,
                    identity,
                    input_chars=assembled.total_chars,
                    category="invalid_output",
                    validation_outcome="rejected",
                ),
                True,
            )
        return (
            self._persist_success(artifact_id, identity, assembled, label, structured.data),
            False,
        )

    # --- persistence (§3.11; one BEGIN IMMEDIATE transaction per attempt) --------

    def _persist_success(
        self,
        artifact_id: str,
        identity: _ModelIdentity,
        assembled: ClassificationInput,
        label: str,
        data: dict[str, Any],
    ) -> ClassificationAttemptRecord:
        """The validated output becomes the row: evidence from the
        VALIDATED citations only, locator never stored (§2.1)."""
        rationale_raw: str = data["rationale"]
        # V2 validated the stripped length; store the model's text as-is
        # when it already fits the column, else the (validated) strip.
        rationale = (
            rationale_raw
            if len(rationale_raw) <= CLASSIFICATION_RATIONALE_MAX
            else rationale_raw.strip()
        )
        citations = [
            {"quote": citation["quote"], "section_id": citation["section_id"]}
            for citation in data["citations"]
        ]
        # Structurally far below `acs_evidence_bounded` (8 x ≤600-char
        # quotes); never truncated — an over-bound value is a bug and
        # the CHECK must fire, not be papered over.
        evidence_json = json.dumps(citations)
        return self._persist_attempt(
            artifact_id,
            source="ai",
            outcome="succeeded",
            label=label,
            rationale=rationale,
            evidence_json=evidence_json,
            model_provider=identity.provider_kind,
            model_id=identity.model_id,
            model_display_name=identity.display_name,
            model_version=identity.version,
            model_digest=identity.digest,
            prompt_template_version=PROMPT_TEMPLATE_VERSION,
            input_chars=assembled.total_chars,
            validation_outcome="passed",
            failure_category=None,
            apply_to_artifact=True,
        )

    def _persist_failure(
        self,
        artifact_id: str,
        identity: _ModelIdentity,
        *,
        input_chars: int,
        category: str,
        validation_outcome: str | None,
    ) -> ClassificationAttemptRecord:
        """A failed try: sanitized category, no label, no evidence, the
        artifact's current classification untouched (§1.4)."""
        return self._persist_attempt(
            artifact_id,
            source="ai",
            outcome="failed",
            label=None,
            rationale=None,
            evidence_json=None,
            model_provider=identity.provider_kind,
            model_id=identity.model_id,
            model_display_name=identity.display_name,
            model_version=identity.version,
            model_digest=identity.digest,
            prompt_template_version=PROMPT_TEMPLATE_VERSION,
            input_chars=input_chars,
            validation_outcome=validation_outcome,
            failure_category=category,
            apply_to_artifact=False,
        )

    def _persist_attempt(
        self,
        artifact_id: str,
        *,
        source: str,
        outcome: str,
        label: str | None,
        rationale: str | None,
        evidence_json: str | None,
        model_provider: str | None,
        model_id: str | None,
        model_display_name: str | None,
        model_version: str | None,
        model_digest: str | None,
        prompt_template_version: str | None,
        input_chars: int,
        validation_outcome: str | None,
        failure_category: str | None,
        apply_to_artifact: bool,
    ) -> ClassificationAttemptRecord:
        with self._database.session(write=True) as session:
            max_attempt: Any = session.scalar(
                select(func.max(ArtifactClassification.attempt)).where(
                    ArtifactClassification.artifact_id == artifact_id
                )
            )
            row = ArtifactClassification(
                id=str(uuid.uuid4()),
                artifact_id=artifact_id,
                source=source,
                outcome=outcome,
                label=label,
                rationale=rationale,
                evidence_json=evidence_json,
                model_provider=model_provider,
                model_id=model_id,
                model_display_name=model_display_name,
                model_version=model_version,
                model_digest=model_digest,
                prompt_template_version=prompt_template_version,
                input_chars=input_chars,
                validation_outcome=validation_outcome,
                failure_category=failure_category,
                attempt=(max_attempt or 0) + 1,
            )
            session.add(row)
            # The attempt number and the artifact update land in the ONE
            # write transaction: concurrent classifiers serialize here,
            # so numbering is monotonic and the override rule reads the
            # committed state, not a pre-transaction snapshot (§3.11).
            session.flush()
            if apply_to_artifact and outcome == "succeeded":
                self._apply_to_artifact(session, artifact_id, source, label)
            locators = self._locator_map(session, _row_cited_section_ids(row))
            return _to_record(row, locators)

    def _apply_to_artifact(
        self, session: Session, artifact_id: str, source: str, label: str | None
    ) -> None:
        """§1.5's override rule, re-read inside the write transaction: an
        AI row updates the artifact only while no analyst correction
        stands; an analyst row always wins. A rerun after a correction
        still appended its attempt row above — the audit never erases the
        human decision (D-021)."""
        artifact = session.get(Artifact, artifact_id)
        if artifact is None:  # RESTRICT FK: unreachable; fail closed anyway
            return
        if source == "analyst" or artifact.classification_source != "analyst":
            artifact.classification = label
            artifact.classification_source = source

    # --- identity + read helpers ---------------------------------------------------

    def _model_identity(self, provider: GenerationCapable) -> _ModelIdentity:
        """The active provider IS the classification model (§1.3). The
        local-vs-endpoint distinction is data-driven, never a concrete-
        class branch: a `model_file` row under the descriptor's id means
        a local supervised child (its weights sha256 is the digest); no
        such row means an attached external endpoint (no weights on this
        machine — digest NULL, §2.1). `describe()` is bounded I/O for a
        local child (`GET /props`, failures swallowed) and counts
        against the wall cap; it never raises."""
        descriptor = provider.describe()
        with self._database.session() as session:
            record = session.get(ModelFile, descriptor.model_id)
        if record is not None:
            return _ModelIdentity(
                provider_kind="local_model",
                model_id=descriptor.model_id,
                display_name=descriptor.display_name,
                version=descriptor.runtime_version,
                digest=record.sha256_hash,
                context_tokens=descriptor.context_tokens,
            )
        return _ModelIdentity(
            provider_kind="external_endpoint",
            model_id=descriptor.model_id,
            display_name=descriptor.display_name,
            version=descriptor.runtime_version,
            digest=None,
            context_tokens=descriptor.context_tokens,
        )

    def _locator_map(self, session: Session, section_ids: set[str]) -> dict[str, str]:
        """section_id -> locator for the cited sections, one query.
        Sections are immutable and FK-RESTRICTed, so a miss is
        structurally impossible; the map simply answers nothing for it
        and the citation keeps its quote with a null locator."""
        if not section_ids:
            return {}
        rows: Any = session.execute(
            select(ArtifactSection.id, ArtifactSection.locator).where(
                ArtifactSection.id.in_(section_ids)
            )
        ).all()
        return {row[0]: row[1] for row in rows}


def _cited_section_ids(rows: Sequence[Any]) -> set[str]:
    ids: set[str] = set()
    for row in rows:
        ids.update(_row_cited_section_ids(row))
    return ids


def _row_cited_section_ids(row: Any) -> set[str]:
    parsed = _parse_citations(row.evidence_json)
    return {section_id for _quote, section_id in parsed} if parsed else set()


def _parse_citations(raw: str | None) -> tuple[tuple[str, str], ...] | None:
    """The stored `{quote, section_id}` pairs. The value is app-written
    and always valid; a malformed value fails closed to "no evidence"
    on the read path (never raises, never echoes content)."""
    if raw is None:
        return None
    try:
        items = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(items, list):
        return None
    parsed: list[tuple[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            return None
        quote = item.get("quote")
        section_id = item.get("section_id")
        if not isinstance(quote, str) or not isinstance(section_id, str):
            return None
        parsed.append((quote, section_id))
    return tuple(parsed)


def _to_record(row: Any, locators: dict[str, str]) -> ClassificationAttemptRecord:
    parsed = _parse_citations(row.evidence_json)
    evidence: tuple[ClassificationEvidence, ...] | None = None
    if parsed is not None:
        evidence = tuple(
            ClassificationEvidence(
                quote=quote, section_id=section_id, locator=locators.get(section_id)
            )
            for quote, section_id in parsed
        )
    return ClassificationAttemptRecord(
        id=row.id,
        artifact_id=row.artifact_id,
        source=row.source,
        outcome=row.outcome,
        label=row.label,
        rationale=row.rationale,
        evidence=evidence,
        model_provider=row.model_provider,
        model_id=row.model_id,
        model_display_name=row.model_display_name,
        model_version=row.model_version,
        model_digest=row.model_digest,
        prompt_template_version=row.prompt_template_version,
        input_chars=row.input_chars,
        validation_outcome=row.validation_outcome,
        failure_category=row.failure_category,
        attempt=row.attempt,
        created_at=row.created_at,
    )
