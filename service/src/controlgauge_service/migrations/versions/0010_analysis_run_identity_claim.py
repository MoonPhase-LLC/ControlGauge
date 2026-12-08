"""Analysis-run identity claim: permit the one-time NULL -> value identity
write at claim (S8-05; spec §7.1).

Migration 0008's `trg_analysis_run_identity_fixed` refuses ANY change to
the identity columns. That is correct for amendment (D-013: a
configuration change means a new run, never an edit) but it also refuses
the §7.1 claim itself: a run row is created with the model/embedding
identity columns NULL (they resolve at claim time, §4.8) and the claim's
single guarded UPDATE (`queued -> running` + identity, one transaction)
writes them for the first time. Live-probed against the landed 0008
trigger during S8-05: the claim write was refused as an identity edit.

This migration drops and recreates the trigger with a per-column WHEN
clause that distinguishes the ONE-TIME CLAIM from an AMENDMENT:

- claim (permitted exactly once): `OLD.col IS NULL AND NEW.col IS NOT
  NULL` -- the clause `(OLD.col IS NOT NULL AND NEW.col IS NOT OLD.col)`
  is false here, so the write goes through;
- amendment (still refused): any change of a NON-NULL value -- to a
  different value OR to NULL. `NEW.col IS NOT OLD.col` is SQLite's
  null-safe distinct test, so a same-value no-op update stays legal;
- `id` and `created_at` are NOT NULL: the clause degenerates to the
  original any-change refusal for them (a re-keyed run would orphan its
  history; the claim never touches them).

Triggers are DDL the ORM does not mirror, so `alembic check` is
unaffected (the 0006/0007 discipline; verified in
`test_migration_0010.py`). The downgrade restores the 0008 trigger
VERBATIM (refuses the claim again) -- the migration is fully reversible.

Revision ID: 0010_analysis_run_identity_claim
Revises: 0009_mapping_candidates
Create Date: 2026-12-02
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0010_analysis_run_identity_claim"
down_revision: str | None = "0009_mapping_candidates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: VERBATIM from `0008_analysis_runs.py` (`_ANALYSIS_RUN_IDENTITY_COLUMNS`)
#: -- the two definitions MUST stay in sync; `test_migration_0010.py`
#: pins the sync by diffing the imported 0008 tuple against this one.
#: D-013: after the run row exists, EVERYTHING except the five lifecycle
#: columns is identity (`id` included: re-keying a run would orphan its
#: history).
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


def _claimable_identity_trigger_sql() -> str:
    """The amended trigger: one WHEN clause per identity column --
    `(OLD.col IS NOT NULL AND NEW.col IS NOT OLD.col)` refuses every
    amendment of a non-NULL value (to a different value or to NULL) and
    passes the one-time NULL -> value claim plus same-value no-ops."""
    amended = " OR ".join(
        f"(OLD.{column} IS NOT NULL AND NEW.{column} IS NOT OLD.{column})"
        for column in _ANALYSIS_RUN_IDENTITY_COLUMNS
    )
    return (
        "CREATE TRIGGER trg_analysis_run_identity_fixed BEFORE UPDATE ON analysis_run "
        f"WHEN {amended} "
        "BEGIN SELECT RAISE(ABORT, 'analysis_run_identity_fixed'); END"
    )


def _legacy_identity_trigger_sql() -> str:
    """The 0008 trigger, VERBATIM (its `_identity_trigger_sql()` body):
    any change to any identity column is refused. Restored on downgrade so
    the pre-claim semantics are exactly what 0008 shipped."""
    changed = " OR ".join(
        f"NEW.{column} IS NOT OLD.{column}" for column in _ANALYSIS_RUN_IDENTITY_COLUMNS
    )
    return (
        "CREATE TRIGGER trg_analysis_run_identity_fixed BEFORE UPDATE ON analysis_run "
        f"WHEN {changed} "
        "BEGIN SELECT RAISE(ABORT, 'analysis_run_identity_fixed'); END"
    )


def upgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_analysis_run_identity_fixed")
    op.execute(_claimable_identity_trigger_sql())


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_analysis_run_identity_fixed")
    op.execute(_legacy_identity_trigger_sql())
