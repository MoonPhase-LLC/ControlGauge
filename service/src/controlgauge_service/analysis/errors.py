"""Fixed error types for the Sprint 8 analysis pipeline (S8_SPEC §5–§8).

Every pipeline failure carries a fixed, sanitized category from the closed
`ANALYSIS_FAILURE_CATEGORIES` vocabulary (T-10: never evidence content,
never prompt content, never model-output content, never a raw provider
message). Every guard refusal carries a fixed code the route layer (S8-06)
maps to its HTTP status + fixed message — the service raises the code
only.
"""

from __future__ import annotations

from controlgauge_service.db.models import ANALYSIS_FAILURE_CATEGORIES, ANALYSIS_STOP_REASONS

__all__ = [
    "ANALYSIS_GUARD_CODES",
    "AnalysisError",
    "AnalysisGuardError",
    "RunStartupError",
]


class AnalysisError(Exception):
    """An analysis pipeline failure with a fixed sanitized category.

    The category is validated against the closed
    `ANALYSIS_FAILURE_CATEGORIES` vocabulary at construction, so an
    unmapped failure cannot reach a persistence or route layer under a
    made-up name. The message is the category alone.
    """

    def __init__(self, category: str) -> None:
        if category not in ANALYSIS_FAILURE_CATEGORIES:
            raise ValueError(f"unknown analysis failure category: {category!r}")
        self.category = category
        super().__init__(category)


class RunStartupError(Exception):
    """A run-level startup failure (§2.3): the run fails before any
    section executes, and the value is the run's `stop_reason`.

    The spec keeps two closed vocabularies apart: a section's
    `failure_category` validates against `ANALYSIS_FAILURE_CATEGORIES`,
    while a startup failure's value is a run `stop_reason` — and
    `embedding_model_not_ready` exists ONLY in `ANALYSIS_STOP_REASONS`
    (a section can never carry it: the model is claimed before the
    first section runs). Validating against the stop-reason vocabulary
    at construction keeps an off-vocabulary value from reaching
    `_fail_run`'s fail-closed rewrite. The message is the stop reason
    alone.
    """

    def __init__(self, stop_reason: str) -> None:
        if stop_reason not in ANALYSIS_STOP_REASONS:
            raise ValueError(f"unknown analysis run stop reason: {stop_reason!r}")
        self.stop_reason = stop_reason
        super().__init__(stop_reason)


#: The pre-call guard refusals (spec §4.5/§7.2/§7.3/§7.4/§7.5). A guard
#: fires BEFORE the action it gates; the route layer maps each code to its
#: fixed HTTP status + message. Never a pipeline failure category.
ANALYSIS_GUARD_CODES = (
    "artifact_not_found",
    "run_not_found",
    "candidate_not_found",
    "analysis_no_text",
    "analysis_framework_data_missing",
    "analysis_model_not_ready",
    "analysis_embedding_model_not_ready",
    "analysis_run_not_cancellable",
    "analysis_run_not_supersededable",
    "analysis_run_supersession_invalid",
    "decision_revision_conflict",
)


class AnalysisGuardError(Exception):
    """A pre-action guard refusal: fixed code, nothing persisted. The
    message is the route layer's concern (the §8 fixed texts) — the
    service raises the code only."""

    def __init__(self, code: str) -> None:
        if code not in ANALYSIS_GUARD_CODES:
            raise ValueError(f"unknown analysis guard code: {code!r}")
        self.code = code
        super().__init__(code)
