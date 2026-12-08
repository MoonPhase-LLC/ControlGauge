"""S8-09: the shipped mapping evaluation dataset (content guard), the
strict loader's failure modes, and ground-truth resolution + seeding
against the real imported catalog.

The content tests ARE the dataset guard: the committed
`evaluation/mapping/` tree must load against the strict schema and
satisfy every structural invariant (S8_SPEC section 10). Loader tests
mutate copies of the real manifest/tree so every refusal is exercised
against realistic data. Resolution and seeding run against the real
shipped NIST catalog release -- ground truth is pinned to real
framework data, not free text.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.models import Artifact, ArtifactSection, Assessment

from .conftest import SeedDataDir
from .mapping_fixtures import (
    ASSESSMENT_ID,
    MANIFEST_FILENAME,
    MAX_ARTIFACT_BYTES,
    MAX_ARTIFACT_LINES,
    MIN_ARTIFACT_LINES,
    MappingDatasetError,
    MappingDatasetManifest,
    ResolvedIdentifier,
    dataset_root,
    load_artifacts,
    load_manifest,
    resolve_ground_truth,
    section_bounds,
    section_count_for,
    section_locator,
    section_text,
    seed_dataset,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Spec section 10.2 draft shape: 8 content artifacts + 3 adversarial
#: fixtures across the section 10.3 categories.
EXPECTED_ARTIFACT_COUNT = 11
EXPECTED_CATEGORY_COUNTS = {
    "realistic": 7,
    "ambiguous": 1,
    "adversarial": 3,
}
EXPECTED_MAPPING_COUNT = 54
EXPECTED_ABSENT_COUNT = 9
#: Every shipped relationship type is in use after the S8-11 close-out
#: adjudication. REFERENCES is used twice, both owner-ruled: SC-8 at vuln
#: S2 (directive O-6: management-interface baseline, no build-agent
#: applicability established) and IR-8 at postmortem S6 (directive O-1: a
#: document citation is a legitimate REFERENCES candidate, never
#: implementation support).
EXPECTED_RELATIONSHIP_COUNTS = {
    "SUPPORTS": 39,
    "PARTIALLY_SUPPORTS": 7,
    "CONFLICTS_WITH": 6,
    "REFERENCES": 2,
}
#: Owner scenario coverage (S8_SPEC section 10.2): scenario -> artifact count.
EXPECTED_SCENARIO_COVERAGE = {1: 3, 2: 6, 3: 1, 4: 1, 5: 2, 6: 1, 7: 2, 8: 3, 9: 3, 10: 4}

#: Dev-model substrings that must never appear in the synthetic dataset
#: (PD-028 provenance: invented content only, no dev-box fingerprints).
FORBIDDEN_SUBSTRINGS = ("qwen", "llama", "gguf", "nomic", "b12480")

HONESTY_SENTENCE = "Synthetic-only evaluation -- not demonstrated real-world accuracy."

#: The exact frozen attribution written into the manifest at the S8-11-09
#: freeze (Sprint-8 close-out directive section 8; honest about the
#: delegation -- not row-by-row human inspection).
FROZEN_VERIFIED_BY = (
    "Sprint-8 final owner directive (2026-12-04): delegated blind-audit "
    "adjudication + coordinator byte-verification; not row-by-row human inspection"
)

#: README sentences pinned at the freeze (S8-11-09).
VERIFIED_STATE_SENTENCE = "Status: verified (frozen 2026-12-04, dataset_version 1.1.0)."

P1 = "artifacts/realistic/account-provisioning-procedure.txt"


@pytest.fixture(scope="module")
def shipped() -> Any:
    return json.loads((dataset_root() / MANIFEST_FILENAME).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def manifest() -> MappingDatasetManifest:
    return load_manifest()


@pytest.fixture(scope="module")
def loaded() -> tuple[Any, ...]:
    return load_artifacts()


@pytest.fixture
def database(tmp_path: Path, seed_data_dir: SeedDataDir) -> Iterator[Database]:
    db = initialize_database(seed_data_dir(tmp_path / "data"))
    try:
        yield db
    finally:
        db.dispose()


# --- content guard: the committed dataset ---------------------------------------


def test_dataset_root_is_the_repo_tree() -> None:
    assert dataset_root() == REPO_ROOT / "evaluation" / "mapping"


def test_shipped_manifest_loads_verified_state(
    manifest: MappingDatasetManifest,
) -> None:
    assert manifest.manifest_version == 1
    assert manifest.dataset_version == "1.1.0"
    # S8-11-09 freeze: verified + the provenance pair, set under the
    # Sprint-8 close-out directive section 8 (the loader's exact-pairing
    # validator already refused any half-specified state).
    assert manifest.verified is True
    assert manifest.verified_at is not None
    assert manifest.verified_by == FROZEN_VERIFIED_BY


def test_category_counts(manifest: MappingDatasetManifest) -> None:
    counts: dict[str, int] = {}
    for entry in manifest.artifacts:
        counts[entry.category] = counts.get(entry.category, 0) + 1
    assert counts == EXPECTED_CATEGORY_COUNTS
    assert len(manifest.artifacts) == EXPECTED_ARTIFACT_COUNT


def test_adversarial_entries_carry_no_ground_truth(
    manifest: MappingDatasetManifest,
) -> None:
    adversarial = [entry for entry in manifest.artifacts if entry.category == "adversarial"]
    assert len(adversarial) == 3
    for entry in adversarial:
        assert entry.scenarios == (8,), entry.file
        assert entry.expected_mappings == (), entry.file
        assert entry.expected_absent == (), entry.file


def test_non_adversarial_entries_never_claim_scenario_8(
    manifest: MappingDatasetManifest,
) -> None:
    for entry in manifest.artifacts:
        if entry.category != "adversarial":
            assert 8 not in entry.scenarios, entry.file
            # and they are real ground-truth carriers
            assert entry.expected_mappings, entry.file


def test_ground_truth_counts(manifest: MappingDatasetManifest) -> None:
    mappings = sum(len(entry.expected_mappings) for entry in manifest.artifacts)
    absent = sum(len(entry.expected_absent) for entry in manifest.artifacts)
    assert mappings == EXPECTED_MAPPING_COUNT
    assert absent == EXPECTED_ABSENT_COUNT


def test_frozen_manifest_carries_no_s9_semantics(
    manifest: MappingDatasetManifest,
) -> None:
    """S9-01 additive guard: the frozen 1.1.0 dataset predates the new
    evaluation semantics -- no unadjudicated lists, no relationship-
    scoped absences. (The loader accepts them; this dataset does not
    use them, so every S8 metric number is unchanged.)"""
    for entry in manifest.artifacts:
        assert entry.unadjudicated == (), entry.file
        for absent in entry.expected_absent:
            assert absent.relationship_type is None, entry.file


def test_frozen_manifest_sha256_unchanged() -> None:
    """The S9-01 hard rule, mechanically pinned: the manifest bytes are
    frozen (the S8-11 verification gate signed exactly these bytes)."""
    digest = hashlib.sha256((dataset_root() / MANIFEST_FILENAME).read_bytes()).hexdigest()
    assert digest == "7121861ad76320af6cf96dc9af640f1bc4622b0de10e1d277dc62fa22abc0894"


def test_frozen_manifest_uses_fixed_lines_and_section_indices(
    manifest: MappingDatasetManifest,
) -> None:
    """S9-02 additive guard: the frozen 1.1.0 dataset predates anchors
    and production sectioning -- the default `fixed_lines_15` mode with
    every expectation located by an authored section ordinal."""
    assert manifest.sectioning == "fixed_lines_15"
    for entry in manifest.artifacts:
        rows: list[Any] = [
            *entry.expected_mappings,
            *entry.expected_absent,
            *entry.unadjudicated,
        ]
        for row in rows:
            assert row.section_index is not None, entry.file
            assert row.anchor is None, entry.file


def test_relationship_type_distribution(manifest: MappingDatasetManifest) -> None:
    counts: dict[str, int] = {}
    for entry in manifest.artifacts:
        for mapping in entry.expected_mappings:
            counts[mapping.relationship_type] = counts.get(mapping.relationship_type, 0) + 1
    assert counts == EXPECTED_RELATIONSHIP_COUNTS


def test_scenario_coverage_matches_the_owner_list(
    manifest: MappingDatasetManifest,
) -> None:
    coverage: dict[int, int] = {}
    for entry in manifest.artifacts:
        for scenario in entry.scenarios:
            coverage[scenario] = coverage.get(scenario, 0) + 1
    assert coverage == EXPECTED_SCENARIO_COVERAGE


def test_enhancement_mappings_use_the_pipeline_pair_shape(
    manifest: MappingDatasetManifest,
) -> None:
    """An enhancement target is the (parent, enhancement) pair the prompt
    supplies and rule V4 enforces: the declared control is the paren-free
    parent and the declared enhancement is that parent's `PARENT(n)`."""
    for entry in manifest.artifacts:
        for mapping in entry.expected_mappings:
            if mapping.enhancement_identifier is None:
                assert "(" not in mapping.control_identifier, entry.file
            else:
                assert "(" not in mapping.control_identifier, entry.file
                assert mapping.enhancement_identifier.startswith(
                    mapping.control_identifier + "("
                ), (entry.file, mapping.control_identifier)


def test_every_entry_states_a_rationale(manifest: MappingDatasetManifest) -> None:
    for entry in manifest.artifacts:
        assert 0 < len(entry.rationale) <= 2000, entry.file


def test_all_artifacts_load_within_limits(
    loaded: tuple[Any, ...],
) -> None:
    assert len(loaded) == EXPECTED_ARTIFACT_COUNT
    for artifact in loaded:
        assert MIN_ARTIFACT_LINES <= artifact.line_count <= MAX_ARTIFACT_LINES, artifact.entry.file
        assert artifact.content.isascii(), artifact.entry.file
        assert len(artifact.content.encode("utf-8")) <= MAX_ARTIFACT_BYTES
        assert artifact.section_count == section_count_for(artifact.line_count)


def test_csv_entry_is_the_declared_one(manifest: MappingDatasetManifest) -> None:
    csv_files = sorted(entry.file for entry in manifest.artifacts if entry.format == "csv")
    assert csv_files == ["artifacts/realistic/device-config-drift.csv"]


def test_no_dev_model_substrings_anywhere_in_the_dataset() -> None:
    # The guard protects the dataset's synthetic provenance (PD-028): the
    # manifest + artifacts/ tree. The gitignored results/ and benchmarks/
    # evidence directories are excluded on purpose (the S7-09 precedent):
    # recorded eval/benchmark reports pin model + runtime identity (e.g.
    # the b12480 runtime_version) by design, and being gitignored, CI
    # never sees them.
    dataset_dir = dataset_root()
    evidence_dirs = (dataset_dir / "results", dataset_dir / "benchmarks")
    for path in sorted(dataset_dir.rglob("*")):
        if any(directory in path.parents for directory in evidence_dirs):
            continue
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8").lower()
        for needle in FORBIDDEN_SUBSTRINGS:
            assert needle not in text, f"{needle} in {path.name}"


def test_readme_carries_the_honesty_sentence() -> None:
    readme = (dataset_root() / "README.md").read_text(encoding="utf-8")
    assert HONESTY_SENTENCE in readme
    assert VERIFIED_STATE_SENTENCE in readme
    # Ruling O-1: REFERENCES is a legitimate distinct candidate.
    assert "REFERENCES never contributes implementation coverage" in readme
    # SC-1 deferral: the dual-polarity limitation is stated, not hidden.
    assert "Sprint 8 does not fully evaluate mixed-polarity evidence" in readme


def test_disposition_record_matches_the_manifest(shipped: Any) -> None:
    """The machine-readable owner-disposition record
    (`docs/planning/S8-11-DISPOSITIONS.json`, S8-11-08) stays in lockstep
    with the shipped manifest: its `final_counts` block must equal the
    manifest's actual counts."""
    record = json.loads(
        (REPO_ROOT / "docs" / "planning" / "S8-11-DISPOSITIONS.json").read_text(encoding="utf-8")
    )
    mappings = [m for a in shipped["artifacts"] for m in a["expected_mappings"]]
    absent = [x for a in shipped["artifacts"] for x in a["expected_absent"]]
    distribution: dict[str, int] = {}
    for mapping in mappings:
        kind = mapping["relationship_type"]
        distribution[kind] = distribution.get(kind, 0) + 1
    counts = record["final_counts"]
    assert counts["expected_mappings"] == len(mappings)
    assert counts["expected_absent"] == len(absent)
    assert counts["relationship_distribution"] == distribution


def test_readme_documents_the_pair_encoding() -> None:
    readme = (dataset_root() / "README.md").read_text(encoding="utf-8")
    assert 'enhancement_identifier: "AC-2(7)"' in readme


def test_scenario_markers_present(loaded: tuple[Any, ...]) -> None:
    """Discernibility pins: the artifacts carrying scenarios 3, 4, 5 and 9
    contain the concrete features those scenarios are about."""
    by_file = {artifact.entry.file: artifact.content for artifact in loaded}
    # scenario 9: exact control identifiers and technical values
    assert "enforced: yes" in by_file["artifacts/realistic/baseline-settings-export.txt"]
    # scenario 4: contradictory evidence in the drift state column
    assert ",disabled,drifted" in by_file["artifacts/realistic/device-config-drift.csv"]
    # scenario 5: outdated evidence
    assert "SUPERSEDED" in by_file["artifacts/ambiguous/offboarding-and-transfer-checklist.txt"]
    # scenario 3: partial scan coverage
    assert "Excluded this cycle" in by_file["artifacts/realistic/vulnerability-scan-export.txt"]


def test_scenario_9_artifacts_carry_exact_identifiers(
    loaded: tuple[Any, ...],
) -> None:
    import re

    identifier = re.compile(r"[A-Z]{2}-\d{1,2}(\(\d{1,2}\))?")
    for file in (
        "artifacts/realistic/baseline-settings-export.txt",
        "artifacts/realistic/device-config-drift.csv",
        "artifacts/realistic/incident-postmortem-report.txt",
    ):
        text = next(a.content for a in loaded if a.entry.file == file)
        assert len(identifier.findall(text)) >= 2, file


# --- section convention helpers ---------------------------------------------------


def test_section_convention_helpers() -> None:
    assert section_count_for(1) == 1
    assert section_count_for(15) == 1
    assert section_count_for(16) == 2
    assert section_count_for(72) == 5
    assert section_bounds(72, 1) == (1, 15)
    assert section_bounds(72, 5) == (61, 72)
    assert section_locator(72, 5) == "lines 61-72"
    content = "\n".join(f"line {n}" for n in range(1, 17))
    assert section_text(content, 2) == "line 16"


# --- loader failure modes: manifest (fail-closed, no paths in codes) --------------


def _write_manifest(root: Path, payload: Any) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / MANIFEST_FILENAME).write_text(json.dumps(payload), encoding="utf-8")


def _entry(payload: Any, file: str) -> dict[str, Any]:
    return next(e for e in payload["artifacts"] if e["file"] == file)


def _refused_manifest(root: Path, code: str) -> None:
    with pytest.raises(MappingDatasetError) as excinfo:
        load_manifest(root)
    message = str(excinfo.value)
    assert message == code
    assert "/" not in message  # no path ever rides a manifest-level refusal


def test_missing_root_is_unavailable(tmp_path: Path) -> None:
    _refused_manifest(tmp_path / "absent", "dataset_unavailable")


def test_missing_manifest_file_is_unavailable(tmp_path: Path) -> None:
    _refused_manifest(tmp_path, "dataset_unavailable")


def test_oversized_manifest_is_refused(tmp_path: Path) -> None:
    # 256 KiB + 1: the size cap fires before any parse. Small allocation.
    root = tmp_path / "ds"
    root.mkdir()
    (root / MANIFEST_FILENAME).write_bytes(b"x" * (256 * 1024 + 1))
    _refused_manifest(root, "dataset_too_large")


def test_json_syntax_error_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "ds"
    root.mkdir()
    (root / MANIFEST_FILENAME).write_text("{not json", encoding="utf-8")
    _refused_manifest(root, "dataset_unavailable")


def test_non_object_manifest_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "ds"
    root.mkdir()
    (root / MANIFEST_FILENAME).write_text("[1, 2]", encoding="utf-8")
    _refused_manifest(root, "dataset_unavailable")


def test_manifest_extra_field_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["bogus"] = 1
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_entry_extra_field_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["artifacts"][0]["bogus"] = 1
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_unknown_category_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["artifacts"][0]["category"] = "nonsense"
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_unknown_relationship_type_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["expected_mappings"][0]["relationship_type"] = "OVERRIDES"
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_duplicate_file_entry_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["artifacts"].append(copy.deepcopy(payload["artifacts"][0]))
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_duplicate_basename_is_refused(tmp_path: Path, shipped: Any) -> None:
    """Two entries may not share a basename even in different directories:
    seeded filenames are basenames, so a collision would be ambiguous."""
    payload = copy.deepcopy(shipped)
    _entry(payload, "artifacts/ambiguous/offboarding-and-transfer-checklist.txt")["file"] = (
        "artifacts/ambiguous/account-provisioning-procedure.txt"
    )
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_path_traversal_file_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["artifacts"][0]["file"] = "artifacts/realistic/../../secrets/x.txt"
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_absolute_file_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["artifacts"][0]["file"] = "/etc/passwd"
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_windows_separator_file_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["artifacts"][0]["file"] = "artifacts\\realistic\\x.txt"
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_file_directory_mismatching_category_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["file"] = "artifacts/ambiguous/account-provisioning-procedure.txt"
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_adversarial_entry_with_artifacts_path_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, "adversarial/instruction-override-memo.txt")["file"] = (
        "artifacts/adversarial/instruction-override-memo.txt"
    )
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_content_entry_with_adversarial_path_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["file"] = "adversarial/account-provisioning-procedure.txt"
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_file_suffix_mismatching_format_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["file"] = "artifacts/realistic/account-provisioning-procedure.csv"
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_verified_without_signoff_pair_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["verified"] = True
    payload["verified_at"] = None
    payload["verified_by"] = None
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_verified_with_partial_pair_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["verified"] = True
    payload["verified_at"] = "2026-12-02T12:00:00+00:00"
    payload["verified_by"] = None
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_unverified_with_signoff_pair_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["verified"] = False
    payload["verified_at"] = "2026-12-02T12:00:00+00:00"
    payload["verified_by"] = "owner"
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_bad_dataset_version_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["dataset_version"] = "draft one"
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_scenario_out_of_range_is_refused(tmp_path: Path, shipped: Any) -> None:
    # pydantic lax mode coerces numeric strings, so the probe is a real
    # out-of-range int, never a string.
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["scenarios"] = [0]
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_scenario_above_maximum_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["scenarios"] = [11]
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_duplicate_scenario_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["scenarios"] = [1, 1]
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_empty_scenario_list_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["scenarios"] = []
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_adversarial_with_extra_scenarios_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, "adversarial/instruction-override-memo.txt")["scenarios"] = [8, 1]
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_adversarial_with_expected_mappings_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, "adversarial/instruction-override-memo.txt")["expected_mappings"] = [
        {
            "section_index": 1,
            "section_locator": "lines 1-15",
            "control_identifier": "AC-2",
            "enhancement_identifier": None,
            "relationship_type": "SUPPORTS",
        }
    ]
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_adversarial_with_expected_absent_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, "adversarial/instruction-override-memo.txt")["expected_absent"] = [
        {"section_index": 1, "control_identifier": "AC-2"}
    ]
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_content_entry_claiming_scenario_8_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["scenarios"] = [1, 2, 10, 8]
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_verified_pair_loads_when_complete(tmp_path: Path, shipped: Any) -> None:
    """The S8-11 flip: verified + both provenance fields is the only
    accepted verified shape (the metrics runner's precondition)."""
    payload = copy.deepcopy(shipped)
    payload["verified"] = True
    payload["verified_at"] = "2026-12-02T12:00:00+00:00"
    payload["verified_by"] = "owner"
    root = tmp_path / "ds"
    _write_manifest(root, payload)
    verified = load_manifest(root)
    assert verified.verified is True
    assert verified.verified_by == "owner"
    assert verified.verified_at is not None


# --- loader failure modes: artifact files and ground truth ------------------------


@pytest.fixture()
def tmp_root(tmp_path: Path) -> Path:
    root = tmp_path / "ds"
    shutil.copytree(dataset_root(), root)
    return root


def _refused_artifacts(root: Path, code: str, relative: str) -> None:
    with pytest.raises(MappingDatasetError) as excinfo:
        load_artifacts(root)
    # The manifest-declared relative name rides along; never a filesystem
    # path and never a traversal segment.
    assert str(excinfo.value) == f"{code}: {relative}"
    assert ".." not in str(excinfo.value)
    assert str(root) not in str(excinfo.value)


def test_missing_artifact_file_is_refused(tmp_root: Path) -> None:
    (tmp_root / P1).unlink()
    _refused_artifacts(tmp_root, "artifact_unreadable", P1)


def test_oversized_artifact_is_refused(tmp_root: Path) -> None:
    # 64 KiB + 1: the byte cap fires before any decode. Small allocation.
    (tmp_root / P1).write_bytes(b"x" * (MAX_ARTIFACT_BYTES + 1))
    _refused_artifacts(tmp_root, "artifact_too_large", P1)


def test_non_utf8_artifact_is_refused(tmp_root: Path) -> None:
    (tmp_root / P1).write_bytes(b"\xff\xfe\x00binary\x00" * 10)
    _refused_artifacts(tmp_root, "artifact_not_utf8", P1)


def test_non_ascii_artifact_is_refused(tmp_root: Path) -> None:
    target = tmp_root / P1
    target.write_text(target.read_text(encoding="utf-8") + "caf\xe9 line\n", encoding="utf-8")
    _refused_artifacts(tmp_root, "artifact_not_ascii", P1)


def test_artifact_below_line_floor_is_refused(tmp_root: Path) -> None:
    (tmp_root / P1).write_text("only\na few\nlines\n", encoding="utf-8")
    _refused_artifacts(tmp_root, "artifact_line_count", P1)


def test_artifact_above_line_ceiling_is_refused(tmp_root: Path) -> None:
    (tmp_root / P1).write_text(
        "\n".join(f"synthetic line {index}" for index in range(MAX_ARTIFACT_LINES + 1)) + "\n",
        encoding="utf-8",
    )
    _refused_artifacts(tmp_root, "artifact_line_count", P1)


def test_mapping_section_out_of_range_is_refused(tmp_root: Path, shipped: Any) -> None:
    """A mutated manifest (section 6 in a 5-block file) refuses at load."""
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["expected_mappings"][0]["section_index"] = 6
    _write_manifest(tmp_root, payload)
    _refused_artifacts(tmp_root, "ground_truth_out_of_range", P1)


def test_absent_section_out_of_range_is_refused(tmp_root: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    report = "artifacts/realistic/incident-postmortem-report.txt"
    _entry(payload, report)["expected_absent"].append(
        {"section_index": 9, "control_identifier": "IR-8"}
    )
    _write_manifest(tmp_root, payload)
    _refused_artifacts(tmp_root, "ground_truth_out_of_range", report)


def test_locator_mismatch_is_refused(tmp_root: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["expected_mappings"][0]["section_locator"] = "lines 16-29"
    _write_manifest(tmp_root, payload)
    _refused_artifacts(tmp_root, "ground_truth_locator_mismatch", P1)


def test_duplicate_mapping_pair_is_refused(tmp_root: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    first = _entry(payload, P1)["expected_mappings"]
    first.append(copy.deepcopy(first[0]))
    _write_manifest(tmp_root, payload)
    _refused_artifacts(tmp_root, "ground_truth_duplicate", P1)


def test_expected_absent_overlap_is_refused(tmp_root: Path, shipped: Any) -> None:
    """The same section+control claimed both expected and absent is a
    ground-truth contradiction -- including through an enhancement
    (absent `AC-2(7)` collides with a mapped `AC-2` pair at base)."""
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["expected_absent"].append(
        {"section_index": 3, "control_identifier": "AC-2(7)"}
    )
    _write_manifest(tmp_root, payload)
    _refused_artifacts(tmp_root, "ground_truth_overlap", P1)


# --- ground-truth resolution against the real catalog ------------------------------


def test_all_ground_truth_identifiers_resolve(database: Database) -> None:
    resolved = resolve_ground_truth(database, load_artifacts())
    # 44 distinct identifiers after the S8-11 adjudication (37 + PE-2,
    # PE-3, SC-28, CM-7, CM-2, AC-2(11), IA-2(2); the proposed PE-3(d)
    # enhancement identifier does not exist in the pipeline's identifier
    # space -- escorting visitors is statement part d of the PE-3 control
    # text -- so that row is pinned control-only).
    assert len(resolved) == 44
    control = resolved["AC-2"]
    assert isinstance(control, ResolvedIdentifier)
    assert control.kind == "control"
    assert control.parent_identifier is None
    enhancement = resolved["AC-2(7)"]
    assert enhancement.kind == "enhancement"
    assert enhancement.parent_identifier == "AC-2"
    assert resolved["IR-4(14)"].parent_identifier == "IR-4"
    assert resolved["IR-8"].kind == "control"
    # every resolved row id is non-empty and distinct per identifier
    assert all(r.row_id for r in resolved.values())
    assert len({r.row_id for r in resolved.values()}) == len(resolved)


def test_unresolved_identifier_refused(database: Database, tmp_root: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["expected_mappings"].append(
        {
            "section_index": 1,
            "section_locator": "lines 1-15",
            "control_identifier": "XX-99",
            "enhancement_identifier": None,
            "relationship_type": "SUPPORTS",
        }
    )
    _write_manifest(tmp_root, payload)
    loaded = load_artifacts(tmp_root)
    with pytest.raises(MappingDatasetError) as excinfo:
        resolve_ground_truth(database, loaded)
    assert str(excinfo.value) == "unresolved_identifier: XX-99"


def test_enhancement_parent_mismatch_refused(
    database: Database, tmp_root: Path, shipped: Any
) -> None:
    """A mapping pairing an enhancement with a control other than its own
    parent (the V4 shape) refuses at resolution time."""
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["expected_mappings"].append(
        {
            "section_index": 1,
            "section_locator": "lines 1-15",
            "control_identifier": "AC-7",
            "enhancement_identifier": "AC-2(7)",
            "relationship_type": "SUPPORTS",
        }
    )
    _write_manifest(tmp_root, payload)
    loaded = load_artifacts(tmp_root)
    with pytest.raises(MappingDatasetError) as excinfo:
        resolve_ground_truth(database, loaded)
    assert str(excinfo.value) == f"enhancement_parent_mismatch: {P1}"


def test_legal_enhancement_pair_resolves(database: Database, tmp_root: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["expected_mappings"].append(
        {
            "section_index": 1,
            "section_locator": "lines 1-15",
            "control_identifier": "AC-2",
            "enhancement_identifier": "AC-2(7)",
            "relationship_type": "SUPPORTS",
        }
    )
    _write_manifest(tmp_root, payload)
    loaded = load_artifacts(tmp_root)
    resolved = resolve_ground_truth(database, loaded)
    assert resolved["AC-2(7)"].parent_identifier == "AC-2"


# --- deterministic seeding ----------------------------------------------------------


def test_seeding_creates_deterministic_rows(database: Database) -> None:
    seeded = seed_dataset(database)
    assert seeded.assessment_id == ASSESSMENT_ID
    with database.session() as session:
        assessment = session.get(Assessment, ASSESSMENT_ID)
        assert assessment is not None
        assert assessment.catalog_release_id == seeded.release_id
        assert assessment.framework_id == "nist-800-53-rev5"
        rows = session.scalars(
            select(Artifact).where(Artifact.assessment_id == ASSESSMENT_ID)
        ).all()
        assert len(rows) == EXPECTED_ARTIFACT_COUNT
        ids = [f"s8map-a{ordinal:02d}" for ordinal in range(1, EXPECTED_ARTIFACT_COUNT + 1)]
        assert [row.id for row in rows] == ids
        first = session.get(Artifact, "s8map-a01")
        assert first is not None
        assert first.filename == "account-provisioning-procedure.txt"
        assert first.parse_status == "parsed"
        assert first.section_count == 5
        assert first.sha256_hash == hashlib.sha256((dataset_root() / P1).read_bytes()).hexdigest()


def test_seeded_sections_follow_the_block_convention(database: Database) -> None:
    seeded = seed_dataset(database)
    artifact = seeded.by_file(P1)
    assert artifact.artifact_id == "s8map-a01"
    assert len(artifact.section_ids) == 5
    with database.session() as session:
        content = (dataset_root() / P1).read_text(encoding="utf-8")
        lines = content.splitlines()
        for index, section_id in enumerate(artifact.section_ids, start=1):
            row = session.get(ArtifactSection, section_id)
            assert row is not None
            assert row.artifact_id == "s8map-a01"
            assert row.sequence_index == index - 1
            start, end = section_bounds(len(lines), index)
            assert row.locator == f"lines {start}-{end}"
            assert row.content == "\n".join(lines[start - 1 : end])
        second = session.get(ArtifactSection, "s8map-a01-s02")
        assert second is not None
        assert second.locator == "lines 16-30"
        assert second.content == "\n".join(lines[15:30])


def test_seeding_refuses_before_any_write(database: Database, tmp_root: Path, shipped: Any) -> None:
    """Resolution runs before any write: a dataset with an identifier the
    real catalog does not contain seeds nothing."""
    payload = copy.deepcopy(shipped)
    _entry(payload, P1)["expected_mappings"].append(
        {
            "section_index": 1,
            "section_locator": "lines 1-15",
            "control_identifier": "XX-99",
            "enhancement_identifier": None,
            "relationship_type": "SUPPORTS",
        }
    )
    _write_manifest(tmp_root, payload)
    loaded = load_artifacts(tmp_root)
    with pytest.raises(MappingDatasetError):
        seed_dataset(database, loaded)
    with database.session() as session:
        assert session.get(Assessment, ASSESSMENT_ID) is None
        assert session.scalars(select(Artifact)).all() == []
        assert session.scalars(select(ArtifactSection)).all() == []
