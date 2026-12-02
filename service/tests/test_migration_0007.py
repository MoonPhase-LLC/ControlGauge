"""S7-02: migration `0007_artifact_classification` applies, refuses bad
pre-existing data, and rolls back cleanly.

Seeds a 0006-state database with the full parent chain (framework,
assessment, artifact, artifact_section, model_file, model_source,
external_endpoint), then asserts: the upgrade preserves every row verbatim
(through the `artifact` rebuild that parks/restores `artifact_section`),
the identity trigger survives, the folded §11 tightening (N2: endpoint
base_url UNIQUE; N4: catalog_model_id shape CHECK) is enforced, the new
CHECK domains refuse bad values, the fail-closed pre-checks leave the
revision at 0006, and the downgrade restores the 0006 laxity without ever
deleting classification values.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from controlgauge_service import storage
from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.engine import IMMEDIATE_OPTION
from controlgauge_service.db.migrate import (
    _config,
    current_revision,
)

_SHA_A = "a" * 64
_SHA_B = "b" * 64
_TIME = "2026-11-01T10:00:00"


def _upgrade_to(database: Database, target: str) -> None:
    config = _config()
    with database.engine.connect() as raw:
        connection = raw.execution_options(**{IMMEDIATE_OPTION: True})
        with connection.begin():
            config.attributes["connection"] = connection
            command.upgrade(config, target)


def _downgrade_to(database: Database, target: str) -> None:
    config = _config()
    with database.engine.connect() as raw:
        connection = raw.execution_options(**{IMMEDIATE_OPTION: True})
        with connection.begin():
            config.attributes["connection"] = connection
            command.downgrade(config, target)


def _assert_no_pending_schema_changes(database: Database) -> None:
    """`alembic check`: the ORM metadata and the migrated schema agree."""
    config = _config()
    with database.engine.connect() as raw:
        connection = raw.execution_options(**{IMMEDIATE_OPTION: True})
        config.attributes["connection"] = connection
        command.check(config)


_SEED_STATEMENTS: tuple[tuple[str, dict[str, object]], ...] = (
    ("INSERT INTO framework (id, name, version) VALUES ('fw-1', 'Framework', '1')", {}),
    (
        "INSERT INTO assessment (id, framework_id, name, created_at) "
        "VALUES ('as-1', 'fw-1', 'Assessment', :time)",
        {"time": _TIME},
    ),
    (
        "INSERT INTO artifact (id, assessment_id, filename, sha256_hash, size_bytes, format, "
        "mime_type, parse_status, section_count, uploaded_at) VALUES "
        "('art-1', 'as-1', 'evidence.txt', :sha, 120, 'txt', 'text/plain', 'parsed', 2, :time)",
        {"sha": _SHA_A, "time": _TIME},
    ),
    (
        "INSERT INTO artifact_section (id, artifact_id, sequence_index, content, locator) VALUES "
        "('sec-1', 'art-1', 0, 'alpha content', 'page 1'), "
        "('sec-2', 'art-1', 1, 'beta content', 'page 2')",
        {},
    ),
    (
        "INSERT INTO model_file (id, role, display_name, path, sha256_hash, size_bytes, "
        "imported_at, origin, verification) VALUES "
        "('mf-1', 'generation', 'model.gguf', '/models/store/model.gguf', :sha, 4096, "
        ":time, 'local_import', 'none')",
        {"sha": _SHA_B, "time": _TIME},
    ),
    (
        "INSERT INTO model_source (id, model_file_id, origin, files_json, created_at, updated_at) "
        "VALUES ('ms-1', 'mf-1', 'local_import', '[]', :time, :time)",
        {"time": _TIME},
    ),
    (
        "INSERT INTO external_endpoint (id, display_name, backend, base_url, capabilities, "
        "registered_at) VALUES "
        "('ep-1', 'Local', 'llama_cpp', 'http://127.0.0.1:8080', 'both', :time)",
        {"time": _TIME},
    ),
)


@pytest.fixture()
def seeded_0006(tmp_path: Path) -> Database:
    """A database at exactly `0006_model_registry` with the full parent chain."""
    database = Database.open(storage.database_path(tmp_path))
    _upgrade_to(database, "0006_model_registry")
    with database.engine.begin() as connection:
        for statement, params in _SEED_STATEMENTS:
            connection.execute(text(statement), params)
    return database


def test_migration_0007_upgrades_and_preserves_rows(seeded_0006: Database, tmp_path: Path) -> None:
    try:
        assert current_revision(seeded_0006) == "0006_model_registry"
        _upgrade_to(seeded_0006, "0007_artifact_classification")
        assert current_revision(seeded_0006) == "0007_artifact_classification"

        with seeded_0006.engine.connect() as connection:
            # The artifact row rode the rebuild verbatim.
            artifact = [
                tuple(row)
                for row in connection.execute(
                    text(
                        "SELECT id, assessment_id, filename, sha256_hash, size_bytes, format, "
                        "mime_type, classification, classification_source, parse_status, "
                        "section_count, uploaded_at FROM artifact"
                    )
                ).fetchall()
            ]
            assert artifact == [
                (
                    "art-1",
                    "as-1",
                    "evidence.txt",
                    _SHA_A,
                    120,
                    "txt",
                    "text/plain",
                    None,
                    None,
                    "parsed",
                    2,
                    _TIME,
                )
            ]
            # The parked `artifact_section` rows were restored verbatim and
            # the FK resolves to the rebuilt table.
            sections = [
                tuple(row)
                for row in connection.execute(
                    text(
                        "SELECT id, artifact_id, sequence_index, content, locator "
                        "FROM artifact_section ORDER BY sequence_index"
                    )
                ).fetchall()
            ]
            assert sections == [
                ("sec-1", "art-1", 0, "alpha content", "page 1"),
                ("sec-2", "art-1", 1, "beta content", "page 2"),
            ]
            assert connection.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            assert connection.execute(text("PRAGMA integrity_check")).scalar() == "ok"

            # The identity trigger was recreated: identity is fixed, other
            # columns stay editable.
            with pytest.raises(IntegrityError, match="artifact_identity_fixed"):
                connection.execute(text("UPDATE artifact SET filename = 'renamed.txt'"))
            connection.rollback()
            connection.execute(text("UPDATE artifact SET parse_status = 'partial'"))
            connection.rollback()

        # `alembic check` needs the database at script head, which is now
        # `0010_analysis_run_identity_claim`; the schema-agreement assertion for the head
        # revision lives in `test_migration_0010.py`.
    finally:
        seeded_0006.dispose()

    # Re-opened at head through the normal startup path: still clean.
    database = initialize_database(tmp_path)
    try:
        assert current_revision(database) == "0010_analysis_run_identity_claim"
        _assert_no_pending_schema_changes(database)
    finally:
        database.dispose()


def test_migration_0007_check_domains_refuse_bad_values(tmp_path: Path) -> None:
    database = initialize_database(tmp_path)
    try:
        with database.engine.begin() as connection:
            for statement, params in _SEED_STATEMENTS:
                connection.execute(text(statement), params)

        with database.engine.connect() as connection:
            # -- the two new `artifact` CHECKs --------------------------------
            # classification outside the taxonomy.
            with pytest.raises(IntegrityError):
                connection.execute(
                    text(
                        "UPDATE artifact SET classification = 'gadget', "
                        "classification_source = 'analyst'"
                    )
                )
            connection.rollback()
            # classification without classification_source (pairing).
            with pytest.raises(IntegrityError):
                connection.execute(text("UPDATE artifact SET classification = 'policy'"))
            connection.rollback()
            # classification_source without classification (pairing).
            with pytest.raises(IntegrityError):
                connection.execute(text("UPDATE artifact SET classification_source = 'ai'"))
            connection.rollback()

            # -- `artifact_classification` CHECK domains ----------------------
            def _ai_row(row_id: str, **fields: object) -> str:
                values = {
                    "id": row_id,
                    "artifact_id": "art-1",
                    "source": "ai",
                    "outcome": "succeeded",
                    "label": "policy",
                    "model_provider": "local_model",
                    "model_id": "mf-1",
                    "model_display_name": "Model",
                    "model_version": "v1",
                    "model_digest": _SHA_B,
                    "prompt_template_version": "1",
                    "input_chars": 120,
                    "validation_outcome": "passed",
                    "attempt": 1,
                    "created_at": _TIME,
                    **fields,
                }
                columns = ", ".join(values)
                named = ", ".join(f":{name}" for name in values)
                connection.execute(
                    text(
                        f"INSERT INTO artifact_classification ({columns}) VALUES ({named})"  # noqa: S608 - column/value names are local literals
                    ),
                    values,
                )
                return row_id

            # source / outcome domains.
            with pytest.raises(IntegrityError):
                _ai_row("ac-src", source="crowd")
            connection.rollback()
            with pytest.raises(IntegrityError):
                _ai_row("ac-out", outcome="maybe")
            connection.rollback()
            # label pairing: succeeded needs a taxonomy label.
            with pytest.raises(IntegrityError):
                _ai_row("ac-lab", label="gadget")
            connection.rollback()
            # label pairing: failed has no label at all.
            with pytest.raises(IntegrityError):
                _ai_row(
                    "ac-fail-lab",
                    outcome="failed",
                    label="policy",
                    validation_outcome="rejected",
                    failure_category="request_timeout",
                )
            connection.rollback()
            # failure pairing: failed names a category.
            with pytest.raises(IntegrityError):
                _ai_row("ac-fail-cat", outcome="failed", label=None, validation_outcome=None)
            connection.rollback()
            # failure pairing: succeeded carries no category.
            with pytest.raises(IntegrityError):
                _ai_row("ac-ok-cat", failure_category="request_timeout")
            connection.rollback()
            # failure category vocabulary.
            with pytest.raises(IntegrityError):
                _ai_row(
                    "ac-cat-vocab",
                    outcome="failed",
                    label=None,
                    failure_category="vibes",
                )
            connection.rollback()
            # model fields: an ai attempt names its model.
            with pytest.raises(IntegrityError):
                _ai_row("ac-no-model", model_provider=None)
            connection.rollback()
            # model fields: an analyst attempt carries none.
            with pytest.raises(IntegrityError):
                _ai_row(
                    "ac-analyst-model",
                    source="analyst",
                    model_provider="local_model",
                )
            connection.rollback()
            # validation outcome domain.
            with pytest.raises(IntegrityError):
                _ai_row("ac-val", validation_outcome="excellent")
            connection.rollback()
            # attempt numbering starts at 1.
            with pytest.raises(IntegrityError):
                _ai_row("ac-zero", attempt=0)
            connection.rollback()
            # input size is structural, never negative.
            with pytest.raises(IntegrityError):
                _ai_row("ac-neg", input_chars=-1)
            connection.rollback()
            # evidence JSON is bounded.
            with pytest.raises(IntegrityError):
                _ai_row("ac-big", evidence_json="x" * 64_001)
            connection.rollback()
            # (artifact_id, attempt) is unique.
            _ai_row("ac-first")
            with pytest.raises(IntegrityError):
                _ai_row("ac-second", attempt=1)
            connection.rollback()

            # -- folded §11 N2: the endpoint duplicate rule's backstop --------
            # The identical registration (same backend/base_url/capabilities)
            # is refused by the UNIQUE index...
            with pytest.raises(IntegrityError):
                connection.execute(
                    text(
                        "INSERT INTO external_endpoint (id, display_name, backend, base_url, "
                        "capabilities, registered_at) VALUES "
                        "('ep-2', 'Twin', 'llama_cpp', 'http://127.0.0.1:8080', 'both', :time)"
                    ),
                    {"time": _TIME},
                )
            connection.rollback()
            # ...while a different capability set stays a legal, separate
            # registration (the shipped S6 duplicate rule, which the index
            # mirrors exactly).
            connection.execute(
                text(
                    "INSERT INTO external_endpoint (id, display_name, backend, base_url, "
                    "capabilities, registered_at) VALUES "
                    "('ep-3', 'Local embeddings', 'llama_cpp', 'http://127.0.0.1:8080', "
                    "'embedding', :time)"
                ),
                {"time": _TIME},
            )
            connection.rollback()

            # -- folded §11 N4: the catalog_model_id shape --------------------
            for bad in ("BAD ID", "UPPER-case", "-leading-dash", "x" * 101):
                with pytest.raises(IntegrityError):
                    connection.execute(
                        text("UPDATE model_source SET catalog_model_id = :value"),
                        {"value": bad},
                    )
                connection.rollback()
    finally:
        database.dispose()


def test_migration_0007_accepts_the_documented_shapes(tmp_path: Path) -> None:
    """The valid rows behind every constraint: an ai success, an ai failure,
    an analyst correction, and a trailing-dash catalog id (legal shape)."""
    database = initialize_database(tmp_path)
    try:
        with database.engine.begin() as connection:
            for statement, params in _SEED_STATEMENTS:
                connection.execute(text(statement), params)
            rows = [
                {
                    "id": "ac-1",
                    "artifact_id": "art-1",
                    "source": "ai",
                    "outcome": "succeeded",
                    "label": "technical_export",
                    "rationale": "states it",
                    "evidence_json": '[{"quote": "q", "section_id": "sec-1"}]',
                    "model_provider": "external_endpoint",
                    "model_id": "ep-1",
                    "model_display_name": "Local",
                    "model_version": None,
                    "model_digest": None,
                    "prompt_template_version": "1",
                    "input_chars": 0,
                    "validation_outcome": "passed",
                    "failure_category": None,
                    "attempt": 1,
                    "created_at": _TIME,
                },
                {
                    "id": "ac-2",
                    "artifact_id": "art-1",
                    "source": "ai",
                    "outcome": "failed",
                    "label": None,
                    "rationale": None,
                    "evidence_json": None,
                    "model_provider": "local_model",
                    "model_id": "mf-1",
                    "model_display_name": "Model",
                    "model_version": "v1",
                    "model_digest": _SHA_B,
                    "prompt_template_version": "1",
                    "input_chars": 24_000,
                    "validation_outcome": "rejected",
                    "failure_category": "invalid_output",
                    "attempt": 2,
                    "created_at": _TIME,
                },
                {
                    "id": "ac-3",
                    "artifact_id": "art-1",
                    "source": "analyst",
                    "outcome": "succeeded",
                    "label": "log",
                    "rationale": "human correction",
                    "evidence_json": None,
                    "model_provider": None,
                    "model_id": None,
                    "model_display_name": None,
                    "model_version": None,
                    "model_digest": None,
                    "prompt_template_version": None,
                    "input_chars": 0,
                    "validation_outcome": None,
                    "failure_category": None,
                    "attempt": 3,
                    "created_at": _TIME,
                },
            ]
            for values in rows:
                columns = ", ".join(values)
                named = ", ".join(f":{name}" for name in values)
                connection.execute(
                    text(
                        f"INSERT INTO artifact_classification ({columns}) VALUES ({named})"  # noqa: S608 - column/value names are local literals
                    ),
                    values,
                )
            connection.execute(text("UPDATE model_source SET catalog_model_id = 'trailing-dash-'"))
        with database.engine.connect() as connection:
            labels = [
                tuple(row)
                for row in connection.execute(
                    text(
                        "SELECT source, outcome, label FROM artifact_classification "
                        "ORDER BY attempt"
                    )
                ).fetchall()
            ]
        assert labels == [
            ("ai", "succeeded", "technical_export"),
            ("ai", "failed", None),
            ("analyst", "succeeded", "log"),
        ]
    finally:
        database.dispose()


def test_migration_0007_downgrades_cleanly(seeded_0006: Database) -> None:
    try:
        _upgrade_to(seeded_0006, "0007_artifact_classification")
        # A classification exists before the downgrade; its values must ride
        # through the artifact rebuild verbatim.
        with seeded_0006.engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE artifact SET classification = 'policy', "
                    "classification_source = 'analyst'"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO artifact_classification (id, artifact_id, source, outcome, "
                    "label, input_chars, attempt, created_at) VALUES "
                    "('ac-1', 'art-1', 'analyst', 'succeeded', 'policy', 10, 1, :time)"
                ),
                {"time": _TIME},
            )
        _downgrade_to(seeded_0006, "0006_model_registry")
        assert current_revision(seeded_0006) == "0006_model_registry"

        with seeded_0006.engine.connect() as connection:
            names = {
                row[0]
                for row in connection.execute(
                    text("SELECT name FROM sqlite_master WHERE type='table'")
                ).fetchall()
            }
            assert "artifact_classification" not in names
            indexes = {
                row[1]
                for row in connection.execute(
                    text("PRAGMA index_list(external_endpoint)")
                ).fetchall()
            }
            assert "uq_external_endpoint_backend_base_url_capabilities" not in indexes
            # Classification values are never deleted -- the columns predate
            # the migration; only the CHECKs disappear.
            artifact = [
                tuple(row)
                for row in connection.execute(
                    text("SELECT classification, classification_source FROM artifact")
                ).fetchall()
            ]
            assert artifact == [("policy", "analyst")]
            # The 0006 laxity is restored: values a 0007 CHECK would refuse
            # are accepted again.
            connection.execute(
                text(
                    "UPDATE artifact SET classification = 'gadget', " "classification_source = 'ai'"
                )
            )
            connection.execute(text("UPDATE model_source SET catalog_model_id = 'BAD ID'"))
            connection.rollback()
            # The identity trigger still guards the rebuilt table.
            with pytest.raises(IntegrityError, match="artifact_identity_fixed"):
                connection.execute(text("UPDATE artifact SET filename = 'renamed.txt'"))
            connection.rollback()
    finally:
        seeded_0006.dispose()


@pytest.mark.parametrize(
    ("breaker", "message"),
    [
        pytest.param(
            "UPDATE artifact SET classification = 'gadget', classification_source = 'analyst'",
            "artifact row",
            id="classification-outside-taxonomy",
        ),
        pytest.param(
            "UPDATE artifact SET classification = 'policy'",
            "artifact row",
            id="classification-without-source",
        ),
        pytest.param(
            "INSERT INTO external_endpoint (id, display_name, backend, base_url, capabilities, "
            "registered_at) VALUES "
            "('ep-2', 'Twin', 'llama_cpp', 'http://127.0.0.1:8080', 'both', :time)",
            "duplicate external_endpoint registration",
            id="duplicate-endpoint-registration",
        ),
        pytest.param(
            "UPDATE model_source SET catalog_model_id = 'BAD ID'",
            "non-conforming catalog_model_id",
            id="catalog-model-id-shape",
        ),
    ],
)
def test_migration_0007_refuses_to_rewrite_violating_data(
    seeded_0006: Database, breaker: str, message: str
) -> None:
    """The fail-closed pre-checks: a violating 0006 state stops the upgrade
    with a fixed error (counts, never values) and the revision stays put."""
    try:
        with seeded_0006.engine.begin() as connection:
            connection.execute(text(breaker), {"time": _TIME})
        with pytest.raises(RuntimeError, match=message):
            _upgrade_to(seeded_0006, "0007_artifact_classification")
        assert current_revision(seeded_0006) == "0006_model_registry"
        # The refusal rolled everything back: the seeded rows are untouched.
        with seeded_0006.engine.connect() as connection:
            artifacts = connection.execute(text("SELECT COUNT(*) FROM artifact")).scalar_one()
            sections = connection.execute(
                text("SELECT COUNT(*) FROM artifact_section")
            ).scalar_one()
        assert (artifacts, sections) == (1, 2)
    finally:
        seeded_0006.dispose()
