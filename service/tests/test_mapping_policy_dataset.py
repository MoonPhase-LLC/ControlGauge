"""S9-03: the policy DRAFT evaluation dataset (`evaluation/mapping-policy/`).

The dataset is DRAFT (`verified:false`, no provenance pair) for owner
verification at gates G1/G2 (S9_SPEC section 3): the labels follow the
ratified relationship definitions plus the PROVISIONAL PD-033 policy
rule, and every PD-033-dependent label carries `"semantics": "PD-033"`
so the owner can re-label in bulk. These tests are the structural guard:
strict loading under production sectioning, every anchor resolving
within its own artifact, every target resolving against the real
imported catalog, the adversarial shape, the draft flags, and the
rationale/tag discipline. The scored runner does NOT consume this
dataset until the owner flips it (S9-08).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from controlgauge_service.db import Database, initialize_database
from controlgauge_service.evidence.parsers import parse_docx, parse_txt

from .conftest import SeedDataDir
from .mapping_fixtures import (
    MappingDatasetManifest,
    load_artifacts,
    load_manifest,
    resolve_anchor,
    resolve_ground_truth,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_ROOT = REPO_ROOT / "evaluation" / "mapping-policy"
FROZEN_ROOT = REPO_ROOT / "evaluation" / "mapping"

#: Dev-model substrings that must never appear in the synthetic policy
#: tree (the PD-028 provenance discipline, applied to the new dataset).
FORBIDDEN_SUBSTRINGS = ("qwen", "llama", "gguf", "nomic", "b12480")

#: The family Policy-and-Procedures controls: a SUPPORTS row on one of
#: them is the PD-033 pattern and must carry the semantics tag.
FAMILY_POLICY_CONTROLS = ("AC-1", "AU-1", "IA-1", "CM-1", "IR-1")


@pytest.fixture(scope="module")
def manifest() -> MappingDatasetManifest:
    return load_manifest(POLICY_ROOT)


@pytest.fixture(scope="module")
def loaded() -> tuple[Any, ...]:
    return load_artifacts(POLICY_ROOT)


@pytest.fixture
def database(tmp_path: Path, seed_data_dir: SeedDataDir) -> Iterator[Database]:
    db = initialize_database(seed_data_dir(tmp_path / "data"))
    try:
        yield db
    finally:
        db.dispose()


# --- strict load and draft flags ----------------------------------------------------


def test_policy_dataset_loads_strictly(manifest: MappingDatasetManifest) -> None:
    assert manifest.manifest_version == 1
    assert manifest.dataset_version == "0.1.0-draft"
    assert manifest.sectioning == "production"
    assert manifest.verified is False
    assert manifest.verified_at is None
    assert manifest.verified_by is None
    assert len(manifest.artifacts) == 7


def test_frozen_dataset_still_loads_unchanged() -> None:
    """The optional expectation fields (rationale/semantics) and the DOCX
    source builder are additive: the frozen 1.1.0 manifest and tree load
    exactly as before."""
    manifest = load_manifest(FROZEN_ROOT)
    assert manifest.dataset_version == "1.1.0"
    assert manifest.verified is True
    assert load_artifacts(FROZEN_ROOT)


def test_draft_flags_on_every_artifact(manifest: MappingDatasetManifest) -> None:
    for entry in manifest.artifacts:
        assert (
            entry.expected_mappings
            or entry.expected_absent
            or (entry.unadjudicated)
            or entry.category == "adversarial"
        ), entry.file


# --- anchors and production sectioning ---------------------------------------------


def test_every_expectation_is_anchor_based(loaded: tuple[Any, ...]) -> None:
    for artifact in loaded:
        rows = (
            *artifact.entry.expected_mappings,
            *artifact.entry.expected_absent,
            *artifact.entry.unadjudicated,
        )
        for row in rows:
            assert row.section_index is None, (artifact.entry.file, row)
            assert row.anchor is not None, (artifact.entry.file, row)
            assert 12 <= len(row.anchor) <= 300


def test_production_sections_match_the_real_parsers(loaded: tuple[Any, ...]) -> None:
    for artifact in loaded:
        if artifact.entry.format == "txt":
            parsed = parse_txt(artifact.data)
        else:
            parsed = parse_docx(artifact.data)
        assert parsed.status == "parsed", artifact.entry.file
        assert artifact.sections == tuple(parsed.sections), artifact.entry.file


def test_docx_is_built_from_the_checked_in_json_source(loaded: tuple[Any, ...]) -> None:
    docx = next(a for a in loaded if a.entry.format == "docx")
    declared = POLICY_ROOT / docx.entry.file
    source = POLICY_ROOT / (docx.entry.file + ".json")
    # No binary in git; the JSON source is what ships.
    assert not declared.exists(), "the DOCX bytes must never be checked in"
    assert source.is_file()
    payload = json.loads(source.read_text(encoding="utf-8"))
    from tests.mapping_fixtures import _build_docx

    built = _build_docx([(p["text"], p["heading_level"]) for p in payload["paragraphs"]])
    assert built == docx.data, "the build must be deterministic"
    parsed = parse_docx(built)
    assert parsed.status == "parsed"
    assert docx.sections == tuple(parsed.sections)
    # Heading-aware sectioning is actually exercised: the parsed
    # locators carry the heading path.
    assert any(">" in section.locator for section in docx.sections)


def test_no_split_anchors_in_the_draft_dataset(loaded: tuple[Any, ...]) -> None:
    """Every anchor in the DRAFT policy dataset resolves to a single
    section (S9-03b A1: anchors must identify real evidence statements,
    not boundary-straddling fragments). Split-anchor behaviour itself is
    covered by the S9-02 resolver and loader tests."""
    for artifact in loaded:
        assert artifact.split_anchors == (), artifact.entry.file
        rows = (
            *artifact.entry.expected_mappings,
            *artifact.entry.expected_absent,
            *artifact.entry.unadjudicated,
        )
        for row in rows:
            resolution = resolve_anchor(
                row.anchor,
                artifact.sections,
                artifact.entry.file,
                junctions=("\n", "\n\n", " "),
            )
            assert resolution.split is False, (artifact.entry.file, row.anchor)
            assert len(resolution.section_indices) == 1, (artifact.entry.file, row.anchor)


def test_anchors_start_and_end_on_word_boundaries_and_carry_three_words(
    loaded: tuple[Any, ...],
) -> None:
    """S9-03b A1, dataset-wide: an anchor identifies a real evidence
    statement, so it must start and end on a word boundary within its
    section text (never a mid-token fragment) and span at least three
    words."""
    import re

    word = re.compile(r"\w", re.ASCII)
    for artifact in loaded:
        rows = (
            *artifact.entry.expected_mappings,
            *artifact.entry.expected_absent,
            *artifact.entry.unadjudicated,
        )
        if not rows:  # the adversarial fixture carries no ground truth
            continue
        for row in rows:
            assert len(row.anchor.split()) >= 3, (artifact.entry.file, row.anchor)
            contained = [section for section in artifact.sections if row.anchor in section.content]
            assert len(contained) == 1, (artifact.entry.file, row.anchor)
            text = contained[0].content
            start = text.index(row.anchor)
            end = start + len(row.anchor)
            before = text[start - 1] if start > 0 else " "
            after = text[end] if end < len(text) else " "
            assert not word.match(before), (artifact.entry.file, row.anchor, before)
            assert not word.match(after), (artifact.entry.file, row.anchor, after)


def test_dual_polarity_spans_two_production_sections(loaded: tuple[Any, ...]) -> None:
    """The IA policy's CONFLICTS_WITH row and its IA-5(1) REFERENCES row
    are the S8-11 SC-1 dual-polarity case: expressible ONLY because the
    requirement and the exception resolve to different production
    sections. This pins that structural fact."""
    artifact = next(
        a for a in loaded if a.entry.file.endswith("identification-authentication-policy.txt")
    )
    conflicts = [
        m for m in artifact.entry.expected_mappings if m.relationship_type == "CONFLICTS_WITH"
    ]
    references = [
        m
        for m in artifact.entry.expected_mappings
        if m.relationship_type == "REFERENCES" and m.control_identifier == "IA-5(1)"
    ]
    assert len(conflicts) == 1 and len(references) == 1

    def _sections(anchor: str) -> tuple[int, ...]:
        return resolve_anchor(
            anchor, artifact.sections, artifact.entry.file, junctions=("\n", "\n\n", " ")
        ).section_indices

    assert set(_sections(conflicts[0].anchor)).isdisjoint(_sections(references[0].anchor))


def test_tbd_placeholder_paragraphs_carry_no_expectations(loaded: tuple[Any, ...]) -> None:
    """The incident-response DRAFT's placeholder paragraphs must stay
    expectation-free: the evaluation should abstain there. Every
    expectation anchors in a paragraph (the anchor's line plus its
    continuation line) that contains no TBD marker, while the document
    as a whole still carries TBD placeholders."""
    artifact = next(
        a for a in loaded if a.entry.file.endswith("incident-response-policy-draft.txt")
    )
    rows = (
        *artifact.entry.expected_mappings,
        *artifact.entry.expected_absent,
        *artifact.entry.unadjudicated,
    )
    assert len(rows) == 4, "two substantive labels plus two unadjudicated pairs"
    lines: list[str] = artifact.data.decode("utf-8").split("\n")
    content = artifact.data.decode("utf-8")
    assert "[TBD]" in content, "the draft must still carry its placeholders"

    def _paragraph(anchor: str) -> str:
        hits = [i for i, line in enumerate(lines) if anchor in line]
        assert len(hits) == 1, (artifact.entry.file, anchor)
        i = hits[0]
        return lines[i] + "\n" + (lines[i + 1] if i + 1 < len(lines) else "")

    # The two LABELED rows anchor in substantive paragraphs with no TBD.
    for mapping in artifact.entry.expected_mappings:
        assert "[TBD]" not in _paragraph(mapping.anchor), (artifact.entry.file, mapping.anchor)
    # The unadjudicated pair is unadjudicated BECAUSE the paragraph
    # defers to a placeholder: the honest declination is pinned here.
    unadj_paragraphs = [_paragraph(item.anchor) for item in artifact.entry.unadjudicated]
    assert any("[TBD]" in paragraph for paragraph in unadj_paragraphs)


# --- catalog resolution -------------------------------------------------------------


def test_every_target_resolves_in_the_pinned_catalog(
    database: Database, loaded: tuple[Any, ...]
) -> None:
    resolved = resolve_ground_truth(database, loaded)
    assert resolved, "every policy-dataset target resolves against the real release"
    targets = set()
    for artifact in loaded:
        for mapping in artifact.entry.expected_mappings:
            targets.add(mapping.control_identifier)
            if mapping.enhancement_identifier is not None:
                targets.add(mapping.enhancement_identifier)
        for absent in artifact.entry.expected_absent:
            targets.add(absent.control_identifier)
        for item in artifact.entry.unadjudicated:
            targets.add(item.control_identifier)
    assert targets <= set(resolved)


# --- rationale and PD-033 tag discipline -------------------------------------------


def test_no_expectation_without_rationale(loaded: tuple[Any, ...]) -> None:
    for artifact in loaded:
        rows = (
            *artifact.entry.expected_mappings,
            *artifact.entry.expected_absent,
            *artifact.entry.unadjudicated,
        )
        for row in rows:
            assert row.rationale is not None, (artifact.entry.file, row)
            assert 1 <= len(row.rationale) <= 500, (artifact.entry.file, row)


def test_semantics_tags_are_pd033_and_always_carry_rationale(
    loaded: tuple[Any, ...],
) -> None:
    for artifact in loaded:
        rows = (
            *artifact.entry.expected_mappings,
            *artifact.entry.expected_absent,
            *artifact.entry.unadjudicated,
        )
        for row in rows:
            if row.semantics is not None:
                assert row.semantics == "PD-033", (artifact.entry.file, row)
                assert row.rationale is not None, (artifact.entry.file, row)


def test_pd033_pattern_rows_are_tagged(loaded: tuple[Any, ...]) -> None:
    """Every SUPPORTS row on a family Policy-and-Procedures control is
    the PD-033 pattern and must carry the tag; the CONFLICTS_WITH row
    from the exception clause must too. Untagged rows exist by design
    (the ratified-definition REFERENCES citations and the unadjudicated
    pairs), so the tagged set is neither empty nor everything."""
    tagged = 0
    untagged = 0
    for artifact in loaded:
        for mapping in artifact.entry.expected_mappings:
            is_pd033_shape = (
                mapping.relationship_type in ("SUPPORTS", "CONFLICTS_WITH")
                or mapping.control_identifier in FAMILY_POLICY_CONTROLS
            )
            if mapping.relationship_type == "SUPPORTS" and (
                mapping.control_identifier in FAMILY_POLICY_CONTROLS
            ):
                assert mapping.semantics == "PD-033", (artifact.entry.file, mapping)
                tagged += 1
            elif mapping.relationship_type == "CONFLICTS_WITH":
                assert mapping.semantics == "PD-033", (artifact.entry.file, mapping)
                tagged += 1
            elif is_pd033_shape:
                # REFERENCES rows on the family policy controls are
                # ratified-definition citations in this dataset (the
                # program policy) and are deliberately untagged.
                untagged += 1
    assert tagged >= 8, "the PD-033 pattern must be present and tagged"
    assert untagged >= 1, "the ratified-definition rows stay untagged"


def test_absences_and_unadjudicated_exist(loaded: tuple[Any, ...]) -> None:
    absents = sum(len(a.entry.expected_absent) for a in loaded)
    unadjudicated = sum(len(a.entry.unadjudicated) for a in loaded)
    assert absents >= 3, "tempting-but-wrong targets must be encoded"
    assert unadjudicated >= 2, "genuinely ambiguous pairs must be declined, not guessed"


# --- synthetic provenance -----------------------------------------------------------


def test_no_dev_model_substrings_in_the_policy_tree() -> None:
    for path in sorted(POLICY_ROOT.rglob("*")):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8").lower()
        for needle in FORBIDDEN_SUBSTRINGS:
            assert needle not in text, f"{needle} in {path.name}"


def test_synthetic_provenance_only(loaded: tuple[Any, ...]) -> None:
    """Synthetic-only discipline, over the text the pipeline actually
    sees: the only domains in any artifact's parsed content are
    example.com/example.org, and no real-organisation marker appears."""
    import re

    domain = re.compile(r"(?:[a-z0-9-]+\.)+[a-z]{2,}")
    for artifact in loaded:
        text = "\n".join(section.content for section in artifact.sections).lower()
        for hit in domain.findall(text):
            assert hit in ("example.com", "example.org"), f"{hit} in {artifact.entry.file}"
        for banned in ("acme", "contoso", "example corp"):
            assert banned not in text, f"{banned} in {artifact.entry.file}"
