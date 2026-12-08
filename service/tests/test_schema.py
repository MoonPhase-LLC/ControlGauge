"""S2-02: framework/control/assessment schema, constraints, metadata sync."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import Engine, func, inspect, select, text
from sqlalchemy.exc import IntegrityError, StatementError

from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.models import (
    ANALYSIS_FAILURE_CATEGORIES,
    ANALYSIS_RUN_STATUSES,
    ANALYSIS_STOP_REASONS,
    ARTIFACT_TAXONOMY,
    CHUNKER_VERSION,
    DECISION_NOTES_MAX,
    DECISION_STATUSES,
    EMBEDDING_SUBJECT_KINDS,
    LOCAL_ANALYST_ID,
    MAPPING_SOURCES,
    REASONING_SUMMARY_MAX,
    RELATIONSHIP_TYPES,
    RETRIEVAL_METHODS,
    SECTION_OUTCOMES,
    AnalysisRun,
    AnalysisRunSectionResult,
    AnalysisRunSectionTarget,
    AnalystDecision,
    Artifact,
    ArtifactClassification,
    ArtifactSection,
    Assessment,
    CatalogRelease,
    Control,
    ControlEnhancement,
    ControlFamily,
    ControlPart,
    EmbeddingVector,
    Framework,
    MappingCandidate,
    MappingCandidateSection,
)
from controlgauge_service.framework_catalog import (
    FrameworkMetadata,
    default_frameworks_root,
    load_framework_metadata,
    sync_frameworks,
)

from .conftest import SeedDataDir

SRC = Path(__file__).resolve().parents[1] / "src" / "controlgauge_service"


@pytest.fixture
def database(tmp_path: Path, seed_data_dir: SeedDataDir) -> Iterator[Database]:
    db = initialize_database(seed_data_dir(tmp_path))
    try:
        yield db
    finally:
        db.dispose()


def _add_framework(db: Database, framework_id: str = "fw-a", name: str = "Framework A") -> None:
    with db.session(write=True) as s:
        s.add(Framework(id=framework_id, name=name, version="1", source_reference=None))


def _add_release(
    db: Database, release_id: str = "rel-a", framework_id: str = "fw-a", version: str = "1"
) -> None:
    with db.session(write=True) as s:
        s.add(
            CatalogRelease(
                id=release_id,
                framework_id=framework_id,
                version=version,
                title="Release",
                source_format="test",
                source_file_name="catalog.json",
                source_sha256="0" * 64,
                license_notice="notice",
                attribution="attribution",
            )
        )


def _control(
    control_id: str,
    identifier: str,
    *,
    family_id: str | None = None,
    framework_id: str = "fw-a",
    release_id: str = "rel-a",
) -> Control:
    return Control(
        id=control_id,
        framework_id=framework_id,
        catalog_release_id=release_id,
        family_id=family_id,
        source_id=identifier.lower(),
        identifier=identifier,
        title="t",
        position=0,
    )


def test_upgrade_from_empty_creates_every_table(database: Database) -> None:
    tables = set(inspect(database.engine).get_table_names())
    assert {
        "alembic_version",
        "framework",
        "catalog_release",
        "control_family",
        "control",
        "control_enhancement",
        "control_part",
        "control_parameter",
        "control_link",
        "catalog_resource",
        "baseline",
        "baseline_member",
        "assessment",
    } <= tables


def test_column_shape_matches_database_md(database: Database) -> None:
    insp = inspect(database.engine)

    def cols(table: str) -> dict[str, bool]:
        return {c["name"]: c["nullable"] for c in insp.get_columns(table)}

    assert cols("framework") == {
        "id": False,
        "name": False,
        "version": False,
        "source_reference": True,
    }
    assert cols("control_family") == {
        "id": False,
        "framework_id": False,
        "catalog_release_id": False,
        "source_id": False,
        "identifier": False,
        "name": False,
        "position": False,
    }
    assert cols("control") == {
        "id": False,
        "framework_id": False,
        "catalog_release_id": False,
        "family_id": True,  # D-016: a control may attach directly to its framework
        "source_id": False,
        "identifier": False,
        "title": False,
        "status": True,
        "position": False,
    }
    assert cols("control_enhancement") == {
        "id": False,
        "control_id": False,
        "catalog_release_id": False,
        "source_id": False,
        "identifier": False,
        "title": False,
        "status": True,
        "position": False,
    }
    assert cols("assessment") == {
        "id": False,
        "framework_id": False,
        "catalog_release_id": True,
        "name": False,
        "description": True,
        "created_at": False,
    }


def test_startup_imports_the_shipped_catalog_into_one_current_release(
    database: Database,
) -> None:
    with database.session() as s:
        releases = s.scalars(select(CatalogRelease)).all()
        assert [(r.framework_id, r.version, r.is_current) for r in releases] == [
            ("nist-800-53-rev5", "5.2.0", True)
        ]
        for model in (ControlFamily, Control, ControlEnhancement):
            assert (s.scalar(select(func.count()).select_from(model)) or 0) > 0


def test_startup_registers_framework_metadata_from_files(database: Database) -> None:
    with database.session() as s:
        frameworks = s.scalars(select(Framework)).all()
    assert [f.id for f in frameworks] == ["nist-800-53-rev5"]
    assert frameworks[0].name == "NIST SP 800-53"
    assert frameworks[0].version == "Revision 5"


def _non_docstring_strings(tree: ast.AST) -> Iterator[str]:
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstrings.add(id(body[0].value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in docstrings:
                yield node.value


def test_service_code_is_not_nist_hardcoded() -> None:
    """ARCHITECTURE §8: framework specifics live in data files, never in code.
    Docstrings may mention NIST; no executable string literal may."""
    pattern = re.compile(r"nist|800-53", re.IGNORECASE)
    hits = [
        f"{path.relative_to(SRC)}: {value!r}"
        for path in SRC.rglob("*.py")
        for value in _non_docstring_strings(ast.parse(path.read_text(encoding="utf-8")))
        if pattern.search(value)
    ]
    assert hits == []


def test_foreign_keys_reject_missing_framework(database: Database) -> None:
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(Assessment(id="a1", framework_id="does-not-exist", name="x"))


def test_framework_in_use_cannot_be_deleted(database: Database) -> None:
    _add_framework(database)
    with database.session(write=True) as s:
        s.add(Assessment(id="a1", framework_id="fw-a", name="x"))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.execute(text("DELETE FROM framework WHERE id = 'fw-a'"))


def test_control_family_must_belong_to_the_controls_release(database: Database) -> None:
    _add_framework(database, "fw-a", "Framework A")
    _add_release(database, "rel-a", "fw-a", "1")
    _add_release(database, "rel-a2", "fw-a", "2")
    with database.session(write=True) as s:
        s.add(
            ControlFamily(
                id="fam-a",
                framework_id="fw-a",
                catalog_release_id="rel-a",
                source_id="f",
                identifier="F",
                name="Family",
                position=0,
            )
        )
    # Same release: allowed.
    with database.session(write=True) as s:
        s.add(_control("c1", "C-1", family_id="fam-a"))
    # Family from a different release: rejected by the composite FK.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_control("c2", "C-1", family_id="fam-a", release_id="rel-a2"))


def test_release_must_belong_to_the_controls_framework(database: Database) -> None:
    _add_framework(database, "fw-a", "Framework A")
    _add_framework(database, "fw-b", "Framework B")
    _add_release(database, "rel-a", "fw-a")
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_control("c1", "C-1", framework_id="fw-b", release_id="rel-a"))


def test_control_without_family_attaches_to_framework(database: Database) -> None:
    _add_framework(database)
    _add_release(database)
    with database.session(write=True) as s:
        s.add(_control("c1", "X"))
    with database.session(write=True) as s:
        s.add(
            ControlEnhancement(
                id="e1",
                control_id="c1",
                catalog_release_id="rel-a",
                source_id="x.1",
                identifier="X(1)",
                title="t",
                position=0,
            )
        )


def test_control_identifier_unique_per_release(database: Database) -> None:
    _add_framework(database)
    _add_release(database, "rel-a", version="1")
    _add_release(database, "rel-b", version="2")
    with database.session(write=True) as s:
        s.add(_control("c1", "X"))
        s.add(_control("c-other-release", "X", release_id="rel-b"))  # allowed
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_control("c2", "X"))


def test_enhancement_requires_existing_control(database: Database) -> None:
    _add_framework(database)
    _add_release(database)
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(
            ControlEnhancement(
                id="e1",
                control_id="missing",
                catalog_release_id="rel-a",
                source_id="x",
                identifier="X",
                title="t",
                position=0,
            )
        )


@pytest.mark.parametrize(
    "owners",
    [{}, {"control_id": "c1", "enhancement_id": None, "family_id": "fam-x"}],
)
def test_part_needs_exactly_one_owner(database: Database, owners: dict[str, str | None]) -> None:
    _add_framework(database)
    _add_release(database)
    with database.session(write=True) as s:
        s.add(_control("c1", "X"))
        s.add(
            ControlFamily(
                id="fam-x",
                framework_id="fw-a",
                catalog_release_id="rel-a",
                source_id="fx",
                identifier="FX",
                name="Family",
                position=0,
            )
        )
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(ControlPart(id="p1", catalog_release_id="rel-a", position=0, name="n", **owners))


# --- immutability (PD-013 / PD-015) ---------------------------------------------

_CONTENT_UPDATES = [
    "UPDATE control SET title = 'changed'",
    "UPDATE control_part SET prose = 'changed'",
    "UPDATE control_enhancement SET status = NULL",
    "UPDATE control_parameter SET label = 'changed'",
    "UPDATE control_link SET href = '#x'",
    "UPDATE control_family SET name = 'changed'",
    "UPDATE baseline SET title = 'changed'",
    "UPDATE baseline_member SET control_id = control_id",
    "UPDATE catalog_resource SET title = 'changed'",
    "UPDATE catalog_release SET source_sha256 = '" + "1" * 64 + "'",
    "UPDATE catalog_release SET version = '9.9.9'",
]


@pytest.mark.parametrize("statement", _CONTENT_UPDATES)
def test_imported_catalog_content_cannot_be_updated(database: Database, statement: str) -> None:
    with pytest.raises(IntegrityError, match="catalog_content_immutable"):
        with database.session(write=True) as s:
            s.execute(text(statement))


def test_release_current_flag_may_change(database: Database) -> None:
    with database.session(write=True) as s:
        s.execute(text("UPDATE catalog_release SET is_current = 0"))
        s.execute(text("UPDATE catalog_release SET is_current = 1"))


def test_only_one_current_release_per_framework(database: Database) -> None:
    _add_framework(database)
    _add_release(database, "rel-a", version="1")
    _add_release(database, "rel-b", version="2")
    with database.session(write=True) as s:
        s.execute(text("UPDATE catalog_release SET is_current = 1 WHERE id = 'rel-a'"))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.execute(text("UPDATE catalog_release SET is_current = 1 WHERE id = 'rel-b'"))


@pytest.mark.parametrize("new_value", ["'rel-b'", "NULL"])
def test_pinned_assessment_release_cannot_change(database: Database, new_value: str) -> None:
    _add_framework(database)
    _add_release(database, "rel-a", version="1")
    _add_release(database, "rel-b", version="2")
    with database.session(write=True) as s:
        s.add(Assessment(id="a1", framework_id="fw-a", name="x"))
    # Unpinned -> pinned is allowed once.
    with database.session(write=True) as s:
        s.execute(text("UPDATE assessment SET catalog_release_id = 'rel-a' WHERE id = 'a1'"))
    with pytest.raises(IntegrityError, match="assessment_catalog_release_pinned"):
        with database.session(write=True) as s:
            s.execute(text(f"UPDATE assessment SET catalog_release_id = {new_value}"))  # noqa: S608
    # Other fields stay editable at the database level.
    with database.session(write=True) as s:
        s.execute(text("UPDATE assessment SET name = 'renamed' WHERE id = 'a1'"))


def test_assessment_cannot_pin_a_release_of_another_framework(database: Database) -> None:
    _add_framework(database, "fw-a", "Framework A")
    _add_framework(database, "fw-b", "Framework B")
    _add_release(database, "rel-b", "fw-b")
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(Assessment(id="a1", framework_id="fw-a", catalog_release_id="rel-b", name="x"))


@pytest.mark.parametrize(
    ("name", "description"),
    [("   ", None), ("x" * 201, None), ("ok", "d" * 2001)],
)
def test_assessment_check_constraints(database: Database, name: str, description: str) -> None:
    _add_framework(database)
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(Assessment(id="a1", framework_id="fw-a", name=name, description=description))


def test_created_at_round_trips_as_utc(database: Database) -> None:
    _add_framework(database)
    local = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone(timedelta(hours=-6)))
    with database.session(write=True) as s:
        s.add(Assessment(id="a1", framework_id="fw-a", name="x", created_at=local))
    with database.session() as s:
        stored = s.get(Assessment, "a1")
        assert stored is not None
        assert stored.created_at == local
        assert stored.created_at.tzinfo == UTC


def test_naive_datetime_is_rejected(database: Database) -> None:
    _add_framework(database)
    with pytest.raises(StatementError), database.session(write=True) as s:
        s.add(Assessment(id="a1", framework_id="fw-a", name="x", created_at=datetime(2026, 1, 1)))


def test_writes_use_begin_immediate(database: Database) -> None:
    statements: list[str] = []
    engine: Engine = database.engine

    from sqlalchemy import event

    def _capture(conn: object, cursor: object, statement: str, *args: object) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _capture)
    try:
        with database.session(write=True) as s:
            s.execute(text("SELECT 1"))
    finally:
        event.remove(engine, "before_cursor_execute", _capture)
    assert "BEGIN IMMEDIATE" in statements


# --- framework metadata files (untrusted input) ---------------------------------


def _write(root: Path, directory: str, payload: object) -> None:
    (root / directory).mkdir(parents=True)
    (root / directory / "framework.json").write_text(json.dumps(payload), encoding="utf-8")


def test_repository_metadata_file_is_found_and_valid() -> None:
    root = default_frameworks_root()
    assert root is not None
    ids = [m.id for m in load_framework_metadata(root)]
    assert ids == ["nist-800-53-rev5"]


def test_invalid_metadata_files_are_skipped(tmp_path: Path) -> None:
    _write(tmp_path, "good", {"id": "good", "name": "Good", "version": "1"})
    _write(tmp_path, "extra", {"id": "extra", "name": "E", "version": "1", "official_text": "x"})
    _write(tmp_path, "bad-id", {"id": "Bad ID!", "name": "B", "version": "1"})
    _write(tmp_path, "blank", {"id": "blank", "name": "  ", "version": "1"})
    _write(tmp_path, "dupe", {"id": "good", "name": "Dupe", "version": "2"})
    (tmp_path / "notjson").mkdir()
    (tmp_path / "notjson" / "framework.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "huge").mkdir()
    (tmp_path / "huge" / "framework.json").write_text(" " * (65 * 1024), encoding="utf-8")

    ids = [m.id for m in load_framework_metadata(tmp_path)]
    assert ids == ["good"]


def test_sync_inserts_then_updates_without_deleting(database: Database) -> None:
    first = FrameworkMetadata(id="fw-x", name="X", version="1", source_reference="ref")
    assert sync_frameworks(database, [first]) == 2  # plus the repository framework
    with database.session(write=True) as s:
        s.add(Assessment(id="a1", framework_id="fw-x", name="kept"))

    renamed = FrameworkMetadata(id="fw-x", name="X renamed", version="1.1")
    sync_frameworks(database, [renamed])
    sync_frameworks(database, [])  # absence never deletes
    with database.session() as s:
        row = s.get(Framework, "fw-x")
        assert row is not None
        assert (row.name, row.version, row.source_reference) == ("X renamed", "1.1", None)
        assert s.get(Assessment, "a1") is not None


# --- Sprint 7: artifact classification (migration 0007, DATABASE.md §12) ---------


def test_artifact_taxonomy_is_the_closed_vocabulary() -> None:
    """PD-028: exactly seven values, never an eighth. The migration, the
    validator, the routes and the UI mirror all import this tuple."""
    assert ARTIFACT_TAXONOMY == (
        "policy",
        "procedure",
        "technical_export",
        "report",
        "log",
        "spreadsheet",
        "unknown",
    )


def _add_artifact(db: Database, artifact_id: str = "art-1") -> None:
    """The minimal parent chain for classification rows: framework ->
    assessment -> artifact. Separate transactions: the ORM has no
    relationships, so flush order would not respect the FK otherwise."""
    _add_framework(db)
    with db.session(write=True) as s:
        s.add(Assessment(id="as-1", framework_id="fw-a", name="x"))
    with db.session(write=True) as s:
        s.add(
            Artifact(
                id=artifact_id,
                assessment_id="as-1",
                filename="evidence.txt",
                sha256_hash="a" * 64,
                size_bytes=10,
                format="txt",
                mime_type="text/plain",
            )
        )


def _ai_classification(
    artifact_id: str = "art-1", attempt: int = 1, **overrides: object
) -> ArtifactClassification:
    row = ArtifactClassification(
        id=f"ac-{attempt}",
        artifact_id=artifact_id,
        source="ai",
        outcome="succeeded",
        label="policy",
        rationale="states it",
        model_provider="local_model",
        model_id="mf-1",
        model_display_name="Model",
        model_version="v1",
        model_digest="b" * 64,
        prompt_template_version="1",
        input_chars=120,
        validation_outcome="passed",
        attempt=attempt,
    )
    for key, value in overrides.items():
        setattr(row, key, value)
    return row


def test_artifact_classification_column_shape_matches_database_md(
    database: Database,
) -> None:
    insp = inspect(database.engine)
    assert {c["name"]: c["nullable"] for c in insp.get_columns("artifact_classification")} == {
        "id": False,
        "artifact_id": False,
        "source": False,
        "outcome": False,
        "label": True,
        "rationale": True,
        "evidence_json": True,
        "model_provider": True,
        "model_id": True,
        "model_display_name": True,
        "model_version": True,
        "model_digest": True,
        "prompt_template_version": True,
        "input_chars": False,
        "validation_outcome": True,
        "failure_category": True,
        "attempt": False,
        "created_at": False,
    }


def test_classification_unique_indexes_exist(database: Database) -> None:
    insp = inspect(database.engine)
    # Folded §11 N2: the endpoint duplicate rule's TOCTOU backstop is a
    # standalone UNIQUE index over the rule's full scope.
    endpoint_indexes = {i["name"]: bool(i["unique"]) for i in insp.get_indexes("external_endpoint")}
    assert endpoint_indexes["uq_external_endpoint_backend_base_url_capabilities"] is True
    # The attempt history's uniqueness is a named table UNIQUE constraint
    # (SQLite backs it with an auto-index, so the inspector reports it via
    # get_unique_constraints, not get_indexes).
    classification_constraints = {
        c["name"]: c["column_names"] for c in insp.get_unique_constraints("artifact_classification")
    }
    assert classification_constraints["uq_artifact_classification_artifact_id_attempt"] == [
        "artifact_id",
        "attempt",
    ]
    classification_indexes = {
        i["name"]: bool(i["unique"]) for i in insp.get_indexes("artifact_classification")
    }
    assert classification_indexes["ix_artifact_classification_artifact_id"] is False


def test_artifact_classification_column_pairing(database: Database) -> None:
    _add_artifact(database)
    # classification without classification_source (and the inverse).
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.execute(text("UPDATE artifact SET classification = 'policy'"))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.execute(text("UPDATE artifact SET classification_source = 'ai'"))
    # Outside the taxonomy.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.execute(
            text("UPDATE artifact SET classification = 'gadget', classification_source = 'ai'")
        )
    # The happy path: a taxonomy value paired with its source.
    with database.session(write=True) as s:
        s.execute(
            text("UPDATE artifact SET classification = 'policy', classification_source = 'analyst'")
        )


def test_artifact_classification_check_domains(database: Database) -> None:
    _add_artifact(database)
    with database.session(write=True) as s:
        s.add(_ai_classification())
    # (artifact_id, attempt) is unique -- a new attempt number is required.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_ai_classification(attempt=1))
    with database.session(write=True) as s:
        s.add(_ai_classification(attempt=2))
    # source / outcome / validation domains.
    for field, bad in (
        ("source", "crowd"),
        ("outcome", "maybe"),
        ("validation_outcome", "excellent"),
    ):
        with pytest.raises(IntegrityError), database.session(write=True) as s:
            s.add(_ai_classification(attempt=3, **{field: bad}))
    # label pairing: succeeded needs a taxonomy label, failed has none.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_ai_classification(attempt=3, label="gadget"))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_ai_classification(attempt=3, outcome="failed"))
    # failure pairing + vocabulary.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_ai_classification(attempt=3, outcome="failed", label=None))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_ai_classification(attempt=3, failure_category="request_timeout"))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_ai_classification(attempt=3, outcome="failed", label=None, failure_category="vibes"))
    # model fields: an ai attempt names its model; an analyst attempt
    # carries none of them.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_ai_classification(attempt=3, model_provider=None))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_ai_classification(attempt=3, source="analyst"))
    # structural bounds.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_ai_classification(attempt=0))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_ai_classification(attempt=3, input_chars=-1))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_ai_classification(attempt=3, evidence_json="x" * 64_001))


def test_analyst_classification_round_trips(database: Database) -> None:
    """An analyst correction is a plain succeeded attempt: no model fields,
    no validation outcome, zero-citation evidence allowed."""
    _add_artifact(database)
    with database.session(write=True) as s:
        s.add(
            ArtifactClassification(
                id="ac-1",
                artifact_id="art-1",
                source="analyst",
                outcome="succeeded",
                label="log",
                rationale="human correction",
                input_chars=0,
                attempt=1,
            )
        )
    with database.session() as s:
        row = s.get(ArtifactClassification, "ac-1")
        assert row is not None
        assert (row.source, row.outcome, row.label) == ("analyst", "succeeded", "log")
        assert row.model_provider is None and row.validation_outcome is None


# --- Sprint 8: analysis runs (migration 0008, DATABASE.md §13) --------------------


def test_analysis_vocabularies_are_the_closed_sets() -> None:
    """The migration, the (upcoming) coordinator/validator and the UI mirror
    all import these tuples -- never a second copy (spec §3.7)."""
    assert ANALYSIS_RUN_STATUSES == (
        "queued",
        "running",
        "succeeded",
        "partially_succeeded",
        "failed",
        "cancelled",
        "interrupted",
    )
    assert ANALYSIS_STOP_REASONS == (
        "model_not_ready",
        "embedding_model_not_ready",
        "embedding_index_unavailable",
        "framework_data_missing",
        "cancelled_by_user",
        "service_restart",
        "coordinator_error",
    )
    assert SECTION_OUTCOMES == (
        "pending",
        "running",
        "no_candidates_retrieved",
        "evaluated_no_mappings",
        "evaluated_with_mappings",
        "failed",
    )
    assert ANALYSIS_FAILURE_CATEGORIES == (
        "model_not_ready",
        "framework_data_missing",
        "invalid_output",
        "request_timeout",
        "transport_error",
        "child_exited",
        "server_error",
        "auth_rejected",
        "context_too_small",
        "input_too_long",
        "embedding_index_unavailable",
        "embedding_failed",
    )
    assert EMBEDDING_SUBJECT_KINDS == ("control", "enhancement", "section")
    assert CHUNKER_VERSION == "sprint9-heading-aware-v1"


def _add_analysis_parents(db: Database) -> None:
    """framework -> release -> assessment -> control -> enhancement ->
    artifact -> sections. Separate transactions: the ORM has no
    relationships, so flush order would not respect the FKs otherwise."""
    _add_framework(db)
    _add_release(db)
    with db.session(write=True) as s:
        s.add(Assessment(id="as-1", framework_id="fw-a", name="x", catalog_release_id="rel-a"))
    with db.session(write=True) as s:
        s.add(_control("c1", "C-1"))
    with db.session(write=True) as s:
        s.add(
            ControlEnhancement(
                id="e1",
                control_id="c1",
                catalog_release_id="rel-a",
                source_id="c1.1",
                identifier="C-1(1)",
                title="t",
                position=0,
            )
        )
    with db.session(write=True) as s:
        s.add(
            Artifact(
                id="art-1",
                assessment_id="as-1",
                filename="evidence.txt",
                sha256_hash="a" * 64,
                size_bytes=10,
                format="txt",
                mime_type="text/plain",
                parse_status="parsed",
                section_count=2,
            )
        )
    with db.session(write=True) as s:
        s.add(
            ArtifactSection(
                id="sec-1", artifact_id="art-1", sequence_index=0, content="alpha", locator="p1"
            )
        )
    with db.session(write=True) as s:
        s.add(
            ArtifactSection(
                id="sec-2", artifact_id="art-1", sequence_index=1, content="beta", locator="p2"
            )
        )


def _analysis_run(run_id: str = "run-1", **overrides: object) -> AnalysisRun:
    row = AnalysisRun(
        id=run_id,
        artifact_id="art-1",
        status="queued",
        framework_id="fw-a",
        catalog_release_id="rel-a",
        framework_version="1",
        chunker_version=CHUNKER_VERSION,
        retrieval_top_n=8,
        retrieval_config_version="v1",
        prompt_template_version="1",
    )
    for key, value in overrides.items():
        setattr(row, key, value)
    return row


def _section_result(result_id: str = "sr-1", **overrides: object) -> AnalysisRunSectionResult:
    row = AnalysisRunSectionResult(
        id=result_id,
        analysis_run_id="run-1",
        artifact_section_id="sec-1",
        outcome="pending",
    )
    for key, value in overrides.items():
        setattr(row, key, value)
    return row


def _section_target(target_id: str = "st-1", **overrides: object) -> AnalysisRunSectionTarget:
    row = AnalysisRunSectionTarget(
        id=target_id,
        analysis_run_id="run-1",
        artifact_section_id="sec-1",
        control_id="c1",
        enhancement_id=None,
        supplied_order=0,
    )
    for key, value in overrides.items():
        setattr(row, key, value)
    return row


def _vector(vector_id: str = "ev-1", **overrides: object) -> EmbeddingVector:
    row = EmbeddingVector(
        id=vector_id,
        config_digest="b" * 64,
        subject_kind="section",
        subject_id="sec-1",
        catalog_release_id=None,
        dimension=4,
        vector=b"\x00\x00\x80?\x00\x00\x00@\x00\x00@@\x00\x00\x80@",
    )
    for key, value in overrides.items():
        setattr(row, key, value)
    return row


def test_analysis_run_column_shape_matches_spec(database: Database) -> None:
    insp = inspect(database.engine)
    assert {c["name"]: c["nullable"] for c in insp.get_columns("analysis_run")} == {
        "id": False,
        "artifact_id": False,
        "status": False,
        "stop_reason": True,
        "superseded_by_analysis_run_id": True,
        "model_provider": True,
        "model_id": True,
        "model_display_name": True,
        "model_version": True,
        "model_digest": True,
        "embedding_model_provider": True,
        "embedding_model_id": True,
        "embedding_model_display_name": True,
        "embedding_model_version": True,
        "embedding_model_digest": True,
        "embedding_dimensions": True,
        "embedding_normalization": True,
        "embedding_similarity_metric": True,
        "embedding_config_version": True,
        "framework_id": False,
        "catalog_release_id": False,
        "framework_version": False,
        "parser_version": True,
        "chunker_version": False,
        "retrieval_top_n": False,
        "retrieval_config_version": False,
        "prompt_template_version": False,
        "inference_settings": True,
        "created_at": False,
        "started_at": True,
        "completed_at": True,
    }
    assert {c["name"]: c["nullable"] for c in insp.get_columns("analysis_run_section_result")} == {
        "id": False,
        "analysis_run_id": False,
        "artifact_section_id": False,
        "outcome": False,
        "failure_category": True,
        "attempt_count": False,
        "started_at": True,
        "completed_at": True,
    }
    assert {c["name"]: c["nullable"] for c in insp.get_columns("analysis_run_section_target")} == {
        "id": False,
        "analysis_run_id": False,
        "artifact_section_id": False,
        "control_id": False,
        "enhancement_id": True,
        "supplied_order": False,
        "created_at": False,
    }
    assert {c["name"]: c["nullable"] for c in insp.get_columns("embedding_vector")} == {
        "id": False,
        "config_digest": False,
        "subject_kind": False,
        "subject_id": False,
        "catalog_release_id": True,
        "dimension": False,
        "vector": False,
        "embedded_at": False,
    }


def test_analysis_check_constraints_are_present(database: Database) -> None:
    """Every spec §3 CHECK lands with its convention-applied name
    (`ck_<table>_<spec-name>` -- the 0007 naming discipline)."""
    insp = inspect(database.engine)
    assert {
        "ck_analysis_run_analysis_run_status_known",
        "ck_analysis_run_analysis_run_stop_reason_known",
        "ck_analysis_run_analysis_run_stop_reason_pairing",
        "ck_analysis_run_embedding_dimensions_positive",
        "ck_analysis_run_analysis_run_top_n_positive",
    } <= {c["name"] for c in insp.get_check_constraints("analysis_run")}
    assert {
        "ck_analysis_run_section_result_section_outcome_known",
        "ck_analysis_run_section_result_section_failure_category_known",
        "ck_analysis_run_section_result_section_failure_pairing",
        "ck_analysis_run_section_result_section_attempt_count_non_negative",
    } <= {c["name"] for c in insp.get_check_constraints("analysis_run_section_result")}
    assert {
        "ck_embedding_vector_embedding_vector_kind_known",
        "ck_embedding_vector_embedding_vector_dimension_positive",
        "ck_embedding_vector_embedding_vector_release_pairing",
    } <= {c["name"] for c in insp.get_check_constraints("embedding_vector")}


def test_analysis_unique_and_partial_indexes_exist(database: Database) -> None:
    insp = inspect(database.engine)
    # Table-level UNIQUE constraints (SQLite backs them with auto-indexes,
    # reported via get_unique_constraints).
    result_constraints = {
        c["name"]: c["column_names"]
        for c in insp.get_unique_constraints("analysis_run_section_result")
    }
    assert result_constraints["uq_section_result_run_section"] == [
        "analysis_run_id",
        "artifact_section_id",
    ]
    vector_constraints = {
        c["name"]: c["column_names"] for c in insp.get_unique_constraints("embedding_vector")
    }
    assert vector_constraints["uq_embedding_vector_subject"] == [
        "config_digest",
        "subject_kind",
        "subject_id",
    ]
    # The NULL-correct uniqueness pair: two PARTIAL unique indexes.
    target_indexes = {
        i["name"]: bool(i["unique"]) for i in insp.get_indexes("analysis_run_section_target")
    }
    assert target_indexes["uq_section_target_control_only"] is True
    assert target_indexes["uq_section_target_enhancement"] is True
    assert target_indexes["ix_section_target_run_section"] is False
    assert target_indexes["ix_section_target_control"] is False
    assert target_indexes["ix_section_target_enhancement"] is False
    run_indexes = {i["name"] for i in insp.get_indexes("analysis_run")}
    assert {
        "ix_analysis_run_artifact_id",
        "ix_analysis_run_status_created",
        "ix_analysis_run_superseded_by",
    } <= run_indexes
    assert "ix_section_result_section" in {
        i["name"] for i in insp.get_indexes("analysis_run_section_result")
    }
    assert "ix_embedding_vector_digest" in {i["name"] for i in insp.get_indexes("embedding_vector")}


def test_analysis_triggers_exist(database: Database) -> None:
    """Triggers are DDL the ORM does not mirror (spec §3.7) -- pinned by
    name; their firing behavior is proven in `test_migration_0008.py`."""
    with database.engine.connect() as connection:
        names = {
            row[0]
            for row in connection.execute(
                text("SELECT name FROM sqlite_master WHERE type='trigger'")
            ).fetchall()
        }
    assert {
        "trg_analysis_run_identity_fixed",
        "trg_analysis_run_supersession",
        "trg_section_result_same_artifact",
        "trg_section_target_same_artifact",
    } <= names


def test_analysis_run_check_domains(database: Database) -> None:
    _add_analysis_parents(database)
    with database.session(write=True) as s:
        s.add(_analysis_run())
    # status domain.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_analysis_run("run-bad", status="executing"))
    # pairing both ways.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_analysis_run("run-early-stop", status="running", stop_reason="coordinator_error"))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_analysis_run("run-no-stop", status="failed"))
    # structural bounds.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_analysis_run("run-zero-n", retrieval_top_n=0))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_analysis_run("run-zero-dim", embedding_dimensions=0))


def test_section_result_check_domains(database: Database) -> None:
    _add_analysis_parents(database)
    with database.session(write=True) as s:
        s.add(_analysis_run())
    with database.session(write=True) as s:
        s.add(_section_result())
    # outcome domain.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_section_result("sr-bad", outcome="skipped"))
    # failure pairing both ways + category vocabulary.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_section_result("sr-failed-no-cat", outcome="failed"))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_section_result("sr-pending-cat", failure_category="request_timeout"))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(
            _section_result(
                "sr-bad-cat",
                outcome="failed",
                failure_category="exploded",
                attempt_count=1,
            )
        )
    # attempt_count is structural, never negative.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_section_result("sr-neg", attempt_count=-1))
    # duplicate (run, section) rows refuse (D8).
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_section_result("sr-dup"))
    # a different section of the same run is a legal row; attempt_count
    # defaults to 0 (never reached the model).
    with database.session(write=True) as s:
        s.add(_section_result("sr-sec2", artifact_section_id="sec-2"))
    with database.session() as s:
        row = s.get(AnalysisRunSectionResult, "sr-sec2")
        assert row is not None
        assert row.attempt_count == 0


def test_section_target_partial_uniqueness(database: Database) -> None:
    """The NULL-correct uniqueness pair at the ORM level: control-only
    duplicates refuse, enhancement duplicates refuse, control-only and
    enhancement rows for the same section coexist."""
    _add_analysis_parents(database)
    with database.session(write=True) as s:
        s.add(_analysis_run())
    with database.session(write=True) as s:
        s.add(_section_target())
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_section_target("st-dup"))
    with database.session(write=True) as s:
        s.add(_section_target("st-enh", enhancement_id="e1", supplied_order=1))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_section_target("st-dup-enh", enhancement_id="e1", supplied_order=2))
    with database.session(write=True) as s:
        s.add(_section_target("st-sec2", artifact_section_id="sec-2", supplied_order=0))


def test_embedding_vector_check_domains_and_round_trip(database: Database) -> None:
    _add_analysis_parents(database)
    with database.session(write=True) as s:
        s.add(_vector())
    # subject_kind domain.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_vector("ev-bad", subject_kind="artifact"))
    # dimension is positive.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_vector("ev-zero", dimension=0))
    # release pairing both ways.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_vector("ev-section-release", catalog_release_id="rel-a"))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_vector("ev-control-no-release", subject_kind="control", subject_id="c1"))
    # one vector per (configuration, subject).
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_vector("ev-dup"))
    # the bytes round-trip; a catalog-reference vector carries its release.
    with database.session(write=True) as s:
        s.add(
            _vector(
                "ev-enh",
                subject_kind="enhancement",
                subject_id="e1",
                catalog_release_id="rel-a",
            )
        )
    with database.session() as s:
        row = s.get(EmbeddingVector, "ev-1")
        assert row is not None
        assert row.vector == b"\x00\x00\x80?\x00\x00\x00@\x00\x00@@\x00\x00\x80@"
        assert row.dimension == 4
        assert row.catalog_release_id is None
        enhanced = s.get(EmbeddingVector, "ev-enh")
        assert enhanced is not None
        assert enhanced.catalog_release_id == "rel-a"


def test_same_artifact_triggers_bind_orm_writes(database: Database) -> None:
    """The same-artifact triggers fire for ORM writers too (every writer is
    bound, not just raw SQL)."""
    _add_analysis_parents(database)
    with database.session(write=True) as s:
        s.add(_analysis_run())
    # sec-2 belongs to art-1 (the run's artifact): accepted.
    with database.session(write=True) as s:
        s.add(_section_result("sr-sec2", artifact_section_id="sec-2"))
    # A second artifact enters the same assessment; its section is
    # cross-artifact for the run.
    with database.session(write=True) as s:
        s.add(
            Artifact(
                id="art-2",
                assessment_id="as-1",
                filename="other.txt",
                sha256_hash="d" * 64,
                size_bytes=5,
                format="txt",
                mime_type="text/plain",
                parse_status="parsed",
                section_count=1,
            )
        )
    with database.session(write=True) as s:
        s.add(
            ArtifactSection(
                id="sec-o", artifact_id="art-2", sequence_index=0, content="other", locator="p1"
            )
        )
    with (
        pytest.raises(IntegrityError, match="section_result_same_artifact"),
        database.session(write=True) as s,
    ):
        s.add(_section_result("sr-cross", artifact_section_id="sec-o"))
    with (
        pytest.raises(IntegrityError, match="section_target_same_artifact"),
        database.session(write=True) as s,
    ):
        s.add(_section_target("st-cross", artifact_section_id="sec-o"))


def test_analysis_run_identity_is_immutable_through_the_orm(database: Database) -> None:
    """D-013 through the ORM: lifecycle columns move, identity columns do
    not (trigger `trg_analysis_run_identity_fixed`)."""
    _add_analysis_parents(database)
    with database.session(write=True) as s:
        s.add(_analysis_run())
    with database.session(write=True) as s:
        row = s.get(AnalysisRun, "run-1")
        assert row is not None
        row.status = "running"
        row.started_at = datetime.now(UTC)
    with database.session() as s:
        row = s.get(AnalysisRun, "run-1")
        assert row is not None
        assert row.status == "running" and row.started_at is not None
    with (
        pytest.raises(IntegrityError, match="analysis_run_identity_fixed"),
        database.session(write=True) as s,
    ):
        row = s.get(AnalysisRun, "run-1")
        assert row is not None
        row.retrieval_top_n = 5
    with (
        pytest.raises(IntegrityError, match="analysis_run_supersession_fixed"),
        database.session(write=True) as s,
    ):
        row = s.get(AnalysisRun, "run-1")
        assert row is not None
        row.superseded_by_analysis_run_id = "run-1"  # self-reference
    # Setting the pointer to another run is the one legal change.
    with database.session(write=True) as s:
        s.add(_analysis_run("run-2"))
    with database.session(write=True) as s:
        row = s.get(AnalysisRun, "run-1")
        assert row is not None
        row.superseded_by_analysis_run_id = "run-2"
    with database.session() as s:
        row = s.get(AnalysisRun, "run-1")
        assert row is not None
        assert row.superseded_by_analysis_run_id == "run-2"


# --- Sprint 8: mapping candidates (migration 0009, DATABASE.md §13) ---------------


def test_mapping_vocabularies_are_the_closed_sets() -> None:
    """The migration, the (upcoming) validator and the UI mirror all
    import these tuples -- never a second copy (spec §3.7)."""
    assert RELATIONSHIP_TYPES == ("SUPPORTS", "PARTIALLY_SUPPORTS", "REFERENCES", "CONFLICTS_WITH")
    assert MAPPING_SOURCES == ("ai", "analyst_manual")
    assert RETRIEVAL_METHODS == ("hybrid", "embedding_only", "lexical_only", "lexical_fallback")
    assert DECISION_STATUSES == ("approved", "rejected", "needs_review")
    assert LOCAL_ANALYST_ID == "local-analyst"
    assert REASONING_SUMMARY_MAX == 2000
    assert DECISION_NOTES_MAX == 2000


def test_mapping_column_shape_matches_spec(database: Database) -> None:
    insp = inspect(database.engine)
    assert {c["name"]: c["nullable"] for c in insp.get_columns("mapping_candidate")} == {
        "id": False,
        "artifact_id": False,
        "analysis_run_id": True,
        "source": False,
        "control_id": False,
        "enhancement_id": True,
        "relationship_type": False,
        "confidence": True,
        "reasoning_summary": True,
        "retrieval_method": True,
        "created_at": False,
    }
    assert {c["name"]: c["nullable"] for c in insp.get_columns("mapping_candidate_section")} == {
        "mapping_candidate_id": False,
        "artifact_section_id": False,
    }
    assert {c["name"]: c["nullable"] for c in insp.get_columns("analyst_decision")} == {
        "id": False,
        "mapping_candidate_id": False,
        "revision": False,
        "status": False,
        "decided_by": False,
        "notes": True,
        "decided_at": False,
    }


def test_mapping_check_constraints_are_present(database: Database) -> None:
    """Every spec §3.5 CHECK lands with its convention-applied name
    (`ck_<table>_<spec-name>`)."""
    insp = inspect(database.engine)
    assert {
        "ck_mapping_candidate_mapping_candidate_source_known",
        "ck_mapping_candidate_relationship_type_known",
        "ck_mapping_candidate_mapping_candidate_source_pairing",
        "ck_mapping_candidate_reasoning_summary_bounded",
        "ck_mapping_candidate_retrieval_method_known",
    } <= {c["name"] for c in insp.get_check_constraints("mapping_candidate")}
    assert {
        "ck_analyst_decision_analyst_decision_status_known",
        "ck_analyst_decision_analyst_decision_revision_positive",
        "ck_analyst_decision_analyst_decision_notes_bounded",
    } <= {c["name"] for c in insp.get_check_constraints("analyst_decision")}


def test_mapping_unique_rules_and_indexes_exist(database: Database) -> None:
    insp = inspect(database.engine)
    # The D-024 concurrency backstop is a named table UNIQUE constraint
    # (SQLite backs it with an auto-index, reported via
    # get_unique_constraints).
    decision_constraints = {
        c["name"]: c["column_names"] for c in insp.get_unique_constraints("analyst_decision")
    }
    assert decision_constraints["uq_analyst_decision_revision"] == [
        "mapping_candidate_id",
        "revision",
    ]
    # The D-024 #6 citation uniqueness IS the join table's composite PK.
    section_pk = insp.get_pk_constraint("mapping_candidate_section")
    assert section_pk["constrained_columns"] == ["mapping_candidate_id", "artifact_section_id"]
    # The two core review queries plus run-anchored provenance reads.
    candidate_indexes = {
        i["name"]: bool(i["unique"]) for i in insp.get_indexes("mapping_candidate")
    }
    assert candidate_indexes["ix_mapping_candidate_artifact"] is False
    assert candidate_indexes["ix_mapping_candidate_control"] is False
    assert candidate_indexes["ix_mapping_candidate_enhancement"] is False
    assert candidate_indexes["ix_mapping_candidate_run"] is False
    assert "ix_mapping_candidate_section_section" in {
        i["name"] for i in insp.get_indexes("mapping_candidate_section")
    }


def test_mapping_triggers_exist(database: Database) -> None:
    """Triggers are DDL the ORM does not mirror (spec §3.7) -- pinned by
    name; their firing behavior is proven in `test_migration_0009.py`.
    The append-only rule is two single-event trigger objects (SQLite has
    no `UPDATE OR DELETE` grammar) sharing one message."""
    with database.engine.connect() as connection:
        names = {
            row[0]
            for row in connection.execute(
                text("SELECT name FROM sqlite_master WHERE type='trigger'")
            ).fetchall()
        }
    assert {
        "trg_mapping_candidate_framework_match",
        "trg_mapping_candidate_enhancement_ownership",
        "trg_mapping_candidate_run_ownership",
        "trg_candidate_section_same_artifact",
        "trg_mapping_candidate_immutable",
        "trg_analyst_decision_append_only",
        "trg_analyst_decision_append_only_delete",
    } <= names


def _mapping_candidate(candidate_id: str = "mc-1", **overrides: object) -> MappingCandidate:
    row = MappingCandidate(
        id=candidate_id,
        artifact_id="art-1",
        analysis_run_id="run-1",
        source="ai",
        control_id="c1",
        enhancement_id=None,
        relationship_type="SUPPORTS",
        confidence=0.9,
        reasoning_summary="synthetic mapping rationale",
        retrieval_method="hybrid",
    )
    for key, value in overrides.items():
        setattr(row, key, value)
    return row


def _manual_candidate(candidate_id: str = "mc-manual", **overrides: object) -> MappingCandidate:
    return _mapping_candidate(
        candidate_id,
        analysis_run_id=None,
        source="analyst_manual",
        confidence=None,
        retrieval_method=None,
        **overrides,
    )


def _decision(decision_id: str = "ad-1", **overrides: object) -> AnalystDecision:
    row = AnalystDecision(
        id=decision_id,
        mapping_candidate_id="mc-1",
        revision=1,
        status="needs_review",
        decided_by=LOCAL_ANALYST_ID,
    )
    for key, value in overrides.items():
        setattr(row, key, value)
    return row


def test_mapping_candidate_check_domains(database: Database) -> None:
    _add_analysis_parents(database)
    with database.session(write=True) as s:
        s.add(_analysis_run())
    with database.session(write=True) as s:
        s.add(_mapping_candidate())
    # source domain (the pairing CHECK refuses it too; the domain is
    # still pinned).
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_mapping_candidate("mc-bad-src", source="crowd"))
    # relationship domain.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_mapping_candidate("mc-bad-rel", relationship_type="IMPLIES"))
    # pairing: an `ai` row without each provenance column in turn.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_mapping_candidate("mc-no-run", analysis_run_id=None))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_mapping_candidate("mc-no-conf", confidence=None))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_mapping_candidate("mc-no-method", retrieval_method=None))
    # pairing: an `analyst_manual` row carrying each column in turn.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_mapping_candidate("mc-am-run", source="analyst_manual", analysis_run_id="run-1"))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_mapping_candidate("mc-am-conf", source="analyst_manual", confidence=0.5))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(
            _mapping_candidate("mc-am-method", source="analyst_manual", retrieval_method="hybrid")
        )
    # confidence bounds on `ai` rows (the DB backstop; the deterministic
    # validator owns the range at the application layer).
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_mapping_candidate("mc-conf-hi", confidence=1.5))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_mapping_candidate("mc-conf-lo", confidence=-0.1))
    # structural bounds + vocabulary.
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_mapping_candidate("mc-long", reasoning_summary="x" * (REASONING_SUMMARY_MAX + 1)))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_mapping_candidate("mc-bad-method", retrieval_method="telepathy"))
    # the confidence boundaries are legal on `ai` rows.
    with database.session(write=True) as s:
        s.add(_mapping_candidate("mc-zero", confidence=0.0))
    with database.session(write=True) as s:
        s.add(_mapping_candidate("mc-one", confidence=1.0))

    # decision domains.
    with database.session(write=True) as s:
        s.add(_decision())
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_decision("ad-bad-status", status="deferred"))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_decision("ad-zero", revision=0))
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_decision("ad-long", notes="x" * (DECISION_NOTES_MAX + 1)))
    # one decision per (candidate, revision)...
    with pytest.raises(IntegrityError), database.session(write=True) as s:
        s.add(_decision("ad-dup"))
    # ...the next revision is legal and `decided_by` carries the fixed
    # UNVERIFIED placeholder.
    with database.session(write=True) as s:
        s.add(_decision("ad-2", revision=2, status="rejected"))
    with database.session() as s:
        row = s.get(AnalystDecision, "ad-2")
        assert row is not None
        assert row.decided_by == LOCAL_ANALYST_ID


def test_mapping_candidates_round_trip(database: Database) -> None:
    """An `ai` candidate with full provenance, an `analyst_manual`
    candidate with none, an enhancement target, and citations all
    round-trip."""
    _add_analysis_parents(database)
    with database.session(write=True) as s:
        s.add(_analysis_run())
    with database.session(write=True) as s:
        s.add(_mapping_candidate())
    with database.session(write=True) as s:
        s.add(_manual_candidate())
    with database.session(write=True) as s:
        s.add(
            _mapping_candidate(
                "mc-enh", control_id="c1", enhancement_id="e1", relationship_type="REFERENCES"
            )
        )
    with database.session(write=True) as s:
        s.add(MappingCandidateSection(mapping_candidate_id="mc-1", artifact_section_id="sec-1"))
        s.add(MappingCandidateSection(mapping_candidate_id="mc-1", artifact_section_id="sec-2"))
        s.add(
            MappingCandidateSection(mapping_candidate_id="mc-manual", artifact_section_id="sec-1")
        )
    with database.session() as s:
        row = s.get(MappingCandidate, "mc-1")
        assert row is not None
        assert (row.source, row.relationship_type, row.confidence) == ("ai", "SUPPORTS", 0.9)
        assert row.retrieval_method == "hybrid"
        manual = s.get(MappingCandidate, "mc-manual")
        assert manual is not None
        assert manual.analysis_run_id is None
        assert manual.confidence is None and manual.retrieval_method is None
        citations = {
            pair
            for pair in s.execute(
                select(
                    MappingCandidateSection.mapping_candidate_id,
                    MappingCandidateSection.artifact_section_id,
                )
            ).all()
        }
        assert citations == {
            ("mc-1", "sec-1"),
            ("mc-1", "sec-2"),
            ("mc-manual", "sec-1"),
        }


def test_mapping_triggers_bind_orm_writes(database: Database) -> None:
    """The D-024 triggers fire for ORM writers too (every writer is
    bound, not just raw SQL)."""
    _add_analysis_parents(database)
    with database.session(write=True) as s:
        s.add(_analysis_run())
    # The second-framework fixture (its own release and control) makes
    # the cross-framework row fully FK-legal.
    with database.session(write=True) as s:
        s.add(Framework(id="fw-b", name="Framework B", version="1"))
    with database.session(write=True) as s:
        s.add(
            CatalogRelease(
                id="rel-b",
                framework_id="fw-b",
                version="1",
                title="Release B",
                source_format="test",
                source_file_name="catalog.json",
                source_sha256="1" * 64,
                license_notice="notice",
                attribution="attribution",
            )
        )
    with database.session(write=True) as s:
        s.add(
            Control(
                id="c2",
                framework_id="fw-b",
                catalog_release_id="rel-b",
                source_id="c2",
                identifier="XX-1",
                title="t",
                position=0,
            )
        )
    # A same-framework second control for the ownership refusal.
    with database.session(write=True) as s:
        s.add(_control("c3", "C-3"))
    # A second artifact, its section, and its run for the run-ownership
    # and citation refusals.
    with database.session(write=True) as s:
        s.add(
            Artifact(
                id="art-2",
                assessment_id="as-1",
                filename="other.txt",
                sha256_hash="d" * 64,
                size_bytes=5,
                format="txt",
                mime_type="text/plain",
                parse_status="parsed",
                section_count=1,
            )
        )
    with database.session(write=True) as s:
        s.add(
            ArtifactSection(
                id="sec-o", artifact_id="art-2", sequence_index=0, content="other", locator="p1"
            )
        )
    with database.session(write=True) as s:
        s.add(_analysis_run("run-2", artifact_id="art-2"))

    # The `ai` candidate itself is accepted.
    with database.session(write=True) as s:
        s.add(_mapping_candidate())
    # Cross-framework target: refused (D-024 #3).
    with (
        pytest.raises(IntegrityError, match="mapping_candidate_framework_match"),
        database.session(write=True) as s,
    ):
        s.add(_mapping_candidate("mc-cross-fw", control_id="c2"))
    # Wrong enhancement parent (same framework, so only ownership
    # refuses): refused (D-024 #4).
    with (
        pytest.raises(IntegrityError, match="mapping_candidate_enhancement_ownership"),
        database.session(write=True) as s,
    ):
        s.add(_mapping_candidate("mc-bad-enh", control_id="c3", enhancement_id="e1"))
    # Cross-artifact run on an `ai` row: refused (D-024 #2).
    with (
        pytest.raises(IntegrityError, match="mapping_candidate_run_ownership"),
        database.session(write=True) as s,
    ):
        s.add(_mapping_candidate("mc-cross-run", analysis_run_id="run-2"))
    # Citations: same artifact accepted, cross-artifact refused (D-024 #1).
    with database.session(write=True) as s:
        s.add(MappingCandidateSection(mapping_candidate_id="mc-1", artifact_section_id="sec-1"))
    with (
        pytest.raises(IntegrityError, match="candidate_section_same_artifact"),
        database.session(write=True) as s,
    ):
        s.add(MappingCandidateSection(mapping_candidate_id="mc-1", artifact_section_id="sec-o"))
    # The candidate is immutable through the ORM (COMPLIANCE_MODEL §4).
    with (
        pytest.raises(IntegrityError, match="mapping_candidate_immutable"),
        database.session(write=True) as s,
    ):
        row = s.get(MappingCandidate, "mc-1")
        assert row is not None
        row.relationship_type = "CONFLICTS_WITH"
    # Decisions are insert-only through the ORM: UPDATE and DELETE both
    # refused (D-005/D-024).
    with database.session(write=True) as s:
        s.add(_decision())
    with (
        pytest.raises(IntegrityError, match="analyst_decision_append_only"),
        database.session(write=True) as s,
    ):
        decision_row = s.get(AnalystDecision, "ad-1")
        assert decision_row is not None
        decision_row.status = "rejected"
    with (
        pytest.raises(IntegrityError, match="analyst_decision_append_only"),
        database.session(write=True) as s,
    ):
        decision_row = s.get(AnalystDecision, "ad-1")
        assert decision_row is not None
        s.delete(decision_row)
