"""The analysis coordinator: executor thread, run lifecycle, restart
sweep (S8_SPEC §2.2, §2.3, §4.6–§4.8, §7.1).

The run outlives the HTTP request (D-025): a single coordinator executor
claims queued runs FIFO (`status='queued' ORDER BY created_at, id`), one
run at a time (D-008/D-011: the generation child has one slot), and
drives every section to a terminal outcome in `sequence_index` order
before the transactional aggregation computes the run status over the
FULL intended set (D1 — never the attempted subset).

Transaction discipline (one `BEGIN IMMEDIATE` per semantic step; provider
I/O never under a transaction):

- claim: one UPDATE flips `queued → running`, sets `started_at` and
  writes the §4.8 data-driven identity columns in the SAME statement
  (identity is immutable from then on), then snapshots the framework
  text + the intended sections inside the same transaction; the
  embedding index `ensure_vectors` runs AFTER the claim transaction
  (provider I/O outside).
- supplied-target rows persist in their OWN transaction right after
  retrieval, BEFORE prompt assembly (§7.1's "(if not yet)" + the A2
  audit: a section that later fails at assembly still records what
  WOULD have been supplied). Documented deviation from §2.1 stage K's
  single-transaction wording, pinned here for crash-safety.
- each section's `pending → running` mark (with `started_at`) is its own
  small transaction (§3.2's `started_at` semantics); §7.1's "ONE
  transaction" refers to the terminal commit.
- the terminal section commit carries candidate rows + citation rows +
  the section outcome + `attempt_count` together.
- aggregation is one final transaction over the full intended set;
  cancellation preempts it.

The providers captured at claim ARE the run's models for the whole run
(the §2.2 one-provider-per-capability reality): a mid-run switch or stop
surfaces as the captured provider's own sanitized failure, never as a
silent model swap under the recorded identity.

Sanitized failure mapping (T-10): provider codes map through the §6
matrix (`not_loaded → model_not_ready`, unmapped → `server_error`);
embedding-index failures map through `EmbeddingIndexError`'s categories
(claim-time `embedding_index_unavailable`; the mid-section on-demand
path `embedding_failed`); an UNEXPECTED internal exception in a section
fails that section `server_error`, and an unexpected exception during
claim/startup fails the run with stop reason `coordinator_error` — never
content, never a traceback string in persisted data. The spec's two
closed vocabularies stay apart: a MAPPED startup failure raises
`RunStartupError` validated against `ANALYSIS_STOP_REASONS` (its value
becomes the run's stop_reason; `embedding_model_not_ready` lives only
there), while a section failure category validates against
`ANALYSIS_FAILURE_CATEGORIES`.

Aggregation stop reasons (documented deviation — the spec is silent for
`partially_succeeded`/`failed` but the pairing CHECK forces non-NULL):
the FIRST failed section's (sequence order) failure category passes
through when it is a member of `ANALYSIS_STOP_REASONS`
(`model_not_ready`, `framework_data_missing`,
`embedding_index_unavailable`), else `coordinator_error`.

Cancellation (§7.3): intent is a process-local set keyed by run id. The
executor honors it at each section boundary (including the boundary
after the last section, where §3.1's precedence rule makes pending
intent preempt aggregation) and between retries. A cancel honored
between retries leaves the in-flight section `running` (rows left as
they are — the §4.7 honesty rule; D5 preserves completed results and
pending rows).
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import select, update

from controlgauge_service.db import Database
from controlgauge_service.db.base import utc_now
from controlgauge_service.db.models import (
    ANALYSIS_STOP_REASONS,
    AnalysisRun,
    AnalysisRunSectionResult,
    AnalysisRunSectionTarget,
    ArtifactSection,
    ExternalEndpoint,
    MappingCandidate,
    MappingCandidateSection,
    ModelFile,
)
from controlgauge_service.model_runtime.errors import ModelRuntimeError
from controlgauge_service.model_runtime.manager import ModelRuntimeManager
from controlgauge_service.model_runtime.protocols import (
    EmbeddingCapable,
    GenerationCapable,
    PromptAccountingCapable,
)

from .accounting import account_log_fields
from .embedindex import (
    EmbeddingConfigIdentity,
    EmbeddingIndexError,
    VectorSubject,
    config_digest,
    embedding_char_budget,
    ensure_vectors,
    load_vectors,
    needed_subjects,
)
from .errors import AnalysisError, RunStartupError
from .framework_text import (
    FrameworkTextError,
    FrameworkTextSnapshot,
    TargetText,
    snapshot_framework_text,
)
from .prompt import (
    SYSTEM_PROMPT,
    SuppliedTarget,
    effective_char_budget,
    render_user_prompt,
)
from .retrieval import DEFAULT_RETRIEVAL_CONFIG, RetrievalConfig, retrieve_for_section
from .rules import MappingValidationError, validate_mapping_output
from .schema import MAPPING_JSON_SCHEMA

logger = logging.getLogger("controlgauge_service.analysis.coordinator")

__all__ = [
    "EVALUATION_CALL_TIMEOUT_S",
    "MAX_GENERATION_ATTEMPTS",
    "AnalysisCoordinator",
    "aggregate_run_status",
    "cancel_requested",
    "mark_interrupted_runs",
    "request_cancellation",
]

#: Per-call provider deadline (§5.6, owner-gated Q6): covers prefill of
#: ~21.5k chars + up to ~1200 output tokens on the CPU dev tier, with
#: 2–3× margin for the 14B tier on the 32 GB target.
EVALUATION_CALL_TIMEOUT_S = 180.0
#: Initial try + one retry (§6 retry matrix; AI_PIPELINE §8).
MAX_GENERATION_ATTEMPTS = 2

#: Provider codes retried once with the same input (§6 matrix). The
#: deterministic validator's own rejection is the other retryable case.
_RETRYABLE_RUNTIME_CODES = frozenset({"schema_validation_failed", "invalid_output"})

#: ModelRuntimeError code → sanitized failure category (§6 matrix).
#: `not_loaded` maps to `model_not_ready`; everything `generate()` can
#: raise is listed. A code outside this table (a provider contract
#: violation) fails closed into `server_error` — never a raw code, never
#: content (T-10).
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


def _rowcount(result: Any) -> int:
    """A guarded UPDATE's affected-row count (the repo's catalog_import
    pattern — `Result.rowcount` is a DB-API attribute static analysis
    cannot see)."""
    return int(getattr(result, "rowcount", 0) or 0)


#: Section outcomes that count as successful for the aggregation (§2.3:
#: zero mappings is a VALID succeeded run — D2).
_SUCCESS_OUTCOMES = frozenset(
    {"no_candidates_retrieved", "evaluated_no_mappings", "evaluated_with_mappings"}
)

#: The executor's idle wait between wake-ups (enqueue sets the wake event;
#: the timeout only bounds a missed-wakeup corner).
_IDLE_WAIT_S = 0.5

# --- process-local cancellation intent (§7.3) --------------------------------

_CANCEL_INTENTS: set[str] = set()
_CANCEL_INTENT_LOCK = threading.Lock()


def request_cancellation(run_id: str) -> None:
    """Record cancellation intent for a RUNNING run (the cancel endpoint's
    running case; §7.3). The executor honors it at the next section
    boundary or between retries. Process-local by design: after a service
    restart the set is empty and the startup sweep has already made the
    run terminal."""
    with _CANCEL_INTENT_LOCK:
        _CANCEL_INTENTS.add(run_id)


def cancel_requested(run_id: str) -> bool:
    with _CANCEL_INTENT_LOCK:
        return run_id in _CANCEL_INTENTS


def _clear_cancellation(run_id: str) -> None:
    with _CANCEL_INTENT_LOCK:
        _CANCEL_INTENTS.discard(run_id)


# --- aggregation (pure; D1/D2/D3 unit-tested) ---------------------------------


def _stop_reason_for(rows: Sequence[tuple[int, str, str | None]]) -> str:
    """The sanitized stop reason for a non-succeeded aggregation: the
    FIRST failed section's (sequence order) category when it is a member
    of `ANALYSIS_STOP_REASONS`, else `coordinator_error` (the documented
    deviation pin — see the module docstring)."""
    failed = sorted((row for row in rows if row[1] == "failed"), key=lambda row: row[0])
    if failed and failed[0][2] in ANALYSIS_STOP_REASONS:
        return failed[0][2]
    return "coordinator_error"


def aggregate_run_status(rows: Sequence[tuple[int, str, str | None]]) -> tuple[str, str | None]:
    """The §2.3 aggregation over the FULL intended set (D1/D2/D3).

    `rows` is every `analysis_run_section_result` of the run as
    `(sequence_index, outcome, failure_category)` — pending and running
    rows included. Every section at a successful terminal outcome →
    `succeeded` (zero mappings included, D2); ≥1 successful and some
    failed/unfinished → `partially_succeeded`; else `failed`. The stop
    reason follows `_stop_reason_for` (the pairing CHECK forces non-NULL
    on both non-succeeded statuses)."""
    if rows and all(outcome in _SUCCESS_OUTCOMES for _sequence, outcome, _category in rows):
        return "succeeded", None
    if any(outcome in _SUCCESS_OUTCOMES for _sequence, outcome, _category in rows):
        return "partially_succeeded", _stop_reason_for(rows)
    return "failed", _stop_reason_for(rows)


# --- startup interruption sweep (§4.7; D6/D7) ---------------------------------


def mark_interrupted_runs(database: Database) -> int:
    """Relabel the runs a service restart interrupted (§4.7): `running →
    interrupted` and `queued → failed` (provisional, owner-gated Q7 —
    models never auto-start, so queued work can never honestly resume),
    both with `stop_reason='service_restart'` and `completed_at` set.

    ONE `BEGIN IMMEDIATE` transaction touching ONLY
    `analysis_run.status/stop_reason/completed_at`: section rows are
    untouched (rows left `pending`/`running` stay as they are — the
    D-019 Analysis-incomplete signal reads them correctly), nothing is
    deleted, terminal runs are never touched. Returns the number of
    relabeled runs (sanitized count only)."""
    relabeled = 0
    with database.session(write=True) as session:
        runs: Sequence[AnalysisRun] = list(
            session.scalars(
                select(AnalysisRun).where(AnalysisRun.status.in_(("running", "queued")))
            ).all()
        )
        for run in runs:
            run.status = "interrupted" if run.status == "running" else "failed"
            run.stop_reason = "service_restart"
            run.completed_at = utc_now()
            relabeled += 1
    return relabeled


# --- model-identity resolution (§4.8; the S7 N4 lesson at the source) --------


@dataclass(frozen=True)
class _GenerationIdentity:
    """The §4.8 data-driven generation identity written at claim."""

    provider_kind: str  # 'local_model' | 'external_endpoint'
    model_id: str
    display_name: str
    version: str | None
    digest: str | None
    context_tokens: int


@dataclass(frozen=True)
class _EmbeddingIdentity:
    """The §4.8 data-driven embedding identity written at claim, plus
    everything the D-023 config identity needs."""

    provider_kind: str  # 'local_model' | 'external_endpoint'
    model_id: str
    display_name: str
    version: str | None
    digest: str | None
    backend: str
    endpoint_base_url: str | None
    dimensions: int
    normalization: str
    similarity_metric: str

    def config_identity(self) -> EmbeddingConfigIdentity:
        return EmbeddingConfigIdentity(
            backend=self.backend,
            provider_kind=self.provider_kind,
            weights_sha256=self.digest if self.provider_kind == "local_model" else None,
            endpoint_id=self.model_id if self.provider_kind == "external_endpoint" else None,
            endpoint_base_url=self.endpoint_base_url,
            dimensions=self.dimensions,
            normalization=self.normalization,
            similarity_metric=self.similarity_metric,
        )


def _resolve_generation_identity(
    database: Database, provider: GenerationCapable
) -> _GenerationIdentity:
    """§4.8, generation role: a `model_file` row under the descriptor's id
    ⇒ `local_model` + that row's display_name + weights SHA-256; else the
    `external_endpoint` row ⇒ `external_endpoint` + that row's
    display_name + NULL digest; else the honest fallback display_name =
    `descriptor.model_id` (the route-layer replacement never reaches the
    pipeline — the S7-08 finding). The backing row wins over
    `descriptor.display_name` in every case. `describe()` never raises
    (bounded I/O, failures swallowed)."""
    descriptor = provider.describe()
    with database.session() as session:
        record = session.get(ModelFile, descriptor.model_id)
        endpoint = (
            None if record is not None else session.get(ExternalEndpoint, descriptor.model_id)
        )
    if record is not None:
        return _GenerationIdentity(
            provider_kind="local_model",
            model_id=descriptor.model_id,
            display_name=record.display_name,
            version=descriptor.runtime_version,
            digest=record.sha256_hash,
            context_tokens=descriptor.context_tokens,
        )
    if endpoint is not None:
        return _GenerationIdentity(
            provider_kind="external_endpoint",
            model_id=descriptor.model_id,
            display_name=endpoint.display_name,
            version=descriptor.runtime_version,
            digest=None,
            context_tokens=descriptor.context_tokens,
        )
    return _GenerationIdentity(
        provider_kind="external_endpoint",
        model_id=descriptor.model_id,
        display_name=descriptor.model_id,
        version=descriptor.runtime_version,
        digest=None,
        context_tokens=descriptor.context_tokens,
    )


def _resolve_embedding_identity(
    database: Database, provider: EmbeddingCapable
) -> _EmbeddingIdentity:
    """§4.8, embedding role. A local `model_file` row supplies the pinned
    dimensions (learn-and-pin) and the weights digest; NULL dimensions
    fail closed `embedding_model_not_ready` (never guess a dimension — a
    wrong one poisons the digest and every vector). NULL
    normalization/metric take the reserved defaults (`'l2'`/`'cosine'`,
    the D-025 config defaults). An endpoint row supplies its display_name
    and backend; dimensions come from the OBSERVED descriptor (an
    endpoint reports dimensions only after one successful embed — the
    role's health check performs one — so an unprobed endpoint fails
    closed the same way), normalization is assumed `'none'` (the endpoint
    server owns its normalization; cosine is scale-invariant) and the
    metric `'cosine'`. No backing record at all: the §4.8 fallback
    display name cannot produce a config identity (no weights digest, no
    endpoint base_url) → fail closed `embedding_model_not_ready`."""
    descriptor = provider.describe()
    with database.session() as session:
        record = session.get(ModelFile, descriptor.model_id)
        endpoint = (
            None if record is not None else session.get(ExternalEndpoint, descriptor.model_id)
        )
    if record is not None:
        dimensions = record.embedding_dimensions
        if dimensions is None or dimensions <= 0:
            raise RunStartupError("embedding_model_not_ready")
        return _EmbeddingIdentity(
            provider_kind="local_model",
            model_id=descriptor.model_id,
            display_name=record.display_name,
            version=descriptor.runtime_version,
            digest=record.sha256_hash,
            backend="llama_cpp",
            endpoint_base_url=None,
            dimensions=dimensions,
            normalization=record.embedding_normalization or "l2",
            similarity_metric=record.embedding_similarity_metric or "cosine",
        )
    if endpoint is not None:
        dimensions = descriptor.embedding_dimensions
        if dimensions is None or dimensions <= 0:
            raise RunStartupError("embedding_model_not_ready")
        return _EmbeddingIdentity(
            provider_kind="external_endpoint",
            model_id=descriptor.model_id,
            display_name=endpoint.display_name,
            version=descriptor.runtime_version,
            digest=None,
            backend=endpoint.backend,
            endpoint_base_url=endpoint.base_url,
            dimensions=dimensions,
            normalization="none",
            similarity_metric="cosine",
        )
    raise RunStartupError("embedding_model_not_ready")


def _embedding_input_cap(provider: EmbeddingCapable) -> int | None:
    """The §4.2 head-cap char budget for this run's embedding provider,
    derived from the provider's DECLARED context limit (`describe()` never
    raises): `context_tokens x EMBEDDING_CHARS_PER_TOKEN`. Unknown/zero
    (external endpoints report 0) → None — the endpoint owns its input
    limits, and an oversized input then fails closed at the provider
    instead of being trimmed against a fabricated budget. S8-10: the live
    integration battery measured the real embedding child refusing any
    input past its physical batch, so the local launch also pins
    `--ubatch-size` to the declared context and this cap keeps every
    embedding input inside it."""
    return embedding_char_budget(provider.describe().context_tokens)


# --- claim / per-section work structures --------------------------------------


@dataclass(frozen=True)
class _SectionWork:
    """One intended section of the claimed run."""

    result_row_id: str
    section_id: str
    locator: str
    content: str
    sequence_index: int


@dataclass(frozen=True)
class _Claim:
    """Everything one run's execution reads from the claim transaction
    (the snapshot is immutable for the run — no mid-run drift)."""

    run_id: str
    artifact_id: str
    snapshot: FrameworkTextSnapshot
    sections: tuple[_SectionWork, ...]
    generation_identity: _GenerationIdentity
    embedding: _EmbeddingIdentity
    digest: str
    target_vectors: dict[str, tuple[float, ...]]
    config: RetrievalConfig
    #: (control uuid, enhancement uuid | None) → the target's snapshot row.
    target_by_pair: dict[tuple[str, str | None], TargetText]
    #: control identifier → control uuid (persistence mapping).
    control_uuid_by_identifier: dict[str, str]
    #: (control identifier, enhancement identifier) → enhancement uuid.
    enhancement_uuid_by_pair: dict[tuple[str, str], str]
    #: enhancement identifier → parent control identifier (rule V4).
    enhancement_parents: dict[str, str]


class AnalysisCoordinator:
    """Owns the executor for one database + runtime manager. The app
    constructs ONE instance (one executor thread per process, spec §2.2);
    tests construct one per fixture and either use the inline seam
    (`run_pending_sync`) or the real thread."""

    def __init__(
        self, database: Database, manager: ModelRuntimeManager, *, execute_inline: bool = False
    ) -> None:
        self._database = database
        self._manager = manager
        self._execute_inline = execute_inline
        self._wake = threading.Event()
        self._stopping = False
        self._thread: threading.Thread | None = None
        self._thread_lock = threading.Lock()

    # --- lifecycle ------------------------------------------------------------

    def enqueue(self, run_id: str) -> None:
        """Wake the executor (starting it lazily on the first enqueue).
        Inline mode records nothing: tests drive `run_pending_sync`
        explicitly so execution stays deterministic."""
        if self._execute_inline or self._stopping:
            return
        with self._thread_lock:
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._run_loop, name="analysis-coordinator", daemon=True
                )
                self._thread.start()
        self._wake.set()

    def run_pending_sync(self) -> int:
        """The deterministic test seam: claim + execute until no queued
        run remains. Returns the number of runs processed."""
        processed = 0
        while self._claim_and_execute_one():
            processed += 1
        return processed

    def shutdown(self) -> None:
        """Stop the executor thread (fixture teardown / process exit).
        In-flight model calls finish or fail on their own; no run is
        touched (a killed process is the sweep's case, not this one)."""
        self._stopping = True
        self._wake.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=5.0)

    def _run_loop(self) -> None:
        while not self._stopping:
            if not self._claim_and_execute_one():
                self._wake.wait(_IDLE_WAIT_S)
                self._wake.clear()

    def _claim_and_execute_one(self) -> bool:
        run_id = self._next_queued_run_id()
        if run_id is None:
            return False
        self._execute_run(run_id)
        return True

    def _next_queued_run_id(self) -> str | None:
        with self._database.session() as session:
            row: Any = session.execute(
                select(AnalysisRun.id)
                .where(AnalysisRun.status == "queued")
                .order_by(AnalysisRun.created_at, AnalysisRun.id)
                .limit(1)
            ).first()
            return None if row is None else str(row[0])

    # --- run execution ----------------------------------------------------------

    def _execute_run(self, run_id: str) -> None:
        """One claimed run, §7.1. Every failure path is the mapped,
        sanitized startup failure (§2.3) — the two guarded updates in
        `_fail_run` cover both the not-yet-claimed (`queued`) and the
        claimed (`running`) states honestly."""
        try:
            generation = self._captured_provider("generation", "model_not_ready")
            generation_identity = _resolve_generation_identity(self._database, generation)
            embedding = self._captured_provider("embedding", "embedding_model_not_ready")
            embedding_identity = _resolve_embedding_identity(self._database, embedding)
            digest = config_digest(embedding_identity.config_identity())
            claim = self._claim(run_id, generation_identity, embedding_identity, digest)
            if claim is None:
                # Cancelled between the queue read and the claim: the
                # cancel transaction won, nothing left to do.
                return
            # Provider I/O OUTSIDE the claim transaction (§4.4): bring the
            # index to the complete set, then load the target vectors once.
            # Every input is head-capped at the §4.2 budget derived from
            # the embedding provider's declared context (S8-10).
            ensure_vectors(
                self._database,
                embedding,
                embedding_identity.config_identity(),
                needed_subjects(
                    claim.snapshot,
                    [(work.section_id, work.content) for work in claim.sections],
                ),
                max_input_chars=_embedding_input_cap(embedding),
            )
            claim.target_vectors.update(
                load_vectors(
                    self._database,
                    config_digest=digest,
                    pairs=[
                        (target.subject_kind, target.vector_subject_id)
                        for target in claim.snapshot.targets
                    ],
                    dimensions=embedding_identity.dimensions,
                )
            )
            self._run_sections(claim, generation, embedding)
        except RunStartupError as exc:
            self._fail_run(run_id, exc.stop_reason)
        except EmbeddingIndexError as exc:
            self._fail_run(run_id, exc.category)
        except Exception:
            self._fail_run(run_id, "coordinator_error")

    def _captured_provider(self, role: Literal["generation", "embedding"], stop_reason: str) -> Any:
        """The §7.2 guard race at claim: the role was emptied between the
        create-time peek and this capture (a concurrent stop/switch won)
        — the mapped startup failure is the honest answer (the S7-04
        guard-race precedent). The captured object IS the run's provider
        for the whole run."""
        provider = self._manager.get(role)
        if provider is None:
            raise RunStartupError(stop_reason)
        return provider

    def _claim(
        self,
        run_id: str,
        generation_identity: _GenerationIdentity,
        embedding_identity: _EmbeddingIdentity,
        digest: str,
    ) -> _Claim | None:
        """The claim transaction (§7.1): `queued → running` + `started_at`
        + the identity columns in ONE guarded UPDATE (identity immutable
        from then on), then the framework-text snapshot + the intended
        sections inside the same transaction. Returns None when the run
        was cancelled concurrently (the guarded UPDATE hit zero rows)."""
        with self._database.session(write=True) as session:
            claimed = session.execute(
                update(AnalysisRun)
                .where(AnalysisRun.id == run_id, AnalysisRun.status == "queued")
                .values(
                    status="running",
                    started_at=utc_now(),
                    model_provider=generation_identity.provider_kind,
                    model_id=generation_identity.model_id,
                    model_display_name=generation_identity.display_name,
                    model_version=generation_identity.version,
                    model_digest=generation_identity.digest,
                    embedding_model_provider=embedding_identity.provider_kind,
                    embedding_model_id=embedding_identity.model_id,
                    embedding_model_display_name=embedding_identity.display_name,
                    embedding_model_version=embedding_identity.version,
                    embedding_model_digest=embedding_identity.digest,
                    embedding_dimensions=embedding_identity.dimensions,
                    embedding_normalization=embedding_identity.normalization,
                    embedding_similarity_metric=embedding_identity.similarity_metric,
                    embedding_config_version=digest,
                )
            )
            if _rowcount(claimed) != 1:
                return None
            run = session.get(AnalysisRun, run_id)
            if run is None:  # RESTRICT FK: unreachable; fail closed
                return None
            # The snapshot is taken INSIDE the claim transaction (pure
            # reads); a vanished release is the mapped startup failure.
            try:
                snapshot = snapshot_framework_text(session, run.catalog_release_id)
            except FrameworkTextError as exc:
                raise RunStartupError(exc.category) from exc
            rows: Sequence[Any] = session.execute(
                select(
                    AnalysisRunSectionResult.id,
                    ArtifactSection.id,
                    ArtifactSection.locator,
                    ArtifactSection.content,
                    ArtifactSection.sequence_index,
                )
                .join(
                    ArtifactSection,
                    ArtifactSection.id == AnalysisRunSectionResult.artifact_section_id,
                )
                .where(AnalysisRunSectionResult.analysis_run_id == run_id)
                .order_by(ArtifactSection.sequence_index)
            ).all()
            sections = tuple(
                _SectionWork(
                    result_row_id=row[0],
                    section_id=row[1],
                    locator=row[2],
                    content=row[3],
                    sequence_index=row[4],
                )
                for row in rows
            )
            return _build_claim(
                run, snapshot, sections, generation_identity, embedding_identity, digest
            )

    # --- section loop -------------------------------------------------------------

    def _run_sections(
        self,
        claim: _Claim,
        generation: GenerationCapable,
        embedding: EmbeddingCapable,
    ) -> None:
        for work in claim.sections:
            if cancel_requested(claim.run_id):
                self._cancel_running(claim.run_id)
                return
            self._mark_section_running(claim.run_id, work.result_row_id)
            if not self._execute_section(claim, work, generation, embedding):
                # Cancellation honored between retries: the in-flight
                # section stays `running` (§4.7's rows-left-as-they-are
                # honesty; D5 preserves the completed results).
                self._cancel_running(claim.run_id)
                return
        self._finish_run(claim)

    def _mark_section_running(self, run_id: str, result_row_id: str) -> None:
        """The per-section `pending → running` mark with `started_at`
        (§3.2) — its own small transaction, guarded to `pending` so a
        re-entry can never rewrite a terminal row."""
        with self._database.session(write=True) as session:
            session.execute(
                update(AnalysisRunSectionResult)
                .where(
                    AnalysisRunSectionResult.id == result_row_id,
                    AnalysisRunSectionResult.analysis_run_id == run_id,
                    AnalysisRunSectionResult.outcome == "pending",
                )
                .values(outcome="running", started_at=utc_now())
            )

    def _execute_section(
        self,
        claim: _Claim,
        work: _SectionWork,
        generation: GenerationCapable,
        embedding: EmbeddingCapable,
    ) -> bool:
        """One section, §2.1 F–K. Returns False only when cancellation was
        honored between retries (the section row stays `running`). Every
        failure lands in `_complete_section` with a sanitized category —
        nothing raises past this frame."""
        attempts = [0]
        try:
            section_vector = self._section_vector(claim, work, embedding)
            retrieval = retrieve_for_section(
                section_text=work.content,
                targets=claim.snapshot.targets,
                target_vectors=claim.target_vectors,
                section_vector=section_vector,
                metric=claim.embedding.similarity_metric,
                config=claim.config,
            )
            # Supplied-target rows persist BEFORE any LLM call, in their
            # own transaction (the A2 audit record; the documented
            # deviation from §2.1 stage K's single-tx wording).
            self._persist_supplied_targets(claim, work, retrieval)
            if not retrieval.targets:
                self._complete_section(
                    claim, work, outcome="no_candidates_retrieved", category=None, attempts=0
                )
                return True
            # A2: a supplied target whose OWN official text is missing
            # fails the section before inference (attempt_count stays 0 —
            # the model was never reached). A missing PARENT text rides
            # as an empty context block; it is not this target's text.
            if any(
                not claim.target_by_pair[(scored.control_id, scored.enhancement_id)].text.strip()
                for scored in retrieval.targets
            ):
                self._complete_section(
                    claim, work, outcome="failed", category="framework_data_missing", attempts=0
                )
                return True
            user_prompt = self._assemble_prompt(claim, work, retrieval)
            # The §5.5 capacity check (PD-030): a token-accounting
            # provider is authoritative (real tokenizer counts against
            # context − output reservation); a provider without
            # accounting keeps the legacy char budget, byte-identical.
            # Either refusal is explicit `context_too_small` at
            # attempt_count 0 — the model is never reached, and the
            # supplied-target rows are already persisted above (A2).
            # Accounting never raises (the protocol contract), but an
            # unexpected bug still lands in the fail-closed
            # `server_error` handler below — never a crash past the
            # executor.
            account = (
                generation.account_prompt(SYSTEM_PROMPT, user_prompt)
                if isinstance(generation, PromptAccountingCapable)
                else None
            )
            if account is not None:
                if not account.fits:
                    logger.warning(
                        "analysis_prompt_over_budget",
                        # T-10: sanitized numbers + mode labels only —
                        # never prompt content.
                        extra=account_log_fields(account),
                    )
                    self._complete_section(
                        claim, work, outcome="failed", category="context_too_small", attempts=0
                    )
                    return True
            elif len(user_prompt) > effective_char_budget(claim.generation_identity.context_tokens):
                self._complete_section(
                    claim, work, outcome="failed", category="context_too_small", attempts=0
                )
                return True
            return self._generation_loop(claim, work, generation, user_prompt, retrieval, attempts)
        except EmbeddingIndexError:
            # The §4.6 mid-section embedding bucket: the on-demand
            # section-vector path failed (the claim-time path is the
            # run-level startup failure instead).
            self._complete_section(
                claim, work, outcome="failed", category="embedding_failed", attempts=attempts[0]
            )
            return True
        except Exception:
            # An unexpected internal failure is the fail-closed sanitized
            # category — never content, never a re-raise past the
            # executor (T-10; the executor must keep driving the run).
            self._complete_section(
                claim, work, outcome="failed", category="server_error", attempts=attempts[0]
            )
            return True

    def _section_vector(
        self, claim: _Claim, work: _SectionWork, embedding: EmbeddingCapable
    ) -> tuple[float, ...]:
        """The section's vector, read through the D-023 index FRESH per
        section (a mid-run miss is reachable and re-embeds on demand —
        provider I/O outside any transaction, with the CLAIMED provider).
        Any index failure on this per-section path is the §4.6
        `embedding_failed` bucket."""
        vectors = load_vectors(
            self._database,
            config_digest=claim.digest,
            pairs=[("section", work.section_id)],
            dimensions=claim.embedding.dimensions,
        )
        vector = vectors.get(work.section_id)
        if vector is not None:
            return vector
        try:
            ensure_vectors(
                self._database,
                embedding,
                claim.embedding.config_identity(),
                [VectorSubject("section", work.section_id, None, work.content)],
                max_input_chars=_embedding_input_cap(embedding),
            )
            vectors = load_vectors(
                self._database,
                config_digest=claim.digest,
                pairs=[("section", work.section_id)],
                dimensions=claim.embedding.dimensions,
            )
            vector = vectors.get(work.section_id)
        except EmbeddingIndexError as exc:
            raise EmbeddingIndexError("embedding_failed") from exc
        if vector is None:
            raise EmbeddingIndexError("embedding_failed")
        return vector

    def _assemble_prompt(self, claim: _Claim, work: _SectionWork, retrieval: Any) -> str:
        """The §5.2 prompt in IDENTIFIER space, built from the snapshot
        (never from model memory). Each placeholder gets its natural
        referent: the outer control fields carry the pair's control (the
        parent, for enhancement targets), and the bracketed region adds
        the enhancement fields plus the verbatim `parent_control_text`
        field (A1's "plus the parent control text")."""
        targets: list[SuppliedTarget] = []
        for order, scored in enumerate(retrieval.targets):
            target = claim.target_by_pair[(scored.control_id, scored.enhancement_id)]
            if target.enhancement_id is not None:
                parent = claim.target_by_pair[(target.control_id, None)]
                targets.append(
                    SuppliedTarget(
                        n=order + 1,
                        control_identifier=parent.identifier,
                        control_title=parent.title,
                        control_text=parent.text,
                        enhancement_identifier=target.identifier,
                        enhancement_title=target.title,
                        enhancement_text=target.text,
                        parent_control_text=parent.text,
                    )
                )
            else:
                targets.append(
                    SuppliedTarget(
                        n=order + 1,
                        control_identifier=target.identifier,
                        control_title=target.title,
                        control_text=target.text,
                    )
                )
        return render_user_prompt(
            framework_name=claim.snapshot.framework_id,
            framework_version=claim.snapshot.framework_version,
            section_id=work.section_id,
            locator=work.locator,
            section_text=work.content,
            targets=targets,
        )

    def _generation_loop(
        self,
        claim: _Claim,
        work: _SectionWork,
        generation: GenerationCapable,
        user_prompt: str,
        retrieval: Any,
        attempts: list[int],
    ) -> bool:
        """The §6 retry loop: ≤2 attempts, retry ONCE on a deterministic
        rejection or a provider `schema_validation_failed`/
        `invalid_output`, never on anything else. Cancellation is honored
        before each attempt (§7.1). Returns False when cancellation was
        honored."""
        supplied_pairs: list[tuple[str, str | None]] = []
        for scored in retrieval.targets:
            target = claim.target_by_pair[(scored.control_id, scored.enhancement_id)]
            if target.enhancement_id is None:
                supplied_pairs.append((target.identifier, None))
            else:
                supplied_pairs.append(
                    (claim.enhancement_parents[target.identifier], target.identifier)
                )
        while True:
            if cancel_requested(claim.run_id):
                return False
            attempts[0] += 1
            try:
                structured = generation.generate(
                    user_prompt,
                    MAPPING_JSON_SCHEMA,
                    timeout_s=EVALUATION_CALL_TIMEOUT_S,
                    system_prompt=SYSTEM_PROMPT,
                )
            except ModelRuntimeError as exc:
                retryable = exc.code in _RETRYABLE_RUNTIME_CODES
                category = (
                    "invalid_output"
                    if retryable
                    else _RUNTIME_CODE_TO_FAILURE_CATEGORY.get(exc.code, _UNMAPPED_FAILURE_CATEGORY)
                )
                if retryable and attempts[0] < MAX_GENERATION_ATTEMPTS:
                    continue
                self._complete_section(
                    claim, work, outcome="failed", category=category, attempts=attempts[0]
                )
                return True
            try:
                items = validate_mapping_output(
                    structured.data,
                    supplied=supplied_pairs,
                    section_id=work.section_id,
                    enhancement_parents=claim.enhancement_parents,
                )
            except MappingValidationError:
                if attempts[0] < MAX_GENERATION_ATTEMPTS:
                    continue
                self._complete_section(
                    claim,
                    work,
                    outcome="failed",
                    category="invalid_output",
                    attempts=attempts[0],
                )
                return True
            self._persist_candidates(claim, work, items, attempts[0])
            return True

    def _persist_supplied_targets(self, claim: _Claim, work: _SectionWork, retrieval: Any) -> None:
        """The auditable supplied set (§3.3), one transaction, BEFORE any
        LLM call and regardless of the section's later outcome."""
        with self._database.session(write=True) as session:
            for order, scored in enumerate(retrieval.targets):
                session.add(
                    AnalysisRunSectionTarget(
                        id=str(uuid.uuid4()),
                        analysis_run_id=claim.run_id,
                        artifact_section_id=work.section_id,
                        control_id=scored.control_id,
                        enhancement_id=scored.enhancement_id,
                        supplied_order=order,
                    )
                )

    def _persist_candidates(
        self, claim: _Claim, work: _SectionWork, items: Sequence[dict[str, Any]], attempts: int
    ) -> None:
        """The §6 accepted output → the ONE terminal transaction: candidate
        rows + citation rows + the section outcome + `attempt_count`
        (§7.1). Every candidate starts `needs_review` by the ABSENCE of
        any decision row — the pipeline writes none (AI_PIPELINE §10)."""
        with self._database.session(write=True) as session:
            for item in items:
                control_uuid = claim.control_uuid_by_identifier[item["control_id"]]
                enhancement_uuid = (
                    None
                    if item["enhancement_id"] is None
                    else claim.enhancement_uuid_by_pair[
                        (item["control_id"], item["enhancement_id"])
                    ]
                )
                candidate = MappingCandidate(
                    id=str(uuid.uuid4()),
                    artifact_id=claim.artifact_id,
                    analysis_run_id=claim.run_id,
                    source="ai",
                    control_id=control_uuid,
                    enhancement_id=enhancement_uuid,
                    relationship_type=item["relationship_type"],
                    confidence=float(item["confidence"]),
                    # V8 validated the stripped bound; the spec stores the
                    # summary stripped (§6 accepted-output note).
                    reasoning_summary=item["reasoning_summary"].strip(),
                    retrieval_method="hybrid",
                )
                session.add(candidate)
                session.add(
                    MappingCandidateSection(
                        mapping_candidate_id=candidate.id,
                        artifact_section_id=work.section_id,
                    )
                )
            row = session.get(AnalysisRunSectionResult, work.result_row_id)
            if row is None:  # unreachable: the row is the loop's own
                raise AnalysisError("server_error")
            row.outcome = "evaluated_with_mappings" if items else "evaluated_no_mappings"
            row.failure_category = None
            row.attempt_count = attempts
            row.completed_at = utc_now()

    def _complete_section(
        self,
        claim: _Claim,
        work: _SectionWork,
        *,
        outcome: str,
        category: str | None,
        attempts: int,
    ) -> None:
        """One terminal section outcome in its own transaction."""
        with self._database.session(write=True) as session:
            row = session.get(AnalysisRunSectionResult, work.result_row_id)
            if row is None:  # unreachable: the row is the loop's own
                return
            row.outcome = outcome
            row.failure_category = category
            row.attempt_count = attempts
            row.completed_at = utc_now()

    # --- run transitions ------------------------------------------------------------

    def _finish_run(self, claim: _Claim) -> None:
        """The final aggregation transaction (§7.1) over the FULL intended
        set. Cancellation preempts aggregation (§2.3)."""
        if cancel_requested(claim.run_id):
            self._cancel_running(claim.run_id)
            return
        with self._database.session(write=True) as session:
            run = session.get(AnalysisRun, claim.run_id)
            if run is None or run.status != "running":
                _clear_cancellation(claim.run_id)
                return
            rows: Sequence[Any] = session.execute(
                select(
                    ArtifactSection.sequence_index,
                    AnalysisRunSectionResult.outcome,
                    AnalysisRunSectionResult.failure_category,
                )
                .join(
                    ArtifactSection,
                    ArtifactSection.id == AnalysisRunSectionResult.artifact_section_id,
                )
                .where(AnalysisRunSectionResult.analysis_run_id == claim.run_id)
                .order_by(ArtifactSection.sequence_index)
            ).all()
            status, stop_reason = aggregate_run_status([(row[0], row[1], row[2]) for row in rows])
            run.status = status
            run.stop_reason = stop_reason
            run.completed_at = utc_now()
        _clear_cancellation(claim.run_id)

    def _cancel_running(self, run_id: str) -> None:
        """The executor's `running → cancelled` transition (§7.3):
        completed section results and candidates are preserved; the
        in-flight (if any) section stays `running`; unattempted rows stay
        `pending` (D5)."""
        with self._database.session(write=True) as session:
            session.execute(
                update(AnalysisRun)
                .where(AnalysisRun.id == run_id, AnalysisRun.status == "running")
                .values(status="cancelled", stop_reason="cancelled_by_user", completed_at=utc_now())
            )
        _clear_cancellation(run_id)

    def _fail_run(self, run_id: str, stop_reason: str) -> None:
        """A run-level failure with the mapped sanitized stop reason
        (§2.3): the guarded updates cover both the not-yet-claimed
        (`queued`, e.g. a guard race) and the claimed (`running`, e.g. an
        embedding-index failure after claim) states; a run cancelled
        concurrently matches neither and is left alone. An off-vocabulary
        stop reason (a contract violation) fails closed into
        `coordinator_error` — the CHECK constraint never fires on live
        data."""
        if stop_reason not in ANALYSIS_STOP_REASONS:
            stop_reason = "coordinator_error"
        with self._database.session(write=True) as session:
            queued = session.execute(
                update(AnalysisRun)
                .where(AnalysisRun.id == run_id, AnalysisRun.status == "queued")
                .values(status="failed", stop_reason=stop_reason, completed_at=utc_now())
            )
            if _rowcount(queued) != 1:
                session.execute(
                    update(AnalysisRun)
                    .where(AnalysisRun.id == run_id, AnalysisRun.status == "running")
                    .values(status="failed", stop_reason=stop_reason, completed_at=utc_now())
                )


# --- claim index construction (module-level pure helper) -----------------------


def _build_claim(
    run: AnalysisRun,
    snapshot: FrameworkTextSnapshot,
    sections: tuple[_SectionWork, ...],
    generation_identity: _GenerationIdentity,
    embedding_identity: _EmbeddingIdentity,
    digest: str,
) -> _Claim:
    """The identifier↔uuid maps and the per-pair target index, built once
    from the snapshot (the validator works in identifier space;
    persistence maps back to uuid keys). The snapshot orders every
    control before its own enhancements, so the parent lookup below is
    always populated."""
    target_by_pair: dict[tuple[str, str | None], TargetText] = {}
    control_uuid_by_identifier: dict[str, str] = {}
    control_identifier_by_uuid: dict[str, str] = {}
    enhancement_uuid_by_pair: dict[tuple[str, str], str] = {}
    enhancement_parents: dict[str, str] = {}
    for target in snapshot.targets:
        target_by_pair[(target.control_id, target.enhancement_id)] = target
        if target.enhancement_id is None:
            control_uuid_by_identifier[target.identifier] = target.control_id
            control_identifier_by_uuid[target.control_id] = target.identifier
        else:
            enhancement_uuid_by_pair[
                (control_identifier_by_uuid[target.control_id], target.identifier)
            ] = target.enhancement_id
            enhancement_parents[target.identifier] = control_identifier_by_uuid[target.control_id]
    return _Claim(
        run_id=run.id,
        artifact_id=run.artifact_id,
        snapshot=snapshot,
        sections=sections,
        generation_identity=generation_identity,
        embedding=embedding_identity,
        digest=digest,
        target_vectors={},
        config=DEFAULT_RETRIEVAL_CONFIG,
        target_by_pair=target_by_pair,
        control_uuid_by_identifier=control_uuid_by_identifier,
        enhancement_uuid_by_pair=enhancement_uuid_by_pair,
        enhancement_parents=enhancement_parents,
    )
