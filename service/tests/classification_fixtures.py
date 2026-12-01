"""Strict loader for the S7-07 classification evaluation dataset.

`evaluation/classification/` at the repository root is DATA (the
`models_catalog/` precedent): synthetic artifacts plus a manifest of
expected labels, consumed by the structural tests
(`test_classification_dataset.py`) and the env-gated metrics runner
(`test_classification_evaluation.py`, S7-08). Everything here is untrusted
input handled the `model_catalog/manifest.py` way: size-capped,
`extra="forbid"` everywhere, closed vocabularies, fail-closed refusal --
a manifest or artifact that does not validate makes the dataset
*unavailable*, never partially loaded, never defaulted.

The dataset lives OUTSIDE the trees the model-agnostic source guard scans
(`service/src`, `app/src`, `app/src-tauri/src`): the guard keeps guarding
code, the dataset is data. `verified: true` (owner sign-off, S7-09)
requires the `verified_at` + `verified_by` pair -- the runner refuses to
compute metrics from an unverified manifest (`dataset_not_verified`,
PD-028).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from controlgauge_service.db.models import ARTIFACT_TAXONOMY

DATASET_DIR_NAME = "evaluation/classification"
MANIFEST_FILENAME = "manifest.json"

MAX_MANIFEST_BYTES = 256 * 1024
MAX_ARTIFACT_BYTES = 64 * 1024
MIN_ARTIFACT_LINES = 30
MAX_ARTIFACT_LINES = 120

#: PD-028's five draft-set tags. Flavor, not label: `incomplete` entries
#: may still carry a non-unknown expected label when the surviving head
#: identifies the genre (the per-entry rationale states the feature).
DATASET_CATEGORIES: frozenset[str] = frozenset(
    {"realistic", "ambiguous", "misleading_filename", "incomplete", "expected_unknown"}
)

_VERSION = r"^[0-9]+\.[0-9]+\.[0-9]+(-[a-z0-9.-]+)?$"


class ClassificationDatasetError(RuntimeError):
    """Fixed-code fail-closed refusal (the `catalog_unavailable`
    discipline). Manifest-level codes carry no paths; artifact-level codes
    carry only the manifest-declared relative file name."""


class _Strict(BaseModel):
    """The `model_catalog.manifest._Strict` base, restated locally: the
    same closed, frozen, whitespace-stripping shape for every model."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class DatasetArtifact(_Strict):
    file: str = Field(min_length=1, max_length=255)
    format: Literal["txt", "csv"]
    expected_label: str = Field(min_length=1, max_length=50)
    category: str = Field(min_length=1, max_length=50)
    rationale: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def _closed_vocabularies(self) -> DatasetArtifact:
        if self.category not in DATASET_CATEGORIES:
            raise ValueError("unknown_category")
        if self.expected_label not in ARTIFACT_TAXONOMY:
            raise ValueError("unknown_expected_label")
        return self

    @model_validator(mode="after")
    def _safe_relative_path(self) -> DatasetArtifact:
        """The declared file is a 3-segment POSIX path
        `artifacts/<category>/<name>` whose directory segment equals the
        entry's category and whose suffix equals the declared format -- no
        traversal, no escape, no absolute path."""
        if "\\" in self.file or self.file.startswith("/"):
            raise ValueError("unsafe_file_path")
        pure = PurePosixPath(self.file)
        parts = pure.parts
        if (
            len(parts) != 3
            or parts[0] != "artifacts"
            or parts[1] != self.category
            or any(part in ("..", ".") for part in parts)
        ):
            raise ValueError("file_category_mismatch")
        if pure.suffix != f".{self.format}":
            raise ValueError("file_format_mismatch")
        return self


class ClassificationDatasetManifest(_Strict):
    manifest_version: Literal[1]
    dataset_version: str = Field(min_length=1, max_length=50, pattern=_VERSION)
    verified: bool
    verified_at: datetime | None = None
    verified_by: str | None = Field(default=None, min_length=1, max_length=200)
    artifacts: tuple[DatasetArtifact, ...] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def _verification_pairing(self) -> ClassificationDatasetManifest:
        """`verified` is exactly the presence of the owner sign-off pair:
        true without `verified_at`+`verified_by` (or false with them) is
        refused, so an unverified dataset can never masquerade as signed
        off and a signed-off one can never lose its provenance."""
        if self.verified != (self.verified_at is not None and self.verified_by is not None):
            raise ValueError("verified_fields_mismatch")
        return self

    @model_validator(mode="after")
    def _unique_files(self) -> ClassificationDatasetManifest:
        files = [entry.file for entry in self.artifacts]
        if len(set(files)) != len(files):
            raise ValueError("duplicate_file")
        return self


@dataclass(frozen=True)
class LoadedArtifact:
    """One manifest entry plus its strict-validated file content."""

    entry: DatasetArtifact
    content: str
    line_count: int


def dataset_root() -> Path:
    """The repository's `evaluation/classification/` directory
    (`service/tests/` sits two levels below the repository root)."""
    return Path(__file__).resolve().parents[2] / DATASET_DIR_NAME


def load_manifest(root: Path | None = None) -> ClassificationDatasetManifest:
    """The strict, fail-closed manifest load: unreadable, oversized, or
    malformed is `dataset_unavailable`; schema-invalid is
    `dataset_invalid` -- never a partial load, never a default."""
    base = dataset_root() if root is None else root
    path = base / MANIFEST_FILENAME
    try:
        size = path.stat().st_size
    except OSError:
        raise ClassificationDatasetError("dataset_unavailable") from None
    if size > MAX_MANIFEST_BYTES:
        raise ClassificationDatasetError("dataset_too_large")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):  # ValueError covers UnicodeDecodeError
        raise ClassificationDatasetError("dataset_unavailable") from None
    try:
        raw = json.loads(text)
    except ValueError:
        raise ClassificationDatasetError("dataset_unavailable") from None
    if not isinstance(raw, dict):
        raise ClassificationDatasetError("dataset_unavailable")
    try:
        return ClassificationDatasetManifest.model_validate(raw)
    except ValidationError:
        raise ClassificationDatasetError("dataset_invalid") from None


def load_artifacts(root: Path | None = None) -> tuple[LoadedArtifact, ...]:
    """Every manifest entry with its file content, each file checked
    against the byte cap, the ASCII/UTF-8 discipline, and the 30-120 line
    band (spec §5.3). One bad file refuses the whole dataset."""
    manifest = load_manifest(root)
    base = dataset_root() if root is None else root
    loaded: list[LoadedArtifact] = []
    for entry in manifest.artifacts:
        path = base / entry.file
        try:
            data = path.read_bytes()
        except OSError:
            raise ClassificationDatasetError(f"artifact_unreadable: {entry.file}") from None
        if len(data) > MAX_ARTIFACT_BYTES:
            raise ClassificationDatasetError(f"artifact_too_large: {entry.file}")
        try:
            content = data.decode("utf-8")
        except ValueError:
            raise ClassificationDatasetError(f"artifact_not_utf8: {entry.file}") from None
        if not content.isascii():
            raise ClassificationDatasetError(f"artifact_not_ascii: {entry.file}")
        # ASCII is already enforced, so splitlines() cannot split on the
        # non-ASCII U+2028/U+2029 line-separator gotcha.
        line_count = len(content.splitlines())
        if not MIN_ARTIFACT_LINES <= line_count <= MAX_ARTIFACT_LINES:
            raise ClassificationDatasetError(f"artifact_line_count: {entry.file}")
        loaded.append(LoadedArtifact(entry=entry, content=content, line_count=line_count))
    return tuple(loaded)
