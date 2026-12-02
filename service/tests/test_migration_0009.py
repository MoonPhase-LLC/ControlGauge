"""S8-03: migration `0009_mapping_candidates` creates the mapping output
tables, binds every writer to the D-024 invariants, and rolls back
cleanly.

Seeds a 0007-state database with the full parent chain -- including a
SECOND framework (its own release and controls) to prove the
cross-framework trigger is the cross-chain rule and not a foreign-key
failure -- then asserts: the upgrade is a pure addition, `foreign_key_check`
/ `integrity_check` stay clean, the CHECK domains refuse bad values both
ways (the D-015 source pairing in all six violated shapes, confidence
bounds on `ai` rows, the closed vocabularies, the structural bounds), the
UNIQUE rules refuse duplicate citations and duplicate (candidate,
revision) decisions, every trigger refusal fires with its rule-naming
message (cross-framework target, wrong enhancement parent, cross-artifact
`ai` run, cross-artifact citation, candidate immutability, decision
append-only) with same-shape ACCEPT cases, missing referenced rows fall
through to the FK check (accurate attribution), `alembic check` is clean
at the new head, and the downgrade drops only the three new tables and
their triggers.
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
from controlgauge_service.db.models import CHUNKER_VERSION, LOCAL_ANALYST_ID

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
    # A second control in the SAME release: enhancement-ownership
    # refusals need a legal FK target whose parent differs.
    (
        "INSERT INTO control (id, framework_id, catalog_release_id, source_id, identifier, "
        "title, position) VALUES ('ctl-2', 'fw-1', 'rel-1', 'c-src-2', 'AC-2', 'Other', 1)",
        {},
    ),
    (
        "INSERT INTO control_enhancement (id, control_id, catalog_release_id, source_id, "
        "identifier, title, position) VALUES "
        "('enh-1', 'ctl-1', 'rel-1', 'e-src', 'AC-1(1)', 'Enhancement', 0)",
        {},
    ),
    # The SECOND framework (the future-proofing fixture): its own release
    # and control/enhancement. A candidate whose artifact belongs to the
    # fw-1 assessment but whose target control lives in fw-2 is fully
    # FK-legal -- only the cross-framework trigger refuses it.
    ("INSERT INTO framework (id, name, version) VALUES ('fw-2', 'Framework Two', '1')", {}),
    (
        "INSERT INTO catalog_release (id, framework_id, version, title, source_format, "
        "source_file_name, source_sha256, license_notice, attribution, is_current, imported_at) "
        "VALUES ('rel-2', 'fw-2', '1', 'Release Two', 'test', 'catalog2.json', :sha, 'notice', "
        "'attribution', 1, :time)",
        {"sha": _SHA_B, "time": _TIME},
    ),
    (
        "INSERT INTO control (id, framework_id, catalog_release_id, source_id, identifier, "
        "title, position) VALUES ('ctl-f2', 'fw-2', 'rel-2', 'c-f2-src', 'XX-1', 'Foreign', 0)",
        {},
    ),
    (
        "INSERT INTO control_enhancement (id, control_id, catalog_release_id, source_id, "
        "identifier, title, position) VALUES "
        "('enh-f2', 'ctl-f2', 'rel-2', 'e-f2-src', 'XX-1(1)', 'Foreign Enhancement', 0)",
        {},
    ),
    # Two artifacts in one assessment: `art-2` exists to prove the
    # run-ownership and citation triggers refuse cross-artifact rows.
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
    parent chain (including the second-framework fixture and a second
    artifact for the cross-artifact refusals)."""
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
    run_id: str = "run-1", artifact_id: str = "art-1", **overrides: object
) -> dict[str, object]:
    """A minimal valid queued run (the 0008 shape)."""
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


def _candidate_values(candidate_id: str = "cand-1", **overrides: object) -> dict[str, object]:
    """A fully-provenanced `ai` candidate: run-anchored, bounded
    confidence, closed-vocabulary retrieval method."""
    return {
        "id": candidate_id,
        "artifact_id": "art-1",
        "analysis_run_id": "run-1",
        "source": "ai",
        "control_id": "ctl-1",
        "enhancement_id": None,
        "relationship_type": "SUPPORTS",
        "confidence": 0.9,
        "reasoning_summary": "the section addresses the control intent",
        "retrieval_method": "hybrid",
        "created_at": _TIME,
        **overrides,
    }


def _manual_candidate_values(
    candidate_id: str = "cand-manual", **overrides: object
) -> dict[str, object]:
    """An `analyst_manual` candidate: none of the three provenance
    columns (the D-015 pairing)."""
    return {
        "id": candidate_id,
        "artifact_id": "art-1",
        "analysis_run_id": None,
        "source": "analyst_manual",
        "control_id": "ctl-1",
        "enhancement_id": None,
        "relationship_type": "PARTIALLY_SUPPORTS",
        "confidence": None,
        "reasoning_summary": "the analyst judged the section relevant",
        "retrieval_method": None,
        "created_at": _TIME,
        **overrides,
    }


def _decision_values(decision_id: str = "dec-1", **overrides: object) -> dict[str, object]:
    return {
        "id": decision_id,
        "mapping_candidate_id": "cand-1",
        "revision": 1,
        "status": "approved",
        "decided_by": LOCAL_ANALYST_ID,
        "notes": None,
        "decided_at": _TIME,
        **overrides,
    }


def _citation_values(candidate_id: str = "cand-1", section_id: str = "sec-1") -> dict[str, object]:
    return {"mapping_candidate_id": candidate_id, "artifact_section_id": section_id}


def test_migration_0009_upgrades_and_is_a_pure_addition(
    seeded_0007: Database, tmp_path: Path
) -> None:
    try:
        assert current_revision(seeded_0007) == "0007_artifact_classification"
        _upgrade_to(seeded_0007, "0009_mapping_candidates")
        assert current_revision(seeded_0007) == "0009_mapping_candidates"

        with seeded_0007.engine.connect() as connection:
            tables = {
                row[0]
                for row in connection.execute(
                    text("SELECT name FROM sqlite_master WHERE type='table'")
                ).fetchall()
            }
            assert {
                "mapping_candidate",
                "mapping_candidate_section",
                "analyst_decision",
            } <= tables
            triggers = {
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
            controls = connection.execute(text("SELECT COUNT(*) FROM control")).scalar_one()
            assert controls == 3
            assert connection.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            assert connection.execute(text("PRAGMA integrity_check")).scalar() == "ok"

        # `alembic check` needs the database at script head, which is now
        # `0010_analysis_run_identity_claim`; the schema-agreement assertion
        # for the head revision lives in `test_migration_0010.py`.
    finally:
        seeded_0007.dispose()

    # Re-opened at head through the normal startup path: still clean.
    database = initialize_database(tmp_path)
    try:
        assert current_revision(database) == "0010_analysis_run_identity_claim"
        _assert_no_pending_schema_changes(database)
    finally:
        database.dispose()


def test_migration_0009_check_domains_refuse_bad_values(tmp_path: Path) -> None:
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())
            _insert(connection, "analysis_run", _run_values("run-2", created_at=_LATER))
            _insert(connection, "mapping_candidate", _candidate_values())
            _insert(connection, "analyst_decision", _decision_values())

        with database.engine.connect() as connection:
            # -- `mapping_candidate` CHECK domains ---------------------------
            # source outside the D-015 vocabulary (the pairing CHECK
            # refuses it too; the domain is still pinned).
            with pytest.raises(IntegrityError):
                _insert(
                    connection, "mapping_candidate", _candidate_values("bad-src", source="crowd")
                )
            connection.rollback()
            # relationship_type outside COMPLIANCE_MODEL §3.
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "mapping_candidate",
                    _candidate_values("bad-rel", relationship_type="IMPLIES"),
                )
            connection.rollback()

            # -- the D-015 pairing, all six violated shapes -------------------
            # an `ai` row without its run...
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "mapping_candidate",
                    _candidate_values("ai-no-run", analysis_run_id=None),
                )
            connection.rollback()
            # ...without its confidence...
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "mapping_candidate",
                    _candidate_values("ai-no-conf", confidence=None),
                )
            connection.rollback()
            # ...and without its retrieval method.
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "mapping_candidate",
                    _candidate_values("ai-no-method", retrieval_method=None),
                )
            connection.rollback()
            # an `analyst_manual` row carrying a run...
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "mapping_candidate",
                    _manual_candidate_values("manual-run", analysis_run_id="run-1"),
                )
            connection.rollback()
            # ...a confidence...
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "mapping_candidate",
                    _manual_candidate_values("manual-conf", confidence=0.5),
                )
            connection.rollback()
            # ...and a retrieval method.
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "mapping_candidate",
                    _manual_candidate_values("manual-method", retrieval_method="hybrid"),
                )
            connection.rollback()

            # -- confidence bounds on `ai` rows (the pairing CHECK owns
            # the range at the database; the deterministic validator owns
            # it at the application layer, S8-05) ----------------------------
            with pytest.raises(IntegrityError):
                _insert(
                    connection, "mapping_candidate", _candidate_values("conf-hi", confidence=1.5)
                )
            connection.rollback()
            with pytest.raises(IntegrityError):
                _insert(
                    connection, "mapping_candidate", _candidate_values("conf-lo", confidence=-0.1)
                )
            connection.rollback()

            # -- `reasoning_summary` bound and retrieval vocabulary ----------
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "mapping_candidate",
                    _candidate_values("reason-long", reasoning_summary="x" * 2001),
                )
            connection.rollback()
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "mapping_candidate",
                    _candidate_values("method-bad", retrieval_method="telepathy"),
                )
            connection.rollback()

            # -- `analyst_decision` CHECK domains -----------------------------
            # status outside the D-024 vocabulary...
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "analyst_decision",
                    _decision_values("bad-status", status="deferred"),
                )
            connection.rollback()
            # ...revision is at least 1...
            with pytest.raises(IntegrityError):
                _insert(connection, "analyst_decision", _decision_values("zero-rev", revision=0))
            connection.rollback()
            # ...and notes are bounded.
            with pytest.raises(IntegrityError):
                _insert(
                    connection,
                    "analyst_decision",
                    _decision_values("notes-long", notes="x" * 2001),
                )
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0009_accepts_the_documented_shapes(tmp_path: Path) -> None:
    """The valid rows behind every constraint: `ai` candidates at both
    confidence boundaries, an `analyst_manual` candidate, an enhancement
    target, citations, and decisions in every status."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())
            _insert(connection, "mapping_candidate", _candidate_values("cand-zero", confidence=0.0))
            _insert(connection, "mapping_candidate", _candidate_values("cand-one", confidence=1.0))
            _insert(
                connection,
                "mapping_candidate",
                _candidate_values(
                    "cand-enh",
                    enhancement_id="enh-1",
                    relationship_type="CONFLICTS_WITH",
                    confidence=0.25,
                ),
            )
            _insert(connection, "mapping_candidate", _manual_candidate_values())
            _insert(connection, "mapping_candidate_section", _citation_values("cand-zero", "sec-1"))
            _insert(connection, "mapping_candidate_section", _citation_values("cand-zero", "sec-2"))
            _insert(
                connection, "mapping_candidate_section", _citation_values("cand-manual", "sec-1")
            )
            _insert(
                connection,
                "analyst_decision",
                _decision_values("dec-1", mapping_candidate_id="cand-zero"),
            )
            _insert(
                connection,
                "analyst_decision",
                _decision_values(
                    "dec-2",
                    mapping_candidate_id="cand-zero",
                    revision=2,
                    status="rejected",
                    notes="not evidence",
                ),
            )
            _insert(
                connection,
                "analyst_decision",
                _decision_values(
                    "dec-3", mapping_candidate_id="cand-zero", revision=3, status="needs_review"
                ),
            )
        with database.engine.connect() as connection:
            assert connection.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            assert connection.execute(text("PRAGMA integrity_check")).scalar() == "ok"
            candidates = [
                tuple(row)
                for row in connection.execute(
                    text(
                        "SELECT id, source, relationship_type, confidence, retrieval_method "
                        "FROM mapping_candidate ORDER BY id"
                    )
                ).fetchall()
            ]
            assert candidates == [
                ("cand-enh", "ai", "CONFLICTS_WITH", 0.25, "hybrid"),
                ("cand-manual", "analyst_manual", "PARTIALLY_SUPPORTS", None, None),
                ("cand-one", "ai", "SUPPORTS", 1.0, "hybrid"),
                ("cand-zero", "ai", "SUPPORTS", 0.0, "hybrid"),
            ]
            decisions = [
                tuple(row)
                for row in connection.execute(
                    text(
                        "SELECT revision, status, decided_by FROM analyst_decision "
                        "ORDER BY revision"
                    )
                ).fetchall()
            ]
            assert decisions == [
                (1, "approved", LOCAL_ANALYST_ID),
                (2, "rejected", LOCAL_ANALYST_ID),
                (3, "needs_review", LOCAL_ANALYST_ID),
            ]
    finally:
        database.dispose()


def test_migration_0009_unique_rules_refuse_duplicates(tmp_path: Path) -> None:
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())
            _insert(connection, "mapping_candidate", _candidate_values())
            _insert(connection, "mapping_candidate", _candidate_values("cand-2"))
            _insert(connection, "mapping_candidate_section", _citation_values())
            _insert(connection, "analyst_decision", _decision_values())

        with database.engine.connect() as connection:
            # Duplicate (candidate, revision) decision: refused...
            with pytest.raises(IntegrityError):
                _insert(connection, "analyst_decision", _decision_values("dec-dup"))
            connection.rollback()
            # ...the next revision of the same candidate is legal.
            _insert(connection, "analyst_decision", _decision_values("dec-2", revision=2))
            connection.rollback()

            # Duplicate (candidate, section) citation: refused (D-024 #6)...
            with pytest.raises(IntegrityError):
                _insert(connection, "mapping_candidate_section", _citation_values())
            connection.rollback()
            # ...another section of the same candidate is legal...
            _insert(connection, "mapping_candidate_section", _citation_values(section_id="sec-2"))
            connection.rollback()
            # ...and the same section behind a DIFFERENT candidate is legal.
            _insert(
                connection, "mapping_candidate_section", _citation_values(candidate_id="cand-2")
            )
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0009_framework_trigger_refuses_cross_framework_targets(
    tmp_path: Path,
) -> None:
    """D-024 #3: the target control's framework must equal the framework
    of the assessment owning the candidate's artifact. The second-
    framework fixture makes the refused row fully FK-legal -- only the
    cross-chain rule refuses it. The enhancement case is covered
    transitively."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())

        with database.engine.connect() as connection:
            # A control from the SECOND framework: refused by the trigger.
            with pytest.raises(IntegrityError, match="mapping_candidate_framework_match"):
                _insert(
                    connection,
                    "mapping_candidate",
                    _candidate_values("cand-cross-fw", control_id="ctl-f2"),
                )
            connection.rollback()
            # The enhancement path is transitively covered: the ownership
            # trigger passes (enh-f2's parent IS ctl-f2), the framework
            # rule still refuses.
            with pytest.raises(IntegrityError, match="mapping_candidate_framework_match"):
                _insert(
                    connection,
                    "mapping_candidate",
                    _candidate_values(
                        "cand-cross-fw-enh", control_id="ctl-f2", enhancement_id="enh-f2"
                    ),
                )
            connection.rollback()
            # Same-framework target: accepted.
            _insert(connection, "mapping_candidate", _candidate_values())
            connection.rollback()
            # A missing control falls through to the FK check, not the
            # trigger message (the EXISTS guard attributes accurately).
            with pytest.raises(IntegrityError) as excinfo:
                _insert(
                    connection,
                    "mapping_candidate",
                    _candidate_values("cand-missing", control_id="ctl-none"),
                )
            assert "mapping_candidate_framework_match" not in str(excinfo.value)
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0009_enhancement_ownership_trigger_refuses_wrong_parents(
    tmp_path: Path,
) -> None:
    """D-024 #4: an enhancement target must belong to `control_id` in the
    same catalog release."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())

        with database.engine.connect() as connection:
            # enh-1 belongs to ctl-1; pairing it with ctl-2 (same release,
            # same framework -- every FK legal) is refused by the trigger.
            with pytest.raises(IntegrityError, match="mapping_candidate_enhancement_ownership"):
                _insert(
                    connection,
                    "mapping_candidate",
                    _candidate_values(
                        "cand-wrong-parent", control_id="ctl-2", enhancement_id="enh-1"
                    ),
                )
            connection.rollback()
            # The right parent: accepted.
            _insert(
                connection,
                "mapping_candidate",
                _candidate_values("cand-right-parent", enhancement_id="enh-1"),
            )
            connection.rollback()
            # A missing enhancement falls through to the FK check.
            with pytest.raises(IntegrityError) as excinfo:
                _insert(
                    connection,
                    "mapping_candidate",
                    _candidate_values("cand-missing-enh", enhancement_id="enh-none"),
                )
            assert "mapping_candidate_enhancement_ownership" not in str(excinfo.value)
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0009_run_ownership_trigger_refuses_cross_artifact_ai_rows(
    tmp_path: Path,
) -> None:
    """D-024 #2: for `source='ai'`, the run must have analyzed the
    candidate's own artifact. `analyst_manual` rows are exempt (they
    carry no run at all -- the pairing CHECK owns that)."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())
            _insert(
                connection,
                "analysis_run",
                _run_values("run-2", artifact_id="art-2", created_at=_LATER),
            )

        with database.engine.connect() as connection:
            # run-2 analyzed art-2; an `ai` candidate on art-1 anchored to
            # it is refused by the trigger.
            with pytest.raises(IntegrityError, match="mapping_candidate_run_ownership"):
                _insert(
                    connection,
                    "mapping_candidate",
                    _candidate_values("cand-cross-run", analysis_run_id="run-2"),
                )
            connection.rollback()
            # The run's own artifact: accepted.
            _insert(connection, "mapping_candidate", _candidate_values())
            connection.rollback()
            # An `analyst_manual` row never reaches this trigger: its
            # illegal run pairing is the CHECK's refusal, not the
            # run-ownership message.
            with pytest.raises(IntegrityError) as excinfo:
                _insert(
                    connection,
                    "mapping_candidate",
                    _manual_candidate_values("manual-run", analysis_run_id="run-2"),
                )
            assert "mapping_candidate_run_ownership" not in str(excinfo.value)
            connection.rollback()
            # A missing run on an `ai` row is the pairing CHECK's refusal.
            with pytest.raises(IntegrityError) as excinfo:
                _insert(
                    connection,
                    "mapping_candidate",
                    _candidate_values("cand-missing-run", analysis_run_id="run-none"),
                )
            assert "mapping_candidate_run_ownership" not in str(excinfo.value)
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0009_candidate_section_same_artifact_trigger(tmp_path: Path) -> None:
    """D-024 #1 / T-16: a cited section must belong to the candidate's
    artifact."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())
            _insert(connection, "mapping_candidate", _candidate_values())

        with database.engine.connect() as connection:
            # sec-o belongs to art-2; the candidate is on art-1: refused.
            with pytest.raises(IntegrityError, match="candidate_section_same_artifact"):
                _insert(
                    connection, "mapping_candidate_section", _citation_values(section_id="sec-o")
                )
            connection.rollback()
            # Same-artifact citation: accepted.
            _insert(connection, "mapping_candidate_section", _citation_values())
            connection.rollback()
            # A missing section falls through to the FK check.
            with pytest.raises(IntegrityError) as excinfo:
                _insert(
                    connection,
                    "mapping_candidate_section",
                    _citation_values(section_id="sec-none"),
                )
            assert "candidate_section_same_artifact" not in str(excinfo.value)
            connection.rollback()
    finally:
        database.dispose()


_CANDIDATE_OVERRIDES: tuple[tuple[str, object], ...] = (
    ("id", "cand-renamed"),
    ("artifact_id", "art-2"),
    ("analysis_run_id", "run-2"),
    ("source", "analyst_manual"),
    ("control_id", "ctl-2"),
    ("enhancement_id", "enh-1"),
    ("relationship_type", "CONFLICTS_WITH"),
    ("confidence", 0.5),
    ("reasoning_summary", "rewritten"),
    ("retrieval_method", "lexical_only"),
    ("created_at", _LATER),
)


@pytest.mark.parametrize(("column", "replacement"), _CANDIDATE_OVERRIDES)
def test_migration_0009_candidate_is_immutable(
    tmp_path: Path, column: str, replacement: object
) -> None:
    """COMPLIANCE_MODEL §4: candidates are immutable once created --
    re-analysis creates new rows, never edits. Every column is pinned,
    one per case."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())
            _insert(
                connection,
                "analysis_run",
                _run_values("run-2", artifact_id="art-2", created_at=_LATER),
            )
            _insert(connection, "mapping_candidate", _candidate_values())
        with database.engine.connect() as connection:
            with pytest.raises(IntegrityError, match="mapping_candidate_immutable"):
                connection.execute(
                    text(f"UPDATE mapping_candidate SET {column} = :value"),  # noqa: S608 - column names are the module's own pinned candidate column list
                    {"value": replacement},
                )
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0009_candidate_no_op_update_is_not_an_edit(tmp_path: Path) -> None:
    """The immutability trigger refuses CHANGES; a no-op UPDATE (writing a
    column's own value back) is not an edit and stays legal -- the same
    WHEN-changed discipline as the 0008 identity trigger."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())
            _insert(connection, "mapping_candidate", _candidate_values())
        with database.engine.connect() as connection:
            connection.execute(text("UPDATE mapping_candidate SET confidence = confidence"))
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0009_decision_is_append_only(tmp_path: Path) -> None:
    """D-005/D-024: decisions are insert-only -- every UPDATE and every
    DELETE is refused by the two single-event arms of the append-only
    rule, sharing one message."""
    database = _seed_at_head(tmp_path)
    try:
        with database.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values())
            _insert(connection, "mapping_candidate", _candidate_values())
            _insert(connection, "analyst_decision", _decision_values())

        with database.engine.connect() as connection:
            # The UPDATE arm...
            with pytest.raises(IntegrityError, match="analyst_decision_append_only"):
                connection.execute(text("UPDATE analyst_decision SET status = 'rejected'"))
            connection.rollback()
            with pytest.raises(IntegrityError, match="analyst_decision_append_only"):
                connection.execute(text("UPDATE analyst_decision SET notes = 'edited'"))
            connection.rollback()
            # ...and the DELETE arm.
            with pytest.raises(IntegrityError, match="analyst_decision_append_only"):
                connection.execute(text("DELETE FROM analyst_decision"))
            connection.rollback()
    finally:
        database.dispose()


def test_migration_0009_downgrades_cleanly(seeded_0007: Database) -> None:
    try:
        _upgrade_to(seeded_0007, "0009_mapping_candidates")
        # Rows exist in all three tables before the downgrade.
        with seeded_0007.engine.begin() as connection:
            _insert(connection, "analysis_run", _run_values("run-1", status="succeeded"))
            _insert(connection, "mapping_candidate", _candidate_values())
            _insert(connection, "mapping_candidate", _manual_candidate_values())
            _insert(connection, "mapping_candidate_section", _citation_values())
            _insert(connection, "mapping_candidate_section", _citation_values(section_id="sec-2"))
            _insert(connection, "analyst_decision", _decision_values())
            _insert(
                connection,
                "analyst_decision",
                _decision_values("dec-2", revision=2, status="needs_review"),
            )

        _downgrade_to(seeded_0007, "0008_analysis_runs")
        assert current_revision(seeded_0007) == "0008_analysis_runs"

        with seeded_0007.engine.connect() as connection:
            names = {
                row[0]
                for row in connection.execute(
                    text("SELECT name FROM sqlite_master WHERE type='table'")
                ).fetchall()
            }
            assert (
                not {"mapping_candidate", "mapping_candidate_section", "analyst_decision"} & names
            )
            triggers = {
                row[0]
                for row in connection.execute(
                    text("SELECT name FROM sqlite_master WHERE type='trigger'")
                ).fetchall()
            }
            assert (
                not {
                    "trg_mapping_candidate_framework_match",
                    "trg_mapping_candidate_enhancement_ownership",
                    "trg_mapping_candidate_run_ownership",
                    "trg_candidate_section_same_artifact",
                    "trg_mapping_candidate_immutable",
                    "trg_analyst_decision_append_only",
                    "trg_analyst_decision_append_only_delete",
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
                    "ix_mapping_candidate_artifact",
                    "ix_mapping_candidate_control",
                    "ix_mapping_candidate_enhancement",
                    "ix_mapping_candidate_run",
                    "ix_mapping_candidate_section_section",
                }
                & indexes
            )
            # The 0008 runs and the 0007 data are untouched.
            runs = connection.execute(text("SELECT COUNT(*) FROM analysis_run")).scalar_one()
            artifacts = connection.execute(text("SELECT COUNT(*) FROM artifact")).scalar_one()
            sections = connection.execute(
                text("SELECT COUNT(*) FROM artifact_section")
            ).scalar_one()
            controls = connection.execute(text("SELECT COUNT(*) FROM control")).scalar_one()
            enhancements = connection.execute(
                text("SELECT COUNT(*) FROM control_enhancement")
            ).scalar_one()
            assert (runs, artifacts, sections, controls, enhancements) == (1, 2, 4, 3, 2)
            assert connection.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            assert connection.execute(text("PRAGMA integrity_check")).scalar() == "ok"
    finally:
        seeded_0007.dispose()
