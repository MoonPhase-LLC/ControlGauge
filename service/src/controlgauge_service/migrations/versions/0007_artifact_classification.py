"""Artifact classification history + folded §11 tightening (Sprint 7, S7-02).

- `artifact_classification`: the append-only per-attempt history (PD-028).
  Every AI or analyst attempt is recorded -- succeeded or failed -- with
  its sanitized failure category; `artifact.classification` /
  `classification_source` (columns from Sprint 4) mirror the winning
  attempt and gain the CHECKs that pin them to the closed
  `ARTIFACT_TAXONOMY` vocabulary and the value/source pairing.
- Folded §11 item N2: `external_endpoint` gains the UNIQUE index over the
  duplicate rule's full scope (`backend`, `base_url`, `capabilities`) that
  backs the application-level duplicate 409 and closes its TOCTOU window.
- Folded §11 item N4: `model_source.catalog_model_id` gains the DB-level
  shape CHECK; the write-path validation stays (defense in depth).

SQLite cannot `ALTER TABLE ... ADD CHECK`, so `artifact` and `model_source`
are rebuilt in full (the `_recreate_model_file` precedent from 0006).
`artifact`'s rebuild parks `artifact_section` rows in a TEMP table first:
renaming `artifact` aside would rewrite the child's FK to follow the
renamed table (SQLite >= 3.26, FKs ON), so the new table is built under a
spare name and swapped in by rename -- the child's FK text still says
`artifact` and resolves to the new table (probed against sqlite 3.45.1:
rows verbatim, `foreign_key_check`/`integrity_check` clean, trigger
intact; `PRAGMA foreign_keys`, `defer_foreign_keys` and
`legacy_alter_table` are all ineffective inside the migration
transaction).

Fail-closed: the three pre-checks refuse to run -- naming counts, never
values -- if any existing row would violate a constraint this migration
adds. Nothing is silently rewritten.

Revision ID: 0007_artifact_classification
Revises: 0006_model_registry
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

from controlgauge_service.db.models import ARTIFACT_TAXONOMY, _in

revision: str = "0007_artifact_classification"
down_revision: str | None = "0006_model_registry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SOURCES = ("ai", "analyst")
_OUTCOMES = ("succeeded", "failed")
_VALIDATION_OUTCOMES = ("passed", "rejected")
_FAILURE_CATEGORIES = (
    "model_not_ready",
    "invalid_output",
    "request_timeout",
    "transport_error",
    "child_exited",
    "server_error",
    "auth_rejected",
    "input_too_long",
    "context_too_small",
)
_ORIGINS = ("local_import", "catalog_download", "url_import")

_TAXONOMY_LIST_SQL = ", ".join(repr(value) for value in ARTIFACT_TAXONOMY)

#: Fail-closed pre-checks (spec §2.2–§2.4): counts only, never values. The
#: taxonomy rides the single source of truth in `db/models.py`.
_ARTIFACT_VIOLATIONS_SQL = (
    "SELECT COUNT(*) FROM artifact WHERE "  # noqa: S608 - taxonomy list is a module constant from db/models.py
    "(classification IS NOT NULL AND classification NOT IN (" + _TAXONOMY_LIST_SQL + ")) "
    "OR (classification IS NOT NULL) <> (classification_source IS NOT NULL)"
)
_ENDPOINT_DUPLICATE_GROUPS_SQL = (
    "SELECT COUNT(*) FROM (SELECT backend, base_url, capabilities FROM external_endpoint "
    "GROUP BY backend, base_url, capabilities HAVING COUNT(*) > 1)"
)
_CATALOG_MODEL_ID_VIOLATIONS_SQL = (
    "SELECT COUNT(*) FROM model_source WHERE catalog_model_id IS NOT NULL AND NOT "
    "(length(catalog_model_id) <= 100 AND catalog_model_id GLOB '[a-z0-9][a-z0-9.-]*')"
)

#: The exact `0004_artifacts` `artifact` shape (15 columns), restated so the
#: upgrade and the downgrade copy through a fully specified table -- no
#: reflection of CHECK constraints, which SQLite's dialect does not reliably
#: provide (the `_model_file_0005_columns` lesson from 0006).
_ARTIFACT_COLUMNS = [
    sa.Column("id", sa.String(length=64), nullable=False),
    sa.Column("assessment_id", sa.String(length=64), nullable=False),
    sa.Column("filename", sa.String(length=255), nullable=False),
    sa.Column("sha256_hash", sa.String(length=64), nullable=False),
    sa.Column("size_bytes", sa.Integer(), nullable=False),
    sa.Column("format", sa.String(length=10), nullable=False),
    sa.Column("mime_type", sa.String(length=100), nullable=False),
    sa.Column("classification", sa.String(length=100), nullable=True),
    sa.Column("classification_source", sa.String(length=20), nullable=True),
    sa.Column("parse_status", sa.String(length=30), nullable=False),
    sa.Column("parse_detail", sa.String(length=50), nullable=True),
    sa.Column("parser_version", sa.String(length=50), nullable=True),
    sa.Column("section_count", sa.Integer(), nullable=False),
    sa.Column("uploaded_at", sa.DateTime(), nullable=False),
    sa.Column("parsed_at", sa.DateTime(), nullable=True),
]

_ARTIFACT_COPY_COLUMNS = (
    "id, assessment_id, filename, sha256_hash, size_bytes, format, mime_type, "
    "classification, classification_source, parse_status, parse_detail, parser_version, "
    "section_count, uploaded_at, parsed_at"
)

#: The identity columns `trg_artifact_identity_fixed` guards -- verbatim
#: `0004_artifacts._ARTIFACT_FIXED`; the trigger is recreated identically.
_ARTIFACT_FIXED_COLUMNS = (
    "id",
    "assessment_id",
    "filename",
    "sha256_hash",
    "size_bytes",
    "format",
)
_TRIGGER_SQL = (
    "CREATE TRIGGER trg_artifact_identity_fixed BEFORE UPDATE ON artifact "
    "WHEN "
    + " OR ".join(f"NEW.{column} IS NOT OLD.{column}" for column in _ARTIFACT_FIXED_COLUMNS)
    + " BEGIN SELECT RAISE(ABORT, 'artifact_identity_fixed'); END"
)

# The `artifact_section` park/restore (see `_recreate_artifact`): ALL five
# columns ride the TEMP table, not just the FK key.
_PARK_DROP_SQL = "DROP TABLE IF EXISTS temp.artifact_section_0007_backup"
_PARK_BACKUP_SQL = (
    "CREATE TEMP TABLE artifact_section_0007_backup AS "
    "SELECT id, artifact_id, sequence_index, content, locator FROM artifact_section"
)
_PARK_CLEAR_SQL = "DELETE FROM artifact_section"
_PARK_RESTORE_SQL = (
    "INSERT INTO artifact_section (id, artifact_id, sequence_index, content, locator) "
    "SELECT id, artifact_id, sequence_index, content, locator "
    "FROM artifact_section_0007_backup"
)


def _artifact_constraints(*, with_classification_checks: bool) -> list[Any]:
    """The `artifact` constraint set, built LAZILY: `op.f()` resolves through
    alembic's migration-context proxy, which exists only while a migration
    is running -- never at module import time."""
    checks: list[Any] = [
        sa.CheckConstraint(
            "classification_source IS NULL OR classification_source IN ('ai', 'analyst')",
            name=op.f("ck_artifact_classification_source_known"),
        ),
        sa.CheckConstraint(
            "format IN ('pdf', 'docx', 'txt', 'csv')", name=op.f("ck_artifact_format_known")
        ),
        sa.CheckConstraint(
            "parse_status IN ('pending', 'parsing', 'parsed', 'partial', 'empty', "
            "'unsupported_format', 'failed')",
            name=op.f("ck_artifact_parse_status_known"),
        ),
        sa.CheckConstraint("length(filename) <= 255", name=op.f("ck_artifact_filename_max_length")),
        sa.CheckConstraint("length(sha256_hash) = 64", name=op.f("ck_artifact_sha256_length")),
        sa.CheckConstraint(
            "length(trim(filename)) > 0", name=op.f("ck_artifact_filename_not_blank")
        ),
        sa.CheckConstraint(
            "section_count >= 0", name=op.f("ck_artifact_section_count_not_negative")
        ),
        sa.CheckConstraint("size_bytes >= 0", name=op.f("ck_artifact_size_not_negative")),
    ]
    if with_classification_checks:
        checks.append(
            sa.CheckConstraint(
                "classification IS NULL OR " + _in("classification", ARTIFACT_TAXONOMY),
                name=op.f("ck_artifact_classification_known"),
            )
        )
        checks.append(
            sa.CheckConstraint(
                "(classification IS NULL AND classification_source IS NULL) OR "
                "(classification IS NOT NULL AND classification_source IS NOT NULL)",
                name=op.f("ck_artifact_classification_pairing"),
            )
        )
    return [
        *checks,
        sa.ForeignKeyConstraint(
            ["assessment_id"],
            ["assessment.id"],
            name=op.f("fk_artifact_assessment_id_assessment"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_artifact")),
        sa.UniqueConstraint(
            "assessment_id", "sha256_hash", name=op.f("uq_artifact_assessment_id_sha256_hash")
        ),
    ]


def _recreate_artifact(*, with_classification_checks: bool) -> None:
    """Rebuild `artifact` in the target shape (SQLite cannot ADD or DROP a
    CHECK constraint). See the module docstring for why the rebuild parks
    `artifact_section` and swaps the new table in by rename."""
    connection = op.get_bind()
    connection.execute(sa.text(_PARK_DROP_SQL))
    connection.execute(sa.text(_PARK_BACKUP_SQL))
    connection.execute(sa.text(_PARK_CLEAR_SQL))
    # The trigger belongs to `artifact`; dropped so the rebuilt table starts
    # clean and is recreated identically afterwards.
    op.execute("DROP TRIGGER IF EXISTS trg_artifact_identity_fixed")
    # Index and trigger names are global in SQLite, so the new table is
    # created under a spare name WITHOUT them; they are created after the
    # original (and its indexes) is gone. (`columns`/`constraints` re-type
    # the module constants to `list[Any]` -- the 0006 `create_table` idiom.)
    columns: list[Any] = list(_ARTIFACT_COLUMNS)
    constraints: list[Any] = _artifact_constraints(
        with_classification_checks=with_classification_checks
    )
    op.create_table("artifact_0007_new", *columns, *constraints)
    op.execute(
        f"INSERT INTO artifact_0007_new ({_ARTIFACT_COPY_COLUMNS}) "  # noqa: S608 - column list is a module constant
        f"SELECT {_ARTIFACT_COPY_COLUMNS} FROM artifact"
    )
    op.drop_table("artifact")
    op.rename_table("artifact_0007_new", "artifact")
    op.create_index("ix_artifact_assessment_id", "artifact", ["assessment_id"], unique=False)
    op.create_index("ix_artifact_parse_status", "artifact", ["parse_status"], unique=False)
    op.execute(_TRIGGER_SQL)
    connection.execute(sa.text(_PARK_RESTORE_SQL))
    connection.execute(sa.text(_PARK_DROP_SQL))


def _classification_constraints() -> list[Any]:
    """The `artifact_classification` CHECK set, built lazily (see
    `_artifact_constraints`)."""
    return [
        sa.CheckConstraint(
            _in("source", _SOURCES), name=op.f("ck_artifact_classification_acs_source_known")
        ),
        sa.CheckConstraint(
            _in("outcome", _OUTCOMES), name=op.f("ck_artifact_classification_acs_outcome_known")
        ),
        sa.CheckConstraint(
            "(outcome = 'succeeded' AND " + _in("label", ARTIFACT_TAXONOMY) + ") "
            "OR (outcome = 'failed' AND label IS NULL)",
            name=op.f("ck_artifact_classification_acs_label_pairing"),
        ),
        sa.CheckConstraint(
            "(outcome = 'succeeded' AND failure_category IS NULL) OR "
            "(outcome = 'failed' AND failure_category IS NOT NULL)",
            name=op.f("ck_artifact_classification_acs_failure_pairing"),
        ),
        sa.CheckConstraint(
            "(source = 'ai' AND model_provider IS NOT NULL AND model_id IS NOT NULL "
            "AND model_display_name IS NOT NULL AND prompt_template_version IS NOT NULL) OR "
            "(source = 'analyst' AND model_provider IS NULL AND model_id IS NULL "
            "AND model_display_name IS NULL AND model_version IS NULL AND "
            "model_digest IS NULL AND prompt_template_version IS NULL AND "
            "validation_outcome IS NULL)",
            name=op.f("ck_artifact_classification_acs_model_fields"),
        ),
        sa.CheckConstraint(
            "validation_outcome IS NULL OR " + _in("validation_outcome", _VALIDATION_OUTCOMES),
            name=op.f("ck_artifact_classification_acs_validation_known"),
        ),
        sa.CheckConstraint(
            "failure_category IS NULL OR " + _in("failure_category", _FAILURE_CATEGORIES),
            name=op.f("ck_artifact_classification_acs_failure_category_known"),
        ),
        sa.CheckConstraint(
            "attempt >= 1", name=op.f("ck_artifact_classification_acs_attempt_positive")
        ),
        sa.CheckConstraint(
            "input_chars >= 0",
            name=op.f("ck_artifact_classification_acs_input_chars_non_negative"),
        ),
        sa.CheckConstraint(
            "evidence_json IS NULL OR length(evidence_json) <= 64000",
            name=op.f("ck_artifact_classification_acs_evidence_bounded"),
        ),
    ]


_MODEL_SOURCE_COLUMNS = [
    sa.Column("id", sa.String(length=64), nullable=False),
    sa.Column("model_file_id", sa.String(length=64), nullable=False),
    sa.Column("origin", sa.String(length=32), nullable=False),
    sa.Column("catalog_model_id", sa.String(length=100), nullable=True),
    sa.Column("source_url", sa.Text(), nullable=True),
    sa.Column("revision", sa.String(length=40), nullable=True),
    sa.Column("license_notice", sa.String(length=2000), nullable=True),
    sa.Column("files_json", sa.Text(), nullable=False, server_default="[]"),
    sa.Column("created_at", sa.DateTime(), nullable=False),
    sa.Column("updated_at", sa.DateTime(), nullable=False),
]

_MODEL_SOURCE_COPY_COLUMNS = (
    "id, model_file_id, origin, catalog_model_id, source_url, revision, license_notice, "
    "files_json, created_at, updated_at"
)


def _model_source_constraints(*, with_catalog_id_check: bool) -> list[Any]:
    """The `model_source` constraint set (0006 shape, plus the folded §11 N4
    CHECK when selected), built lazily."""
    constraints: list[Any] = [
        sa.CheckConstraint(_in("origin", _ORIGINS), name=op.f("ck_model_source_origin_known")),
        sa.ForeignKeyConstraint(
            ["model_file_id"],
            ["model_file.id"],
            name=op.f("fk_model_source_model_file_id_model_file"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_source")),
        sa.UniqueConstraint("model_file_id", name=op.f("uq_model_source_model_file_id")),
    ]
    if with_catalog_id_check:
        constraints.append(
            sa.CheckConstraint(
                "catalog_model_id IS NULL OR (length(catalog_model_id) <= 100 "
                "AND catalog_model_id GLOB '[a-z0-9][a-z0-9.-]*')",
                name=op.f("ck_model_source_catalog_model_id_shape"),
            )
        )
    return constraints


def _recreate_model_source(*, with_catalog_id_check: bool) -> None:
    """Rebuild `model_source` (the 0006 `_recreate_model_file` pattern): the
    table has no children, so the plain rename-aside recipe is safe. The
    catalog-model-id index is recreated after the renamed original (and its
    index) is dropped -- index names are global."""
    op.rename_table("model_source", "model_source_0007_old")
    columns: list[Any] = list(_MODEL_SOURCE_COLUMNS)
    constraints: list[Any] = _model_source_constraints(with_catalog_id_check=with_catalog_id_check)
    op.create_table("model_source", *columns, *constraints)
    op.execute(
        f"INSERT INTO model_source ({_MODEL_SOURCE_COPY_COLUMNS}) "  # noqa: S608 - column list is a module constant
        f"SELECT {_MODEL_SOURCE_COPY_COLUMNS} FROM model_source_0007_old"
    )
    op.drop_table("model_source_0007_old")
    op.create_index(
        op.f("ix_model_source_catalog_model_id"),
        "model_source",
        ["catalog_model_id"],
        unique=False,
    )


def upgrade() -> None:
    connection = op.get_bind()
    # Fail closed, before any DDL: the migration never silently rewrites
    # data to satisfy its new constraints. A refusal leaves the transaction
    # (and the revision) at 0006.
    violations = connection.execute(sa.text(_ARTIFACT_VIOLATIONS_SQL)).scalar_one()
    if violations:
        raise RuntimeError(
            f"migration 0007 refused: {violations} artifact row(s) violate the "
            "classification constraints this migration adds; nothing was changed"
        )
    duplicate_groups = connection.execute(sa.text(_ENDPOINT_DUPLICATE_GROUPS_SQL)).scalar_one()
    if duplicate_groups:
        raise RuntimeError(
            f"migration 0007 refused: {duplicate_groups} duplicate external_endpoint "
            "registration group(s) exist; resolve them before upgrading; nothing was changed"
        )
    bad_catalog_ids = connection.execute(sa.text(_CATALOG_MODEL_ID_VIOLATIONS_SQL)).scalar_one()
    if bad_catalog_ids:
        raise RuntimeError(
            f"migration 0007 refused: {bad_catalog_ids} model_source row(s) have a "
            "non-conforming catalog_model_id; nothing was changed"
        )

    # 1. `artifact`: the two classification CHECKs (rebuild; parks
    # `artifact_section`).
    _recreate_artifact(with_classification_checks=True)

    # 2. `artifact_classification`: the append-only attempt history.
    op.create_table(
        "artifact_classification",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("artifact_id", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("outcome", sa.String(length=20), nullable=False),
        sa.Column("label", sa.String(length=20), nullable=True),
        sa.Column("rationale", sa.String(length=500), nullable=True),
        sa.Column("evidence_json", sa.Text(), nullable=True),
        sa.Column("model_provider", sa.String(length=32), nullable=True),
        sa.Column("model_id", sa.String(length=64), nullable=True),
        sa.Column("model_display_name", sa.String(length=255), nullable=True),
        sa.Column("model_version", sa.String(length=64), nullable=True),
        sa.Column("model_digest", sa.String(length=64), nullable=True),
        sa.Column("prompt_template_version", sa.String(length=20), nullable=True),
        sa.Column("input_chars", sa.Integer(), nullable=False),
        sa.Column("validation_outcome", sa.String(length=20), nullable=True),
        sa.Column("failure_category", sa.String(length=50), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        *_classification_constraints(),
        sa.ForeignKeyConstraint(
            ["artifact_id"],
            ["artifact.id"],
            name=op.f("fk_artifact_classification_artifact_id_artifact"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_artifact_classification")),
        sa.UniqueConstraint(
            "artifact_id", "attempt", name=op.f("uq_artifact_classification_artifact_id_attempt")
        ),
    )
    op.create_index(
        op.f("ix_artifact_classification_artifact_id"),
        "artifact_classification",
        ["artifact_id"],
        unique=False,
    )

    # 3. Folded §11 item N2: the endpoint duplicate TOCTOU backstop. The
    # UNIQUE index covers the duplicate rule's FULL scope --
    # (backend, base_url, capabilities), the same triple the application's
    # 409 pre-probe checks -- so the backstop enforces exactly the rule it
    # backs: one registration per capability set per server, never two
    # identical ones. (The spec's base_url-only sketch would also refuse
    # the legal second registration of a different capability set, which
    # §2.3's own "the application-level duplicate check stays" forbids.)
    op.create_index(
        "uq_external_endpoint_backend_base_url_capabilities",
        "external_endpoint",
        ["backend", "base_url", "capabilities"],
        unique=True,
    )

    # 4. Folded §11 item N4: the catalog_model_id shape CHECK (rebuild).
    _recreate_model_source(with_catalog_id_check=True)


def downgrade() -> None:
    # Exact inverse. `artifact_classification` is dropped before the
    # `artifact` rebuild (a child-table drop never violates FKs, so its rows
    # need no parking); classification VALUES on `artifact` ride through the
    # rebuild verbatim -- the columns predate this migration and are never
    # deleted (spec §2.5).
    op.drop_index(
        "uq_external_endpoint_backend_base_url_capabilities", table_name="external_endpoint"
    )
    op.drop_table("artifact_classification")
    _recreate_model_source(with_catalog_id_check=False)
    _recreate_artifact(with_classification_checks=False)
