"""The response JSON schema sent as `response_format` (S7_SPEC §3.6).

Shape only — per the DEV_MODELS §5.1 finding that the llama.cpp grammar
enforces shape, not numeric ranges. The schema deliberately contains NO
numeric fields (the dropped-confidence decision, §3.9), which removes the
overflowing-exponent rejection class entirely. The `label` enum is built
from `ARTIFACT_TAXONOMY` — the closed vocabulary is owned by
`db/models.py`, never restated.
"""

from __future__ import annotations

from controlgauge_service.db.models import ARTIFACT_TAXONOMY

__all__ = ["CLASSIFICATION_JSON_SCHEMA", "CLASSIFICATION_SCHEMA_VERSION"]

#: Bumped on any change to the schema shape (stored per attempt, D-013).
CLASSIFICATION_SCHEMA_VERSION = "1"

CLASSIFICATION_JSON_SCHEMA: dict[str, object] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["label", "rationale", "citations"],
    "properties": {
        "label": {"type": "string", "enum": list(ARTIFACT_TAXONOMY)},
        "rationale": {"type": "string", "minLength": 0, "maxLength": 500},
        "citations": {
            "type": "array",
            "maxItems": 8,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["quote", "section_id"],
                "properties": {
                    "quote": {"type": "string", "minLength": 1, "maxLength": 600},
                    "section_id": {"type": "string", "minLength": 1},
                },
            },
        },
    },
}
