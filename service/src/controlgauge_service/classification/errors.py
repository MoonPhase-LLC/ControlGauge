"""Fixed error types for the classification pipeline (S7_SPEC §3.8).

Every failure carries a fixed, sanitized category from the closed
`CLASSIFICATION_FAILURE_CATEGORIES` vocabulary (PD-028, T-10: never
document content, never a raw provider message).
"""

from __future__ import annotations

from controlgauge_service.db.models import CLASSIFICATION_FAILURE_CATEGORIES

__all__ = ["CLASSIFICATION_FAILURE_CATEGORIES", "ClassificationError"]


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
