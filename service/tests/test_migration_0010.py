"""S8-05: migration `0010_analysis_run_identity_claim` amends the run
identity trigger to permit the ONE-TIME NULL -> value identity claim
(spec §7.1) while refusing every amendment of a non-NULL identity value
(D-013), and rolls back to the 0008 trigger verbatim.

The 0008 trigger refused ANY change to the identity columns -- including
the claim's own first write of the model/embedding identity columns (the
run row is created with them NULL; they resolve at claim time, §4.8),
which live probing during S8-05 confirmed was refused as an identity
edit. The amended trigger's per-column WHEN clause
(`OLD.col IS NOT NULL AND NEW.col IS NOT OLD.col`) passes the one-time
claim and same-value no-ops, refuses value -> different-value and value
-> NULL, and degenerates to the original any-change refusal for the NOT
NULL columns (`id`, `created_at`).
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.engine import IMMEDIATE_OPTION
from controlgauge_service.db.migrate import _config, current_revision, head_revision
from controlgauge_service.db.models import CHUNKER_VERSION

_SHA_A = "a" * 64
_SHA_B = "b" * 64
_SHA_C = "c" * 64
_TIME = "2026-12-02T10:00:00"
_LATER = "2026-12-02T11:00:00"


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


def _seed_at_head(tmp_path: Path) -> Database:
    database = initialize_database(tmp_path)
    with database.engine.begin() as connection:
        connection.execute(
            text("INSERT INTO framework (id, name, version) VALUES ('fw-1', 'Framework', '1')")
        )
        connection.execute(
            text(
                "INSERT INTO catalog_release (id, framework_id, version, title, source_format, "
                "source_file_name, source_sha256, license_notice, attribution, is_current, "
                "imported_at) VALUES ('rel-1', 'fw-1', '1', 'Release', 'test', 'catalog.json', "
                ":sha, 'notice', 'attribution', 1, :time)"
            ),
            {"sha": _SHA_A, "time": _TIME},
        )
        connection.execute(
            text(
                "INSERT INTO assessment (id, framework_id, name, catalog_release_id, created_at) "
                "VALUES ('as-1', 'fw-1', 'Assessment', 'rel-1', :time)"
            ),
            {"time": _TIME},
        )
        connection.execute(
            text(
                "INSERT INTO artifact (id, assessment_id, filename, sha256_hash, size_bytes, "
                "format, mime_type, parse_status, section_count, uploaded_at) VALUES "
                "('art-1', 'as-1', 'evidence.txt', :sha, 10, 'txt', 'text/plain', 'parsed', 1, "
                ":time)"
            ),
            {"sha": _SHA_C, "time": _TIME},
        )
        connection.execute(
            text(
                "INSERT INTO artifact_section (id, artifact_id, sequence_index, content, locator) "
                "VALUES ('sec-1', 'art-1', 0, 'alpha content', 'page 1')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO analysis_run (id, artifact_id, status, framework_id, "
                "catalog_release_id, framework_version, chunker_version, retrieval_top_n, "
                "retrieval_config_version, prompt_template_version, created_at) VALUES "
                "('run-1', 'art-1', 'queued', 'fw-1', 'rel-1', '1', :chunker, 8, 'v1', '1', :time)"
            ),
            {"chunker": CHUNKER_VERSION, "time": _TIME},
        )
    return database


def _claim(connection: Connection, run_id: str = "run-1") -> None:
    """The §7.1 claim UPDATE exactly as the coordinator issues it: the
    status flip, `started_at`, and every model/embedding identity column
    in ONE statement."""
    connection.execute(
        text(
            "UPDATE analysis_run SET status = 'running', started_at = :time, "
            "model_provider = 'local_model', model_id = 'mf-1', "
            "model_display_name = 'Test 7B', model_version = 'b12480', model_digest = :sha_a, "
            "embedding_model_provider = 'local_model', embedding_model_id = 'mf-emb', "
            "embedding_model_display_name = 'Test Embedder', embedding_model_version = 'b12480', "
            "embedding_model_digest = :sha_b, embedding_dimensions = 768, "
            "embedding_normalization = 'l2', embedding_similarity_metric = 'cosine', "
            "embedding_config_version = 'digest-1' WHERE id = :run_id"
        ),
        {"time": _LATER, "sha_a": _SHA_A, "sha_b": _SHA_B, "run_id": run_id},
    )


def test_migration_0010_is_head_and_the_identity_tuples_stay_in_sync() -> None:
    assert head_revision() == "0010_analysis_run_identity_claim"
    # The 0010 tuple is documented as VERBATIM from 0008 (`_ANALYSIS_RUN_
    # IDENTITY_COLUMNS`); the sync is pinned here so a future column added
    # to only one file fails loudly instead of silently under-protecting.
    migration_0008 = importlib.import_module(
        "controlgauge_service.migrations.versions.0008_analysis_runs"
    )
    migration_0010 = importlib.import_module(
        "controlgauge_service.migrations.versions.0010_analysis_run_identity_claim"
    )
    assert (
        migration_0010._ANALYSIS_RUN_IDENTITY_COLUMNS
        == migration_0008._ANALYSIS_RUN_IDENTITY_COLUMNS
    )


def test_migration_0010_schema_agrees_with_the_orm(tmp_path: Path) -> None:
    database = initialize_database(tmp_path)
    try:
        assert current_revision(database) == "0010_analysis_run_identity_claim"
        # Triggers are DDL the ORM does not mirror: the check must stay
        # clean at the new head (the 0006/0007 discipline).
        _assert_no_pending_schema_changes(database)
    finally:
        database.dispose()


def test_migration_0010_permits_the_one_time_claim(tmp_path: Path) -> None:
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.connect() as connection:
            # The 0008 trigger refused exactly this statement (the S8-05
            # live probe); the amended one must let the §7.1 claim through.
            _claim(connection)
            row = connection.execute(
                text(
                    "SELECT status, started_at IS NOT NULL, model_provider, model_id, "
                    "model_display_name, model_digest, embedding_model_provider, "
                    "embedding_dimensions, embedding_normalization, embedding_config_version "
                    "FROM analysis_run WHERE id = 'run-1'"
                )
            ).one()
            assert row == (
                "running",
                1,
                "local_model",
                "mf-1",
                "Test 7B",
                _SHA_A,
                "local_model",
                768,
                "l2",
                "digest-1",
            )
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0010_refuses_identity_amendments_after_the_claim(
    tmp_path: Path,
) -> None:
    """D-013 as amended: once a non-NULL identity value exists, changing
    it -- to a different value OR back to NULL -- is refused. One
    representative column per identity group, plus the pairing-sensitive
    embedding identity."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.connect() as connection:
            _claim(connection)
            amendments = (
                ("model_provider", "'external_endpoint'"),
                ("model_provider", "NULL"),
                ("model_id", "'mf-2'"),
                ("model_digest", "NULL"),
                ("embedding_model_provider", "'external_endpoint'"),
                ("embedding_dimensions", "4096"),
                ("embedding_normalization", "NULL"),
                ("embedding_config_version", "'digest-2'"),
                ("framework_id", "'fw-2'"),
                ("retrieval_top_n", "5"),
            )
            for column, value in amendments:
                # Re-claim before every attempt: the rollback below also
                # reverts the (uncommitted) claim itself, and a NULL ->
                # value write is exactly what the amended trigger permits.
                # The re-claim is a same-value rewrite -- legal by design.
                _claim(connection)
                with pytest.raises(IntegrityError, match="analysis_run_identity_fixed"):
                    connection.execute(
                        text(f"UPDATE analysis_run SET {column} = {value}"),  # noqa: S608 - column names are the migration's own pinned identity list
                    )
                connection.rollback()
    finally:
        database.dispose()


def test_migration_0010_created_at_and_id_stay_immutable(tmp_path: Path) -> None:
    """The NOT NULL identity columns get no claim window: `OLD.col IS NOT
    NULL` is always true for them, so any change is refused exactly as
    under 0008."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.connect() as connection:
            with pytest.raises(IntegrityError, match="analysis_run_identity_fixed"):
                connection.execute(
                    text("UPDATE analysis_run SET created_at = :time"), {"time": _LATER}
                )
            connection.rollback()
            with pytest.raises(IntegrityError, match="analysis_run_identity_fixed"):
                connection.execute(text("UPDATE analysis_run SET id = 'run-x'"))
            connection.rollback()
            # The claim itself never touches them and still goes through.
            _claim(connection)
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0010_same_value_update_stays_legal(tmp_path: Path) -> None:
    """`NEW.col IS NOT OLD.col` is the null-safe distinct test: rewriting
    a column to the value it already has is a no-op, not an amendment --
    the ORM's unchanged-column UPDATEs (and the lifecycle transitions)
    must keep working."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.connect() as connection:
            _claim(connection)
            connection.execute(
                text(
                    "UPDATE analysis_run SET status = 'succeeded', completed_at = :time, "
                    "model_provider = 'local_model', model_id = 'mf-1', "
                    "embedding_dimensions = 768, created_at = :created"
                ),
                {"time": _LATER, "created": _TIME},
            )
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0010_supersession_trigger_is_intact(tmp_path: Path) -> None:
    """The 0010 rewrite touches only `trg_analysis_run_identity_fixed`;
    the set-once supersession trigger keeps refusing pointer amendments
    (and the two triggers guard disjoint columns)."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO analysis_run (id, artifact_id, status, framework_id, "
                    "catalog_release_id, framework_version, chunker_version, retrieval_top_n, "
                    "retrieval_config_version, prompt_template_version, created_at) VALUES "
                    "('run-2', 'art-1', 'succeeded', 'fw-1', 'rel-1', '1', :chunker, 8, 'v1', "
                    "'1', :time)"
                ),
                {"chunker": CHUNKER_VERSION, "time": _TIME},
            )
        with database.engine.connect() as connection:
            _claim(connection)
            connection.execute(
                text(
                    "UPDATE analysis_run SET superseded_by_analysis_run_id = 'run-2' "
                    "WHERE id = 'run-1'"
                )
            )
            with pytest.raises(IntegrityError, match="analysis_run_supersession_fixed"):
                connection.execute(
                    text(
                        "UPDATE analysis_run SET superseded_by_analysis_run_id = NULL "
                        "WHERE id = 'run-1'"
                    )
                )
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0010_downgrade_restores_the_refusing_trigger(tmp_path: Path) -> None:
    """The downgrade is the exact inverse: back at 0009, the 0008 trigger
    refuses the claim again -- and re-upgrading re-opens the claim window."""
    database = _seed_at_head(tmp_path)
    try:
        _downgrade_to(database, "0009_mapping_candidates")
        assert current_revision(database) == "0009_mapping_candidates"
        with database.engine.connect() as connection:
            with pytest.raises(IntegrityError, match="analysis_run_identity_fixed"):
                _claim(connection)
            connection.rollback()
        _upgrade_to(database, "0010_analysis_run_identity_claim")
        with database.engine.connect() as connection:
            _claim(connection)
            connection.rollback()
    finally:
        database.dispose()
