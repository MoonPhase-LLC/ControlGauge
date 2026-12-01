"""S7-05: the classification routes over TestClient + seeded DB + a fake
provider attached to the real manager.

Covers the §3.8 fixed contract end to end: a completed attempt (succeeded
or failed) answers 200 with the §3.10 exact keys; only the pre-call guards
are HTTP errors, each with its fixed status and message. The Rust/TS
mirrors are compile-time-checked against these same keys by the closed
schema tests in `service_api.rs` and `types.ts`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from controlgauge_service.app import create_app
from controlgauge_service.config import Settings
from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.models import (
    Artifact,
    ArtifactSection,
    Assessment,
    Framework,
    ModelFile,
)
from controlgauge_service.model_runtime.errors import ModelRuntimeError
from controlgauge_service.model_runtime.manager import ModelRuntimeManager

from .conftest import VALID_TOKEN
from .test_classification_service import _FakeGenerationProvider, _good_output

AUTH = {"Authorization": f"Bearer {VALID_TOKEN}"}

ASSESSMENT_ID = str(uuid.uuid4())
ARTIFACT_ID = str(uuid.uuid4())
SECTION_ID = "sec-0"
_DOC_TEXT = "This document establishes the access control policy for the organization."

_ATTEMPT_KEYS = {
    "id",
    "artifact_id",
    "source",
    "outcome",
    "label",
    "rationale",
    "evidence",
    "model_provider",
    "model_id",
    "model_display_name",
    "model_version",
    "model_digest",
    "prompt_template_version",
    "input_chars",
    "validation_outcome",
    "failure_category",
    "attempt",
    "created_at",
}


def _seed(
    database: Database,
    *,
    parse_status: str = "parsed",
    section_count: int = 1,
) -> None:
    """One write transaction per level (the flush-order rule)."""
    with database.session(write=True) as session:
        session.add(Framework(id="fw-1", name="Test Framework", version="rev5"))
    with database.session(write=True) as session:
        session.add(Assessment(id=ASSESSMENT_ID, framework_id="fw-1", name="Test Assessment"))
    with database.session(write=True) as session:
        session.add(
            Artifact(
                id=ARTIFACT_ID,
                assessment_id=ASSESSMENT_ID,
                filename="access-policy.txt",
                sha256_hash="a" * 64,
                size_bytes=1024,
                format="txt",
                mime_type="text/plain",
                parse_status=parse_status,
                section_count=section_count,
            )
        )
    with database.session(write=True) as session:
        session.add(
            ArtifactSection(
                id=SECTION_ID,
                artifact_id=ARTIFACT_ID,
                sequence_index=0,
                content=_DOC_TEXT,
                locator="page 1",
            )
        )
    with database.session(write=True) as session:
        session.add(
            ModelFile(
                id="mf-generation",
                role="generation",
                display_name="Test 7B GGUF",
                path="/models/test-7b.gguf",
                sha256_hash="b" * 64,
                size_bytes=4096,
            )
        )


@pytest.fixture()
def env(tmp_path: Path) -> Iterator[SimpleNamespace]:
    database = initialize_database(tmp_path)
    manager = ModelRuntimeManager(tmp_path / "llama-server")
    app = create_app(Settings(session_token=VALID_TOKEN), database=database, model_runtime=manager)
    client = TestClient(app)
    yield SimpleNamespace(client=client, database=database, manager=manager)
    client.close()
    database.dispose()


def _attach(env: SimpleNamespace) -> _FakeGenerationProvider:
    provider = _FakeGenerationProvider()
    env.manager.attach("generation", provider, display_name="Test 7B")
    return provider


def _classify(env: SimpleNamespace, artifact_id: str = ARTIFACT_ID) -> Any:
    return env.client.post(f"/artifacts/{artifact_id}/classification", headers=AUTH)


# --- POST: the pipeline behind HTTP -------------------------------------------------


class TestClassifyRoute:
    def test_completed_attempt_answers_200_with_exact_keys(self, env: SimpleNamespace) -> None:
        _seed(env.database)
        provider = _attach(env)
        provider.enqueue(_good_output())

        response = _classify(env)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == _ATTEMPT_KEYS  # §3.10, exactly
        assert body["source"] == "ai"
        assert body["outcome"] == "succeeded"
        assert body["label"] == "policy"
        assert body["evidence"] == [
            {
                "quote": "access control policy",
                "section_id": SECTION_ID,
                "locator": "page 1",  # resolved at read time
            }
        ]
        assert body["model_provider"] == "local_model"
        assert body["model_digest"] == "b" * 64
        assert body["attempt"] == 1

        # The surfaced Sprint 4 columns ride the artifact routes too.
        detail = env.client.get(f"/artifacts/{ARTIFACT_ID}", headers=AUTH)
        assert detail.status_code == 200
        assert detail.json()["classification"] == "policy"
        assert detail.json()["classification_source"] == "ai"

    def test_a_failed_attempt_answers_200_with_no_content(self, env: SimpleNamespace) -> None:
        _seed(env.database)
        provider = _attach(env)
        provider.enqueue(ModelRuntimeError("transport_error"))

        response = _classify(env)

        assert response.status_code == 200
        body = response.json()
        assert body["outcome"] == "failed"
        assert body["failure_category"] == "transport_error"
        assert body["label"] is None
        assert body["evidence"] is None
        assert body["validation_outcome"] is None
        # T-10: no document text anywhere in the response.
        assert _DOC_TEXT not in response.text

    def test_guards_map_to_the_fixed_http_errors(self, env: SimpleNamespace) -> None:
        _seed(env.database)

        # No model attached: the model-ready guard, not a crash.
        response = _classify(env)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "classification_model_not_ready"
        assert response.json()["error"]["message"] == "Start a generation model, then classify."

        # With a model but no extractable text: the text guard.
        _attach(env)
        with env.database.session(write=True) as session:
            artifact = session.get(Artifact, ARTIFACT_ID)
            assert artifact is not None
            artifact.parse_status = "empty"
            artifact.section_count = 0
        response = _classify(env)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "classification_no_text"
        assert (
            response.json()["error"]["message"]
            == "This artifact has no extracted text to classify."
        )

        # An unknown artifact: the 404 guard.
        response = _classify(env, str(uuid.uuid4()))
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "artifact_not_found"
        assert response.json()["error"]["message"] == "The artifact was not found."

    def test_a_non_canonical_id_is_an_unknown_artifact(self, env: SimpleNamespace) -> None:
        for artifact_id in ["not-a-uuid", str(uuid.uuid4()).upper()]:
            response = _classify(env, artifact_id)
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "artifact_not_found"

    def test_classification_requires_authentication(self, env: SimpleNamespace) -> None:
        response = env.client.post(f"/artifacts/{ARTIFACT_ID}/classification")
        assert response.status_code == 401


# --- PATCH: the analyst correction ---------------------------------------------------


class TestCorrectionRoute:
    def test_correction_round_trip(self, env: SimpleNamespace) -> None:
        _seed(env.database)

        response = env.client.patch(
            f"/artifacts/{ARTIFACT_ID}/classification",
            json={"label": "procedure", "rationale": "The runbook says so"},
            headers=AUTH,
        )

        assert response.status_code == 200
        body = response.json()
        assert set(body) == _ATTEMPT_KEYS
        assert body["source"] == "analyst"
        assert body["outcome"] == "succeeded"
        assert body["label"] == "procedure"
        assert body["rationale"] == "The runbook says so"
        assert body["evidence"] is None
        assert body["model_provider"] is None
        assert body["attempt"] == 1
        detail = env.client.get(f"/artifacts/{ARTIFACT_ID}", headers=AUTH)
        assert detail.json()["classification"] == "procedure"
        assert detail.json()["classification_source"] == "analyst"

    def test_correction_works_without_parseable_text(self, env: SimpleNamespace) -> None:
        _seed(env.database, parse_status="failed", section_count=0)

        response = env.client.patch(
            f"/artifacts/{ARTIFACT_ID}/classification",
            json={"label": "log", "rationale": None},
            headers=AUTH,
        )

        assert response.status_code == 200
        assert response.json()["label"] == "log"

    def test_correction_label_validation(self, env: SimpleNamespace) -> None:
        _seed(env.database)

        response = env.client.patch(
            f"/artifacts/{ARTIFACT_ID}/classification",
            json={"label": "not-a-label"},
            headers=AUTH,
        )

        assert response.status_code == 422
        error = response.json()["error"]
        assert error["code"] == "classification_label_invalid"
        assert error["message"] == "The classification label is not one of the allowed values."
        assert error["fields"] == [{"field": "label", "code": "invalid"}]

    def test_correction_rationale_bound(self, env: SimpleNamespace) -> None:
        _seed(env.database)

        response = env.client.patch(
            f"/artifacts/{ARTIFACT_ID}/classification",
            json={"label": "policy", "rationale": "x" * 501},
            headers=AUTH,
        )

        assert response.status_code == 422
        error = response.json()["error"]
        assert error["code"] == "rationale_too_long"
        assert error["message"] == "The rationale is longer than 500 characters."
        assert "fields" not in error

    def test_correction_body_shape_uses_the_generic_contract(self, env: SimpleNamespace) -> None:
        _seed(env.database)
        # An unrecognized field and a missing label are body-shape errors:
        # the generic sanitized contract, not the §3.8 semantic codes.
        for body in [{"label": "policy", "extra": 1}, {"rationale": "no label"}]:
            response = env.client.patch(
                f"/artifacts/{ARTIFACT_ID}/classification", json=body, headers=AUTH
            )
            assert response.status_code == 422
            assert response.json()["error"]["code"] == "validation_failed"

    def test_correction_of_an_unknown_artifact_is_a_404(self, env: SimpleNamespace) -> None:
        response = env.client.patch(
            f"/artifacts/{str(uuid.uuid4())}/classification",
            json={"label": "policy"},
            headers=AUTH,
        )
        assert response.status_code == 404

    def test_correction_semantics_never_precede_the_404(self, env: SimpleNamespace) -> None:
        # Existence (and the canonical-UUID check) precede the §3.8
        # semantic 422s — POST's guard order: an off-vocabulary label on
        # a missing artifact answers 404 artifact_not_found, whether the
        # id is canonical-but-unknown or not a UUID at all.
        for artifact_id in [str(uuid.uuid4()), "not-a-uuid"]:
            response = env.client.patch(
                f"/artifacts/{artifact_id}/classification",
                json={"label": "not-a-label"},
                headers=AUTH,
            )
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "artifact_not_found"


# --- GET: the append-only history -----------------------------------------------------


class TestHistoryRoute:
    def test_history_is_newest_first_with_exact_keys(self, env: SimpleNamespace) -> None:
        _seed(env.database)
        provider = _attach(env)
        provider.enqueue(_good_output())
        assert _classify(env).status_code == 200
        correction = env.client.patch(
            f"/artifacts/{ARTIFACT_ID}/classification",
            json={"label": "procedure", "rationale": None},
            headers=AUTH,
        )
        assert correction.status_code == 200

        response = env.client.get(f"/artifacts/{ARTIFACT_ID}/classification", headers=AUTH)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"artifact_id", "attempts"}
        assert body["artifact_id"] == ARTIFACT_ID
        assert [attempt["attempt"] for attempt in body["attempts"]] == [2, 1]
        assert body["attempts"][0]["source"] == "analyst"
        assert body["attempts"][0]["label"] == "procedure"
        assert body["attempts"][1]["source"] == "ai"
        assert all(set(attempt) == _ATTEMPT_KEYS for attempt in body["attempts"])

    def test_history_of_an_unclassified_artifact_is_empty(self, env: SimpleNamespace) -> None:
        _seed(env.database)

        response = env.client.get(f"/artifacts/{ARTIFACT_ID}/classification", headers=AUTH)

        assert response.status_code == 200
        assert response.json() == {"artifact_id": ARTIFACT_ID, "attempts": []}

    def test_history_of_an_unknown_artifact_is_a_404(self, env: SimpleNamespace) -> None:
        response = env.client.get(f"/artifacts/{str(uuid.uuid4())}/classification", headers=AUTH)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "artifact_not_found"
