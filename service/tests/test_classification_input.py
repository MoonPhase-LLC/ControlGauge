"""S7-03: bounded, deterministic input assembly (S7_SPEC §3.4).

Golden budget math is pinned exactly (10×4000-char sections at an 8192-
token context select s0,s1,s2,s4,s6,s8 = 24000 chars), the tiny-context
refusal, the per-section head-cap, the no-RNG determinism, and the
empty-section skip. Pure functions — no DB, no provider.
"""

from __future__ import annotations

import pytest

from controlgauge_service.classification.errors import ClassificationError
from controlgauge_service.classification.input import (
    CLASSIFICATION_INPUT_CHAR_BUDGET,
    CLASSIFICATION_SECTION_CHAR_CAP,
    assemble_classification_input,
)


def _sections(count: int, size: int) -> list[tuple[str, str, str]]:
    """`count` sections of `size` chars each, content tagged per section."""
    return [
        (f"s{i}", f"page {i + 1}", f"<{i}>" + "x" * (size - len(f"<{i}>"))) for i in range(count)
    ]


def test_golden_spread_sampling_10x4000_at_8192_tokens() -> None:
    """Phase A takes s0+s1 (⅓ of 24000); Phase B strides the rest 2-by-2."""
    assembled = assemble_classification_input(
        _sections(10, 4_000), "report.txt", context_tokens=8_192
    )
    assert [chunk.section_id for chunk in assembled.chunks] == [
        "s0",
        "s1",
        "s2",
        "s4",
        "s6",
        "s8",
    ]
    assert [len(chunk.text) for chunk in assembled.chunks] == [4_000] * 6
    assert assembled.total_chars == CLASSIFICATION_INPUT_CHAR_BUDGET
    # The chunk text is the section's head, verbatim.
    assert assembled.chunks[0].text == ("<0>" + "x" * (4_000 - 3))
    assert assembled.chunks[-1].locator == "page 9"


def test_golden_tiny_context_single_chunk() -> None:
    """1100 tokens → budget 304 → one 304-char chunk from the first section."""
    assembled = assemble_classification_input(
        _sections(10, 4_000), "report.txt", context_tokens=1_100
    )
    assert [chunk.section_id for chunk in assembled.chunks] == ["s0"]
    assert assembled.total_chars == 304
    assert len(assembled.chunks[0].text) == 304


@pytest.mark.parametrize("context_tokens", [1_024, 900, 0])
def test_absurdly_small_context_is_refused(context_tokens: int) -> None:
    with pytest.raises(ClassificationError) as excinfo:
        assemble_classification_input(
            _sections(3, 100), "report.txt", context_tokens=context_tokens
        )
    assert excinfo.value.category == "context_too_small"


def test_everything_fitting_the_budget_is_included_whole() -> None:
    sections = _sections(4, 1_000)  # 4000 chars total, budget 24000
    assembled = assemble_classification_input(sections, "a.txt", context_tokens=8_192)
    assert [chunk.section_id for chunk in assembled.chunks] == ["s0", "s1", "s2", "s3"]
    assert assembled.total_chars == 4_000


def test_huge_context_clamps_to_the_char_budget() -> None:
    assembled = assemble_classification_input(
        _sections(4, 1_000), "a.txt", context_tokens=1_000_000
    )
    assert assembled.total_chars == 4_000  # all sections fit under the clamp


def test_single_section_is_head_capped() -> None:
    assembled = assemble_classification_input(_sections(1, 10_000), "big.txt", context_tokens=8_192)
    assert len(assembled.chunks[0].text) == CLASSIFICATION_SECTION_CHAR_CAP
    assert assembled.total_chars == CLASSIFICATION_SECTION_CHAR_CAP


def test_empty_sections_are_skipped() -> None:
    sections = [
        ("s0", "page 1", "real text"),
        ("s1", "page 2", ""),
        ("s2", "page 3", "more text"),
    ]
    assembled = assemble_classification_input(sections, "a.txt", context_tokens=8_192)
    assert [chunk.section_id for chunk in assembled.chunks] == ["s0", "s2"]


def test_filename_rides_through_as_a_hint() -> None:
    assembled = assemble_classification_input(
        _sections(1, 10), "scan-export.csv", context_tokens=8_192
    )
    assert assembled.filename == "scan-export.csv"
    # The filename is metadata on the input; it is never a chunk, so it can
    # never satisfy a citation (rules.py validates against chunk text only).
    assert all("scan-export" not in chunk.text for chunk in assembled.chunks)


def test_assembly_is_deterministic_no_rng() -> None:
    sections = _sections(10, 4_000)
    first = assemble_classification_input(sections, "a.txt", context_tokens=8_192)
    second = assemble_classification_input(sections, "a.txt", context_tokens=8_192)
    assert first == second


def test_phase_b_stride_selection_is_pinned() -> None:
    """7×5000-char sections (capped to 4000): Phase A takes s0+s1 (⅓ of
    24000 = 8000); Phase B has 5 sections left, 16000 chars of budget,
    slots 4 → stride ceil(5/4)=2 → s2, s4, s6. The stride walk selects
    ceil-derived indices, so it can stop short of the remaining budget —
    pinned here as the spec'd formula's exact behavior."""
    sections = _sections(7, 5_000)  # capped to 4000 each -> 28000 > 24000
    assembled = assemble_classification_input(sections, "a.txt", context_tokens=8_192)
    assert [chunk.section_id for chunk in assembled.chunks] == ["s0", "s1", "s2", "s4", "s6"]
    assert [len(chunk.text) for chunk in assembled.chunks] == [4_000] * 5
    assert assembled.total_chars == 20_000
