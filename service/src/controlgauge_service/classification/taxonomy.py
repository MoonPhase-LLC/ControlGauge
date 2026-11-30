"""The closed document-type vocabulary and its prompt definitions (S7_SPEC
§3.5). The tuple itself lives in `db/models.py` — the single source of
truth shared by migration 0007, the validator, the routes and the UI
mirror; this module adds the one-line definitions the prompt renders.
"""

from __future__ import annotations

from controlgauge_service.db.models import ARTIFACT_TAXONOMY

__all__ = ["ARTIFACT_TAXONOMY", "TAXONOMY_DEFINITIONS", "taxonomy_block"]

#: One-line definition per label, rendered into the classification prompt
#: (the spec's "§1 definitions block, one line per label"). Kept
#: framework-neutral (ARCHITECTURE §8): no standard's name appears here —
#: the taxonomy describes document types, never compliance content.
TAXONOMY_DEFINITIONS: dict[str, str] = {
    "policy": (
        "a governing document that states rules, requirements, or commitments "
        "an organization must follow"
    ),
    "procedure": "step-by-step instructions for carrying out a process or task",
    "technical_export": (
        "raw output exported from a technical tool or system, such as a scan "
        "result, a configuration dump, or an inventory listing"
    ),
    "report": (
        "an authored document that presents findings, analysis, status, or "
        "conclusions in narrative form"
    ),
    "log": "timestamped event records produced by a system or application",
    "spreadsheet": "data organized primarily as rows and columns of values",
    "unknown": (
        "the supplied text is insufficient, ambiguous, or contradictory, so the "
        "document type cannot be determined"
    ),
}


def taxonomy_block() -> str:
    """The `{taxonomy}` prompt block: one `- label: definition` line per
    label, in `ARTIFACT_TAXONOMY` order."""
    return "\n".join(f"- {label}: {TAXONOMY_DEFINITIONS[label]}" for label in ARTIFACT_TAXONOMY)
