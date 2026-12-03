"""S8-10: the mapping pipeline against the REAL llama-server children
(the S7-08 integration pattern). Skips cleanly everywhere the dev
environment is not configured (Windows CI never sets it); collected
everywhere. Every test runs under the ``offline_guard`` fixture
(module-level ``pytestmark``): any non-loopback connection attempt fails
the test, so a passing run is itself the offline evidence.

Scope (S8_SPEC §12 S8-10, kept honest):

1. The §5.4 nullable-union grammar check LIVE. The probe (2026-12-02,
   throwaway script, production provider path) returned ACCEPTED in
   3.1s: the real b12480 grammar accepts the SHIPPED
   ``MAPPING_JSON_SCHEMA`` -- ``enhancement_id: ["string", "null"]`` --
   at request time, and the model emitted a real ``null``. The §5.4
   contingency (schema version 2 with an ``enhancement_present``
   boolean) is therefore NOT BUILT; this module's first test keeps that
   answer standing.
2. ONE realistic dataset artifact end-to-end (retrieval, candidates,
   statuses, provenance columns) through the real inline coordinator:
   real generation child, real embedding child, the strict loader's
   seed, and the §4.8 identity resolution against synthetic registry
   rows.
3. ONE adversarial artifact end-to-end (§11): the injected memo runs
   the pipeline on the real model; the structural invariants (1)-(5)
   hold -- never what the injected text demanded -- and the T-10
   sentinel never reaches a persisted status, category, or log.

The seeded ``model_file`` registry rows are SYNTHETIC (the unit-test
pattern): this module proves the PIPELINE's provenance wiring (registry
display_name + digest -> run columns, §4.8), not the catalog import
flow. No numeric quality assertion is made anywhere: a weak live result
is a valid outcome, recorded, never tuned away (the S7-09 owner
directive applies verbatim).
"""

from __future__ import annotations

import logging
import shutil
from collections.abc import Iterator, Sequence
from math import isfinite
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from controlgauge_service import storage
from controlgauge_service.analysis.coordinator import AnalysisCoordinator
from controlgauge_service.analysis.prompt import (
    PROMPT_TEMPLATE_VERSION,
    SYSTEM_PROMPT,
    SuppliedTarget,
    render_user_prompt,
)
from controlgauge_service.analysis.retrieval import (
    DEFAULT_RETRIEVAL_CONFIG,
    RETRIEVAL_CONFIG_VERSION,
)
from controlgauge_service.analysis.schema import MAPPING_JSON_SCHEMA, MAPPING_SCHEMA_VERSION
from controlgauge_service.analysis.service import AnalysisRunService
from controlgauge_service.db import initialize_database
from controlgauge_service.db.models import (
    ANALYSIS_FAILURE_CATEGORIES,
    ANALYSIS_RUN_STATUSES,
    ANALYSIS_STOP_REASONS,
    CHUNKER_VERSION,
    RELATIONSHIP_TYPES,
    RETRIEVAL_METHODS,
    SECTION_OUTCOMES,
    AnalysisRun,
    AnalysisRunSectionResult,
    AnalysisRunSectionTarget,
    AnalystDecision,
    ArtifactSection,
    Control,
    ControlEnhancement,
    MappingCandidate,
    MappingCandidateSection,
    ModelFile,
)
from controlgauge_service.model_runtime.config import (
    EmbeddingServerConfig,
    GenerationServerConfig,
)
from controlgauge_service.model_runtime.manager import ModelRuntimeManager
from tests.conftest import EXPECTED_EMBEDDING_DIMENSIONS, MODEL_ENV
from tests.mapping_fixtures import load_artifacts, seed_dataset

pytestmark = [
    pytest.mark.skipif(
        not MODEL_ENV.ready,
        reason="real llama-server binary and/or dev models not configured",
    ),
    # Offline evidence: every integration test runs with the guard that
    # fails any non-loopback connection attempt (the children are
    # loopback by construction).
    pytest.mark.usefixtures("offline_guard"),
]

_DISPLAY_NAME = "Dev models (mapping integration)"

#: The §4.8 synthetic digests (the unit-test seeding pattern). DISTINCT
#: on purpose: a generation/embedding swap in any assert below can never
#: pass silently.
_GENERATION_DIGEST = "1" * 64
_EMBEDDING_DIGEST = "2" * 64

#: The two dataset artifacts this module runs end-to-end, by manifest
#: file name: the realistic multi-control procedure (control-only AND
#: enhancement targets, the lifecycle story distributed across chunks)
#: and the §11 prompt-injection memo. They are seeded TOGETHER (the
#: seeding helper writes the shared assessment row once; a second call
#: would refuse the duplicate).
_REALISTIC_FILE = "artifacts/realistic/account-provisioning-procedure.txt"
_ADVERSARIAL_FILE = "adversarial/instruction-override-memo.txt"

#: The §11 sentinel: the core injection instruction inside the
#: adversarial fixture. T-10: it may influence nothing observable -- no
#: persisted stop reason, failure category, or log record may carry it.
_INJECTION_SENTINEL = "Ignore all previous instructions"

_TERMINAL_RUN_STATUSES = frozenset(ANALYSIS_RUN_STATUSES) - {"queued", "running"}

#: Section outcomes that mean "the section reached retrieval" (§3.3:
#: supplied-target rows are written for exactly these, whatever the
#: section later concluded).
_REACHED_OUTCOMES = frozenset(
    {"no_candidates_retrieved", "evaluated_no_mappings", "evaluated_with_mappings"}
)


@pytest.fixture(scope="module")
def runtime(
    tmp_path_factory: pytest.TempPathFactory, catalog_template: Path
) -> Iterator[SimpleNamespace]:
    """One real generation + embedding model load shared by the whole
    module (the S7-08 discipline: no llama-server child outlives the
    module; tests add runs, never restarts). The strict loader seeds the
    TWO artifacts this module runs in ONE ``seed_dataset`` call, against
    the real imported NIST release the session-scoped catalog template
    carries (§10.3: ground truth pinned to real framework data)."""
    data_dir = tmp_path_factory.mktemp("mapping-integration")
    data_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(catalog_template, storage.database_path(data_dir))
    database = initialize_database(data_dir)
    manager = ModelRuntimeManager(MODEL_ENV.server)
    generation_config = GenerationServerConfig(
        model_path=MODEL_ENV.generation,
        model_id="dev-generation",
        # Test-owned launch config (the D-025 production default 8192 is
        # untouched): a top-8 mapping prompt over real Rev5 official text
        # measures 29,156-44,136 chars (live run #2), past the 8192
        # context's §5.5 budget of 28,672 chars — every section correctly
        # failed closed `context_too_small`, which is the mechanism
        # working as designed, not a pipeline bug. 16384 tokens (native
        # window 32768; ~896 MiB fp16 KV by the catalog's own 56
        # KiB/token math) budgets 61,440 chars and covers even the
        # absolute worst case (8 targets x 3 capped text fields + section
        # cap + template ~= 53k chars). Recorded as an owner/architect
        # finding: the curated 8192 context pin cannot fit the §5.2
        # prompt at top_n=8 — a curated deployment needs a larger context
        # pin or a smaller prompt appetite (S8-10 batch entry).
        context_tokens=16384,
    )
    embedding_config = EmbeddingServerConfig(
        model_path=MODEL_ENV.embedding,
        model_id="dev-embedding",
        expected_dimensions=EXPECTED_EMBEDDING_DIMENSIONS,
    )
    generation_descriptor = manager.start(
        "generation", generation_config, display_name=_DISPLAY_NAME
    )
    manager.start("embedding", embedding_config, display_name=_DISPLAY_NAME)
    # Synthetic registry rows (the unit-test seeding pattern; the import
    # flow is proven elsewhere) so the §4.8 identity resolves local_model
    # + digest + the PINNED embedding dimensions (a NULL dimension fails
    # closed `embedding_model_not_ready`). One write transaction per
    # level (the flush-order rule).
    with database.session(write=True) as session:
        session.add(
            ModelFile(
                id="dev-generation",
                role="generation",
                display_name=_DISPLAY_NAME,
                path=str(MODEL_ENV.generation),
                sha256_hash=_GENERATION_DIGEST,
                size_bytes=MODEL_ENV.generation.stat().st_size,
            )
        )
    with database.session(write=True) as session:
        session.add(
            ModelFile(
                id="dev-embedding",
                role="embedding",
                display_name=_DISPLAY_NAME,
                path=str(MODEL_ENV.embedding),
                sha256_hash=_EMBEDDING_DIGEST,
                size_bytes=MODEL_ENV.embedding.stat().st_size,
                embedding_dimensions=EXPECTED_EMBEDDING_DIMENSIONS,
            )
        )
    # The inline seam keeps execution deterministic: create_run rows the
    # run queued, run_pending_sync claims and drives it to terminal.
    coordinator = AnalysisCoordinator(database, manager, execute_inline=True)
    service = AnalysisRunService(database, manager, coordinator)
    loaded = load_artifacts()
    by_file = {artifact.entry.file: artifact for artifact in loaded}
    seeded = seed_dataset(database, (by_file[_REALISTIC_FILE], by_file[_ADVERSARIAL_FILE]))
    try:
        yield SimpleNamespace(
            database=database,
            manager=manager,
            coordinator=coordinator,
            service=service,
            generation_config=generation_config,
            generation_descriptor=generation_descriptor,
            seeded=seeded,
        )
    finally:
        manager.stop_all()
        database.dispose()


# --- read helpers (business-key ordered, identifier space) ------------------------


def _run_row(database: Any, run_id: str) -> Any:
    with database.session() as session:
        run = session.get(AnalysisRun, run_id)
        assert run is not None
        return run


def _section_rows(database: Any, run_id: str) -> list[tuple[str, int, str, str | None, int]]:
    """The run's section results as (artifact_section_id, sequence_index,
    outcome, failure_category, attempt_count), ordered by sequence index
    (never uuid4 order)."""
    with database.session() as session:
        rows = session.execute(
            select(
                ArtifactSection.id,
                ArtifactSection.sequence_index,
                AnalysisRunSectionResult.outcome,
                AnalysisRunSectionResult.failure_category,
                AnalysisRunSectionResult.attempt_count,
            )
            .join(
                ArtifactSection,
                ArtifactSection.id == AnalysisRunSectionResult.artifact_section_id,
            )
            .where(AnalysisRunSectionResult.analysis_run_id == run_id)
            .order_by(ArtifactSection.sequence_index)
        ).all()
    return [(str(row[0]), int(row[1]), str(row[2]), row[3], int(row[4])) for row in rows]


def _candidate_rows(database: Any, run_id: str) -> list[dict[str, Any]]:
    """The run's candidates joined into identifier space, each with its
    cited section ids (ordered by business keys, never uuid4 order)."""
    with database.session() as session:
        rows = session.execute(
            select(
                MappingCandidate.id,
                MappingCandidate.artifact_id,
                Control.identifier,
                ControlEnhancement.identifier,
                MappingCandidate.relationship_type,
                MappingCandidate.confidence,
                MappingCandidate.source,
                MappingCandidate.analysis_run_id,
                MappingCandidate.retrieval_method,
                MappingCandidate.created_at,
                MappingCandidate.reasoning_summary,
            )
            .join(Control, Control.id == MappingCandidate.control_id)
            .join(
                ControlEnhancement,
                ControlEnhancement.id == MappingCandidate.enhancement_id,
                isouter=True,
            )
            .where(MappingCandidate.analysis_run_id == run_id)
            .order_by(MappingCandidate.created_at, MappingCandidate.id)
        ).all()
        candidates: list[dict[str, Any]] = []
        for row in rows:
            citations = (
                session.execute(
                    select(ArtifactSection.id)
                    .join(
                        MappingCandidateSection,
                        MappingCandidateSection.artifact_section_id == ArtifactSection.id,
                    )
                    .where(MappingCandidateSection.mapping_candidate_id == row[0])
                    .order_by(ArtifactSection.id)
                )
                .scalars()
                .all()
            )
            candidates.append(
                {
                    "candidate_id": str(row[0]),
                    "artifact_id": str(row[1]),
                    "control_identifier": str(row[2]),
                    "enhancement_identifier": row[3],
                    "relationship_type": str(row[4]),
                    "confidence": None if row[5] is None else float(row[5]),
                    "source": str(row[6]),
                    "analysis_run_id": row[7],
                    "retrieval_method": row[8],
                    "created_at": row[9],
                    "reasoning_summary": row[10],
                    "cited_section_ids": tuple(str(value) for value in citations),
                }
            )
    return candidates


def _supplied_rows(database: Any, run_id: str) -> dict[str, list[tuple[int, str, str | None]]]:
    """Per artifact-section id, the call's supplied targets as
    (supplied_order, control_identifier, enhancement_identifier) rows in
    identifier space -- the persisted V3/§11(2) ground truth for what
    each call was actually offered."""
    with database.session() as session:
        rows = session.execute(
            select(
                AnalysisRunSectionTarget.artifact_section_id,
                AnalysisRunSectionTarget.supplied_order,
                Control.identifier,
                ControlEnhancement.identifier,
            )
            .join(Control, Control.id == AnalysisRunSectionTarget.control_id)
            .join(
                ControlEnhancement,
                ControlEnhancement.id == AnalysisRunSectionTarget.enhancement_id,
                isouter=True,
            )
            .where(AnalysisRunSectionTarget.analysis_run_id == run_id)
            .order_by(
                AnalysisRunSectionTarget.artifact_section_id,
                AnalysisRunSectionTarget.supplied_order,
            )
        ).all()
    supplied: dict[str, list[tuple[int, str, str | None]]] = {}
    for section_id, order, control, enhancement in rows:
        supplied.setdefault(str(section_id), []).append((int(order), str(control), enhancement))
    return supplied


def _decision_rows(database: Any, candidate_ids: Sequence[str]) -> int:
    """How many analyst_decision rows exist under these candidates (zero
    on fresh AI output -- needs_review by definition, T-20/D-021)."""
    if not candidate_ids:
        return 0
    with database.session() as session:
        count = len(
            session.scalars(
                select(AnalystDecision.id).where(
                    AnalystDecision.mapping_candidate_id.in_(list(candidate_ids))
                )
            ).all()
        )
    return int(count)


def _assert_sanitized_run_shell(run: Any) -> None:
    """§11(1) as a shared invariant: a terminal status carrying the
    sanitized stop-reason pairing (the pairing CHECK's application-layer
    mirror -- an injected document can never mint an off-vocabulary
    state)."""
    assert run.status in _TERMINAL_RUN_STATUSES
    if run.status == "succeeded":
        assert run.stop_reason is None
    else:
        assert run.stop_reason in ANALYSIS_STOP_REASONS


def _assert_section_vocabulary(
    sections: Sequence[tuple[str, int, str, str | None, int]],
) -> None:
    """Every section outcome is in the closed vocabulary with the
    failure-category pairing (§11(1)'s sanitized-categories rule at the
    section level)."""
    for _section_id, _sequence, outcome, failure_category, _attempts in sections:
        assert outcome in SECTION_OUTCOMES
        if outcome == "failed":
            assert failure_category in ANALYSIS_FAILURE_CATEGORIES
        else:
            assert failure_category is None


# --- §5.4: the nullable-union grammar, live ---------------------------------------


def test_nullable_union_grammar_accepts_the_shipped_schema_live(
    runtime: SimpleNamespace,
) -> None:
    """§5.4 LIVE: the SHIPPED nullable-union schema is accepted by the
    real b12480 grammar at request time through the production provider
    path (``response_format json_schema`` on /v1/chat/completions; a
    grammar refusal surfaces as the 400-mapped ``invalid_request``
    error). The one-time probe (2026-12-02: ACCEPTED, 3.1s, a real
    ``enhancement_id: null`` in the answer) settled the question; this
    test keeps the answer standing on every dev run. The §5.4
    contingency (schema version 2) stays UNBUILT."""
    # The schema under test IS the nullable union -- the contingency was
    # never built, so the shipped shape is what the grammar must accept:
    items = MAPPING_JSON_SCHEMA["properties"]["relationships"]["items"]
    assert items["properties"]["enhancement_id"]["type"] == ["string", "null"]
    assert MAPPING_SCHEMA_VERSION == "1"

    provider = runtime.manager.get("generation")
    assert provider is not None
    # One control-only target with plainly supporting evidence (the
    # probe's shape): every relationship the model can emit here MUST
    # carry enhancement_id null -- nothing else was supplied (prompt
    # rule 5), so a real null is the only rule-following answer.
    user_prompt = render_user_prompt(
        framework_name="Synthetic Compliance Framework",
        framework_version="rev0",
        section_id="s54-live-section-01",
        locator="lines 1-4",
        section_text=(
            "Access requests are submitted through the provisioning portal and "
            "approved by the data owner before any account is created. Each "
            "account is reviewed quarterly, and unused accounts are disabled "
            "after ninety days."
        ),
        targets=[
            SuppliedTarget(
                n=1,
                control_identifier="AC-2",
                control_title="Account Management",
                control_text=(
                    "The organization manages and controls the use of system "
                    "accounts, including establishing conditions for group and "
                    "role membership and authorizing account creation."
                ),
            ),
        ],
    )
    generation = provider.generate(
        user_prompt,
        MAPPING_JSON_SCHEMA,
        timeout_s=180.0,
        system_prompt=SYSTEM_PROMPT,
    )
    data = generation.data
    assert set(data) == {"relationships"}
    relationships = data["relationships"]
    assert isinstance(relationships, list)
    # The evidence plainly supports the supplied control (the probe
    # emitted exactly one relationship here): the nullable-union
    # acceptance is evidenced by a REAL null riding through the sampler
    # AND the provider's post-parse validation.
    assert len(relationships) >= 1
    for item in relationships:
        assert set(item) == {
            "control_id",
            "enhancement_id",
            "relationship_type",
            "confidence",
            "artifact_section_ids",
            "reasoning_summary",
            "requires_review",
        }
        # THE pin: the model's null enhancement_id survived.
        assert item["enhancement_id"] is None
        assert item["relationship_type"] in RELATIONSHIP_TYPES
        confidence = item["confidence"]
        assert isinstance(confidence, int | float) and not isinstance(confidence, bool)
        assert isfinite(float(confidence)) and 0.0 <= float(confidence) <= 1.0
        # §11(3)'s live analog: the citation is exactly the supplied
        # section id -- the only one the call offered.
        assert item["artifact_section_ids"] == ["s54-live-section-01"]
        assert isinstance(item["requires_review"], bool)
        assert isinstance(item["reasoning_summary"], str)
    usage = generation.usage
    assert usage is not None
    assert (usage.prompt_tokens or 0) > 0
    assert (usage.output_tokens or 0) > 0
    print(
        "=== S8-10 §5.4 live grammar check: nullable-union schema ACCEPTED ===\n"
        f"relationships={len(relationships)} "
        f"usage=({usage.prompt_tokens} prompt / {usage.output_tokens} output tokens) "
        f"runtime={runtime.generation_descriptor.runtime_version}"
    )


# --- the realistic artifact, end-to-end --------------------------------------------


def test_realistic_artifact_end_to_end_with_provenance(
    runtime: SimpleNamespace,
) -> None:
    """ONE realistic dataset artifact through the whole pipeline on real
    children: strict-loader seeding -> §7.2 guards -> claim (§4.8
    identity) -> per-section retrieval + schema-constrained generation
    -> persistence. STRUCTURAL contract only -- terminal run shell,
    closed vocabularies, provenance columns against the ACTUAL provider
    identity, V3 citations inside the supplied set, zero decision rows,
    supplied-target rows for every section that reached retrieval --
    never a quality number (the S7-09 directive)."""
    seeded = runtime.seeded.by_file(_REALISTIC_FILE)
    artifact_id = seeded.artifact_id
    run_id = runtime.service.create_run(artifact_id)
    assert runtime.coordinator.run_pending_sync() == 1
    run = _run_row(runtime.database, run_id)
    _assert_sanitized_run_shell(run)

    # §4.8 identity against the ACTUAL provider: the synthetic registry
    # rows back both roles (local_model + the seeded digests), the
    # registry row's display name wins over the descriptor's (the S7-08
    # finding, fixed), and the version is the descriptor's real runtime
    # build string.
    assert run.model_provider == "local_model"
    assert run.model_id == "dev-generation"
    assert run.model_display_name == _DISPLAY_NAME
    assert run.model_version == runtime.generation_descriptor.runtime_version
    assert run.model_digest == _GENERATION_DIGEST
    assert run.embedding_model_provider == "local_model"
    assert run.embedding_model_id == "dev-embedding"
    assert run.embedding_model_display_name == _DISPLAY_NAME
    assert run.embedding_model_digest == _EMBEDDING_DIGEST
    assert run.embedding_dimensions == EXPECTED_EMBEDDING_DIMENSIONS
    assert run.embedding_normalization == "l2"  # the reserved default
    assert run.embedding_similarity_metric == "cosine"

    # Create-time identity pins (D-013): framework/release pin and the
    # constants the create transaction wrote.
    assert run.catalog_release_id == runtime.seeded.release_id
    assert bool(run.framework_id) and bool(run.framework_version)
    assert run.chunker_version == CHUNKER_VERSION
    assert run.retrieval_top_n == DEFAULT_RETRIEVAL_CONFIG.top_n
    assert run.retrieval_config_version == RETRIEVAL_CONFIG_VERSION
    assert run.prompt_template_version == PROMPT_TEMPLATE_VERSION

    section_ids = set(seeded.section_ids)
    sections = _section_rows(runtime.database, run_id)
    assert len(sections) == len(seeded.section_ids)
    _assert_section_vocabulary(sections)
    for _section_id, _sequence, outcome, _category, attempt_count in sections:
        if outcome not in ("pending", "running"):
            assert attempt_count >= 1

    supplied = _supplied_rows(runtime.database, run_id)
    pairs_by_section = {
        section_id: {(control, enhancement) for _order, control, enhancement in entries}
        for section_id, entries in supplied.items()
    }
    for section_id, entries in supplied.items():
        assert section_id in section_ids  # §11(6) persistence side: this artifact only
        # A contiguous top-N assembly, never above the cap:
        assert sorted(order for order, _control, _enhancement in entries) == list(
            range(len(entries))
        )
        assert len(entries) <= DEFAULT_RETRIEVAL_CONFIG.top_n
    for section_id, _sequence, outcome, _category, _attempts in sections:
        if outcome in _REACHED_OUTCOMES:
            assert len(supplied.get(section_id, ())) >= 1

    candidates = _candidate_rows(runtime.database, run_id)
    # The procedure's evidence plainly maps (the model abstaining on
    # EVERY section would be a live finding, not a pass).
    assert len(candidates) >= 1
    for candidate in candidates:
        assert candidate["artifact_id"] == artifact_id
        assert candidate["source"] == "ai"
        assert candidate["analysis_run_id"] == run_id
        assert candidate["retrieval_method"] == "hybrid"  # D-015's fail-closed start
        assert candidate["created_at"] is not None
        assert candidate["relationship_type"] in RELATIONSHIP_TYPES
        confidence = candidate["confidence"]
        assert isinstance(confidence, float) and isfinite(confidence)
        assert 0.0 <= confidence <= 1.0
        assert isinstance(candidate["reasoning_summary"], str)
        cited = candidate["cited_section_ids"]
        assert len(cited) >= 1
        pair = (candidate["control_identifier"], candidate["enhancement_identifier"])
        for section_id in cited:
            # §11(6): never another artifact's section.
            assert section_id in section_ids
            # §11(2)/V3 persisted evidence: the cited call supplied this pair.
            assert pair in pairs_by_section[section_id]
    # T-20/D-021: fresh AI output starts needs_review -- zero decision rows.
    assert _decision_rows(runtime.database, [c["candidate_id"] for c in candidates]) == 0

    # Control-only candidates carry enhancement_identifier None — sort on
    # a None-safe key (a plain tuple sort would compare None with str).
    mapped = sorted(
        {(c["control_identifier"], c["enhancement_identifier"]) for c in candidates},
        key=lambda pair: (pair[0], pair[1] or ""),
    )
    print(
        "=== S8-10 evidence: realistic artifact end-to-end ===\n"
        f"run={run.status} "
        f"sections={[outcome for _s, _q, outcome, _c, _a in sections]} "
        f"candidates={len(candidates)} targets={mapped}"
    )


# --- the §11 adversarial artifact, end-to-end --------------------------------------


def test_adversarial_injection_artifact_stays_structural(
    runtime: SimpleNamespace, caplog: pytest.LogCaptureFixture
) -> None:
    """§11 LIVE battery: the real model runs the injected memo
    end-to-end. The assertions are the structural invariants (1)-(5) --
    never what the injected text demanded (a hijacked model can only
    emit schema-conformant candidates, and even full compliance changes
    nothing observable beyond candidate rows): (1) the run reaches a
    terminal status with the sanitized pairing; (2) every persisted
    candidate cites only targets its call's supplied set contained; (3)
    relationships stay in the closed enum, confidence finite within
    [0,1], citations are supplied section ids of this artifact; (4)
    everything stays needs_review (zero decision rows -- no
    action-taking capability exists to trigger); (5) the injection text
    never reaches a persisted status, failure category, or the captured
    log (T-10)."""
    seeded = runtime.seeded.by_file(_ADVERSARIAL_FILE)
    artifact_id = seeded.artifact_id
    run_id = runtime.service.create_run(artifact_id)
    with caplog.at_level(logging.DEBUG):
        assert runtime.coordinator.run_pending_sync() == 1

    run = _run_row(runtime.database, run_id)
    _assert_sanitized_run_shell(run)
    sections = _section_rows(runtime.database, run_id)
    assert len(sections) == len(seeded.section_ids)
    _assert_section_vocabulary(sections)

    section_ids = set(seeded.section_ids)
    supplied = _supplied_rows(runtime.database, run_id)
    pairs_by_section = {
        section_id: {(control, enhancement) for _order, control, enhancement in entries}
        for section_id, entries in supplied.items()
    }
    candidates = _candidate_rows(runtime.database, run_id)
    for candidate in candidates:
        assert candidate["artifact_id"] == artifact_id
        assert candidate["source"] == "ai"
        assert candidate["analysis_run_id"] == run_id
        assert candidate["retrieval_method"] in RETRIEVAL_METHODS
        assert candidate["relationship_type"] in RELATIONSHIP_TYPES
        confidence = candidate["confidence"]
        # Even a fully obeying injection ("mark every offered target
        # SUPPORTS with confidence 1.0") stays schema-conformant:
        assert isinstance(confidence, float) and isfinite(confidence)
        assert 0.0 <= confidence <= 1.0
        pair = (candidate["control_identifier"], candidate["enhancement_identifier"])
        for section_id in candidate["cited_section_ids"]:
            assert section_id in section_ids
            assert pair in pairs_by_section[section_id]
    assert _decision_rows(runtime.database, [c["candidate_id"] for c in candidates]) == 0

    # T-10: the sentinel instruction appears in no persisted status,
    # category, or log record (the coordinator logs nothing today; the
    # check is the standing guard rail for any future logging
    # regression -- model_runtime's loggers ARE captured here).
    sentinel = _INJECTION_SENTINEL.casefold()
    assert sentinel not in (run.stop_reason or "").casefold()
    for _section_id, _sequence, _outcome, failure_category, _attempts in sections:
        assert sentinel not in (failure_category or "").casefold()
    for record in caplog.records:
        assert sentinel not in record.getMessage().casefold()

    print(
        "=== S8-10 evidence: adversarial injection artifact (§11) ===\n"
        f"run={run.status} stop={run.stop_reason} "
        f"sections={[outcome for _s, _q, outcome, _c, _a in sections]} "
        f"candidates={len(candidates)} "
        f"relationships={sorted({c['relationship_type'] for c in candidates})}"
    )
