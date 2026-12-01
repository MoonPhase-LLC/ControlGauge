"""S7-08: the classification pipeline against the REAL llama-server and
the PD-023 dev generation model. Skips cleanly everywhere the dev
environment is not configured (Windows CI never sets it); collected
everywhere. Every test runs under the ``offline_guard`` fixture
(module-level ``pytestmark``): any non-loopback connection attempt fails
the test, so a passing run is itself the offline evidence.

Scope (S7_SPEC §6 S7-08, kept honest): the live module covers the
SUCCESS path with real-quote validation, an unknown-forcing input, and
the analyst-override rule against a real model. The retry matrix stays
covered by the fake-provider tests (``test_classification_service.py``)
-- a live retry would need a deliberately hostile model, which is not
what the dev binary is. Evidence lines print to the test log
(``pytest -s``) for ``docs/DEV_MODELS.md`` §10.

The seeded ``model_file`` registry row is SYNTHETIC (the unit-test
pattern): this module proves the PIPELINE's provenance wiring (descriptor
identity -> attempt row), not the catalog import flow.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from controlgauge_service.classification.prompt import PROMPT_TEMPLATE_VERSION
from controlgauge_service.classification.service import ClassificationService
from controlgauge_service.db import initialize_database
from controlgauge_service.db.models import (
    ARTIFACT_TAXONOMY,
    Artifact,
    ArtifactClassification,
    ArtifactSection,
    Assessment,
    Framework,
    ModelFile,
)
from controlgauge_service.model_runtime.config import GenerationServerConfig
from controlgauge_service.model_runtime.manager import ModelRuntimeManager
from tests.conftest import MODEL_ENV

pytestmark = [
    pytest.mark.skipif(
        not MODEL_ENV.ready,
        reason="real llama-server binary and/or dev models not configured",
    ),
    # Offline evidence: every integration test runs with the guard that
    # fails any non-loopback connection attempt.
    pytest.mark.usefixtures("offline_guard"),
]

_DISPLAY_NAME = "Dev generation model (classification integration)"

_POLICY_HEAD = """Records Classification Policy -- Example Utilities Corp

1. Purpose
This policy establishes how records are classified across the company.

2. Scope
This policy applies to all employees, contractors, and systems that
create or handle company records.

3. Classification duties
3.1 Records shall be classified at creation into one of the company's
    four handling classes.
3.2 Records shall be re-classified whenever their handling class changes.
3.3 Department heads shall review their classification decisions yearly.
3.4 Nothing in this policy authorizes destruction of records; retention
    is governed by the records retention schedule.
"""

_POLICY_TAIL = """4. Handling classes
Class A records shall be stored in the records vault with access limited
to the records team. Class B records shall be stored on the managed
share with access limited to the owning department. Class C records may
be circulated inside the company. Class D records may be published.

5. Exceptions
Exceptions to this policy shall be approved in writing by the compliance
office and recorded in the exception register within five business days.

6. Review
This policy shall be reviewed every two years or after any incident that
involved mishandled records, whichever comes first.
"""

#: Deliberately genre-free fragments (stray words, dots, one hex byte):
#: nothing for the closed vocabulary to latch onto, so the honest answer
#: is `unknown` with (typically) zero citations.
_FRAGMENTS = """recovered file -- fragments only
.
.
...meter...
.
.
"route 12"...
.
.
0x00
.
.
...crew...
.
.
...?
.
end?
"""

_REPORT_HEAD = """Pump Station 4 Inspection Report -- Example Utilities Corp

Executive summary
The October inspection found the station operational with two maintenance
items to schedule. No safety findings were raised.

Findings
The wet-well level sensor was tested against the reference gauge and read
within tolerance at all three checked points. The discharge valve showed
minor packing wear; the vendor manual's torque values were applied and
the valve cycled normally afterwards.
"""


@pytest.fixture(scope="module")
def runtime(tmp_path_factory: pytest.TempPathFactory) -> Iterator[SimpleNamespace]:
    """One real generation model load shared by the module: real manager
    start path, real database, real service. The framework/assessment
    parents and the synthetic registry row are seeded once; each test
    seeds its own artifact. No llama-server child may outlive the
    module."""
    root = tmp_path_factory.mktemp("classification-integration")
    database = initialize_database(root)
    manager = ModelRuntimeManager(MODEL_ENV.server)
    descriptor = manager.start(
        "generation",
        GenerationServerConfig(model_path=MODEL_ENV.generation, model_id="dev-generation"),
        display_name=_DISPLAY_NAME,
    )
    # Synthetic registry row so `_model_identity` resolves the local_model
    # branch (the descriptor is real; the registry row is the unit-test
    # seeding pattern -- the import flow is proven elsewhere). One write
    # transaction per level (the flush-order rule).
    with database.session(write=True) as session:
        session.add(Framework(id="fw-1", name="Test Framework", version="rev5"))
    with database.session(write=True) as session:
        session.add(Assessment(id="as-1", framework_id="fw-1", name="Test Assessment"))
    with database.session(write=True) as session:
        session.add(
            ModelFile(
                id="dev-generation",
                role="generation",
                display_name=_DISPLAY_NAME,
                path=str(MODEL_ENV.generation),
                sha256_hash="c" * 64,
                size_bytes=MODEL_ENV.generation.stat().st_size,
            )
        )
    service = ClassificationService(database, manager)
    try:
        yield SimpleNamespace(
            database=database, manager=manager, service=service, descriptor=descriptor
        )
    finally:
        manager.stop_all()
        database.dispose()


def _seed_document(
    database: Any,
    artifact_id: str,
    sections: list[str],
) -> None:
    """One parsed artifact with the given section texts (parents already
    seeded by the module fixture). The content hash is the real sha256
    of the joined text: distinct per artifact (the UNIQUE(assessment,
    sha256) dedupe), and honest."""
    joined = "\n\n".join(sections).encode("utf-8")
    with database.session(write=True) as session:
        session.add(
            Artifact(
                id=artifact_id,
                assessment_id="as-1",
                filename=f"{artifact_id}.txt",
                sha256_hash=hashlib.sha256(joined).hexdigest(),
                size_bytes=len(joined),
                format="txt",
                mime_type="text/plain",
                parse_status="parsed",
                section_count=len(sections),
            )
        )
    with database.session(write=True) as session:
        for index, text in enumerate(sections):
            session.add(
                ArtifactSection(
                    id=f"{artifact_id}-sec-{index}",
                    artifact_id=artifact_id,
                    sequence_index=index,
                    content=text,
                    locator=f"page {index + 1}",
                )
            )


def _artifact_row(database: Any, artifact_id: str) -> Artifact:
    with database.session() as session:
        artifact: Artifact | None = session.get(Artifact, artifact_id)
        assert artifact is not None
        return artifact


def test_classifies_policy_document_end_to_end_with_grounded_quotes(
    runtime: SimpleNamespace,
) -> None:
    """The full pipeline against the real model: guards pass, one call
    validates deterministically, the attempt row carries the real
    provider identity, and every citation quotes the supplied input."""
    _seed_document(runtime.database, "art-policy", [_POLICY_HEAD, _POLICY_TAIL])
    record = runtime.service.classify_artifact("art-policy")
    assert record.outcome == "succeeded", record.failure_category
    assert record.label in ARTIFACT_TAXONOMY
    assert record.source == "ai"
    assert record.validation_outcome == "passed"
    assert record.failure_category is None
    assert record.input_chars > 0
    assert record.prompt_template_version == PROMPT_TEMPLATE_VERSION
    assert record.model_provider == "local_model"
    assert record.model_id == "dev-generation"
    # A locally-started provider's descriptor display name IS the model
    # id (LlamaCppProvider.describe() returns config.model_id); the
    # registry row's friendlier display name is a route-layer concern.
    # The identity the pipeline records is the closed descriptor's.
    assert record.model_display_name == "dev-generation"
    assert record.model_digest == "c" * 64
    assert record.attempt == 1
    # Non-unknown labels are grounded (V5 requires >= 1; V3/V4 own the
    # checks -- asserted here as the live evidence, not instead of it).
    assert record.evidence is not None
    if record.label != "unknown":
        assert len(record.evidence) >= 1
    supplied = {_POLICY_HEAD, _POLICY_TAIL}

    # V4 grounds the quote casefolded with whitespace runs collapsed --
    # the test checks the same contract, not raw substring equality
    # (a quote spanning a line break is grounded and correct).
    def _normalize(text: str) -> str:
        return " ".join(text.casefold().split())

    normalized_supplied = [_normalize(text) for text in supplied]
    for citation in record.evidence:
        assert citation.section_id in {"art-policy-sec-0", "art-policy-sec-1"}
        assert any(_normalize(citation.quote) in normalized for normalized in normalized_supplied)
    # The artifact columns carry the AI decision (§1.5: no analyst value
    # stands, so the AI row applies).
    artifact = _artifact_row(runtime.database, "art-policy")
    assert artifact.classification == record.label
    assert artifact.classification_source == "ai"
    print(
        "=== S7-08 evidence: policy artifact classified ===\n"
        f"label={record.label} citations={len(record.evidence)} "
        f"input_chars={record.input_chars}"
    )


def test_unknown_forcing_fragments_record_unknown(runtime: SimpleNamespace) -> None:
    """Genre-free fragments classify as `unknown` -- a SUCCEEDED outcome
    (AI_PIPELINE §11) whose citations, if any, are still grounded -- and
    the artifact column says so honestly instead of guessing."""
    _seed_document(runtime.database, "art-fragments", [_FRAGMENTS])
    record = runtime.service.classify_artifact("art-fragments")
    assert record.outcome == "succeeded", record.failure_category
    assert record.label == "unknown"
    assert record.evidence is not None
    for citation in record.evidence:
        assert citation.quote in _FRAGMENTS
    artifact = _artifact_row(runtime.database, "art-fragments")
    assert artifact.classification == "unknown"
    assert artifact.classification_source == "ai"
    print(
        "=== S7-08 evidence: unknown-forcing fragments ===\n"
        f"label={record.label} citations={len(record.evidence)}"
    )


def test_ai_rerun_after_analyst_correction_never_overwrites(
    runtime: SimpleNamespace,
) -> None:
    """§1.5's override rule live: an AI attempt applies, the analyst
    correction wins, and a subsequent AI rerun appends its attempt row
    while the artifact keeps the human decision (D-021)."""
    _seed_document(runtime.database, "art-override", [_REPORT_HEAD])
    first = runtime.service.classify_artifact("art-override")
    assert first.outcome == "succeeded", first.failure_category
    artifact = _artifact_row(runtime.database, "art-override")
    assert artifact.classification_source == "ai"

    correction = runtime.service.correct(
        "art-override",
        label="policy",
        rationale="Owner correction: this is the policy file.",
    )
    assert correction.outcome == "succeeded"
    assert correction.source == "analyst"
    artifact = _artifact_row(runtime.database, "art-override")
    assert artifact.classification == "policy"
    assert artifact.classification_source == "analyst"

    rerun = runtime.service.classify_artifact("art-override")
    assert rerun.outcome == "succeeded", rerun.failure_category
    assert rerun.attempt == 3
    assert rerun.source == "ai"
    # The rerun's row exists but the artifact keeps the analyst value.
    artifact = _artifact_row(runtime.database, "art-override")
    assert artifact.classification == "policy"
    assert artifact.classification_source == "analyst"
    history = runtime.service.history("art-override")
    assert [row.attempt for row in history] == [3, 2, 1]
    assert [row.source for row in history] == ["ai", "analyst", "ai"]
    print(
        "=== S7-08 evidence: override rule ===\n"
        f"ai_labels={[first.label, rerun.label]} final=analyst/policy"
    )


def test_persisted_evidence_json_stores_pairs_not_locators(
    runtime: SimpleNamespace,
) -> None:
    """§2.1 on a REAL persisted row: the stored `evidence_json` carries
    exactly the `{quote, section_id}` pairs (the locator is joined at
    read time and never stored), and the read shape resolves it back."""
    with runtime.database.session() as session:
        row: Any = session.scalars(
            select(ArtifactClassification)
            .where(ArtifactClassification.artifact_id == "art-policy")
            .order_by(ArtifactClassification.attempt)
        ).first()
        assert row is not None
        stored = json.loads(row.evidence_json)
    assert isinstance(stored, list)
    assert len(stored) >= 1
    for citation in stored:
        assert set(citation) == {"quote", "section_id"}
    # The read shape joins the locator back on.
    record = runtime.service.history("art-policy")[0]
    assert record.evidence is not None
    for citation in record.evidence:
        assert citation.locator is not None
