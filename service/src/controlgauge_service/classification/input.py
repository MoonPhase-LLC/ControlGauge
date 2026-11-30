"""Bounded, deterministic input assembly for classification (S7_SPEC §3.4).

Pure function, no RNG: for a given section list and context size the
included chunks are always identical. The chunk mapping this returns is
the citation-validation ground truth for `rules.py` (V3/V4).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from .errors import ClassificationError

__all__ = [
    "CLASSIFICATION_CHARS_PER_TOKEN",
    "CLASSIFICATION_INPUT_CHAR_BUDGET",
    "CLASSIFICATION_RESERVED_TOKENS",
    "CLASSIFICATION_SECTION_CHAR_CAP",
    "ClassificationInput",
    "InputChunk",
    "assemble_classification_input",
]

#: ~6k tokens at ~4 chars/token — the assembled-input ceiling.
CLASSIFICATION_INPUT_CHAR_BUDGET = 24_000
#: Head of any single section.
CLASSIFICATION_SECTION_CHAR_CAP = 4_000
#: Instructions + output headroom, reserved from the model's context.
CLASSIFICATION_RESERVED_TOKENS = 1_024
CLASSIFICATION_CHARS_PER_TOKEN = 4


@dataclass(frozen=True)
class InputChunk:
    """One included excerpt; the citation-validation ground truth."""

    section_id: str
    locator: str
    text: str  # the included (head-capped) excerpt


@dataclass(frozen=True)
class ClassificationInput:
    """The assembled model input: chunks, their total size, and the
    filename (a labeled, explicitly non-citable hint — never evidence)."""

    chunks: tuple[InputChunk, ...]
    total_chars: int
    filename: str


def _effective_budget(context_tokens: int) -> int:
    """Characters affordable for document text given the model's context."""
    return max(
        0,
        min(
            CLASSIFICATION_INPUT_CHAR_BUDGET,
            (context_tokens - CLASSIFICATION_RESERVED_TOKENS) * CLASSIFICATION_CHARS_PER_TOKEN,
        ),
    )


def assemble_classification_input(
    sections: Sequence[tuple[str, str, str]],  # (id, locator, content) in sequence order
    filename: str,
    *,
    context_tokens: int,
) -> ClassificationInput:
    """Assemble the bounded document text for one classification call.

    Selection (S7_SPEC §3.4): per-section head-cap; if everything fits the
    budget, include every section; otherwise Phase A takes leading sections
    up to ~⅓ of the budget and Phase B walks the rest with an even stride
    (so the document's middle and end are always represented) until the
    budget is exhausted. Raises `ClassificationError('context_too_small')`
    when the model's context cannot even carry the reserved instructions.
    """
    budget = _effective_budget(context_tokens)
    if budget == 0:
        raise ClassificationError("context_too_small")

    # 1. Per-section head-cap; empty sections carry no evidence.
    capped = [
        InputChunk(section_id, locator, content[:CLASSIFICATION_SECTION_CHAR_CAP])
        for section_id, locator, content in sections
        if content[:CLASSIFICATION_SECTION_CHAR_CAP]
    ]
    total = sum(len(chunk.text) for chunk in capped)

    if total <= budget:
        return ClassificationInput(tuple(capped), total, filename)

    # 2. Phase A: leading sections up to ~⅓ of the budget.
    phase_a_budget = budget // 3
    leading: list[InputChunk] = []
    used_a = 0
    split_at = len(capped)
    for index, chunk in enumerate(capped):
        if used_a + len(chunk.text) <= phase_a_budget:
            leading.append(chunk)
            used_a += len(chunk.text)
        else:
            split_at = index
            break

    # 3. Phase B: even-stride walk over the rest, each selected section
    # taking whatever allowance remains, until the budget is exhausted.
    remaining = capped[split_at:]
    remaining_budget = budget - used_a
    slots = max(1, remaining_budget // CLASSIFICATION_SECTION_CHAR_CAP)
    stride = max(1, math.ceil(len(remaining) / slots))
    selected: list[InputChunk] = []
    used_b = 0
    for index in range(0, len(remaining), stride):
        if used_b >= remaining_budget:
            break
        chunk = remaining[index]
        piece = chunk.text[: remaining_budget - used_b]
        selected.append(InputChunk(chunk.section_id, chunk.locator, piece))
        used_b += len(piece)

    chunks = tuple([*leading, *selected])
    return ClassificationInput(chunks, used_a + used_b, filename)
