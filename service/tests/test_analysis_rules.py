"""S8-05: the deterministic mapping-output validator (S8_SPEC §6, §5.4).

The §8 checklist as ordered rules V1-V8, one accept/reject pair per rule
plus the boundary cases the spec names explicitly: the confidence tension
(`1e999` parses to `inf` without error and bare `NaN` is legal JSON to
`json.loads` -- `isfinite` is the gate; `bool` is excluded because
`isinstance(True, int)` is true) and the no-clamping rule (an
out-of-range confidence is a FAILURE, never coerced). The exception
carries the rule name alone -- never output content (T-10).
"""

from __future__ import annotations

from typing import Any

import pytest

from controlgauge_service.analysis.rules import (
    MAPPING_VALIDATION_RULES,
    MappingValidationError,
    validate_mapping_output,
)
from controlgauge_service.db.models import REASONING_SUMMARY_MAX

_SECTION = "sec-1"
_SUPPLIED = [("AC-1", None), ("AC-1", "AC-1(1)")]
_PARENTS = {"AC-1(1)": "AC-1"}


def _item(**overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "control_id": "AC-1",
        "enhancement_id": None,
        "relationship_type": "SUPPORTS",
        "confidence": 0.9,
        "artifact_section_ids": [_SECTION],
        "reasoning_summary": "the evidence states the control",
        "requires_review": False,
    }
    item.update(overrides)
    return item


def _validate(
    data: Any,
    *,
    supplied: list[tuple[str, str | None]] | None = None,
    parents: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    return validate_mapping_output(
        data,
        supplied=_SUPPLIED if supplied is None else supplied,
        section_id=_SECTION,
        enhancement_parents=_PARENTS if parents is None else parents,
    )


def test_valid_output_passes_and_returns_the_items() -> None:
    items = _validate({"relationships": [_item(), _item(enhancement_id="AC-1(1)")]})
    assert len(items) == 2


def test_empty_relationships_is_valid_zero_mappings() -> None:
    assert _validate({"relationships": []}) == []


def test_rule_names_are_the_pinned_ordered_tuple() -> None:
    assert MAPPING_VALIDATION_RULES == ("V1", "V2", "V3", "V4", "V5", "V6", "V7", "V8")


def test_exception_carries_the_rule_name_alone() -> None:
    with pytest.raises(MappingValidationError) as excinfo:
        _validate({"relationships": [_item(control_id="ZZ-9")]})
    assert str(excinfo.value) == "V3"
    assert excinfo.value.rule == "V3"


def test_unknown_rule_name_is_refused_at_construction() -> None:
    with pytest.raises(ValueError, match="unknown mapping validation rule"):
        MappingValidationError("V9")


# --- V1 top-level shape ---------------------------------------------------------------


def test_v1_rejects_non_dict_and_missing_relationships() -> None:
    cases: list[object] = ["relationships", ["relationships"], None, {"other": []}]
    for data in cases:
        with pytest.raises(MappingValidationError, match="V1"):
            _validate(data)


def test_v1_rejects_more_items_than_the_hard_bound() -> None:
    with pytest.raises(MappingValidationError, match="V1"):
        _validate({"relationships": [_item() for _ in range(17)]})


def test_v1_rejects_more_items_than_the_supplied_set() -> None:
    with pytest.raises(MappingValidationError, match="V1"):
        _validate({"relationships": [_item(), _item(), _item()]})


# --- V2 item shape ----------------------------------------------------------------------


def test_v2_rejects_shape_violations() -> None:
    cases: list[Any] = [
        "not a dict",
        {},  # missing keys
        _item(extra="key"),  # an extra key
        _item(control_id=""),
        _item(control_id=7),
        _item(enhancement_id=""),  # empty string is not an identifier
        _item(relationship_type=7),
        _item(artifact_section_ids="sec-1"),  # not a list
        _item(reasoning_summary=None),
        _item(requires_review="no"),
    ]
    for case in cases:
        with pytest.raises(MappingValidationError, match="V2"):
            _validate({"relationships": [case]})


def test_v2_accepts_integer_confidence_shape() -> None:
    # `1` is a valid JSON number for the range rule (V6) to judge.
    items = _validate({"relationships": [_item(confidence=1)]})
    assert items[0]["confidence"] == 1


# --- V3 supplied-pair membership (A3) ------------------------------------------------------


def test_v3_rejects_an_out_of_set_control() -> None:
    with pytest.raises(MappingValidationError, match="V3"):
        _validate({"relationships": [_item(control_id="ZZ-9")]})


def test_v3_rejects_an_out_of_set_enhancement() -> None:
    with pytest.raises(MappingValidationError, match="V3"):
        _validate({"relationships": [_item(enhancement_id="AC-1(2)")]})


def test_v3_rejects_a_control_only_pair_supplied_as_enhancement() -> None:
    # The control was supplied, but not with THIS enhancement id.
    with pytest.raises(MappingValidationError, match="V3"):
        _validate(
            {"relationships": [_item(enhancement_id="AC-9(1)")]},
            supplied=[("AC-1", None)],
        )


# --- V4 enhancement ownership (A4) ------------------------------------------------------------


def test_v4_rejects_an_enhancement_paired_with_a_foreign_parent() -> None:
    # The pair IS supplied (V3 passes) but the enhancement's snapshot
    # parent is AC-1, not AC-2 -- V4's ownership check is what fires.
    with pytest.raises(MappingValidationError, match="V4"):
        _validate(
            {"relationships": [_item(control_id="AC-2", enhancement_id="AC-1(1)")]},
            supplied=[("AC-2", "AC-1(1)")],
        )


def test_v4_accepts_the_own_parent_pair() -> None:
    items = _validate({"relationships": [_item(enhancement_id="AC-1(1)")]})
    assert items[0]["enhancement_id"] == "AC-1(1)"


# --- V5 relationship enum -------------------------------------------------------------------------


def test_v5_rejects_off_enum_relationship_types() -> None:
    for value in ("SUPPORT", "supports", "PARTIALLY SUPPORTS", ""):
        with pytest.raises(MappingValidationError, match="V5"):
            _validate({"relationships": [_item(relationship_type=value)]})


def test_v5_accepts_every_vocabulary_member() -> None:
    supplied = [("AC-1", None), ("AC-1", "AC-1(1)"), ("AC-2", None), ("AC-2", "AC-2(1)")]
    parents = {"AC-1(1)": "AC-1", "AC-2(1)": "AC-2"}
    items = _validate(
        {
            "relationships": [
                _item(control_id=control, enhancement_id=enhancement, relationship_type=value)
                for value, (control, enhancement) in zip(
                    ("SUPPORTS", "PARTIALLY_SUPPORTS", "REFERENCES", "CONFLICTS_WITH"),
                    supplied,
                    strict=False,
                )
            ]
        },
        supplied=supplied,
        parents=parents,
    )
    assert len(items) == 4


# --- V6 confidence range (§5.4) ---


def test_v6_rejects_infinity_from_a_json_overflow() -> None:
    # json.loads("1e999") returns inf WITHOUT error -- the exact §5.4 trap.
    with pytest.raises(MappingValidationError, match="V6"):
        _validate({"relationships": [_item(confidence=float("1e999"))]})


def test_v6_rejects_nan() -> None:
    with pytest.raises(MappingValidationError, match="V6"):
        _validate({"relationships": [_item(confidence=float("nan"))]})


def test_v6_rejects_bool_confidence() -> None:
    for value in (True, False):
        with pytest.raises(MappingValidationError, match="V6"):
            _validate({"relationships": [_item(confidence=value)]})


def test_v6_rejects_out_of_range_but_finite_confidence() -> None:
    for value in (1e308, 1.0000001, -0.0000001, 2, -1):
        with pytest.raises(MappingValidationError, match="V6"):
            _validate({"relationships": [_item(confidence=value)]})


def test_v6_accepts_the_boundaries_without_clamping() -> None:
    items = _validate(
        {
            "relationships": [
                _item(confidence=0.0),
                _item(confidence=1.0, enhancement_id="AC-1(1)"),
            ]
        }
    )
    assert [item["confidence"] for item in items] == [0.0, 1.0]


# --- V7 section citation ---


def test_v7_rejects_any_citation_but_the_supplied_section() -> None:
    for ids in ([], ["sec-2"], [_SECTION, "sec-2"], ["SEC-1"]):
        with pytest.raises(MappingValidationError, match="V7"):
            _validate({"relationships": [_item(artifact_section_ids=ids)]})


# --- V8 summary bound + duplicate targets ---


def test_v8_rejects_a_summary_over_the_bound_even_with_padding() -> None:
    # The bound applies to the STRIPPED summary (V8 validates the stripped
    # bound; the coordinator persists the stripped value).
    padded = "x" * (REASONING_SUMMARY_MAX + 5)
    with pytest.raises(MappingValidationError, match="V8"):
        _validate({"relationships": [_item(reasoning_summary=padded)]})


def test_v8_accepts_a_summary_at_the_bound() -> None:
    items = _validate({"relationships": [_item(reasoning_summary="x" * REASONING_SUMMARY_MAX)]})
    assert len(items[0]["reasoning_summary"]) == REASONING_SUMMARY_MAX


def test_v8_rejects_duplicate_target_pairs() -> None:
    with pytest.raises(MappingValidationError, match="V8"):
        _validate({"relationships": [_item(), _item()]})


# --- ordering: the first violated rule wins ---


def test_the_first_violated_rule_wins() -> None:
    # Out-of-set pair (V3) AND off-enum type (V5) AND bad citation (V7):
    # V3 is checked first.
    with pytest.raises(MappingValidationError, match="V3"):
        _validate(
            {
                "relationships": [
                    _item(
                        control_id="ZZ-9",
                        relationship_type="nope",
                        artifact_section_ids=[],
                    )
                ]
            }
        )
    # In-set pair, off-enum type AND bad confidence: V5 precedes V6.
    with pytest.raises(MappingValidationError, match="V5"):
        _validate({"relationships": [_item(relationship_type="nope", confidence=7)]})
