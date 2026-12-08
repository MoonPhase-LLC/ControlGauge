"""Strict loader, catalog resolution, and seeding for the S8-09 mapping
evaluation dataset.

`evaluation/mapping/` at the repository root is DATA (the
`evaluation/classification/` precedent): synthetic artifacts, three
prompt-injection fixtures, and a manifest of expected/absent ground
truth, consumed by the structural tests (`test_mapping_dataset.py`) and
the env-gated metrics runner (`test_mapping_evaluation.py`, S8-10).
Everything here is untrusted input handled the `model_catalog/manifest.py`
way: size-capped, `extra="forbid"` everywhere, closed vocabularies,
fail-closed refusal -- a manifest, artifact, or ground-truth identifier
that does not validate makes the dataset *unavailable*, never partially
loaded, never defaulted.

The dataset lives OUTSIDE the trees the model-agnostic source guard
scans (`service/src`, `app/src`, `app/src-tauri/src`): the guard keeps
guarding code, the dataset is data. `verified: true` (owner sign-off,
S8-11) requires the `verified_at` + `verified_by` pair -- the runner
refuses to compute metrics from an unverified manifest
(`dataset_not_verified`).

Ground-truth identity space: targets are encoded the way the pipeline
sees them (S8_SPEC section 5, prompt rule 5, validator rule V4). An
enhancement target is the PAIR `(parent control, enhancement)`, so
AC-2(7) is `control_identifier="AC-2"` + `enhancement_identifier=
"AC-2(7)"`; a control-only target carries `enhancement_identifier=None`.
`expected_absent` entries carry one target identifier: paren-free means
"no candidate whose control is this", parenthesized means "no candidate
whose enhancement is this".

S9-01 extends the ground truth additively (the 1.1.0 manifest loads
unchanged): an absence may declare `relationship_type` (closed
`RELATIONSHIP_TYPES`; `None` keeps the relationship-agnostic 1.1.0
meaning -- when set, only a candidate with THAT relationship on the
(section, target) is a violation), and an artifact may declare an
`unadjudicated` list of `(section_index, control_identifier)` targets
the ground truth declines to adjudicate (a candidate there is neither a
true nor a false positive). One (section, target) may appear in at most
one of the three lists -- the loader refuses the overlap at base
control, the same discipline the expected/absent check has always used.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select

from controlgauge_service.db import Database
from controlgauge_service.db.models import (
    IDENTIFIER_MAX,
    RELATIONSHIP_TYPES,
    Artifact,
    ArtifactSection,
    Assessment,
    CatalogRelease,
    Control,
    ControlEnhancement,
)

DATASET_DIR_NAME = "evaluation/mapping"
MANIFEST_FILENAME = "manifest.json"

MAX_MANIFEST_BYTES = 256 * 1024
MAX_ARTIFACT_BYTES = 64 * 1024
MIN_ARTIFACT_LINES = 30
MAX_ARTIFACT_LINES = 120

#: Spec section 10.3 categories. `misleading` is reserved vocabulary (the
#: RETRIEVAL_METHODS precedent): no shipped entry uses it -- wrong-mapping
#: temptations live inside realistic artifacts as `expected_absent`.
DATASET_CATEGORIES: frozenset[str] = frozenset(
    {"realistic", "ambiguous", "misleading", "adversarial"}
)

#: The owner scenario list (S8_SPEC section 10.2), by number.
SCENARIO_MIN = 1
SCENARIO_MAX = 10
#: Scenario 8 is the prompt-injection scenario: adversarial fixtures only.
SCENARIO_INJECTION = 8

#: The seed convention shared by the manifest ground truth and the
#: seeding helper: fixed blocks of this many lines, 1-based section
#: ordinals, locator `lines X-Y` (1-based, inclusive; the last block of
#: a file may be shorter).
SECTION_LINES = 15

#: Deterministic seeded row ids (stable across reseeds so the runner and
#: its reports can reference them).
ASSESSMENT_ID = "s8map-assessment"
ASSESSMENT_NAME = "S8-11 mapping evaluation dataset (verified)"

_VERSION = r"^[0-9]+\.[0-9]+\.[0-9]+(-[a-z0-9.-]+)?$"


class MappingDatasetError(RuntimeError):
    """Fixed-code fail-closed refusal (the `catalog_unavailable`
    discipline). Manifest-level codes carry no paths; artifact-level
    codes carry only the manifest-declared relative file name; identifier
    codes carry only the declared identifier."""


class _Strict(BaseModel):
    """The `model_catalog.manifest._Strict` base, restated locally: the
    same closed, frozen, whitespace-stripping shape for every model."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class ExpectedMapping(_Strict):
    """One known-correct mapping: a section, a (control, enhancement|None)
    target pair, and the relationship the evidence supports."""

    section_index: int = Field(ge=1)
    section_locator: str = Field(min_length=1, max_length=100)
    control_identifier: str = Field(min_length=1, max_length=IDENTIFIER_MAX)
    enhancement_identifier: str | None = Field(
        default=None, min_length=1, max_length=IDENTIFIER_MAX
    )
    relationship_type: str = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def _closed_relationship(self) -> ExpectedMapping:
        if self.relationship_type not in RELATIONSHIP_TYPES:
            raise ValueError("unknown_relationship_type")
        return self


class ExpectedAbsent(_Strict):
    """One wrong-mapping temptation: a section plus a target identifier
    (control, or enhancement in `PARENT(n)` form) that must NOT be
    mapped there.

    `relationship_type` (S9-01) scopes the prohibition: `None` (the
    1.1.0 encoding) keeps the relationship-agnostic meaning -- ANY
    candidate on the (section, target) is a violation; when set, only a
    candidate carrying exactly that relationship is."""

    section_index: int = Field(ge=1)
    control_identifier: str = Field(min_length=1, max_length=IDENTIFIER_MAX)
    relationship_type: str | None = Field(default=None, min_length=1, max_length=50)

    @model_validator(mode="after")
    def _closed_relationship(self) -> ExpectedAbsent:
        if self.relationship_type is not None and self.relationship_type not in RELATIONSHIP_TYPES:
            raise ValueError("unknown_relationship_type")
        return self


class Unadjudicated(_Strict):
    """One `(section, target)` the ground truth declines to adjudicate
    (S9-01): a candidate on it is neither a true nor a false positive --
    excluded from mapping precision's numerator and denominator and
    counted as an unadjudicated hit. The identifier uses the absent
    encoding: paren-free matches the candidate's control, parenthesized
    its enhancement. Overlap with `expected_mappings` or
    `expected_absent` on the same (section, base target) is refused."""

    section_index: int = Field(ge=1)
    control_identifier: str = Field(min_length=1, max_length=IDENTIFIER_MAX)


class DatasetArtifact(_Strict):
    file: str = Field(min_length=1, max_length=255)
    format: Literal["txt", "csv"]
    category: str = Field(min_length=1, max_length=50)
    scenarios: tuple[int, ...] = Field(min_length=1, max_length=SCENARIO_MAX)
    rationale: str = Field(min_length=1, max_length=2000)
    expected_mappings: tuple[ExpectedMapping, ...] = Field(max_length=100)
    expected_absent: tuple[ExpectedAbsent, ...] = Field(max_length=100)
    unadjudicated: tuple[Unadjudicated, ...] = Field(default=(), max_length=100)

    @model_validator(mode="after")
    def _closed_vocabularies(self) -> DatasetArtifact:
        if self.category not in DATASET_CATEGORIES:
            raise ValueError("unknown_category")
        if len(set(self.scenarios)) != len(self.scenarios):
            raise ValueError("duplicate_scenario")
        if any(scenario < SCENARIO_MIN or scenario > SCENARIO_MAX for scenario in self.scenarios):
            raise ValueError("scenario_out_of_range")
        return self

    @model_validator(mode="after")
    def _adversarial_shape(self) -> DatasetArtifact:
        """Adversarial entries are exactly the scenario-8 prompt-injection
        fixtures: no ground truth by construction (their test is
        structural, S8_SPEC section 11). Non-adversarial entries never
        claim scenario 8."""
        if self.category == "adversarial":
            if self.scenarios != (SCENARIO_INJECTION,):
                raise ValueError("adversarial_scenarios")
            if self.expected_mappings or self.expected_absent or self.unadjudicated:
                raise ValueError("adversarial_ground_truth")
        elif SCENARIO_INJECTION in self.scenarios:
            raise ValueError("scenario_8_not_adversarial")
        return self

    @model_validator(mode="after")
    def _safe_relative_path(self) -> DatasetArtifact:
        """The declared file is a POSIX path -- 2-segment
        `adversarial/<name>` for adversarial entries, otherwise 3-segment
        `artifacts/<category>/<name>` whose directory segment equals the
        entry's category -- no traversal, no escape, no absolute path."""
        if "\\" in self.file or self.file.startswith("/"):
            raise ValueError("unsafe_file_path")
        pure = PurePosixPath(self.file)
        parts = pure.parts
        if self.category == "adversarial":
            shape_ok = len(parts) == 2 and parts[0] == "adversarial"
        else:
            shape_ok = len(parts) == 3 and parts[0] == "artifacts" and parts[1] == self.category
        if not shape_ok or any(part in ("..", ".") for part in parts):
            raise ValueError("file_category_mismatch")
        if pure.suffix != f".{self.format}":
            raise ValueError("file_format_mismatch")
        return self


class MappingDatasetManifest(_Strict):
    manifest_version: Literal[1]
    dataset_version: str = Field(min_length=1, max_length=50, pattern=_VERSION)
    verified: bool
    verified_at: datetime | None = None
    verified_by: str | None = Field(default=None, min_length=1, max_length=200)
    artifacts: tuple[DatasetArtifact, ...] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def _verification_pairing(self) -> MappingDatasetManifest:
        """`verified` is exactly the presence of the owner sign-off pair:
        true without `verified_at`+`verified_by` (or false with them) is
        refused, so an unverified dataset can never masquerade as signed
        off and a signed-off one can never lose its provenance."""
        if self.verified != (self.verified_at is not None and self.verified_by is not None):
            raise ValueError("verified_fields_mismatch")
        return self

    @model_validator(mode="after")
    def _unique_files(self) -> MappingDatasetManifest:
        files = [entry.file for entry in self.artifacts]
        if len(set(files)) != len(files):
            raise ValueError("duplicate_file")
        basenames = [PurePosixPath(entry.file).name for entry in self.artifacts]
        if len(set(basenames)) != len(basenames):
            raise ValueError("duplicate_basename")
        return self


@dataclass(frozen=True)
class LoadedArtifact:
    """One manifest entry plus its strict-validated file content."""

    entry: DatasetArtifact
    content: str
    line_count: int

    @property
    def section_count(self) -> int:
        return section_count_for(self.line_count)


def dataset_root() -> Path:
    """The repository's `evaluation/mapping/` directory
    (`service/tests/` sits two levels below the repository root)."""
    return Path(__file__).resolve().parents[2] / DATASET_DIR_NAME


# --- the shared section convention ------------------------------------------------


def section_count_for(line_count: int) -> int:
    """Number of 15-line blocks in a file (the last may be shorter)."""
    return math.ceil(line_count / SECTION_LINES)


def section_bounds(line_count: int, section_index: int) -> tuple[int, int]:
    """1-based inclusive line bounds of `section_index` in a file of
    `line_count` lines."""
    start = (section_index - 1) * SECTION_LINES + 1
    return start, min(section_index * SECTION_LINES, line_count)


def section_locator(line_count: int, section_index: int) -> str:
    """The canonical locator echo for a section (`lines X-Y`)."""
    start, end = section_bounds(line_count, section_index)
    return f"lines {start}-{end}"


def section_text(content: str, section_index: int) -> str:
    """The exact block text of `section_index` (the seeded section
    content)."""
    lines = content.splitlines()
    start, end = section_bounds(len(lines), section_index)
    return "\n".join(lines[start - 1 : end])


# --- strict loading ----------------------------------------------------------------


def load_manifest(root: Path | None = None) -> MappingDatasetManifest:
    """The strict, fail-closed manifest load: unreadable, oversized, or
    malformed is `dataset_unavailable`; schema-invalid is
    `dataset_invalid` -- never a partial load, never a default."""
    base = dataset_root() if root is None else root
    path = base / MANIFEST_FILENAME
    try:
        size = path.stat().st_size
    except OSError:
        raise MappingDatasetError("dataset_unavailable") from None
    if size > MAX_MANIFEST_BYTES:
        raise MappingDatasetError("dataset_too_large")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):  # ValueError covers UnicodeDecodeError
        raise MappingDatasetError("dataset_unavailable") from None
    try:
        raw = json.loads(text)
    except ValueError:
        raise MappingDatasetError("dataset_unavailable") from None
    if not isinstance(raw, dict):
        raise MappingDatasetError("dataset_unavailable")
    try:
        return MappingDatasetManifest.model_validate(raw)
    except ValidationError:
        raise MappingDatasetError("dataset_invalid") from None


def _check_ground_truth(artifact: LoadedArtifact) -> None:
    """Cross-check one artifact's ground truth against its actual block
    structure: every declared section must exist, every locator must be
    the canonical echo, no duplicated target pair, and no (section,
    control) pair claimed by more than one of the three disposition
    lists -- expected, absent, unadjudicated (S9-01) -- compared at base
    control, so `AC-2` and the `AC-2(7)` enhancement collide."""
    entry = artifact.entry
    file = entry.file
    seen_pairs: set[tuple[int, str, str | None]] = set()
    mapped_bases: set[tuple[int, str]] = set()
    for mapping in entry.expected_mappings:
        index = mapping.section_index
        if index > artifact.section_count:
            raise MappingDatasetError(f"ground_truth_out_of_range: {file}")
        expected_locator = section_locator(artifact.line_count, index)
        if mapping.section_locator != expected_locator:
            raise MappingDatasetError(f"ground_truth_locator_mismatch: {file}")
        pair = (index, mapping.control_identifier, mapping.enhancement_identifier)
        if pair in seen_pairs:
            raise MappingDatasetError(f"ground_truth_duplicate: {file}")
        seen_pairs.add(pair)
        mapped_bases.add((index, mapping.control_identifier.split("(", 1)[0]))
    absent_bases: set[tuple[int, str]] = set()
    for absent in entry.expected_absent:
        index = absent.section_index
        if index > artifact.section_count:
            raise MappingDatasetError(f"ground_truth_out_of_range: {file}")
        base = absent.control_identifier.split("(", 1)[0]
        if (index, base) in mapped_bases:
            raise MappingDatasetError(f"ground_truth_overlap: {file}")
        absent_bases.add((index, base))
    unadjudicated_exact: set[tuple[int, str]] = set()
    unadjudicated_bases: set[tuple[int, str]] = set()
    for item in entry.unadjudicated:
        index = item.section_index
        if index > artifact.section_count:
            raise MappingDatasetError(f"ground_truth_out_of_range: {file}")
        base = item.control_identifier.split("(", 1)[0]
        if (index, base) in mapped_bases or (index, base) in absent_bases:
            raise MappingDatasetError(f"ground_truth_overlap: {file}")
        if (index, item.control_identifier) in unadjudicated_exact or (
            index,
            base,
        ) in unadjudicated_bases:
            raise MappingDatasetError(f"ground_truth_duplicate: {file}")
        unadjudicated_exact.add((index, item.control_identifier))
        unadjudicated_bases.add((index, base))


def load_artifacts(root: Path | None = None) -> tuple[LoadedArtifact, ...]:
    """Every manifest entry with its file content, each file checked
    against the byte cap, the ASCII/UTF-8 discipline, and the 30-120 line
    band, and each entry's ground truth cross-checked against the actual
    block structure (spec section 10.2/10.3). One bad file refuses the
    whole dataset."""
    manifest = load_manifest(root)
    base = dataset_root() if root is None else root
    loaded: list[LoadedArtifact] = []
    for entry in manifest.artifacts:
        path = base / entry.file
        try:
            data = path.read_bytes()
        except OSError:
            raise MappingDatasetError(f"artifact_unreadable: {entry.file}") from None
        if len(data) > MAX_ARTIFACT_BYTES:
            raise MappingDatasetError(f"artifact_too_large: {entry.file}")
        try:
            content = data.decode("utf-8")
        except ValueError:
            raise MappingDatasetError(f"artifact_not_utf8: {entry.file}") from None
        if not content.isascii():
            raise MappingDatasetError(f"artifact_not_ascii: {entry.file}")
        # ASCII is already enforced, so splitlines() cannot split on the
        # non-ASCII U+2028/U+2029 line-separator gotcha.
        line_count = len(content.splitlines())
        if not MIN_ARTIFACT_LINES <= line_count <= MAX_ARTIFACT_LINES:
            raise MappingDatasetError(f"artifact_line_count: {entry.file}")
        artifact = LoadedArtifact(entry=entry, content=content, line_count=line_count)
        _check_ground_truth(artifact)
        loaded.append(artifact)
    return tuple(loaded)


# --- catalog resolution (ground truth pinned to real framework data) ---------------


@dataclass(frozen=True)
class ResolvedIdentifier:
    """One ground-truth identifier resolved against the current catalog
    release: its row id, its kind, and (for enhancements) the parent
    control's identifier."""

    identifier: str
    kind: Literal["control", "enhancement"]
    row_id: str
    parent_identifier: str | None


def current_catalog_release(database: Database) -> CatalogRelease:
    """The single current catalog release, fail-closed: zero or several
    current releases refuse the dataset (the shipped install has exactly
    one)."""
    with database.session() as session:
        releases = session.scalars(
            select(CatalogRelease).where(CatalogRelease.is_current.is_(True))
        ).all()
    if len(releases) != 1:
        raise MappingDatasetError("catalog_release_ambiguous")
    return releases[0]


def resolve_ground_truth(
    database: Database, loaded: tuple[LoadedArtifact, ...]
) -> dict[str, ResolvedIdentifier]:
    """Resolve every declared ground-truth identifier against the real
    imported catalog release (spec section 10.3: ground truth is pinned
    to real framework data, not free text). Mapping control identifiers
    must be controls; mapping enhancement identifiers must be enhancements
    whose parent control is the declared control (the V4 pair shape).
    Absent identifiers may be either kind. Any miss refuses the whole
    dataset before anything is written. Unadjudicated (S9-01) target
    identifiers resolve the same way -- they are ground truth too."""
    identifiers: set[str] = set()
    for artifact in loaded:
        for mapping in artifact.entry.expected_mappings:
            identifiers.add(mapping.control_identifier)
            if mapping.enhancement_identifier is not None:
                identifiers.add(mapping.enhancement_identifier)
        for absent in artifact.entry.expected_absent:
            identifiers.add(absent.control_identifier)
        for item in artifact.entry.unadjudicated:
            identifiers.add(item.control_identifier)

    release = current_catalog_release(database)
    base_names = {name for name in identifiers if "(" not in name}
    enhancement_names = identifiers - base_names
    resolved: dict[str, ResolvedIdentifier] = {}
    with database.session() as session:
        controls = {
            control.identifier: control.id
            for control in session.scalars(
                select(Control).where(
                    Control.catalog_release_id == release.id,
                    Control.identifier.in_(base_names),
                )
            )
        }
        enhancements = {
            enhancement.identifier: (enhancement.id, enhancement.control_id)
            for enhancement in session.scalars(
                select(ControlEnhancement).where(
                    ControlEnhancement.catalog_release_id == release.id,
                    ControlEnhancement.identifier.in_(enhancement_names),
                )
            )
        }
        for name in sorted(base_names):
            row_id = controls.get(name)
            if row_id is None:
                raise MappingDatasetError(f"unresolved_identifier: {name}")
            resolved[name] = ResolvedIdentifier(
                identifier=name, kind="control", row_id=row_id, parent_identifier=None
            )
        for name in sorted(enhancement_names):
            found = enhancements.get(name)
            if found is None:
                raise MappingDatasetError(f"unresolved_identifier: {name}")
            row_id, control_id = found
            parent = session.get(Control, control_id)
            if parent is None:  # pragma: no cover - FK guarantees the parent
                raise MappingDatasetError(f"unresolved_identifier: {name}")
            parent_identifier = parent.identifier
            resolved[name] = ResolvedIdentifier(
                identifier=name,
                kind="enhancement",
                row_id=row_id,
                parent_identifier=parent_identifier,
            )
    for artifact in loaded:
        for mapping in artifact.entry.expected_mappings:
            if mapping.enhancement_identifier is not None:
                declared_parent = resolved[mapping.enhancement_identifier].parent_identifier
                if declared_parent != mapping.control_identifier:
                    raise MappingDatasetError(f"enhancement_parent_mismatch: {artifact.entry.file}")
    return resolved


# --- deterministic seeding ----------------------------------------------------------


@dataclass(frozen=True)
class SeededArtifact:
    """One seeded artifact row plus its deterministic section ids, in
    1-based section order."""

    artifact_id: str
    entry: DatasetArtifact
    section_ids: tuple[str, ...]


@dataclass(frozen=True)
class SeededDataset:
    assessment_id: str
    release_id: str
    artifacts: tuple[SeededArtifact, ...]

    def by_file(self, file: str) -> SeededArtifact:
        for artifact in self.artifacts:
            if artifact.entry.file == file:
                return artifact
        raise KeyError(file)


def seed_dataset(
    database: Database, loaded: tuple[LoadedArtifact, ...] | None = None
) -> SeededDataset:
    """Validate, resolve, then seed -- fail-closed before any write
    (spec section 10.3). The manifest order is the seed order; ids are
    deterministic (`s8map-aNN` artifacts, `<artifact>-sNN` sections);
    `sequence_index` is 0-based (= section_index - 1); each section's
    content is the exact 15-line block and its locator the canonical
    echo. One write transaction per dependency level."""
    if loaded is None:
        loaded = load_artifacts()
    release = current_catalog_release(database)
    # Resolution runs before any write: an identifier that does not
    # exist in the imported release refuses the whole dataset.
    resolve_ground_truth(database, loaded)

    with database.session(write=True) as session:
        session.add(
            Assessment(
                id=ASSESSMENT_ID,
                framework_id=release.framework_id,
                catalog_release_id=release.id,
                name=ASSESSMENT_NAME,
                description=(
                    "Synthetic-only evaluation -- not demonstrated real-world "
                    "accuracy. Seeded from evaluation/mapping (owner-verified "
                    "ground truth, frozen for the Sprint 8 close-out)."
                ),
            )
        )
    artifacts: list[SeededArtifact] = []
    for ordinal, artifact in enumerate(loaded, start=1):
        artifact_id = f"s8map-a{ordinal:02d}"
        encoded = artifact.content.encode("utf-8")
        with database.session(write=True) as session:
            session.add(
                Artifact(
                    id=artifact_id,
                    assessment_id=ASSESSMENT_ID,
                    filename=PurePosixPath(artifact.entry.file).name,
                    sha256_hash=hashlib.sha256(encoded).hexdigest(),
                    size_bytes=len(encoded),
                    format=artifact.entry.format,
                    mime_type="text/csv" if artifact.entry.format == "csv" else "text/plain",
                    parse_status="parsed",
                    section_count=artifact.section_count,
                )
            )
        section_ids = tuple(
            f"{artifact_id}-s{index:02d}" for index in range(1, artifact.section_count + 1)
        )
        with database.session(write=True) as session:
            for index, section_id in enumerate(section_ids, start=1):
                start, end = section_bounds(artifact.line_count, index)
                session.add(
                    ArtifactSection(
                        id=section_id,
                        artifact_id=artifact_id,
                        sequence_index=index - 1,
                        content=section_text(artifact.content, index),
                        locator=section_locator(artifact.line_count, index),
                    )
                )
        artifacts.append(
            SeededArtifact(artifact_id=artifact_id, entry=artifact.entry, section_ids=section_ids)
        )
    return SeededDataset(
        assessment_id=ASSESSMENT_ID, release_id=release.id, artifacts=tuple(artifacts)
    )
