"""S8-04 tests for the D-023 embedding index (`analysis/embedindex.py`,
S8_SPEC §4.4): the config-identity digest (stability + per-input
sensitivity), the read-through cache with its ONE-transaction rebuild +
purge, fail-closed dimension/corruption refusals, cross-config
never-compared isolation, and the pure-Python similarity goldens.

The fake embedding provider is a stub `EmbeddingCapable` (this module has
NO manager guards — §4.5 is S8-05's); one test additionally drives it
through the real `ModelRuntimeManager.attach` path to prove the S8-05
seam.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from controlgauge_service.analysis.embedindex import (
    EMBEDDING_CHARS_PER_TOKEN,
    EMBEDDING_PREPROCESSING_VERSION,
    EmbeddingConfigIdentity,
    EmbeddingIndexError,
    EmbeddingIndexStats,
    VectorSubject,
    blob_to_vector,
    cap_embedding_input,
    config_digest,
    cosine_similarity,
    dot_product,
    embedding_char_budget,
    ensure_vectors,
    load_vectors,
    needed_subjects,
    similarity,
    vector_to_blob,
)
from controlgauge_service.analysis.framework_text import FrameworkTextSnapshot, TargetText
from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.models import Assessment, EmbeddingVector, Framework
from controlgauge_service.model_runtime.errors import ModelRuntimeError
from controlgauge_service.model_runtime.manager import ModelRuntimeManager
from controlgauge_service.model_runtime.protocols import (
    HealthStatus,
    ModelDescriptor,
)

_MARKED_TEXT = "ZZ-SECRET-CONTROL-PROSE-ZZ"  # T-10 tripwire: never in any error


class _FakeEmbeddingProvider:
    """A stub `EmbeddingCapable`: deterministic vectors per input text
    (scripted map first, else a repeatable hash-derived vector), a call
    recorder, and failure injection."""

    def __init__(
        self,
        *,
        model_id: str = "mf-embedding",
        dimensions: int = 4,
        scripted: dict[str, list[float]] | None = None,
        fail_on_text: str | None = None,
        wrong_dimension_on_text: str | None = None,
    ) -> None:
        self.descriptor = ModelDescriptor(
            model_id=model_id,
            display_name="Test Embedder",
            role="embedding",
            context_tokens=0,
            embedding_dimensions=dimensions,
        )
        self.dimensions = dimensions
        self.scripted = scripted or {}
        self.fail_on_text = fail_on_text
        self.wrong_dimension_on_text = wrong_dimension_on_text
        self.calls: list[str] = []

    @property
    def model_id(self) -> str:
        return self.descriptor.model_id

    def embed(self, text: str) -> list[float]:
        self.calls.append(text)
        if self.fail_on_text is not None and text == self.fail_on_text:
            raise ModelRuntimeError("transport_error")
        if self.wrong_dimension_on_text is not None and text == self.wrong_dimension_on_text:
            return [0.5] * (self.dimensions + 1)
        scripted = self.scripted.get(text)
        if scripted is not None:
            return list(scripted)
        # Repeatable deterministic fallback: one nonzero dim derived from
        # the text length, unit length elsewhere.
        vector = [0.0] * self.dimensions
        vector[len(text) % self.dimensions] = 1.0 + (len(text) % 7) / 10.0
        return vector

    def stop(self) -> None:
        return None

    def health_check(self) -> HealthStatus:
        return HealthStatus(state="ready")

    def describe(self) -> ModelDescriptor:
        return self.descriptor


def _identity(
    *,
    backend: str = "llama_cpp",
    provider_kind: str = "local_model",
    weights_sha256: str | None = "a" * 64,
    endpoint_id: str | None = None,
    endpoint_base_url: str | None = None,
    dimensions: int = 4,
    normalization: str = "l2",
    similarity_metric: str = "cosine",
) -> EmbeddingConfigIdentity:
    return EmbeddingConfigIdentity(
        backend=backend,
        provider_kind=provider_kind,
        weights_sha256=weights_sha256,
        endpoint_id=endpoint_id,
        endpoint_base_url=endpoint_base_url,
        dimensions=dimensions,
        normalization=normalization,
        similarity_metric=similarity_metric,
    )


def _snapshot(*targets: TargetText) -> FrameworkTextSnapshot:
    return FrameworkTextSnapshot(
        catalog_release_id="rel-1",
        framework_id="fw-1",
        framework_version="rev5",
        targets=tuple(targets),
    )


def _target(
    identifier: str,
    *,
    control_id: str = "c-1",
    enhancement_id: str | None = None,
    text: str = "access control prose",
) -> TargetText:
    return TargetText(
        control_id=control_id,
        enhancement_id=enhancement_id,
        identifier=identifier,
        title="Access Control",
        status=None,
        text=text,
        embedding_input=text,
    )


@pytest.fixture()
def database(tmp_path: Path) -> Iterator[Database]:
    db = initialize_database(tmp_path)
    try:
        yield db
    finally:
        db.dispose()


class TestConfigDigest:
    def test_golden_local_identity_digest(self) -> None:
        # Pins computed for the production-shaped 768-dimension identity
        # (the default here is deliberately small for the other tests).
        # Recomputed for preprocessing version 3 (S9-04: the §4.2 input
        # text now renders OSCAL parameters, PD-032).
        assert (
            config_digest(_identity(dimensions=768))
            == "a52937c84e1e3a39a92b61c7de1f11629af81529e6d4d99cc69437623ca9eb27"
        )

    def test_golden_endpoint_identity_digest(self) -> None:
        identity = _identity(
            backend="openai_compatible",
            provider_kind="external_endpoint",
            weights_sha256=None,
            endpoint_id="ep-1",
            endpoint_base_url="http://127.0.0.1:8081",
            dimensions=768,
        )
        assert (
            config_digest(identity)
            == "d6d2ad75c05c0deb546e403bfa59e7157d2af3bb5e68b1af075e3c0dbd4f7959"
        )

    def test_digest_is_stable_across_calls_and_processes(self) -> None:
        # Canonical JSON (sorted keys, no whitespace) => byte-stable.
        assert config_digest(_identity()) == config_digest(_identity())

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("backend", "openai_compatible"),
            ("weights_sha256", "b" * 64),
            ("dimensions", 8),
            ("normalization", "none"),
            ("similarity_metric", "dot_product"),
        ],
    )
    def test_every_identity_input_changes_the_digest(self, field: str, value: Any) -> None:
        baseline = config_digest(_identity())
        changed = config_digest(_identity(**{field: value}))
        assert changed != baseline

    def test_endpoint_identity_inputs_change_the_digest(self) -> None:
        baseline = config_digest(
            _identity(
                provider_kind="external_endpoint",
                weights_sha256=None,
                endpoint_id="ep-1",
                endpoint_base_url="http://127.0.0.1:8081",
            )
        )
        assert (
            config_digest(
                _identity(
                    provider_kind="external_endpoint",
                    weights_sha256=None,
                    endpoint_id="ep-2",
                    endpoint_base_url="http://127.0.0.1:8081",
                )
            )
            != baseline
        )
        assert (
            config_digest(
                _identity(
                    provider_kind="external_endpoint",
                    weights_sha256=None,
                    endpoint_id="ep-1",
                    endpoint_base_url="http://127.0.0.1:8082",
                )
            )
            != baseline
        )

    def test_base_url_trailing_slash_and_whitespace_do_not_fork_a_digest(self) -> None:
        plain = config_digest(
            _identity(
                provider_kind="external_endpoint",
                weights_sha256=None,
                endpoint_id="ep-1",
                endpoint_base_url="http://127.0.0.1:8081",
            )
        )
        sloshed = config_digest(
            _identity(
                provider_kind="external_endpoint",
                weights_sha256=None,
                endpoint_id="ep-1",
                endpoint_base_url="http://127.0.0.1:8081/",
            )
        )
        assert plain == sloshed

    def test_preprocessing_version_is_a_digest_input(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import controlgauge_service.analysis.embedindex as module

        baseline = config_digest(_identity())
        # Patch to a value DIFFERENT from the pinned current version (the
        # pin test above tracks it) — the digest must move with the rule
        # version whatever the current value is.
        monkeypatch.setattr(module, "EMBEDDING_PREPROCESSING_VERSION", "4")
        assert config_digest(_identity()) != baseline

    def test_identity_construction_is_fail_closed(self) -> None:
        with pytest.raises(ValueError, match="weights sha256"):
            _identity(weights_sha256=None)
        with pytest.raises(ValueError, match="endpoint fields"):
            _identity(endpoint_id="ep-1")
        with pytest.raises(ValueError, match="registry id and base_url"):
            _identity(provider_kind="external_endpoint", weights_sha256=None, endpoint_id="ep-1")
        with pytest.raises(ValueError, match="weights digest"):
            _identity(
                provider_kind="external_endpoint",
                weights_sha256="a" * 64,
                endpoint_id="ep-1",
                endpoint_base_url="http://127.0.0.1:8081",
            )
        with pytest.raises(ValueError, match="provider kind"):
            _identity(provider_kind="cloud_api")
        with pytest.raises(ValueError, match="backend"):
            _identity(backend="cloud_api")
        with pytest.raises(ValueError, match="dimensions"):
            _identity(dimensions=0)
        with pytest.raises(ValueError, match="normalization"):
            _identity(normalization="euclid")
        with pytest.raises(ValueError, match="similarity metric"):
            _identity(similarity_metric="euclidean")


class TestBlobAndSimilarityMath:
    def test_blob_roundtrip_keeps_float32_exact_values(self) -> None:
        vector = (0.5, -2.25, 1.0, 0.0)
        blob = vector_to_blob(vector)
        assert len(blob) == 4 * 4
        assert blob == struct.pack("<4f", *vector)  # little-endian float32
        assert blob_to_vector(blob, 4) == vector

    def test_blob_to_vector_fails_closed_on_corrupted_length(self) -> None:
        with pytest.raises(EmbeddingIndexError, match="embedding_index_unavailable"):
            blob_to_vector(struct.pack("<2f", 1.0, 2.0), 4)

    def test_cosine_goldens(self) -> None:
        assert cosine_similarity((1.0, 0.0), (1.0, 0.0)) == pytest.approx(1.0)
        assert cosine_similarity((1.0, 0.0), (0.0, 1.0)) == pytest.approx(0.0)
        assert cosine_similarity((1.0, 0.0), (-1.0, 0.0)) == pytest.approx(-1.0)
        assert cosine_similarity((2.0, 0.0), (5.0, 0.0)) == pytest.approx(1.0)
        assert cosine_similarity((1.0, 2.0), (3.0, 4.0)) == pytest.approx(
            11.0 / (math.sqrt(5.0) * math.sqrt(25.0))
        )

    def test_cosine_of_a_zero_norm_vector_is_pinned_zero(self) -> None:
        assert cosine_similarity((0.0, 0.0), (1.0, 1.0)) == 0.0
        assert cosine_similarity((1.0, 1.0), (0.0, 0.0)) == 0.0

    def test_dot_product_goldens(self) -> None:
        assert dot_product((1.0, 2.0), (3.0, 4.0)) == pytest.approx(11.0)
        assert dot_product((1.0, 0.0), (-1.0, 5.0)) == pytest.approx(-1.0)

    def test_dimension_mismatch_fails_closed(self) -> None:
        with pytest.raises(EmbeddingIndexError, match="embedding_index_unavailable"):
            dot_product((1.0, 2.0), (1.0, 2.0, 3.0))
        with pytest.raises(EmbeddingIndexError, match="embedding_index_unavailable"):
            cosine_similarity((1.0,), (1.0, 2.0))

    def test_similarity_dispatches_on_the_metric(self) -> None:
        assert similarity((1.0, 2.0), (3.0, 4.0), "dot_product") == pytest.approx(11.0)
        assert similarity((1.0, 2.0), (3.0, 4.0), "cosine") == pytest.approx(
            11.0 / (math.sqrt(5.0) * math.sqrt(25.0))
        )
        with pytest.raises(ValueError, match="unknown embedding similarity metric"):
            similarity((1.0,), (1.0,), "euclidean")


class TestCapAndNeededSubjects:
    def test_cap_is_a_deterministic_head_cap(self) -> None:
        assert cap_embedding_input("abcdefgh", 4) == "abcd"
        assert cap_embedding_input("abcdefgh", None) == "abcdefgh"
        assert cap_embedding_input("abc", 10) == "abc"
        assert cap_embedding_input("abc", 0) == ""
        with pytest.raises(ValueError, match="negative"):
            cap_embedding_input("abc", -1)

    def test_char_budget_is_derived_from_the_declared_context(self) -> None:
        """The §4.2 budget: declared context × the repo's chars-per-token
        estimate (the S8-10 wiring — the S8-05 seam stayed uncapped and
        the live battery caught the real child refusing oversized inputs)."""
        assert EMBEDDING_CHARS_PER_TOKEN == 4  # the EVAL_CHARS_PER_TOKEN precedent
        assert embedding_char_budget(2048) == 8192
        assert embedding_char_budget(1) == 4

    def test_char_budget_is_uncapped_when_the_limit_is_unknown(self) -> None:
        """An external endpoint reports `context_tokens == 0` (the S7
        Fix-0 semantics: 0 = "not reported") and owns its own input
        limits — the derivation must never fabricate a budget from a
        placeholder number (an oversized input then fails closed at the
        provider instead of being trimmed against a lie)."""
        assert embedding_char_budget(0) is None
        assert embedding_char_budget(None) is None
        assert embedding_char_budget(-5) is None

    def test_needed_subjects_cover_targets_with_input_and_all_sections(self) -> None:
        snapshot = _snapshot(
            _target("AC-1", control_id="c-1", text="control text"),
            _target("AC-1(1)", control_id="c-1", enhancement_id="e-1", text="enh text"),
            _target("AC-2", control_id="c-2", text="   "),  # blank input: excluded
        )
        subjects = needed_subjects(snapshot, [("s-1", "  section content  \n")])
        by_id = {subject.subject_id: subject for subject in subjects}
        assert set(by_id) == {"c-1", "e-1", "s-1"}
        assert by_id["c-1"].kind == "control"
        assert by_id["c-1"].catalog_release_id == "rel-1"
        assert by_id["e-1"].kind == "enhancement"
        assert by_id["e-1"].catalog_release_id == "rel-1"
        assert by_id["s-1"].kind == "section"
        assert by_id["s-1"].catalog_release_id is None
        assert by_id["s-1"].text == "section content"  # §4.2: content trimmed

    def test_a_parts_less_control_has_no_vector_but_a_titled_enhancement_does(self) -> None:
        # Documented §4.4 interpretation: the complete set is evaluated on
        # the §4.2 embedding input — a control's input IS its assembled
        # text (empty here => excluded), while an enhancement's input
        # carries the titles (non-empty => included).
        control = TargetText(
            control_id="c-1",
            enhancement_id=None,
            identifier="AC-1",
            title="Access Control",
            status=None,
            text="",
            embedding_input="",
        )
        enhancement = TargetText(
            control_id="c-1",
            enhancement_id="e-1",
            identifier="AC-1(1)",
            title="Enhancement",
            status=None,
            text="",
            embedding_input="Parent\nEnhancement\n",
        )
        subjects = needed_subjects(_snapshot(control, enhancement), [])
        assert [subject.subject_id for subject in subjects] == ["e-1"]


class TestEnsureVectors:
    def test_full_rebuild_embeds_every_needed_subject(self, database: Database) -> None:
        provider = _FakeEmbeddingProvider(dimensions=4)
        subjects = (
            VectorSubject("control", "c-1", "rel-1", "control text"),
            VectorSubject("section", "s-1", None, "section text"),
        )
        stats = ensure_vectors(database, provider, _identity(), subjects)
        assert stats == EmbeddingIndexStats(cached=0, embedded=2, purged=0)
        assert sorted(provider.calls) == ["control text", "section text"]
        loaded = load_vectors(
            database,
            config_digest=config_digest(_identity()),
            pairs=[("control", "c-1"), ("section", "s-1")],
            dimensions=4,
        )
        assert set(loaded) == {"c-1", "s-1"}
        assert all(len(vector) == 4 for vector in loaded.values())

    def test_cache_hit_makes_no_provider_calls_and_no_write(self, database: Database) -> None:
        provider = _FakeEmbeddingProvider()
        subjects = (VectorSubject("control", "c-1", "rel-1", "control text"),)
        ensure_vectors(database, provider, _identity(), subjects)
        warm = _FakeEmbeddingProvider()
        stats = ensure_vectors(database, warm, _identity(), subjects)
        assert stats == EmbeddingIndexStats(cached=1, embedded=0, purged=0)
        assert warm.calls == []

    def test_partial_rebuild_embeds_only_the_missing(self, database: Database) -> None:
        provider = _FakeEmbeddingProvider()
        subjects = (
            VectorSubject("control", "c-1", "rel-1", "control text"),
            VectorSubject("control", "c-2", "rel-1", "other text"),
            VectorSubject("section", "s-1", None, "section text"),
        )
        ensure_vectors(database, provider, _identity(), subjects)
        assert len(provider.calls) == 3
        stats = ensure_vectors(database, provider, _identity(), subjects)
        assert stats == EmbeddingIndexStats(cached=3, embedded=0, purged=0)
        assert len(provider.calls) == 3  # nothing re-embedded

    def test_incomplete_set_is_detected_and_completed(self, database: Database) -> None:
        # Simulate an interrupted rebuild: two of three rows exist; the
        # third must be detected as missing and embedded.
        provider = _FakeEmbeddingProvider(dimensions=4)
        subjects = (
            VectorSubject("control", "c-1", "rel-1", "control text"),
            VectorSubject("section", "s-1", None, "section text"),
        )
        ensure_vectors(database, provider, _identity(), subjects)
        with database.session(write=True) as session:
            row = session.scalars(
                select(EmbeddingVector).where(EmbeddingVector.subject_id == "s-1")
            ).one()
            session.delete(row)
        stats = ensure_vectors(database, provider, _identity(), subjects)
        assert stats == EmbeddingIndexStats(cached=1, embedded=1, purged=0)
        assert provider.calls == ["control text", "section text", "section text"]

    def test_stored_dimension_mismatch_fails_closed_and_never_reuses(
        self, database: Database
    ) -> None:
        provider = _FakeEmbeddingProvider(dimensions=4)
        subjects = (VectorSubject("control", "c-1", "rel-1", "control text"),)
        ensure_vectors(database, provider, _identity(), subjects)
        # The same subject under an 8-dimensional config: the stored row
        # is for a different config — but a row of the SAME digest with a
        # foreign dimension cannot exist (the digest pins the dimension),
        # so simulate corruption of the stored dimension instead.
        digest = config_digest(_identity())
        with database.session(write=True) as session:
            row = session.scalars(
                select(EmbeddingVector).where(EmbeddingVector.config_digest == digest)
            ).one()
            row.dimension = 8
        with pytest.raises(EmbeddingIndexError, match="embedding_index_unavailable"):
            ensure_vectors(database, _FakeEmbeddingProvider(dimensions=4), _identity(), subjects)

    def test_corrupted_blob_fails_closed(self, database: Database) -> None:
        provider = _FakeEmbeddingProvider(dimensions=4)
        subjects = (VectorSubject("control", "c-1", "rel-1", "control text"),)
        ensure_vectors(database, provider, _identity(), subjects)
        digest = config_digest(_identity())
        with database.session(write=True) as session:
            row = session.scalars(
                select(EmbeddingVector).where(EmbeddingVector.config_digest == digest)
            ).one()
            row.vector = b"\x00\x00"  # not dimension*4 bytes
        with pytest.raises(EmbeddingIndexError, match="embedding_index_unavailable"):
            ensure_vectors(database, _FakeEmbeddingProvider(dimensions=4), _identity(), subjects)

    def test_provider_failure_is_the_sanitized_typed_error_and_persists_nothing(
        self, database: Database
    ) -> None:
        provider = _FakeEmbeddingProvider(
            fail_on_text=_MARKED_TEXT, scripted={"control text": [1.0, 0.0, 0.0, 0.0]}
        )
        subjects = (
            VectorSubject("control", "c-1", "rel-1", "control text"),
            VectorSubject("section", "s-1", None, _MARKED_TEXT),
        )
        with pytest.raises(EmbeddingIndexError) as excinfo:
            ensure_vectors(database, provider, _identity(), subjects)
        # T-10: the sanitized category only — no provider message, no text.
        assert str(excinfo.value) == "embedding_index_unavailable"
        assert _MARKED_TEXT not in str(excinfo.value)
        assert "transport_error" not in str(excinfo.value)
        # All-or-nothing: the one vector embedded BEFORE the failure is
        # not left half-committed.
        with database.session() as session:
            assert session.scalars(select(EmbeddingVector)).all() == []

    def test_fresh_vector_of_the_wrong_dimension_fails_closed(self, database: Database) -> None:
        provider = _FakeEmbeddingProvider(dimensions=4, wrong_dimension_on_text="control text")
        subjects = (VectorSubject("control", "c-1", "rel-1", "control text"),)
        with pytest.raises(EmbeddingIndexError, match="embedding_index_unavailable"):
            ensure_vectors(database, provider, _identity(), subjects)
        with database.session() as session:
            assert session.scalars(select(EmbeddingVector)).all() == []

    def test_head_cap_is_applied_to_the_embedded_input(self, database: Database) -> None:
        provider = _FakeEmbeddingProvider()
        subjects = (VectorSubject("control", "c-1", "rel-1", "abcdefghij"),)
        ensure_vectors(database, provider, _identity(), subjects, max_input_chars=4)
        assert provider.calls == ["abcd"]

    def test_cross_config_vectors_are_invisible_and_purged(self, database: Database) -> None:
        # Digest A gets a vector; under digest B it is invisible (never
        # compared), and a successful rebuild under B purges A's rows.
        identity_a = _identity(weights_sha256="a" * 64)
        identity_b = _identity(weights_sha256="b" * 64)
        subjects = (VectorSubject("control", "c-1", "rel-1", "control text"),)
        ensure_vectors(database, _FakeEmbeddingProvider(), identity_a, subjects)
        digest_a = config_digest(identity_a)
        digest_b = config_digest(identity_b)
        assert digest_a != digest_b

        pairs = [("control", "c-1")]
        assert load_vectors(database, config_digest=digest_b, pairs=pairs, dimensions=4) == {}
        assert len(load_vectors(database, config_digest=digest_a, pairs=pairs, dimensions=4)) == 1

        stats = ensure_vectors(database, _FakeEmbeddingProvider(), identity_b, subjects)
        assert stats.purged == 1
        assert load_vectors(database, config_digest=digest_a, pairs=pairs, dimensions=4) == {}
        assert len(load_vectors(database, config_digest=digest_b, pairs=pairs, dimensions=4)) == 1

    def test_purge_only_path_runs_when_nothing_is_missing(self, database: Database) -> None:
        identity_b = _identity(weights_sha256="b" * 64)
        subjects = (VectorSubject("control", "c-1", "rel-1", "control text"),)
        # Stale rows of another digest, none of them needed under B.
        with database.session(write=True) as session:
            session.add(
                EmbeddingVector(
                    id="stale-1",
                    config_digest=config_digest(_identity(weights_sha256="a" * 64)),
                    subject_kind="control",
                    subject_id="c-old",
                    catalog_release_id="rel-1",
                    dimension=4,
                    vector=vector_to_blob((1.0, 0.0, 0.0, 0.0)),
                )
            )
        warm = _FakeEmbeddingProvider()
        stats = ensure_vectors(database, warm, identity_b, subjects)
        assert stats == EmbeddingIndexStats(cached=0, embedded=1, purged=1)
        assert warm.calls == ["control text"]

        # A fully-warm index with no stale rows touches nothing at all.
        again = _FakeEmbeddingProvider()
        assert ensure_vectors(database, again, identity_b, subjects) == EmbeddingIndexStats(
            cached=1, embedded=0, purged=0
        )
        assert again.calls == []

    def test_embed_calls_run_outside_any_db_transaction(self, database: Database) -> None:
        """The §4.4 rule, exercised structurally: the provider's embed()
        opens its own WRITE transaction on the same database while the
        rebuild is in its embed phase. If ensure_vectors wrongly held a
        BEGIN IMMEDIATE during embed, this inner write would block on the
        busy timeout and fail."""

        class _WritingProvider(_FakeEmbeddingProvider):
            def __init__(self, db: Database, **kwargs: Any) -> None:
                super().__init__(**kwargs)
                self._db = db
                self.wrote = 0

            def embed(self, text: str) -> list[float]:
                with self._db.session(write=True) as session:
                    assessment = Assessment(
                        id=f"as-during-embed-{self.wrote}",
                        framework_id="fw-1",
                        name="written during embed",
                    )
                    session.add(assessment)
                self.wrote += 1
                return super().embed(text)

        with database.session(write=True) as session:
            session.add(Framework(id="fw-1", name="F", version="1"))
        provider = _WritingProvider(database, dimensions=4)
        subjects = (
            VectorSubject("control", "c-1", "rel-1", "control text"),
            VectorSubject("section", "s-1", None, "section text"),
        )
        stats = ensure_vectors(database, provider, _identity(), subjects)
        assert stats.embedded == 2
        assert provider.wrote == 2

    def test_vectors_reach_the_index_through_the_real_manager_seam(
        self, database: Database, tmp_path: Path
    ) -> None:
        """The S7 test pattern: the fake attaches to the real
        `ModelRuntimeManager`; S8-05 will resolve the provider from the
        manager after the §4.5 guards and pass it here unchanged."""
        manager = ModelRuntimeManager(tmp_path / "llama-server")
        provider = _FakeEmbeddingProvider(dimensions=4)
        manager.attach("embedding", provider, display_name=provider.descriptor.display_name)
        resolved = manager.get("embedding")
        assert resolved is not None
        subjects = (VectorSubject("control", "c-1", "rel-1", "control text"),)
        stats = ensure_vectors(database, resolved, _identity(), subjects)  # type: ignore[arg-type]
        assert stats == EmbeddingIndexStats(cached=0, embedded=1, purged=0)

    def test_chunked_reads_cover_more_than_one_chunk_of_subjects(self, database: Database) -> None:
        """More than the 400-subject read chunk: the second chunk's misses
        must be seen too (a release's target set exceeds one chunk)."""
        provider = _FakeEmbeddingProvider(dimensions=4)
        subjects = tuple(
            VectorSubject("control", f"c-{i}", "rel-1", f"text {i}") for i in range(450)
        )
        stats = ensure_vectors(database, provider, _identity(), subjects)
        assert stats == EmbeddingIndexStats(cached=0, embedded=450, purged=0)
        warm = _FakeEmbeddingProvider(dimensions=4)
        assert ensure_vectors(database, warm, _identity(), subjects) == EmbeddingIndexStats(
            cached=450, embedded=0, purged=0
        )
        assert warm.calls == []

    def test_load_vectors_fails_closed_on_foreign_dimension_rows(self, database: Database) -> None:
        provider = _FakeEmbeddingProvider(dimensions=4)
        subjects = (VectorSubject("control", "c-1", "rel-1", "control text"),)
        ensure_vectors(database, provider, _identity(), subjects)
        digest = config_digest(_identity())
        with database.session(write=True) as session:
            row = session.scalars(
                select(EmbeddingVector).where(EmbeddingVector.config_digest == digest)
            ).one()
            row.dimension = 8
        with pytest.raises(EmbeddingIndexError, match="embedding_index_unavailable"):
            load_vectors(database, config_digest=digest, pairs=[("control", "c-1")], dimensions=4)

    def test_load_vectors_leaves_absent_subjects_absent(self, database: Database) -> None:
        loaded = load_vectors(
            database,
            config_digest=config_digest(_identity()),
            pairs=[("control", "c-missing")],
            dimensions=4,
        )
        assert loaded == {}

    def test_error_type_refuses_unknown_categories(self) -> None:
        with pytest.raises(ValueError, match="unknown embedding-index failure category"):
            EmbeddingIndexError("made_up_category")
        # The reserved §4.6 category is constructible for S8-05's mapping.
        assert EmbeddingIndexError("embedding_failed").category == "embedding_failed"

    def test_preprocessing_version_is_pinned(self) -> None:
        # The digest golden tests pin its EFFECT; this pins the value so
        # an accidental bump is a visible, intentional change. Version 3
        # is the S9-04 parameter rendering (PD-032): the §4.2 input text
        # renders OSCAL insert markers from the stored official parameter
        # fields. Version 2 was the S8-10 fix (the §4.2 cap derived from
        # the declared context wired into every ensure_vectors call).
        assert EMBEDDING_PREPROCESSING_VERSION == "3"
