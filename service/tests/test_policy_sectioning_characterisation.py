"""S9-05: policy sectioning characterisation -- deterministic, no model.

This module MEASURES how the production parsers section the policy
DRAFT dataset (`evaluation/mapping-policy/`, `sectioning:"production"`,
via the existing strict loader) and prints the numbers for the
S9_SPEC section 5 threshold:

    >= 1 split anchor OR >= 25 % of policy sections spanning >= 3
    top-level headings  ->  S9-06 proceeds.

The threshold outcome is a RECORDED MEASUREMENT, never a gate: the
assertions below are only the invariants that must always hold.

Definitions (S9-05):

- **Top-level heading (TXT):** a line matching ``^\\s*\\d+\\.\\s+\\S``
  (e.g. ``3. Account Management``). **Sub-heading:** a line matching
  ``^\\s*\\d+\\.\\d+(\\.\\d+)*\\s+\\S`` (e.g. ``2.1 Request and
  Approval``). The two shapes are disjoint (the top-level pattern
  requires whitespace right after the first dot).
- **Top-level / sub-heading (DOCX):** taken from the checked-in JSON
  source's ``heading_level`` -- level 1 is top-level, level 2+ is a
  sub-heading.
- **Spanning:** a section *spans* a heading when the heading line's
  text (verbatim) is inside that section's content. A heading line is
  counted once per section whose content contains it; the invariant
  below pins every heading line to exactly one section.
- **Expectation target:** a mapping row's declared enhancement when
  present, else its control (the S9-03c target convention); an absent
  or unadjudicated row's control identifier. A split anchor counts its
  expectation in EVERY section it overlaps.
- **Mean distinct expectation targets per section:** the total number
  of distinct (section, target) pairs across the non-adversarial
  artifacts divided by the total production section count -- the
  density of adjudicable material per section the pipeline will
  actually see.

The comparison column re-sections the same TXT files with the 1.1.0
``fixed_lines_15`` convention (pure 15-line blocks; the joined blocks
reconstruct the file byte-for-byte) and re-resolves the same anchors
against those blocks -- printed only, never asserted.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from controlgauge_service.evidence.limits import SECTION_TARGET_CHARS
from controlgauge_service.evidence.parsers import Section

from .mapping_fixtures import (
    PRODUCTION_ANCHOR_JUNCTIONS,
    load_artifacts,
    resolve_anchor,
    section_count_for,
    section_locator,
    section_text,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_ROOT = REPO_ROOT / "evaluation" / "mapping-policy"

TOP_LEVEL_HEADING = re.compile(r"^\s*\d+\.\s+\S")
SUB_HEADING = re.compile(r"^\s*\d+\.\d+(\.\d+)*\s+\S")


@dataclass
class ViewMeasurement:
    """One artifact under one sectioning view."""

    view: str
    section_count: int
    chars_per_section: list[int]
    top_level_per_section: list[int]
    sub_per_section: list[int]
    expectations_per_section: list[int]
    distinct_targets_per_section: list[int]
    split_anchors: int
    heading_lines: int = 0
    #: TOTAL rows only: sections spanning >=3 top-level headings, and
    #: the mean distinct expectation targets per section.
    spanning_sections: int = 0
    mean_distinct_targets: float = 0.0
    invariant_failures: list[str] = field(default_factory=list)


def _heading_lines_txt(content: str) -> tuple[list[str], list[str]]:
    """(top-level, sub-heading) line texts of a TXT artifact."""
    top: list[str] = []
    sub: list[str] = []
    for line in content.split("\n"):
        if TOP_LEVEL_HEADING.match(line):
            top.append(line)
        elif SUB_HEADING.match(line):
            sub.append(line)
    return top, sub


def _headings_docx(entry_file: str) -> tuple[list[str], list[str]]:
    """(top-level, sub-heading) paragraph texts of a DOCX artifact, from
    the checked-in JSON source's heading_level."""
    source = json.loads((POLICY_ROOT / (entry_file + ".json")).read_text(encoding="utf-8"))
    top: list[str] = []
    sub: list[str] = []
    for paragraph in source["paragraphs"]:
        level = paragraph["heading_level"]
        if level is None:
            continue
        if level == 1:
            top.append(paragraph["text"])
        else:
            sub.append(paragraph["text"])
    return top, sub


def _sections_spanning(sections: tuple[Section, ...], heading_texts: list[str]) -> list[int]:
    """Per section: how many of the heading texts its content contains."""
    return [sum(1 for text in heading_texts if text in section.content) for section in sections]


def _expectations_per_section(
    artifact: Any,  # noqa: ANN401 - LoadedArtifact from the mapping fixtures
    sections: tuple[Section, ...],
    junctions: tuple[str, ...],
) -> tuple[list[int], list[int], int]:
    """(expectations per section, distinct targets per section, split
    count) for one artifact under one sectioning view."""
    rows = (
        *artifact.entry.expected_mappings,
        *artifact.entry.expected_absent,
        *artifact.entry.unadjudicated,
    )
    per_section = [0] * len(sections)
    distinct: list[set[str]] = [set() for _ in sections]
    splits = 0
    for row in rows:
        resolution = resolve_anchor(row.anchor, sections, artifact.entry.file, junctions=junctions)
        splits += 1 if resolution.split else 0
        target = (
            row.enhancement_identifier
            if getattr(row, "enhancement_identifier", None) is not None
            else row.control_identifier
        )
        for index in resolution.section_indices:
            per_section[index - 1] += 1
            distinct[index - 1].add(target)
    return per_section, [len(targets) for targets in distinct], splits


def _measure(
    artifact: Any, view: str, sections: tuple[Section, ...], junctions: tuple[str, ...]
) -> ViewMeasurement:
    """One artifact under one view, plus the always-hold invariants."""
    measurement = ViewMeasurement(
        view=view,
        section_count=len(sections),
        chars_per_section=[len(section.content) for section in sections],
        top_level_per_section=[0] * len(sections),
        sub_per_section=[0] * len(sections),
        expectations_per_section=[0] * len(sections),
        distinct_targets_per_section=[0] * len(sections),
        split_anchors=0,
    )
    if artifact.entry.format == "txt":
        content = artifact.data.decode("utf-8")
        top, sub = _heading_lines_txt(content)
    else:
        top, sub = _headings_docx(artifact.entry.file)
    measurement.heading_lines = len(top) + len(sub)
    measurement.top_level_per_section = _sections_spanning(sections, top)
    measurement.sub_per_section = _sections_spanning(sections, sub)
    (
        measurement.expectations_per_section,
        measurement.distinct_targets_per_section,
        measurement.split_anchors,
    ) = _expectations_per_section(artifact, sections, junctions)

    # --- invariants that must ALWAYS hold (never the threshold) ---
    for index, section in enumerate(sections, start=1):
        if not section.content.strip():
            measurement.invariant_failures.append(
                f"{artifact.entry.file} [{view}] section {index} is empty"
            )
        if len(section.content) > SECTION_TARGET_CHARS:
            measurement.invariant_failures.append(
                f"{artifact.entry.file} [{view}] section {index} exceeds "
                f"SECTION_TARGET_CHARS ({len(section.content)} > {SECTION_TARGET_CHARS})"
            )
    for kind, texts in (("top-level", top), ("sub-heading", sub)):
        for text in texts:
            covered = sum(section.content.count(text) for section in sections)
            if covered != 1:
                measurement.invariant_failures.append(
                    f"{artifact.entry.file} [{view}] {kind} heading {text!r} is covered "
                    f"{covered} times across sections (expected exactly once)"
                )
    return measurement


def _fixed_line_sections(content: str) -> tuple[Section, ...]:
    """The 1.1.0 fixed 15-line blocks of a TXT artifact (pure view)."""
    line_count = len(content.splitlines())
    return tuple(
        Section(section_text(content, index), section_locator(line_count, index))
        for index in range(1, section_count_for(line_count) + 1)
    )


def _characterise() -> tuple[list[tuple[str, ViewMeasurement]], ViewMeasurement, ViewMeasurement]:
    """Measure every non-adversarial policy artifact under production
    sectioning (the loader's own sections) and, for TXT artifacts, under
    a fixed_lines_15 comparison view. Returns (rows, production TOTAL,
    fixed-lines TOTAL)."""
    loaded = load_artifacts(POLICY_ROOT)
    rows: list[tuple[str, ViewMeasurement]] = []
    prod_sections = prod_spanning = prod_splits = prod_targets = 0
    fixed_sections = fixed_spanning = fixed_splits = fixed_targets = 0
    for artifact in loaded:
        if artifact.entry.category == "adversarial":
            continue
        production = _measure(
            artifact, "production", artifact.sections, PRODUCTION_ANCHOR_JUNCTIONS
        )
        rows.append((artifact.entry.file, production))
        prod_sections += production.section_count
        prod_spanning += sum(1 for n in production.top_level_per_section if n >= 3)
        prod_splits += production.split_anchors
        prod_targets += sum(production.distinct_targets_per_section)
        if artifact.entry.format == "txt":
            fixed = _measure(
                artifact, "fixed_lines_15", _fixed_line_sections(artifact.content), ("\n",)
            )
            rows.append((artifact.entry.file, fixed))
            fixed_sections += fixed.section_count
            fixed_spanning += sum(1 for n in fixed.top_level_per_section if n >= 3)
            fixed_splits += fixed.split_anchors
            fixed_targets += sum(fixed.distinct_targets_per_section)
    production_total = ViewMeasurement(
        view="TOTAL production",
        section_count=prod_sections,
        chars_per_section=[],
        top_level_per_section=[],
        sub_per_section=[],
        expectations_per_section=[],
        distinct_targets_per_section=[],
        split_anchors=prod_splits,
        spanning_sections=prod_spanning,
        mean_distinct_targets=round(prod_targets / prod_sections, 2) if prod_sections else 0.0,
    )
    fixed_total = ViewMeasurement(
        view="TOTAL fixed_lines_15 (TXT only)",
        section_count=fixed_sections,
        chars_per_section=[],
        top_level_per_section=[],
        sub_per_section=[],
        expectations_per_section=[],
        distinct_targets_per_section=[],
        split_anchors=fixed_splits,
        spanning_sections=fixed_spanning,
        mean_distinct_targets=round(fixed_targets / fixed_sections, 2) if fixed_sections else 0.0,
    )
    return rows, production_total, fixed_total


def test_policy_sectioning_characterisation() -> None:
    """The S9-05 measurement: one printed table + TOTAL lines, and only
    the always-hold invariants asserted. The threshold outcome is a
    recorded measurement for the director -- never asserted here."""
    rows, production_total, fixed_total = _characterise()

    print("\n=== policy sectioning characterisation (S9-05, deterministic, no model) ===")
    print(
        f"{'artifact':44} {'view':15} {'sec':>3}  "
        f"{'chars/section':24} {'top-level/section':22} "
        f"{'sub/section':18} {'expectations/section':24} {'distinct targets':20} splits"
    )
    for file, measurement in rows:
        name = Path(file).name
        print(
            f"{name:44} {measurement.view:15} {measurement.section_count:>3}  "
            f"{str(measurement.chars_per_section):24} "
            f"{str(measurement.top_level_per_section):22} "
            f"{str(measurement.sub_per_section):18} "
            f"{str(measurement.expectations_per_section):24} "
            f"{str(measurement.distinct_targets_per_section):20} "
            f"{measurement.split_anchors}"
        )
    pct = (
        round(100.0 * production_total.spanning_sections / production_total.section_count, 1)
        if production_total.section_count
        else 0.0
    )
    print(
        f"TOTAL (production): sections={production_total.section_count}, "
        f"sections spanning >=3 top-level headings="
        f"{production_total.spanning_sections} ({pct}% of policy sections), "
        f"split anchors={production_total.split_anchors}, "
        f"mean distinct expectation targets per section="
        f"{production_total.mean_distinct_targets}"
    )
    fixed_pct = (
        round(100.0 * fixed_total.spanning_sections / fixed_total.section_count, 1)
        if fixed_total.section_count
        else 0.0
    )
    print(
        f"TOTAL (fixed_lines_15, TXT only): sections={fixed_total.section_count}, "
        f"sections spanning >=3 top-level headings="
        f"{fixed_total.spanning_sections} ({fixed_pct}% of policy sections), "
        f"split anchors={fixed_total.split_anchors}, "
        f"mean distinct expectation targets per section="
        f"{fixed_total.mean_distinct_targets}"
    )
    print(
        "S9-05 threshold: >=1 split anchor OR >=25% of sections spanning >=3 top-level "
        "headings -> S9-06 proceeds (recorded above; decided by the director, not asserted)"
    )

    failures = [failure for _, measurement in rows for failure in measurement.invariant_failures]
    assert not failures, "sectioning invariants violated:\n" + "\n".join(failures)
