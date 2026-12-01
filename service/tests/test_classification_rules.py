"""S7-03: the deterministic validator (S7_SPEC §3.6, rules V1–V5).

Each rule's accept/reject sides, the whitespace/case-normalized quote
match, the filename-can-never-ground rule, the unknown-with-zero-citations
accept, and the fixed sanitized error codes. Pure functions — no DB, no
provider.
"""

from __future__ import annotations

from typing import Any

import pytest

from controlgauge_service.classification.rules import (
    CLASSIFICATION_CITATIONS_MAX,
    CLASSIFICATION_QUOTE_MAX,
    ClassificationValidationError,
    validate_classification_output,
)

#: section_id -> included text (the assembled input's chunk mapping).
SUPPLIED = {
    "s0": "Access must be logged. The system SHALL record every entry.",
    "s1": "Appendix:  contact  the helpdesk\nfor resets.",
}


def _output(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "label": "policy",
        "rationale": "states access logging duties",
        "citations": [{"quote": "The system SHALL record every entry.", "section_id": "s0"}],
    }
    data.update(overrides)
    return data


def _code(data: object, supplied: dict[str, str] = SUPPLIED) -> str:
    with pytest.raises(ClassificationValidationError) as excinfo:
        validate_classification_output(data, supplied=supplied)
    return str(excinfo.value)


def test_valid_output_returns_the_label() -> None:
    assert validate_classification_output(_output(), supplied=SUPPLIED) == "policy"


def test_v1_label_vocabulary() -> None:
    assert _code(_output(label="gadget")) == "label_not_in_taxonomy"
    # Non-string labels are malformed, not merely out-of-vocabulary.
    assert _code(_output(label=7)) == "malformed_output"
    # Every taxonomy value passes V1 (the grounded citation satisfies V5 for
    # every label, unknown included).
    for label in (
        "policy",
        "procedure",
        "technical_export",
        "report",
        "log",
        "spreadsheet",
        "unknown",
    ):
        assert validate_classification_output(_output(label=label), supplied=SUPPLIED) == label


def test_v2_rationale_bound() -> None:
    assert _code(_output(rationale="x" * 501)) == "rationale_too_long"
    # Exactly 500 characters (stripped) is valid.
    assert (
        validate_classification_output(_output(rationale="x" * 500), supplied=SUPPLIED) == "policy"
    )
    # Padding whitespace is stripped before measuring, so it buys nothing —
    # 502 padded chars carry the same 500-char payload and pass.
    assert (
        validate_classification_output(_output(rationale=" " + "x" * 500 + "  "), supplied=SUPPLIED)
        == "policy"
    )
    assert _code(_output(rationale=5)) == "malformed_output"


def test_v3_too_many_citations() -> None:
    quotes = [
        {"quote": "Access must be logged.", "section_id": "s0"}
        for _ in range(CLASSIFICATION_CITATIONS_MAX + 1)
    ]
    assert _code(_output(citations=quotes)) == "too_many_citations"
    # Exactly the cap is fine (all quotes grounded).
    assert (
        validate_classification_output(_output(citations=quotes[:-1]), supplied=SUPPLIED)
        == "policy"
    )


def test_v3_citation_target_must_be_supplied() -> None:
    assert (
        _code(_output(citations=[{"quote": "anything", "section_id": "s9"}]))
        == "citation_target_unknown"
    )


def test_v3_quote_length_bounds() -> None:
    assert (
        _code(_output(citations=[{"quote": "", "section_id": "s0"}])) == "quote_length_out_of_range"
    )
    assert (
        _code(
            _output(citations=[{"quote": "x" * (CLASSIFICATION_QUOTE_MAX + 1), "section_id": "s0"}])
        )
        == "quote_length_out_of_range"
    )
    # A quote at the 600-char cap, copied from the supplied text, is valid.
    long_text = "Access must be logged. " * 40  # 920 chars
    supplied = {"s0": long_text}
    long_quote = long_text[:CLASSIFICATION_QUOTE_MAX]
    assert (
        validate_classification_output(
            _output(citations=[{"quote": long_quote, "section_id": "s0"}]),
            supplied=supplied,
        )
        == "policy"
    )


def test_v3_citation_item_shape() -> None:
    assert _code(_output(citations=[{"quote": "q"}])) == "malformed_output"
    assert (
        _code(_output(citations=[{"quote": "q", "section_id": "s0", "page": 1}]))
        == "malformed_output"
    )
    assert _code(_output(citations=["Access must be logged."])) == "malformed_output"
    assert _code(_output(citations="Access must be logged.")) == "malformed_output"


def test_v4_quote_must_be_grounded_in_the_cited_section() -> None:
    # A quote that exists only in s1, cited as s0: rejected.
    assert (
        _code(_output(citations=[{"quote": "contact the helpdesk", "section_id": "s0"}]))
        == "citation_not_grounded"
    )
    # Same text cited against its own section: accepted.
    assert (
        validate_classification_output(
            _output(
                label="report",
                citations=[{"quote": "contact the helpdesk", "section_id": "s1"}],
            ),
            supplied=SUPPLIED,
        )
        == "report"
    )


def test_v4_normalization_case_and_whitespace() -> None:
    """Casefold + collapsed whitespace runs: the model's re-wrapping of a
    real quote is tolerated; an invented quote never is."""
    assert (
        validate_classification_output(
            _output(
                citations=[
                    {"quote": "  THE SYSTEM   shall\nrecord EVERY   entry.", "section_id": "s0"}
                ]
            ),
            supplied=SUPPLIED,
        )
        == "policy"
    )
    assert (
        _code(
            _output(
                citations=[{"quote": "the system shall delete every entry", "section_id": "s0"}]
            )
        )
        == "citation_not_grounded"
    )


def test_v4_whitespace_only_quote_grounds_nothing() -> None:
    assert (
        _code(_output(citations=[{"quote": "   \n\t ", "section_id": "s0"}]))
        == "citation_not_grounded"
    )


def test_v4_filename_cannot_ground_a_citation() -> None:
    """The filename rides the prompt as a hint, never as evidence: a quote
    of it is grounded only if that text exists in the supplied sections."""
    supplied = {"s0": "The policy applies to everyone."}
    assert (
        _code(
            _output(citations=[{"quote": "annual-summary.txt", "section_id": "s0"}]),
            supplied=supplied,
        )
        == "citation_not_grounded"
    )


def test_v5_unknown_needs_no_citations() -> None:
    data = _output(label="unknown", rationale="text is ambiguous", citations=[])
    assert validate_classification_output(data, supplied=SUPPLIED) == "unknown"
    # unknown may also carry citations — but they are still V3/V4-checked.
    assert (
        validate_classification_output(
            _output(
                label="unknown", citations=[{"quote": "Access must be logged.", "section_id": "s0"}]
            ),
            supplied=SUPPLIED,
        )
        == "unknown"
    )
    assert (
        _code(_output(label="unknown", citations=[{"quote": "fabricated", "section_id": "s0"}]))
        == "citation_not_grounded"
    )


def test_v5_every_other_label_requires_a_citation() -> None:
    assert _code(_output(citations=[])) == "citation_required"
    for label in ("policy", "procedure", "technical_export", "report", "log", "spreadsheet"):
        assert _code(_output(label=label, citations=[])) == "citation_required"


def test_top_level_shape_is_enforced() -> None:
    assert _code("policy") == "malformed_output"
    assert _code(["policy"]) == "malformed_output"
    assert _code({"label": "policy", "rationale": "r"}) == "malformed_output"
    assert (
        _code({"label": "policy", "rationale": "r", "citations": [], "confidence": 0.9})
        == "malformed_output"
    )
