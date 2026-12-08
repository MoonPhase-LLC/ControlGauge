"""S9-02: anchor-based ground truth and the sectioning mode.

The anchor contract: an expectation carries EXACTLY ONE of
`section_index` or `anchor` (a verbatim 12-300 char span occurring
exactly once in the artifact's sectioned text). A unique anchor
resolves to the section containing it; an anchor spanning a boundary
resolves to ALL overlapping sections, is satisfied by a candidate on
any of them, and is listed in the report's `split_anchors` (sha256
prefix only -- the anchor TEXT never leaves the loader).

The property-style tests use a stdlib `random.Random` loop with a fixed
seed (Hypothesis is NOT a project dependency and adding one needs owner
approval): deterministic and reproducible, 500 cases per property.

Production-mode seeding runs the REAL parsers (`parse_txt` /
`parse_docx`) on files built IN THE TEST -- the tiny DOCX is a stdlib
`zipfile` archive written inline, no binary fixture in git.
"""

from __future__ import annotations

import hashlib
import io
import json
import random
import shutil
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.models import ArtifactSection
from controlgauge_service.evidence.parsers import Section, parse_docx, parse_txt
from tests.test_mapping_evaluation import (
    _candidate,
    _ground_truth_for,
    mapping_precision_counts,
    mapping_recall_counts,
    retrieval_recall_counts,
)

from .conftest import SeedDataDir
from .mapping_fixtures import (
    ANCHOR_SHA256_PREFIX_CHARS,
    MANIFEST_FILENAME,
    SECTIONING_PRODUCTION,
    MappingDatasetError,
    load_artifacts,
    load_manifest,
    resolve_anchor,
    seed_dataset,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASET_DIR = REPO_ROOT / "evaluation" / "mapping"

P1 = "artifacts/realistic/account-provisioning-procedure.txt"
PROBE = "artifacts/realistic/probe.txt"

MIN_ANCHOR = 12

_WORDS = (
    "alpha",
    "bravo",
    "charlie",
    "delta",
    "echo",
    "foxtrot",
    "golf",
    "hotel",
    "india",
    "juliet",
    "kilo",
    "lima",
)


# --- helpers -----------------------------------------------------------------------


def _refused_artifacts(root: Path, code: str, relative: str) -> None:
    with pytest.raises(MappingDatasetError) as excinfo:
        load_artifacts(root)
    assert str(excinfo.value) == f"{code}: {relative}"


def _refused_manifest(root: Path) -> None:
    with pytest.raises(MappingDatasetError) as excinfo:
        load_manifest(root)
    assert str(excinfo.value) == "dataset_invalid"


def _write_dataset(root: Path, manifest: dict[str, Any], files: dict[str, bytes]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / MANIFEST_FILENAME).write_text(json.dumps(manifest), encoding="utf-8")
    for relative, payload in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)


def _production_manifest(artifact: dict[str, Any]) -> dict[str, Any]:
    return {
        "manifest_version": 1,
        "dataset_version": "0.1.0",
        "sectioning": SECTIONING_PRODUCTION,
        "verified": False,
        "verified_at": None,
        "verified_by": None,
        "artifacts": [artifact],
    }


def _anchored_mapping(anchor: str, control: str = "AC-2") -> dict[str, Any]:
    return {
        "anchor": anchor,
        "control_identifier": control,
        "enhancement_identifier": None,
        "relationship_type": "SUPPORTS",
    }


def _minimal_docx(paragraphs: list[tuple[str, int | None]]) -> bytes:
    """A minimal DOCX the real `parse_docx` accepts: the two entries it
    requires (`[Content_Types].xml`, `word/document.xml`), heading
    paragraphs via `w:pStyle`."""
    body: list[str] = []
    for text, level in paragraphs:
        if level is not None:
            body.append(
                f'<w:p><w:pPr><w:pStyle w:val="Heading{level}"/></w:pPr>'
                f"<w:r><w:t>{text}</w:t></w:r></w:p>"
            )
        else:
            body.append(f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>")
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(body)}</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')
        archive.writestr("word/document.xml", xml)
    return buffer.getvalue()


def _seeded_section_rows(database: Database, artifact_id: str) -> list[ArtifactSection]:
    with database.session() as session:
        return list(
            session.scalars(
                select(ArtifactSection).where(ArtifactSection.artifact_id == artifact_id)
            ).all()
        )


@pytest.fixture(scope="module")
def shipped() -> Any:
    return json.loads((DATASET_DIR / MANIFEST_FILENAME).read_text(encoding="utf-8"))


@pytest.fixture()
def tmp_root(tmp_path: Path) -> Path:
    root = tmp_path / "ds"
    shutil.copytree(DATASET_DIR, root)
    return root


@pytest.fixture
def database(tmp_path: Path, seed_data_dir: SeedDataDir) -> Iterator[Database]:
    db = initialize_database(seed_data_dir(tmp_path / "data"))
    try:
        yield db
    finally:
        db.dispose()


# --- property-style anchor resolution (stdlib random, fixed seed) ------------------


def _random_lines(rng: random.Random, minimum_chars: int) -> list[str]:
    while True:
        lines = [
            " ".join(rng.choice(_WORDS) for _ in range(rng.randint(1, 6)))
            for _ in range(rng.randint(4, 40))
        ]
        if sum(len(line) + 1 for line in lines) >= minimum_chars:
            return lines


def _unique_anchor(rng: random.Random, content: str) -> str:
    """A verbatim 12-300 char span occurring exactly once in `content`
    (deterministic given the rng state; bounded resampling)."""
    for _ in range(200):
        start = rng.randrange(0, max(1, len(content) - MIN_ANCHOR))
        length = rng.randint(MIN_ANCHOR, min(300, len(content) - start))
        anchor = content[start : start + length]
        if content.count(anchor) == 1:
            return anchor
    raise AssertionError("no unique anchor found in 200 tries (rng broken?)")


def test_property_unique_anchor_resolves_to_exactly_the_overlapped_sections() -> None:
    """500 deterministic cases: random text, random HARD-CUT chunk
    boundaries (disjoint exact slices). A unique anchor resolves to
    EXACTLY the sections its character span overlaps -- one section
    (not split) or EVERY section it straddles (split), any N -- and a
    twice-occurring or absent anchor is refused."""
    rng = random.Random(20261208)  # noqa: S311 - deterministic test RNG
    for _case in range(500):
        content = "\n".join(_random_lines(rng, minimum_chars=64))
        cut_count = rng.randint(1, min(6, len(content) - 1))
        cuts = sorted(rng.sample(range(1, len(content)), cut_count))
        bounds = [0, *cuts, len(content)]
        spans = [(a, b) for a, b in zip(bounds, bounds[1:], strict=False) if b > a]
        sections = tuple(
            Section(content[a:b], f"chunk {i}") for i, (a, b) in enumerate(spans, start=1)
        )
        anchor = _unique_anchor(rng, content)
        start = content.index(anchor)
        end = start + len(anchor)
        expected = tuple(i for i, (a, b) in enumerate(spans, start=1) if a < end and start < b)
        resolution = resolve_anchor(anchor, sections, PROBE, junctions=("",))
        assert resolution.section_indices == expected, (content, cuts, anchor)
        assert resolution.split == (len(expected) > 1)

        # A second occurrence (appended inside the last chunk) refuses:
        doubled = sections[:-1] + (Section(sections[-1].content + "\n" + anchor, "extra"),)
        with pytest.raises(MappingDatasetError, match="anchor_not_unique"):
            resolve_anchor(anchor, doubled, PROBE, junctions=("",))
        # ...and an anchor that occurs nowhere is refused.
        with pytest.raises(MappingDatasetError, match="anchor_not_found"):
            resolve_anchor(anchor + "zzzz", sections, PROBE, junctions=("",))


def test_property_line_block_anchors_resolve_exactly() -> None:
    """The fixed_lines_15 shape generalised: chunks are LINE GROUPS at
    random line boundaries, joined with newlines -- the joined text
    reconstructs the artifact byte-for-byte, so a unique anchor resolves
    EXACTLY to the overlapping blocks, any N (the 1.1.0 mode's own
    guarantee)."""
    rng = random.Random(915172)  # noqa: S311 - deterministic test RNG
    for _case in range(500):
        lines = _random_lines(rng, minimum_chars=64)
        content = "\n".join(lines)
        cut_count = rng.randint(1, min(5, len(lines) - 1))
        line_cuts = sorted(rng.sample(range(1, len(lines)), cut_count))
        groups = [0, *line_cuts, len(lines)]
        spans: list[tuple[int, int]] = []
        pos = 0
        for a, b in zip(groups, groups[1:], strict=False):
            block = "\n".join(lines[a:b])
            spans.append((pos, pos + len(block)))
            pos += len(block) + 1
        sections = tuple(
            Section("\n".join(lines[a:b]), f"lines {a + 1}-{b}")
            for a, b in zip(groups, groups[1:], strict=False)
        )
        anchor = _unique_anchor(rng, content)
        start = content.index(anchor)
        end = start + len(anchor)
        expected = tuple(i for i, (a, b) in enumerate(spans, start=1) if a < end and start < b)
        resolution = resolve_anchor(anchor, sections, PROBE, junctions=("\n",))
        assert resolution.section_indices == expected, (content, line_cuts, anchor)
        assert resolution.split == (len(expected) > 1)


# --- production-mode seeding: TXT --------------------------------------------------


def _probe_txt() -> tuple[bytes, str]:
    """Deterministic synthetic probe text: 60 long lines so the real
    `parse_txt` cuts it into several ~4k-char sections. Returns the
    bytes and a unique mid-document anchor."""
    rng = random.Random(424242)  # noqa: S311 - deterministic test RNG
    lines = [
        f"Record {index:02d} " + " ".join(rng.choice(_WORDS) for _ in range(24)) + " status ok"
        for index in range(60)
    ]
    content = "\n".join(lines) + "\n"
    data = content.encode("utf-8")
    parsed = parse_txt(data)
    assert parsed.status == "parsed" and len(parsed.sections) >= 2
    anchor = parsed.sections[1].content[60:140]
    assert MIN_ANCHOR <= len(anchor) <= 300
    assert content.count(anchor) == 1
    return data, anchor


def test_production_txt_seeds_through_the_real_parser(database: Database, tmp_path: Path) -> None:
    data, anchor = _probe_txt()
    parsed = parse_txt(data)
    root = tmp_path / "ds"
    _write_dataset(
        root,
        _production_manifest(
            {
                "file": PROBE,
                "format": "txt",
                "category": "realistic",
                "scenarios": [1],
                "rationale": "S9-02 production-sectioning probe (synthetic)",
                "expected_mappings": [_anchored_mapping(anchor)],
                "expected_absent": [],
            }
        ),
        {PROBE: data},
    )
    loaded = load_artifacts(root)
    assert len(loaded) == 1
    artifact = loaded[0]
    assert artifact.sectioning == SECTIONING_PRODUCTION
    assert artifact.split_anchors == ()
    # The loader's sections ARE the parser's: content and locator both.
    assert artifact.sections == tuple(parsed.sections)
    seeded = seed_dataset(database, loaded)
    rows = _seeded_section_rows(database, "s8map-a01")
    assert [row.content for row in rows] == [s.content for s in parsed.sections]
    assert [row.locator for row in rows] == [s.locator for s in parsed.sections]
    # The anchored ground truth resolves to the parser section that
    # contains it -- within this artifact only.
    truth = _ground_truth_for(seeded)["s8map-a01"]
    expected_index = next(
        i for i, section in enumerate(parsed.sections, 1) if anchor in section.content
    )
    assert len(truth.expected) == 1
    assert truth.expected[0].section_index == expected_index
    assert truth.expected[0].extra_section_indices == ()


# --- production-mode seeding: minimal DOCX built in the test -----------------------


def test_production_docx_seeds_through_the_real_parser(database: Database, tmp_path: Path) -> None:
    data = _minimal_docx(
        [
            ("Access Control Policy", 1),
            ("Access shall be granted on a least-privilege basis for all staff accounts.", None),
            ("Accounts are reviewed every quarter by the system owner.", None),
            ("Audit and Accountability", 1),
            ("Audit records are retained for ninety days and reviewed weekly.", None),
        ]
    )
    parsed = parse_docx(data)
    assert parsed.status == "parsed" and parsed.sections
    anchor = "least-privilege basis for all staff"
    assert anchor in parsed.sections[0].content
    root = tmp_path / "ds"
    _write_dataset(
        root,
        _production_manifest(
            {
                "file": "artifacts/realistic/probe.docx",
                "format": "docx",
                "category": "realistic",
                "scenarios": [1],
                "rationale": "S9-02 production-sectioning probe (synthetic docx)",
                "expected_mappings": [_anchored_mapping(anchor)],
                "expected_absent": [],
            }
        ),
        {"artifacts/realistic/probe.docx": data},
    )
    loaded = load_artifacts(root)
    artifact = loaded[0]
    assert artifact.sections == tuple(parsed.sections)
    seeded = seed_dataset(database, loaded)
    rows = _seeded_section_rows(database, "s8map-a01")
    assert [row.content for row in rows] == [s.content for s in parsed.sections]
    assert [row.locator for row in rows] == [s.locator for s in parsed.sections]
    truth = _ground_truth_for(seeded)["s8map-a01"]
    assert truth.expected[0].section_index == 1
    assert truth.expected[0].extra_section_indices == ()


# --- split anchors: reported, satisfiable from either section ----------------------


def test_split_anchor_is_reported_and_satisfiable_from_either_section(
    tmp_root: Path, shipped: Any, database: Database
) -> None:
    """An anchor straddling the section-1/section-2 line boundary of the
    15-line convention: the loader records it in `split_anchors` (sha256
    PREFIX, never the text), and the resolved expectation keeps BOTH
    sections -- one recall denominator unit satisfied by a candidate on
    either side."""
    target = next(e for e in shipped["artifacts"] if e["file"] == P1)
    target["expected_mappings"] = []
    target["expected_absent"] = []
    path = tmp_root / P1
    content = path.read_text(encoding="utf-8")
    lines = content.splitlines()
    # Give the 15/16 boundary distinctive non-empty text on both sides
    # (the shipped artifact parks blank separator lines there).
    lines[14] = "block one tail marker zulu"
    lines[15] = "head marker yankee opens block two"
    boundary_anchor = lines[14][-8:] + "\n" + lines[15][:8]
    assert MIN_ANCHOR <= len(boundary_anchor) <= 300
    mutated = "\n".join(lines) + "\n"
    assert mutated.count(boundary_anchor) == 1
    path.write_text(mutated, encoding="utf-8")
    target["expected_mappings"] = [_anchored_mapping(boundary_anchor)]
    (tmp_root / MANIFEST_FILENAME).write_text(json.dumps(shipped), encoding="utf-8")

    loaded = load_artifacts(tmp_root)
    artifact = next(a for a in loaded if a.entry.file == P1)
    prefix = hashlib.sha256(boundary_anchor.encode("utf-8")).hexdigest()
    assert artifact.split_anchors == ((prefix[:ANCHOR_SHA256_PREFIX_CHARS], (1, 2)),)

    seeded = seed_dataset(database, loaded)
    truth = _ground_truth_for(seeded)
    row = truth["s8map-a01"].expected[0]
    assert (row.section_index, row.extra_section_indices) == (1, (2,))

    # One expectation, satisfied by a candidate on EITHER overlapping
    # section -- and by neither a section-3 citation nor an empty run.
    assert mapping_recall_counts(
        (_candidate("c1", (1,), "AC-2", None, "SUPPORTS"),), truth["s8map-a01"]
    ) == (1, 1)
    assert mapping_recall_counts(
        (_candidate("c2", (2,), "AC-2", None, "SUPPORTS"),), truth["s8map-a01"]
    ) == (1, 1)
    assert mapping_recall_counts(
        (_candidate("c3", (3,), "AC-2", None, "SUPPORTS"),), truth["s8map-a01"]
    ) == (0, 1)
    assert mapping_precision_counts(
        (_candidate("c2", (2,), "AC-2", None, "SUPPORTS"),), truth["s8map-a01"]
    ) == (1, 1)
    assert retrieval_recall_counts((), truth["s8map-a01"]) == (0, 1)


# --- loader errors -----------------------------------------------------------------


def _entry_with_mapping(mapping: dict[str, Any]) -> dict[str, Any]:
    return {
        "file": PROBE,
        "format": "txt",
        "category": "realistic",
        "scenarios": [1],
        "rationale": "loader-error probe",
        "expected_mappings": [mapping],
        "expected_absent": [],
    }


def test_expectation_with_both_section_index_and_anchor_is_refused(tmp_path: Path) -> None:
    mapping = _anchored_mapping("x" * 20)
    mapping["section_index"] = 1
    mapping["section_locator"] = "lines 1-15"
    root = tmp_path / "ds"
    _write_dataset(
        root, _production_manifest(_entry_with_mapping(mapping)), {PROBE: b"line\n" * 40}
    )
    _refused_manifest(root)


def test_expectation_with_neither_section_index_nor_anchor_is_refused(tmp_path: Path) -> None:
    mapping = {
        "control_identifier": "AC-2",
        "enhancement_identifier": None,
        "relationship_type": "SUPPORTS",
    }
    root = tmp_path / "ds"
    _write_dataset(
        root, _production_manifest(_entry_with_mapping(mapping)), {PROBE: b"line\n" * 40}
    )
    _refused_manifest(root)


def test_anchored_mapping_with_authored_locator_is_refused(tmp_path: Path) -> None:
    mapping = _anchored_mapping("x" * 20)
    mapping["section_locator"] = "lines 1-15"
    root = tmp_path / "ds"
    _write_dataset(
        root, _production_manifest(_entry_with_mapping(mapping)), {PROBE: b"line\n" * 40}
    )
    _refused_manifest(root)


def test_anchor_length_bounds_are_refused(tmp_path: Path) -> None:
    for bad in ("x" * 11, "x" * 301):
        root = tmp_path / "ds"
        _write_dataset(
            root,
            _production_manifest(_entry_with_mapping(_anchored_mapping(bad))),
            {PROBE: b"line\n" * 40},
        )
        _refused_manifest(root)


def test_section_index_expectation_under_production_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "ds"
    _write_dataset(
        root,
        _production_manifest(
            _entry_with_mapping(
                {
                    "section_index": 1,
                    "section_locator": "lines 1-15",
                    "control_identifier": "AC-2",
                    "enhancement_identifier": None,
                    "relationship_type": "SUPPORTS",
                }
            )
        ),
        {PROBE: b"line\n" * 40},
    )
    _refused_artifacts(root, "section_index_in_production_mode", PROBE)


def test_duplicate_anchor_text_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "ds"
    entry = _entry_with_mapping(_anchored_mapping("x" * 20))
    entry["expected_absent"] = [{"anchor": "x" * 20, "control_identifier": "AU-11"}]
    _write_dataset(root, _production_manifest(entry), {PROBE: b"line\n" * 40})
    _refused_artifacts(root, "anchor_duplicate", PROBE)


def test_anchor_not_found_and_not_unique_are_refused(tmp_path: Path) -> None:
    text = "\n".join(f"unique sentence number {i:02d} ends here" for i in range(40)) + "\n"
    root = tmp_path / "ds"
    _write_dataset(
        root,
        _production_manifest(_entry_with_mapping(_anchored_mapping("absent anchor text!" * 2))),
        {PROBE: text.encode("utf-8")},
    )
    _refused_artifacts(root, "anchor_not_found", PROBE)

    duplicated = text + "unique sentence number 00 ends here\n"
    root = tmp_path / "ds2"
    _write_dataset(
        root,
        _production_manifest(
            _entry_with_mapping(_anchored_mapping("unique sentence number 00 ends"))
        ),
        {PROBE: duplicated.encode("utf-8")},
    )
    _refused_artifacts(root, "anchor_not_unique", PROBE)


def test_production_mode_refuses_an_unparseable_artifact(tmp_path: Path) -> None:
    """A production artifact whose real parse is not cleanly `parsed`
    (here: whitespace-only, the parser returns `empty`) refuses the
    dataset rather than seeding a truncated sectioning."""
    root = tmp_path / "ds"
    _write_dataset(
        root,
        _production_manifest(_entry_with_mapping(_anchored_mapping("x" * 20))),
        {PROBE: ("   \n" * 40).encode("utf-8")},
    )
    _refused_artifacts(root, "production_parse_failed", PROBE)


# --- frozen 1.1.0 manifest ---------------------------------------------------------


def test_frozen_manifest_defaults_to_fixed_lines_and_loads_unchanged() -> None:
    manifest = load_manifest()
    assert manifest.sectioning == "fixed_lines_15"
    loaded = load_artifacts()
    assert all(artifact.split_anchors == () for artifact in loaded)
    assert all(artifact.sectioning == "fixed_lines_15" for artifact in loaded)
