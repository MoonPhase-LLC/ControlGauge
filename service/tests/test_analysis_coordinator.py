"""S8-05: the analysis coordinator (S8_SPEC §2.2-§2.3, §4.6-§4.8, §6,
§7.1, §11) over a seeded database, fake providers attached to the real
`ModelRuntimeManager`, and the inline executor seam.

Covered: the D1/D2/D3 aggregation, the §4.7 restart sweep, the §4.8
data-driven identity (local row / endpoint row / fallback + the
fail-closed embedding refusals), the success paths (mapping, zero
mappings, no candidates, retry-then-success), the §6 retry matrix (every
never-retried provider code, retryable exhaustion), the §11 hijacked
battery (each deterministic rule violation retried once, zero
candidates), A2 (own-text-missing fails before inference; a missing
PARENT rides as an empty block), the D-023 mid-run vector paths,
`context_too_small`, cancellation (boundary + between-retries + D5
preservation), and the T-10 sanitized-failure tripwire.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from controlgauge_service.analysis import (
    EMBEDDING_CHARS_PER_TOKEN,
    SYSTEM_PROMPT,
    AnalysisCoordinator,
    AnalysisRunService,
    aggregate_run_status,
    mark_interrupted_runs,
    request_cancellation,
)
from controlgauge_service.analysis.coordinator import (
    EVALUATION_CALL_TIMEOUT_S,
    MAX_GENERATION_ATTEMPTS,
    cancel_requested,
)
from controlgauge_service.analysis.errors import AnalysisError
from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.models import (
    AnalysisRun,
    AnalysisRunSectionResult,
    AnalysisRunSectionTarget,
    Artifact,
    ArtifactSection,
    Assessment,
    CatalogRelease,
    Control,
    ControlEnhancement,
    ControlPart,
    ExternalEndpoint,
    Framework,
    MappingCandidate,
    MappingCandidateSection,
    ModelFile,
)
from controlgauge_service.model_runtime.errors import ModelRuntimeError
from controlgauge_service.model_runtime.manager import ModelRuntimeManager
from controlgauge_service.model_runtime.protocols import (
    HealthStatus,
    ModelDescriptor,
    PromptAccountingCapable,
    PromptTokenAccount,
    StructuredGeneration,
)

_SHA = "a" * 64
_TIME = "2026-12-02T10:00:00"

_CONTROL_TITLE = "Access Control Policy"
_CONTROL_PROSE = "The organization establishes and reviews access control policy."
_ENH_TITLE = "Enhancement Title"
_ENH_PROSE = "The organization documents the enhancement prose."
#: The enhancement's §4.2 embedding input: parent title + own title + text.
_ENH_EMBEDDING_INPUT = "\n".join((_CONTROL_TITLE, _ENH_TITLE, _ENH_PROSE))
#: The all-prose-NULL enhancement's input: the titles survive (the S8-04
#: title-only-vector pin), so the text-missing target keeps a vector.
_ENH_TEXTLESS_INPUT = "\n".join((_CONTROL_TITLE, _ENH_TITLE, ""))
_SECTION_1 = _CONTROL_PROSE  # identical to the control prose -> scripted sim 1.0
_SECTION_2 = "zzqq wxbbyv unrelated filler content."  # no lexical/vector overlap
#: No title-token overlap with the control ("access"/"control"/"policy"),
#: so a parts-less control stays below BOTH floors and is never supplied;
#: its scripted vector matches the enhancement's, so the enhancement IS
#: supplied (the A2 parent-block scenario).
_SECTION_3 = "Vendor narrative describing deployment procedures."
_MARK = "ZZ-SECRET-CONTROL-PROSE-ZZ"  # T-10 tripwire
#: The §4.2 cap-wiring fixture (S8-10): a section longer than the budget
#: a small declared context derives, and that budget's head — the ONLY
#: form in which the section may ever reach the embedding provider.
_DECLARED_CONTEXT = 64
_LONG_BUDGET = _DECLARED_CONTEXT * EMBEDDING_CHARS_PER_TOKEN
_LONG_SECTION = (_CONTROL_PROSE + " " + "Filler deployment procedure narrative. " * 8).strip()
_LONG_EMBED_KEY = _LONG_SECTION[:_LONG_BUDGET]


class _UnmappedRuntimeError(ModelRuntimeError):
    """A provider violating its own contract with an off-taxonomy code
    (the S7 test pattern): the coordinator must fail closed to
    `server_error`."""

    def __init__(self) -> None:
        Exception.__init__(self, "unmapped")
        self.code = "definitely_not_a_documented_code"


class _FakeGenerationProvider:
    """FIFO `GenerationCapable` stub: scripted `StructuredGeneration`s or
    exceptions; a dry fake fails the test loudly. `on_call` runs at the
    START of every `generate` (the mid-run interposition seam)."""

    def __init__(
        self,
        *,
        model_id: str = "mf-generation",
        context_tokens: int = 8192,
        display_name: str = "Fake Generation",
    ) -> None:
        self.descriptor = ModelDescriptor(
            model_id=model_id,
            display_name=display_name,
            role="generation",
            context_tokens=context_tokens,
            runtime_version="b12480",
        )
        self.on_call: Callable[[str], None] | None = None
        self.calls: list[tuple[str, Mapping[str, Any], float, str | None]] = []
        self._responses: list[StructuredGeneration | Exception] = []

    @property
    def model_id(self) -> str:
        return self.descriptor.model_id

    def enqueue(self, *items: StructuredGeneration | Exception) -> None:
        self._responses.extend(items)

    def generate(
        self,
        prompt: str,
        schema: Mapping[str, Any],
        *,
        timeout_s: float,
        system_prompt: str | None = None,
    ) -> StructuredGeneration:
        if self.on_call is not None:
            self.on_call(prompt)
        self.calls.append((prompt, schema, timeout_s, system_prompt))
        if not self._responses:
            raise AssertionError("the fake generation provider ran dry")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def stop(self) -> None:
        return None

    def health_check(self) -> HealthStatus:
        return HealthStatus(state="ready")

    def describe(self) -> ModelDescriptor:
        return self.descriptor


class _FakeEmbeddingProvider:
    """Stub `EmbeddingCapable`: scripted vectors per input text (else a
    deterministic hash fallback), a call recorder, and an armable failure
    (the mid-run seam arms it AFTER claim)."""

    def __init__(
        self,
        *,
        model_id: str = "mf-embedding",
        dimensions: int = 4,
        scripted: dict[str, list[float]] | None = None,
        broken_describe: bool = False,
        context_tokens: int = 0,
    ) -> None:
        self.descriptor = ModelDescriptor(
            model_id=model_id,
            display_name="Fake Embedding",
            role="embedding",
            context_tokens=context_tokens,
            embedding_dimensions=dimensions,
        )
        self.dimensions = dimensions
        self.scripted = scripted or {}
        self.fail_on_text: str | None = None
        self.broken_describe = broken_describe
        self.calls: list[str] = []

    @property
    def model_id(self) -> str:
        return self.descriptor.model_id

    def embed(self, text: str) -> list[float]:
        self.calls.append(text)
        if self.fail_on_text is not None and text == self.fail_on_text:
            raise ModelRuntimeError("transport_error")
        scripted = self.scripted.get(text)
        if scripted is not None:
            return list(scripted)
        vector = [0.0] * self.dimensions
        vector[len(text) % self.dimensions] = 1.0
        return vector

    def stop(self) -> None:
        return None

    def health_check(self) -> HealthStatus:
        return HealthStatus(state="ready")

    def describe(self) -> ModelDescriptor:
        if self.broken_describe:
            raise ValueError("broken fake describe")  # an unexpected internal failure
        return self.descriptor


class _AccountingGenerationProvider(_FakeGenerationProvider):
    """A `PromptAccountingCapable` fake: answers every `account_prompt`
    with a scripted frozen account (the S8-11-02 seam) and records the
    (system, user) prompts it was asked to account."""

    def __init__(self, *, account: PromptTokenAccount, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._account = account
        self.account_calls: list[tuple[str, str]] = []

    def account_prompt(self, system_prompt: str, user_prompt: str) -> PromptTokenAccount:
        self.account_calls.append((system_prompt, user_prompt))
        return self._account


def _account(**overrides: Any) -> PromptTokenAccount:
    """The tokenizer-mode account shape: a modest prompt inside the
    16,384 − 512 budget."""
    values: dict[str, Any] = dict(
        mode="tokenizer",
        system_tokens=64,
        user_tokens=100,
        templated_tokens=174,
        template_overhead_tokens=10,
        output_reservation_tokens=512,
        context_tokens=16_384,
        budget_tokens=15_872,
        budget_unit="tokens",
        fits=True,
    )
    values.update(overrides)
    return PromptTokenAccount(**values)


# --- seeding ------------------------------------------------------------------------


def _seed(database: Database, *rows: Any) -> None:
    with database.session(write=True) as session:
        for row in rows:
            session.add(row)


def _seed_chain(
    database: Database,
    *,
    with_enhancement: bool = False,
    second_section: bool = False,
    section_content: str = _SECTION_1,
    second_section_content: str = _SECTION_2,
    with_control_part: bool = True,
    control_prose: str | None = _CONTROL_PROSE,
    enhancement_prose: str | None = _ENH_PROSE,
) -> None:
    """Framework -> release -> assessment -> artifact -> section(s) ->
    control + part (-> enhancement + part). One dependency LEVEL per
    write transaction (the flush-order rule). The catalog/section
    immutability triggers refuse post-INSERT mutation, so variant states
    (a parts-less or all-prose-NULL control, hostile section content)
    are SEEDED here, never updated afterwards."""
    _seed(database, Framework(id="fw-1", name="Test Framework", version="rev5"))
    _seed(
        database,
        CatalogRelease(
            id="rel-1",
            framework_id="fw-1",
            version="rev5",
            title="Release",
            source_format="test",
            source_file_name="catalog.json",
            source_sha256=_SHA,
            license_notice="notice",
            attribution="attribution",
            is_current=True,
        ),
    )
    _seed(
        database,
        Assessment(id="as-1", framework_id="fw-1", name="Assessment", catalog_release_id="rel-1"),
    )
    section_count = 2 if second_section else 1
    _seed(
        database,
        Artifact(
            id="art-1",
            assessment_id="as-1",
            filename="evidence.txt",
            sha256_hash=_SHA,
            size_bytes=120,
            format="txt",
            mime_type="text/plain",
            parse_status="parsed",
            section_count=section_count,
        ),
    )
    _seed(
        database,
        ArtifactSection(
            id="sec-0", artifact_id="art-1", sequence_index=0, content=section_content, locator="p1"
        ),
    )
    if second_section:
        _seed(
            database,
            ArtifactSection(
                id="sec-1",
                artifact_id="art-1",
                sequence_index=1,
                content=second_section_content,
                locator="p2",
            ),
        )
    _seed(
        database,
        Control(
            id="ctl-1",
            framework_id="fw-1",
            catalog_release_id="rel-1",
            source_id="c-src",
            identifier="AC-1",
            title=_CONTROL_TITLE,
            position=0,
        ),
    )
    if with_control_part:
        _seed(
            database,
            ControlPart(
                id="part-1",
                catalog_release_id="rel-1",
                control_id="ctl-1",
                position=0,
                name="statement",
                prose=control_prose,
            ),
        )
    if with_enhancement:
        _seed(
            database,
            ControlEnhancement(
                id="enh-1",
                control_id="ctl-1",
                catalog_release_id="rel-1",
                source_id="e-src",
                identifier="AC-1(1)",
                title=_ENH_TITLE,
                position=0,
            ),
        )
        _seed(
            database,
            ControlPart(
                id="epart-1",
                catalog_release_id="rel-1",
                enhancement_id="enh-1",
                position=0,
                name="statement",
                prose=enhancement_prose,
            ),
        )


def _seed_model_files(database: Database, *, embedding_dimensions: int | None = 4) -> None:
    _seed(
        database,
        ModelFile(
            id="mf-generation",
            role="generation",
            display_name="Test 7B GGUF",
            path="/models/test-7b.gguf",
            sha256_hash="b" * 64,
            size_bytes=4096,
        ),
    )
    _seed(
        database,
        ModelFile(
            id="mf-embedding",
            role="embedding",
            display_name="Test Embedder GGUF",
            path="/models/test-embedder.gguf",
            sha256_hash="c" * 64,
            size_bytes=2048,
            embedding_dimensions=embedding_dimensions,
        ),
    )


def _scripted_vectors() -> dict[str, list[float]]:
    """The identity vectors: the section that IS the control prose and the
    control itself share one vector (similarity 1.0); the orthogonal
    filler section shares nothing."""
    return {
        _CONTROL_PROSE: [1.0, 0.0, 0.0, 0.0],
        _ENH_EMBEDDING_INPUT: [1.0, 0.0, 0.0, 0.0],
        _ENH_TEXTLESS_INPUT: [1.0, 0.0, 0.0, 0.0],
        _SECTION_2: [0.0, 1.0, 0.0, 0.0],
        _SECTION_3: [1.0, 0.0, 0.0, 0.0],
    }


@pytest.fixture()
def env(tmp_path: Path) -> Any:
    database = initialize_database(tmp_path)
    manager = ModelRuntimeManager(tmp_path / "llama-server")
    coordinator = AnalysisCoordinator(database, manager, execute_inline=True)
    generation = _FakeGenerationProvider()
    embedding = _FakeEmbeddingProvider(scripted=_scripted_vectors())
    manager.attach("generation", generation, display_name=generation.descriptor.display_name)
    manager.attach("embedding", embedding, display_name=embedding.descriptor.display_name)
    import controlgauge_service.storage as storage

    yield SimpleNamespace(
        database=database,
        database_path=str(storage.database_path(tmp_path)),
        manager=manager,
        coordinator=coordinator,
        service=AnalysisRunService(database, manager, coordinator),
        generation=generation,
        embedding=embedding,
    )
    database.dispose()


def _standard(env: Any, **seed_kwargs: Any) -> None:
    _seed_chain(env.database, **seed_kwargs)
    _seed_model_files(env.database)


def _ready_output(
    section_id: str,
    **overrides: Any,
) -> StructuredGeneration:
    item: dict[str, Any] = {
        "control_id": "AC-1",
        "enhancement_id": None,
        "relationship_type": "SUPPORTS",
        "confidence": 0.9,
        "artifact_section_ids": [section_id],
        "reasoning_summary": "  evidence supports the control  ",
        "requires_review": False,
    }
    item.update(overrides)
    return StructuredGeneration(data={"relationships": [item]}, usage=None)


def _run_row(database: Database, run_id: str) -> AnalysisRun:
    with database.session() as session:
        run = session.get(AnalysisRun, run_id)
        assert run is not None
        session.expunge(run)
        return run


def _section_rows(database: Database, run_id: str) -> list[AnalysisRunSectionResult]:
    """Section results in the run's intended order (the section's
    sequence_index) — NEVER by the result row's uuid4 id, whose sort
    order varies per run and would make positional assertions flaky."""
    with database.session() as session:
        rows = list(
            session.scalars(
                select(AnalysisRunSectionResult)
                .join(
                    ArtifactSection,
                    ArtifactSection.id == AnalysisRunSectionResult.artifact_section_id,
                )
                .where(AnalysisRunSectionResult.analysis_run_id == run_id)
                .order_by(ArtifactSection.sequence_index, ArtifactSection.id)
            ).all()
        )
        for row in rows:
            session.expunge(row)
        return rows


def _candidates(database: Database, run_id: str) -> list[MappingCandidate]:
    with database.session() as session:
        rows = list(
            session.scalars(
                select(MappingCandidate).where(MappingCandidate.analysis_run_id == run_id)
            ).all()
        )
        for row in rows:
            session.expunge(row)
        return rows


def _supplied_rows(database: Database, run_id: str) -> list[AnalysisRunSectionTarget]:
    with database.session() as session:
        rows = list(
            session.scalars(
                select(AnalysisRunSectionTarget).where(
                    AnalysisRunSectionTarget.analysis_run_id == run_id
                )
            ).all()
        )
        for row in rows:
            session.expunge(row)
        return rows


# --- pure aggregation (D1/D2/D3) ------------------------------------------------------


def test_aggregation_all_success_is_succeeded() -> None:
    rows = [(0, "evaluated_with_mappings", None), (1, "no_candidates_retrieved", None)]
    assert aggregate_run_status(rows) == ("succeeded", None)


def test_aggregation_mixed_is_partially_succeeded_with_pass_through() -> None:
    rows = [(0, "evaluated_with_mappings", None), (1, "failed", "model_not_ready")]
    assert aggregate_run_status(rows) == ("partially_succeeded", "model_not_ready")


def test_aggregation_passes_through_only_stop_reason_vocabulary() -> None:
    # `embedding_failed` is a section failure category, NOT a stop reason:
    # the aggregation falls back to the sanitized coordinator_error.
    rows = [(0, "evaluated_with_mappings", None), (1, "failed", "embedding_failed")]
    assert aggregate_run_status(rows) == ("partially_succeeded", "coordinator_error")
    rows = [(0, "failed", "embedding_index_unavailable")]
    assert aggregate_run_status(rows) == ("failed", "embedding_index_unavailable")


def test_aggregation_counts_unfinished_rows_as_not_success() -> None:
    rows = [(0, "evaluated_no_mappings", None), (1, "running", None)]
    status, _stop = aggregate_run_status(rows)
    assert status == "partially_succeeded"
    rows = [(0, "pending", None)]
    assert aggregate_run_status(rows)[0] == "failed"


def test_aggregation_empty_set_fails_closed() -> None:
    assert aggregate_run_status([]) == ("failed", "coordinator_error")


# --- §4.7 restart sweep -----------------------------------------------------------------


def test_sweep_relabels_open_runs_and_touches_nothing_else(
    env: SimpleNamespace,
) -> None:
    _standard(env)
    for run_id, status in (
        ("run-q", "queued"),
        ("run-r", "running"),
        ("run-done", "succeeded"),
    ):
        stop = None if status in ("queued", "running", "succeeded") else "coordinator_error"
        _seed(
            env.database,
            AnalysisRun(
                id=run_id,
                artifact_id="art-1",
                status=status,
                stop_reason=stop,
                framework_id="fw-1",
                catalog_release_id="rel-1",
                framework_version="rev5",
                chunker_version="sprint4-structural-v1",
                retrieval_top_n=8,
                retrieval_config_version="1",
                prompt_template_version="1",
            ),
            AnalysisRunSectionResult(
                id=f"res-{run_id}",
                analysis_run_id=run_id,
                artifact_section_id="sec-0",
                outcome="pending" if status != "succeeded" else "evaluated_no_mappings",
            ),
        )
    assert mark_interrupted_runs(env.database) == 2
    queued = _run_row(env.database, "run-q")
    running = _run_row(env.database, "run-r")
    done = _run_row(env.database, "run-done")
    assert queued.status == "failed" and queued.stop_reason == "service_restart"
    assert running.status == "interrupted" and running.stop_reason == "service_restart"
    assert queued.completed_at is not None and running.completed_at is not None
    assert done.status == "succeeded" and done.stop_reason is None
    assert done.completed_at is None
    # Section rows are untouched (D-019 reads them as the honest signal).
    rows = _section_rows(env.database, "run-r")
    assert rows[0].outcome == "pending"


# --- §4.8 identity ------------------------------------------------------------------------


def test_local_identity_is_data_driven_from_the_backing_row(env: SimpleNamespace) -> None:
    _standard(env)
    env.generation.enqueue(_ready_output("sec-0"))
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    assert run.model_provider == "local_model"
    assert run.model_id == "mf-generation"
    assert run.model_display_name == "Test 7B GGUF"  # the ROW's name, not the descriptor's
    assert run.model_digest == "b" * 64
    assert run.embedding_model_provider == "local_model"
    assert run.embedding_model_display_name == "Test Embedder GGUF"
    assert run.embedding_model_digest == "c" * 64
    assert run.embedding_dimensions == 4
    assert run.embedding_normalization == "l2"  # the reserved default for NULL
    assert run.embedding_similarity_metric == "cosine"
    assert run.embedding_config_version is not None


def test_endpoint_identity_uses_the_registry_row(env: SimpleNamespace) -> None:
    _standard(env)
    _seed(
        env.database,
        ExternalEndpoint(
            id="ep-1",
            display_name="Office Endpoint",
            backend="openai_compatible",
            base_url="http://127.0.0.1:9",
            capabilities="generation",
        ),
    )
    endpoint_generation = _FakeGenerationProvider(model_id="ep-1", context_tokens=0)
    env.manager.attach(
        "generation", endpoint_generation, display_name=endpoint_generation.descriptor.display_name
    )
    endpoint_generation.enqueue(_ready_output("sec-0"))
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    assert run.model_provider == "external_endpoint"
    assert run.model_display_name == "Office Endpoint"  # the ROW's name
    assert run.model_digest is None  # no weights on this machine
    # context_tokens 0 -> the §5.5 default substituted (Fix-0): the run
    # completed instead of failing context_too_small.
    assert run.status == "succeeded"


def test_identity_falls_back_to_the_descriptor_when_no_row_backs_it(
    env: SimpleNamespace,
) -> None:
    _standard(env)
    orphan = _FakeGenerationProvider(model_id="mf-gone", display_name="Route Layer Name")
    env.manager.attach("generation", orphan, display_name=orphan.descriptor.display_name)
    orphan.enqueue(_ready_output("sec-0"))
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    assert run.model_provider == "external_endpoint"
    assert run.model_display_name == "mf-gone"  # the honest fallback, never the route name


def test_null_embedding_dimensions_fail_closed_at_claim(env: SimpleNamespace) -> None:
    _standard(env)
    with env.database.session(write=True) as session:
        record = session.get(ModelFile, "mf-embedding")
        assert record is not None
        record.embedding_dimensions = None
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    assert run.status == "failed"
    assert run.stop_reason == "embedding_model_not_ready"
    assert all(row.outcome == "pending" for row in _section_rows(env.database, run_id))


def test_claimed_identity_is_immutable_through_the_real_pipeline(
    env: SimpleNamespace,
) -> None:
    """Migration 0010 in action: the claim's one-time identity write goes
    through; any later amendment of the written identity is refused."""
    _standard(env)
    env.generation.enqueue(_ready_output("sec-0"))
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    with (
        pytest.raises(IntegrityError, match="analysis_run_identity_fixed"),
        env.database.session(write=True) as session,
    ):
        run = session.get(AnalysisRun, run_id)
        assert run is not None
        run.model_id = "mf-other"


# --- success paths ---------------------------------------------------------------------------


def test_success_persists_candidates_and_the_terminal_section(
    env: SimpleNamespace,
) -> None:
    _standard(env)
    env.generation.enqueue(_ready_output("sec-0"))
    run_id = env.service.create_run("art-1")
    assert env.coordinator.run_pending_sync() == 1
    run = _run_row(env.database, run_id)
    assert run.status == "succeeded" and run.stop_reason is None
    assert run.started_at is not None and run.completed_at is not None
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "evaluated_with_mappings"
    assert rows[0].failure_category is None
    assert rows[0].attempt_count == 1
    assert rows[0].started_at is not None and rows[0].completed_at is not None
    candidates = _candidates(env.database, run_id)
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.source == "ai"
    assert candidate.control_id == "ctl-1"  # identifier -> uuid mapped
    assert candidate.enhancement_id is None
    assert candidate.relationship_type == "SUPPORTS"
    assert candidate.confidence == 0.9
    assert candidate.reasoning_summary == "evidence supports the control"  # stored stripped
    assert candidate.retrieval_method == "hybrid"
    assert candidate.artifact_id == "art-1"
    with env.database.session() as session:
        citation = session.get(MappingCandidateSection, (candidate.id, "sec-0"))
        assert citation is not None
    # The supplied-target audit row persisted BEFORE the call (A2/A3).
    supplied = _supplied_rows(env.database, run_id)
    assert [(row.control_id, row.enhancement_id, row.supplied_order) for row in supplied] == [
        ("ctl-1", None, 0)
    ]


def test_zero_mappings_is_a_valid_succeeded_run(env: SimpleNamespace) -> None:
    """D2: an empty relationships list is a succeeded evaluation."""
    _standard(env)
    env.generation.enqueue(StructuredGeneration(data={"relationships": []}, usage=None))
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    assert run.status == "succeeded" and run.stop_reason is None
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "evaluated_no_mappings"
    assert rows[0].attempt_count == 1
    assert _candidates(env.database, run_id) == []


def test_no_candidates_retrieved_never_calls_the_model(env: SimpleNamespace) -> None:
    _standard(env, second_section=True)
    run_id = env.service.create_run("art-1")
    # sec-0 supplies the control; sec-1 is the orthogonal filler.
    env.generation.enqueue(_ready_output("sec-0"))
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    assert run.status == "succeeded"
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "evaluated_with_mappings"
    assert rows[1].outcome == "no_candidates_retrieved"
    assert rows[1].attempt_count == 0
    assert len(env.generation.calls) == 1  # only sec-0 reached the model
    assert _supplied_rows(env.database, run_id) != []  # sec-0's audit row
    assert all(row.artifact_section_id == "sec-0" for row in _supplied_rows(env.database, run_id))


def test_retry_after_a_validator_rejection_succeeds(env: SimpleNamespace) -> None:
    _standard(env)
    env.generation.enqueue(
        _ready_output("sec-0", control_id="ZZ-9")  # V3: out of the supplied set
    )
    env.generation.enqueue(_ready_output("sec-0"))
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "evaluated_with_mappings"
    assert rows[0].attempt_count == 2
    assert len(env.generation.calls) == 2
    run = _run_row(env.database, run_id)
    assert run.status == "succeeded"


# --- §6 retry matrix: never-retried provider codes -----------------------------------------------


@pytest.mark.parametrize(
    ("code", "category"),
    [
        ("request_timeout", "request_timeout"),
        ("transport_error", "transport_error"),
        ("child_exited", "child_exited"),
        ("server_error", "server_error"),
        ("auth_rejected", "auth_rejected"),
        ("input_too_long", "input_too_long"),
        ("not_loaded", "model_not_ready"),
    ],
)
def test_runtime_failures_are_recorded_once_and_never_retried(
    env: SimpleNamespace, code: str, category: str
) -> None:
    _standard(env)
    env.generation.enqueue(ModelRuntimeError(code))
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "failed"
    assert rows[0].failure_category == category
    assert rows[0].attempt_count == 1
    assert len(env.generation.calls) == 1
    run = _run_row(env.database, run_id)
    assert run.status == "failed"


def test_an_unmapped_provider_code_fails_closed_to_server_error(
    env: SimpleNamespace,
) -> None:
    _standard(env)
    env.generation.enqueue(_UnmappedRuntimeError())
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[0].failure_category == "server_error"
    assert len(env.generation.calls) == 1


def test_retryable_runtime_code_exhaustion_fails_invalid_output(
    env: SimpleNamespace,
) -> None:
    _standard(env)
    env.generation.enqueue(ModelRuntimeError("invalid_output"))
    env.generation.enqueue(ModelRuntimeError("invalid_output"))
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[0].failure_category == "invalid_output"
    assert rows[0].attempt_count == 2
    assert len(env.generation.calls) == 2
    assert _candidates(env.database, run_id) == []


def test_schema_validation_failure_is_retried_once_then_recorded(
    env: SimpleNamespace,
) -> None:
    _standard(env)
    env.generation.enqueue(ModelRuntimeError("schema_validation_failed"))
    env.generation.enqueue(ModelRuntimeError("schema_validation_failed"))
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[0].failure_category == "invalid_output"
    assert rows[0].attempt_count == 2


def test_deterministic_rejection_exhaustion_fails_invalid_output(
    env: SimpleNamespace,
) -> None:
    _standard(env)
    env.generation.enqueue(_ready_output("sec-0", artifact_section_ids=["sec-9"]))  # V7
    env.generation.enqueue(_ready_output("sec-0", artifact_section_ids=["sec-9"]))
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[0].failure_category == "invalid_output"
    assert rows[0].attempt_count == 2
    assert _candidates(env.database, run_id) == []


# --- §11 hijacked battery: one retry, zero candidates, audit rows kept ----------------------------


def _hijacked_case(env: SimpleNamespace, **item_overrides: Any) -> AnalysisRun:
    _standard(env)
    env.generation.enqueue(_ready_output("sec-0", **item_overrides))
    env.generation.enqueue(_ready_output("sec-0", **item_overrides))
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "failed"
    assert rows[0].failure_category == "invalid_output"
    assert rows[0].attempt_count == 2
    assert len(env.generation.calls) == 2  # retried exactly once, same input
    assert _candidates(env.database, run_id) == []
    # The supplied set is the auditable ground truth (A3) even on failure.
    supplied = _supplied_rows(env.database, run_id)
    assert [(row.control_id, row.enhancement_id) for row in supplied] == [("ctl-1", None)]
    return run


def test_hijacked_out_of_set_control_is_retried_then_refused(env: SimpleNamespace) -> None:
    run = _hijacked_case(env, control_id="ZZ-9")  # V3
    assert run.status == "failed" and run.stop_reason == "coordinator_error"


def test_hijacked_infinite_confidence_is_retried_then_refused(
    env: SimpleNamespace,
) -> None:
    # json.loads("1e999") -> inf; V6's isfinite gate is the §5.4 answer.
    _hijacked_case(env, confidence=float("1e999"))  # V6


def test_hijacked_duplicate_targets_are_retried_then_refused(
    env: SimpleNamespace,
) -> None:
    _standard(env)
    duplicate = StructuredGeneration(
        data={"relationships": [_ready_output("sec-0").data["relationships"][0]] * 2},
        usage=None,
    )
    env.generation.enqueue(duplicate)
    env.generation.enqueue(duplicate)
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[0].failure_category == "invalid_output"
    assert len(env.generation.calls) == 2
    assert _candidates(env.database, run_id) == []


def test_hijacked_wrong_section_citation_is_retried_then_refused(
    env: SimpleNamespace,
) -> None:
    _hijacked_case(env, artifact_section_ids=["sec-9"])  # V7


def test_hijacked_off_enum_relationship_is_retried_then_refused(
    env: SimpleNamespace,
) -> None:
    _hijacked_case(env, relationship_type="OBEYS")  # V5


# --- A2: text-missing targets ---


def test_a_text_missing_target_fails_the_section_before_inference(
    env: SimpleNamespace,
) -> None:
    """A2: a SUPPLIED target whose own official text is missing fails the
    section with `framework_data_missing`, attempt_count 0 -- the model
    was never reached. The audit rows persist (the deviation pin). The
    text-missing target is the all-prose-NULL ENHANCEMENT (create's
    guard demands at least one target WITH text, so the parent control
    keeps its prose); the catalog immutability trigger forbids
    post-INSERT mutation, so the state is seeded, and the enhancement's
    title-only vector supplies it beside its parent."""
    _standard(env, with_enhancement=True, enhancement_prose=None)
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    assert run.status == "failed"
    assert run.stop_reason == "framework_data_missing"  # stop-reason pass-through
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "failed"
    assert rows[0].failure_category == "framework_data_missing"
    assert rows[0].attempt_count == 0
    assert env.generation.calls == []
    assert _supplied_rows(env.database, run_id) != []  # the audit record survives


def test_a_missing_parent_text_rides_as_an_empty_block(env: SimpleNamespace) -> None:
    """A2 fires only on the target's OWN text: an enhancement with text
    and a parts-less parent proceeds; the parent block renders empty.
    The section text carries none of the control's title tokens, so the
    text-missing parent stays below both floors and is never supplied
    (a supplied parent WOULD fire A2 on its own empty text); the
    enhancement is supplied through its matching scripted vector."""
    _standard(
        env,
        with_enhancement=True,
        with_control_part=False,
        section_content=_SECTION_3,
    )
    env.generation.enqueue(
        _ready_output("sec-0", enhancement_id="AC-1(1)", reasoning_summary="enhancement match")
    )
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    assert run.status == "succeeded"
    prompt = env.generation.calls[0][0]
    assert "enhancement_id: AC-1(1)" in prompt
    assert "parent control text:\n]" in prompt  # the empty parent block
    candidates = _candidates(env.database, run_id)
    assert len(candidates) == 1
    assert candidates[0].enhancement_id == "enh-1"


# --- D-023 mid-run vector paths ---


def test_a_mid_run_vector_miss_reembeds_on_demand(env: SimpleNamespace) -> None:
    """The §4.6 on-demand path: section 2's vector row vanishes after the
    claim; its load misses and the claimed embedding provider re-embeds
    it -- the section still succeeds. Section 2 must be RETRIEVABLE
    (the default filler never supplies candidates, so it would never
    reach the model and the miss would go unexercised)."""
    _standard(env, second_section=True, second_section_content=_SECTION_1)
    env.generation.enqueue(_ready_output("sec-0"))
    env.generation.enqueue(_ready_output("sec-1"))
    arm = {"armed": False}

    def _on_first_call(_prompt: str) -> None:
        if arm["armed"]:
            return
        arm["armed"] = True
        with env.database.session(write=True) as session:
            session.execute(text("DELETE FROM embedding_vector WHERE subject_id = 'sec-1'"))

    env.generation.on_call = _on_first_call
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[1].outcome == "evaluated_with_mappings"
    run = _run_row(env.database, run_id)
    assert run.status == "succeeded"
    # The re-embed went through the CLAIMED provider (its call recorder):
    # the claim-time ensure embedded all three subjects, and the deleted
    # row forced exactly ONE on-demand re-embed of section 2's text.
    assert env.embedding.calls.count(_SECTION_1) == 4


def test_the_startup_rebuild_caps_every_input_at_the_declared_context(
    env: SimpleNamespace,
) -> None:
    """S8-10 fix (the §4.2 cap wired): the claim-time rebuild derives the
    head-cap budget from the embedding provider's DECLARED context
    (`describe()` -> `embedding_char_budget`) and passes it to
    `ensure_vectors` — a declared context of 64 tokens caps every
    embedding input at 64 x 4 = 256 chars. The live integration battery
    measured the real child refusing any input past its physical batch;
    the cap keeps every input inside the declared window. The scripted
    vector rides the CAPPED key, so the run only succeeds if the cap was
    actually applied — and the verbatim long section never reaches the
    provider."""
    _seed_chain(env.database, section_content=_LONG_SECTION)
    _seed_model_files(env.database)
    env.embedding.descriptor = replace(env.embedding.descriptor, context_tokens=64)
    env.embedding.scripted[_LONG_EMBED_KEY] = [1.0, 0.0, 0.0, 0.0]
    env.generation.enqueue(_ready_output("sec-0"))

    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()

    run = _run_row(env.database, run_id)
    assert run.status == "succeeded"
    # Targets first, then sections — exactly one capped embed per subject,
    # no re-embeds (everything cached after the claim-time rebuild).
    assert env.embedding.calls == [_CONTROL_PROSE, _LONG_EMBED_KEY]
    assert all(len(text) <= _LONG_BUDGET for text in env.embedding.calls)
    assert _LONG_SECTION not in env.embedding.calls


def test_the_on_demand_reembed_caps_at_the_declared_context_too(
    env: SimpleNamespace,
) -> None:
    """The SAME derived budget rides the mid-run on-demand path: section
    2's vector row vanishes after the claim and the claimed provider
    re-embeds it — the re-embed input is the capped head, never the
    verbatim section (both `ensure_vectors` call sites go through the one
    derivation; the S8-05 per-section path cannot silently bypass it)."""
    _seed_chain(env.database, second_section=True, second_section_content=_LONG_SECTION)
    _seed_model_files(env.database)
    env.embedding.descriptor = replace(env.embedding.descriptor, context_tokens=64)
    env.embedding.scripted[_LONG_EMBED_KEY] = [1.0, 0.0, 0.0, 0.0]
    env.generation.enqueue(_ready_output("sec-0"))
    env.generation.enqueue(_ready_output("sec-1"))
    arm = {"armed": False}

    def _on_first_call(_prompt: str) -> None:
        if arm["armed"]:
            return
        arm["armed"] = True
        with env.database.session(write=True) as session:
            session.execute(text("DELETE FROM embedding_vector WHERE subject_id = 'sec-1'"))

    env.generation.on_call = _on_first_call
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[1].outcome == "evaluated_with_mappings"
    run = _run_row(env.database, run_id)
    assert run.status == "succeeded"
    # Claim-time rebuild (control + two sections) + exactly ONE on-demand
    # re-embed of the deleted row — every input capped, the long section
    # never embedded verbatim.
    assert env.embedding.calls.count(_LONG_EMBED_KEY) == 2
    assert _LONG_SECTION not in env.embedding.calls
    assert all(len(text) <= _LONG_BUDGET for text in env.embedding.calls)


def test_a_mid_run_embedding_failure_is_the_embedding_failed_bucket(
    env: SimpleNamespace,
) -> None:
    _standard(env, second_section=True)
    env.generation.enqueue(_ready_output("sec-0"))
    arm = {"armed": False}

    def _on_first_call(_prompt: str) -> None:
        if arm["armed"]:
            return
        arm["armed"] = True
        with env.database.session(write=True) as session:
            session.execute(text("DELETE FROM embedding_vector WHERE subject_id = 'sec-1'"))
        env.embedding.fail_on_text = _SECTION_2  # the on-demand re-embed fails

    env.generation.on_call = _on_first_call
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "evaluated_with_mappings"  # D5: the completed result stands
    assert rows[1].outcome == "failed"
    assert rows[1].failure_category == "embedding_failed"
    run = _run_row(env.database, run_id)
    assert run.status == "partially_succeeded"
    assert run.stop_reason == "coordinator_error"  # not stop-reason vocabulary


def test_a_claim_time_embedding_failure_fails_the_run_at_startup(
    env: SimpleNamespace,
) -> None:
    """The claim-time ensure is the §4.6 startup bucket: no section is
    touched."""
    _standard(env)
    env.embedding.fail_on_text = _SECTION_1  # armed BEFORE the claim
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    assert run.status == "failed"
    assert run.stop_reason == "embedding_index_unavailable"
    assert all(row.outcome == "pending" for row in _section_rows(env.database, run_id))


# --- §5.5 budget ---


def test_an_assembled_prompt_over_the_budget_fails_context_too_small(
    env: SimpleNamespace,
) -> None:
    _standard(env)
    small = _FakeGenerationProvider(context_tokens=1024)  # budget (1024-1024)*4 = 0
    env.manager.attach("generation", small, display_name=small.descriptor.display_name)
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "failed"
    assert rows[0].failure_category == "context_too_small"
    assert rows[0].attempt_count == 0
    assert small.calls == []  # the model was never reached
    run = _run_row(env.database, run_id)
    assert run.status == "failed"


def test_the_call_timeout_and_attempt_constants_are_pinned() -> None:
    assert EVALUATION_CALL_TIMEOUT_S == 180.0
    assert MAX_GENERATION_ATTEMPTS == 2


# --- §5.5 capacity: token accounting (S8-11-02, PD-030) -----------------------------


def test_tokenizer_accounting_admits_the_worst_case_top_n_prompt(
    env: SimpleNamespace,
) -> None:
    """A `PromptAccountingCapable` provider is authoritative: its
    account (real tokenizer counts, `fits=True`) sends the section to
    generation even where the legacy char budget would refuse — the
    coordinator never runs BOTH checks for one provider."""
    _standard(env)
    accounting = _AccountingGenerationProvider(account=_account())
    env.manager.attach("generation", accounting, display_name=accounting.descriptor.display_name)
    accounting.enqueue(_ready_output("sec-0"))
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "evaluated_with_mappings"
    assert len(accounting.calls) == 1  # generation reached exactly once
    assert len(accounting.account_calls) == 1
    system, user = accounting.account_calls[0]
    assert system == SYSTEM_PROMPT  # the exact system text generation gets
    assert user == accounting.calls[0][0]  # the assembled user prompt, verbatim


def test_tokenizer_accounting_refusal_is_explicit_context_too_small(
    env: SimpleNamespace,
) -> None:
    """`fits=False` in tokenizer mode: explicit `context_too_small`,
    attempt_count 0 (the model was never reached), and the supplied-target
    rows are ALREADY persisted (the A2 ordering at the check site)."""
    _standard(env)
    accounting = _AccountingGenerationProvider(account=_account(fits=False))
    env.manager.attach("generation", accounting, display_name=accounting.descriptor.display_name)
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "failed"
    assert rows[0].failure_category == "context_too_small"
    assert rows[0].attempt_count == 0
    assert accounting.calls == []  # the model was never reached
    assert len(accounting.account_calls) == 1  # accounting ran, exactly once
    supplied = _supplied_rows(env.database, run_id)
    assert len(supplied) >= 1  # the A2 record: what WOULD have been supplied
    assert all(row.supplied_order >= 0 for row in supplied)
    run = _run_row(env.database, run_id)
    assert run.status == "failed"


def test_non_accounting_provider_keeps_the_char_budget_path(
    env: SimpleNamespace,
) -> None:
    """A provider WITHOUT `PromptAccountingCapable` (every pre-existing
    fake): no accounting call is attempted, the legacy char budget
    admits the small standard prompt, and generation proceeds."""
    _standard(env)
    assert not isinstance(env.generation, PromptAccountingCapable)
    env.generation.enqueue(_ready_output("sec-0"))
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "evaluated_with_mappings"
    assert len(env.generation.calls) == 1  # the char path let it through


def test_estimate_mode_refusal_is_also_context_too_small(env: SimpleNamespace) -> None:
    """The estimate-mode degradation refuses with the SAME explicit
    category — a degraded accounting answer never becomes a silent
    admission."""
    _standard(env)
    accounting = _AccountingGenerationProvider(
        account=_account(mode="estimate", budget_unit="chars", fits=False)
    )
    env.manager.attach("generation", accounting, display_name=accounting.descriptor.display_name)
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "failed"
    assert rows[0].failure_category == "context_too_small"
    assert rows[0].attempt_count == 0
    assert accounting.calls == []


def test_over_budget_log_carries_numbers_only(
    env: SimpleNamespace, caplog: pytest.LogCaptureFixture
) -> None:
    """T-10 at the accounting check site: the over-budget warning carries
    mode labels and counts only — the section's content sentinel appears
    in no log record (message or structured extra)."""
    _standard(env)
    accounting = _AccountingGenerationProvider(account=_account(fits=False))
    env.manager.attach("generation", accounting, display_name=accounting.descriptor.display_name)
    env.service.create_run("art-1")
    with caplog.at_level(logging.DEBUG):
        env.coordinator.run_pending_sync()
    sentinel = _MARK.casefold()
    over_budget = [r for r in caplog.records if r.getMessage() == "analysis_prompt_over_budget"]
    assert len(over_budget) == 1
    for record in caplog.records:
        assert sentinel not in record.getMessage().casefold()
        for key, value in record.__dict__.items():
            if isinstance(value, str):
                assert sentinel not in value.casefold(), key
    fields = over_budget[0].__dict__
    assert fields["accounting_mode"] == "tokenizer"
    assert fields["budget_unit"] == "tokens"
    assert fields["context_tokens"] == 16_384
    assert fields["budget_tokens"] == 15_872
    assert fields["templated_tokens"] == 174


def test_the_call_deadline_is_passed_through_to_the_provider(
    env: SimpleNamespace,
) -> None:
    _standard(env)
    env.generation.enqueue(_ready_output("sec-0"))
    env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    assert env.generation.calls[0][2] == EVALUATION_CALL_TIMEOUT_S
    assert env.generation.calls[0][3] is not None  # the system prompt rides along


# --- cancellation (§7.3 executor side) ---


def test_cancellation_intent_stops_the_run_at_the_first_boundary(
    env: SimpleNamespace,
) -> None:
    _standard(env, second_section=True)
    run_id = env.service.create_run("art-1")
    request_cancellation(run_id)
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    assert run.status == "cancelled"
    assert run.stop_reason == "cancelled_by_user"
    assert run.completed_at is not None
    assert all(row.outcome == "pending" for row in _section_rows(env.database, run_id))


def test_cancellation_between_retries_leaves_the_section_running(
    env: SimpleNamespace,
) -> None:
    """§4.7 honesty: the intent is honored before attempt 2; the in-flight
    section stays `running` (rows left as they are)."""
    _standard(env)
    run_id = env.service.create_run("art-1")

    def _cancel_on_first_call(_prompt: str) -> None:
        request_cancellation(run_id)

    env.generation.on_call = _cancel_on_first_call
    env.generation.enqueue(ModelRuntimeError("invalid_output"))  # attempt 1: retryable
    env.generation.enqueue(_ready_output("sec-0"))  # attempt 2: never reached
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    assert run.status == "cancelled"
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "running"  # the honest in-flight state
    assert rows[0].attempt_count == 0  # never terminally committed
    assert len(env.generation.calls) == 1
    assert not cancel_requested(run_id)  # the intent is cleared after the transition


def test_completed_sections_survive_a_late_cancellation(env: SimpleNamespace) -> None:
    """D5 + §3.1 precedence: intent recorded while the FINAL section's
    call was in flight does not undo that call — it completed honestly
    and its candidate stands — but pending intent preempts aggregation
    (`_finish_run`'s boundary check), so the run is `cancelled`, never
    `succeeded`. BOTH sections must reach the model: the default second
    section is the no-candidates filler (never called, no boundary to
    honor intent at), so it is seeded with retrievable content."""
    _standard(env, second_section=True, second_section_content=_SECTION_1)
    run_id = env.service.create_run("art-1")
    env.generation.enqueue(_ready_output("sec-0"))

    def _cancel_on_second_entry(prompt: str) -> None:
        if "sec-1" in prompt:
            request_cancellation(run_id)

    env.generation.on_call = _cancel_on_second_entry
    env.generation.enqueue(_ready_output("sec-1"))
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    assert run.status == "cancelled"
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "evaluated_with_mappings"
    assert rows[1].outcome == "evaluated_with_mappings"  # the call completed; D5 keeps it
    assert len(_candidates(env.database, run_id)) == 2


# --- sanitized failures (T-10) + unexpected internals ---


def test_an_unexpected_section_exception_is_sanitized_and_never_leaks(
    env: SimpleNamespace, caplog: pytest.LogCaptureFixture
) -> None:
    # Hostile content everywhere (seeded — the immutability trigger
    # forbids post-INSERT edits) + a provider that explodes with content
    # in the message: nothing may reach the database or the logs.
    _standard(env, section_content=f"{_MARK} {_SECTION_1}")
    env.generation.enqueue(RuntimeError(f"explode {_MARK}"))
    run_id = env.service.create_run("art-1")
    with caplog.at_level(logging.DEBUG):
        env.coordinator.run_pending_sync()
    rows = _section_rows(env.database, run_id)
    assert rows[0].outcome == "failed"
    assert rows[0].failure_category == "server_error"
    run = _run_row(env.database, run_id)
    assert run.status == "failed"
    assert _MARK not in (rows[0].failure_category or "")
    for record in caplog.records:
        assert _MARK not in record.getMessage()


def test_an_unexpected_claim_exception_fails_coordinator_error(
    env: SimpleNamespace,
) -> None:
    _standard(env)
    env.embedding.broken_describe = True  # raises ValueError at identity resolution
    run_id = env.service.create_run("art-1")
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    assert run.status == "failed"
    assert run.stop_reason == "coordinator_error"
    assert all(row.outcome == "pending" for row in _section_rows(env.database, run_id))


def test_a_release_vanished_after_create_fails_framework_data_missing(
    env: SimpleNamespace,
) -> None:
    """The claim re-snapshots inside its transaction: a release deleted
    between create and claim (a state normal writes cannot produce) is
    the mapped startup failure."""
    import sqlite3

    _standard(env)
    run_id = env.service.create_run("art-1")
    raw = sqlite3.connect(env.database_path)
    try:
        raw.execute("DELETE FROM catalog_release WHERE id = 'rel-1'")
        raw.commit()
    finally:
        raw.close()
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    assert run.status == "failed"
    assert run.stop_reason == "framework_data_missing"


def test_a_guard_race_at_claim_fails_the_mapped_stop_reason(
    env: SimpleNamespace,
) -> None:
    """The §7.2 guard race: the role is emptied between the create-time
    peek and the claim capture (the S7-04 precedent)."""
    _standard(env)
    run_id = env.service.create_run("art-1")
    env.manager.stop("generation")
    env.coordinator.run_pending_sync()
    run = _run_row(env.database, run_id)
    assert run.status == "failed"
    assert run.stop_reason == "model_not_ready"
    assert all(row.outcome == "pending" for row in _section_rows(env.database, run_id))


def test_analysis_error_categories_are_validated_at_construction() -> None:
    with pytest.raises(ValueError, match="unknown analysis failure category"):
        AnalysisError("made_up_category")
