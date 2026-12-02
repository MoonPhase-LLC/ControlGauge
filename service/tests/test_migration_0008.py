"""S8-02: migration `0008_analysis_runs` creates the run substrate, refuses
bad data at the database boundary, and rolls back cleanly.

Seeds a 0007-state database with the full parent chain (framework,
catalog_release, assessment, two artifacts with sections, control,
control_enhancement), then asserts: the upgrade is a pure addition
(existing 0007 rows ride through verbatim), `foreign_key_check` /
`integrity_check` stay clean, the CHECK domains refuse bad values, the
partial unique indexes give control-only and enhancement targets
disjoint, NULL-correct uniqueness, the same-artifact triggers refuse
cross-artifact section rows and accept same-artifact ones, the identity
trigger pins D-013 configuration identity while the five lifecycle
columns stay mutable, the supersession trigger is set-once and refuses
self-reference, `alembic check` is clean at the new head, and the
downgrade restores 0007 without touching existing data.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from controlgauge_service import storage
from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.engine import IMMEDIATE_OPTION
from controlgauge_service.db.migrate import (
    _config,
    current_revision,
)
from controlgauge_service.db.models import CHUNKER_VERSION

_SHA_A = "a" * 64
_SHA_B = "b" * 64
_SHA_C = "c" * 64
_SHA_D = "d" * 64
_TIME = "2026-12-01T10:00:00"
_LATER = "2026-12-01T11:00:00"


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
        "INSERT INTO catalog_release (id, framework_id, version, title, source_format, "
        "source_file_name, source_sha256, license_notice, attribution, is_current, imported_at) "
        "VALUES ('rel-1', 'fw-1', '1', 'Release', 'test', 'catalog.json', :sha, 'notice', "
        "'attribution', 1, :time)",
        {"sha": _SHA_A, "time": _TIME},
    ),
    (
        "INSERT INTO assessment (id, framework_id, name, catalog_release_id, created_at) "
        "VALUES ('as-1', 'fw-1', 'Assessment', 'rel-1', :time)",
        {"time": _TIME},
    ),
    (
        "INSERT INTO control (id, framework_id, catalog_release_id, source_id, identifier, "
        "title, position) VALUES ('ctl-1', 'fw-1', 'rel-1', 'c-src', 'AC-1', 'Control', 0)",
        {},
    ),
    (
        "INSERT INTO control_enhancement (id, control_id, catalog_release_id, source_id, "
        "identifier, title, position) VALUES "
        "('enh-1', 'ctl-1', 'rel-1', 'e-src', 'AC-1(1)', 'Enhancement', 0)",
        {},
    ),
    # Two artifacts in one assessment: `art-2` exists to prove the
    # same-artifact triggers refuse cross-artifact section rows.
    (
        "INSERT INTO artifact (id, assessment_id, filename, sha256_hash, size_bytes, format, "
        "mime_type, parse_status, section_count, uploaded_at) VALUES "
        "('art-1', 'as-1', 'evidence.txt', :sha, 120, 'txt', 'text/plain', 'parsed', 3, :time), "
        "('art-2', 'as-1', 'other.txt', :sha_d, 60, 'txt', 'text/plain', 'parsed', 1, :time)",
        {"sha": _SHA_C, "sha_d": _SHA_D, "time": _TIME},
    ),
    (
        "INSERT INTO artifact_section (id, artifact_id, sequence_index, content, locator) VALUES "
        "('sec-1', 'art-1', 0, 'alpha content', 'page 1'), "
        "('sec-2', 'art-1', 1, 'beta content', 'page 2'), "
        "('sec-3', 'art-1', 2, 'gamma content', 'page 3'), "
        "('sec-o', 'art-2', 0, 'other content', 'page 1')",
        {},
    ),
)


@pytest.fixture()
def seeded_0007(tmp_path: Path) -> Database:
    """A database at exactly `0007_artifact_classification` with the full
    parent chain (including a second artifact for the cross-artifact
    refusals)."""
    database = Database.open(storage.database_path(tmp_path))
    _upgrade_to(database, "0007_artifact_classification")
    with database.engine.begin() as connection:
        for statement, params in _SEED_STATEMENTS:
            connection.execute(text(statement), params)
    return database


def _seed_at_head(tmp_path: Path) -> Database:
    database = initialize_database(tmp_path)
    with database.engine.begin() as connection:
        for statement, params in _SEED_STATEMENTS:
            connection.execute(text(statement), params)
    return database


def _insert(connection: Connection, table: str, values: dict[str, object]) -> None:
    columns = ", ".join(values)
    named = ", ".join(f":{name}" for name in values)
    connection.execute(
        text(f"INSERT INTO {table} ({columns}) VALUES ({named})"),  # noqa: S608 - table/column names are local literals
        values,
    )


def _run_values(
    run_id: object = "run-1", artifact_id: object = "art-1", **overrides: object
) -> dict[str, object]:
    """A minimal valid queued run: the NOT NULL identity columns are known
    at create time (framework/release pin, constants, configuration); the
    nullable model-identity columns resolve at claim time (spec §7.1)."""
    return {
        "id": run_id,
        "artifact_id": artifact_id,
        "status": "queued",
        "framework_id": "fw-1",
        "catalog_release_id": "rel-1",
        "framework_version": "1",
        "chunker_version": CHUNKER_VERSION,
        "retrieval_top_n": 8,
        "retrieval_config_version": "v1",
        "prompt_template_version": "1",
        "created_at": _TIME,
        **overrides,
    }


def _result_values(result_id: str = "res-1", **overrides: object) -> dict[str, object]:
    return {
        "id": result_id,
        "analysis_run_id": "run-1",
        "artifact_section_id": "sec-1",
        "outcome": "pending",
        "attempt_count": 0,
        **overrides,
    }


def _target_values(target_id: str = "tgt-1", **overrides: object) -> dict[str, object]:
    return {
        "id": target_id,
        "analysis_run_id": "run-1",
        "artifact_section_id": "sec-1",
        "control_id": "ctl-1",
        "enhancement_id": None,
        "supplied_order": 0,
        "created_at": _TIME,
        **overrides,
    }


def _vector_values(vector_id: str = "vec-1", **overrides: object) -> dict[str, object]:
    return {
        "id": vector_id,
        "config_digest": _SHA_B,
        "subject_kind": "section",
        "subject_id": "sec-1",
        "catalog_release_id": None,
        "dimension": 4,
        "vector": b"\x00\x00\x80?\x00\x00\x00@\x00\x00@@\x00\x00\x80@",
        "embedded_at": _TIME,
        **overrides,
    }


def test_migration_0008_upgrades_and_is_a_pure_addition(
    seeded_0007: Database, tmp_path: Path
) -> None:
    try:
        assert current_revision(seeded_0007) == "0007_artifact_classification"
        _upgrade_to(seeded_0007, "0008_analysis_runs")
        assert current_revision(seeded_0007) == "0008_analysis_runs"

        with seeded_0007.engine.connect() as connection:
            tables = {
                row[0]
                for row in connection.execute(
                    text("SELECT name FROM sqlite_master WHERE type='table'")
                ).fetchall()
            }
            assert {
                "analysis_run",
                "analysis_run_section_result",
                "analysis_run_section_target",
                "embedding_vector",
            } <= tables
            triggers = {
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
            } <= triggers
            # Pure addition: the 0007 rows ride through verbatim (nothing
            # is rebuilt).
            artifacts = [
                tuple(row)
                for row in connection.execute(
                    text("SELECT id, parse_status FROM artifact ORDER BY id")
                ).fetchall()
            ]
            assert artifacts == [("art-1", "parsed"), ("art-2", "parsed")]
            sections = connection.execute(
                text("SELECT COUNT(*) FROM artifact_section")
            ).scalar_one()
            assert sections == 4
            assert connection.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            assert connection.execute(text("PRAGMA integrity_check")).scalar() == "ok"

        # `alembic check` needs the database at script head, which is now
        # `0010_analysis_run_identity_claim`; the schema-agreement assertion for the head
        # revision lives in `test_migration_0010.py`.
    finally:
        seeded_0007.dispose()

    # Re-opened at head through the normal startup path: still clean.
    database = initialize_database(tmp_path)
    try:
        assert current_revision(database) == "0010_analysis_run_identity_claim"
        _assert_no_pending_schema_changes(database)
    finally:
        database.dispose()


def test_migration_0008_check_domains_refuse_bad_values(tmp_path: Path) -> None:
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())
            _insert(connection, "analysis_run", _run_values("run-2", status="running"))
            _insert(connection, "analysis_run_section_result", _result_values())
            _insert(connection, "embedding_vector", _vector_values())

        with database.engine.connect() as connection:
            # -- `analysis_run` CHECK domains ---------------------------------
            with pytest.raises(IntegrityError):
                _insert(connection, "analysis_run", _run_values("bad-status", status="executing"))
            connection.rollback()
            # stop_reason outside the sanitized vocabulary (paired with a
            # stop-reason-bearing status so only the domain is probed).
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "analysis_run",
                    _run_values("bad-stop", status="failed", stop_reason="exploded"),
                )
            connection.rollback()
            # pairing both ways: a stop reason on a status that has not
            # stopped short of success...
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "analysis_run",
                    _run_values("early-stop", status="running", stop_reason="coordinator_error"),
                )
            connection.rollback()
            # ...and a stopped-short status without one.
            with pytest.raises(IntegrityError):
                _insert(connection, "analysis_run", _run_values("no-stop", status="failed"))
            connection.rollback()
            # top_n is at least 1.
            with pytest.raises(IntegrityError):
                _insert(connection, "analysis_run", _run_values("zero-n", retrieval_top_n=0))
            connection.rollback()
            # embedding_dimensions, when set, is positive.
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "analysis_run",
                    _run_values("zero-dim", embedding_dimensions=0),
                )
            connection.rollback()
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "analysis_run",
                    _run_values("neg-dim", embedding_dimensions=-768),
                )
            connection.rollback()

            # -- `analysis_run_section_result` CHECK domains ------------------
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "analysis_run_section_result",
                    _result_values("bad-outcome", outcome="skipped"),
                )
            connection.rollback()
            # failure category outside the sanitized vocabulary (paired so
            # only the domain is probed).
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "analysis_run_section_result",
                    _result_values(
                        "bad-category",
                        outcome="failed",
                        failure_category="exploded",
                        attempt_count=1,
                    ),
                )
            connection.rollback()
            # pairing both ways: failed names a category...
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "analysis_run_section_result",
                    _result_values("failed-no-cat", outcome="failed"),
                )
            connection.rollback()
            # ...a non-failed outcome never carries one.
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "analysis_run_section_result",
                    _result_values("pending-cat", failure_category="request_timeout"),
                )
            connection.rollback()
            # attempt_count is structural, never negative.
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "analysis_run_section_result",
                    _result_values("neg-attempts", attempt_count=-1),
                )
            connection.rollback()

            # -- `embedding_vector` CHECK domains -----------------------------
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "embedding_vector",
                    _vector_values("bad-kind", subject_kind="artifact"),
                )
            connection.rollback()
            with pytest.raises(IntegrityError):
                _insert(connection, "embedding_vector", _vector_values("zero-dim", dimension=0))
            connection.rollback()
            # release pairing both ways: a section vector never carries a
            # release...
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "embedding_vector",
                    _vector_values("section-release", catalog_release_id="rel-1"),
                )
            connection.rollback()
            # ...a control vector always does.
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "embedding_vector",
                    _vector_values(
                        "control-no-release", subject_kind="control", subject_id="ctl-1"
                    ),
                )
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0008_accepts_the_documented_shapes(tmp_path: Path) -> None:
    """The valid rows behind every constraint: a queued run, a failed run
    with a stop reason, terminal and in-flight section results, control-only
    and enhancement targets, and both vector subject kinds."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())
            _insert(
                connection,
                "analysis_run",
                _run_values(
                    "run-2",
                    status="failed",
                    stop_reason="model_not_ready",
                    completed_at=_LATER,
                ),
            )
            for result in (
                _result_values("res-pending"),
                _result_values(
                    "res-no-cands", artifact_section_id="sec-2", outcome="no_candidates_retrieved"
                ),
                _result_values(
                    "res-failed",
                    artifact_section_id="sec-3",
                    outcome="failed",
                    failure_category="invalid_output",
                    attempt_count=2,
                    started_at=_TIME,
                    completed_at=_LATER,
                ),
            ):
                _insert(connection, "analysis_run_section_result", result)
            for target in (
                _target_values("tgt-control-only"),
                _target_values("tgt-enhancement", enhancement_id="enh-1", supplied_order=1),
            ):
                _insert(connection, "analysis_run_section_target", target)
            _insert(
                connection,
                "embedding_vector",
                _vector_values("vec-section"),
            )
            _insert(
                connection,
                "embedding_vector",
                _vector_values(
                    "vec-control",
                    subject_kind="enhancement",
                    subject_id="enh-1",
                    catalog_release_id="rel-1",
                ),
            )
        with database.engine.connect() as connection:
            assert connection.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            assert connection.execute(text("PRAGMA integrity_check")).scalar() == "ok"
            runs = [
                tuple(row)
                for row in connection.execute(
                    text("SELECT id, status, stop_reason FROM analysis_run ORDER BY id")
                ).fetchall()
            ]
            assert runs == [
                ("run-1", "queued", None),
                ("run-2", "failed", "model_not_ready"),
            ]
    finally:
        database.dispose()


def test_migration_0008_unique_rules_refuse_duplicates(tmp_path: Path) -> None:
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())
            _insert(connection, "analysis_run_section_result", _result_values())
            _insert(connection, "analysis_run_section_target", _target_values())
            _insert(connection, "embedding_vector", _vector_values())

        with database.engine.connect() as connection:
            # Duplicate (run, section) section result: a database-level
            # refusal (D8).
            with pytest.raises(IntegrityError):
                _insert(connection, "analysis_run_section_result", _result_values("res-dup"))
            connection.rollback()
            # A different section of the same run is a legal row.
            _insert(
                connection,
                "analysis_run_section_result",
                _result_values("res-sec2", artifact_section_id="sec-2"),
            )
            connection.rollback()

            # Two control-only targets for the same (run, section, control)
            # refuse...
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "analysis_run_section_target",
                    _target_values("tgt-dup-control"),
                )
            connection.rollback()
            # ...and two enhancement targets for the same enhancement refuse.
            _insert(
                connection,
                "analysis_run_section_target",
                _target_values("tgt-enh", enhancement_id="enh-1", supplied_order=1),
            )
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "analysis_run_section_target",
                    _target_values("tgt-dup-enh", enhancement_id="enh-1", supplied_order=2),
                )
            connection.rollback()
            # The NULL-distinct semantics: the control-only row and the
            # enhancement row for the SAME section coexist (a plain UNIQUE
            # over all four columns would refuse this legal pair and allow
            # the duplicates above).
            _insert(
                connection,
                "analysis_run_section_target",
                _target_values("tgt-coexists", enhancement_id="enh-1", supplied_order=1),
            )
            # The same control for a DIFFERENT section of the run is legal
            # (uniqueness is scoped to the section call).
            _insert(
                connection,
                "analysis_run_section_target",
                _target_values("tgt-sec2", artifact_section_id="sec-2", supplied_order=0),
            )
            connection.rollback()

            # One vector per (configuration, subject)...
            with pytest.raises(IntegrityError):
                _insert(connection, "embedding_vector", _vector_values("vec-dup"))
            connection.rollback()
            # ...while another configuration's vector for the same subject
            # coexists (cross-config rows are never compared, D-023).
            _insert(
                connection,
                "embedding_vector",
                _vector_values("vec-other-config", config_digest=_SHA_A),
            )
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0008_same_artifact_triggers_refuse_cross_artifact_rows(
    tmp_path: Path,
) -> None:
    """D-024 #6 / D-025: a section result and a supplied target must belong
    to the run's artifact. Same-artifact rows are accepted."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())

        with database.engine.connect() as connection:
            # Cross-artifact section result: refused by the trigger.
            with pytest.raises(IntegrityError, match="section_result_same_artifact"):
                _insert(
                    connection,
                    "analysis_run_section_result",
                    _result_values("res-cross", artifact_section_id="sec-o"),
                )
            connection.rollback()
            # Same artifact: accepted.
            _insert(connection, "analysis_run_section_result", _result_values())
            connection.rollback()

            # Cross-artifact supplied target: refused by the trigger.
            with pytest.raises(IntegrityError, match="section_target_same_artifact"):
                _insert(
                    connection,
                    "analysis_run_section_target",
                    _target_values("tgt-cross", artifact_section_id="sec-o"),
                )
            connection.rollback()
            # Same artifact: accepted.
            _insert(connection, "analysis_run_section_target", _target_values())
            connection.rollback()

            # A missing section/run falls through to the FK check, not the
            # same-artifact message.
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "analysis_run_section_result",
                    _result_values("res-missing", artifact_section_id="sec-none"),
                )
            connection.rollback()
    finally:
        database.dispose()


_IDENTITY_OVERRIDES: tuple[tuple[str, object], ...] = (
    ("id", "run-renamed"),
    ("artifact_id", "art-2"),
    ("model_provider", "external_endpoint"),
    ("model_id", "mf-9"),
    ("model_display_name", "Renamed Model"),
    ("model_version", "v9"),
    ("model_digest", _SHA_A),
    ("embedding_model_provider", "external_endpoint"),
    ("embedding_model_id", "ep-9"),
    ("embedding_model_display_name", "Renamed Embedder"),
    ("embedding_model_version", "v9"),
    ("embedding_model_digest", _SHA_B),
    ("embedding_dimensions", 4096),
    ("embedding_normalization", "none"),
    ("embedding_similarity_metric", "dot_product"),
    ("embedding_config_version", "digest-2"),
    ("framework_id", "fw-2"),
    ("catalog_release_id", "rel-2"),
    ("framework_version", "9"),
    ("parser_version", "v9"),
    ("chunker_version", "other-v9"),
    ("retrieval_top_n", 5),
    ("retrieval_config_version", "v9"),
    ("prompt_template_version", "2"),
    ("inference_settings", '{"temperature": 0.5}'),
    ("created_at", _LATER),
)

#: Non-NULL claim-time seeds for the nullable identity columns, each
#: DISTINCT from the `_IDENTITY_OVERRIDES` replacement above. The columns
#: not listed here are already non-NULL in `_run_values` (or NOT NULL:
#: `id`, `created_at`), so their default values are the seeds. Migration
#: 0010's one-time NULL -> value claim means a refusal can only be pinned
#: from a claimed state -- see the identity test's docstring.
_CLAIMED_IDENTITY_SEEDS: dict[str, object] = {
    "model_provider": "local_model",
    "model_id": "mf-1",
    "model_display_name": "Model",
    "model_version": "v1",
    "model_digest": _SHA_C,
    "embedding_model_provider": "local_model",
    "embedding_model_id": "ep-1",
    "embedding_model_display_name": "Embedder",
    "embedding_model_version": "v1",
    "embedding_model_digest": _SHA_D,
    "embedding_dimensions": 768,
    "embedding_normalization": "l2",
    "embedding_similarity_metric": "cosine",
    "embedding_config_version": "digest-1",
    "parser_version": "v1",
    "inference_settings": '{"temperature": 0.2}',
}


@pytest.mark.parametrize(("column", "replacement"), _IDENTITY_OVERRIDES)
def test_migration_0008_identity_trigger_refuses_every_identity_column(
    tmp_path: Path, column: str, replacement: object
) -> None:
    """D-013: after the run row exists, a configuration change means a new
    run, never an edit. Every identity column is pinned against AMENDMENT,
    one per case, from a CLAIMED (non-NULL) state -- migration 0010
    amended the trigger to permit the one-time NULL -> value identity
    claim (spec §7.1), so a refusal is only guaranteed for a change of a
    non-NULL value. The claim permission itself is
    `test_migration_0010.py`'s subject."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            seed = _CLAIMED_IDENTITY_SEEDS.get(column)
            overrides: dict[str, object] = {} if seed is None else {column: seed}
            _insert(connection, "analysis_run", _run_values(**overrides))
        with database.engine.connect() as connection:
            with pytest.raises(IntegrityError, match="analysis_run_identity_fixed"):
                connection.execute(
                    text(f"UPDATE analysis_run SET {column} = :value"),  # noqa: S608 - column names are the module's own pinned identity list
                    {"value": replacement},
                )
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0008_lifecycle_columns_stay_mutable(tmp_path: Path) -> None:
    """The five lifecycle columns carry every coordinator transition: claim,
    terminal outcomes, cancellation, and the set-once supersession."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())
            _insert(connection, "analysis_run", _run_values("run-2", created_at=_LATER))
            _insert(connection, "analysis_run", _run_values("run-3", created_at=_LATER))

        def _claim(connection: Connection) -> None:
            connection.execute(
                text(
                    "UPDATE analysis_run SET status = 'running', started_at = :time "
                    "WHERE id = 'run-1'"
                ),
                {"time": _LATER},
            )

        with database.engine.connect() as connection:
            # queued -> running (claim).
            connection.execute(
                text("UPDATE analysis_run SET status = 'running', started_at = :time"),
                {"time": _LATER},
            )
            connection.rollback()
            # running -> succeeded (stop_reason stays NULL).
            _claim(connection)
            connection.execute(
                text("UPDATE analysis_run SET status = 'succeeded', completed_at = :time"),
                {"time": _LATER},
            )
            connection.rollback()
            # running -> failed with the sanitized stop reason.
            _claim(connection)
            connection.execute(
                text(
                    "UPDATE analysis_run SET status = 'failed', stop_reason = 'coordinator_error', "
                    "completed_at = :time"
                ),
                {"time": _LATER},
            )
            connection.rollback()
            # running -> cancelled.
            _claim(connection)
            connection.execute(
                text(
                    "UPDATE analysis_run SET status = 'cancelled', "
                    "stop_reason = 'cancelled_by_user'"
                )
            )
            connection.rollback()

            # The supersession pointer is set once...
            connection.execute(
                text(
                    "UPDATE analysis_run SET superseded_by_analysis_run_id = 'run-2' "
                    "WHERE id = 'run-1'"
                )
            )
            # ...and lifecycle transitions keep working alongside it (the
            # two BEFORE UPDATE triggers guard disjoint columns).
            connection.execute(text("UPDATE analysis_run SET status = 'succeeded'"))
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0008_supersession_trigger_is_set_once_and_refuses_self(tmp_path: Path) -> None:
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())
            _insert(connection, "analysis_run", _run_values("run-2", created_at=_LATER))
            _insert(connection, "analysis_run", _run_values("run-3", created_at=_LATER))

        def _supersede_once(connection: Connection) -> None:
            # Each refusal group rolls back, so the set-once state is
            # re-established before the next group.
            connection.execute(
                text(
                    "UPDATE analysis_run SET superseded_by_analysis_run_id = 'run-2' "
                    "WHERE id = 'run-1'"
                )
            )

        with database.engine.connect() as connection:
            _supersede_once(connection)
            # Overwriting the pointer (even with another valid run) is
            # refused...
            with pytest.raises(IntegrityError, match="analysis_run_supersession_fixed"):
                connection.execute(
                    text(
                        "UPDATE analysis_run SET superseded_by_analysis_run_id = 'run-3' "
                        "WHERE id = 'run-1'"
                    )
                )
            connection.rollback()
            # ...so is clearing it...
            _supersede_once(connection)
            with pytest.raises(IntegrityError, match="analysis_run_supersession_fixed"):
                connection.execute(
                    text(
                        "UPDATE analysis_run SET superseded_by_analysis_run_id = NULL "
                        "WHERE id = 'run-1'"
                    )
                )
            connection.rollback()
            # ...and a run can never supersede itself.
            with pytest.raises(IntegrityError, match="analysis_run_supersession_fixed"):
                connection.execute(
                    text(
                        "UPDATE analysis_run SET superseded_by_analysis_run_id = 'run-2' "
                        "WHERE id = 'run-2'"
                    )
                )
            connection.rollback()
            # The pointer must reference an existing run (RESTRICT FK).
            _supersede_once(connection)
            with pytest.raises(IntegrityError):
                connection.execute(
                    text(
                        "UPDATE analysis_run SET superseded_by_analysis_run_id = 'run-none' "
                        "WHERE id = 'run-1'"
                    )
                )
            connection.rollback()
            # A run without a pointer is unaffected by the trigger.
            connection.execute(
                text("UPDATE analysis_run SET status = 'running' WHERE id = 'run-2'")
            )
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0008_downgrades_cleanly(seeded_0007: Database) -> None:
    try:
        _upgrade_to(seeded_0007, "0008_analysis_runs")
        # Rows exist in all four tables before the downgrade.
        with seeded_0007.engine.begin() as connection:
            _insert(
                connection,
                "analysis_run",
                _run_values("run-1", status="succeeded", started_at=_TIME, completed_at=_LATER),
            )
            _insert(
                connection,
                "analysis_run",
                _run_values("run-2", created_at=_LATER),
            )
            connection.execute(
                text(
                    "UPDATE analysis_run SET superseded_by_analysis_run_id = 'run-2' "
                    "WHERE id = 'run-1'"
                )
            )
            _insert(
                connection,
                "analysis_run_section_result",
                _result_values(
                    "res-1", outcome="evaluated_with_mappings", attempt_count=1, completed_at=_LATER
                ),
            )
            _insert(connection, "analysis_run_section_target", _target_values())
            _insert(
                connection,
                "analysis_run_section_target",
                _target_values("tgt-2", artifact_section_id="sec-2"),
            )
            _insert(connection, "embedding_vector", _vector_values())
            # A 0007 classification exists too; it must ride through
            # untouched.
            connection.execute(
                text(
                    "INSERT INTO artifact_classification (id, artifact_id, source, outcome, label, "
                    "input_chars, attempt, created_at) VALUES "
                    "('ac-1', 'art-1', 'analyst', 'succeeded', 'log', 10, 1, :time)"
                ),
                {"time": _TIME},
            )

        _downgrade_to(seeded_0007, "0007_artifact_classification")
        assert current_revision(seeded_0007) == "0007_artifact_classification"

        with seeded_0007.engine.connect() as connection:
            names = {
                row[0]
                for row in connection.execute(
                    text("SELECT name FROM sqlite_master WHERE type='table'")
                ).fetchall()
            }
            assert (
                not {
                    "analysis_run",
                    "analysis_run_section_result",
                    "analysis_run_section_target",
                    "embedding_vector",
                }
                & names
            )
            triggers = {
                row[0]
                for row in connection.execute(
                    text("SELECT name FROM sqlite_master WHERE type='trigger'")
                ).fetchall()
            }
            assert (
                not {
                    "trg_analysis_run_identity_fixed",
                    "trg_analysis_run_supersession",
                    "trg_section_result_same_artifact",
                    "trg_section_target_same_artifact",
                }
                & triggers
            )
            indexes = {
                row[0]
                for row in connection.execute(
                    text("SELECT name FROM sqlite_master WHERE type='index'")
                ).fetchall()
            }
            assert (
                not {
                    "ix_analysis_run_artifact_id",
                    "ix_analysis_run_status_created",
                    "ix_analysis_run_superseded_by",
                    "ix_section_result_section",
                    "ix_section_target_run_section",
                    "ix_section_target_control",
                    "ix_section_target_enhancement",
                    "uq_section_target_control_only",
                    "uq_section_target_enhancement",
                    "uq_section_result_run_section",
                    "uq_embedding_vector_subject",
                    "ix_embedding_vector_digest",
                }
                & indexes
            )
            # The 0007 data is untouched.
            artifacts = connection.execute(text("SELECT COUNT(*) FROM artifact")).scalar_one()
            sections = connection.execute(
                text("SELECT COUNT(*) FROM artifact_section")
            ).scalar_one()
            controls = connection.execute(text("SELECT COUNT(*) FROM control")).scalar_one()
            enhancements = connection.execute(
                text("SELECT COUNT(*) FROM control_enhancement")
            ).scalar_one()
            classifications = connection.execute(
                text("SELECT COUNT(*) FROM artifact_classification")
            ).scalar_one()
            assert (artifacts, sections, controls, enhancements, classifications) == (2, 4, 1, 1, 1)
            assert connection.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            assert connection.execute(text("PRAGMA integrity_check")).scalar() == "ok"
    finally:
        seeded_0007.dispose()
