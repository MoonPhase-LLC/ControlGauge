"""Deterministic output validation (S7_SPEC §3.6, rules V1–V5).

Applied after the provider's own `validate_structured_output` shape check,
in spec order; any violation raises `ClassificationValidationError` with a
fixed sanitized code (T-10: content is never echoed). The closed label
vocabulary is owned HERE (V1 re-checks it even though the grammar carries
the enum) — never by the sampler.
"""

from __future__ import annotations

from collections.abc import Mapping

from controlgauge_service.db.models import ARTIFACT_TAXONOMY

__all__ = [
    "CLASSIFICATION_CITATIONS_MAX",
    "CLASSIFICATION_QUOTE_MAX",
    "ClassificationValidationError",
    "validate_classification_output",
]

CLASSIFICATION_CITATIONS_MAX = 8
CLASSIFICATION_QUOTE_MAX = 600
#: Rationale bound (V2) — mirrors the schema's `maxLength` and the DB
#: column (`artifact_classification.rationale`).
CLASSIFICATION_RATIONALE_MAX = 500

_TOP_LEVEL_KEYS = {"label", "rationale", "citations"}
_CITATION_KEYS = {"quote", "section_id"}


class ClassificationValidationError(Exception):
    """The model's output violated a deterministic rule. The message is a
    fixed sanitized code, never output content (T-10)."""


def _normalize(text_value: str) -> str:
    """Casefold + collapse every whitespace run to one space (V4)."""
    return " ".join(text_value.casefold().split())


def validate_classification_output(
    data: object,
    *,
    supplied: Mapping[str, str],  # section_id -> included text (from ClassificationInput)
) -> str:
    """Validate one model output against V1–V5 and return the label.

    `supplied` is the chunk mapping from `assemble_classification_input` —
    the only text a citation can be grounded in. Raises
    `ClassificationValidationError` on any violation.
    """
    # Shape (defense in depth — the provider's json_schema check ran first;
    # anything that slipped past it is malformed here).
    if not isinstance(data, dict) or set(data) != _TOP_LEVEL_KEYS:
        raise ClassificationValidationError("malformed_output")
    label = data["label"]
    rationale = data["rationale"]
    citations = data["citations"]
    if (
        not isinstance(label, str)
        or not isinstance(rationale, str)
        or not isinstance(citations, list)
    ):
        raise ClassificationValidationError("malformed_output")

    # V1 vocabulary (PD-028 #6).
    if label not in ARTIFACT_TAXONOMY:
        raise ClassificationValidationError("label_not_in_taxonomy")

    # V2 rationale bound.
    if len(rationale.strip()) > CLASSIFICATION_RATIONALE_MAX:
        raise ClassificationValidationError("rationale_too_long")

    # V3 citation targets and bounds.
    if len(citations) > CLASSIFICATION_CITATIONS_MAX:
        raise ClassificationValidationError("too_many_citations")
    for citation in citations:
        if not isinstance(citation, dict) or set(citation) != _CITATION_KEYS:
            raise ClassificationValidationError("malformed_output")
        quote = citation["quote"]
        section_id = citation["section_id"]
        if not isinstance(quote, str) or not isinstance(section_id, str):
            raise ClassificationValidationError("malformed_output")
        if section_id not in supplied:
            raise ClassificationValidationError("citation_target_unknown")
        if not 1 <= len(quote) <= CLASSIFICATION_QUOTE_MAX:
            raise ClassificationValidationError("quote_length_out_of_range")

        # V4 quote grounding (PD-028 #3, the anti-hallucination gate): the
        # normalized quote must exist in the normalized included text of its
        # cited section. A whitespace-only quote grounds nothing.
        if not _normalize(quote) or _normalize(quote) not in _normalize(supplied[section_id]):
            raise ClassificationValidationError("citation_not_grounded")

    # V5 unknown rule (PD-028 #4): unknown may carry zero citations; every
    # other label needs at least one (each already V3/V4-checked above).
    if label != "unknown" and not citations:
        raise ClassificationValidationError("citation_required")

    return label
