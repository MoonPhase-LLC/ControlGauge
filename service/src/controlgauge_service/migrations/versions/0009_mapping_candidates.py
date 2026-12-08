"""Mapping candidates: the Sprint 8 evidence-to-control output tables
(S8-03).

Pure additions -- no existing table is rebuilt, no pre-check is needed
(`docs/planning/S8_SPEC.md` §3.5):

- `mapping_candidate`: one evidence-to-control mapping awaiting analyst
  review. AI output is never authoritative (T-20): `confidence` is an
  untrusted, model-reported, display-only signal. Provenance is enforced
  by the D-015 source-pairing CHECK: an `ai` row MUST carry its analysis
  run, a confidence bounded to [0.0, 1.0] and a retrieval method; an
  `analyst_manual` row MUST carry all three as NULL. The relationship and
  retrieval-method vocabularies are closed (single-sourced as
  `RELATIONSHIP_TYPES`/`RETRIEVAL_METHODS` in `db/models.py`, imported
  here, by the S8-05 validator and by the TS constant mirror).
- `mapping_candidate_section`: one evidence citation behind one
  candidate. The composite primary key over (candidate, section) is the
  D-024 #6 citation uniqueness (the spec allows "composite PK or unique
  index" -- the PK form gives the same refusal set and the join table
  needs a primary key for the ORM). Reverse lookups by cited section use
  their own index.
- `analyst_decision`: the append-only D-024 decision history. The
  per-candidate `revision` is the authoritative ordering key (current
  status = max-revision row, never max-`decided_at`); UNIQUE (candidate,
  revision) is the database backstop behind the `expected_revision`
  optimistic-concurrency write path; `decided_by` carries the fixed
  UNVERIFIED `LOCAL_ANALYST_ID` placeholder.

Triggers bind every writer (the 0008/0003 immutability precedent; RAISE
messages name the rule, never row content, T-10). The cross-chain
D-024 invariants are not expressible as plain FKs (different chains), so
they are BEFORE INSERT triggers in the 0008 same-artifact style: the
EXISTS guard fires only when BOTH rows exist and the invariant is
violated, so a missing referenced row falls through to the FK check and
reports the accurate foreign-key failure:

- `trg_mapping_candidate_framework_match`: the target control's
  framework must equal the framework of the assessment owning the
  candidate's artifact (D-024 #3, the second-framework future-proofing
  rule). The enhancement case is covered transitively: the ownership
  trigger below forces an enhancement's parent control to equal
  `control_id`, whose framework this trigger checks.
- `trg_mapping_candidate_enhancement_ownership`: an enhancement target
  must belong to `control_id` in the same catalog release (D-024 #4).
- `trg_mapping_candidate_run_ownership`: for `source='ai'`, the run must
  have analyzed the candidate's own artifact (D-024 #2).
- `trg_candidate_section_same_artifact`: a cited section must belong to
  the candidate's artifact (D-024 #1, T-16's concrete mechanism).
- `trg_mapping_candidate_immutable`: candidates are immutable once
  created (COMPLIANCE_MODEL §4) -- re-analysis creates new rows, never
  edits.
- `trg_analyst_decision_append_only`: decisions are insert-only
  (D-005/D-024). SQLite triggers are single-event (no `UPDATE OR DELETE`
  grammar), so the rule is TWO trigger objects sharing one message: the
  UPDATE arm carries the spec's name; the DELETE arm is the
  grammar-necessitated companion.

The service layer re-checks the same invariants inside its write
transactions (defense in depth and better error UX -- the 0007 N2
pattern: app-level first line, DB backstop).

Revision ID: 0009_mapping_candidates
Revises: 0008_analysis_runs
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

from controlgauge_service.db.models import (
    DECISION_NOTES_MAX,
    DECISION_STATUSES,
    MAPPING_SOURCES,
    REASONING_SUMMARY_MAX,
    RELATIONSHIP_TYPES,
    RETRIEVAL_METHODS,
    _in,
)

revision: str = "0009_mapping_candidates"
down_revision: str | None = "0008_analysis_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _mapping_candidate_constraints() -> list[Any]:
    """The `mapping_candidate` constraint set, built LAZILY: `op.f()`
    resolves through alembic's migration-context proxy, which exists only
    while a migration is running -- never at module import time."""
    return [
        sa.CheckConstraint(
            _in("source", MAPPING_SOURCES),
            name=op.f("ck_mapping_candidate_mapping_candidate_source_known"),
        ),
        sa.CheckConstraint(
            _in("relationship_type", RELATIONSHIP_TYPES),
            name=op.f("ck_mapping_candidate_relationship_type_known"),
        ),
        # D-015 provenance pairing (DATABASE.md §5): `ai` rows carry the
        # run + bounded confidence + retrieval method; `analyst_manual`
        # rows carry none of the three.
        sa.CheckConstraint(
            "(source = 'ai' AND analysis_run_id IS NOT NULL AND confidence IS NOT NULL "
            "AND confidence >= 0.0 AND confidence <= 1.0 AND retrieval_method IS NOT NULL) OR "
            "(source = 'analyst_manual' AND analysis_run_id IS NULL AND confidence IS NULL "
            "AND retrieval_method IS NULL)",
            name=op.f("ck_mapping_candidate_mapping_candidate_source_pairing"),
        ),
        sa.CheckConstraint(
            f"reasoning_summary IS NULL OR length(reasoning_summary) <= {REASONING_SUMMARY_MAX}",
            name=op.f("ck_mapping_candidate_reasoning_summary_bounded"),
        ),
        sa.CheckConstraint(
            "retrieval_method IS NULL OR " + _in("retrieval_method", RETRIEVAL_METHODS),
            name=op.f("ck_mapping_candidate_retrieval_method_known"),
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id"],
            ["artifact.id"],
            name=op.f("fk_mapping_candidate_artifact_id_artifact"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["analysis_run_id"],
            ["analysis_run.id"],
            name=op.f("fk_mapping_candidate_analysis_run_id_analysis_run"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["control_id"],
            ["control.id"],
            name=op.f("fk_mapping_candidate_control_id_control"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["enhancement_id"],
            ["control_enhancement.id"],
            name=op.f("fk_mapping_candidate_enhancement_id_control_enhancement"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mapping_candidate")),
    ]


def _mapping_candidate_section_constraints() -> list[Any]:
    """The `mapping_candidate_section` constraint set: the composite PK is
    the D-024 #6 citation uniqueness."""
    return [
        sa.ForeignKeyConstraint(
            ["mapping_candidate_id"],
            ["mapping_candidate.id"],
            name=op.f("fk_mapping_candidate_section_mapping_candidate_id_mapping_candidate"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["artifact_section_id"],
            ["artifact_section.id"],
            name=op.f("fk_mapping_candidate_section_artifact_section_id_artifact_section"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "mapping_candidate_id",
            "artifact_section_id",
            name=op.f("pk_mapping_candidate_section"),
        ),
    ]


def _analyst_decision_constraints() -> list[Any]:
    """The `analyst_decision` constraint set."""
    return [
        sa.CheckConstraint(
            _in("status", DECISION_STATUSES),
            name=op.f("ck_analyst_decision_analyst_decision_status_known"),
        ),
        sa.CheckConstraint(
            "revision >= 1",
            name=op.f("ck_analyst_decision_analyst_decision_revision_positive"),
        ),
        sa.CheckConstraint(
            f"notes IS NULL OR length(notes) <= {DECISION_NOTES_MAX}",
            name=op.f("ck_analyst_decision_analyst_decision_notes_bounded"),
        ),
        sa.ForeignKeyConstraint(
            ["mapping_candidate_id"],
            ["mapping_candidate.id"],
            name=op.f("fk_analyst_decision_mapping_candidate_id_mapping_candidate"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analyst_decision")),
        sa.UniqueConstraint(
            "mapping_candidate_id",
            "revision",
            name=op.f("uq_analyst_decision_revision"),
        ),
    ]


#: COMPLIANCE_MODEL §4: after the row exists, EVERYTHING is immutable --
#: re-analysis creates new rows, never edits, and analyst review appends
#: `analyst_decision` rows instead of touching the candidate.
_CANDIDATE_COLUMNS = (
    "id",
    "artifact_id",
    "analysis_run_id",
    "source",
    "control_id",
    "enhancement_id",
    "relationship_type",
    "confidence",
    "reasoning_summary",
    "retrieval_method",
    "created_at",
)


def _candidate_immutable_trigger_sql() -> str:
    changed = " OR ".join(f"NEW.{column} IS NOT OLD.{column}" for column in _CANDIDATE_COLUMNS)
    return (
        "CREATE TRIGGER trg_mapping_candidate_immutable BEFORE UPDATE ON mapping_candidate "
        f"WHEN {changed} "
        "BEGIN SELECT RAISE(ABORT, 'mapping_candidate_immutable'); END"
    )


#: D-024 #3: the target control's framework must equal the framework of
#: the assessment owning the candidate's artifact
#: (candidate.artifact_id -> artifact.assessment_id -> assessment.framework_id
#: vs control.framework_id -- different chains, no plain FK). Fires only
#: when BOTH sides exist, so a missing artifact/control falls through to
#: the FK check and reports the accurate foreign-key failure. The
#: enhancement case is covered transitively by the ownership trigger
#: below.
_FRAMEWORK_MATCH_TRIGGER_SQL = (
    "CREATE TRIGGER trg_mapping_candidate_framework_match BEFORE INSERT ON mapping_candidate "
    "WHEN EXISTS ("
    "SELECT 1 FROM artifact AS art, assessment AS asm, control AS ctl "
    "WHERE art.id = NEW.artifact_id AND asm.id = art.assessment_id "
    "AND ctl.id = NEW.control_id "
    "AND ctl.framework_id <> asm.framework_id) "
    "BEGIN SELECT RAISE(ABORT, 'mapping_candidate_framework_match'); END"
)

#: D-024 #4: an enhancement target must belong to `control_id` in the
#: same catalog release (the composite release FK on
#: `control_enhancement` pins the release). Fires only when the
#: enhancement row exists, so a missing enhancement falls through to the
#: FK check.
_ENHANCEMENT_OWNERSHIP_TRIGGER_SQL = (
    "CREATE TRIGGER trg_mapping_candidate_enhancement_ownership "
    "BEFORE INSERT ON mapping_candidate "
    "WHEN NEW.enhancement_id IS NOT NULL AND EXISTS ("
    "SELECT 1 FROM control_enhancement AS enh "
    "WHERE enh.id = NEW.enhancement_id "
    "AND enh.control_id <> NEW.control_id) "
    "BEGIN SELECT RAISE(ABORT, 'mapping_candidate_enhancement_ownership'); END"
)

#: D-024 #2: for `source='ai'`, the run must have analyzed the candidate's
#: own artifact. `analyst_manual` rows carry no run and are exempt. Fires
#: only when the run row exists (missing runs fall through to the FK
#: check; a missing run on an `ai` row is the pairing CHECK's refusal).
_RUN_OWNERSHIP_TRIGGER_SQL = (
    "CREATE TRIGGER trg_mapping_candidate_run_ownership BEFORE INSERT ON mapping_candidate "
    "WHEN NEW.source = 'ai' AND EXISTS ("
    "SELECT 1 FROM analysis_run AS run "
    "WHERE run.id = NEW.analysis_run_id "
    "AND run.artifact_id <> NEW.artifact_id) "
    "BEGIN SELECT RAISE(ABORT, 'mapping_candidate_run_ownership'); END"
)

#: D-024 #1 / T-16: a cited section must belong to the candidate's
#: artifact (different chains, no plain FK). Fires only when BOTH rows
#: exist; missing rows fall through to the FK check.
_SECTION_SAME_ARTIFACT_TRIGGER_SQL = (
    "CREATE TRIGGER trg_candidate_section_same_artifact "
    "BEFORE INSERT ON mapping_candidate_section "
    "WHEN EXISTS ("
    "SELECT 1 FROM mapping_candidate AS cand, artifact_section AS sec "
    "WHERE cand.id = NEW.mapping_candidate_id AND sec.id = NEW.artifact_section_id "
    "AND sec.artifact_id <> cand.artifact_id) "
    "BEGIN SELECT RAISE(ABORT, 'candidate_section_same_artifact'); END"
)

#: D-005/D-024: decisions are insert-only. SQLite triggers are
#: single-event, so the rule is two objects sharing one message.
_APPEND_ONLY_UPDATE_TRIGGER_SQL = (
    "CREATE TRIGGER trg_analyst_decision_append_only BEFORE UPDATE ON analyst_decision "
    "BEGIN SELECT RAISE(ABORT, 'analyst_decision_append_only'); END"
)
_APPEND_ONLY_DELETE_TRIGGER_SQL = (
    "CREATE TRIGGER trg_analyst_decision_append_only_delete BEFORE DELETE ON analyst_decision "
    "BEGIN SELECT RAISE(ABORT, 'analyst_decision_append_only'); END"
)


def upgrade() -> None:
    # 1. The mapping candidate. Immutable from creation (trigger); the
    # D-024 cross-chain invariants are trigger-enforced at insert.
    op.create_table(
        "mapping_candidate",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("artifact_id", sa.String(length=64), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=64), nullable=True),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("control_id", sa.String(length=64), nullable=False),
        sa.Column("enhancement_id", sa.String(length=64), nullable=True),
        sa.Column("relationship_type", sa.String(length=24), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("reasoning_summary", sa.Text(), nullable=True),
        sa.Column("retrieval_method", sa.String(length=24), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        *_mapping_candidate_constraints(),
    )
    op.create_index(
        op.f("ix_mapping_candidate_artifact"), "mapping_candidate", ["artifact_id"], unique=False
    )
    op.create_index(
        op.f("ix_mapping_candidate_control"), "mapping_candidate", ["control_id"], unique=False
    )
    op.create_index(
        op.f("ix_mapping_candidate_enhancement"),
        "mapping_candidate",
        ["enhancement_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_mapping_candidate_run"), "mapping_candidate", ["analysis_run_id"], unique=False
    )
    op.execute(_FRAMEWORK_MATCH_TRIGGER_SQL)
    op.execute(_ENHANCEMENT_OWNERSHIP_TRIGGER_SQL)
    op.execute(_RUN_OWNERSHIP_TRIGGER_SQL)
    op.execute(_candidate_immutable_trigger_sql())

    # 2. The evidence citations. The composite PK is the D-024 #6
    # citation uniqueness; same-artifact ownership is trigger-enforced.
    op.create_table(
        "mapping_candidate_section",
        sa.Column("mapping_candidate_id", sa.String(length=64), nullable=False),
        sa.Column("artifact_section_id", sa.String(length=64), nullable=False),
        *_mapping_candidate_section_constraints(),
    )
    op.create_index(
        op.f("ix_mapping_candidate_section_section"),
        "mapping_candidate_section",
        ["artifact_section_id"],
        unique=False,
    )
    op.execute(_SECTION_SAME_ARTIFACT_TRIGGER_SQL)

    # 3. The append-only D-024 decision history. Revision orders, UNIQUE
    # (candidate, revision) is the concurrency backstop; every UPDATE and
    # DELETE is refused.
    op.create_table(
        "analyst_decision",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("mapping_candidate_id", sa.String(length=64), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("decided_by", sa.String(length=100), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=False),
        *_analyst_decision_constraints(),
    )
    op.execute(_APPEND_ONLY_UPDATE_TRIGGER_SQL)
    op.execute(_APPEND_ONLY_DELETE_TRIGGER_SQL)


def downgrade() -> None:
    # Exact inverse, children first (RESTRICT FKs make dropping a parent
    # with child rows a foreign-key failure). Triggers are dropped
    # explicitly (dropping a table also drops its triggers; the explicit
    # drops keep the inverse readable and order-safe). Only the three new
    # tables are touched -- no existing table is rebuilt.
    op.execute("DROP TRIGGER IF EXISTS trg_analyst_decision_append_only_delete")
    op.execute("DROP TRIGGER IF EXISTS trg_analyst_decision_append_only")
    op.execute("DROP TRIGGER IF EXISTS trg_mapping_candidate_immutable")
    op.execute("DROP TRIGGER IF EXISTS trg_candidate_section_same_artifact")
    op.execute("DROP TRIGGER IF EXISTS trg_mapping_candidate_run_ownership")
    op.execute("DROP TRIGGER IF EXISTS trg_mapping_candidate_enhancement_ownership")
    op.execute("DROP TRIGGER IF EXISTS trg_mapping_candidate_framework_match")
    op.drop_table("analyst_decision")
    op.drop_table("mapping_candidate_section")
    op.drop_table("mapping_candidate")
