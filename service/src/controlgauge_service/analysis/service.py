"""The analysis-run service: the pre-executor route actions (S8_SPEC
§7.2-§7.5).

One entry point per route action: `create_run` (§7.2 guards + the atomic
create transaction + enqueue), `cancel_run` (§7.3), `supersede_run`
(§7.4), `record_decision` / `decision_history` (§7.5). Guards run in spec
order and raise `AnalysisGuardError` BEFORE any row exists — those are
the only exceptions the route layer (S8-06) maps to HTTP errors; a
`ValueError` here is defense in depth for direct service callers (the
route owns the HTTP contract, the S7 `correct` precedent).

Transaction discipline (one `BEGIN IMMEDIATE` per semantic step):
create, cancel-queued, supersede and decision-write are each ONE write
transaction; the create transaction inserts the run row AND its one
`pending` section-result row per intended section together (D-025: a
run never exists without its full intended set). The enqueue call happens
AFTER the create transaction commits — provider/executor I/O is never
under a database transaction.

T-10: nothing here logs, and no guard message ever carries artifact,
framework or model content — the exception carries the fixed code alone.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import func, select

from controlgauge_service.db import Database
from controlgauge_service.db.base import utc_now
from controlgauge_service.db.models import (
    ANALYSIS_RUN_STATUSES,
    CHUNKER_VERSION,
    DECISION_NOTES_MAX,
    DECISION_STATUSES,
    LOCAL_ANALYST_ID,
    AnalysisRun,
    AnalysisRunSectionResult,
    AnalystDecision,
    Artifact,
    ArtifactSection,
    Assessment,
    CatalogRelease,
    MappingCandidate,
)
from controlgauge_service.model_runtime.manager import ModelRuntimeManager

from .coordinator import AnalysisCoordinator, request_cancellation
from .errors import AnalysisGuardError
from .framework_text import FrameworkTextError, snapshot_framework_text
from .prompt import PROMPT_TEMPLATE_VERSION
from .retrieval import DEFAULT_RETRIEVAL_CONFIG, RETRIEVAL_CONFIG_VERSION

__all__ = [
    "AnalystDecisionRecord",
    "AnalysisRunService",
]

#: A run in one of these has stopped: only these may be superseded
#: (§7.4 step 5). The complement of the two open statuses.
_TERMINAL_RUN_STATUSES = frozenset(ANALYSIS_RUN_STATUSES) - {"queued", "running"}
#: Only a successful replacement may supersede (§7.4 step 4, D-021).
_SUCCESSFUL_RUN_STATUSES = frozenset({"succeeded", "partially_succeeded"})
#: Defensive bound for the §7.4 cycle walk (step 6). The set-once pointer
#: invariant means a well-formed chain can never loop — a corrupted
#: database must not hang the request either, so the walk refuses beyond
#: the bound with the same fixed code.
_SUPERSESSION_WALK_LIMIT = 1000


@dataclass(frozen=True)
class AnalystDecisionRecord:
    """The read shape of one append-only decision row (§7.5; the route
    layer converts this to `AnalystDecisionOut` verbatim)."""

    id: str
    mapping_candidate_id: str
    revision: int
    status: str
    notes: str | None
    decided_by: str
    decided_at: datetime


class AnalysisRunService:
    """Owns the run-lifecycle actions for one database + runtime manager
    + coordinator. The coordinator must be constructed over the SAME
    database and manager (the app wires one of each); `create_run` hands
    newly created runs to it for execution."""

    def __init__(
        self, database: Database, manager: ModelRuntimeManager, coordinator: AnalysisCoordinator
    ) -> None:
        self._database = database
        self._manager = manager
        self._coordinator = coordinator

    # --- create (§7.2) -------------------------------------------------------------

    def create_run(self, artifact_id: str) -> str:
        """The §7.2 guards in order, then the atomic create transaction,
        then the enqueue. Returns the new run's id (the 202 body's key
        concern is the route layer's). Queuing is legitimate — one run at
        a time is NOT enforced here (D7's queued case); the executor
        serializes, and concurrent creates for one artifact are allowed
        (D-012, independent runs)."""
        self._text_and_framework_guards(artifact_id)
        self._model_guards()
        return self._create_run_rows(artifact_id)

    def _text_and_framework_guards(self, artifact_id: str) -> None:
        """§7.2 guards 1-2 in a read transaction: the artifact exists,
        has extractable text, and its assessment's pinned release carries
        at least one target with non-empty assembled official text. The
        release↔assessment framework cross-check fires here at the
        source (§3.6's invariant; the DB trigger covers writers, the
        service covers readers — documented deviation, defense in
        depth)."""
        with self._database.session() as session:
            artifact = session.get(Artifact, artifact_id)
            if artifact is None:
                raise AnalysisGuardError("artifact_not_found")
            if artifact.parse_status not in ("parsed", "partial") or artifact.section_count <= 0:
                raise AnalysisGuardError("analysis_no_text")
            assessment = session.get(Assessment, artifact.assessment_id)
            if assessment is None:  # RESTRICT FK: unreachable; fail closed
                raise AnalysisGuardError("artifact_not_found")
            release_id = assessment.catalog_release_id
            if release_id is None:
                raise AnalysisGuardError("analysis_framework_data_missing")
            try:
                snapshot = snapshot_framework_text(session, release_id)
            except FrameworkTextError:
                raise AnalysisGuardError("analysis_framework_data_missing") from None
            if snapshot.framework_id != assessment.framework_id:
                raise AnalysisGuardError("analysis_framework_data_missing")
            if not any(target.text.strip() for target in snapshot.targets):
                raise AnalysisGuardError("analysis_framework_data_missing")

    def _model_guards(self) -> None:
        """§7.2 guards 3-4 via `peek_status` — structural, no I/O under
        any lock (Sprint 5 review F1). `unhealthy` proceeds: the run will
        surface the honest sanitized failure if the child is truly gone
        (the S7-04 guard precedent)."""
        roles: tuple[tuple[Literal["generation", "embedding"], str], ...] = (
            ("generation", "analysis_model_not_ready"),
            ("embedding", "analysis_embedding_model_not_ready"),
        )
        for role, code in roles:
            if self._manager.peek_status(role).state not in ("ready", "unhealthy"):
                raise AnalysisGuardError(code)

    def _create_run_rows(self, artifact_id: str) -> str:
        """The atomic create transaction: the queued run row (its
        create-time identity columns: framework pin, constants, retrieval
        and prompt versions — the model identity columns stay NULL until
        the claim writes them once, migration 0010) AND one `pending`
        section-result row per intended section, together. The artifact /
        release / section facts are re-checked inside the write
        transaction (fail closed — the guards' read is not trusted across
        the interleave; same codes, so a lost race is indistinguishable
        from the guard's own answer)."""
        run_id = str(uuid.uuid4())
        with self._database.session(write=True) as session:
            artifact = session.get(Artifact, artifact_id)
            if artifact is None:
                raise AnalysisGuardError("artifact_not_found")
            if artifact.parse_status not in ("parsed", "partial") or artifact.section_count <= 0:
                raise AnalysisGuardError("analysis_no_text")
            assessment = session.get(Assessment, artifact.assessment_id)
            if assessment is None:  # RESTRICT FK: unreachable; fail closed
                raise AnalysisGuardError("artifact_not_found")
            release_id = assessment.catalog_release_id
            release = None if release_id is None else session.get(CatalogRelease, release_id)
            if (
                release_id is None
                or release is None
                or release.framework_id != (assessment.framework_id)
            ):
                raise AnalysisGuardError("analysis_framework_data_missing")
            section_ids: list[str] = list(
                session.scalars(
                    select(ArtifactSection.id)
                    .where(ArtifactSection.artifact_id == artifact_id)
                    .order_by(ArtifactSection.sequence_index)
                ).all()
            )
            if not section_ids:
                # Guard 1 checked the COUNT; the rows must exist too — a
                # drifted artifact (count > 0, no rows) must not create a
                # run with an empty intended set.
                raise AnalysisGuardError("analysis_no_text")
            session.add(
                AnalysisRun(
                    id=run_id,
                    artifact_id=artifact_id,
                    status="queued",
                    framework_id=release.framework_id,
                    catalog_release_id=release_id,
                    framework_version=release.version,
                    parser_version=artifact.parser_version,
                    chunker_version=CHUNKER_VERSION,
                    retrieval_top_n=DEFAULT_RETRIEVAL_CONFIG.top_n,
                    retrieval_config_version=RETRIEVAL_CONFIG_VERSION,
                    prompt_template_version=PROMPT_TEMPLATE_VERSION,
                    inference_settings=None,
                )
            )
            for section_id in section_ids:
                session.add(
                    AnalysisRunSectionResult(
                        id=str(uuid.uuid4()),
                        analysis_run_id=run_id,
                        artifact_section_id=section_id,
                        outcome="pending",
                    )
                )
        # Executor I/O strictly outside the create transaction.
        self._coordinator.enqueue(run_id)
        return run_id

    # --- cancellation (§7.3) ---------------------------------------------------------

    def cancel_run(self, run_id: str) -> str:
        """§7.3: a queued run is cancelled transactionally right here
        (the executor's claim query only selects `queued`, so it will
        skip it); a running run gets cancellation intent recorded (the
        executor honors it at the next section boundary or between
        retries); anything else is refused. Returns `"cancelled"` or
        `"cancel_requested"`. The whole decision is ONE write
        transaction: against a concurrent claim, either this transaction
        wins (the run is still `queued` and dies here) or the claim
        committed first (the status reads `running` and the intent path
        applies) — the executor's claim UPDATE hitting zero rows under a
        lost race skips the run honestly."""
        with self._database.session(write=True) as session:
            run = session.get(AnalysisRun, run_id)
            if run is None:
                raise AnalysisGuardError("run_not_found")
            if run.status == "queued":
                run.status = "cancelled"
                run.stop_reason = "cancelled_by_user"
                run.completed_at = utc_now()
                return "cancelled"
            if run.status == "running":
                action = "cancel_requested"
            else:
                raise AnalysisGuardError("analysis_run_not_cancellable")
        if action == "cancel_requested":
            request_cancellation(run_id)
        return action

    # --- supersession (§7.4) ---------------------------------------------------------

    def supersede_run(self, run_id: str, superseded_by_analysis_run_id: str) -> None:
        """§7.4's eight checks inside ONE `BEGIN IMMEDIATE` transaction,
        committing the set-once pointer (step 8). The older run's
        candidates and decisions stay untouched and queryable; no
        approval transfers (D-021, D10)."""
        with self._database.session(write=True) as session:
            run = session.get(AnalysisRun, run_id)
            replacement = session.get(AnalysisRun, superseded_by_analysis_run_id)
            if run is None or replacement is None:
                raise AnalysisGuardError("run_not_found")  # step 1
            if replacement.artifact_id != run.artifact_id:
                raise AnalysisGuardError("analysis_run_supersession_invalid")  # step 2 (D9)
            if replacement.id == run.id:
                raise AnalysisGuardError("analysis_run_supersession_invalid")  # step 3
            if replacement.status not in _SUCCESSFUL_RUN_STATUSES:
                raise AnalysisGuardError("analysis_run_supersession_invalid")  # step 4 (D-021)
            if run.status not in _TERMINAL_RUN_STATUSES:
                raise AnalysisGuardError("analysis_run_not_supersededable")  # step 5
            # Step 6: walking `superseded_by_analysis_run_id` from the
            # replacement must never return to `run_id` (a cycle through
            # the new edge has to pass through it).
            seen: set[str] = {run.id}
            cursor_id = replacement.superseded_by_analysis_run_id
            hops = 0
            while cursor_id is not None:
                if cursor_id == run.id or cursor_id in seen or hops >= _SUPERSESSION_WALK_LIMIT:
                    raise AnalysisGuardError("analysis_run_supersession_invalid")
                seen.add(cursor_id)
                cursor_row = session.get(AnalysisRun, cursor_id)
                if cursor_row is None:  # RESTRICT FK: unreachable; fail closed
                    raise AnalysisGuardError("analysis_run_supersession_invalid")
                cursor_id = cursor_row.superseded_by_analysis_run_id
                hops += 1
            if run.superseded_by_analysis_run_id is not None:
                raise AnalysisGuardError("analysis_run_supersession_invalid")  # step 7
            run.superseded_by_analysis_run_id = superseded_by_analysis_run_id  # step 8

    # --- analyst decisions (§7.5) ------------------------------------------------------

    def record_decision(
        self,
        candidate_id: str,
        *,
        status: str,
        notes: str | None,
        expected_revision: int,
    ) -> AnalystDecisionRecord:
        """The §7.5 optimistic-concurrency write: ONE `BEGIN IMMEDIATE`
        transaction reads the candidate's max revision (0 when none),
        refuses a stale `expected_revision` with the fixed conflict code
        (the route's body names the rule and the current revision —
        never the other writer's content), and inserts `revision = max +
        1` under the fixed `LOCAL_ANALYST_ID` placeholder identity.
        Status/notes checks here are defense in depth: a direct service
        caller must never be able to persist an off-vocabulary value."""
        if status not in DECISION_STATUSES:
            raise ValueError("decision status is not in the vocabulary")
        if notes is not None and len(notes) > DECISION_NOTES_MAX:
            raise ValueError("notes are longer than 2000 characters")
        with self._database.session(write=True) as session:
            if session.get(MappingCandidate, candidate_id) is None:
                raise AnalysisGuardError("candidate_not_found")
            current = session.scalar(
                select(func.max(AnalystDecision.revision)).where(
                    AnalystDecision.mapping_candidate_id == candidate_id
                )
            )
            revision = int(current or 0)
            if revision != expected_revision:
                raise AnalysisGuardError("decision_revision_conflict")
            row = AnalystDecision(
                id=str(uuid.uuid4()),
                mapping_candidate_id=candidate_id,
                revision=revision + 1,
                status=status,
                notes=notes,
                decided_by=LOCAL_ANALYST_ID,
                decided_at=utc_now(),
            )
            session.add(row)
            return _to_decision_record(row)

    def decision_history(self, candidate_id: str) -> list[AnalystDecisionRecord]:
        """The append-only history, revision DESC (§7.5 — never by
        `decided_at`; the out-of-order-`decided_at` test pins that the
        ordering is provably revision-based). A candidate with no
        decision row is `needs_review` by definition and has an empty
        history."""
        with self._database.session() as session:
            if session.get(MappingCandidate, candidate_id) is None:
                raise AnalysisGuardError("candidate_not_found")
            rows = session.scalars(
                select(AnalystDecision)
                .where(AnalystDecision.mapping_candidate_id == candidate_id)
                .order_by(AnalystDecision.revision.desc())
            ).all()
            return [_to_decision_record(row) for row in rows]


def _to_decision_record(row: AnalystDecision) -> AnalystDecisionRecord:
    return AnalystDecisionRecord(
        id=row.id,
        mapping_candidate_id=row.mapping_candidate_id,
        revision=row.revision,
        status=row.status,
        notes=row.notes,
        decided_by=row.decided_by,
        decided_at=row.decided_at,
    )
