"""The D-023 embedding index: config identity, read-through vector cache,
rebuild + purge, and the pure-Python similarity math (S8_SPEC §4.4).

Vectors live in the `embedding_vector` table (migration 0008) keyed by a
**config-identity digest**: SHA-256 over the canonical JSON of the
backend, the model identity (weights sha256 for a local model; endpoint
registry id + normalized base_url for an external endpoint), the pinned
embedding dimensions, the normalization, the similarity metric, and
`EMBEDDING_PREPROCESSING_VERSION` (the §4.2 input-assembly/cap rule).
Any change → different digest → the old index is incompatible (D-023).

Cross-config rule (D-023, absolute): vectors are only ever read/written
under ONE digest — the run's. A digest mismatch means "no index for this
config": rebuild, never compare. After a successful rebuild the other
digests' rows are purged (bounded storage; old vectors are recomputable),
so comparing vectors from different configs is structurally impossible.

Rebuild flow (fail-closed, §4.4): a read phase finds the missing/
inconsistent subjects; the embed calls then run OUTSIDE any transaction
(provider I/O never holds the DB write lock); the results are inserted in
ONE `BEGIN IMMEDIATE` transaction that also purges the other digests'
rows. A provider death or an inconsistent stored row raises
`EmbeddingIndexError('embedding_index_unavailable')` — the sanitized
failure S8-05 maps to the run-startup stop reason (the §11 startup-failure
path itself is S8-05's; this module only exposes the typed error).

No numpy, no new dependencies: the similarity math is pure Python over
`tuple[float, ...]` vectors; blobs are little-endian float32.
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from controlgauge_service.db import Database
from controlgauge_service.db.models import (
    EMBEDDING_NORMALIZATIONS,
    EMBEDDING_SIMILARITY_METRICS,
    EMBEDDING_SUBJECT_KINDS,
    ENDPOINT_BACKENDS,
    EmbeddingVector,
)
from controlgauge_service.model_runtime.protocols import EmbeddingCapable

from .framework_text import FrameworkTextSnapshot

__all__ = [
    "EMBEDDING_CHARS_PER_TOKEN",
    "EMBEDDING_PREPROCESSING_VERSION",
    "EMBEDDING_INDEX_ERROR_CATEGORIES",
    "EmbeddingConfigIdentity",
    "EmbeddingIndexError",
    "EmbeddingIndexStats",
    "VectorSubject",
    "blob_to_vector",
    "cap_embedding_input",
    "config_digest",
    "cosine_similarity",
    "dot_product",
    "embedding_char_budget",
    "ensure_vectors",
    "load_vectors",
    "needed_subjects",
    "similarity",
    "vector_to_blob",
]

#: Covers the §4.2 input-assembly/cap rule: control input = assembled
#: official text; enhancement input = parent control title + enhancement
#: title + assembled text; section input = `artifact_section.content`
#: verbatim (trimmed); over-limit inputs are head-capped at a char budget
#: derived from the model's declared limit. Any change to that rule bumps
#: this version, which changes every config digest and forces a rebuild
#: (D-023) — old vectors are recomputable, never compared across rules.
#: Version 2 (S8-10): the cap is now actually WIRED — the coordinator
#: derives the budget from the provider's declared context
#: (`embedding_char_budget`) and passes it to every `ensure_vectors` call,
#: and the local embedding launch pins `--ubatch-size` to the declared
#: context. Version 1 shipped the `max_input_chars` seam uncapped
#: (both call sites passed None), which the S8-10 live integration
#: battery caught failing against the real child.
EMBEDDING_PREPROCESSING_VERSION = "2"

#: The §4.2 char-budget estimate: chars per token for the head-cap
#: derivation. 4 is the repo's established estimate (`EVAL_CHARS_PER_TOKEN`,
#: prompt.py) and conservative for ordinary prose on the pinned embedding
#: model (measured ~6.3 chars/token on repetitive filler, S8-10). A text
#: whose TRUE token density is worse than the estimate can still exceed the
#: declared context at the cap; that fails closed at the provider
#: (`embedding_index_unavailable` / `embedding_failed`) — never a silent
#: truncation beyond this single recorded cap (§4.2).
EMBEDDING_CHARS_PER_TOKEN = 4

#: The sanitized categories this module's typed error may carry (both are
#: members of the closed `ANALYSIS_FAILURE_CATEGORIES`). The index itself
#: raises `embedding_index_unavailable` (§4.4: the index could not be
#: built or verified); `embedding_failed` is reserved for S8-05's
#: mid-section mapping of the §4.6 table using the same type.
EMBEDDING_INDEX_ERROR_CATEGORIES = ("embedding_index_unavailable", "embedding_failed")

#: Read/query chunk size: keeps every `IN` clause comfortably under
#: SQLite's legacy 999 bind-parameter ceiling (the release's target set
#: can exceed 1000 controls + enhancements).
_CHUNK = 400


class EmbeddingIndexError(Exception):
    """An embedding-index failure with a fixed sanitized category (T-10).

    Validated against `EMBEDDING_INDEX_ERROR_CATEGORIES` at construction.
    The message is the category alone — never a provider message, a path,
    or any text content.
    """

    def __init__(self, category: str) -> None:
        if category not in EMBEDDING_INDEX_ERROR_CATEGORIES:
            raise ValueError(f"unknown embedding-index failure category: {category!r}")
        self.category = category
        super().__init__(category)


@dataclass(frozen=True)
class EmbeddingConfigIdentity:
    """The embedding configuration whose identity the digest pins (§4.4).

    Exactly one model identity is set: `weights_sha256` for a
    `local_model` (the supervised child's weights), or `endpoint_id` +
    `endpoint_base_url` for an `external_endpoint` (the registry row's id
    and its normalized `scheme://host:port` base URL). Constructing a
    half-specified identity is a contract violation and is refused here —
    the digest must never be computed over an ambiguous identity.
    """

    backend: str
    provider_kind: str  # 'local_model' | 'external_endpoint'
    weights_sha256: str | None
    endpoint_id: str | None
    endpoint_base_url: str | None
    dimensions: int
    normalization: str  # 'none' | 'l2'
    similarity_metric: str  # 'cosine' | 'dot_product'

    def __post_init__(self) -> None:
        if self.backend not in ENDPOINT_BACKENDS:
            raise ValueError(f"unknown embedding backend: {self.backend!r}")
        if self.provider_kind == "local_model":
            if not self.weights_sha256:
                raise ValueError("a local_model identity requires the weights sha256")
            if self.endpoint_id is not None or self.endpoint_base_url is not None:
                raise ValueError("a local_model identity must not carry endpoint fields")
        elif self.provider_kind == "external_endpoint":
            if not self.endpoint_id or not self.endpoint_base_url:
                raise ValueError(
                    "an external_endpoint identity requires the registry id and base_url"
                )
            if self.weights_sha256 is not None:
                raise ValueError("an external_endpoint identity must not carry a weights digest")
        else:
            raise ValueError(f"unknown embedding provider kind: {self.provider_kind!r}")
        if self.dimensions <= 0:
            raise ValueError("embedding dimensions must be positive")
        if self.normalization not in EMBEDDING_NORMALIZATIONS:
            raise ValueError(f"unknown embedding normalization: {self.normalization!r}")
        if self.similarity_metric not in EMBEDDING_SIMILARITY_METRICS:
            raise ValueError(f"unknown embedding similarity metric: {self.similarity_metric!r}")


def _normalized_base_url(base_url: str) -> str:
    """The digest's base-url form. Idempotent on the registry's normalized
    `scheme://host:port` shape; a trailing slash must never fork a second
    digest for the same server."""
    return base_url.strip().rstrip("/")


def config_digest(identity: EmbeddingConfigIdentity) -> str:
    """The `embedding_config_version` / `config_digest` value (§4.4):
    SHA-256 over the canonical JSON of every identity input plus
    `EMBEDDING_PREPROCESSING_VERSION`. Canonical form (sorted keys, no
    whitespace, ASCII) makes the digest byte-stable across processes."""
    if identity.provider_kind == "local_model":
        model_identity: dict[str, str] = {
            "kind": "local_model",
            "weights_sha256": identity.weights_sha256 or "",
        }
    else:
        model_identity = {
            "kind": "external_endpoint",
            "endpoint_id": identity.endpoint_id or "",
            "base_url": _normalized_base_url(identity.endpoint_base_url or ""),
        }
    payload = {
        "backend": identity.backend,
        "embedding_dimensions": identity.dimensions,
        "embedding_normalization": identity.normalization,
        "embedding_similarity_metric": identity.similarity_metric,
        "model_identity": model_identity,
        "preprocessing_version": EMBEDDING_PREPROCESSING_VERSION,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def cap_embedding_input(text: str, max_chars: int | None) -> str:
    """The §4.2 head-cap: embedding input is never silently truncated
    beyond this single deterministic, recorded cap — the head of the text
    at the caller's char budget (derived from the model's declared limit;
    the derivation is `embedding_char_budget`). `None` means no cap. The
    cap RULE is part of `EMBEDDING_PREPROCESSING_VERSION`, so changing it
    forces a rebuild."""
    if max_chars is None:
        return text
    if max_chars < 0:
        raise ValueError("embedding input char budget must not be negative")
    return text[:max_chars]


def embedding_char_budget(context_tokens: int | None) -> int | None:
    """The §4.2 head-cap char budget derived from the model's DECLARED
    context limit: `context_tokens x EMBEDDING_CHARS_PER_TOKEN`. `None`
    (uncapped) when the limit is unknown — an external endpoint reports
    `context_tokens == 0` (the S7 Fix-0 semantics: 0 = "not reported") and
    owns its own input limits; trimming against a fabricated budget would
    be a lie about where the cap came from. The callers (S8-05's
    coordinator, both `ensure_vectors` call sites) pass the result as
    `max_input_chars`; an oversized unknown-limit input then fails closed
    at the provider instead of being silently trimmed."""
    if context_tokens is None or context_tokens <= 0:
        return None
    return context_tokens * EMBEDDING_CHARS_PER_TOKEN


def vector_to_blob(vector: Sequence[float]) -> bytes:
    """Pack a vector as little-endian float32 (the `embedding_vector.blob`
    storage format, §3.4)."""
    return struct.pack(f"<{len(vector)}f", *vector)


def blob_to_vector(blob: bytes, dimension: int) -> tuple[float, ...]:
    """Unpack a stored blob, failing closed on any length inconsistency
    (`len(blob) == dimension * 4` must hold; a corrupted row is never
    silently reused)."""
    if len(blob) != dimension * 4:
        raise EmbeddingIndexError("embedding_index_unavailable")
    return struct.unpack(f"<{dimension}f", blob)


def dot_product(a: Sequence[float], b: Sequence[float]) -> float:
    """Pure-Python dot product. A dimension mismatch raises the typed
    error — two vectors of different configurations must never be
    silently zipped into a shorter comparison (D-023)."""
    if len(a) != len(b):
        raise EmbeddingIndexError("embedding_index_unavailable")
    return sum((x * y for x, y in zip(a, b, strict=True)), 0.0)


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Pure-Python cosine. A zero-norm vector has undefined direction; the
    pinned treatment is 0.0 (no similarity signal — documented, unit-
    tested), never a division-by-zero and never an exception."""
    if len(a) != len(b):
        raise EmbeddingIndexError("embedding_index_unavailable")
    norm_a = math.sqrt(sum((x * x for x in a), 0.0))
    norm_b = math.sqrt(sum((x * x for x in b), 0.0))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot_product(a, b) / (norm_a * norm_b)


def similarity(a: Sequence[float], b: Sequence[float], metric: str) -> float:
    """The configured similarity between two vectors produced under ONE
    config digest (the cross-config comparison class cannot occur by
    construction; a dimension mismatch still fails closed)."""
    if metric == "cosine":
        return cosine_similarity(a, b)
    if metric == "dot_product":
        return dot_product(a, b)
    raise ValueError(f"unknown embedding similarity metric: {metric!r}")


@dataclass(frozen=True)
class VectorSubject:
    """One subject that may need a vector: what it is, and the exact
    §4.2 input text its vector was/would be computed from."""

    kind: str  # 'control' | 'enhancement' | 'section'
    subject_id: str
    #: Set for control/enhancement rows (catalog reference data); None for
    #: sections (the CHECK `embedding_vector_release_pairing` pins this).
    catalog_release_id: str | None
    text: str


def needed_subjects(
    snapshot: FrameworkTextSnapshot,
    section_texts: Sequence[tuple[str, str]],
) -> tuple[VectorSubject, ...]:
    """The complete-set definition (§4.4): every target of the release
    with non-empty §4.2 embedding input, plus every section of the run's
    artifact with content verbatim (trimmed).

    Two documented pins: (a) "non-empty text" is evaluated on the §4.2
    EMBEDDING input — so a parts-less enhancement whose titles survive has
    a title-only vector, while a parts-less control (whose input IS its
    assembled text) has none and stays lexical-only (§4.3's no-vector
    path); (b) every section is needed — Sprint 4's parser never emits
    blank sections (`evidence/parsers.py` refuses blank content), and the
    literal rule is implemented verbatim.
    """
    subjects: list[VectorSubject] = []
    for target in snapshot.targets:
        if target.embedding_input.strip():
            subjects.append(
                VectorSubject(
                    kind=target.subject_kind,
                    subject_id=target.vector_subject_id,
                    catalog_release_id=snapshot.catalog_release_id,
                    text=target.embedding_input,
                )
            )
    for section_id, content in section_texts:
        subjects.append(
            VectorSubject(
                kind="section",
                subject_id=section_id,
                catalog_release_id=None,
                text=content.strip(),
            )
        )
    return tuple(subjects)


@dataclass(frozen=True)
class EmbeddingIndexStats:
    """What one `ensure_vectors` call did — sanitized counts only (T-10)."""

    #: Needed subjects already present under the digest with a consistent
    #: dimension (cache hits).
    cached: int
    #: Vectors computed now and inserted.
    embedded: int
    #: Rows of OTHER digests purged after the successful rebuild.
    purged: int


def ensure_vectors(
    database: Database,
    provider: EmbeddingCapable,
    identity: EmbeddingConfigIdentity,
    subjects: Sequence[VectorSubject],
    *,
    max_input_chars: int | None = None,
) -> EmbeddingIndexStats:
    """Bring the index to the complete set for `identity` (§4.4).

    Read phase (no write lock): the stored rows under the run's digest are
    checked for the needed subjects — a stored row whose dimension
    differs from the config's, or whose blob length is inconsistent, is a
    fail-closed `embedding_index_unavailable` (never silently reused).
    Embed phase (NO transaction — provider I/O never holds the write
    lock): each miss is head-capped and embedded; a fresh vector whose
    length differs from the config's dimensions is the same fail-closed
    refusal, and a provider failure is wrapped as the sanitized typed
    error (§4.4's rebuild-failure path; S8-05 maps it to the run-startup
    stop reason). Write phase (ONE `BEGIN IMMEDIATE` transaction): the
    new rows are inserted and every row of a DIFFERENT digest is purged —
    all-or-nothing, so a mid-rebuild failure leaves the previous index
    exactly as it was.

    The provider is the caller-resolved `EmbeddingCapable` (S8-05 pulls it
    from the manager after the §4.5 guards; this module deliberately does
    no provider guards). The purge assumes the single-coordinator-writer
    design (spec §2.2): two concurrent rebuilds under different digests
    would purge each other — a configuration the executor makes
    impossible.
    """
    digest = config_digest(identity)
    needed: dict[tuple[str, str], VectorSubject] = {
        (subject.kind, subject.subject_id): subject for subject in subjects
    }
    _validate_subject_kinds(needed)

    # --- read phase (no write lock) -------------------------------------
    with database.session() as session:
        stored = _stored_rows(session, digest, needed, identity.dimensions)
        stale_rows = _count_other_digest_rows(session, digest)

    missing = [
        subject for subject in needed.values() if (subject.kind, subject.subject_id) not in stored
    ]
    if not missing and stale_rows == 0:
        return EmbeddingIndexStats(cached=len(needed), embedded=0, purged=0)

    # --- embed phase (NO transaction: provider I/O never under a DB tx) --
    new_vectors: list[tuple[VectorSubject, tuple[float, ...]]] = []
    for subject in missing:
        text = cap_embedding_input(subject.text, max_input_chars)
        try:
            vector = tuple(provider.embed(text))
        except Exception as exc:
            # Every provider failure (timeout, transport, child death, a
            # broken fake) is the same sanitized rebuild-failure outcome
            # (§4.4); the cause rides the chain for debugging only.
            raise EmbeddingIndexError("embedding_index_unavailable") from exc
        if len(vector) != identity.dimensions:
            raise EmbeddingIndexError("embedding_index_unavailable")
        new_vectors.append((subject, vector))

    # --- write phase (ONE BEGIN IMMEDIATE: inserts + purge, atomic) ------
    try:
        with database.session(write=True) as session:
            for subject, vector in new_vectors:
                session.add(
                    EmbeddingVector(
                        id=uuid.uuid4().hex,
                        config_digest=digest,
                        subject_kind=subject.kind,
                        subject_id=subject.subject_id,
                        catalog_release_id=subject.catalog_release_id,
                        dimension=identity.dimensions,
                        vector=vector_to_blob(vector),
                    )
                )
            purged = _purge_other_digests(session, digest)
    except IntegrityError as exc:
        # A concurrent writer inserted the same (digest, kind, id) between
        # the read and write phases. Single-coordinator design says this
        # is a contract violation; fail closed (a fresh run rebuilds).
        raise EmbeddingIndexError("embedding_index_unavailable") from exc
    return EmbeddingIndexStats(
        cached=len(needed) - len(missing), embedded=len(new_vectors), purged=purged
    )


def load_vectors(
    database: Database,
    *,
    config_digest: str,
    pairs: Sequence[tuple[str, str]],
    dimensions: int,
) -> dict[str, tuple[float, ...]]:
    """Read the stored vectors for `(subject_kind, subject_id)` pairs under
    ONE digest (D-023: every read is keyed by the digest; a vector stored
    under another digest is invisible here). Rows with an inconsistent
    dimension or blob fail closed — never silently reused. Absent subjects
    are simply missing from the result (the caller's no-vector path)."""
    if dimensions <= 0:
        raise ValueError("vector dimensions must be positive")
    by_kind: dict[str, list[str]] = {}
    for kind, subject_id in pairs:
        by_kind.setdefault(kind, []).append(subject_id)
    vectors: dict[str, tuple[float, ...]] = {}
    with database.session() as session:
        for kind, subject_ids in by_kind.items():
            for chunk in _chunks(subject_ids):
                rows: Any = session.execute(
                    select(
                        EmbeddingVector.subject_id,
                        EmbeddingVector.dimension,
                        EmbeddingVector.vector,
                    ).where(
                        EmbeddingVector.config_digest == config_digest,
                        EmbeddingVector.subject_kind == kind,
                        EmbeddingVector.subject_id.in_(chunk),
                    )
                ).all()
                for subject_id, dimension, blob in rows:
                    if dimension != dimensions:
                        raise EmbeddingIndexError("embedding_index_unavailable")
                    vectors[subject_id] = blob_to_vector(blob, dimension)
    return vectors


# --- internals -------------------------------------------------------------


def _validate_subject_kinds(needed: dict[tuple[str, str], VectorSubject]) -> None:
    for kind, _subject_id in needed:
        if kind not in EMBEDDING_SUBJECT_KINDS:
            raise ValueError(f"unknown embedding subject kind: {kind!r}")


def _stored_rows(
    session: Session,
    digest: str,
    needed: dict[tuple[str, str], VectorSubject],
    config_dimensions: int,
) -> dict[tuple[str, str], int]:
    """(kind, id) -> stored dimension for every needed subject that has a
    consistent row under the digest, queried per kind in chunks (the
    `uq_embedding_vector_subject` index makes each chunk seekable).

    Fail closed (never silently reused): a stored row whose dimension
    differs from the config's, or whose blob length contradicts its own
    dimension column, raises the typed error immediately."""
    by_kind: dict[str, list[str]] = {kind: [] for kind, _ in needed}
    for kind, subject_id in needed:
        by_kind[kind].append(subject_id)
    found: dict[tuple[str, str], int] = {}
    for kind, subject_ids in by_kind.items():
        for chunk in _chunks(subject_ids):
            rows: Any = session.execute(
                select(
                    EmbeddingVector.subject_id,
                    EmbeddingVector.dimension,
                    EmbeddingVector.vector,
                ).where(
                    EmbeddingVector.config_digest == digest,
                    EmbeddingVector.subject_kind == kind,
                    EmbeddingVector.subject_id.in_(chunk),
                )
            ).all()
            for subject_id, dimension, blob in rows:
                if dimension != config_dimensions or len(blob) != dimension * 4:
                    raise EmbeddingIndexError("embedding_index_unavailable")
                found[(kind, subject_id)] = dimension
    return found


def _count_other_digest_rows(session: Session, digest: str) -> int:
    total: Any = session.scalar(
        select(func.count())
        .select_from(EmbeddingVector)
        .where(EmbeddingVector.config_digest != digest)
    )
    return int(total or 0)


def _purge_other_digests(session: Session, digest: str) -> int:
    """Delete every row of a DIFFERENT digest (D-023: after a successful
    rebuild only the current config's vectors exist). Returns the count
    for the sanitized stats."""
    result = session.execute(delete(EmbeddingVector).where(EmbeddingVector.config_digest != digest))
    return int(getattr(result, "rowcount", 0) or 0)


def _chunks(values: list[str]) -> list[list[str]]:
    return [values[i : i + _CHUNK] for i in range(0, len(values), _CHUNK)]
