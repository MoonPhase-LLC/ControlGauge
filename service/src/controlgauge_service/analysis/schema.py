"""The mapping-evaluation JSON schema, version 1 (S8_SPEC §5.3).

Verbatim from the spec. The `confidence` `minimum`/`maximum` are
DOCUMENTATION to the b12480 sampler, not enforcement (the grammar enforces
shape, never numeric ranges — DEV_MODELS §5.1): the deterministic
validator (`rules.py` rule V6) owns the range check post-parse, fail-closed
(§5.4). `enhancement_id` is a nullable-union string; if a live grammar
refuses that shape at request time, the §5.4 contingency (schema version 2
with an `enhancement_present` boolean) is decided in S8-10 — not built
unless the union proves incompatible.
"""

from __future__ import annotations

from typing import Any

__all__ = ["MAPPING_JSON_SCHEMA", "MAPPING_SCHEMA_VERSION"]

#: Bumped on any change to the schema (D-013 discipline).
MAPPING_SCHEMA_VERSION = "1"

MAPPING_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["relationships"],
    "properties": {
        "relationships": {
            "type": "array",
            # Hard output bound; the deterministic validator further caps
            # at len(supplied targets) (rule V1).
            "maxItems": 16,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "control_id",
                    "enhancement_id",
                    "relationship_type",
                    "confidence",
                    "artifact_section_ids",
                    "reasoning_summary",
                    "requires_review",
                ],
                "properties": {
                    "control_id": {"type": "string", "minLength": 1},
                    "enhancement_id": {"type": ["string", "null"], "minLength": 1},
                    "relationship_type": {
                        "type": "string",
                        "enum": [
                            "SUPPORTS",
                            "PARTIALLY_SUPPORTS",
                            "REFERENCES",
                            "CONFLICTS_WITH",
                        ],
                    },
                    # Documentation to the sampler, NOT enforcement (§5.4);
                    # rule V6 owns the range check.
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    "artifact_section_ids": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 1,
                        "items": {"type": "string", "minLength": 1},
                    },
                    "reasoning_summary": {"type": "string", "minLength": 0, "maxLength": 2000},
                    "requires_review": {"type": "boolean"},
                },
            },
        },
    },
}
