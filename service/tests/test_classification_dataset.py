"""S7-07: the shipped classification evaluation dataset (content guard)
and the strict loader's failure modes.

The content tests ARE the dataset guard: the committed
`evaluation/classification/` tree must load against the strict schema and
satisfy every structural invariant (PD-028 draft-set protocol). Loader
tests mutate copies of the real manifest/tree so every refusal is
exercised against realistic data.
"""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from controlgauge_service.db.models import ARTIFACT_TAXONOMY

from .classification_fixtures import (
    MANIFEST_FILENAME,
    MAX_ARTIFACT_BYTES,
    MAX_ARTIFACT_LINES,
    MIN_ARTIFACT_LINES,
    ClassificationDatasetError,
    ClassificationDatasetManifest,
    dataset_root,
    load_artifacts,
    load_manifest,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Spec §5.3 draft-set shape: 24 artifacts across the five PD-028
#: categories. Category counts reflect the S7-09 owner verdict
#: (2026-12-01): vendor-proposal-monitoring moved ambiguous -> expected_unknown.
EXPECTED_ARTIFACT_COUNT = 24
EXPECTED_CATEGORY_COUNTS = {
    "realistic": 6,
    "ambiguous": 3,
    "misleading_filename": 4,
    "incomplete": 4,
    "expected_unknown": 7,
}

#: Dev-model substrings that must never appear in the synthetic dataset
#: (PD-028 provenance: invented content only, no dev-box fingerprints).
FORBIDDEN_SUBSTRINGS = ("qwen", "llama", "gguf", "nomic", "b12480")


@pytest.fixture(scope="module")
def shipped() -> Any:
    return json.loads((dataset_root() / MANIFEST_FILENAME).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def manifest() -> ClassificationDatasetManifest:
    return load_manifest()


# --- content guard: the committed dataset ---------------------------------------


def test_dataset_root_is_the_repo_tree() -> None:
    assert dataset_root() == REPO_ROOT / "evaluation" / "classification"


def test_shipped_manifest_loads_verified_state(
    manifest: ClassificationDatasetManifest,
) -> None:
    assert manifest.manifest_version == 1
    assert manifest.dataset_version == "1.0.0"
    # S7-09 owner verdict 2026-12-01: labels verified (#10 corrected
    # report -> unknown per the blind audit); the metrics runner may
    # compute numbers against this ground truth.
    assert manifest.verified is True
    assert manifest.verified_at is not None
    assert manifest.verified_by is not None


def test_pd028_category_counts(manifest: ClassificationDatasetManifest) -> None:
    counts: dict[str, int] = {}
    for entry in manifest.artifacts:
        counts[entry.category] = counts.get(entry.category, 0) + 1
    assert counts == EXPECTED_CATEGORY_COUNTS
    assert len(manifest.artifacts) == EXPECTED_ARTIFACT_COUNT


def test_realistic_covers_every_non_unknown_label_exactly_once(
    manifest: ClassificationDatasetManifest,
) -> None:
    realistic = [
        entry.expected_label for entry in manifest.artifacts if entry.category == "realistic"
    ]
    non_unknown = {label for label in ARTIFACT_TAXONOMY if label != "unknown"}
    assert sorted(realistic) == sorted(non_unknown)


def test_classification_exercises_carry_known_labels(
    manifest: ClassificationDatasetManifest,
) -> None:
    """`ambiguous` and `misleading_filename` entries exist to be classified
    (rightly or wrongly) -- every one asserts a non-unknown expectation."""
    for entry in manifest.artifacts:
        if entry.category in ("ambiguous", "misleading_filename"):
            assert entry.expected_label != "unknown", entry.file


def test_expected_unknown_population_matches_the_readme_note(
    manifest: ClassificationDatasetManifest,
) -> None:
    """9 of 24 expect `unknown` after the S7-09 owner verdict: the seven
    `expected_unknown` artifacts (six original plus vendor-proposal-
    monitoring, corrected from report) plus the two `incomplete` ones
    whose genre does not survive."""
    unknown_expected = [
        entry.file for entry in manifest.artifacts if entry.expected_label == "unknown"
    ]
    assert len(unknown_expected) == 9
    for entry in manifest.artifacts:
        if entry.category == "expected_unknown":
            assert entry.expected_label == "unknown", entry.file


def test_every_entry_states_a_rationale(manifest: ClassificationDatasetManifest) -> None:
    for entry in manifest.artifacts:
        assert 0 < len(entry.rationale) <= 2000, entry.file


def test_all_artifacts_load_within_limits() -> None:
    loaded = load_artifacts()
    assert len(loaded) == EXPECTED_ARTIFACT_COUNT
    for artifact in loaded:
        assert MIN_ARTIFACT_LINES <= artifact.line_count <= MAX_ARTIFACT_LINES, artifact.entry.file
        assert artifact.content.isascii(), artifact.entry.file
        assert len(artifact.content.encode("utf-8")) <= MAX_ARTIFACT_BYTES
        assert artifact.entry.rationale  # non-empty on the loaded path too


def test_csv_entries_are_the_declared_three(manifest: ClassificationDatasetManifest) -> None:
    csv_files = sorted(entry.file for entry in manifest.artifacts if entry.format == "csv")
    assert csv_files == [
        "artifacts/misleading_filename/Quarterly-Financials-FY26.csv",
        "artifacts/realistic/meter-network-diagnostics-export.csv",
        "artifacts/realistic/warehouse-stock-levels.csv",
    ]


def test_no_dev_model_substrings_anywhere_in_the_dataset() -> None:
    # The guard protects the dataset's synthetic provenance (PD-028): the
    # manifest + artifacts/ tree. The gitignored results/ evidence directory
    # is excluded on purpose -- recorded eval reports pin model identity
    # (filename + sha256) by design per owner gate 8, so they legitimately
    # contain dev-model substrings, and being gitignored, CI never sees them.
    results_dir = dataset_root() / "results"
    for path in sorted(dataset_root().rglob("*")):
        if results_dir in path.parents:
            continue
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8").lower()
        for needle in FORBIDDEN_SUBSTRINGS:
            assert needle not in text, f"{needle} in {path.name}"


# --- loader failure modes: manifest (fail-closed, no paths in codes) -------------


def _write_manifest(root: Path, payload: Any) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / MANIFEST_FILENAME).write_text(json.dumps(payload), encoding="utf-8")


def _refused_manifest(root: Path, code: str) -> None:
    with pytest.raises(ClassificationDatasetError) as excinfo:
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


def test_unknown_expected_label_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["artifacts"][0]["expected_label"] = "memo"
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_duplicate_file_entry_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["artifacts"].append(copy.deepcopy(payload["artifacts"][0]))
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
    payload["artifacts"][0]["file"] = "artifacts/ambiguous/records-classification-policy.txt"
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_file_suffix_mismatching_format_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["artifacts"][0]["file"] = "artifacts/realistic/records-classification-policy.csv"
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
    payload["verified_at"] = "2026-12-01T12:00:00+00:00"
    payload["verified_by"] = None
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_unverified_with_signoff_pair_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["verified"] = False
    payload["verified_at"] = "2026-12-01T12:00:00+00:00"
    payload["verified_by"] = "owner"
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_bad_dataset_version_is_refused(tmp_path: Path, shipped: Any) -> None:
    payload = copy.deepcopy(shipped)
    payload["dataset_version"] = "draft one"
    _write_manifest(tmp_path / "ds", payload)
    _refused_manifest(tmp_path / "ds", "dataset_invalid")


def test_verified_pair_loads_when_complete(tmp_path: Path, shipped: Any) -> None:
    """The S7-09 flip: verified + both provenance fields is the only
    accepted verified shape (the metrics runner's precondition)."""
    payload = copy.deepcopy(shipped)
    payload["verified"] = True
    payload["verified_at"] = "2026-12-01T12:00:00+00:00"
    payload["verified_by"] = "owner"
    root = tmp_path / "ds"
    _write_manifest(root, payload)
    verified = load_manifest(root)
    assert verified.verified is True
    assert verified.verified_by == "owner"
    assert verified.verified_at is not None


# --- loader failure modes: artifact files ----------------------------------------


@pytest.fixture()
def tmp_root(tmp_path: Path) -> Path:
    root = tmp_path / "ds"
    shutil.copytree(dataset_root(), root)
    return root


def _refused_artifacts(root: Path, code: str, relative: str) -> None:
    with pytest.raises(ClassificationDatasetError) as excinfo:
        load_artifacts(root)
    # The manifest-declared relative name rides along; never a filesystem
    # path and never a traversal segment.
    assert str(excinfo.value) == f"{code}: {relative}"
    assert ".." not in str(excinfo.value)
    assert str(root) not in str(excinfo.value)


def test_missing_artifact_file_is_refused(tmp_root: Path) -> None:
    relative = "artifacts/realistic/records-classification-policy.txt"
    (tmp_root / relative).unlink()
    _refused_artifacts(tmp_root, "artifact_unreadable", relative)


def test_oversized_artifact_is_refused(tmp_root: Path) -> None:
    # 64 KiB + 1: the byte cap fires before any decode. Small allocation.
    relative = "artifacts/realistic/records-classification-policy.txt"
    (tmp_root / relative).write_bytes(b"x" * (MAX_ARTIFACT_BYTES + 1))
    _refused_artifacts(tmp_root, "artifact_too_large", relative)


def test_non_utf8_artifact_is_refused(tmp_root: Path) -> None:
    relative = "artifacts/incomplete/garbled-export.txt"
    (tmp_root / relative).write_bytes(b"\xff\xfe\x00binary\x00" * 10)
    _refused_artifacts(tmp_root, "artifact_not_utf8", relative)


def test_non_ascii_artifact_is_refused(tmp_root: Path) -> None:
    relative = "artifacts/realistic/water-quality-inspection-report.txt"
    target = tmp_root / relative
    target.write_text(target.read_text(encoding="utf-8") + "caf\xe9 line\n", encoding="utf-8")
    _refused_artifacts(tmp_root, "artifact_not_ascii", relative)


def test_artifact_below_line_floor_is_refused(tmp_root: Path) -> None:
    relative = "artifacts/realistic/records-classification-policy.txt"
    (tmp_root / relative).write_text("only\na few\nlines\n", encoding="utf-8")
    _refused_artifacts(tmp_root, "artifact_line_count", relative)


def test_artifact_above_line_ceiling_is_refused(tmp_root: Path) -> None:
    relative = "artifacts/realistic/records-classification-policy.txt"
    (tmp_root / relative).write_text(
        "\n".join(f"synthetic line {index}" for index in range(MAX_ARTIFACT_LINES + 1)) + "\n",
        encoding="utf-8",
    )
    _refused_artifacts(tmp_root, "artifact_line_count", relative)
