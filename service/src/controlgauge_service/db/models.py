"""ORM models. Schema follows `docs/DATABASE.md`; tables are created only by
versioned migrations (`migrations/versions/`).

Framework-generic by construction (`docs/ARCHITECTURE.md` §8, D-016): no
column, constraint or default names or assumes NIST. `identifier` is the
framework-native display identifier (e.g. `AC-2`) and is never parsed;
`source_id` is the identifier inside the source document; `id` is an opaque
key.

Sprint 3 (migration 0003, `docs/DATABASE.md` §8): framework *content* is
scoped to an immutable `catalog_release`, one imported version of a
framework's catalog with its provenance. Families, controls, enhancements,
their parts (the verbatim official text), parameters and links all belong
to one release; a later release is imported beside it, never over it. An
assessment is pinned to one release. Database triggers (created by the
migration) refuse changes to imported content and to a pinned release.

Deviations from `docs/DATABASE.md` §1 are listed in its §7 and §8.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, UTCDateTime, utc_now

#: Upper bounds shared by the API validation layer and the CHECK
#: constraints, so the database rejects what the API would reject.
ASSESSMENT_NAME_MAX = 200
ASSESSMENT_DESCRIPTION_MAX = 2000
ID_MAX = 64
#: Catalog field bounds, enforced by the importer before any insert.
SOURCE_ID_MAX = 100
IDENTIFIER_MAX = 100
TITLE_MAX = 500
STATUS_MAX = 50
URL_MAX = 2000


class Framework(Base):
    __tablename__ = "framework"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    version: Mapped[str] = mapped_column(String(100))
    source_reference: Mapped[str | None] = mapped_column(String(500))

    __table_args__ = (
        UniqueConstraint("name", "version"),
        CheckConstraint("length(trim(id)) > 0", name="id_not_blank"),
        CheckConstraint("length(trim(name)) > 0", name="name_not_blank"),
        CheckConstraint("length(trim(version)) > 0", name="version_not_blank"),
    )


class CatalogRelease(Base):
    """One imported version of a framework's catalog. Immutable once
    imported, except `is_current` (which release new assessments use)."""

    __tablename__ = "catalog_release"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    framework_id: Mapped[str] = mapped_column(
        ForeignKey("framework.id", ondelete="RESTRICT"), index=True
    )
    version: Mapped[str] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(TITLE_MAX))
    source_format: Mapped[str] = mapped_column(String(STATUS_MAX))
    source_format_version: Mapped[str | None] = mapped_column(String(STATUS_MAX))
    source_last_modified: Mapped[str | None] = mapped_column(String(64))
    source_file_name: Mapped[str] = mapped_column(String(255))
    source_sha256: Mapped[str] = mapped_column(String(64))
    source_repository_url: Mapped[str | None] = mapped_column(String(500))
    source_release_url: Mapped[str | None] = mapped_column(String(500))
    source_file_url: Mapped[str | None] = mapped_column(String(500))
    source_tag: Mapped[str | None] = mapped_column(String(100))
    source_commit: Mapped[str | None] = mapped_column(String(64))
    license_notice: Mapped[str] = mapped_column(Text)
    attribution: Mapped[str] = mapped_column(Text)
    is_current: Mapped[bool] = mapped_column(Boolean, default=False)
    imported_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    __table_args__ = (
        UniqueConstraint("framework_id", "version"),
        # Target of the release-scoped composite FKs below.
        UniqueConstraint("id", "framework_id"),
        CheckConstraint("length(trim(version)) > 0", name="version_not_blank"),
        CheckConstraint("length(source_sha256) = 64", name="sha256_length"),
        # At most one current release per framework.
        Index(
            "uq_catalog_release_current",
            "framework_id",
            unique=True,
            sqlite_where=text("is_current = 1"),
        ),
    )


class ControlFamily(Base):
    __tablename__ = "control_family"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    framework_id: Mapped[str] = mapped_column(String(ID_MAX))
    catalog_release_id: Mapped[str] = mapped_column(String(ID_MAX), index=True)
    source_id: Mapped[str] = mapped_column(String(SOURCE_ID_MAX))
    identifier: Mapped[str] = mapped_column(String(IDENTIFIER_MAX))
    name: Mapped[str] = mapped_column(String(TITLE_MAX))
    position: Mapped[int] = mapped_column(Integer)

    __table_args__ = (
        ForeignKeyConstraint(
            ["catalog_release_id", "framework_id"],
            ["catalog_release.id", "catalog_release.framework_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("catalog_release_id", "identifier"),
        UniqueConstraint("catalog_release_id", "source_id"),
        # Target of `control`'s composite FK below.
        UniqueConstraint("id", "catalog_release_id"),
    )


class Control(Base):
    __tablename__ = "control"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    framework_id: Mapped[str] = mapped_column(String(ID_MAX), index=True)
    catalog_release_id: Mapped[str] = mapped_column(String(ID_MAX), index=True)
    #: Nullable: a control may attach directly to its framework (D-016).
    family_id: Mapped[str | None] = mapped_column(String(ID_MAX), index=True)
    source_id: Mapped[str] = mapped_column(String(SOURCE_ID_MAX))
    identifier: Mapped[str] = mapped_column(String(IDENTIFIER_MAX))
    title: Mapped[str] = mapped_column(String(TITLE_MAX))
    #: Source lifecycle status verbatim (e.g. `withdrawn`); NULL when the
    #: source states none.
    status: Mapped[str | None] = mapped_column(String(STATUS_MAX))
    position: Mapped[int] = mapped_column(Integer)

    __table_args__ = (
        ForeignKeyConstraint(
            ["catalog_release_id", "framework_id"],
            ["catalog_release.id", "catalog_release.framework_id"],
            ondelete="RESTRICT",
        ),
        # A set family must belong to the control's own release (and so its
        # framework). NULL `family_id` is the "ungrouped" case (MATCH SIMPLE).
        ForeignKeyConstraint(
            ["family_id", "catalog_release_id"],
            ["control_family.id", "control_family.catalog_release_id"],
            ondelete="RESTRICT",
            name="fk_control_family_id_release_control_family",
        ),
        UniqueConstraint("catalog_release_id", "identifier"),
        UniqueConstraint("catalog_release_id", "source_id"),
        UniqueConstraint("id", "catalog_release_id"),
    )


class ControlEnhancement(Base):
    __tablename__ = "control_enhancement"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    control_id: Mapped[str] = mapped_column(String(ID_MAX), index=True)
    catalog_release_id: Mapped[str] = mapped_column(String(ID_MAX), index=True)
    source_id: Mapped[str] = mapped_column(String(SOURCE_ID_MAX))
    identifier: Mapped[str] = mapped_column(String(IDENTIFIER_MAX))
    title: Mapped[str] = mapped_column(String(TITLE_MAX))
    status: Mapped[str | None] = mapped_column(String(STATUS_MAX))
    position: Mapped[int] = mapped_column(Integer)

    __table_args__ = (
        ForeignKeyConstraint(
            ["control_id", "catalog_release_id"],
            ["control.id", "control.catalog_release_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("control_id", "identifier"),
        UniqueConstraint("catalog_release_id", "source_id"),
        UniqueConstraint("id", "catalog_release_id"),
    )


_ONE_OWNER = "(control_id IS NULL) <> (enhancement_id IS NULL)"
_ONE_OF_THREE_OWNERS = (
    "(family_id IS NOT NULL) + (control_id IS NOT NULL) + (enhancement_id IS NOT NULL) = 1"
)


class ControlPart(Base):
    """A part of a family, control or enhancement (statement, item,
    guidance, overview, ...), in source order. `prose` is the verbatim
    source text, including the source's own markup and parameter-insertion
    markers."""

    __tablename__ = "control_part"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    catalog_release_id: Mapped[str] = mapped_column(
        ForeignKey("catalog_release.id", ondelete="RESTRICT"), index=True
    )
    family_id: Mapped[str | None] = mapped_column(
        ForeignKey("control_family.id", ondelete="RESTRICT"), index=True
    )
    control_id: Mapped[str | None] = mapped_column(
        ForeignKey("control.id", ondelete="RESTRICT"), index=True
    )
    enhancement_id: Mapped[str | None] = mapped_column(
        ForeignKey("control_enhancement.id", ondelete="RESTRICT"), index=True
    )
    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("control_part.id", ondelete="RESTRICT"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(SOURCE_ID_MAX))
    source_id: Mapped[str | None] = mapped_column(String(SOURCE_ID_MAX))
    label: Mapped[str | None] = mapped_column(String(IDENTIFIER_MAX))
    title: Mapped[str | None] = mapped_column(String(TITLE_MAX))
    prose: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (CheckConstraint(_ONE_OF_THREE_OWNERS, name="one_owner"),)


class ControlParameter(Base):
    """A parameter the source text refers to. `guidelines` and `choices` are
    verbatim lists of source strings."""

    __tablename__ = "control_parameter"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    catalog_release_id: Mapped[str] = mapped_column(
        ForeignKey("catalog_release.id", ondelete="RESTRICT"), index=True
    )
    control_id: Mapped[str | None] = mapped_column(
        ForeignKey("control.id", ondelete="RESTRICT"), index=True
    )
    enhancement_id: Mapped[str | None] = mapped_column(
        ForeignKey("control_enhancement.id", ondelete="RESTRICT"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    source_id: Mapped[str] = mapped_column(String(SOURCE_ID_MAX))
    label: Mapped[str | None] = mapped_column(String(TITLE_MAX))
    guidelines: Mapped[list[str] | None] = mapped_column(JSON)
    select_how_many: Mapped[str | None] = mapped_column(String(STATUS_MAX))
    choices: Mapped[list[str] | None] = mapped_column(JSON)

    __table_args__ = (
        UniqueConstraint("catalog_release_id", "source_id"),
        CheckConstraint(_ONE_OWNER, name="one_owner"),
    )


class ControlLink(Base):
    """A source link (`rel` + `href`, verbatim). Targets are resolved at read
    time within the same release; nothing here assumes a link vocabulary."""

    __tablename__ = "control_link"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    catalog_release_id: Mapped[str] = mapped_column(
        ForeignKey("catalog_release.id", ondelete="RESTRICT"), index=True
    )
    control_id: Mapped[str | None] = mapped_column(
        ForeignKey("control.id", ondelete="RESTRICT"), index=True
    )
    enhancement_id: Mapped[str | None] = mapped_column(
        ForeignKey("control_enhancement.id", ondelete="RESTRICT"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    rel: Mapped[str | None] = mapped_column(String(STATUS_MAX))
    href: Mapped[str] = mapped_column(String(URL_MAX))

    __table_args__ = (CheckConstraint(_ONE_OWNER, name="one_owner"),)


class CatalogResource(Base):
    """A reference document listed by the source (OSCAL back-matter)."""

    __tablename__ = "catalog_resource"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    catalog_release_id: Mapped[str] = mapped_column(
        ForeignKey("catalog_release.id", ondelete="RESTRICT"), index=True
    )
    source_id: Mapped[str] = mapped_column(String(SOURCE_ID_MAX))
    title: Mapped[str | None] = mapped_column(String(TITLE_MAX))
    citation: Mapped[str | None] = mapped_column(Text)
    href: Mapped[str | None] = mapped_column(String(URL_MAX))

    __table_args__ = (UniqueConstraint("catalog_release_id", "source_id"),)


class Baseline(Base):
    """A named control selection published with a release. Reference data
    only: assessments are not scoped by it (`OPEN_QUESTIONS.md` P-1)."""

    __tablename__ = "baseline"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    catalog_release_id: Mapped[str] = mapped_column(
        ForeignKey("catalog_release.id", ondelete="RESTRICT"), index=True
    )
    identifier: Mapped[str] = mapped_column(String(IDENTIFIER_MAX))
    title: Mapped[str] = mapped_column(String(TITLE_MAX))
    version: Mapped[str | None] = mapped_column(String(100))
    source_file_name: Mapped[str] = mapped_column(String(255))
    source_sha256: Mapped[str] = mapped_column(String(64))
    source_file_url: Mapped[str | None] = mapped_column(String(500))
    position: Mapped[int] = mapped_column(Integer)

    __table_args__ = (UniqueConstraint("catalog_release_id", "identifier"),)


class BaselineMember(Base):
    __tablename__ = "baseline_member"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    baseline_id: Mapped[str] = mapped_column(
        ForeignKey("baseline.id", ondelete="RESTRICT"), index=True
    )
    control_id: Mapped[str | None] = mapped_column(
        ForeignKey("control.id", ondelete="RESTRICT"), index=True
    )
    enhancement_id: Mapped[str | None] = mapped_column(
        ForeignKey("control_enhancement.id", ondelete="RESTRICT"), index=True
    )

    __table_args__ = (
        CheckConstraint(_ONE_OWNER, name="one_owner"),
        UniqueConstraint("baseline_id", "control_id"),
        UniqueConstraint("baseline_id", "enhancement_id"),
    )


class Assessment(Base):
    __tablename__ = "assessment"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    framework_id: Mapped[str] = mapped_column(ForeignKey("framework.id", ondelete="RESTRICT"))
    #: The catalog release this assessment uses. NULL only while its
    #: framework has no imported catalog; once set it never changes
    #: (trigger `trg_assessment_release_pinned`, PD-013/PD-015).
    catalog_release_id: Mapped[str | None] = mapped_column(String(ID_MAX))
    name: Mapped[str] = mapped_column(String(ASSESSMENT_NAME_MAX))
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    __table_args__ = (
        CheckConstraint("length(trim(name)) > 0", name="name_not_blank"),
        CheckConstraint(f"length(name) <= {ASSESSMENT_NAME_MAX}", name="name_max_length"),
        CheckConstraint(
            f"description IS NULL OR length(description) <= {ASSESSMENT_DESCRIPTION_MAX}",
            name="description_max_length",
        ),
        # The pinned release must belong to the assessment's own framework.
        ForeignKeyConstraint(
            ["catalog_release_id", "framework_id"],
            ["catalog_release.id", "catalog_release.framework_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_assessment_framework_id", "framework_id"),
        Index("ix_assessment_catalog_release_id", "catalog_release_id"),
        Index("ix_assessment_created_at", "created_at"),
    )


# --- Sprint 4: evidence (migration 0004, docs/DATABASE.md §9) ----------------

ARTIFACT_FILENAME_MAX = 255
SECTION_LOCATOR_MAX = 300
#: `DATABASE.md` §3 extraction outcomes.
PARSE_STATUSES = (
    "pending",
    "parsing",
    "parsed",
    "partial",
    "empty",
    "unsupported_format",
    "failed",
)
ARTIFACT_FORMATS = ("pdf", "docx", "txt", "csv")
#: The closed document-type vocabulary (Sprint 7, PD-028). Single source of
#: truth: migration 0007, the classification routes/validator, and the UI
#: constant mirror all import this tuple — never a second copy. The columns
#: themselves predate the vocabulary (Sprint 4); the CHECK constraints land
#: with migration 0007.
ARTIFACT_TAXONOMY: tuple[str, ...] = (
    "policy",
    "procedure",
    "technical_export",
    "report",
    "log",
    "spreadsheet",
    "unknown",
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Artifact(Base):
    """One uploaded evidence file in an assessment. The file itself lives in
    the evidence store under a hash-derived name (`evidence/store.py`);
    `filename` is display text only and never used as a path (T-05)."""

    __tablename__ = "artifact"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    assessment_id: Mapped[str] = mapped_column(ForeignKey("assessment.id", ondelete="RESTRICT"))
    filename: Mapped[str] = mapped_column(String(ARTIFACT_FILENAME_MAX))
    sha256_hash: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    format: Mapped[str] = mapped_column(String(10))
    mime_type: Mapped[str] = mapped_column(String(100))
    #: Set by classification (Sprint 7, migration 0007); NULL while
    #: unclassified. CHECK-constrained to the `ARTIFACT_TAXONOMY` vocabulary,
    #: and NULL exactly when `classification_source` is NULL.
    classification: Mapped[str | None] = mapped_column(String(100))
    classification_source: Mapped[str | None] = mapped_column(String(20))
    parse_status: Mapped[str] = mapped_column(String(30), default="pending")
    #: Fixed category explaining a non-`parsed` outcome (e.g. `encrypted`,
    #: `timeout`, `page_limit`). Never document content.
    parse_detail: Mapped[str | None] = mapped_column(String(50))
    parser_version: Mapped[str | None] = mapped_column(String(50))
    section_count: Mapped[int] = mapped_column(Integer, default=0)
    uploaded_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    parsed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    __table_args__ = (
        # Duplicate detection scope is the assessment (DATABASE.md §5).
        UniqueConstraint("assessment_id", "sha256_hash"),
        CheckConstraint("length(trim(filename)) > 0", name="filename_not_blank"),
        CheckConstraint(f"length(filename) <= {ARTIFACT_FILENAME_MAX}", name="filename_max_length"),
        CheckConstraint("length(sha256_hash) = 64", name="sha256_length"),
        CheckConstraint("size_bytes >= 0", name="size_not_negative"),
        CheckConstraint(_in("format", ARTIFACT_FORMATS), name="format_known"),
        CheckConstraint(_in("parse_status", PARSE_STATUSES), name="parse_status_known"),
        CheckConstraint(
            "classification_source IS NULL OR classification_source IN ('ai', 'analyst')",
            name="classification_source_known",
        ),
        CheckConstraint(
            "classification IS NULL OR " + _in("classification", ARTIFACT_TAXONOMY),
            name="classification_known",
        ),
        CheckConstraint(
            "(classification IS NULL AND classification_source IS NULL) OR "
            "(classification IS NOT NULL AND classification_source IS NOT NULL)",
            name="classification_pairing",
        ),
        CheckConstraint("section_count >= 0", name="section_count_not_negative"),
        Index("ix_artifact_assessment_id", "assessment_id"),
        Index("ix_artifact_parse_status", "parse_status"),
    )


class ArtifactSection(Base):
    """One extracted chunk of an artifact, with a human-meaningful locator
    (page, heading path, line or row range). Immutable once written."""

    __tablename__ = "artifact_section"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(ForeignKey("artifact.id", ondelete="RESTRICT"))
    sequence_index: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    locator: Mapped[str] = mapped_column(String(SECTION_LOCATOR_MAX))

    __table_args__ = (
        UniqueConstraint("artifact_id", "sequence_index"),
        CheckConstraint("sequence_index >= 0", name="sequence_index_not_negative"),
        CheckConstraint(f"length(locator) <= {SECTION_LOCATOR_MAX}", name="locator_max_length"),
        Index("ix_artifact_section_artifact_id", "artifact_id"),
    )


# --- Sprint 5: model runtime (migration 0005, docs/DATABASE.md §10) -----------

MODEL_ROLE_MAX = 20
EMBEDDING_DIMENSION_MIN = 0
#: D-025 reserved values: the server's `--embd-normalize` default (2) is
#: euclidean/L2; the similarity metric is a consumer-side (Sprint 8) choice.
EMBEDDING_NORMALIZATIONS = ("none", "l2")
EMBEDDING_SIMILARITY_METRICS = ("cosine", "dot_product")
MODEL_ROLES = ("generation", "embedding")

# --- Sprint 6: user-managed registry (migration 0006, docs/DATABASE.md §11) ----

#: Where a model's content came from (MODEL_RUNTIME.md §3.1's two-tier
#: universe: catalog downloads vs everything the user brings).
MODEL_ORIGINS = ("local_import", "catalog_download", "url_import")
#: How strongly the content was verified: none (import as-is), the user's
#: enforced expected checksum, or the shipped catalog manifest pin.
MODEL_VERIFICATIONS = ("none", "user_checksum", "catalog_manifest")
CATALOG_MODEL_ID_MAX = 100
ENDPOINT_BACKENDS = ("llama_cpp", "openai_compatible")
ENDPOINT_CAPABILITIES = ("generation", "embedding", "both")
ENDPOINT_HEALTH_STATES = ("ready", "unhealthy", "unreachable")


class ModelFile(Base):
    """One user-imported GGUF model file the runtime can run (S5-05).

    `path` is the machine-local absolute path as imported -- the database is
    the one sanctioned place for it; it is never logged and never sent to
    the frontend (it contains the OS user name). `display_name` is cleaned
    display text only and is never used as a path (T-05, like
    `artifact.filename`). `embedding_dimensions` is the learn-and-pinned
    observed dimensionality (S5-04); NULL until an embedding model first
    serves successfully.
    """

    __tablename__ = "model_file"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    role: Mapped[str] = mapped_column(String(MODEL_ROLE_MAX))
    display_name: Mapped[str] = mapped_column(String(255))
    path: Mapped[str] = mapped_column(Text)
    sha256_hash: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    imported_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    #: Timestamp of the most recent import (hash re-verification) of the
    #: same content; NULL for the first import of a file.
    last_verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    embedding_dimensions: Mapped[int | None] = mapped_column(Integer)
    embedding_normalization: Mapped[str | None] = mapped_column(String(20))
    embedding_similarity_metric: Mapped[str | None] = mapped_column(String(20))
    #: Sprint 6 registry distinction (migration 0006): where the content
    #: came from and how strongly it was verified. Existing rows backfilled
    #: as `local_import`/`none` by the migration's server defaults.
    origin: Mapped[str] = mapped_column(
        String(32), nullable=False, default="local_import", server_default="local_import"
    )
    verification: Mapped[str] = mapped_column(
        String(32), nullable=False, default="none", server_default="none"
    )

    __table_args__ = (
        # Duplicate detection scope is (content, role): the same file may
        # serve as a generation model and as an embedding model.
        UniqueConstraint("sha256_hash", "role"),
        CheckConstraint(_in("role", MODEL_ROLES), name="role_known"),
        CheckConstraint("length(trim(display_name)) > 0", name="display_name_not_blank"),
        CheckConstraint("length(display_name) <= 255", name="display_name_max_length"),
        CheckConstraint("length(sha256_hash) = 64", name="sha256_length"),
        CheckConstraint("size_bytes >= 0", name="size_not_negative"),
        CheckConstraint(
            f"embedding_dimensions IS NULL OR embedding_dimensions >= {EMBEDDING_DIMENSION_MIN}",
            name="embedding_dimensions_not_negative",
        ),
        CheckConstraint(
            _in("embedding_normalization", EMBEDDING_NORMALIZATIONS),
            name="embedding_normalization_known",
        ),
        CheckConstraint(
            _in("embedding_similarity_metric", EMBEDDING_SIMILARITY_METRICS),
            name="embedding_similarity_metric_known",
        ),
        CheckConstraint(_in("origin", MODEL_ORIGINS), name="origin_known"),
        CheckConstraint(_in("verification", MODEL_VERIFICATIONS), name="verification_known"),
    )


class ModelSource(Base):
    """Full provenance for one `model_file` row, 1:1 (S6-05).

    `files_json` is a JSON array of `{filename, sha256, size_bytes}` objects
    covering ALL files of the model -- both shards of a split GGUF, not just
    the primary file the runtime is given. It is read with `json.loads` and
    written only through `model_runtime.registry` (the one transactional
    writer); a malformed value fails closed to "does not cover" wherever it
    is consumed (`routes/model_catalog.py`). `catalog_model_id` is
    pattern-validated at the write path (`^[a-z0-9][a-z0-9.-]*$`, the
    manifest identifier shape) and, since migration 0007, again by a CHECK
    constraint (`GLOB` is case-sensitive and whole-string, exactly the
    anchored shape) -- defense in depth, not replacement.
    """

    __tablename__ = "model_source"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    model_file_id: Mapped[str] = mapped_column(
        ForeignKey("model_file.id", ondelete="RESTRICT"), unique=True
    )
    origin: Mapped[str] = mapped_column(String(32))
    catalog_model_id: Mapped[str | None] = mapped_column(String(CATALOG_MODEL_ID_MAX), index=True)
    source_url: Mapped[str | None] = mapped_column(Text)
    revision: Mapped[str | None] = mapped_column(String(40))
    license_notice: Mapped[str | None] = mapped_column(String(2000))
    files_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]", server_default="[]")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, onupdate=utc_now)

    __table_args__ = (
        CheckConstraint(_in("origin", MODEL_ORIGINS), name="origin_known"),
        CheckConstraint(
            "catalog_model_id IS NULL OR (length(catalog_model_id) <= "
            f"{CATALOG_MODEL_ID_MAX} AND catalog_model_id GLOB '[a-z0-9][a-z0-9.-]*')",
            name="catalog_model_id_shape",
        ),
    )


class ExternalEndpoint(Base):
    """A user-registered LOOPBACK OpenAI-compatible local inference server
    (S6-05). `base_url` is loopback-validated and normalized at the write
    path to `scheme://host:port` -- no userinfo, no path, no query (T-10:
    a path could carry sensitive text and is never echoed). Since migration
    0007 a UNIQUE index over the full registration identity
    (`backend`, `base_url`, `capabilities` -- exactly the application-level
    duplicate rule) backs the 409 pre-probe and closes its TOCTOU window;
    the same server MAY be registered once per capability set. **No
    credential column** -- V0.1 registers unauthenticated loopback endpoints
    only (`docs/OPEN_QUESTIONS.md` owner decision)."""

    __tablename__ = "external_endpoint"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(255))
    backend: Mapped[str] = mapped_column(String(32))
    base_url: Mapped[str] = mapped_column(Text)
    capabilities: Mapped[str] = mapped_column(String(32))
    registered_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    last_health_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_health_state: Mapped[str | None] = mapped_column(String(20))
    last_health_code: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        CheckConstraint("length(trim(display_name)) > 0", name="display_name_not_blank"),
        CheckConstraint("length(display_name) <= 255", name="display_name_max_length"),
        CheckConstraint(_in("backend", ENDPOINT_BACKENDS), name="backend_known"),
        CheckConstraint(_in("capabilities", ENDPOINT_CAPABILITIES), name="capabilities_known"),
        CheckConstraint(
            "last_health_state IS NULL OR " + _in("last_health_state", ENDPOINT_HEALTH_STATES),
            name="last_health_state_known",
        ),
        # The duplicate rule's lookup index (same name the migration creates).
        Index(
            "ix_external_endpoint_backend_base_url_capabilities",
            "backend",
            "base_url",
            "capabilities",
        ),
        # The TOCTOU backstop (migration 0007): the duplicate rule's exact
        # scope, as a UNIQUE index. Declared explicitly -- not via
        # UniqueConstraint -- so the ORM metadata and the migration's CREATE
        # UNIQUE INDEX agree (`alembic check` clean).
        Index(
            "uq_external_endpoint_backend_base_url_capabilities",
            "backend",
            "base_url",
            "capabilities",
            unique=True,
        ),
    )


# --- Sprint 7: artifact classification (migration 0007, docs/DATABASE.md §12) ---

#: Who produced a classification attempt (spec §2.1).
CLASSIFICATION_SOURCES = ("ai", "analyst")
#: Every attempt is recorded, successful or not (`outcome` column).
CLASSIFICATION_OUTCOMES = ("succeeded", "failed")
#: Deterministic-validator result for an AI attempt (NULL when no usable
#: output existed, e.g. timeout/transport/model-not-ready).
CLASSIFICATION_VALIDATION_OUTCOMES = ("passed", "rejected")
#: Fixed sanitized categories explaining a failed attempt (PD-028, T-10) --
#: never document content. Single source of truth: the CHECK domain here and
#: the `ClassificationError` categories in `classification/errors.py`.
CLASSIFICATION_FAILURE_CATEGORIES: tuple[str, ...] = (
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
#: Bound for the JSON citations array (`acs_evidence_bounded`).
CLASSIFICATION_EVIDENCE_JSON_MAX = 64000


class ArtifactClassification(Base):
    """One classification attempt on an artifact (append-only history).

    Every attempt -- AI or analyst, succeeded or failed -- is recorded, so
    the audit trail shows retries and corrections, not just the latest
    state. The winner is the highest `attempt` with
    `outcome = 'succeeded'`; `artifact.classification` /
    `classification_source` mirror it (Sprint 7 spec §2.1).

    `model_*` columns are plain identity strings, **no FKs to the model
    tables** (the `analysis_run` precedent, D-013): the audit trail must
    survive future model-management deletes. `model_digest` is the local
    weights sha256 (NULL for `external_endpoint` providers -- no weights on
    this machine). `evidence_json` is a JSON array of
    `{quote, section_id}` citations (structure app-enforced, not
    CHECK-enforced); `locator` is resolved at read time from the immutable
    `artifact_section` rows.
    """

    __tablename__ = "artifact_classification"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(
        ForeignKey("artifact.id", ondelete="RESTRICT"), index=True
    )
    source: Mapped[str] = mapped_column(String(10))
    outcome: Mapped[str] = mapped_column(String(20))
    #: Taxonomy value; NULL iff `outcome = 'failed'`.
    label: Mapped[str | None] = mapped_column(String(20))
    #: Model reason / analyst note; nullable, never echoed to logs (T-10).
    rationale: Mapped[str | None] = mapped_column(String(500))
    #: JSON array of `{quote, section_id}` citations; NULL when none.
    evidence_json: Mapped[str | None] = mapped_column(Text)
    model_provider: Mapped[str | None] = mapped_column(String(32))
    model_id: Mapped[str | None] = mapped_column(String(64))
    model_display_name: Mapped[str | None] = mapped_column(String(255))
    model_version: Mapped[str | None] = mapped_column(String(64))
    model_digest: Mapped[str | None] = mapped_column(String(64))
    prompt_template_version: Mapped[str | None] = mapped_column(String(20))
    input_chars: Mapped[int] = mapped_column(Integer)
    validation_outcome: Mapped[str | None] = mapped_column(String(20))
    failure_category: Mapped[str | None] = mapped_column(String(50))
    #: Per-artifact monotonic, 1-based.
    attempt: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    __table_args__ = (
        CheckConstraint(_in("source", CLASSIFICATION_SOURCES), name="acs_source_known"),
        CheckConstraint(_in("outcome", CLASSIFICATION_OUTCOMES), name="acs_outcome_known"),
        CheckConstraint(
            "(outcome = 'succeeded' AND " + _in("label", ARTIFACT_TAXONOMY) + ") "
            "OR (outcome = 'failed' AND label IS NULL)",
            name="acs_label_pairing",
        ),
        CheckConstraint(
            "(outcome = 'succeeded' AND failure_category IS NULL) OR "
            "(outcome = 'failed' AND failure_category IS NOT NULL)",
            name="acs_failure_pairing",
        ),
        CheckConstraint(
            "(source = 'ai' AND model_provider IS NOT NULL AND model_id IS NOT NULL "
            "AND model_display_name IS NOT NULL AND prompt_template_version IS NOT NULL) OR "
            "(source = 'analyst' AND model_provider IS NULL AND model_id IS NULL "
            "AND model_display_name IS NULL AND model_version IS NULL AND "
            "model_digest IS NULL AND prompt_template_version IS NULL AND "
            "validation_outcome IS NULL)",
            name="acs_model_fields",
        ),
        CheckConstraint(
            "validation_outcome IS NULL OR "
            + _in("validation_outcome", CLASSIFICATION_VALIDATION_OUTCOMES),
            name="acs_validation_known",
        ),
        CheckConstraint(
            "failure_category IS NULL OR "
            + _in("failure_category", CLASSIFICATION_FAILURE_CATEGORIES),
            name="acs_failure_category_known",
        ),
        CheckConstraint("attempt >= 1", name="acs_attempt_positive"),
        CheckConstraint("input_chars >= 0", name="acs_input_chars_non_negative"),
        CheckConstraint(
            f"evidence_json IS NULL OR length(evidence_json) <= {CLASSIFICATION_EVIDENCE_JSON_MAX}",
            name="acs_evidence_bounded",
        ),
        # One attempt number per artifact; the append-only history is keyed
        # by (artifact, attempt).
        UniqueConstraint("artifact_id", "attempt"),
    )


# --- Sprint 8: analysis runs (migration 0008, docs/DATABASE.md §13) ------------

#: D-020 coordinator execution statuses. `queued`/`running`/`succeeded`
#: never carry a stop reason (the pairing CHECK): a run that has not
#: stopped short of success has no sanitized reason to report.
ANALYSIS_RUN_STATUSES: tuple[str, ...] = (
    "queued",
    "running",
    "succeeded",
    "partially_succeeded",
    "failed",
    "cancelled",
    "interrupted",
)
#: Fixed sanitized stop reasons (T-10): why a run stopped without success
#: or never started -- never evidence, prompt or model-output content.
ANALYSIS_STOP_REASONS: tuple[str, ...] = (
    "model_not_ready",
    "embedding_model_not_ready",
    "embedding_index_unavailable",
    "framework_data_missing",
    "cancelled_by_user",
    "service_restart",
    "coordinator_error",
)
#: Per-section outcomes (D-020/D-025). `pending`/`running` are the
#: coordinator's progress facts, snapshotted at run creation; the four
#: terminal values drive the transactional aggregation.
SECTION_OUTCOMES: tuple[str, ...] = (
    "pending",
    "running",
    "no_candidates_retrieved",
    "evaluated_no_mappings",
    "evaluated_with_mappings",
    "failed",
)
#: Fixed sanitized per-section failure categories (T-10) -- the
#: classification attempt categories plus the framework-data and embedding
#: categories the run lifecycle adds. Never evidence or model content.
ANALYSIS_FAILURE_CATEGORIES: tuple[str, ...] = (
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
#: What a cached vector was computed FROM (spec §3.4): catalog reference
#: text (`control`/`enhancement` rows, which carry `catalog_release_id`)
#: or this artifact's extracted sections (which do not).
EMBEDDING_SUBJECT_KINDS: tuple[str, ...] = ("control", "enhancement", "section")
#: Sprint 8 consumes `artifact_section` rows exactly as Sprint 4 created
#: them (spec §2.6); re-sectioning is out of scope, so the run pins the
#: Sprint 4 structural chunker as its chunking identity (D-013).
CHUNKER_VERSION = "sprint9-heading-aware-v1"


class AnalysisRun(Base):
    """One evidence-to-control analysis execution over one artifact
    (Sprint 8, spec §3.1).

    The run outlives the HTTP request that created it (D-025): the row is
    created `queued` together with one `pending` section-result row per
    intended section, a single coordinator executor claims it
    (`queued -> running`) and drives every section to a terminal outcome
    before the transactional aggregation computes the run status.

    Configuration identity (D-013/D-023) is immutable after the row
    exists -- trigger `trg_analysis_run_identity_fixed` (as amended by
    migration `0010_analysis_run_identity_claim`) refuses any change of a
    non-NULL value to `artifact_id`, the model/embedding/framework/parser/
    chunker/retrieval/prompt identity columns and `created_at`; a
    configuration change means a NEW run, never an edit. The ONE-TIME
    exception is the spec §7.1 claim: the row is created with the
    model/embedding identity columns NULL (they resolve at claim time,
    §4.8) and the claim's single guarded UPDATE writes them once -- a
    NULL -> value write is permitted, every amendment of a non-NULL value
    (to a different value or back to NULL) is refused. Only `status`,
    `stop_reason`, `superseded_by_analysis_run_id`, `started_at` and
    `completed_at` may otherwise change. The `model_*`/
    `embedding_model_*` columns are plain identity strings with no FKs to
    the model tables (the `artifact_classification` precedent): provenance
    must survive model-management deletes, and the two roles are recorded
    separately (D-023). `superseded_by_analysis_run_id` is the explicit
    D-021 supersession pointer -- set once, never self-referential
    (trigger `trg_analysis_run_supersession`); cycles and cross-artifact
    cases are transactional service rules on top.
    """

    __tablename__ = "analysis_run"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(ForeignKey("artifact.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(24))
    #: Set iff `status` is outside `queued`/`running`/`succeeded` (the
    #: pairing CHECK); sanitized vocabulary, never content (T-10).
    stop_reason: Mapped[str | None] = mapped_column(String(50))
    #: D-021 explicit supersession pointer; NULL until superseded.
    superseded_by_analysis_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("analysis_run.id", ondelete="RESTRICT")
    )
    # -- generation-model identity (D-013), plain strings, no FKs ---------
    model_provider: Mapped[str | None] = mapped_column(String(32))
    model_id: Mapped[str | None] = mapped_column(String(64))
    model_display_name: Mapped[str | None] = mapped_column(String(255))
    model_version: Mapped[str | None] = mapped_column(String(64))
    model_digest: Mapped[str | None] = mapped_column(String(64))
    # -- embedding-model identity, recorded separately (D-023) ------------
    embedding_model_provider: Mapped[str | None] = mapped_column(String(32))
    embedding_model_id: Mapped[str | None] = mapped_column(String(64))
    embedding_model_display_name: Mapped[str | None] = mapped_column(String(255))
    embedding_model_version: Mapped[str | None] = mapped_column(String(64))
    embedding_model_digest: Mapped[str | None] = mapped_column(String(64))
    embedding_dimensions: Mapped[int | None] = mapped_column(Integer)
    embedding_normalization: Mapped[str | None] = mapped_column(String(20))
    embedding_similarity_metric: Mapped[str | None] = mapped_column(String(20))
    #: Config-identity digest (spec §4.4); NULL while unresolved.
    embedding_config_version: Mapped[str | None] = mapped_column(String(64))
    # -- framework/parser/chunker/retrieval/prompt identity (D-013) -------
    #: Plain columns: the framework cross-check invariant is a service
    #: rule, not a foreign key (spec §3.1).
    framework_id: Mapped[str] = mapped_column(String(ID_MAX))
    catalog_release_id: Mapped[str] = mapped_column(String(ID_MAX))
    framework_version: Mapped[str] = mapped_column(String(100))
    parser_version: Mapped[str | None] = mapped_column(String(50))
    chunker_version: Mapped[str] = mapped_column(String(50))
    retrieval_top_n: Mapped[int] = mapped_column(Integer)
    retrieval_config_version: Mapped[str] = mapped_column(String(20))
    prompt_template_version: Mapped[str] = mapped_column(String(20))
    #: JSON of the non-default inference settings actually used; NULL =
    #: defaults. Structure is app-enforced, not CHECK-enforced.
    inference_settings: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    __table_args__ = (
        CheckConstraint(_in("status", ANALYSIS_RUN_STATUSES), name="analysis_run_status_known"),
        CheckConstraint(
            "stop_reason IS NULL OR " + _in("stop_reason", ANALYSIS_STOP_REASONS),
            name="analysis_run_stop_reason_known",
        ),
        CheckConstraint(
            "(stop_reason IS NULL AND status IN ('queued', 'running', 'succeeded')) OR "
            "(stop_reason IS NOT NULL AND status NOT IN ('queued', 'running', 'succeeded'))",
            name="analysis_run_stop_reason_pairing",
        ),
        CheckConstraint(
            "embedding_dimensions IS NULL OR embedding_dimensions > 0",
            name="embedding_dimensions_positive",
        ),
        CheckConstraint("retrieval_top_n >= 1", name="analysis_run_top_n_positive"),
        Index("ix_analysis_run_artifact_id", "artifact_id"),
        # Executor claim + the restart sweep (spec §4.7).
        Index("ix_analysis_run_status_created", "status", "created_at"),
        Index("ix_analysis_run_superseded_by", "superseded_by_analysis_run_id"),
    )


class AnalysisRunSectionResult(Base):
    """One intended section of one run, snapshotted `pending` at run
    creation (D-025, spec §3.2).

    Membership is immutable for the run: the UNIQUE (run, section) pair
    makes a duplicate section result a database-level refusal (D8), and
    the same-artifact trigger refuses a section from a different artifact
    (D-024 #6 -- not expressible as a plain FK, different chains). The
    coordinator moves `outcome` and records `attempt_count` (the
    generate() calls actually made; 0 = the section never reached the
    model). `failure_category` is set iff `outcome = 'failed'`, from the
    sanitized vocabulary (T-10)."""

    __tablename__ = "analysis_run_section_result"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    analysis_run_id: Mapped[str] = mapped_column(ForeignKey("analysis_run.id", ondelete="RESTRICT"))
    artifact_section_id: Mapped[str] = mapped_column(
        ForeignKey("artifact_section.id", ondelete="RESTRICT")
    )
    outcome: Mapped[str] = mapped_column(String(30))
    failure_category: Mapped[str | None] = mapped_column(String(50))
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    __table_args__ = (
        CheckConstraint(_in("outcome", SECTION_OUTCOMES), name="section_outcome_known"),
        CheckConstraint(
            "failure_category IS NULL OR " + _in("failure_category", ANALYSIS_FAILURE_CATEGORIES),
            name="section_failure_category_known",
        ),
        CheckConstraint(
            "(outcome = 'failed' AND failure_category IS NOT NULL) OR "
            "(outcome <> 'failed' AND failure_category IS NULL)",
            name="section_failure_pairing",
        ),
        CheckConstraint("attempt_count >= 0", name="section_attempt_count_non_negative"),
        # Duplicate section results are a database-level refusal (D8).
        UniqueConstraint(
            "analysis_run_id", "artifact_section_id", name="uq_section_result_run_section"
        ),
        Index("ix_section_result_section", "artifact_section_id"),
    )


class AnalysisRunSectionTarget(Base):
    """One supplied candidate target of one (run, section) call, persisted
    BEFORE any LLM call (spec §3.3).

    The auditable record of what was actually supplied: the ground truth
    for out-of-set rejection (acceptance case A3 / validator V3) and the
    per-target relevance record behind D-019's analysis-incomplete signal.
    Rows are written for every section that reaches retrieval, regardless
    of the section's later outcome. `enhancement_id` NULL is a
    control-only target; SQLite treats NULLs as distinct, so the
    control-only and enhancement identities each get their own partial
    UNIQUE index -- two control-only rows for the same (run, section,
    control) refuse, while a control-only row and an enhancement row for
    the same section coexist."""

    __tablename__ = "analysis_run_section_target"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    analysis_run_id: Mapped[str] = mapped_column(ForeignKey("analysis_run.id", ondelete="RESTRICT"))
    artifact_section_id: Mapped[str] = mapped_column(
        ForeignKey("artifact_section.id", ondelete="RESTRICT")
    )
    control_id: Mapped[str] = mapped_column(ForeignKey("control.id", ondelete="RESTRICT"))
    #: NULL = control-only target.
    enhancement_id: Mapped[str | None] = mapped_column(
        ForeignKey("control_enhancement.id", ondelete="RESTRICT")
    )
    #: 0-based position in the assembled call.
    supplied_order: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    __table_args__ = (
        Index("ix_section_target_run_section", "analysis_run_id", "artifact_section_id"),
        Index("ix_section_target_control", "control_id"),
        Index("ix_section_target_enhancement", "enhancement_id"),
        # The NULL-correct uniqueness pair (spec §3.3).
        Index(
            "uq_section_target_control_only",
            "analysis_run_id",
            "artifact_section_id",
            "control_id",
            unique=True,
            sqlite_where=text("enhancement_id IS NULL"),
        ),
        Index(
            "uq_section_target_enhancement",
            "analysis_run_id",
            "artifact_section_id",
            "enhancement_id",
            unique=True,
            sqlite_where=text("enhancement_id IS NOT NULL"),
        ),
    )


class EmbeddingVector(Base):
    """One cached embedding under one embedding configuration (D-023, spec
    §3.4).

    A derived-data cache, not an evidence entity: it lives in the
    assessment database (the single sanctioned store) so vectors survive
    service restarts without re-embedding. `config_digest` keys the row
    to one embedding configuration -- vectors from different
    configurations are never compared; a digest mismatch means rebuild
    (and purge of the other digests' rows), fail-closed, no degraded
    mode. `subject_kind` selects the polymorphic `subject_id`:
    `control`/`enhancement` rows are derived from shared catalog-release
    reference text and carry `catalog_release_id`; `section` rows are
    derived from this artifact's immutable `artifact_section` content and
    do not. `vector` is little-endian float32, `len(vector) ==
    dimension * 4`."""

    __tablename__ = "embedding_vector"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    config_digest: Mapped[str] = mapped_column(String(64))
    subject_kind: Mapped[str] = mapped_column(String(12))
    subject_id: Mapped[str] = mapped_column(String(64))
    catalog_release_id: Mapped[str | None] = mapped_column(String(64))
    dimension: Mapped[int] = mapped_column(Integer)
    vector: Mapped[bytes] = mapped_column(LargeBinary)
    embedded_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    __table_args__ = (
        CheckConstraint(
            _in("subject_kind", EMBEDDING_SUBJECT_KINDS), name="embedding_vector_kind_known"
        ),
        CheckConstraint("dimension > 0", name="embedding_vector_dimension_positive"),
        CheckConstraint(
            "(subject_kind IN ('control', 'enhancement') AND catalog_release_id IS NOT NULL) OR "
            "(subject_kind = 'section' AND catalog_release_id IS NULL)",
            name="embedding_vector_release_pairing",
        ),
        # One vector per (configuration, subject); the purge path keys on
        # the digest index below.
        UniqueConstraint(
            "config_digest", "subject_kind", "subject_id", name="uq_embedding_vector_subject"
        ),
        Index("ix_embedding_vector_digest", "config_digest"),
    )


# --- Sprint 8: mapping candidates (migration 0009, docs/DATABASE.md §13) -------

#: COMPLIANCE_MODEL §3 relationship vocabulary. Single source of truth:
#: migration 0009, the (upcoming) deterministic validator and the TS
#: constant mirror all import this tuple -- never a second copy.
RELATIONSHIP_TYPES: tuple[str, ...] = (
    "SUPPORTS",
    "PARTIALLY_SUPPORTS",
    "REFERENCES",
    "CONFLICTS_WITH",
)
#: D-015: where a candidate came from. `ai` rows carry run + confidence +
#: retrieval-method provenance; `analyst_manual` rows carry none of the
#: three (the pairing CHECK).
MAPPING_SOURCES: tuple[str, ...] = ("ai", "analyst_manual")
#: Closed retrieval provenance vocabulary. Sprint 8 code writes only
#: 'hybrid' (the fail-closed start guarantees both signals); the other
#: values are reserved vocabulary for owner-approved degraded modes, so
#: provenance stays auditable if they are ever legalized (spec §3.5).
RETRIEVAL_METHODS: tuple[str, ...] = (
    "hybrid",
    "embedding_only",
    "lexical_only",
    "lexical_fallback",
)
#: D-024 analyst decision statuses. A candidate with no decision row is
#: `needs_review` by definition; AI output never auto-approves (T-20).
DECISION_STATUSES: tuple[str, ...] = ("approved", "rejected", "needs_review")
#: Fixed local placeholder identity for analyst decisions -- UNVERIFIED:
#: V0.1 has no user accounts, so `decided_by` carries no real-world claim
#: (D-024).
LOCAL_ANALYST_ID = "local-analyst"
#: Upper bounds shared by the API validation layer and the CHECK
#: constraints, so the database rejects what the API would reject.
REASONING_SUMMARY_MAX = 2000
DECISION_NOTES_MAX = 2000


class MappingCandidate(Base):
    """One evidence-to-control mapping awaiting analyst review (Sprint 8,
    spec §3.5).

    AI output is never authoritative (T-20): a candidate starts
    `needs_review` and `confidence` is an untrusted, model-reported,
    display-only signal that gates no action. Provenance is enforced at
    the database boundary by the D-015 pairing CHECK: an `ai` row MUST
    carry its analysis run, a bounded confidence and a retrieval method;
    an `analyst_manual` row MUST carry none of the three. The confidence
    RANGE on `ai` rows is owned by the deterministic validator at the
    application layer (S8-05) -- the grammar never enforces numeric
    ranges -- while the pairing CHECK keeps the same bounds as a
    database backstop.

    Rows are immutable once created (COMPLIANCE_MODEL §4, trigger
    `trg_mapping_candidate_immutable`): re-analysis creates new rows,
    never edits, and analyst review appends `AnalystDecision` rows. The
    D-024 referential invariants are trigger-enforced: the target
    control's framework must match the artifact's assessment framework
    (`trg_mapping_candidate_framework_match`), an enhancement target must
    belong to `control_id` (`trg_mapping_candidate_enhancement_ownership`)
    and an `ai` row's run must have analyzed this artifact
    (`trg_mapping_candidate_run_ownership`)."""

    __tablename__ = "mapping_candidate"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(ForeignKey("artifact.id", ondelete="RESTRICT"))
    #: Required iff `source = 'ai'` (pairing CHECK); anchors the run's
    #: D-013/D-023 configuration-identity provenance to the candidate.
    analysis_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("analysis_run.id", ondelete="RESTRICT")
    )
    source: Mapped[str] = mapped_column(String(20))
    control_id: Mapped[str] = mapped_column(ForeignKey("control.id", ondelete="RESTRICT"))
    #: NULL = control-only target; set, it must belong to `control_id`
    #: (trigger `trg_mapping_candidate_enhancement_ownership`).
    enhancement_id: Mapped[str | None] = mapped_column(
        ForeignKey("control_enhancement.id", ondelete="RESTRICT")
    )
    relationship_type: Mapped[str] = mapped_column(String(24))
    #: Model-reported, display-only (T-20); [0.0, 1.0] on `ai` rows via
    #: the pairing CHECK, NULL on `analyst_manual` rows.
    confidence: Mapped[float | None] = mapped_column(Float)
    #: Model text for `ai` rows, analyst text for `analyst_manual` rows.
    reasoning_summary: Mapped[str | None] = mapped_column(Text)
    #: Closed retrieval vocabulary (NULL for `analyst_manual` rows).
    retrieval_method: Mapped[str | None] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    __table_args__ = (
        CheckConstraint(_in("source", MAPPING_SOURCES), name="mapping_candidate_source_known"),
        CheckConstraint(
            _in("relationship_type", RELATIONSHIP_TYPES), name="relationship_type_known"
        ),
        CheckConstraint(
            "(source = 'ai' AND analysis_run_id IS NOT NULL AND confidence IS NOT NULL "
            "AND confidence >= 0.0 AND confidence <= 1.0 AND retrieval_method IS NOT NULL) OR "
            "(source = 'analyst_manual' AND analysis_run_id IS NULL AND confidence IS NULL "
            "AND retrieval_method IS NULL)",
            name="mapping_candidate_source_pairing",
        ),
        CheckConstraint(
            f"reasoning_summary IS NULL OR length(reasoning_summary) <= {REASONING_SUMMARY_MAX}",
            name="reasoning_summary_bounded",
        ),
        CheckConstraint(
            "retrieval_method IS NULL OR " + _in("retrieval_method", RETRIEVAL_METHODS),
            name="retrieval_method_known",
        ),
        # The two core review queries (DATABASE.md §5): candidates for one
        # artifact, and candidates for one target (control/enhancement),
        # plus run-anchored provenance reads.
        Index("ix_mapping_candidate_artifact", "artifact_id"),
        Index("ix_mapping_candidate_control", "control_id"),
        Index("ix_mapping_candidate_enhancement", "enhancement_id"),
        Index("ix_mapping_candidate_run", "analysis_run_id"),
    )


class MappingCandidateSection(Base):
    """One evidence citation behind one mapping candidate (spec §3.5).

    The composite primary key IS the D-024 #6 citation uniqueness: the
    same (candidate, section) pair can never be cited twice. The cited
    section must belong to the candidate's artifact -- different chains,
    so not expressible as a plain FK; trigger
    `trg_candidate_section_same_artifact` refuses cross-artifact
    citations (T-16's concrete mechanism). Locators are resolved at read
    time from the immutable `artifact_section` row."""

    __tablename__ = "mapping_candidate_section"

    mapping_candidate_id: Mapped[str] = mapped_column(
        ForeignKey("mapping_candidate.id", ondelete="RESTRICT"), primary_key=True
    )
    artifact_section_id: Mapped[str] = mapped_column(
        ForeignKey("artifact_section.id", ondelete="RESTRICT"), primary_key=True
    )

    __table_args__ = (Index("ix_mapping_candidate_section_section", "artifact_section_id"),)


class AnalystDecision(Base):
    """One append-only analyst decision about one mapping candidate
    (D-024, spec §3.5).

    The per-candidate `revision` is the authoritative ordering key: the
    current status is the max-revision row, never max-`decided_at`
    (`decided_at` is descriptive audit metadata only). UNIQUE (candidate,
    revision) makes a lost-update writer fail at the database instead of
    silently overwriting (the optimistic-concurrency backstop behind the
    `expected_revision` write path). Rows are insert-only: trigger
    `trg_analyst_decision_append_only` refuses every UPDATE and every
    DELETE (SQLite triggers are single-event, so the rule is two trigger
    objects sharing one message -- the UPDATE arm carries the spec's
    name)."""

    __tablename__ = "analyst_decision"

    id: Mapped[str] = mapped_column(String(ID_MAX), primary_key=True)
    mapping_candidate_id: Mapped[str] = mapped_column(
        ForeignKey("mapping_candidate.id", ondelete="RESTRICT")
    )
    #: Per-candidate monotonic, starting at 1; the ordering key (D-024).
    revision: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))
    #: Fixed `LOCAL_ANALYST_ID` placeholder -- UNVERIFIED identity (D-024).
    decided_by: Mapped[str] = mapped_column(String(100))
    notes: Mapped[str | None] = mapped_column(Text)
    #: Descriptive audit metadata ONLY -- never the ordering key (D-024).
    decided_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    __table_args__ = (
        CheckConstraint(_in("status", DECISION_STATUSES), name="analyst_decision_status_known"),
        CheckConstraint("revision >= 1", name="analyst_decision_revision_positive"),
        CheckConstraint(
            f"notes IS NULL OR length(notes) <= {DECISION_NOTES_MAX}",
            name="analyst_decision_notes_bounded",
        ),
        # One decision per (candidate, revision); current status is the
        # max-revision row.
        UniqueConstraint("mapping_candidate_id", "revision", name="uq_analyst_decision_revision"),
    )
