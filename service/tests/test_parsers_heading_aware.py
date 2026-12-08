"""S9-06: heading-aware TXT sectioning.

parse_txt gains a second mode: a document carrying at least
`limits.HEADING_AWARE_MIN_HEADINGS` top-level heading lines (numbered
``N.`` headings of at most ~120 chars, or markdown # / ##) is cut at
those headings, merged forward while the merged text stays within
`limits.HEADING_MERGE_MAX_CHARS`, and split via the unchanged
`split_text` when a block still exceeds SECTION_TARGET_CHARS. Every
existing budget and status class applies unchanged.

Below the activation threshold the output must be BYTE-IDENTICAL to
the paragraph mode that shipped through Sprint 8 -- proven here by
comparing `parse_txt` against the untouched paragraph-mode function on
the Sprint 4 fixtures, a log-like sample, and a markdown document with
too few headings to activate.
"""

from __future__ import annotations

import pytest

from controlgauge_service.evidence import limits, parsers

# --- version identity ----------------------------------------------------------------


def test_version_identity_is_bumped() -> None:
    assert parsers.PARSER_VERSION == "cg-parsers/2"
    from controlgauge_service.db.models import CHUNKER_VERSION

    assert CHUNKER_VERSION == "sprint9-heading-aware-v1"


def test_heading_constants_are_pinned() -> None:
    assert limits.HEADING_MERGE_MAX_CHARS == 600
    assert limits.HEADING_AWARE_MIN_HEADINGS == 3


# --- helpers -------------------------------------------------------------------------


def _legacy(data: bytes) -> parsers.ParseResult:
    """The paragraph-mode reference: decode + clean exactly as parse_txt
    does, then run the untouched pre-S9-06 function."""
    text = parsers.decode_text(data)
    assert text is not None
    return parsers._parse_txt_paragraph_mode(parsers.clean_text(text))


def _numbered_policy(*bodies: str) -> bytes:
    """A document with one numbered top-level heading per body, so the
    activation threshold is met (>= 3 headings)."""
    parts: list[str] = []
    for index, body in enumerate(bodies, start=1):
        parts.append(f"{index}. Heading {index}")
        parts.append(body)
    return ("\n".join(parts) + "\n").encode()


LOG_SAMPLE = (
    "\n".join(
        f"2026-12-08T10:00:{second:02d}Z host authd[123]: session opened for user svc{second}"
        for second in range(40)
    )
    + "\n"
)

TWO_HEADING_MARKDOWN = "# First heading\nsome text\n## Second heading\nmore text\n"

TWO_HEADING_NUMBERED = "1. First heading\nsome text\n2. Second heading\nmore text\n"


# --- byte-identical below the activation threshold -----------------------------------


@pytest.mark.parametrize(
    "data",
    [
        b"first line\nsecond line\n",  # the Sprint 4 locator fixture
        ("Account review procedure step.\n" * 1000).encode(),  # the Sprint 4 chunking fixture
        LOG_SAMPLE.encode(),
        TWO_HEADING_MARKDOWN.encode(),
        TWO_HEADING_NUMBERED.encode(),
        b"",  # empty
        b"   \n\n\t",  # whitespace only
    ],
)
def test_below_threshold_output_is_byte_identical_to_paragraph_mode(data: bytes) -> None:
    result = parsers.parse_txt(data)
    expected = _legacy(data)
    assert result.status == expected.status
    assert result.detail == expected.detail
    assert [(s.locator, s.content) for s in result.sections] == [
        (s.locator, s.content) for s in expected.sections
    ]


def test_no_all_caps_heuristic_logs_stay_in_paragraph_mode() -> None:
    """ALL-CAPS lines are not headings (log lines would trip it): a
    document with three shouting lines but no numbered/markdown headings
    stays in paragraph mode."""
    data = ("SYSTEM ALERT RAISED\npayload normal line\n" * 20).encode()
    assert parsers.parse_txt(data).sections == _legacy(data).sections


def test_activation_threshold_both_sides() -> None:
    below = _numbered_policy("body one" * 60, "body two" * 60)  # 2 headings
    assert parsers.parse_txt(below).sections == _legacy(below).sections
    above = _numbered_policy("body one" * 60, "body two" * 60, "body three" * 60)  # 3 headings
    result = parsers.parse_txt(above)
    assert result.sections != _legacy(above).sections  # the mode actually changed
    assert result.sections[0].content.startswith("1. Heading 1")
    assert "2. Heading 2" not in result.sections[0].content


# --- boundaries in heading-aware mode ------------------------------------------------


def test_boundaries_at_numbered_and_markdown_headings() -> None:
    body = "text " * 80  # ~400 chars: blocks stay above the merge cap
    data = f"1. First\n{body}\n## Second\n{body}\n# Third\n{body}\n".encode()
    result = parsers.parse_txt(data)
    assert result.status == "parsed"
    assert len(result.sections) == 3
    assert result.sections[0].content.startswith("1. First")
    assert result.sections[1].content.startswith("## Second")
    assert result.sections[2].content.startswith("# Third")


def test_sub_headings_are_not_boundaries() -> None:
    body = "detail " * 66
    data = (
        f"1. Account Management\n2.1 detail a\n{body}\n2.2 detail b\n{body}\n"
        f"2. Review\nreview {body}\n"
        f"3. Enforcement\nenforcement {body}\n"
        f"1000. Not a heading either (four digits)\n"
    ).encode()
    result = parsers.parse_txt(data)
    assert result.status == "parsed"
    assert len(result.sections) == 3
    assert "2.1 detail a" in result.sections[0].content
    assert "2.2 detail b" in result.sections[0].content
    assert "1000. Not a heading either" in result.sections[2].content


def test_preamble_becomes_its_own_section_when_large_enough() -> None:
    preamble = "\n".join(f"preamble line {i} with some content to fill space" for i in range(30))
    data = f"{preamble}\n1. First\nbody one\n2. Second\nbody two\n3. Third\nbody three\n".encode()
    result = parsers.parse_txt(data)
    assert result.sections[0].content.startswith("preamble line 0")
    assert "1. First" not in result.sections[0].content
    assert result.sections[1].content.startswith("1. First")


def test_tiny_preamble_merges_into_the_first_heading_section() -> None:
    data = b"tiny preamble\n1. First\nbody one\n2. Second\nbody two\n3. Third\nbody three\n"
    result = parsers.parse_txt(data)
    assert result.sections[0].content.startswith("tiny preamble")
    assert "1. First" in result.sections[0].content


# --- merging -------------------------------------------------------------------------


def test_small_sections_merge_forward_up_to_the_cap() -> None:
    tiny = "x" * 10
    data = _numbered_policy(tiny, tiny, "y" * 700)
    result = parsers.parse_txt(data)
    # Blocks: [1. Heading 1 + tiny], [2. Heading 2 + tiny], [3. + 700].
    # 1+2 merge (~48 chars <= 600); adding 3 (~712) exceeds the cap.
    assert len(result.sections) == 2
    assert "1. Heading 1" in result.sections[0].content
    assert "2. Heading 2" in result.sections[0].content
    assert "3. Heading 3" in result.sections[1].content


def test_merge_never_exceeds_the_cap() -> None:
    body = "y" * 560
    data = _numbered_policy("a" * 30, body, "b" * 30)
    result = parsers.parse_txt(data)
    # 1 (~40) merges with 2 (~570) -> ~612 > 600: no merge anywhere.
    assert len(result.sections) == 3
    for section in result.sections:
        assert len(section.content) <= limits.HEADING_MERGE_MAX_CHARS


def test_merge_keeps_true_line_spans() -> None:
    data = _numbered_policy("x" * 10, "y" * 10, "z" * 700)
    result = parsers.parse_txt(data)
    merged = result.sections[0]
    assert merged.locator == "lines 1-4"
    lines = merged.content.split("\n")
    assert lines == ["1. Heading 1", "x" * 10, "2. Heading 2", "y" * 10]


# --- long blocks, locators, budgets ---------------------------------------------------


def test_long_heading_block_is_split_with_part_locators() -> None:
    data = _numbered_policy("word " * 2000, "tail one", "tail two")
    result = parsers.parse_txt(data)
    assert result.status == "parsed"
    parts = [s.locator for s in result.sections if s.locator.startswith("lines 1-")]
    assert len(parts) >= 2
    assert all("(part " in locator and " of " in locator for locator in parts)
    assert all(len(s.content) <= limits.SECTION_TARGET_CHARS for s in result.sections)


def test_locator_line_spans_are_exact() -> None:
    body_a = "a" * 400
    body_b = "b" * 400
    body_c = "c" * 400
    data = (f"1. First\n{body_a}\n{body_a}\n2. Second\n{body_b}\n3. Third\n{body_c}\n").encode()
    result = parsers.parse_txt(data)
    # ~800-char blocks: nothing merges (pairwise > 600), nothing splits.
    assert [s.locator for s in result.sections] == ["lines 1-3", "lines 4-5", "lines 6-8"]
    file_lines = data.decode().split("\n")
    for section, (start, end) in zip(result.sections, [(1, 3), (4, 5), (6, 8)], strict=True):
        # The span covers the raw lines (a trailing blank line rides the
        # locator, the legacy convention); the content is its stripped text.
        assert section.content == "\n".join(file_lines[start - 1 : end]).strip()


def test_heading_dense_document_respects_the_budget() -> None:
    data = ("1. x\n" * 5000).encode()
    result = parsers.parse_txt(data)
    assert result.status == "parsed"
    assert len(result.sections) <= limits.MAX_SECTIONS
    assert all(len(s.content) <= limits.SECTION_TARGET_CHARS for s in result.sections)
    assert sum(len(s.content) for s in result.sections) <= limits.MAX_EXTRACTED_CHARS
    # Every section opens with a heading line (or is a merged chain that
    # still starts at one).
    for section in result.sections:
        first_line = section.content.split("\n", 1)[0]
        assert parsers._is_top_level_heading(first_line) or parsers._is_top_level_heading(
            section.content.split("\n")[-1]
        ), section.locator


def test_heading_dense_document_respects_a_shrunk_section_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(limits, "MAX_SECTIONS", 2)
    data = ("1. x\n" * 5000).encode()
    result = parsers.parse_txt(data)
    assert (result.status, result.detail) == ("partial", "text_limit")
    assert len(result.sections) <= 2


def test_heading_dense_document_respects_a_shrunk_char_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(limits, "MAX_EXTRACTED_CHARS", 500)
    data = ("1. x\n" * 5000).encode()
    result = parsers.parse_txt(data)
    assert (result.status, result.detail) == ("partial", "text_limit")
    assert sum(len(s.content) for s in result.sections) <= 500
