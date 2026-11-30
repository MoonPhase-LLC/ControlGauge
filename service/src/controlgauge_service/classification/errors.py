"""Fixed error types for the classification pipeline (S7_SPEC §3.8).

Every failure carries a fixed, sanitized category from the closed
`CLASSIFICATION_FAILURE_CATEGORIES` vocabulary (PD-028, T-10: never
document content, never a raw provider message).
"""

from __future__ import annotations

from controlgauge_service.db.models import CLASSIFICATION_FAILURE_CATEGORIES

__all__ = [
    "CLASSIFICATION_FAILURE_CATEGORIES",
    "CLASSIFICATION_GUARD_CODES",
    "ClassificationError",
    "ClassificationGuardError",
]


class ClassificationError(Exception):
    """A classification pipeline failure with a fixed sanitized category.

    The category is validated against the closed vocabulary at
    construction, so an unmapped failure cannot reach a persistence or
    route layer under a made-up name.
    """

    def __init__(self, category: str) -> None:
        if category not in CLASSIFICATION_FAILURE_CATEGORIES:
            raise ValueError(f"unknown classification failure category: {category!r}")
        self.category = category
        super().__init__(category)


#: The pre-call guard refusals (S7_SPEC §3.3/§3.8). A guard fires BEFORE
#: any attempt row exists; the route layer maps each code to its fixed
#: HTTP status + message. Never a pipeline failure category.
CLASSIFICATION_GUARD_CODES = (
    "artifact_not_found",
    "classification_no_text",
    "classification_model_not_ready",
)


class ClassificationGuardError(Exception):
    """A pre-call guard refusal (§3.3): fixed code, no attempt row. The
    message is the route layer's concern (§3.8's fixed texts) — the
    service raises the code only."""

    def __init__(self, code: str) -> None:
        if code not in CLASSIFICATION_GUARD_CODES:
            raise ValueError(f"unknown classification guard code: {code!r}")
        self.code = code
        super().__init__(code)
