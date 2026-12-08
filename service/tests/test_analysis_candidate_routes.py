"""S8-07: the candidate/decision/coverage routes over TestClient + a
seeded DB (no model execution — every route here is a read or the §7.5
decision write, so the coordinator is wired but never runs).

Covers the §8 contract end to end: the exact `MappingCandidateOut` /
`AnalystDecisionOut` / `CoverageSignalsOut` key sets (the drift enemy —
the Rust/TS mirrors compile against these same keys), the D-024
max-REVISION current-decision derivation (pinned against max-`decided_at`
with deliberately out-of-order timestamps), the §7.5 optimistic-
concurrency write at route level (E4: two writers, one expected_revision
— exactly one 200, one 409, then the refetch-and-retry recovery), the
D-021/D10 no-approval-transfer behavior (a superseded run's candidates
stay listed and keep their decisions), and the six D-019 coverage
signals' coexistence semantics (§8.1 — nothing collapsed, no sufficiency
verdict, `analysis_incomplete` driven by the §3.3 supplied-target rows).

Every id a route PATH or decision BODY carries is a canonical UUID (the
routes' canonical-UUID shape check precedes every semantic answer);
ids that never cross a route (framework/release/assessment-internal/
control/enhancement/section/run ids) stay readable. One dependency LEVEL
per write transaction (the flush-order rule); every seeded row is born
in its final state — the immutability triggers refuse post-INSERT
edits, and the one sanctioned UPDATE is the NULL→value supersession
pointer the 0008 trigger explicitly permits.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, get_args

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from controlgauge_service.analysis.coordinator import AnalysisCoordinator
from controlgauge_service.app import create_app
from controlgauge_service.config import Settings
from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.models import (
    DECISION_STATUSES,
    LOCAL_ANALYST_ID,
    AnalysisRun,
    AnalysisRunSectionResult,
    AnalysisRunSectionTarget,
    AnalystDecision,
    Artifact,
    ArtifactSection,
    Assessment,
    CatalogRelease,
    Control,
    ControlEnhancement,
    Framework,
    MappingCandidate,
    MappingCandidateSection,
)
from controlgauge_service.model_runtime.manager import ModelRuntimeManager
from controlgauge_service.routes.mapping import DecisionStatusBody

from .conftest import VALID_TOKEN

AUTH = {"Authorization": f"Bearer {VALID_TOKEN}"}
_SHA = "a" * 64

#: T-10 tripwire: seeded evidence content that must surface in NO error body.
_ROUTE_MARK = "ZZ-CANDIDATE-ROUTE-TRIPWIRE-CONTENT-ZZ"
#: Another writer's decision notes — must never surface in a 409 body (§7.5).
_OTHER_WRITER_MARK = "ZZ-OTHER-WRITER-SECRET-NOTES-ZZ"

#: The route-visible ids (canonical UUIDs, fixed per test session).
ASSESSMENT_ID = str(uuid.uuid4())
ASSESSMENT_2_ID = str(uuid.uuid4())
ASSESSMENT_3_ID = str(uuid.uuid4())  # never pins a release
ARTIFACT_ID = str(uuid.uuid4())
ARTIFACT_2_ID = str(uuid.uuid4())
OTHER_ASSESSMENT_ARTIFACT_ID = str(uuid.uuid4())
CANDIDATE_A = str(uuid.uuid4())
CANDIDATE_B = str(uuid.uuid4())

_CANDIDATE_KEYS = {
    "id",
    "artifact_id",
    "analysis_run_id",
    "source",
    "control_id",
    "control_identifier",
    "control_title",
    "enhancement_id",
    "enhancement_identifier",
    "relationship_type",
    "confidence",
    "reasoning_summary",
    "retrieval_method",
    "created_at",
    "current_decision",
    "run_status",
    "run_superseded",
}

_DECISION_KEYS = {
    "id",
    "mapping_candidate_id",
    "revision",
    "status",
    "decided_by",
    "notes",
    "decided_at",
}

_COVERAGE_KEYS = {
    "control_id",
    "control_identifier",
    "enhancement_id",
    "enhancement_identifier",
    "support_present",
    "partial_support_present",
    "confirmed_conflict",
    "references_only",
    "review_pending",
    "analysis_incomplete",
}


def _seed(database: Database, *rows: Any) -> None:
    with database.session(write=True) as session:
        for row in rows:
            session.add(row)


def _seed_catalog(database: Database) -> None:
    """One dependency LEVEL per write transaction (the flush-order
    rule): the release rows, then their controls/enhancement."""
    _seed(database, Framework(id="fw-map", name="Test Framework", version="rev5"))
    _seed(
        database,
        CatalogRelease(
            id="rel-map",
            framework_id="fw-map",
            version="rev5",
            title="Release",
            source_format="test",
            source_file_name="catalog.json",
            source_sha256=_SHA,
            license_notice="notice",
            attribution="attribution",
            is_current=True,
        ),
        # A second release of the SAME framework: candidates pointing at
        # its controls are framework-legal (the 0009 trigger matches
        # frameworks, not releases) — the coverage universe must still
        # be the assessment's OWN pinned release.
        CatalogRelease(
            id="rel-map-2",
            framework_id="fw-map",
            version="rev7",
            title="Other Release",
            source_format="test",
            source_file_name="catalog2.json",
            source_sha256=_SHA,
            license_notice="notice",
            attribution="attribution",
            is_current=False,
        ),
    )
    _seed(
        database,
        Control(
            id="ctl-a",
            framework_id="fw-map",
            catalog_release_id="rel-map",
            source_id="c-a",
            identifier="AC-1",
            title="Access Control Policy",
            position=0,
        ),
        Control(
            id="ctl-b",
            framework_id="fw-map",
            catalog_release_id="rel-map",
            source_id="c-b",
            identifier="AU-2",
            title="Audit Events",
            position=1,
        ),
        Control(
            id="ctl-c",
            framework_id="fw-map",
            catalog_release_id="rel-map",
            source_id="c-c",
            identifier="CM-3",
            title="Contingency Planning",
            position=2,
        ),
        Control(
            id="ctl-x",
            framework_id="fw-map",
            catalog_release_id="rel-map-2",
            source_id="c-x",
            identifier="XX-9",
            title="Other Release Control",
            position=0,
        ),
        ControlEnhancement(
            id="enh-a1",
            control_id="ctl-a",
            catalog_release_id="rel-map",
            source_id="e-a1",
            identifier="AC-1(1)",
            title="Enhancement One",
            position=0,
        ),
    )


def _seed_chain(database: Database) -> None:
    """The catalog + two same-framework assessments (one pinned, one
    not) + their artifacts/sections. `ASSESSMENT_3_ID` never pins a
    release (the empty-universe case)."""
    _seed_catalog(database)
    _seed(
        database,
        Assessment(
            id=ASSESSMENT_ID,
            framework_id="fw-map",
            name="Assessment",
            catalog_release_id="rel-map",
        ),
        Assessment(id=ASSESSMENT_2_ID, framework_id="fw-map", name="Other"),
        Assessment(id=ASSESSMENT_3_ID, framework_id="fw-map", name="Unpinned"),
    )
    _seed(
        database,
        Artifact(
            id=ARTIFACT_ID,
            assessment_id=ASSESSMENT_ID,
            filename="evidence.txt",
            sha256_hash=_SHA,
            size_bytes=120,
            format="txt",
            mime_type="text/plain",
            parse_status="parsed",
            section_count=2,
        ),
        Artifact(
            id=ARTIFACT_2_ID,
            assessment_id=ASSESSMENT_ID,
            filename="more.txt",
            sha256_hash="b" * 64,
            size_bytes=60,
            format="txt",
            mime_type="text/plain",
            parse_status="parsed",
            section_count=1,
        ),
        Artifact(
            id=OTHER_ASSESSMENT_ARTIFACT_ID,
            assessment_id=ASSESSMENT_2_ID,
            filename="foreign.txt",
            sha256_hash="c" * 64,
            size_bytes=30,
            format="txt",
            mime_type="text/plain",
            parse_status="parsed",
            section_count=1,
        ),
    )
    _seed(
        database,
        ArtifactSection(
            id="sec-0", artifact_id=ARTIFACT_ID, sequence_index=0, content="prose one", locator="p1"
        ),
        ArtifactSection(
            id="sec-1", artifact_id=ARTIFACT_ID, sequence_index=1, content="prose two", locator="p2"
        ),
        ArtifactSection(
            id="sec-b0",
            artifact_id=ARTIFACT_2_ID,
            sequence_index=0,
            content="prose three",
            locator="p1",
        ),
        ArtifactSection(
            id="sec-o0",
            artifact_id=OTHER_ASSESSMENT_ARTIFACT_ID,
            sequence_index=0,
            content=_ROUTE_MARK,
            locator="p1",
        ),
    )


def _add_run(
    database: Database,
    run_id: str,
    *,
    artifact_id: str = ARTIFACT_ID,
    status: str = "succeeded",
) -> None:
    """A direct run row (the S8-06 test pattern; a stopped-short status
    carries the pairing CHECK's stop reason)."""
    _seed(
        database,
        AnalysisRun(
            id=run_id,
            artifact_id=artifact_id,
            status=status,
            stop_reason=(
                "coordinator_error" if status in {"failed", "cancelled", "interrupted"} else None
            ),
            framework_id="fw-map",
            catalog_release_id="rel-map",
            framework_version="rev5",
            chunker_version="sprint4-structural-v1",
            retrieval_top_n=8,
            retrieval_config_version="1",
            prompt_template_version="1",
        ),
    )


def _supersede_run(database: Database, run_id: str, replacement_id: str) -> None:
    """The ONE sanctioned direct UPDATE: the set-once NULL→value
    supersession pointer (the 0008 trigger's exactly-permitted
    transition)."""
    with database.session(write=True) as session:
        run = session.get(AnalysisRun, run_id)
        assert run is not None
        run.superseded_by_analysis_run_id = replacement_id


def _add_section_result(database: Database, run_id: str, section_id: str, outcome: str) -> None:
    _seed(
        database,
        AnalysisRunSectionResult(
            id=f"res-{run_id}-{section_id}",
            analysis_run_id=run_id,
            artifact_section_id=section_id,
            outcome=outcome,
            # The §3.3 pairing CHECK: a failed outcome names its
            # sanitized category.
            failure_category="transport_error" if outcome == "failed" else None,
        ),
    )


def _add_supplied_target(
    database: Database,
    run_id: str,
    section_id: str,
    control_id: str,
    enhancement_id: str | None = None,
    *,
    supplied_order: int = 0,
) -> None:
    _seed(
        database,
        AnalysisRunSectionTarget(
            id=f"tgt-{run_id}-{section_id}-{control_id}-{enhancement_id}",
            analysis_run_id=run_id,
            artifact_section_id=section_id,
            control_id=control_id,
            enhancement_id=enhancement_id,
            supplied_order=supplied_order,
        ),
    )


def _add_candidate(
    database: Database,
    candidate_id: str,
    *,
    control_id: str,
    enhancement_id: str | None = None,
    relationship: str = "SUPPORTS",
    run_id: str | None = "run-1",
    artifact_id: str = ARTIFACT_ID,
    confidence: float | None = 0.9,
    reasoning: str = "The evidence supports this control.",
    source: str = "ai",
    created_at: datetime | None = None,
) -> None:
    """One candidate row, born in its final state (the immutability
    trigger refuses edits). `run_id=None` + `source='analyst_manual'`
    seeds a manual row (the pairing CHECK demands the three provenance
    columns be NULL together)."""
    _seed(
        database,
        MappingCandidate(
            id=candidate_id,
            artifact_id=artifact_id,
            analysis_run_id=run_id,
            source=source,
            control_id=control_id,
            enhancement_id=enhancement_id,
            relationship_type=relationship,
            confidence=confidence,
            reasoning_summary=reasoning,
            retrieval_method="hybrid" if run_id is not None else None,
            created_at=created_at,
        ),
    )


def _add_decision(
    database: Database,
    candidate_id: str,
    revision: int,
    status: str,
    *,
    notes: str | None = None,
    decided_at: datetime | None = None,
) -> None:
    _seed(
        database,
        AnalystDecision(
            id=f"dec-{candidate_id}-{revision}",
            mapping_candidate_id=candidate_id,
            revision=revision,
            status=status,
            decided_by=LOCAL_ANALYST_ID,
            notes=notes,
            decided_at=decided_at,
        ),
    )


def _cite(database: Database, candidate_id: str, section_id: str) -> None:
    _seed(
        database,
        MappingCandidateSection(
            mapping_candidate_id=candidate_id,
            artifact_section_id=section_id,
        ),
    )


@pytest.fixture()
def env(tmp_path: Path) -> Iterator[SimpleNamespace]:
    """Database + manager + (never-executing) coordinator + app + client.
    No providers are attached: nothing here starts a run."""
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
    yield SimpleNamespace(client=client, database=database)
    client.close()
    database.dispose()


def _list_candidates(
    env: SimpleNamespace, assessment_id: str = ASSESSMENT_ID, **params: Any
) -> Any:
    return env.client.get(
        f"/assessments/{assessment_id}/mapping-candidates", params=params, headers=AUTH
    )


def _detail(env: SimpleNamespace, candidate_id: str) -> Any:
    return env.client.get(f"/mapping-candidates/{candidate_id}", headers=AUTH)


def _decide(env: SimpleNamespace, candidate_id: str, body: dict[str, Any]) -> Any:
    return env.client.post(f"/mapping-candidates/{candidate_id}/decisions", json=body, headers=AUTH)


def _history(env: SimpleNamespace, candidate_id: str) -> Any:
    return env.client.get(f"/mapping-candidates/{candidate_id}/decisions", headers=AUTH)


def _coverage(env: SimpleNamespace, assessment_id: str = ASSESSMENT_ID) -> Any:
    return env.client.get(f"/assessments/{assessment_id}/coverage-signals", headers=AUTH)


def _target_rows(body: Any) -> dict[tuple[str, str | None], dict[str, Any]]:
    """The coverage body keyed by (control_id, enhancement_id)."""
    return {(row["control_id"], row["enhancement_id"]): row for row in body["targets"]}


# --- GET /assessments/{id}/mapping-candidates -----------------------------------------


class TestCandidateListRoute:
    def test_exact_keys_and_manual_row_nulls(self, env: SimpleNamespace) -> None:
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        _add_candidate(env.database, CANDIDATE_A, control_id="ctl-a")
        _add_candidate(
            env.database,
            "cand-manual",
            control_id="ctl-b",
            relationship="REFERENCES",
            run_id=None,
            source="analyst_manual",
            confidence=None,
            reasoning="The analyst drew this mapping by hand.",
        )

        response = _list_candidates(env)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"assessment_id", "candidates"}
        assert body["assessment_id"] == ASSESSMENT_ID
        assert len(body["candidates"]) == 2
        assert all(set(row) == _CANDIDATE_KEYS for row in body["candidates"])
        by_id = {row["id"]: row for row in body["candidates"]}
        ai_row = by_id[CANDIDATE_A]
        assert ai_row["source"] == "ai"
        assert ai_row["analysis_run_id"] == "run-1"
        assert ai_row["run_status"] == "succeeded"
        assert ai_row["run_superseded"] is False
        assert ai_row["confidence"] == 0.9
        assert ai_row["retrieval_method"] == "hybrid"
        assert ai_row["control_identifier"] == "AC-1"
        assert ai_row["control_title"] == "Access Control Policy"
        assert ai_row["enhancement_id"] is None and ai_row["enhancement_identifier"] is None
        assert ai_row["current_decision"] is None  # no decision row yet (§7.5 default)
        manual_row = by_id["cand-manual"]
        assert manual_row["source"] == "analyst_manual"
        assert manual_row["analysis_run_id"] is None
        assert manual_row["run_status"] is None
        assert manual_row["run_superseded"] is False
        assert manual_row["confidence"] is None
        assert manual_row["retrieval_method"] is None

    def test_list_spans_artifacts_and_scopes_to_the_assessment(self, env: SimpleNamespace) -> None:
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        _add_run(env.database, "run-2", artifact_id=ARTIFACT_2_ID)
        _add_run(env.database, "run-foreign", artifact_id=OTHER_ASSESSMENT_ARTIFACT_ID)
        # Explicit created_at values: the newest-first list order must
        # not depend on insert order or clock coincidence.
        _add_candidate(
            env.database,
            CANDIDATE_A,
            control_id="ctl-a",
            created_at=datetime(2026, 12, 2, 11, 0, tzinfo=UTC),
        )
        _add_candidate(
            env.database,
            CANDIDATE_B,
            control_id="ctl-b",
            created_at=datetime(2026, 12, 2, 10, 30, tzinfo=UTC),
        )
        _add_candidate(
            env.database,
            "cand-artifact-b",
            control_id="ctl-a",
            run_id="run-2",
            artifact_id=ARTIFACT_2_ID,
            created_at=datetime(2026, 12, 2, 10, 0, tzinfo=UTC),
        )
        # T-16: a candidate of ANOTHER assessment (framework-legal — same
        # framework, its own artifact) must be invisible here.
        _add_candidate(
            env.database,
            "cand-foreign",
            control_id="ctl-a",
            run_id="run-foreign",
            artifact_id=OTHER_ASSESSMENT_ARTIFACT_ID,
            created_at=datetime(2026, 12, 2, 9, 0, tzinfo=UTC),
        )

        unfiltered = _list_candidates(env)
        assert unfiltered.status_code == 200
        assert [row["id"] for row in unfiltered.json()["candidates"]] == [
            CANDIDATE_A,
            CANDIDATE_B,
            "cand-artifact-b",
        ]

        filtered_a = _list_candidates(env, artifact_id=ARTIFACT_ID)
        assert [row["id"] for row in filtered_a.json()["candidates"]] == [CANDIDATE_A, CANDIDATE_B]
        filtered_b = _list_candidates(env, artifact_id=ARTIFACT_2_ID)
        assert [row["id"] for row in filtered_b.json()["candidates"]] == ["cand-artifact-b"]

    def test_filter_rejects_non_canonical_unknown_and_foreign_artifacts(
        self, env: SimpleNamespace
    ) -> None:
        _seed_chain(env.database)
        for artifact_id in [
            "not-a-uuid",
            str(uuid.uuid4()).upper(),  # canonical spelling only
            str(uuid.uuid4()),  # unknown
            OTHER_ASSESSMENT_ARTIFACT_ID,  # another assessment's (T-16)
        ]:
            response = _list_candidates(env, artifact_id=artifact_id)
            assert response.status_code == 404, artifact_id
            assert response.json()["error"]["code"] == "artifact_not_found"
            assert response.json()["error"]["message"] == "The artifact was not found."

    def test_unknown_or_non_canonical_assessment_404s_first(self, env: SimpleNamespace) -> None:
        for assessment_id in [str(uuid.uuid4()), "not-a-uuid", str(uuid.uuid4()).upper()]:
            response = _list_candidates(env, assessment_id)
            assert response.status_code == 404, assessment_id
            assert response.json()["error"]["code"] == "assessment_not_found"
            assert response.json()["error"]["message"] == "The assessment was not found."

    def test_current_decision_is_the_max_revision_row_not_max_decided_at(
        self, env: SimpleNamespace
    ) -> None:
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        _add_candidate(env.database, CANDIDATE_A, control_id="ctl-a")
        # Deliberately out-of-order timestamps: rev 1 is the NEWEST
        # wall-clock moment, rev 2 the oldest — the max-REVISION row
        # (approved, 2026-01) must win (D-024), never max-`decided_at`.
        _add_decision(
            env.database,
            CANDIDATE_A,
            1,
            "needs_review",
            notes="earlier revision, later timestamp",
            decided_at=datetime(2026, 6, 5, 12, 0, 0, tzinfo=UTC),
        )
        _add_decision(
            env.database,
            CANDIDATE_A,
            2,
            "approved",
            notes="later revision, earlier timestamp",
            decided_at=datetime(2026, 1, 5, 12, 0, 0, tzinfo=UTC),
        )

        response = _list_candidates(env)

        current = response.json()["candidates"][0]["current_decision"]
        assert current == {
            "status": "approved",
            "revision": 2,
            "decided_at": "2026-01-05T12:00:00Z",
        }

    def test_superseded_run_candidates_stay_listed_and_keep_their_decisions(
        self, env: SimpleNamespace
    ) -> None:
        """D-021/D10: superseding a run transfers nothing — the older
        run's candidates remain queryable with their decisions intact and
        the honest `run_superseded` flag."""
        _seed_chain(env.database)
        _add_run(env.database, "run-old")
        _add_run(env.database, "run-new")
        _add_candidate(env.database, CANDIDATE_A, control_id="ctl-a", run_id="run-old")
        _add_decision(
            env.database, CANDIDATE_A, 1, "approved", decided_at=datetime(2026, 1, 1, tzinfo=UTC)
        )
        _supersede_run(env.database, "run-old", "run-new")

        response = _list_candidates(env)

        assert response.status_code == 200
        rows = response.json()["candidates"]
        assert [row["id"] for row in rows] == [CANDIDATE_A]
        row = rows[0]
        assert row["run_status"] == "succeeded"
        assert row["run_superseded"] is True
        assert row["current_decision"] == {
            "status": "approved",
            "revision": 1,
            "decided_at": "2026-01-01T00:00:00Z",
        }

    def test_list_is_newest_first_with_an_id_asc_tiebreak(self, env: SimpleNamespace) -> None:
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        same_moment = datetime(2026, 12, 2, 10, 0, 0, tzinfo=UTC)
        newer = datetime(2026, 12, 2, 11, 0, 0, tzinfo=UTC)
        # Inserted b-before-a on purpose: the id-ASC tiebreak, not the
        # insert order, must decide the equal-`created_at` pair (these
        # ids never cross a route path, so readable ids are fine).
        _add_candidate(env.database, "cand-tie-b", control_id="ctl-a", created_at=same_moment)
        _add_candidate(env.database, "cand-tie-a", control_id="ctl-a", created_at=same_moment)
        _add_candidate(env.database, "cand-newest", control_id="ctl-b", created_at=newer)

        response = _list_candidates(env)

        assert [row["id"] for row in response.json()["candidates"]] == [
            "cand-newest",
            "cand-tie-a",
            "cand-tie-b",
        ]

    def test_assessment_without_candidates_answers_an_empty_list(
        self, env: SimpleNamespace
    ) -> None:
        _seed_chain(env.database)

        response = _list_candidates(env)

        assert response.status_code == 200
        assert response.json() == {"assessment_id": ASSESSMENT_ID, "candidates": []}


# --- GET /mapping-candidates/{id} -------------------------------------------------------


class TestCandidateDetailRoute:
    def test_detail_carries_the_exact_keys_plus_citations_in_sequence_order(
        self, env: SimpleNamespace
    ) -> None:
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        _add_candidate(env.database, CANDIDATE_A, control_id="ctl-a", enhancement_id="enh-a1")
        # Cited OUT of sequence order on purpose: the response must be
        # ordered by the section's sequence_index, never insert/uuid4
        # order (Tension A resolution).
        _cite(env.database, CANDIDATE_A, "sec-1")
        _cite(env.database, CANDIDATE_A, "sec-0")

        response = _detail(env, CANDIDATE_A)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == _CANDIDATE_KEYS | {"citations"}
        assert body["id"] == CANDIDATE_A
        assert body["control_identifier"] == "AC-1"
        assert body["enhancement_identifier"] == "AC-1(1)"
        assert body["reasoning_summary"] == "The evidence supports this control."
        assert [(c["artifact_section_id"], c["locator"]) for c in body["citations"]] == [
            ("sec-0", "p1"),
            ("sec-1", "p2"),
        ]
        assert all(
            set(citation) == {"artifact_section_id", "locator"} for citation in body["citations"]
        )

    def test_detail_of_an_unknown_or_non_canonical_candidate_404s(
        self, env: SimpleNamespace
    ) -> None:
        _seed_chain(env.database)
        for candidate_id in [str(uuid.uuid4()), "not-a-uuid", str(uuid.uuid4()).upper()]:
            response = _detail(env, candidate_id)
            assert response.status_code == 404, candidate_id
            assert response.json()["error"]["code"] == "candidate_not_found"
            assert response.json()["error"]["message"] == "The mapping candidate was not found."


# --- POST /mapping-candidates/{id}/decisions (§7.5) -------------------------------------


class TestDecisionWriteRoute:
    def test_first_decision_answers_200_with_revision_one_under_the_local_identity(
        self, env: SimpleNamespace
    ) -> None:
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        _add_candidate(env.database, CANDIDATE_A, control_id="ctl-a")

        response = _decide(
            env,
            CANDIDATE_A,
            {
                "status": "approved",
                "notes": "Verified against the policy text.",
                "expected_revision": 0,
            },
        )

        assert response.status_code == 200  # Tension B: the S7 sync-write precedent
        body = response.json()
        assert set(body) == _DECISION_KEYS
        assert body["mapping_candidate_id"] == CANDIDATE_A
        assert body["revision"] == 1
        assert body["status"] == "approved"
        assert body["decided_by"] == LOCAL_ANALYST_ID
        assert body["notes"] == "Verified against the policy text."
        assert body["decided_at"] is not None
        with env.database.session() as session:
            row = session.get(AnalystDecision, body["id"])
            assert row is not None
            assert row.decided_by == LOCAL_ANALYST_ID

    def test_second_decision_appends_revision_two(self, env: SimpleNamespace) -> None:
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        _add_candidate(env.database, CANDIDATE_A, control_id="ctl-a")
        assert (
            _decide(
                env, CANDIDATE_A, {"status": "needs_review", "notes": None, "expected_revision": 0}
            ).status_code
            == 200
        )

        response = _decide(
            env,
            CANDIDATE_A,
            {"status": "rejected", "notes": "Wrong control.", "expected_revision": 1},
        )

        assert response.status_code == 200
        assert response.json()["revision"] == 2
        assert response.json()["status"] == "rejected"
        history = _history(env, CANDIDATE_A)
        assert [row["revision"] for row in history.json()["decisions"]] == [2, 1]

    def test_stale_expected_revision_conflicts_naming_only_the_current_revision(
        self, env: SimpleNamespace
    ) -> None:
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        _add_candidate(env.database, CANDIDATE_A, control_id="ctl-a")
        first = _decide(
            env,
            CANDIDATE_A,
            {"status": "approved", "notes": _OTHER_WRITER_MARK, "expected_revision": 0},
        )
        assert first.status_code == 200

        response = _decide(
            env,
            CANDIDATE_A,
            {"status": "rejected", "notes": "My stale decision.", "expected_revision": 0},
        )

        assert response.status_code == 409
        assert response.json()["error"]["code"] == "decision_revision_conflict"
        assert response.json()["error"]["message"] == (
            "This mapping changed since you loaded it (current revision 1); "
            "refetch and try again."
        )
        # The other writer's content never surfaces (§7.5 + T-10).
        assert _OTHER_WRITER_MARK not in response.text

    def test_body_shape_violations_are_the_generic_422_contract(self, env: SimpleNamespace) -> None:
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        _add_candidate(env.database, CANDIDATE_A, control_id="ctl-a")
        bad_bodies: list[dict[str, Any]] = [
            {"status": "unknown", "notes": None, "expected_revision": 0},  # off-vocabulary
            {"status": "Approved", "notes": None, "expected_revision": 0},  # case-exact
            {"status": "approved", "notes": "x" * 2001, "expected_revision": 0},  # over 2000
            {"status": "approved", "notes": 12, "expected_revision": 0},  # wrong notes type
            {"status": "approved", "expected_revision": 0, "extra": 1},  # unknown field
            {"notes": None, "expected_revision": 0},  # missing status
            {"status": "approved", "notes": None},  # missing expected_revision
            {"status": "approved", "notes": None, "expected_revision": 1.5},  # fractional
        ]
        for body in bad_bodies:
            response = _decide(env, CANDIDATE_A, body)
            assert response.status_code == 422, body
            assert response.json()["error"]["code"] == "validation_failed"
        # Exactly at the bound is the body model's own limit.
        assert (
            _decide(
                env,
                CANDIDATE_A,
                {"status": "approved", "notes": "x" * 2000, "expected_revision": 0},
            ).status_code
            == 200
        )

    def test_unknown_or_non_canonical_candidate_404s_before_any_write(
        self, env: SimpleNamespace
    ) -> None:
        _seed_chain(env.database)
        for candidate_id in [str(uuid.uuid4()), "not-a-uuid", str(uuid.uuid4()).upper()]:
            response = _decide(
                env, candidate_id, {"status": "approved", "notes": None, "expected_revision": 0}
            )
            assert response.status_code == 404, candidate_id
            assert response.json()["error"]["code"] == "candidate_not_found"
        with env.database.session() as session:
            assert list(session.scalars(select(AnalystDecision)).all()) == []

    def test_two_writers_same_expected_revision_exactly_one_commits_then_recovers(
        self, env: SimpleNamespace
    ) -> None:
        """E4 at route level: two writers carrying the same
        `expected_revision` — exactly one 200, one 409 (the revision, not
        the wall clock, decides); the loser refetches and retries with
        the current revision (the §9.5 recovery flow)."""
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        _add_candidate(env.database, CANDIDATE_A, control_id="ctl-a")

        first = _decide(
            env, CANDIDATE_A, {"status": "approved", "notes": "writer A", "expected_revision": 0}
        )
        second = _decide(
            env, CANDIDATE_A, {"status": "rejected", "notes": "writer B", "expected_revision": 0}
        )
        assert first.status_code == 200
        assert second.status_code == 409

        # The loser refetches: the append-only history shows exactly the
        # winner's row, and the retry with the CURRENT revision commits.
        history = _history(env, CANDIDATE_A).json()["decisions"]
        assert [row["revision"] for row in history] == [1]
        assert history[0]["notes"] == "writer A"
        retry = _decide(
            env,
            CANDIDATE_A,
            {"status": "needs_review", "notes": "writer B retry", "expected_revision": 1},
        )
        assert retry.status_code == 200
        assert retry.json()["revision"] == 2
        final = _history(env, CANDIDATE_A).json()["decisions"]
        assert [row["revision"] for row in final] == [2, 1]
        assert [row["notes"] for row in final] == ["writer B retry", "writer A"]


# --- GET /mapping-candidates/{id}/decisions (§7.5) ---------------------------------------


class TestDecisionHistoryRoute:
    def test_history_is_revision_desc_regardless_of_decided_at(self, env: SimpleNamespace) -> None:
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        _add_candidate(env.database, CANDIDATE_A, control_id="ctl-a")
        # decided_at order across revisions: rev1 > rev3 > rev2 — the
        # revision DESC order [3, 2, 1] must be independent of it.
        _add_decision(
            env.database,
            CANDIDATE_A,
            1,
            "needs_review",
            decided_at=datetime(2026, 6, 1, tzinfo=UTC),
        )
        _add_decision(
            env.database, CANDIDATE_A, 2, "rejected", decided_at=datetime(2026, 1, 1, tzinfo=UTC)
        )
        _add_decision(
            env.database, CANDIDATE_A, 3, "approved", decided_at=datetime(2026, 3, 1, tzinfo=UTC)
        )

        response = _history(env, CANDIDATE_A)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"mapping_candidate_id", "decisions"}
        assert body["mapping_candidate_id"] == CANDIDATE_A
        assert [row["revision"] for row in body["decisions"]] == [3, 2, 1]
        assert [row["status"] for row in body["decisions"]] == [
            "approved",
            "rejected",
            "needs_review",
        ]
        assert all(set(row) == _DECISION_KEYS for row in body["decisions"])

    def test_undecided_candidate_answers_an_empty_history(self, env: SimpleNamespace) -> None:
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        _add_candidate(env.database, CANDIDATE_A, control_id="ctl-a")

        response = _history(env, CANDIDATE_A)

        assert response.status_code == 200
        assert response.json() == {"mapping_candidate_id": CANDIDATE_A, "decisions": []}

    def test_history_of_an_unknown_or_non_canonical_candidate_404s(
        self, env: SimpleNamespace
    ) -> None:
        _seed_chain(env.database)
        for candidate_id in [str(uuid.uuid4()), "not-a-uuid"]:
            response = _history(env, candidate_id)
            assert response.status_code == 404, candidate_id
            assert response.json()["error"]["code"] == "candidate_not_found"


# --- GET /assessments/{id}/coverage-signals (§8.1, D-019) ---------------------------------


class TestCoverageRoute:
    def test_support_and_conflict_signals_coexist_unchanged(self, env: SimpleNamespace) -> None:
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        _add_candidate(env.database, "cand-sup", control_id="ctl-a", relationship="SUPPORTS")
        _add_candidate(env.database, "cand-con", control_id="ctl-a", relationship="CONFLICTS_WITH")
        _add_decision(
            env.database, "cand-sup", 1, "approved", decided_at=datetime(2026, 1, 1, tzinfo=UTC)
        )
        _add_decision(
            env.database, "cand-con", 1, "approved", decided_at=datetime(2026, 1, 1, tzinfo=UTC)
        )

        response = _coverage(env)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"assessment_id", "targets"}
        rows = _target_rows(body)
        control_a = rows[("ctl-a", None)]
        assert set(control_a) == _COVERAGE_KEYS  # the exact §8 keys
        # D-019: the booleans coexist — nothing is collapsed, no
        # sufficiency verdict, no "coverage %" anywhere in the response.
        assert control_a["support_present"] is True
        assert control_a["confirmed_conflict"] is True
        assert control_a["partial_support_present"] is False
        assert control_a["references_only"] is False  # suppressed by both
        assert control_a["review_pending"] is False
        assert control_a["analysis_incomplete"] is False
        assert "coverage" not in response.text.lower().replace("coverage-signals", "").replace(
            "coverage_signals", ""
        )

    def test_references_only_is_suppressed_by_any_stronger_signal(
        self, env: SimpleNamespace
    ) -> None:
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        # ctl-b: an approved REFERENCES and nothing stronger → true.
        _add_candidate(env.database, "cand-ref-b", control_id="ctl-b", relationship="REFERENCES")
        _add_decision(
            env.database, "cand-ref-b", 1, "approved", decided_at=datetime(2026, 1, 1, tzinfo=UTC)
        )
        # ctl-a: approved SUPPORTS *and* approved REFERENCES — the
        # reference signal is suppressed by the support signal.
        _add_candidate(env.database, "cand-sup-a", control_id="ctl-a", relationship="SUPPORTS")
        _add_candidate(env.database, "cand-ref-a", control_id="ctl-a", relationship="REFERENCES")
        _add_decision(
            env.database, "cand-sup-a", 1, "approved", decided_at=datetime(2026, 1, 1, tzinfo=UTC)
        )
        _add_decision(
            env.database, "cand-ref-a", 1, "approved", decided_at=datetime(2026, 1, 1, tzinfo=UTC)
        )

        rows = _target_rows(_coverage(env).json())

        assert rows[("ctl-b", None)]["references_only"] is True
        assert rows[("ctl-b", None)]["support_present"] is False
        assert rows[("ctl-a", None)]["support_present"] is True
        assert rows[("ctl-a", None)]["references_only"] is False

    def test_review_pending_counts_current_needs_review_and_no_decision(
        self, env: SimpleNamespace
    ) -> None:
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        # ctl-a: current needs_review → true.
        _add_candidate(env.database, "cand-nr", control_id="ctl-a", relationship="SUPPORTS")
        _add_decision(
            env.database, "cand-nr", 1, "needs_review", decided_at=datetime(2026, 1, 1, tzinfo=UTC)
        )
        # ctl-b: no decision row at all → needs_review by definition.
        _add_candidate(env.database, "cand-nodec", control_id="ctl-b", relationship="REFERENCES")
        # ctl-c: an EARLIER needs_review revision under a current
        # rejected — only the CURRENT status counts.
        _add_candidate(env.database, "cand-rej", control_id="ctl-c", relationship="SUPPORTS")
        _add_decision(
            env.database, "cand-rej", 1, "needs_review", decided_at=datetime(2026, 1, 1, tzinfo=UTC)
        )
        _add_decision(
            env.database, "cand-rej", 2, "rejected", decided_at=datetime(2026, 2, 1, tzinfo=UTC)
        )

        rows = _target_rows(_coverage(env).json())

        assert rows[("ctl-a", None)]["review_pending"] is True
        assert rows[("ctl-b", None)]["review_pending"] is True
        assert rows[("ctl-c", None)]["review_pending"] is False

    def test_analysis_incomplete_follows_the_supplied_target_rows(
        self, env: SimpleNamespace
    ) -> None:
        _seed_chain(env.database)
        # ctl-a: supplied on a PENDING section → incomplete (the run
        # must analyze the section's own artifact — the 0008 trigger).
        _add_run(env.database, "run-pend", artifact_id=ARTIFACT_2_ID)
        _add_section_result(env.database, "run-pend", "sec-b0", "pending")
        _add_supplied_target(env.database, "run-pend", "sec-b0", "ctl-a")
        # ctl-b: supplied ONLY on a succeeded section → NOT incomplete.
        _add_run(env.database, "run-done")
        _add_section_result(env.database, "run-done", "sec-0", "evaluated_with_mappings")
        _add_supplied_target(env.database, "run-done", "sec-0", "ctl-b")
        # ctl-c + the enhancement: supplied on a FAILED section → incomplete.
        _add_run(env.database, "run-fail", status="failed")
        _add_section_result(env.database, "run-fail", "sec-1", "failed")
        _add_supplied_target(env.database, "run-fail", "sec-1", "ctl-c")
        _add_supplied_target(env.database, "run-fail", "sec-1", "ctl-a", "enh-a1", supplied_order=1)
        # A failed section that never reached retrieval (no §3.3 rows)
        # contributes nothing.
        _add_run(env.database, "run-fail2", status="failed")
        _add_section_result(env.database, "run-fail2", "sec-1", "failed")
        # T-16: ANOTHER assessment's run supplied ctl-b on a pending
        # section — invisible here, so ctl-b stays complete.
        _add_run(env.database, "run-foreign", artifact_id=OTHER_ASSESSMENT_ARTIFACT_ID)
        _add_section_result(env.database, "run-foreign", "sec-o0", "pending")
        _add_supplied_target(env.database, "run-foreign", "sec-o0", "ctl-b")

        rows = _target_rows(_coverage(env).json())

        assert rows[("ctl-a", None)]["analysis_incomplete"] is True
        assert rows[("ctl-b", None)]["analysis_incomplete"] is False
        assert rows[("ctl-c", None)]["analysis_incomplete"] is True
        assert rows[("ctl-a", "enh-a1")]["analysis_incomplete"] is True

    def test_enhancement_targets_are_distinct_from_their_parent_control(
        self, env: SimpleNamespace
    ) -> None:
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        _add_candidate(env.database, "cand-enh", control_id="ctl-a", enhancement_id="enh-a1")
        _add_decision(
            env.database, "cand-enh", 1, "approved", decided_at=datetime(2026, 1, 1, tzinfo=UTC)
        )

        rows = _target_rows(_coverage(env).json())

        enhancement_row = rows[("ctl-a", "enh-a1")]
        assert enhancement_row["support_present"] is True
        assert enhancement_row["control_identifier"] == "AC-1"
        assert enhancement_row["enhancement_identifier"] == "AC-1(1)"
        # The parent's control-only row is its OWN target: the
        # enhancement's candidate never speaks for it.
        parent_row = rows[("ctl-a", None)]
        assert parent_row["support_present"] is False
        assert parent_row["review_pending"] is False

    def test_universe_is_the_pinned_release_in_position_order(self, env: SimpleNamespace) -> None:
        _seed_chain(env.database)
        # A framework-legal candidate pointing OUTSIDE the pinned release
        # (rel-map-2 is the same framework): the universe is the
        # assessment's OWN release — this candidate is represented
        # nowhere and corrupts no row.
        _add_run(env.database, "run-1")
        _add_candidate(env.database, "cand-cross", control_id="ctl-x")

        response = _coverage(env)

        assert response.status_code == 200
        rows = response.json()["targets"]
        assert [(row["control_id"], row["enhancement_id"]) for row in rows] == [
            ("ctl-a", None),
            ("ctl-a", "enh-a1"),
            ("ctl-b", None),
            ("ctl-c", None),
        ]
        # A target with no candidates and no supplied-target rows: all
        # six signals false, nothing invented.
        assert all(
            row[key] is False
            for row in rows
            for key in (
                "support_present",
                "partial_support_present",
                "confirmed_conflict",
                "references_only",
                "review_pending",
                "analysis_incomplete",
            )
        )

    def test_assessment_without_a_pinned_release_answers_an_empty_universe(
        self, env: SimpleNamespace
    ) -> None:
        _seed_chain(env.database)

        response = _coverage(env, ASSESSMENT_3_ID)

        assert response.status_code == 200
        assert response.json() == {"assessment_id": ASSESSMENT_3_ID, "targets": []}

    def test_unknown_or_non_canonical_assessment_404s(self, env: SimpleNamespace) -> None:
        _seed_chain(env.database)
        for assessment_id in [str(uuid.uuid4()), "not-a-uuid", str(uuid.uuid4()).upper()]:
            response = _coverage(env, assessment_id)
            assert response.status_code == 404, assessment_id
            assert response.json()["error"]["code"] == "assessment_not_found"
            assert response.json()["error"]["message"] == "The assessment was not found."


# --- wiring + hygiene ----------------------------------------------------------------------


class TestWiringAndHygiene:
    def test_decision_routes_need_the_coordinator_and_the_reads_do_not(
        self, tmp_path: Path
    ) -> None:
        """The §7.5 pair shares the S8-06 write routes' deps (503 without
        a wired coordinator); the candidate/coverage reads are pure
        database reads and always answer."""
        database = initialize_database(tmp_path)
        manager = ModelRuntimeManager(tmp_path / "llama-server")
        app = create_app(
            Settings(session_token=VALID_TOKEN), database=database, model_runtime=manager
        )
        client = TestClient(app)
        try:
            decided = client.post(
                f"/mapping-candidates/{uuid.uuid4()}/decisions",
                json={"status": "approved", "notes": None, "expected_revision": 0},
                headers=AUTH,
            )
            assert decided.status_code == 503
            assert decided.json()["error"]["code"] == "analysis_unavailable"
            history = client.get(f"/mapping-candidates/{uuid.uuid4()}/decisions", headers=AUTH)
            assert history.status_code == 503
            assert history.json()["error"]["code"] == "analysis_unavailable"
            # The reads never touch the coordinator: the canonical-UUID
            # 404s, not a 503.
            listed = client.get(f"/assessments/{uuid.uuid4()}/mapping-candidates", headers=AUTH)
            assert listed.status_code == 404
            assert listed.json()["error"]["code"] == "assessment_not_found"
            covered = client.get(f"/assessments/{uuid.uuid4()}/coverage-signals", headers=AUTH)
            assert covered.status_code == 404
            detailed = client.get(f"/mapping-candidates/{uuid.uuid4()}", headers=AUTH)
            assert detailed.status_code == 404
        finally:
            client.close()
            database.dispose()

    def test_no_evidence_content_in_any_error_body(self, env: SimpleNamespace) -> None:
        """T-10: the seeded evidence text (the tripwire, living on the
        other assessment's section) appears in no error response — the
        404s, the 409 conflict and the 422 bodies all carry fixed text
        only."""
        _seed_chain(env.database)
        _add_run(env.database, "run-1")
        _add_candidate(env.database, CANDIDATE_A, control_id="ctl-a")
        _add_decision(
            env.database,
            CANDIDATE_A,
            1,
            "approved",
            notes=_OTHER_WRITER_MARK,
            decided_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        bodies: list[str] = []
        # The 404s (canonical, non-canonical, uppercase) on every route.
        bodies.append(_list_candidates(env, str(uuid.uuid4())).text)
        bodies.append(_list_candidates(env, "not-a-uuid").text)
        bodies.append(_list_candidates(env, artifact_id="not-a-uuid").text)
        bodies.append(_detail(env, str(uuid.uuid4())).text)
        bodies.append(_detail(env, "not-a-uuid").text)
        bodies.append(_history(env, str(uuid.uuid4())).text)
        bodies.append(_coverage(env, str(uuid.uuid4())).text)
        # The 409 conflict (stale revision) + the 422 shape contract.
        bodies.append(
            _decide(
                env, CANDIDATE_A, {"status": "rejected", "notes": None, "expected_revision": 0}
            ).text
        )
        bodies.append(_decide(env, CANDIDATE_A, {"status": "nope", "expected_revision": 0}).text)
        for body in bodies:
            assert _ROUTE_MARK not in body, body
            assert _OTHER_WRITER_MARK not in body, body

    def test_decision_status_literal_matches_the_vocabulary(self) -> None:
        """Drift guard: the route body's Literal spells exactly what the
        DB vocabulary ships (the TS `DecisionStatus` union mirrors both)."""
        assert get_args(DecisionStatusBody) == DECISION_STATUSES
