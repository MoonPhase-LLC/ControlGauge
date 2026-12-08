"""S8-05: the analysis-run service (S8_SPEC §7.2-§7.5) over a seeded
database, a real `ModelRuntimeManager` with fake providers attached, and
an inline (never-threaded) coordinator.

Guard order, the atomic create shape (queued run + one `pending` row per
intended section, D-025), the §7.3 cancellation semantics, the §7.4
supersession matrix and the §7.5 optimistic-concurrency decision write
(E4) run exactly as the routes will drive them. Fakes never spawn
children.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from controlgauge_service.analysis import AnalysisCoordinator, AnalysisRunService
from controlgauge_service.analysis.errors import AnalysisGuardError
from controlgauge_service.analysis.prompt import PROMPT_TEMPLATE_VERSION
from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.models import (
    LOCAL_ANALYST_ID,
    AnalysisRun,
    AnalysisRunSectionResult,
    AnalystDecision,
    Artifact,
    ArtifactSection,
    Assessment,
    CatalogRelease,
    Control,
    ControlPart,
    Framework,
    MappingCandidate,
    ModelFile,
)
from controlgauge_service.model_runtime.manager import ModelRuntimeManager
from controlgauge_service.model_runtime.protocols import (
    HealthStatus,
    ModelDescriptor,
    StructuredGeneration,
)

_SHA = "a" * 64
_TIME = "2026-12-02T10:00:00"


class _FakeProvider:
    """A minimal `ManagedProvider` stub: never starts a child; health and
    descriptor are the test's knobs. Generation tests that need `generate`
    drive the coordinator tests instead -- here only `peek_status` and the
    claim-time capture matter."""

    def __init__(self, *, model_id: str, role: str, state: str = "ready") -> None:
        self.descriptor = ModelDescriptor(
            model_id=model_id,
            display_name=f"Fake {role}",
            role=role,  # type: ignore[arg-type]
            context_tokens=8192,
        )
        self._state = state

    @property
    def model_id(self) -> str:
        return self.descriptor.model_id

    def generate(self, *args: Any, **kwargs: Any) -> StructuredGeneration:  # pragma: no cover
        raise AssertionError("the service tests never generate")

    def stop(self) -> None:
        return None

    def health_check(self) -> HealthStatus:
        return HealthStatus(state=self._state)  # type: ignore[arg-type]

    def describe(self) -> ModelDescriptor:
        return self.descriptor


# --- seeding (one write transaction per level: the flush-order rule) ---------


def _seed(database: Database, *rows: Any) -> None:
    with database.session(write=True) as session:
        for row in rows:
            session.add(row)


def _seed_chain(database: Database, *, with_control: bool = True, pin_release: bool = True) -> None:
    _seed(database, Framework(id="fw-1", name="Test Framework", version="rev5"))
    _seed(
        database,
        CatalogRelease(
            id="rel-1",
            framework_id="fw-1",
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
            id="as-1",
            framework_id="fw-1",
            name="Assessment",
            catalog_release_id="rel-1" if pin_release else None,
        ),
    )
    _seed(
        database,
        Artifact(
            id="art-1",
            assessment_id="as-1",
            filename="evidence.txt",
            sha256_hash=_SHA,
            size_bytes=120,
            format="txt",
            mime_type="text/plain",
            parse_status="parsed",
            section_count=1,
            parser_version="sprint4-structural-v1",
        ),
    )
    _seed(
        database,
        ArtifactSection(
            id="sec-0",
            artifact_id="art-1",
            sequence_index=0,
            content="The evidence shows the access control policy document.",
            locator="page 1",
        ),
    )
    if with_control:
        _seed(
            database,
            Control(
                id="ctl-1",
                framework_id="fw-1",
                catalog_release_id="rel-1",
                source_id="c-src",
                identifier="AC-1",
                title="Access Control Policy",
                position=0,
            ),
        )
        _seed(
            database,
            ControlPart(
                id="part-1",
                catalog_release_id="rel-1",
                control_id="ctl-1",
                position=0,
                name="statement",
                prose="The organization establishes and reviews access control policy.",
            ),
        )


def _seed_model_files(database: Database) -> None:
    _seed(
        database,
        ModelFile(
            id="mf-generation",
            role="generation",
            display_name="Test 7B GGUF",
            path="/models/test-7b.gguf",
            sha256_hash="b" * 64,
            size_bytes=4096,
        ),
    )
    _seed(
        database,
        ModelFile(
            id="mf-embedding",
            role="embedding",
            display_name="Test Embedder GGUF",
            path="/models/test-embedder.gguf",
            sha256_hash="c" * 64,
            size_bytes=2048,
            embedding_dimensions=4,
        ),
    )


def _attach(env: SimpleNamespace, role: str, provider: _FakeProvider) -> None:
    env.manager.attach(role, provider, display_name=provider.descriptor.display_name)


@pytest.fixture()
def env(tmp_path: Path) -> Any:
    """Database + manager + inline coordinator + service. Both roles start
    EMPTY so each test attaches exactly what it needs."""
    import controlgauge_service.storage as storage

    database = initialize_database(tmp_path)
    manager = ModelRuntimeManager(tmp_path / "llama-server")
    coordinator = AnalysisCoordinator(database, manager, execute_inline=True)
    yield SimpleNamespace(
        database=database,
        database_path=str(storage.database_path(tmp_path)),
        manager=manager,
        coordinator=coordinator,
        service=AnalysisRunService(database, manager, coordinator),
    )
    database.dispose()


def _ready(env: Any) -> None:
    """The standard ready state: seeded chain + both providers attached."""
    _seed_chain(env.database)
    _seed_model_files(env.database)
    _attach(env, "generation", _FakeProvider(model_id="mf-generation", role="generation"))
    _attach(env, "embedding", _FakeProvider(model_id="mf-embedding", role="embedding"))


def _runs(database: Database) -> list[AnalysisRun]:
    with database.session() as session:
        return list(session.scalars(select(AnalysisRun).order_by(AnalysisRun.created_at)).all())


def _run_by_id(database: Database, run_id: str) -> AnalysisRun:
    with database.session() as session:
        run = session.get(AnalysisRun, run_id)
        assert run is not None
        session.expunge(run)
        return run


_STOP_FOR_STATUS = {
    "failed": "coordinator_error",
    "cancelled": "cancelled_by_user",
    "interrupted": "service_restart",
}


def _insert_run(
    database: Database,
    run_id: str,
    *,
    artifact_id: str = "art-1",
    status: str = "queued",
) -> AnalysisRun:
    """A direct run row for the supersession/cancel matrices (the pairing
    CHECK forces a stop reason on every stopped-short status)."""
    run = AnalysisRun(
        id=run_id,
        artifact_id=artifact_id,
        status=status,
        stop_reason=_STOP_FOR_STATUS.get(status),
        framework_id="fw-1",
        catalog_release_id="rel-1",
        framework_version="rev5",
        chunker_version="sprint4-structural-v1",
        retrieval_top_n=8,
        retrieval_config_version="1",
        prompt_template_version="1",
    )
    _seed(database, run)
    return run


def _insert_candidate(database: Database, candidate_id: str, run_id: str) -> MappingCandidate:
    candidate = MappingCandidate(
        id=candidate_id,
        artifact_id="art-1",
        analysis_run_id=run_id,
        source="ai",
        control_id="ctl-1",
        enhancement_id=None,
        relationship_type="SUPPORTS",
        confidence=0.9,
        reasoning_summary="the evidence supports the control",
        retrieval_method="hybrid",
    )
    _seed(database, candidate)
    return candidate


# --- §7.2 guards -----------------------------------------------------------------


def test_create_run_refuses_an_unknown_artifact_first(env: SimpleNamespace) -> None:
    _ready(env)
    with pytest.raises(AnalysisGuardError, match="artifact_not_found"):
        env.service.create_run("no-such-artifact")
    assert _runs(env.database) == []


def test_create_run_refuses_an_artifact_without_extractable_text(
    env: SimpleNamespace,
) -> None:
    _ready(env)
    for parse_status, section_count in (("pending", 1), ("failed", 3), ("parsed", 0)):
        with env.database.session(write=True) as session:
            artifact = session.get(Artifact, "art-1")
            assert artifact is not None
            artifact.parse_status = parse_status
            artifact.section_count = section_count
        with pytest.raises(AnalysisGuardError, match="analysis_no_text"):
            env.service.create_run("art-1")
    assert _runs(env.database) == []


def test_create_run_refuses_when_no_release_is_pinned(env: SimpleNamespace) -> None:
    """The pin is absent from creation (the Sprint 3 trigger correctly
    refuses to CHANGE a pinned release, so the unpinned state must be
    seeded, not mutated)."""
    _seed_chain(env.database, pin_release=False)
    _ready_providers(env)
    with pytest.raises(AnalysisGuardError, match="analysis_framework_data_missing"):
        env.service.create_run("art-1")
    assert _runs(env.database) == []


def test_create_run_fails_closed_on_a_corrupted_release_pin(
    env: SimpleNamespace,
) -> None:
    """Two states normal writes cannot produce (the composite FK pins
    `catalog_release.framework_id` to the assessment's framework, and the
    Sprint 3 trigger pins the assessment's choice): the pinned release row
    GONE, and a pinned release whose framework_id points elsewhere. Both
    are the same fixed guard answer (FrameworkTextError's category is
    `framework_data_missing`; the cross-check is defense in depth at the
    source)."""
    import sqlite3

    _ready(env)
    raw = sqlite3.connect(env.database_path)
    try:
        raw.execute("DELETE FROM catalog_release WHERE id = 'rel-1'")
        raw.commit()
        with pytest.raises(AnalysisGuardError, match="analysis_framework_data_missing"):
            env.service.create_run("art-1")
        # Recreate the row pointed AT another framework: the §3.6
        # cross-check (release.framework_id != assessment.framework_id).
        raw.execute(
            "INSERT INTO catalog_release (id, framework_id, version, title, source_format, "
            "source_file_name, source_sha256, license_notice, attribution, is_current, "
            "imported_at) VALUES ('rel-1', 'fw-2', 'rev5', 'Release', 'test', 'catalog.json', "
            "?, 'notice', 'attribution', 1, '2026-12-02T10:00:00')",
            (_SHA,),
        )
        raw.commit()
        with pytest.raises(AnalysisGuardError, match="analysis_framework_data_missing"):
            env.service.create_run("art-1")
    finally:
        raw.close()
    assert _runs(env.database) == []


def _ready_providers(env: SimpleNamespace) -> None:
    _attach(env, "generation", _FakeProvider(model_id="mf-generation", role="generation"))
    _attach(env, "embedding", _FakeProvider(model_id="mf-embedding", role="embedding"))


def test_create_run_refuses_a_release_without_usable_text(env: SimpleNamespace) -> None:
    # The control exists but has NO prose parts: no target with non-empty
    # assembled text (guard 2's ">=1 target" leg).
    _seed_chain(env.database, with_control=False)
    _seed(
        env.database,
        Control(
            id="ctl-1",
            framework_id="fw-1",
            catalog_release_id="rel-1",
            source_id="c-src",
            identifier="AC-1",
            title="Access Control Policy",
            position=0,
        ),
    )
    _ready_providers(env)
    with pytest.raises(AnalysisGuardError, match="analysis_framework_data_missing"):
        env.service.create_run("art-1")


def test_create_run_refuses_when_no_generation_model_is_ready(
    env: SimpleNamespace,
) -> None:
    _seed_chain(env.database)
    _attach(env, "embedding", _FakeProvider(model_id="mf-embedding", role="embedding"))
    with pytest.raises(AnalysisGuardError, match="analysis_model_not_ready"):
        env.service.create_run("art-1")
    assert _runs(env.database) == []


def test_create_run_refuses_when_no_embedding_model_is_ready(
    env: SimpleNamespace,
) -> None:
    _seed_chain(env.database)
    _attach(env, "generation", _FakeProvider(model_id="mf-generation", role="generation"))
    with pytest.raises(AnalysisGuardError, match="analysis_embedding_model_not_ready"):
        env.service.create_run("art-1")
    assert _runs(env.database) == []


def test_guard_order_framework_before_models(env: SimpleNamespace) -> None:
    """§7.2 order: no release pinned AND no models -> the framework guard
    answers (the model guards never run)."""
    _seed_chain(env.database, with_control=False, pin_release=False)
    with pytest.raises(AnalysisGuardError, match="analysis_framework_data_missing"):
        env.service.create_run("art-1")


# --- the atomic create shape ----------------------------------------------------------


def test_create_run_creates_the_queued_run_with_pending_section_rows(
    env: SimpleNamespace,
) -> None:
    _seed_chain(env.database)
    _seed(
        env.database,
        ArtifactSection(
            id="sec-1",
            artifact_id="art-1",
            sequence_index=1,
            content="Second section content.",
            locator="page 2",
        ),
    )
    with env.database.session(write=True) as session:
        artifact = session.get(Artifact, "art-1")
        assert artifact is not None
        artifact.section_count = 2
    _ready_providers(env)

    run_id = env.service.create_run("art-1")

    run = _run_by_id(env.database, run_id)
    assert run.status == "queued"
    assert run.artifact_id == "art-1"
    assert run.framework_id == "fw-1"
    assert run.catalog_release_id == "rel-1"
    assert run.framework_version == "rev5"
    assert run.parser_version == "sprint4-structural-v1"
    assert run.chunker_version == "sprint9-heading-aware-v1"
    assert run.retrieval_top_n == 8
    assert run.retrieval_config_version == "1"
    assert run.prompt_template_version == PROMPT_TEMPLATE_VERSION
    assert run.inference_settings is None
    # The model identity columns stay NULL until the claim writes them
    # once (migration 0010's one-time claim).
    assert run.model_provider is None and run.model_id is None
    assert run.embedding_model_provider is None and run.embedding_dimensions is None
    assert run.created_at is not None
    assert run.started_at is None and run.completed_at is None
    assert run.stop_reason is None and run.superseded_by_analysis_run_id is None
    with env.database.session() as session:
        # Ordered by the SECTION's sequence_index — never by the result
        # row's uuid4 id, whose sort order varies per run.
        results = list(
            session.scalars(
                select(AnalysisRunSectionResult)
                .join(
                    ArtifactSection,
                    ArtifactSection.id == AnalysisRunSectionResult.artifact_section_id,
                )
                .where(AnalysisRunSectionResult.analysis_run_id == run_id)
                .order_by(ArtifactSection.sequence_index, ArtifactSection.id)
            ).all()
        )
    assert [row.artifact_section_id for row in results] == ["sec-0", "sec-1"]
    assert all(row.outcome == "pending" for row in results)
    assert all(row.attempt_count == 0 for row in results)


def test_create_run_allows_two_independent_runs_for_one_artifact(
    env: SimpleNamespace,
) -> None:
    """D-012: concurrent creates are legitimate independent runs; each
    snapshots the same section set."""
    _ready(env)
    first = env.service.create_run("art-1")
    second = env.service.create_run("art-1")
    assert first != second
    runs = _runs(env.database)
    assert len(runs) == 2 and all(run.status == "queued" for run in runs)
    with env.database.session() as session:
        counts = [
            len(
                list(
                    session.scalars(
                        select(AnalysisRunSectionResult).where(
                            AnalysisRunSectionResult.analysis_run_id == run.id
                        )
                    ).all()
                )
            )
            for run in runs
        ]
    assert counts == [1, 1]


def test_create_run_refuses_a_drifted_artifact_with_no_section_rows(
    env: SimpleNamespace,
) -> None:
    """Guard 1 checks the count; the create transaction re-checks the
    rows -- a count>0/rows-missing artifact must not create a run with an
    empty intended set, and nothing is persisted."""
    _ready(env)
    with env.database.session(write=True) as session:
        section = session.get(ArtifactSection, "sec-0")
        assert section is not None
        session.delete(section)
    with pytest.raises(AnalysisGuardError, match="analysis_no_text"):
        env.service.create_run("art-1")
    assert _runs(env.database) == []


# --- §7.3 cancellation -------------------------------------------------------------------


def test_cancel_queued_run_transactions_to_cancelled(env: SimpleNamespace) -> None:
    _ready(env)
    run_id = env.service.create_run("art-1")
    assert env.service.cancel_run(run_id) == "cancelled"
    run = _run_by_id(env.database, run_id)
    assert run.status == "cancelled"
    assert run.stop_reason == "cancelled_by_user"
    assert run.completed_at is not None


def test_a_cancelled_queued_run_is_skipped_by_the_executor(env: SimpleNamespace) -> None:
    """§7.3: the claim query only selects `queued` -- the executor skips a
    cancelled run and touches nothing."""
    _ready(env)
    run_id = env.service.create_run("art-1")
    env.service.cancel_run(run_id)
    assert env.coordinator.run_pending_sync() == 0
    run = _run_by_id(env.database, run_id)
    assert run.status == "cancelled" and run.completed_at is not None
    with env.database.session() as session:
        results = list(session.scalars(select(AnalysisRunSectionResult)).all())
    assert all(row.outcome == "pending" for row in results)


def test_cancel_refuses_unknown_and_terminal_runs(env: SimpleNamespace) -> None:
    _ready(env)
    with pytest.raises(AnalysisGuardError, match="run_not_found"):
        env.service.cancel_run("no-such-run")
    _insert_run(env.database, "run-done", status="succeeded")
    with pytest.raises(AnalysisGuardError, match="analysis_run_not_cancellable"):
        env.service.cancel_run("run-done")
    _insert_run(env.database, "run-failed", status="failed")
    with pytest.raises(AnalysisGuardError, match="analysis_run_not_cancellable"):
        env.service.cancel_run("run-failed")


def test_cancel_running_records_intent_and_leaves_the_run_running(
    env: SimpleNamespace,
) -> None:
    from controlgauge_service.analysis.coordinator import cancel_requested

    _ready(env)
    _insert_run(env.database, "run-live", status="running")
    assert env.service.cancel_run("run-live") == "cancel_requested"
    assert cancel_requested("run-live")
    assert _run_by_id(env.database, "run-live").status == "running"


# --- §7.4 supersession --------------------------------------------------------------------


def test_supersede_sets_the_pointer_once(env: SimpleNamespace) -> None:
    _ready(env)
    _insert_run(env.database, "run-old", status="succeeded")
    _insert_run(env.database, "run-new", status="succeeded")
    env.service.supersede_run("run-old", "run-new")
    assert _run_by_id(env.database, "run-old").superseded_by_analysis_run_id == "run-new"
    assert _run_by_id(env.database, "run-new").superseded_by_analysis_run_id is None


def test_supersede_refuses_unknown_runs(env: SimpleNamespace) -> None:
    _ready(env)
    _insert_run(env.database, "run-old", status="succeeded")
    with pytest.raises(AnalysisGuardError, match="run_not_found"):
        env.service.supersede_run("no-such-run", "run-old")
    with pytest.raises(AnalysisGuardError, match="run_not_found"):
        env.service.supersede_run("run-old", "no-such-run")


def test_supersede_refuses_cross_artifact_and_self(env: SimpleNamespace) -> None:
    """D9: a replacement of another artifact never supersedes; a run never
    supersedes itself."""
    _seed_chain(env.database)
    # One dependency LEVEL per write transaction (the flush-order rule):
    # the assessment, then its artifact.
    _seed(
        env.database,
        Assessment(id="as-2", framework_id="fw-1", name="Other", catalog_release_id="rel-1"),
    )
    _seed(
        env.database,
        Artifact(
            id="art-2",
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
    _insert_run(env.database, "run-old", status="succeeded")
    _insert_run(env.database, "run-other-artifact", artifact_id="art-2", status="succeeded")
    with pytest.raises(AnalysisGuardError, match="analysis_run_supersession_invalid"):
        env.service.supersede_run("run-old", "run-other-artifact")
    with pytest.raises(AnalysisGuardError, match="analysis_run_supersession_invalid"):
        env.service.supersede_run("run-old", "run-old")


def test_supersede_refuses_an_unsuccessful_replacement(
    env: SimpleNamespace,
) -> None:
    """D-021: only a succeeded/partially_succeeded replacement may
    supersede -- a failed/cancelled/interrupted one never does."""
    _ready(env)
    _insert_run(env.database, "run-old", status="succeeded")
    for status in ("queued", "running", "failed", "cancelled", "interrupted"):
        _insert_run(env.database, f"run-{status}", status=status)
        with pytest.raises(AnalysisGuardError, match="analysis_run_supersession_invalid"):
            env.service.supersede_run("run-old", f"run-{status}")
        assert _run_by_id(env.database, "run-old").superseded_by_analysis_run_id is None


def test_supersede_refuses_a_non_terminal_run(env: SimpleNamespace) -> None:
    """§7.4 step 5 (the spec addition; Q12-flagged): superseding a
    queued/running run is refused with the dedicated code."""
    _ready(env)
    _insert_run(env.database, "run-new", status="succeeded")
    for status in ("queued", "running"):
        _insert_run(env.database, f"run-open-{status}", status=status)
        with pytest.raises(AnalysisGuardError, match="analysis_run_not_supersededable"):
            env.service.supersede_run(f"run-open-{status}", "run-new")


def test_supersede_refuses_a_cycle(env: SimpleNamespace) -> None:
    """D9: a -> b committed; superseding b with a would close the loop --
    the bounded walk from the replacement reaches the run itself."""
    _ready(env)
    _insert_run(env.database, "run-a", status="succeeded")
    _insert_run(env.database, "run-b", status="succeeded")
    env.service.supersede_run("run-a", "run-b")
    with pytest.raises(AnalysisGuardError, match="analysis_run_supersession_invalid"):
        env.service.supersede_run("run-b", "run-a")


def test_supersede_refuses_an_already_superseded_run(env: SimpleNamespace) -> None:
    """§7.4 step 7: the pointer is set-once (§3.1/§3.6)."""
    _ready(env)
    _insert_run(env.database, "run-old", status="succeeded")
    _insert_run(env.database, "run-new", status="succeeded")
    _insert_run(env.database, "run-newer", status="succeeded")
    env.service.supersede_run("run-old", "run-new")
    with pytest.raises(AnalysisGuardError, match="analysis_run_supersession_invalid"):
        env.service.supersede_run("run-old", "run-newer")
    # The first pointer is untouched.
    assert _run_by_id(env.database, "run-old").superseded_by_analysis_run_id == "run-new"


def test_supersede_preserves_the_older_runs_candidates_and_decisions(
    env: SimpleNamespace,
) -> None:
    """D-021/D10: candidates and decisions of the older run remain
    untouched and queryable; no approval transfers."""
    _ready(env)
    _insert_run(env.database, "run-old", status="succeeded")
    _insert_run(env.database, "run-new", status="succeeded")
    _insert_candidate(env.database, "cand-1", "run-old")
    _seed(
        env.database,
        AnalystDecision(
            id="dec-1",
            mapping_candidate_id="cand-1",
            revision=1,
            status="approved",
            decided_by=LOCAL_ANALYST_ID,
            notes=None,
        ),
    )
    env.service.supersede_run("run-old", "run-new")
    with env.database.session() as session:
        candidate = session.get(MappingCandidate, "cand-1")
        decision = session.get(AnalystDecision, "dec-1")
        assert candidate is not None and decision is not None
        assert candidate.analysis_run_id == "run-old"
        assert decision.status == "approved"
        replacement = session.get(AnalysisRun, "run-new")
        assert replacement is not None
        # No approval transferred: the replacement run has no candidates.
        assert (
            session.scalars(
                select(MappingCandidate).where(MappingCandidate.analysis_run_id == "run-new")
            ).first()
            is None
        )


# --- §7.5 analyst decisions -------------------------------------------------------------------


def test_record_decision_writes_revision_one(env: SimpleNamespace) -> None:
    _ready(env)
    _insert_run(env.database, "run-1", status="succeeded")
    _insert_candidate(env.database, "cand-1", "run-1")
    record = env.service.record_decision(
        "cand-1", status="approved", notes="verified against the evidence", expected_revision=0
    )
    assert record.revision == 1
    assert record.status == "approved"
    assert record.notes == "verified against the evidence"
    assert record.decided_by == LOCAL_ANALYST_ID
    assert record.decided_at is not None
    history = env.service.decision_history("cand-1")
    assert [row.revision for row in history] == [1]


def test_record_decision_refuses_unknown_candidate(env: SimpleNamespace) -> None:
    _ready(env)
    with pytest.raises(AnalysisGuardError, match="candidate_not_found"):
        env.service.record_decision(
            "no-such-candidate", status="approved", notes=None, expected_revision=0
        )


def test_record_decision_validates_status_and_notes(env: SimpleNamespace) -> None:
    _ready(env)
    _insert_run(env.database, "run-1", status="succeeded")
    _insert_candidate(env.database, "cand-1", "run-1")
    with pytest.raises(ValueError, match="vocabulary"):
        env.service.record_decision("cand-1", status="maybe", notes=None, expected_revision=0)
    with pytest.raises(ValueError, match="2000"):
        env.service.record_decision(
            "cand-1", status="approved", notes="x" * 2001, expected_revision=0
        )
    assert env.service.decision_history("cand-1") == []


def test_record_decision_conflicts_on_a_stale_revision(env: SimpleNamespace) -> None:
    _ready(env)
    _insert_run(env.database, "run-1", status="succeeded")
    _insert_candidate(env.database, "cand-1", "run-1")
    env.service.record_decision("cand-1", status="approved", notes=None, expected_revision=0)
    with pytest.raises(AnalysisGuardError, match="decision_revision_conflict"):
        env.service.record_decision("cand-1", status="rejected", notes=None, expected_revision=0)
    # The current revision (1) is the honest expectation now.
    record = env.service.record_decision(
        "cand-1", status="rejected", notes=None, expected_revision=1
    )
    assert record.revision == 2


def test_record_decision_e4_exactly_one_concurrent_writer_commits(
    env: SimpleNamespace,
) -> None:
    """E4 (§7.5): two writers with the SAME expected_revision -- exactly
    one commits; the loser receives the fixed conflict code (its
    BEGIN IMMEDIATE serializes behind the winner and then reads the new
    max revision)."""
    _ready(env)
    _insert_run(env.database, "run-1", status="succeeded")
    _insert_candidate(env.database, "cand-1", "run-1")
    barrier = threading.Barrier(2)
    results: list[str] = []
    lock = threading.Lock()

    def _write() -> None:
        barrier.wait(timeout=10)
        try:
            env.service.record_decision(
                "cand-1", status="approved", notes=None, expected_revision=0
            )
            outcome = "committed"
        except AnalysisGuardError as exc:
            outcome = exc.code
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=_write) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(results) == ["committed", "decision_revision_conflict"]
    assert [row.revision for row in env.service.decision_history("cand-1")] == [1]


def test_decision_history_orders_by_revision_not_decided_at(
    env: SimpleNamespace,
) -> None:
    """D-024: the ordering key is the revision, provably independent of
    `decided_at` -- deliberately out-of-order timestamps ride along."""
    _ready(env)
    _insert_run(env.database, "run-1", status="succeeded")
    _insert_candidate(env.database, "cand-1", "run-1")
    base = datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC)
    _seed(
        env.database,
        AnalystDecision(
            id="dec-1",
            mapping_candidate_id="cand-1",
            revision=1,
            status="needs_review",
            decided_by=LOCAL_ANALYST_ID,
            decided_at=base + timedelta(hours=5),  # LATER clock, LOWER revision
        ),
        AnalystDecision(
            id="dec-2",
            mapping_candidate_id="cand-1",
            revision=2,
            status="approved",
            decided_by=LOCAL_ANALYST_ID,
            decided_at=base,  # EARLIER clock, HIGHER revision
        ),
    )
    history = env.service.decision_history("cand-1")
    assert [(row.revision, row.status) for row in history] == [(2, "approved"), (1, "needs_review")]


def test_decision_history_refuses_unknown_candidate_and_empty_is_valid(
    env: SimpleNamespace,
) -> None:
    _ready(env)
    with pytest.raises(AnalysisGuardError, match="candidate_not_found"):
        env.service.decision_history("no-such-candidate")
    _insert_run(env.database, "run-1", status="succeeded")
    _insert_candidate(env.database, "cand-1", "run-1")
    # No decision row: needs_review by definition, empty history.
    assert env.service.decision_history("cand-1") == []
