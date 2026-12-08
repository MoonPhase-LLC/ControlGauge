"""S8-06: the analysis-run lifecycle routes over TestClient + seeded DB +
fake providers attached to the real manager + an inline (never-threaded)
coordinator.

Covers the §8 contract end to end: the 202 create (poll-handle body — the
choice pinned in `routes/analysis_runs.py`'s docstring), the exact
`AnalysisRunOut`/`SectionResultOut` key sets (drift is the enemy — the
Rust/TS mirrors compile against these same keys), the newest-first list
order, the §7.3 cancellation semantics and the §7.4 supersession matrix
at route level, and the fixed error texts. The executor here is INLINE:
`create` enqueues nothing, so every execution state below is either the
queued state the route itself produced or a directly seeded row (the
S8-05 coordinator tests own the executor's transitions).

Every id a route PATH or supersession BODY carries is a canonical UUID
here (the routes' canonical-UUID shape check precedes every semantic
answer, so readable ids like the service tests' "run-old" would 404);
ids that never cross a route (framework/release/assessment/section/
model-file ids) stay readable. The chain below is the coordinator tests'
chain re-keyed onto a canonical artifact id for exactly that reason.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from controlgauge_service.analysis import AnalysisCoordinator
from controlgauge_service.analysis.coordinator import _clear_cancellation, cancel_requested
from controlgauge_service.app import create_app
from controlgauge_service.config import Settings
from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.base import utc_now
from controlgauge_service.db.models import (
    AnalysisRun,
    AnalysisRunSectionResult,
    Artifact,
    ArtifactSection,
    Assessment,
    CatalogRelease,
    Control,
    ControlPart,
    Framework,
)
from controlgauge_service.model_runtime.errors import ModelRuntimeError
from controlgauge_service.model_runtime.manager import ModelRuntimeManager

from .conftest import VALID_TOKEN
from .test_analysis_coordinator import (
    _CONTROL_PROSE,
    _FakeEmbeddingProvider,
    _FakeGenerationProvider,
    _ready_output,
    _scripted_vectors,
    _seed_model_files,
)

AUTH = {"Authorization": f"Bearer {VALID_TOKEN}"}
_SHA = "a" * 64

#: T-10 tripwire: seeded evidence content that must surface in NO error body.
_ROUTE_MARK = "ZZ-ROUTE-TRIPWIRE-CONTENT-ZZ"

#: The route-visible ids (canonical UUIDs, fixed per test session).
ARTIFACT_ID = str(uuid.uuid4())
ARTIFACT_2_ID = str(uuid.uuid4())
RUN_OLD = str(uuid.uuid4())
RUN_NEW = str(uuid.uuid4())
RUN_NEWER = str(uuid.uuid4())
RUN_A = str(uuid.uuid4())
RUN_B = str(uuid.uuid4())
RUN_LIVE = str(uuid.uuid4())
RUN_OPEN = str(uuid.uuid4())
RUN_OTHER_ARTIFACT = str(uuid.uuid4())
#: The D-021 replacements (one per non-successful status).
RUN_REPLACEMENTS = {
    status: str(uuid.uuid4())
    for status in (
        "queued",
        "running",
        "failed",
        "cancelled",
        "interrupted",
    )
}

_RUN_KEYS = {
    "id",
    "artifact_id",
    "status",
    "stop_reason",
    "superseded_by_analysis_run_id",
    "model_provider",
    "model_display_name",
    "model_version",
    "model_digest",
    "embedding_model_provider",
    "embedding_model_display_name",
    "embedding_model_version",
    "embedding_model_digest",
    "embedding_dimensions",
    "embedding_normalization",
    "embedding_similarity_metric",
    "embedding_config_version",
    "framework_id",
    "framework_version",
    "parser_version",
    "chunker_version",
    "retrieval_top_n",
    "retrieval_config_version",
    "prompt_template_version",
    "created_at",
    "started_at",
    "completed_at",
    "section_results",
}

_SECTION_KEYS = {
    "id",
    "artifact_section_id",
    "locator",
    "sequence_index",
    "outcome",
    "failure_category",
    "attempt_count",
    "started_at",
    "completed_at",
    "supplied_target_count",
}

_STOP_FOR_STATUS = {
    "failed": "coordinator_error",
    "cancelled": "cancelled_by_user",
    "interrupted": "service_restart",
}


def _seed(database: Database, *rows: Any) -> None:
    with database.session(write=True) as session:
        for row in rows:
            session.add(row)


def _seed_chain(
    database: Database,
    *,
    section_content: str = _CONTROL_PROSE,
    with_control_part: bool = True,
    pin_release: bool = True,
) -> None:
    """The coordinator tests' chain re-keyed onto the canonical
    `ARTIFACT_ID` (one dependency LEVEL per write transaction: the
    flush-order rule). The control identifier stays `AC-1` so the
    coordinator tests' `_ready_output` cites it, and the section content
    defaults to the control prose so the scripted embedding vectors
    still retrieve it."""
    _seed(database, Framework(id="fw-routes", name="Test Framework", version="rev5"))
    _seed(
        database,
        CatalogRelease(
            id="rel-routes",
            framework_id="fw-routes",
            version="rev5",
            title="Release",
            source_format="test",
            source_file_name="catalog.json",
            source_sha256=_SHA,
            license_notice="notice",
            attribution="attribution",
            is_current=True,
        ),
    )
    _seed(
        database,
        Assessment(
            id="as-routes",
            framework_id="fw-routes",
            name="Assessment",
            catalog_release_id="rel-routes" if pin_release else None,
        ),
    )
    _seed(
        database,
        Artifact(
            id=ARTIFACT_ID,
            assessment_id="as-routes",
            filename="evidence.txt",
            sha256_hash=_SHA,
            size_bytes=120,
            format="txt",
            mime_type="text/plain",
            parse_status="parsed",
            section_count=1,
        ),
    )
    _seed(
        database,
        ArtifactSection(
            id="sec-0",
            artifact_id=ARTIFACT_ID,
            sequence_index=0,
            content=section_content,
            locator="p1",
        ),
    )
    _seed(
        database,
        Control(
            id="ctl-routes",
            framework_id="fw-routes",
            catalog_release_id="rel-routes",
            source_id="c-src",
            identifier="AC-1",
            title="Access Control Policy",
            position=0,
        ),
    )
    if with_control_part:
        _seed(
            database,
            ControlPart(
                id="part-routes",
                catalog_release_id="rel-routes",
                control_id="ctl-routes",
                position=0,
                name="statement",
                prose=_CONTROL_PROSE,
            ),
        )


def _insert_run(
    database: Database,
    run_id: str,
    *,
    artifact_id: str = ARTIFACT_ID,
    status: str = "queued",
    created_at: datetime | None = None,
) -> None:
    """A direct run row for the cancel/supersede/list matrices (the
    pairing CHECK forces a stop reason on every stopped-short status)."""
    _seed(
        database,
        AnalysisRun(
            id=run_id,
            artifact_id=artifact_id,
            status=status,
            stop_reason=_STOP_FOR_STATUS.get(status),
            created_at=created_at,
            framework_id="fw-routes",
            catalog_release_id="rel-routes",
            framework_version="rev5",
            chunker_version="sprint4-structural-v1",
            retrieval_top_n=8,
            retrieval_config_version="1",
            prompt_template_version="1",
        ),
    )


@pytest.fixture()
def env(tmp_path: Path) -> Iterator[SimpleNamespace]:
    """Database + manager + inline coordinator + app + client. Both fake
    providers are constructed but UNATTACHED, so each test attaches
    exactly the roles its guard case needs."""
    database = initialize_database(tmp_path)
    manager = ModelRuntimeManager(tmp_path / "llama-server")
    coordinator = AnalysisCoordinator(database, manager, execute_inline=True)
    app = create_app(
        Settings(session_token=VALID_TOKEN),
        database=database,
        model_runtime=manager,
        analysis_coordinator=coordinator,
    )
    client = TestClient(app)
    yield SimpleNamespace(
        client=client,
        database=database,
        manager=manager,
        coordinator=coordinator,
        generation=_FakeGenerationProvider(),
        embedding=_FakeEmbeddingProvider(scripted=_scripted_vectors()),
    )
    client.close()
    database.dispose()


def _attach_generation(env: SimpleNamespace) -> None:
    generation = env.generation
    assert generation is not None
    env.manager.attach("generation", generation, display_name=generation.descriptor.display_name)


def _attach_embedding(env: SimpleNamespace) -> None:
    embedding = env.embedding
    assert embedding is not None
    env.manager.attach("embedding", embedding, display_name=embedding.descriptor.display_name)


def _attach_both(env: SimpleNamespace) -> None:
    _attach_generation(env)
    _attach_embedding(env)


def _standard(env: SimpleNamespace) -> None:
    """The seeded chain + model files."""
    _seed_chain(env.database)
    _seed_model_files(env.database)


def _create(env: SimpleNamespace, artifact_id: str = ARTIFACT_ID) -> Any:
    return env.client.post(f"/artifacts/{artifact_id}/analysis-runs", headers=AUTH)


def _get_run(env: SimpleNamespace, run_id: str) -> Any:
    return env.client.get(f"/analysis-runs/{run_id}", headers=AUTH)


def _cancel(env: SimpleNamespace, run_id: str) -> Any:
    return env.client.post(f"/analysis-runs/{run_id}/cancellation", headers=AUTH)


def _supersede(env: SimpleNamespace, run_id: str, replacement_id: str) -> Any:
    return env.client.post(
        f"/analysis-runs/{run_id}/supersession",
        json={"superseded_by_analysis_run_id": replacement_id},
        headers=AUTH,
    )


# --- POST create: the 202 + the §7.2 guards -----------------------------------------


class TestCreateRoute:
    def test_create_answers_202_with_the_poll_handle(self, env: SimpleNamespace) -> None:
        _standard(env)
        _attach_both(env)

        response = _create(env)

        assert response.status_code == 202
        assert set(response.json()) == {"analysis_run_id"}  # the pinned poll handle
        run_id = response.json()["analysis_run_id"]
        with env.database.session() as session:
            run = session.get(AnalysisRun, run_id)
            assert run is not None
            assert run.status == "queued"
            assert run.artifact_id == ARTIFACT_ID
            results = list(session.scalars(select(AnalysisRunSectionResult)).all())
        assert len(results) == 1 and results[0].outcome == "pending"

    def test_create_guards_carry_the_fixed_codes_and_texts(self, env: SimpleNamespace) -> None:
        _standard(env)

        # No models attached: the generation guard (§7.2 order — the text
        # and framework guards pass first, generation before embedding).
        response = _create(env)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "analysis_model_not_ready"
        assert response.json()["error"]["message"] == (
            "Start a generation model, then run analysis."
        )

        # Generation only: the embedding guard.
        _attach_generation(env)
        response = _create(env)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "analysis_embedding_model_not_ready"
        assert response.json()["error"]["message"] == (
            "Start an embedding model, then run analysis."
        )

        # Both models, but no extractable text: the text guard.
        _attach_both(env)
        with env.database.session(write=True) as session:
            artifact = session.get(Artifact, ARTIFACT_ID)
            assert artifact is not None
            artifact.parse_status = "empty"
            artifact.section_count = 0
        response = _create(env)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "analysis_no_text"
        assert response.json()["error"]["message"] == (
            "This artifact has no extracted text to analyze."
        )

    def test_create_refuses_a_release_without_usable_text(self, env: SimpleNamespace) -> None:
        # The control exists but has no prose parts: no target with
        # non-empty assembled official text (guard 2).
        _seed_chain(env.database, with_control_part=False)
        _seed_model_files(env.database)
        _attach_both(env)

        response = _create(env)

        assert response.status_code == 409
        assert response.json()["error"]["code"] == "analysis_framework_data_missing"
        assert response.json()["error"]["message"] == (
            "The assessment's framework catalog has no usable control text; "
            "import a catalog first."
        )

    def test_create_refuses_an_unpinned_release_before_the_model_guards(
        self, env: SimpleNamespace
    ) -> None:
        """§7.2 order: no pinned release AND no models → the framework
        guard answers (the model guards never run). The unpinned state
        must be SEEDED (the Sprint 3 trigger refuses to un-pin)."""
        _seed_chain(env.database, with_control_part=False, pin_release=False)

        response = _create(env)

        assert response.status_code == 409
        assert response.json()["error"]["code"] == "analysis_framework_data_missing"

    def test_create_on_an_unknown_or_non_canonical_artifact_is_a_404(
        self, env: SimpleNamespace
    ) -> None:
        _standard(env)
        _attach_both(env)
        for artifact_id in [str(uuid.uuid4()), "not-a-uuid", str(uuid.uuid4()).upper()]:
            response = _create(env, artifact_id)
            assert response.status_code == 404, artifact_id
            assert response.json()["error"]["code"] == "artifact_not_found"
            assert response.json()["error"]["message"] == "The artifact was not found."

    def test_create_requires_authentication(self, env: SimpleNamespace) -> None:
        _standard(env)
        _attach_both(env)
        assert env.client.post(f"/artifacts/{ARTIFACT_ID}/analysis-runs").status_code == 401


# --- GET one run: the poll shape ------------------------------------------------------


class TestGetRunRoute:
    def test_a_queued_run_polls_with_the_exact_out_keys(self, env: SimpleNamespace) -> None:
        _standard(env)
        _attach_both(env)
        created = _create(env)
        assert created.status_code == 202
        run_id = created.json()["analysis_run_id"]

        response = _get_run(env, run_id)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == _RUN_KEYS  # §8, exactly
        assert body["id"] == run_id
        assert body["artifact_id"] == ARTIFACT_ID
        assert body["status"] == "queued"
        assert body["stop_reason"] is None
        assert body["superseded_by_analysis_run_id"] is None
        # Identity stays NULL until the claim writes it once (§7.1).
        assert body["model_provider"] is None and body["model_digest"] is None
        assert body["embedding_model_provider"] is None
        assert body["embedding_dimensions"] is None
        assert body["framework_id"] == "fw-routes" and body["framework_version"] == "rev5"
        assert body["chunker_version"] == "sprint9-heading-aware-v1"
        assert body["retrieval_top_n"] == 8
        assert body["started_at"] is None and body["completed_at"] is None
        assert len(body["section_results"]) == 1
        section = body["section_results"][0]
        assert set(section) == _SECTION_KEYS  # §8, exactly
        assert section["outcome"] == "pending"
        assert section["locator"] == "p1"  # resolved from the immutable section
        assert section["sequence_index"] == 0
        assert section["supplied_target_count"] == 0  # retrieval never ran
        assert section["attempt_count"] == 0

    def test_a_completed_run_polls_with_identity_and_supplied_counts(
        self, env: SimpleNamespace
    ) -> None:
        _standard(env)
        _attach_both(env)
        env.generation.enqueue(_ready_output("sec-0"))
        created = _create(env)
        run_id = created.json()["analysis_run_id"]
        assert env.coordinator.run_pending_sync() == 1

        response = _get_run(env, run_id)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == _RUN_KEYS
        assert body["status"] == "succeeded" and body["stop_reason"] is None
        # §4.8: the identity resolved data-driven from the backing row.
        assert body["model_provider"] == "local_model"
        assert body["model_display_name"] == "Test 7B GGUF"
        assert body["model_digest"] == "b" * 64
        assert body["embedding_model_display_name"] == "Test Embedder GGUF"
        assert body["embedding_dimensions"] == 4
        assert body["started_at"] is not None and body["completed_at"] is not None
        section = body["section_results"][0]
        assert section["outcome"] == "evaluated_with_mappings"
        assert section["failure_category"] is None
        assert section["attempt_count"] == 1
        assert section["supplied_target_count"] == 1  # the §3.3 audit row
        assert section["started_at"] is not None and section["completed_at"] is not None

    def test_a_failed_run_polls_with_its_sanitized_category(self, env: SimpleNamespace) -> None:
        _standard(env)
        _attach_both(env)
        env.generation.enqueue(ModelRuntimeError("transport_error"))
        created = _create(env)
        run_id = created.json()["analysis_run_id"]
        assert env.coordinator.run_pending_sync() == 1

        response = _get_run(env, run_id)

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "failed"
        assert body["stop_reason"] == "coordinator_error"
        section = body["section_results"][0]
        assert section["outcome"] == "failed"
        assert section["failure_category"] == "transport_error"

    def test_an_unknown_or_non_canonical_run_is_a_404(self, env: SimpleNamespace) -> None:
        for run_id in [str(uuid.uuid4()), "not-a-uuid", str(uuid.uuid4()).upper()]:
            response = _get_run(env, run_id)
            assert response.status_code == 404, run_id
            assert response.json()["error"]["code"] == "run_not_found"
            assert response.json()["error"]["message"] == "The analysis run was not found."


# --- GET list: newest first ------------------------------------------------------------


class TestListRoute:
    def test_list_is_newest_first_with_an_id_asc_tiebreak(self, env: SimpleNamespace) -> None:
        _standard(env)
        same_moment = datetime(2026, 12, 2, 10, 0, 0, tzinfo=UTC)
        newer = datetime(2026, 12, 2, 11, 0, 0, tzinfo=UTC)
        # List rows never cross a route path, so readable ids are fine
        # here; inserted b-before-a on purpose: the id-ASC tiebreak, not
        # the insert order, must decide the equal-`created_at` pair.
        _insert_run(env.database, "run-older-b", status="succeeded", created_at=same_moment)
        _insert_run(env.database, "run-older-a", status="succeeded", created_at=same_moment)
        _insert_run(env.database, "run-newest", status="failed", created_at=newer)

        response = env.client.get(f"/artifacts/{ARTIFACT_ID}/analysis-runs", headers=AUTH)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"artifact_id", "analysis_runs"}
        assert body["artifact_id"] == ARTIFACT_ID
        assert [run["id"] for run in body["analysis_runs"]] == [
            "run-newest",
            "run-older-a",
            "run-older-b",
        ]
        assert all(set(run) == _RUN_KEYS for run in body["analysis_runs"])
        assert body["analysis_runs"][0]["stop_reason"] == "coordinator_error"

    def test_list_of_an_artifact_without_runs_is_empty(self, env: SimpleNamespace) -> None:
        _standard(env)

        response = env.client.get(f"/artifacts/{ARTIFACT_ID}/analysis-runs", headers=AUTH)

        assert response.status_code == 200
        assert response.json() == {"artifact_id": ARTIFACT_ID, "analysis_runs": []}

    def test_list_of_an_unknown_artifact_is_a_404(self, env: SimpleNamespace) -> None:
        for artifact_id in [str(uuid.uuid4()), "not-a-uuid"]:
            response = env.client.get(f"/artifacts/{artifact_id}/analysis-runs", headers=AUTH)
            assert response.status_code == 404, artifact_id
            assert response.json()["error"]["code"] == "artifact_not_found"


# --- POST cancellation: §7.3 -----------------------------------------------------------


class TestCancelRoute:
    def test_cancel_queued_performs_the_transition_and_the_executor_skips(
        self, env: SimpleNamespace
    ) -> None:
        _standard(env)
        _attach_both(env)
        created = _create(env)
        run_id = created.json()["analysis_run_id"]

        response = _cancel(env, run_id)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == _RUN_KEYS  # the poll shape, per the pinned choice
        assert body["status"] == "cancelled"  # terminal — the poll loop stops
        assert body["stop_reason"] == "cancelled_by_user"
        assert body["completed_at"] is not None
        # The claim query only selects `queued`: the executor skips the
        # cancelled run and touches nothing.
        assert env.coordinator.run_pending_sync() == 0
        with env.database.session() as session:
            results = list(session.scalars(select(AnalysisRunSectionResult)).all())
        assert all(row.outcome == "pending" for row in results)

    def test_cancel_running_records_intent_and_stays_running(self, env: SimpleNamespace) -> None:
        _standard(env)
        _insert_run(env.database, RUN_LIVE, status="running")
        try:
            response = _cancel(env, RUN_LIVE)

            assert response.status_code == 200
            body = response.json()
            assert set(body) == _RUN_KEYS
            assert body["status"] == "running"  # the endpoint never performs this one
            assert body["stop_reason"] is None
            assert cancel_requested(RUN_LIVE)  # honored at the next section boundary
        finally:
            _clear_cancellation(RUN_LIVE)

    def test_a_second_cancel_after_the_run_went_terminal_is_a_409(
        self, env: SimpleNamespace
    ) -> None:
        """§7.3: the executor honors the intent with the transactional
        `running → cancelled` (S8-05's test scope); once terminal, the
        endpoint refuses. The direct row update here reproduces exactly
        the terminal state the honoring leaves (the inline executor never
        claims an already-`running` row)."""
        _standard(env)
        _insert_run(env.database, RUN_LIVE, status="running")
        assert _cancel(env, RUN_LIVE).status_code == 200
        _clear_cancellation(RUN_LIVE)
        with env.database.session(write=True) as session:
            run = session.get(AnalysisRun, RUN_LIVE)
            assert run is not None
            run.status = "cancelled"
            run.stop_reason = "cancelled_by_user"
            run.completed_at = utc_now()

        response = _cancel(env, RUN_LIVE)

        assert response.status_code == 409
        assert response.json()["error"]["code"] == "analysis_run_not_cancellable"
        assert response.json()["error"]["message"] == (
            "Only a queued or running analysis run can be cancelled."
        )

    def test_cancel_of_any_terminal_run_is_a_409(self, env: SimpleNamespace) -> None:
        _standard(env)
        for status in ("succeeded", "failed", "cancelled", "interrupted"):
            run_id = str(uuid.uuid4())
            _insert_run(env.database, run_id, status=status)
            response = _cancel(env, run_id)
            assert response.status_code == 409, status
            assert response.json()["error"]["code"] == "analysis_run_not_cancellable"

    def test_cancel_of_an_unknown_or_non_canonical_run_is_a_404(self, env: SimpleNamespace) -> None:
        _standard(env)
        for run_id in [str(uuid.uuid4()), "not-a-uuid"]:
            response = _cancel(env, run_id)
            assert response.status_code == 404, run_id
            assert response.json()["error"]["code"] == "run_not_found"


# --- POST supersession: §7.4 ------------------------------------------------------------


class TestSupersedeRoute:
    def test_supersede_answers_200_with_the_pointer_set(self, env: SimpleNamespace) -> None:
        _standard(env)
        _insert_run(env.database, RUN_OLD, status="succeeded")
        _insert_run(env.database, RUN_NEW, status="succeeded")

        response = _supersede(env, RUN_OLD, RUN_NEW)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == _RUN_KEYS
        assert body["id"] == RUN_OLD
        assert body["superseded_by_analysis_run_id"] == RUN_NEW

    def test_supersede_refuses_unknown_and_non_canonical_runs(self, env: SimpleNamespace) -> None:
        _standard(env)
        _insert_run(env.database, RUN_OLD, status="succeeded")
        # Unknown path run; unknown replacement; non-canonical on either
        # side — every one is the §7.4 step-1 404, never a semantic 409.
        cases = [
            (str(uuid.uuid4()), RUN_OLD),
            (RUN_OLD, str(uuid.uuid4())),
            (RUN_OLD, "not-a-uuid"),
            ("not-a-uuid", str(uuid.uuid4())),
            (str(uuid.uuid4()).upper(), RUN_OLD),
        ]
        for run_id, replacement in cases:
            response = _supersede(env, run_id, replacement)
            assert response.status_code == 404, (run_id, replacement)
            assert response.json()["error"]["code"] == "run_not_found"
            assert response.json()["error"]["message"] == "The analysis run was not found."

    def test_supersede_validation_matrix_maps_to_the_section8_codes(
        self, env: SimpleNamespace
    ) -> None:
        _standard(env)
        # One dependency LEVEL per write transaction (the flush-order
        # rule): the second assessment, then its artifact (D9's
        # cross-artifact case).
        _seed(env.database, Assessment(id="as-2", framework_id="fw-routes", name="Other"))
        _seed(
            env.database,
            Artifact(
                id=ARTIFACT_2_ID,
                assessment_id="as-2",
                filename="other.txt",
                sha256_hash="d" * 64,
                size_bytes=5,
                format="txt",
                mime_type="text/plain",
                parse_status="parsed",
                section_count=1,
            ),
        )
        _insert_run(env.database, RUN_OLD, status="succeeded")
        for status, run_id in RUN_REPLACEMENTS.items():
            _insert_run(env.database, run_id, status=status)
        _insert_run(env.database, RUN_OPEN, status="queued")
        _insert_run(env.database, RUN_OTHER_ARTIFACT, artifact_id=ARTIFACT_2_ID, status="succeeded")
        invalid = (
            "analysis_run_supersession_invalid",
            "This analysis run cannot be superseded by that replacement run.",
        )
        not_supersededable = (
            "analysis_run_not_supersededable",
            "Only a terminal analysis run can be superseded.",
        )
        cases: list[tuple[str, str, tuple[str, str]]] = [
            (RUN_OLD, RUN_OTHER_ARTIFACT, invalid),  # cross-artifact (D9)
            (RUN_OLD, RUN_OLD, invalid),  # self (D9)
            (RUN_OLD, RUN_REPLACEMENTS["queued"], invalid),  # D-021: not successful
            (RUN_OLD, RUN_REPLACEMENTS["running"], invalid),
            (RUN_OLD, RUN_REPLACEMENTS["failed"], invalid),
            (RUN_OLD, RUN_REPLACEMENTS["cancelled"], invalid),
            (RUN_OLD, RUN_REPLACEMENTS["interrupted"], invalid),
            (RUN_OPEN, RUN_OLD, not_supersededable),  # §7.4 step 5
        ]
        for run_id, replacement, (code, message) in cases:
            response = _supersede(env, run_id, replacement)
            assert response.status_code == 409, (run_id, replacement)
            assert response.json()["error"]["code"] == code, (run_id, replacement)
            assert response.json()["error"]["message"] == message, (run_id, replacement)

    def test_supersede_refuses_a_pointer_already_set_and_a_cycle(
        self, env: SimpleNamespace
    ) -> None:
        _standard(env)
        _insert_run(env.database, RUN_A, status="succeeded")
        _insert_run(env.database, RUN_B, status="succeeded")
        _insert_run(env.database, RUN_NEWER, status="succeeded")
        assert _supersede(env, RUN_A, RUN_B).status_code == 200
        # Step 7 (set-once pointer) and step 6 (the cycle walk) — both the
        # same fixed code.
        for target, replacement in [(RUN_A, RUN_NEWER), (RUN_B, RUN_A)]:
            response = _supersede(env, target, replacement)
            assert response.status_code == 409, (target, replacement)
            assert response.json()["error"]["code"] == "analysis_run_supersession_invalid"
        # The first pointer is untouched.
        response = _get_run(env, RUN_A)
        assert response.json()["superseded_by_analysis_run_id"] == RUN_B

    def test_supersede_body_shape_uses_the_generic_contract(self, env: SimpleNamespace) -> None:
        _standard(env)
        _insert_run(env.database, RUN_OLD, status="succeeded")
        _insert_run(env.database, RUN_NEW, status="succeeded")
        for body in [
            {"superseded_by_analysis_run_id": RUN_NEW, "extra": 1},  # unknown field
            {},  # missing field
            {"superseded_by_analysis_run_id": 12},  # wrong type
        ]:
            response = env.client.post(
                f"/analysis-runs/{RUN_OLD}/supersession", json=body, headers=AUTH
            )
            assert response.status_code == 422, body
            assert response.json()["error"]["code"] == "validation_failed"

    def test_supersede_requires_authentication(self, env: SimpleNamespace) -> None:
        _standard(env)
        _insert_run(env.database, RUN_OLD, status="succeeded")
        assert (
            env.client.post(
                f"/analysis-runs/{RUN_OLD}/supersession",
                json={"superseded_by_analysis_run_id": str(uuid.uuid4())},
            ).status_code
            == 401
        )


# --- wiring + T-10 ----------------------------------------------------------------------


class TestWiringAndHygiene:
    def test_analysis_routes_fail_closed_without_a_coordinator(self, tmp_path: Path) -> None:
        """An app wired without the executor answers 503 for the routes
        that need it; the pure read route still answers (it never touches
        the coordinator)."""
        database = initialize_database(tmp_path)
        manager = ModelRuntimeManager(tmp_path / "llama-server")
        app = create_app(
            Settings(session_token=VALID_TOKEN), database=database, model_runtime=manager
        )
        client = TestClient(app)
        try:
            created = client.post(f"/artifacts/{uuid.uuid4()}/analysis-runs", headers=AUTH)
            assert created.status_code == 503
            assert created.json()["error"]["code"] == "analysis_unavailable"
            cancelled = client.post(f"/analysis-runs/{uuid.uuid4()}/cancellation", headers=AUTH)
            assert cancelled.status_code == 503
            # The poll shape is a pure database read: the canonical-UUID
            # 404, not a 503.
            polled = client.get(f"/analysis-runs/{uuid.uuid4()}", headers=AUTH)
            assert polled.status_code == 404
            assert polled.json()["error"]["code"] == "run_not_found"
        finally:
            client.close()
            database.dispose()

    def test_no_evidence_content_in_any_error_body(self, env: SimpleNamespace) -> None:
        """T-10: the seeded evidence text (the tripwire) appears in no
        error response — the 404s, every 409 guard and matrix code, and
        the 422 body contract all carry fixed text only."""
        _seed_chain(env.database, section_content=_ROUTE_MARK)
        _seed_model_files(env.database)
        bodies: list[str] = []
        # The 404s (artifact + run; canonical, non-canonical, uppercase).
        bodies.append(_create(env, str(uuid.uuid4())).text)
        bodies.append(_create(env, "not-a-uuid").text)
        bodies.append(_get_run(env, str(uuid.uuid4())).text)
        bodies.append(_cancel(env, str(uuid.uuid4())).text)
        bodies.append(_supersede(env, str(uuid.uuid4()), str(uuid.uuid4())).text)
        # The 409 guards: no models → generation; generation only →
        # embedding.
        bodies.append(_create(env).text)
        _attach_generation(env)
        bodies.append(_create(env).text)
        # Both models but no extractable text: the text guard.
        _attach_embedding(env)
        with env.database.session(write=True) as session:
            artifact = session.get(Artifact, ARTIFACT_ID)
            assert artifact is not None
            artifact.parse_status = "empty"
            artifact.section_count = 0
        bodies.append(_create(env).text)
        # The cancel + supersession matrix codes.
        _insert_run(env.database, RUN_OLD, status="succeeded")
        bodies.append(_cancel(env, RUN_OLD).text)
        _insert_run(env.database, RUN_OPEN, status="queued")
        _insert_run(env.database, RUN_NEW, status="succeeded")
        bodies.append(_supersede(env, RUN_OPEN, RUN_NEW).text)
        bodies.append(_supersede(env, RUN_NEW, RUN_NEW).text)
        # The 422 body-shape contract.
        bodies.append(
            env.client.post(
                f"/analysis-runs/{RUN_NEW}/supersession",
                json={"unexpected": True},
                headers=AUTH,
            ).text
        )
        for body in bodies:
            assert _ROUTE_MARK not in body
