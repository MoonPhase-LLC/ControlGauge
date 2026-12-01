"""S7-04: the classification pipeline service over a seeded database and a
fake `GenerationCapable` provider.

No children are ever spawned: the fake provider is attached to the real
`ModelRuntimeManager` (the S6-05 `attach` path), so the guards, retry
loop, wall cap, persistence transactions, and the §1.5 override rule run
exactly as they will in production. Deterministic validation itself is
`test_classification_rules.py`'s subject; here it is exercised as the
pipeline's retry trigger.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from controlgauge_service.classification import ClassificationService
from controlgauge_service.classification import service as service_module
from controlgauge_service.classification.errors import ClassificationGuardError
from controlgauge_service.classification.prompt import PROMPT_TEMPLATE_VERSION, SYSTEM_PROMPT
from controlgauge_service.classification.schema import CLASSIFICATION_JSON_SCHEMA
from controlgauge_service.classification.service import (
    CLASSIFICATION_CALL_TIMEOUT_S,
    ClassificationEvidence,
)
from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.models import (
    Artifact,
    ArtifactClassification,
    ArtifactSection,
    Assessment,
    Framework,
    ModelFile,
)
from controlgauge_service.model_runtime.errors import ModelRuntimeError
from controlgauge_service.model_runtime.manager import ModelRuntimeManager
from controlgauge_service.model_runtime.protocols import (
    HealthStatus,
    ModelDescriptor,
    StructuredGeneration,
)

_DOC_TEXT = (
    "This document establishes the access control policy for the organization. "
    "It also defines the review procedures that keep the policy current."
)
_DOC_FILENAME = "access-policy.txt"
_DOC_LOCATOR = "page 1"
_BARRIER_TIMEOUT_S = 10.0


class _FakeGenerationProvider:
    """Satisfies `ManagedProvider` + `GenerationCapable` structurally.

    `enqueue` loads a FIFO of `StructuredGeneration`s or exceptions; when
    the FIFO runs dry the fake raises (an unexpected extra `generate()`
    call is a pipeline bug and must fail the test, not improvise a
    response). Optional `sleep_s` and `barrier` let the wall-cap and
    concurrency tests shape the timing.
    """

    def __init__(
        self,
        *,
        model_id: str = "mf-generation",
        display_name: str = "Test 7B",
        context_tokens: int = 8192,
        runtime_version: str | None = "b12480",
    ) -> None:
        self.descriptor = ModelDescriptor(
            model_id=model_id,
            display_name=display_name,
            role="generation",
            context_tokens=context_tokens,
            runtime_version=runtime_version,
        )
        self.health = HealthStatus(state="ready")
        self.sleep_s = 0.0
        self.barrier: threading.Barrier | None = None
        self.calls: list[tuple[str, Mapping[str, Any], float, str | None]] = []
        self._responses: list[StructuredGeneration | Exception] = []
        self._lock = threading.Lock()

    @property
    def model_id(self) -> str:
        return self.descriptor.model_id

    def enqueue(self, *items: StructuredGeneration | Exception) -> None:
        with self._lock:
            self._responses.extend(items)

    def generate(
        self,
        prompt: str,
        schema: Mapping[str, Any],
        *,
        timeout_s: float,
        system_prompt: str | None = None,
    ) -> StructuredGeneration:
        if self.barrier is not None:
            self.barrier.wait(timeout=_BARRIER_TIMEOUT_S)
        with self._lock:
            self.calls.append((prompt, schema, timeout_s, system_prompt))
            item = self._responses.pop(0) if self._responses else None
        if item is None:
            raise AssertionError("the fake provider ran dry: an unexpected extra generate() call")
        if self.sleep_s:
            time.sleep(self.sleep_s)
        if isinstance(item, Exception):
            raise item
        return item

    def stop(self) -> None:
        return None

    def health_check(self) -> HealthStatus:
        return self.health

    def describe(self) -> ModelDescriptor:
        return self.descriptor


class _UnmappedRuntimeError(ModelRuntimeError):
    """A provider that violates its own contract with an off-taxonomy
    code. `ModelRuntimeError.__init__` refuses such codes, so the subclass
    bypasses it — the service must still fail closed to `server_error`."""

    def __init__(self) -> None:
        Exception.__init__(self, "unmapped")
        self.code = "definitely_not_a_documented_code"


def _good_output(
    *,
    label: str = "policy",
    quote: str = "access control policy",
    section_id: str = "sec-0",
    rationale: str = "The document states it establishes the access control policy.",
) -> StructuredGeneration:
    citations = [] if label == "unknown" else [{"quote": quote, "section_id": section_id}]
    return StructuredGeneration(
        data={"label": label, "rationale": rationale, "citations": citations},
        usage=None,
    )


# --- seeding (one write transaction per level: the flush-order rule) ---------


def _seed(database: Database, *rows: Any) -> None:
    with database.session(write=True) as session:
        for row in rows:
            session.add(row)


def _seed_framework(database: Database) -> None:
    _seed(database, Framework(id="fw-1", name="Test Framework", version="rev5"))


def _seed_assessment(database: Database) -> None:
    _seed(database, Assessment(id="as-1", framework_id="fw-1", name="Test Assessment"))


def _seed_artifact(
    database: Database,
    *,
    parse_status: str = "parsed",
    section_count: int = 1,
) -> None:
    _seed(
        database,
        Artifact(
            id="art-1",
            assessment_id="as-1",
            filename=_DOC_FILENAME,
            sha256_hash="a" * 64,
            size_bytes=1024,
            format="txt",
            mime_type="text/plain",
            parse_status=parse_status,
            section_count=section_count,
        ),
    )


def _seed_section(database: Database, *, content: str = _DOC_TEXT) -> None:
    _seed(
        database,
        ArtifactSection(
            id="sec-0",
            artifact_id="art-1",
            sequence_index=0,
            content=content,
            locator=_DOC_LOCATOR,
        ),
    )


def _seed_model_file(database: Database, *, model_id: str = "mf-generation") -> None:
    _seed(
        database,
        ModelFile(
            id=model_id,
            role="generation",
            display_name="Test 7B GGUF",
            path="/models/test-7b.gguf",
            sha256_hash="b" * 64,
            size_bytes=4096,
        ),
    )


def _seed_standard(database: Database, *, with_model_file: bool = True) -> None:
    """Framework → assessment → parsed artifact with one section (→ the
    model file row backing the default fake provider's id)."""
    _seed_framework(database)
    _seed_assessment(database)
    _seed_artifact(database)
    _seed_section(database)
    if with_model_file:
        _seed_model_file(database)


def _insert_raw_attempt(database: Database, attempt: int = 1, **overrides: Any) -> None:
    """A hand-built `artifact_classification` row for read-path tests."""
    fields: dict[str, Any] = {
        "id": f"ac-{attempt}",
        "artifact_id": "art-1",
        "source": "ai",
        "outcome": "succeeded",
        "label": "policy",
        "rationale": None,
        "evidence_json": None,
        "model_provider": "local_model",
        "model_id": "mf-generation",
        "model_display_name": "Test 7B",
        "model_version": None,
        "model_digest": None,
        "prompt_template_version": "1",
        "input_chars": 10,
        "validation_outcome": "passed",
        "failure_category": None,
        "attempt": attempt,
    }
    fields.update(overrides)
    _seed(database, ArtifactClassification(**fields))


# --- fixtures + read helpers ---------------------------------------------------


@pytest.fixture()
def env(tmp_path: Path) -> Iterator[SimpleNamespace]:
    """Database + manager + service. The generation role starts EMPTY so
    each test attaches exactly the provider it needs."""
    database = initialize_database(tmp_path)
    manager = ModelRuntimeManager(tmp_path / "llama-server")
    yield SimpleNamespace(
        database=database,
        manager=manager,
        service=ClassificationService(database, manager),
    )
    database.dispose()


def _attach(env: SimpleNamespace, provider: _FakeGenerationProvider) -> None:
    env.manager.attach("generation", provider, display_name=provider.descriptor.display_name)


def _rows(database: Database) -> list[Any]:
    """All attempt rows for `art-1`, oldest first, as persisted."""
    with database.session() as session:
        return list(
            session.scalars(
                select(ArtifactClassification)
                .where(ArtifactClassification.artifact_id == "art-1")
                .order_by(ArtifactClassification.attempt)
            ).all()
        )


def _artifact(database: Database) -> Artifact:
    with database.session() as session:
        artifact = session.get(Artifact, "art-1")
        assert artifact is not None
        return artifact


# --- the success path ------------------------------------------------------------


class TestSuccessPath:
    def test_success_persists_one_row_and_updates_the_artifact(self, env: SimpleNamespace) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        provider.enqueue(_good_output())

        record = env.service.classify_artifact("art-1")

        assert record.source == "ai"
        assert record.outcome == "succeeded"
        assert record.label == "policy"
        assert record.validation_outcome == "passed"
        assert record.failure_category is None
        assert record.attempt == 1
        assert record.input_chars == len(_DOC_TEXT)
        assert record.evidence == (
            ClassificationEvidence(
                quote="access control policy", section_id="sec-0", locator=_DOC_LOCATOR
            ),
        )
        assert len(_rows(env.database)) == 1
        artifact = _artifact(env.database)
        assert artifact.classification == "policy"
        assert artifact.classification_source == "ai"

    def test_success_carries_local_identity_digest_and_prompt_version(
        self, env: SimpleNamespace
    ) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        provider.enqueue(_good_output())

        record = env.service.classify_artifact("art-1")

        # The ModelFile row under the descriptor's id makes this a local
        # supervised model: its weights sha256 is the digest.
        assert record.model_provider == "local_model"
        assert record.model_id == "mf-generation"
        assert record.model_display_name == "Test 7B"
        assert record.model_version == "b12480"
        assert record.model_digest == "b" * 64
        assert record.prompt_template_version == PROMPT_TEMPLATE_VERSION

    def test_external_endpoint_identity_has_no_digest(self, env: SimpleNamespace) -> None:
        _seed_standard(env.database, with_model_file=False)
        provider = _FakeGenerationProvider(
            model_id="ext-model", display_name="External Endpoint", runtime_version="v2"
        )
        _attach(env, provider)
        provider.enqueue(_good_output())

        record = env.service.classify_artifact("art-1")

        # No model_file row under the descriptor's id ⇒ an attached
        # external endpoint: no weights on this machine, digest NULL.
        assert record.model_provider == "external_endpoint"
        assert record.model_id == "ext-model"
        assert record.model_display_name == "External Endpoint"
        assert record.model_digest is None

    def test_external_endpoint_with_unknown_context_still_classifies(
        self, env: SimpleNamespace
    ) -> None:
        """Fix-0 (coordinator adjudication 2026-11-30): endpoints report
        `context_tokens=0` = "unknown" (`ExternalEndpointProvider.describe`
        docstring). The pipeline must assume the conservative default
        budget and PROCEED (PD-028 #2) — never dead-end into a permanent
        `context_too_small` failed row."""
        _seed_standard(env.database, with_model_file=False)
        provider = _FakeGenerationProvider(model_id="ext-model", context_tokens=0)
        _attach(env, provider)
        provider.enqueue(_good_output())

        record = env.service.classify_artifact("art-1")

        assert record.outcome == "succeeded"
        assert record.label == "policy"
        assert record.failure_category is None
        assert record.input_chars == len(_DOC_TEXT)
        assert len(provider.calls) == 1

    def test_unknown_label_succeeds_with_empty_evidence(self, env: SimpleNamespace) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        provider.enqueue(_good_output(label="unknown"))

        record = env.service.classify_artifact("art-1")

        assert record.outcome == "succeeded"
        assert record.label == "unknown"
        # Unknown carries zero citations: stored `[]`, read back as an
        # empty tuple — succeeded, never a failure.
        assert record.evidence == ()
        assert _rows(env.database)[0].evidence_json == "[]"
        assert _artifact(env.database).classification == "unknown"

    def test_call_receives_fixed_schema_system_prompt_and_full_call_timeout(
        self, env: SimpleNamespace
    ) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        provider.enqueue(_good_output())

        env.service.classify_artifact("art-1")

        assert len(provider.calls) == 1
        prompt, schema, timeout_s, system_prompt = provider.calls[0]
        assert schema is CLASSIFICATION_JSON_SCHEMA
        assert system_prompt == SYSTEM_PROMPT
        assert timeout_s == CLASSIFICATION_CALL_TIMEOUT_S
        assert _DOC_TEXT in prompt
        assert _DOC_FILENAME in prompt

    def test_rationale_keeps_raw_within_bound_else_stores_the_strip(
        self, env: SimpleNamespace
    ) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        provider.enqueue(
            _good_output(rationale="y" * 500),
            _good_output(rationale="x" * 490 + " " * 15),
        )

        env.service.classify_artifact("art-1")
        env.service.classify_artifact("art-1")

        first, second = _rows(env.database)
        assert first.rationale == "y" * 500  # exactly at the bound: raw kept
        assert second.rationale == "x" * 490  # over the bound: the strip

    def test_partial_parse_status_with_sections_proceeds(self, env: SimpleNamespace) -> None:
        _seed_standard(env.database)
        with env.database.session(write=True) as session:
            artifact = session.get(Artifact, "art-1")
            assert artifact is not None
            artifact.parse_status = "partial"
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        provider.enqueue(_good_output())

        record = env.service.classify_artifact("art-1")

        assert record.outcome == "succeeded"


# --- the pre-call guards (§3.3): fixed code, no attempt row ----------------------


class TestGuards:
    @pytest.mark.parametrize(
        ("parse_status", "section_count"),
        [
            ("pending", 1),
            ("empty", 0),
            ("failed", 0),
            ("unsupported_format", 1),
            ("parsed", 0),
        ],
        ids=["pending", "empty", "failed", "unsupported-format", "parsed-no-sections"],
    )
    def test_no_extractable_text_guard(
        self, env: SimpleNamespace, parse_status: str, section_count: int
    ) -> None:
        _seed_standard(env.database)
        with env.database.session(write=True) as session:
            artifact = session.get(Artifact, "art-1")
            assert artifact is not None
            artifact.parse_status = parse_status
            artifact.section_count = section_count
        provider = _FakeGenerationProvider()
        _attach(env, provider)

        with pytest.raises(ClassificationGuardError) as excinfo:
            env.service.classify_artifact("art-1")

        assert excinfo.value.code == "classification_no_text"
        assert _rows(env.database) == []
        assert provider.calls == []

    def test_missing_artifact_guard(self, env: SimpleNamespace) -> None:
        provider = _FakeGenerationProvider()
        _attach(env, provider)

        with pytest.raises(ClassificationGuardError) as excinfo:
            env.service.classify_artifact("no-such-artifact")

        assert excinfo.value.code == "artifact_not_found"
        assert provider.calls == []

    def test_history_of_missing_artifact_guard(self, env: SimpleNamespace) -> None:
        with pytest.raises(ClassificationGuardError) as excinfo:
            env.service.history("no-such-artifact")
        assert excinfo.value.code == "artifact_not_found"

    def test_correction_of_missing_artifact_guard(self, env: SimpleNamespace) -> None:
        with pytest.raises(ClassificationGuardError) as excinfo:
            env.service.correct("no-such-artifact", label="policy", rationale=None)
        assert excinfo.value.code == "artifact_not_found"

    def test_model_not_ready_when_role_empty(self, env: SimpleNamespace) -> None:
        _seed_standard(env.database)

        with pytest.raises(ClassificationGuardError) as excinfo:
            env.service.classify_artifact("art-1")

        assert excinfo.value.code == "classification_model_not_ready"
        assert _rows(env.database) == []

    def test_unhealthy_provider_still_proceeds(self, env: SimpleNamespace) -> None:
        """§3.3: `unhealthy` is not the guard's call to make — the pipeline
        records an honest attempt if the child is truly gone."""
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        provider.health = HealthStatus(state="unhealthy")
        _attach(env, provider)
        env.manager.status("generation")  # records the unhealthy last-known status
        provider.enqueue(_good_output())

        record = env.service.classify_artifact("art-1")

        assert record.outcome == "succeeded"
        assert len(_rows(env.database)) == 1

    def test_provider_capture_race_persists_nothing(
        self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The role is emptied between the structural peek and the
        capture: the honest guard answer, and no row — no valid `ai` row
        exists without the model identity `acs_model_fields` requires."""
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        monkeypatch.setattr(env.manager, "get", lambda role: None)

        with pytest.raises(ClassificationGuardError) as excinfo:
            env.service.classify_artifact("art-1")

        assert excinfo.value.code == "classification_model_not_ready"
        assert _rows(env.database) == []
        assert provider.calls == []


# --- the retry matrix (§3.7) ------------------------------------------------------


class TestRetryMatrix:
    def test_validator_rejections_fail_after_exactly_two_rows(self, env: SimpleNamespace) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        provider.enqueue(
            _good_output(label="not-in-the-taxonomy"),
            _good_output(label="also-not-in-the-taxonomy"),
        )

        record = env.service.classify_artifact("art-1")

        first, second = _rows(env.database)
        assert (first.attempt, second.attempt) == (1, 2)
        for row in (first, second):
            assert row.outcome == "failed"
            assert row.failure_category == "invalid_output"
            assert row.validation_outcome == "rejected"
            assert row.label is None
        # The artifact's classification is untouched by failed attempts.
        assert _artifact(env.database).classification is None
        assert record.attempt == 2
        assert len(provider.calls) == 2

    def test_validator_rejection_then_success(self, env: SimpleNamespace) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        provider.enqueue(_good_output(label="not-in-the-taxonomy"), _good_output())

        record = env.service.classify_artifact("art-1")

        first, second = _rows(env.database)
        assert first.outcome == "failed"
        assert first.failure_category == "invalid_output"
        assert second.outcome == "succeeded"
        assert second.attempt == 2
        assert record.outcome == "succeeded"
        assert _artifact(env.database).classification == "policy"

    @pytest.mark.parametrize(
        ("code", "category"),
        [
            ("transport_error", "transport_error"),
            ("child_exited", "child_exited"),
            ("server_error", "server_error"),
            ("auth_rejected", "auth_rejected"),
            ("input_too_long", "input_too_long"),
            ("not_loaded", "model_not_ready"),
        ],
        ids=[
            "transport",
            "child-exited",
            "server-error",
            "auth-rejected",
            "input-too-long",
            "not-loaded-becomes-model-not-ready",
        ],
    )
    def test_runtime_code_maps_to_sanitized_category_and_never_retries(
        self, env: SimpleNamespace, code: str, category: str
    ) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        provider.enqueue(ModelRuntimeError(code))

        record = env.service.classify_artifact("art-1")

        rows = _rows(env.database)
        assert len(rows) == 1
        assert record.outcome == "failed"
        assert record.failure_category == category
        assert record.validation_outcome is None
        assert record.label is None
        assert record.evidence is None
        assert _artifact(env.database).classification is None

    @pytest.mark.parametrize("code", ["schema_validation_failed", "invalid_output"])
    def test_retryable_provider_code_gets_exactly_one_retry(
        self, env: SimpleNamespace, code: str
    ) -> None:
        """A provider-side schema rejection is §2.1's `rejected` — the
        same bucket as a deterministic rejection — and is retried once."""
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        provider.enqueue(ModelRuntimeError(code), _good_output())

        record = env.service.classify_artifact("art-1")

        first, second = _rows(env.database)
        assert first.outcome == "failed"
        assert first.failure_category == "invalid_output"
        assert first.validation_outcome == "rejected"
        assert second.outcome == "succeeded"
        assert record.attempt == 2
        assert len(provider.calls) == 2

    def test_request_timeout_is_never_retried(self, env: SimpleNamespace) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        provider.enqueue(ModelRuntimeError("request_timeout"))

        record = env.service.classify_artifact("art-1")

        assert len(_rows(env.database)) == 1
        assert record.failure_category == "request_timeout"
        assert len(provider.calls) == 1

    def test_unmapped_provider_code_fails_closed_to_server_error(
        self, env: SimpleNamespace
    ) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        provider.enqueue(_UnmappedRuntimeError())

        record = env.service.classify_artifact("art-1")

        assert record.failure_category == "server_error"
        assert len(_rows(env.database)) == 1

    def test_context_too_small_fails_without_calling_the_provider(
        self, env: SimpleNamespace
    ) -> None:
        """A context that cannot even carry the reserved instructions is
        the one assembly failure: one honest row, no generation call."""
        _seed_standard(env.database)
        provider = _FakeGenerationProvider(context_tokens=1023)  # < reserved tokens
        _attach(env, provider)

        record = env.service.classify_artifact("art-1")

        assert len(_rows(env.database)) == 1
        assert record.outcome == "failed"
        assert record.failure_category == "context_too_small"
        assert record.input_chars == 0
        assert record.validation_outcome is None
        assert provider.calls == []


# --- the wall cap (§3.7): a monotonic deadline set at pipeline start --------------


class TestWallCap:
    def test_spent_wall_cap_records_timeout_without_a_call(
        self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        monkeypatch.setattr(service_module, "CLASSIFICATION_SERVICE_WALL_CAP_S", 0.0)

        record = env.service.classify_artifact("art-1")

        assert len(_rows(env.database)) == 1
        assert record.outcome == "failed"
        assert record.failure_category == "request_timeout"
        assert record.input_chars == len(_DOC_TEXT)  # assembly still ran
        assert provider.calls == []

    def test_retry_that_cannot_start_records_a_timeout_row(
        self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A rejected first try inside the cap, then the wall expires
        before the retry can begin: the rejected row, then one honest
        `request_timeout` row — never a third call."""
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        provider.sleep_s = 0.1
        _attach(env, provider)
        provider.enqueue(_good_output(label="not-in-the-taxonomy"), _good_output())
        monkeypatch.setattr(service_module, "CLASSIFICATION_SERVICE_WALL_CAP_S", 0.05)

        record = env.service.classify_artifact("art-1")

        first, second = _rows(env.database)
        assert first.failure_category == "invalid_output"
        assert first.validation_outcome == "rejected"
        assert second.failure_category == "request_timeout"
        assert second.validation_outcome is None
        assert record.attempt == 2
        assert len(provider.calls) == 1

    def test_call_timeout_shrinks_to_the_remaining_wall(
        self, env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        provider.sleep_s = 0.1
        _attach(env, provider)
        provider.enqueue(_good_output(label="not-in-the-taxonomy"))
        monkeypatch.setattr(service_module, "CLASSIFICATION_SERVICE_WALL_CAP_S", 0.05)

        env.service.classify_artifact("art-1")

        (_call,) = provider.calls
        # Epsilon slack for the clock-doesn't-advance rounding case: when
        # `time.monotonic()` returns the identical value at both reads,
        # remaining == fl(t0 + cap) - t0, which float rounding can push
        # ~1e-14 ABOVE cap (windows-latest measured 0.05000000000001137
        # against a 0.05 cap — deterministic, not a flake). Tolerance, not
        # weakening: the deadline must still be positive and shrink below
        # the 120 s default.
        assert 0 < _call[2] <= 0.05 + 1e-9
        assert _call[2] < CLASSIFICATION_CALL_TIMEOUT_S


# --- the analyst correction (§1.5, §3.11) ------------------------------------------


class TestAnalystCorrection:
    def test_correction_persists_analyst_row_and_updates_the_artifact(
        self, env: SimpleNamespace
    ) -> None:
        _seed_standard(env.database)

        record = env.service.correct("art-1", label="procedure", rationale="The runbook says so")

        assert record.source == "analyst"
        assert record.outcome == "succeeded"
        assert record.label == "procedure"
        assert record.rationale == "The runbook says so"
        assert record.evidence is None
        assert record.model_provider is None
        assert record.model_id is None
        assert record.model_display_name is None
        assert record.model_version is None
        assert record.model_digest is None
        assert record.prompt_template_version is None
        assert record.input_chars == 0
        assert record.validation_outcome is None
        assert record.failure_category is None
        assert record.attempt == 1
        artifact = _artifact(env.database)
        assert artifact.classification == "procedure"
        assert artifact.classification_source == "analyst"

    def test_correction_allowed_without_parseable_text(self, env: SimpleNamespace) -> None:
        """Analyst authority is not constrained by pipeline state: the
        correction works even where classification itself is guarded."""
        _seed_standard(env.database)
        with env.database.session(write=True) as session:
            artifact = session.get(Artifact, "art-1")
            assert artifact is not None
            artifact.parse_status = "failed"
            artifact.section_count = 0

        record = env.service.correct("art-1", label="log", rationale=None)

        assert record.outcome == "succeeded"
        assert record.rationale is None
        assert _artifact(env.database).classification == "log"

    def test_ai_rerun_after_correction_never_overrides_it(self, env: SimpleNamespace) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        provider.enqueue(_good_output(label="policy"))

        env.service.correct("art-1", label="procedure", rationale="Analyst decision")
        record = env.service.classify_artifact("art-1")

        # The rerun still appends its attempt row — the audit never erases
        # the human decision — but the artifact keeps the analyst's value.
        assert record.source == "ai"
        assert record.outcome == "succeeded"
        assert record.label == "policy"
        first, second = _rows(env.database)
        assert (first.source, first.label) == ("analyst", "procedure")
        assert (second.source, second.label) == ("ai", "policy")
        artifact = _artifact(env.database)
        assert artifact.classification == "procedure"
        assert artifact.classification_source == "analyst"

    def test_correction_rejects_an_off_taxonomy_label(self, env: SimpleNamespace) -> None:
        _seed_standard(env.database)

        with pytest.raises(ValueError, match="taxonomy"):
            env.service.correct("art-1", label="not-a-label", rationale=None)

        assert _rows(env.database) == []
        assert _artifact(env.database).classification is None

    def test_correction_rejects_an_overbound_rationale(self, env: SimpleNamespace) -> None:
        _seed_standard(env.database)

        with pytest.raises(ValueError, match="500"):
            env.service.correct("art-1", label="policy", rationale="x" * 501)

        assert _rows(env.database) == []


# --- history + the evidence read path ---------------------------------------------


class TestHistoryAndEvidence:
    def test_history_is_newest_first_and_empty_for_a_clean_artifact(
        self, env: SimpleNamespace
    ) -> None:
        _seed_standard(env.database)
        assert env.service.history("art-1") == []
        env.service.correct("art-1", label="procedure", rationale=None)
        env.service.correct("art-1", label="policy", rationale=None)

        records = env.service.history("art-1")

        assert [record.attempt for record in records] == [2, 1]
        assert records[0].label == "policy"

    def test_locator_is_resolved_on_read_and_never_stored(self, env: SimpleNamespace) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        provider.enqueue(_good_output())

        env.service.classify_artifact("art-1")

        (raw_row,) = _rows(env.database)
        assert raw_row.evidence_json is not None
        assert "locator" not in raw_row.evidence_json
        assert _DOC_LOCATOR not in raw_row.evidence_json
        stored = json.loads(raw_row.evidence_json)
        assert stored == [{"quote": "access control policy", "section_id": "sec-0"}]

    def test_malformed_evidence_json_fails_closed_to_none(self, env: SimpleNamespace) -> None:
        """The stored value is app-written and always valid; a malformed
        value on the read path degrades to "no evidence", never raises."""
        _seed_standard(env.database)
        _insert_raw_attempt(env.database, attempt=1, evidence_json="{not json at all")
        _insert_raw_attempt(
            env.database, attempt=2, evidence_json=json.dumps([{"quote": "missing section"}])
        )
        _insert_raw_attempt(
            env.database,
            attempt=3,
            evidence_json=json.dumps([{"quote": "access control policy", "section_id": "sec-0"}]),
        )

        records = env.service.history("art-1")

        # Newest first: attempt 3 (valid), then 2, then 1.
        assert records[0].evidence == (
            ClassificationEvidence(
                quote="access control policy", section_id="sec-0", locator=_DOC_LOCATOR
            ),
        )
        assert records[1].evidence is None  # a citation without a section_id
        assert records[2].evidence is None  # not JSON at all


# --- concurrent classification: monotonic numbering under contention ---------------


class TestConcurrency:
    def test_concurrent_classifications_get_monotonic_attempts(self, env: SimpleNamespace) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        provider.barrier = threading.Barrier(2)
        _attach(env, provider)
        provider.enqueue(_good_output(), _good_output())
        errors: list[Exception] = []

        def run() -> None:
            try:
                env.service.classify_artifact("art-1")
            except Exception as exc:  # noqa: BLE001 - collected and asserted below
                errors.append(exc)

        threads = [threading.Thread(target=run, name=f"classifier-{i}") for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30.0)
        assert errors == []

        records = env.service.history("art-1")
        assert [record.attempt for record in records] == [2, 1]
        assert all(record.outcome == "succeeded" for record in records)
        assert len(provider.calls) == 2


# --- T-10: failures are sanitized categories, never content ------------------------


class TestSanitization:
    def test_failure_rows_and_logs_carry_no_content(
        self, env: SimpleNamespace, caplog: pytest.LogCaptureFixture
    ) -> None:
        _seed_standard(env.database)
        provider = _FakeGenerationProvider()
        _attach(env, provider)
        provider.enqueue(ModelRuntimeError("transport_error"))

        with caplog.at_level(logging.DEBUG):
            record = env.service.classify_artifact("art-1")

        assert record.failure_category == "transport_error"
        assert record.rationale is None
        assert record.evidence is None
        (row,) = _rows(env.database)
        persisted = " | ".join(
            str(getattr(row, column.name)) for column in ArtifactClassification.__table__.columns
        )
        # Neither the document text, nor the filename, nor any prompt
        # content may ride in a failure row — only the fixed category.
        assert _DOC_TEXT not in persisted
        assert _DOC_FILENAME not in persisted
        assert not any(_DOC_TEXT in entry.getMessage() for entry in caplog.records)
