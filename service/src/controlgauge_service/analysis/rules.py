"""Deterministic validation of the mapping-evaluation output (S8_SPEC §6).

The §8 checklist as ordered rules V1–V8, applied AFTER the provider's own
schema-shape check (and never trusting it — the rules re-check
independently, fail-closed). Any violation raises `MappingValidationError`
→ the §6 retry matrix: retry ONCE with the same input, then the section
fails `invalid_output`. No rule may be satisfied by anything other than
the supplied call data, and no rule consults evidence content in error
messages (T-10) — the exception carries only the rule name.

The confidence tension is owned here (§5.4): rule V6 is the EXACT check
`isinstance(v, (int, float)) and not isinstance(v, bool) and
math.isfinite(v) and 0.0 <= v <= 1.0` — `json.loads` parses `1e999` to
`inf` without error and even accepts bare `NaN`/`Infinity` tokens, so
`isfinite` is the gate; `bool` is excluded because
`isinstance(True, int)` is true in Python. An out-of-range confidence is
a validation FAILURE: reject → retry-once → section `failed,
invalid_output`. No clamping, no rounding, no silent acceptance.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from controlgauge_service.db.models import REASONING_SUMMARY_MAX, RELATIONSHIP_TYPES

__all__ = ["MAPPING_VALIDATION_RULES", "MappingValidationError", "validate_mapping_output"]

#: The ordered rule names (fixed, test-pinned). The exception carries one
#: of these — never output content (T-10).
MAPPING_VALIDATION_RULES = ("V1", "V2", "V3", "V4", "V5", "V6", "V7", "V8")

#: The 7 required item keys, exactly (no extra keys — §6 V2).
_REQUIRED_ITEM_KEYS = frozenset(
    {
        "control_id",
        "enhancement_id",
        "relationship_type",
        "confidence",
        "artifact_section_ids",
        "reasoning_summary",
        "requires_review",
    }
)

#: The schema's hard output bound (§5.3); V1 also caps at the supplied
#: count, whichever is smaller.
_MAX_RELATIONSHIPS = 16


class MappingValidationError(Exception):
    """A deterministic-validation rejection with the violated rule's
    name. The message is the rule name alone — never model output or
    evidence content (T-10)."""

    def __init__(self, rule: str) -> None:
        if rule not in MAPPING_VALIDATION_RULES:
            raise ValueError(f"unknown mapping validation rule: {rule!r}")
        self.rule = rule
        super().__init__(rule)


def validate_mapping_output(
    data: Any,
    *,
    supplied: Sequence[tuple[str, str | None]],
    section_id: str,
    enhancement_parents: Mapping[str, str],
) -> list[dict[str, Any]]:
    """Validate one model output against the ordered V1–V8 rules.

    `supplied` is THIS call's supplied target set in IDENTIFIER space —
    the `(control_identifier, enhancement_identifier | None)` pairs (the
    persisted `analysis_run_section_target` rows are the auditable ground
    truth, A3). `enhancement_parents` maps enhancement identifier → its
    parent control's identifier from the run's snapshot (V4).

    Returns the validated relationship item dicts (the caller persists
    one `mapping_candidate` per item). Rules apply per item in V2→V8
    order; the first violation names its rule.
    """
    # --- V1 top-level shape --------------------------------------------------
    if not isinstance(data, dict):
        raise MappingValidationError("V1")
    relationships = data.get("relationships")
    if not isinstance(relationships, list):
        raise MappingValidationError("V1")
    if len(relationships) > _MAX_RELATIONSHIPS or len(relationships) > len(supplied):
        raise MappingValidationError("V1")

    supplied_pairs = {(control, enhancement) for control, enhancement in supplied}
    seen_pairs: set[tuple[str, str | None]] = set()
    validated: list[dict[str, Any]] = []

    for item in relationships:
        # --- V2 item shape ---------------------------------------------------
        if not isinstance(item, dict) or set(item.keys()) != _REQUIRED_ITEM_KEYS:
            raise MappingValidationError("V2")
        control_id = item["control_id"]
        enhancement_id = item["enhancement_id"]
        relationship_type = item["relationship_type"]
        confidence = item["confidence"]
        section_ids = item["artifact_section_ids"]
        reasoning_summary = item["reasoning_summary"]
        requires_review = item["requires_review"]
        if not isinstance(control_id, str) or not control_id:
            raise MappingValidationError("V2")
        if enhancement_id is not None and (
            not isinstance(enhancement_id, str) or not enhancement_id
        ):
            raise MappingValidationError("V2")
        if not isinstance(relationship_type, str):
            raise MappingValidationError("V2")
        if not isinstance(section_ids, list):
            raise MappingValidationError("V2")
        if not isinstance(reasoning_summary, str):
            raise MappingValidationError("V2")
        if not isinstance(requires_review, bool):
            raise MappingValidationError("V2")

        # --- V3 supplied-pair membership (A3) --------------------------------
        pair = (control_id, enhancement_id)
        if pair not in supplied_pairs:
            raise MappingValidationError("V3")

        # --- V4 enhancement ownership (A4) ------------------------------------
        if enhancement_id is not None and enhancement_parents.get(enhancement_id) != control_id:
            raise MappingValidationError("V4")

        # --- V5 relationship enum ---------------------------------------------
        if relationship_type not in RELATIONSHIP_TYPES:
            raise MappingValidationError("V5")

        # --- V6 confidence range (§5.4) ----------------------------------------
        if not (
            isinstance(confidence, int | float)
            and not isinstance(confidence, bool)
            and math.isfinite(confidence)
            and 0.0 <= confidence <= 1.0
        ):
            raise MappingValidationError("V6")

        # --- V7 section citation ------------------------------------------------
        if section_ids != [section_id]:
            raise MappingValidationError("V7")

        # --- V8 summary bound + duplicate targets -------------------------------
        if len(reasoning_summary.strip()) > REASONING_SUMMARY_MAX:
            raise MappingValidationError("V8")
        if pair in seen_pairs:
            raise MappingValidationError("V8")
        seen_pairs.add(pair)

        validated.append(item)
    return validated
