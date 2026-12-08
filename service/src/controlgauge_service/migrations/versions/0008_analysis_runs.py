"""Analysis runs: the Sprint 8 run substrate + the D-023 index store (S8-02).

Pure additions -- no existing table is rebuilt, no pre-check is needed
(`docs/planning/S8_SPEC.md` §3):

- `analysis_run`: one evidence-to-control analysis execution over one
  artifact. `status` is the D-020 coordinator state; `stop_reason` is the
  sanitized reason a run stopped without success, set iff the status is
  outside `queued`/`running`/`succeeded`; `superseded_by_analysis_run_id`
  is the explicit D-021 supersession pointer (nullable self-reference,
  ON DELETE RESTRICT). Generation-model and embedding-model identities are
  recorded SEPARATELY (D-023) as plain identity strings with no FKs to the
  model tables -- provenance must survive model-management deletes (the
  0007 classification precedent). `framework_id`/`catalog_release_id` are
  plain columns too: the run's framework cross-check invariant is a
  service-layer rule (spec §3.1), not a foreign key.
- `analysis_run_section_result`: one row per intended section, snapshotted
  `pending` at run creation (D-025). UNIQUE (run, section) makes duplicate
  section results a database-level refusal (D8).
- `analysis_run_section_target`: the per-section supplied-candidate set,
  persisted BEFORE any LLM call -- the auditable ground truth for
  out-of-set rejection (A3) and D-019's per-target analysis-incomplete
  signal. NULL `enhancement_id` is a control-only target; two partial
  UNIQUE indexes give the control-only and enhancement identities
  disjoint, NULL-correct uniqueness (SQLite treats NULLs as distinct).
- `embedding_vector`: the D-023 embedding-index cache, keyed by the
  embedding-configuration digest. Vectors from different configurations
  are never compared -- a digest mismatch means rebuild (and purge of the
  other digests' rows), fail-closed, no degraded mode.

Triggers bind every writer (the 0003/0004 immutability precedent; RAISE
messages name the rule, never row content, T-10): run identity is fixed
after creation (D-013 -- a configuration change means a new run, never an
edit), the supersession pointer is set-once and never self-referential,
and a section result / supplied target must belong to the run's artifact
(D-024 #6 / D-025 same-artifact ownership).

Revision ID: 0008_analysis_runs
Revises: 0007_artifact_classification
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

from controlgauge_service.db.models import (
    ANALYSIS_FAILURE_CATEGORIES,
    ANALYSIS_RUN_STATUSES,
    ANALYSIS_STOP_REASONS,
    EMBEDDING_SUBJECT_KINDS,
    SECTION_OUTCOMES,
    _in,
)

revision: str = "0008_analysis_runs"
down_revision: str | None = "0007_artifact_classification"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The statuses that never carry a stop reason (spec §3.1 pairing rule:
#: `stop_reason IS NULL` iff the run has not stopped short of success).
#: A structural subset of `ANALYSIS_RUN_STATUSES`, whose full domain has
#: its own CHECK.
_OPEN_RUN_STATUSES = ("queued", "running", "succeeded")
_OPEN_LIST_SQL = ", ".join(repr(value) for value in _OPEN_RUN_STATUSES)


def _analysis_run_constraints() -> list[Any]:
    """The `analysis_run` constraint set, built LAZILY: `op.f()` resolves
    through alembic's migration-context proxy, which exists only while a
    migration is running -- never at module import time."""
    return [
        sa.CheckConstraint(
            _in("status", ANALYSIS_RUN_STATUSES),
            name=op.f("ck_analysis_run_analysis_run_status_known"),
        ),
        sa.CheckConstraint(
            "stop_reason IS NULL OR " + _in("stop_reason", ANALYSIS_STOP_REASONS),
            name=op.f("ck_analysis_run_analysis_run_stop_reason_known"),
        ),
        sa.CheckConstraint(
            f"(stop_reason IS NULL AND status IN ({_OPEN_LIST_SQL})) OR "
            f"(stop_reason IS NOT NULL AND status NOT IN ({_OPEN_LIST_SQL}))",
            name=op.f("ck_analysis_run_analysis_run_stop_reason_pairing"),
        ),
        sa.CheckConstraint(
            "embedding_dimensions IS NULL OR embedding_dimensions > 0",
            name=op.f("ck_analysis_run_embedding_dimensions_positive"),
        ),
        sa.CheckConstraint(
            "retrieval_top_n >= 1", name=op.f("ck_analysis_run_analysis_run_top_n_positive")
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id"],
            ["artifact.id"],
            name=op.f("fk_analysis_run_artifact_id_artifact"),
            ondelete="RESTRICT",
        ),
        # The D-021 supersession pointer: set-once, never self-referential
        # (trigger level), RESTRICT so deleting a replacement is refused
        # while the pointer exists.
        sa.ForeignKeyConstraint(
            ["superseded_by_analysis_run_id"],
            ["analysis_run.id"],
            name=op.f("fk_analysis_run_superseded_by_analysis_run_id_analysis_run"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analysis_run")),
    ]


def _section_result_constraints() -> list[Any]:
    """The `analysis_run_section_result` constraint set, built lazily."""
    return [
        sa.CheckConstraint(
            _in("outcome", SECTION_OUTCOMES),
            name=op.f("ck_analysis_run_section_result_section_outcome_known"),
        ),
        sa.CheckConstraint(
            "failure_category IS NULL OR " + _in("failure_category", ANALYSIS_FAILURE_CATEGORIES),
            name=op.f("ck_analysis_run_section_result_section_failure_category_known"),
        ),
        sa.CheckConstraint(
            "(outcome = 'failed' AND failure_category IS NOT NULL) OR "
            "(outcome <> 'failed' AND failure_category IS NULL)",
            name=op.f("ck_analysis_run_section_result_section_failure_pairing"),
        ),
        sa.CheckConstraint(
            "attempt_count >= 0",
            name=op.f("ck_analysis_run_section_result_section_attempt_count_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["analysis_run_id"],
            ["analysis_run.id"],
            name=op.f("fk_analysis_run_section_result_analysis_run_id_analysis_run"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["artifact_section_id"],
            ["artifact_section.id"],
            name=op.f("fk_analysis_run_section_result_artifact_section_id_artifact_section"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analysis_run_section_result")),
        sa.UniqueConstraint(
            "analysis_run_id",
            "artifact_section_id",
            name=op.f("uq_section_result_run_section"),
        ),
    ]


def _section_target_constraints() -> list[Any]:
    """The `analysis_run_section_target` constraint set, built lazily. The
    control-only / enhancement uniqueness is NOT a table constraint: it
    needs SQLite partial indexes (WHERE clauses), created after the table."""
    return [
        sa.ForeignKeyConstraint(
            ["analysis_run_id"],
            ["analysis_run.id"],
            name=op.f("fk_analysis_run_section_target_analysis_run_id_analysis_run"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["artifact_section_id"],
            ["artifact_section.id"],
            name=op.f("fk_analysis_run_section_target_artifact_section_id_artifact_section"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["control_id"],
            ["control.id"],
            name=op.f("fk_analysis_run_section_target_control_id_control"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["enhancement_id"],
            ["control_enhancement.id"],
            name=op.f("fk_analysis_run_section_target_enhancement_id_control_enhancement"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analysis_run_section_target")),
    ]


def _embedding_vector_constraints() -> list[Any]:
    """The `embedding_vector` constraint set, built lazily. The subject is
    polymorphic (`control`/`enhancement`/`section` ids), so `subject_id`
    is a plain column and the release pairing is a CHECK, not FKs."""
    return [
        sa.CheckConstraint(
            _in("subject_kind", EMBEDDING_SUBJECT_KINDS),
            name=op.f("ck_embedding_vector_embedding_vector_kind_known"),
        ),
        sa.CheckConstraint(
            "dimension > 0", name=op.f("ck_embedding_vector_embedding_vector_dimension_positive")
        ),
        sa.CheckConstraint(
            "(subject_kind IN ('control', 'enhancement') AND catalog_release_id IS NOT NULL) OR "
            "(subject_kind = 'section' AND catalog_release_id IS NULL)",
            name=op.f("ck_embedding_vector_embedding_vector_release_pairing"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_embedding_vector")),
        sa.UniqueConstraint(
            "config_digest",
            "subject_kind",
            "subject_id",
            name=op.f("uq_embedding_vector_subject"),
        ),
    ]


#: D-013: after the run row exists, EVERYTHING except the five lifecycle
#: columns is immutable -- a configuration change means a new run, never
#: an edit. (`id` included: re-keying a run would orphan its history.)
_ANALYSIS_RUN_IDENTITY_COLUMNS = (
    "id",
    "artifact_id",
    "model_provider",
    "model_id",
    "model_display_name",
    "model_version",
    "model_digest",
    "embedding_model_provider",
    "embedding_model_id",
    "embedding_model_display_name",
    "embedding_model_version",
    "embedding_model_digest",
    "embedding_dimensions",
    "embedding_normalization",
    "embedding_similarity_metric",
    "embedding_config_version",
    "framework_id",
    "catalog_release_id",
    "framework_version",
    "parser_version",
    "chunker_version",
    "retrieval_top_n",
    "retrieval_config_version",
    "prompt_template_version",
    "inference_settings",
    "created_at",
)


def _identity_trigger_sql() -> str:
    changed = " OR ".join(
        f"NEW.{column} IS NOT OLD.{column}" for column in _ANALYSIS_RUN_IDENTITY_COLUMNS
    )
    return (
        "CREATE TRIGGER trg_analysis_run_identity_fixed BEFORE UPDATE ON analysis_run "
        f"WHEN {changed} "
        "BEGIN SELECT RAISE(ABORT, 'analysis_run_identity_fixed'); END"
    )


#: D-021/D-025: the supersession pointer is set once -- changing a
#: non-NULL pointer to anything else (including NULL) is refused, and a
#: run can never supersede itself. (Cycles and cross-artifact cases are
#: transactional service rules, spec §7.4; the trigger pins the
#: trigger-level refusals.)
_SUPERSESSION_TRIGGER_SQL = (
    "CREATE TRIGGER trg_analysis_run_supersession BEFORE UPDATE ON analysis_run "
    "WHEN (OLD.superseded_by_analysis_run_id IS NOT NULL AND "
    "NEW.superseded_by_analysis_run_id IS NOT OLD.superseded_by_analysis_run_id) OR "
    "(NEW.superseded_by_analysis_run_id IS NOT NULL AND "
    "NEW.superseded_by_analysis_run_id = NEW.id) "
    "BEGIN SELECT RAISE(ABORT, 'analysis_run_supersession_fixed'); END"
)


def _same_artifact_trigger_sql(table: str, message: str) -> str:
    """D-024 #6 / D-025: the section of a section-result or supplied-target
    row must belong to the run's artifact -- not expressible as a plain FK
    (different chains). The trigger fires only when BOTH rows exist and
    the artifacts differ, so missing rows fall through to the FK check
    and report the accurate foreign-key failure. The spec's trigger names
    (`trg_section_result_same_artifact` / `trg_section_target_same_artifact`)
    are shorter than the table names; both are passed explicitly."""
    return (
        f"CREATE TRIGGER trg_{table}_same_artifact BEFORE INSERT ON analysis_run_{table} "  # noqa: S608 - table/message are module-local literals
        "WHEN EXISTS ("
        "SELECT 1 FROM analysis_run AS run, artifact_section AS section "
        "WHERE run.id = NEW.analysis_run_id AND section.id = NEW.artifact_section_id "
        "AND section.artifact_id <> run.artifact_id) "
        f"BEGIN SELECT RAISE(ABORT, '{message}'); END"
    )


def upgrade() -> None:
    # 1. The run substrate. Identity columns are immutable from creation
    # (trigger); the five lifecycle columns carry every later transition.
    op.create_table(
        "analysis_run",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("artifact_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("stop_reason", sa.String(length=50), nullable=True),
        sa.Column("superseded_by_analysis_run_id", sa.String(length=64), nullable=True),
        sa.Column("model_provider", sa.String(length=32), nullable=True),
        sa.Column("model_id", sa.String(length=64), nullable=True),
        sa.Column("model_display_name", sa.String(length=255), nullable=True),
        sa.Column("model_version", sa.String(length=64), nullable=True),
        sa.Column("model_digest", sa.String(length=64), nullable=True),
        sa.Column("embedding_model_provider", sa.String(length=32), nullable=True),
        sa.Column("embedding_model_id", sa.String(length=64), nullable=True),
        sa.Column("embedding_model_display_name", sa.String(length=255), nullable=True),
        sa.Column("embedding_model_version", sa.String(length=64), nullable=True),
        sa.Column("embedding_model_digest", sa.String(length=64), nullable=True),
        sa.Column("embedding_dimensions", sa.Integer(), nullable=True),
        sa.Column("embedding_normalization", sa.String(length=20), nullable=True),
        sa.Column("embedding_similarity_metric", sa.String(length=20), nullable=True),
        sa.Column("embedding_config_version", sa.String(length=64), nullable=True),
        sa.Column("framework_id", sa.String(length=64), nullable=False),
        sa.Column("catalog_release_id", sa.String(length=64), nullable=False),
        sa.Column("framework_version", sa.String(length=100), nullable=False),
        sa.Column("parser_version", sa.String(length=50), nullable=True),
        sa.Column("chunker_version", sa.String(length=50), nullable=False),
        sa.Column("retrieval_top_n", sa.Integer(), nullable=False),
        sa.Column("retrieval_config_version", sa.String(length=20), nullable=False),
        sa.Column("prompt_template_version", sa.String(length=20), nullable=False),
        sa.Column("inference_settings", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        *_analysis_run_constraints(),
    )
    op.create_index(
        op.f("ix_analysis_run_artifact_id"), "analysis_run", ["artifact_id"], unique=False
    )
    op.create_index(
        op.f("ix_analysis_run_status_created"),
        "analysis_run",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_analysis_run_superseded_by"),
        "analysis_run",
        ["superseded_by_analysis_run_id"],
        unique=False,
    )
    op.execute(_identity_trigger_sql())
    op.execute(_SUPERSESSION_TRIGGER_SQL)

    # 2. The intended-section snapshot (D-025): one row per section at run
    # creation; duplicate (run, section) rows are a database refusal (D8).
    op.create_table(
        "analysis_run_section_result",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=64), nullable=False),
        sa.Column("artifact_section_id", sa.String(length=64), nullable=False),
        sa.Column("outcome", sa.String(length=30), nullable=False),
        sa.Column("failure_category", sa.String(length=50), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        *_section_result_constraints(),
    )
    op.create_index(
        op.f("ix_section_result_section"),
        "analysis_run_section_result",
        ["artifact_section_id"],
        unique=False,
    )
    op.execute(_same_artifact_trigger_sql("section_result", "section_result_same_artifact"))

    # 3. The per-section supplied-candidate set (spec §3.3), persisted
    # BEFORE any LLM call. The two partial UNIQUE indexes are the
    # NULL-correct uniqueness: SQLite treats NULLs as distinct, so a plain
    # UNIQUE over (run, section, control, enhancement) would never bind
    # control-only rows.
    op.create_table(
        "analysis_run_section_target",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=64), nullable=False),
        sa.Column("artifact_section_id", sa.String(length=64), nullable=False),
        sa.Column("control_id", sa.String(length=64), nullable=False),
        sa.Column("enhancement_id", sa.String(length=64), nullable=True),
        sa.Column("supplied_order", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        *_section_target_constraints(),
    )
    op.create_index(
        op.f("ix_section_target_run_section"),
        "analysis_run_section_target",
        ["analysis_run_id", "artifact_section_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_section_target_control"),
        "analysis_run_section_target",
        ["control_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_section_target_enhancement"),
        "analysis_run_section_target",
        ["enhancement_id"],
        unique=False,
    )
    op.create_index(
        "uq_section_target_control_only",
        "analysis_run_section_target",
        ["analysis_run_id", "artifact_section_id", "control_id"],
        unique=True,
        sqlite_where=sa.text("enhancement_id IS NULL"),
    )
    op.create_index(
        "uq_section_target_enhancement",
        "analysis_run_section_target",
        ["analysis_run_id", "artifact_section_id", "enhancement_id"],
        unique=True,
        sqlite_where=sa.text("enhancement_id IS NOT NULL"),
    )
    op.execute(_same_artifact_trigger_sql("section_target", "section_target_same_artifact"))

    # 4. The D-023 embedding-index cache: keyed by configuration digest,
    # polymorphic subject, never compared across configurations.
    op.create_table(
        "embedding_vector",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("config_digest", sa.String(length=64), nullable=False),
        sa.Column("subject_kind", sa.String(length=12), nullable=False),
        sa.Column("subject_id", sa.String(length=64), nullable=False),
        sa.Column("catalog_release_id", sa.String(length=64), nullable=True),
        sa.Column("dimension", sa.Integer(), nullable=False),
        sa.Column("vector", sa.LargeBinary(), nullable=False),
        sa.Column("embedded_at", sa.DateTime(), nullable=False),
        *_embedding_vector_constraints(),
    )
    op.create_index(
        op.f("ix_embedding_vector_digest"), "embedding_vector", ["config_digest"], unique=False
    )


def downgrade() -> None:
    # Exact inverse, children first (RESTRICT FKs make dropping a parent
    # with child rows a foreign-key failure). Triggers are dropped
    # explicitly (dropping a table also drops its triggers; the explicit
    # drops keep the inverse readable and order-safe). Only the four new
    # tables are touched -- no existing table is rebuilt.
    op.execute("DROP TRIGGER IF EXISTS trg_section_target_same_artifact")
    op.execute("DROP TRIGGER IF EXISTS trg_section_result_same_artifact")
    op.execute("DROP TRIGGER IF EXISTS trg_analysis_run_supersession")
    op.execute("DROP TRIGGER IF EXISTS trg_analysis_run_identity_fixed")
    op.drop_table("embedding_vector")
    op.drop_table("analysis_run_section_target")
    op.drop_table("analysis_run_section_result")
    # The supersession self-reference must be cleared before the drop:
    # DROP TABLE's implicit DELETE verifies immediate FKs per deleted row,
    # so a run superseded by a later-rowid run could fail the drop on row
    # order alone. The pointer dies with the table either way.
    op.execute("UPDATE analysis_run SET superseded_by_analysis_run_id = NULL")
    op.drop_table("analysis_run")
