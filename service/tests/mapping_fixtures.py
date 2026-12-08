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
one of the three lists: expected-vs-absent and unadjudicated-vs-absent
collide at base control (the discipline the expected/absent check has
always used), while unadjudicated-vs-expected collides per the S9-03c
director ruling -- identical identifiers, or one side a base control
and the other that control or one of its enhancements -- so two
different sibling enhancements coexist.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import zipfile
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Final, Literal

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
from controlgauge_service.evidence.parsers import (
    Section,
    parse_csv,
    parse_docx,
    parse_txt,
)

DATASET_DIR_NAME = "evaluation/mapping"
MANIFEST_FILENAME = "manifest.json"

MAX_MANIFEST_BYTES = 256 * 1024
MAX_ARTIFACT_BYTES = 64 * 1024
MIN_ARTIFACT_LINES = 30
MAX_ARTIFACT_LINES = 120

#: S9-02 ground-truth location modes. ``fixed_lines_15`` is the 1.1.0
#: convention, byte-for-byte; ``production`` seeds sections from the real
#: parsers chosen by the artifact format.
SECTIONING_FIXED: Final = "fixed_lines_15"
SECTIONING_PRODUCTION: Final = "production"
SECTIONING_MODES: tuple[str, ...] = (SECTIONING_FIXED, SECTIONING_PRODUCTION)

#: S9-03: closed set of per-expectation semantics tags. "PD-033" marks a
#: label that depends on the PROVISIONAL policy labelling rule, so the
#: owner can re-label those rows in bulk at gate G1.
SEMANTICS_TAGS: Final = ("PD-033",)

#: S9-02 anchor bounds and the sha256 prefix length reports carry (never
#: the anchor text itself).
MIN_ANCHOR_CHARS = 12
MAX_ANCHOR_CHARS = 300
ANCHOR_SHA256_PREFIX_CHARS = 12

#: Junction strings a production-mode straddling anchor may span (the
#: split_text separators). ``fixed_lines_15`` resolves through its exact
#: newline reconstruction instead -- no guessing there.
PRODUCTION_ANCHOR_JUNCTIONS: tuple[str, ...] = ("\n", "\n\n", " ")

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


class _Expectation(_Strict):
    """Shared optional provenance for every expectation row (S9-03):
    a short `rationale` explaining the label under the ratified
    definitions plus PD-033, and a closed-vocabulary `semantics` tag
    marking labels that depend on the PROVISIONAL PD-033 rule. Both are
    optional so the frozen 1.1.0 manifest loads unchanged."""

    rationale: str | None = Field(default=None, min_length=1, max_length=500)
    semantics: str | None = Field(default=None, min_length=1, max_length=50)

    @model_validator(mode="after")
    def _semantics_pairing(self) -> Any:
        if self.semantics is not None:
            if self.semantics not in SEMANTICS_TAGS:
                raise ValueError("unknown_semantics_tag")
            if self.rationale is None:
                raise ValueError("semantics_requires_rationale")
        return self


class ExpectedMapping(_Expectation):
    """One known-correct mapping: a location (EXACTLY ONE of
    `section_index` or `anchor` -- S9-02), a (control, enhancement|None)
    target pair, and the relationship the evidence supports. A
    section-index row carries its authored `section_locator` echo; an
    anchored row carries none -- its locator is derived from the section
    the anchor resolves to, never authored."""

    section_index: int | None = Field(default=None, ge=1)
    section_locator: str | None = Field(default=None, min_length=1, max_length=100)
    control_identifier: str = Field(min_length=1, max_length=IDENTIFIER_MAX)
    enhancement_identifier: str | None = Field(
        default=None, min_length=1, max_length=IDENTIFIER_MAX
    )
    relationship_type: str = Field(min_length=1, max_length=50)
    anchor: str | None = Field(
        default=None, min_length=MIN_ANCHOR_CHARS, max_length=MAX_ANCHOR_CHARS
    )

    @model_validator(mode="after")
    def _closed_relationship(self) -> ExpectedMapping:
        if self.relationship_type not in RELATIONSHIP_TYPES:
            raise ValueError("unknown_relationship_type")
        return self

    @model_validator(mode="after")
    def _exactly_one_location(self) -> ExpectedMapping:
        if (self.section_index is None) == (self.anchor is None):
            raise ValueError("expected_exactly_one_of_section_index_or_anchor")
        if self.anchor is not None:
            if self.section_locator is not None:
                raise ValueError("anchored_mapping_carries_no_authored_locator")
        elif self.section_locator is None:
            raise ValueError("section_index_mapping_requires_locator")
        return self


class ExpectedAbsent(_Expectation):
    """One wrong-mapping temptation: a location (EXACTLY ONE of
    `section_index` or `anchor` -- S9-02) plus a target identifier
    (control, or enhancement in `PARENT(n)` form) that must NOT be
    mapped there.

    `relationship_type` (S9-01) scopes the prohibition: `None` (the
    1.1.0 encoding) keeps the relationship-agnostic meaning -- ANY
    candidate on the (section, target) is a violation; when set, only a
    candidate carrying exactly that relationship is."""

    section_index: int | None = Field(default=None, ge=1)
    control_identifier: str = Field(min_length=1, max_length=IDENTIFIER_MAX)
    relationship_type: str | None = Field(default=None, min_length=1, max_length=50)
    anchor: str | None = Field(
        default=None, min_length=MIN_ANCHOR_CHARS, max_length=MAX_ANCHOR_CHARS
    )

    @model_validator(mode="after")
    def _closed_relationship(self) -> ExpectedAbsent:
        if self.relationship_type is not None and self.relationship_type not in RELATIONSHIP_TYPES:
            raise ValueError("unknown_relationship_type")
        return self

    @model_validator(mode="after")
    def _exactly_one_location(self) -> ExpectedAbsent:
        if (self.section_index is None) == (self.anchor is None):
            raise ValueError("expected_exactly_one_of_section_index_or_anchor")
        return self


class Unadjudicated(_Expectation):
    """One `(location, target)` the ground truth declines to adjudicate
    (S9-01): a candidate on it is neither a true nor a false positive --
    excluded from mapping precision's numerator and denominator and
    counted as an unadjudicated hit. The location is EXACTLY ONE of
    `section_index` or `anchor` (S9-02). The identifier uses the absent
    encoding: paren-free matches the candidate's control, parenthesized
    its enhancement. Overlap with `expected_mappings` or
    `expected_absent` on the same (section, base target) is refused."""

    section_index: int | None = Field(default=None, ge=1)
    control_identifier: str = Field(min_length=1, max_length=IDENTIFIER_MAX)
    anchor: str | None = Field(
        default=None, min_length=MIN_ANCHOR_CHARS, max_length=MAX_ANCHOR_CHARS
    )

    @model_validator(mode="after")
    def _exactly_one_location(self) -> Unadjudicated:
        if (self.section_index is None) == (self.anchor is None):
            raise ValueError("expected_exactly_one_of_section_index_or_anchor")
        return self


class DatasetArtifact(_Strict):
    file: str = Field(min_length=1, max_length=255)
    format: Literal["txt", "csv", "docx"]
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
    #: S9-02: how sections are cut for seeding and anchor resolution.
    #: ``fixed_lines_15`` (the default, the 1.1.0 convention) or
    #: ``production`` (the real parsers; section-index expectations are
    #: refused there -- ordinals are not stable).
    sectioning: Literal["fixed_lines_15", "production"] = SECTIONING_FIXED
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
    """One manifest entry plus its strict-validated file content, the
    raw bytes (the sha256/size identity), and the artifact's sections
    under its manifest's sectioning mode (the 15-line blocks for
    `fixed_lines_15` -- byte-for-byte the 1.1.0 convention -- or the
    real parser's sections for `production`). `split_anchors` carries
    the sha256-prefix + section-indices record of every anchored
    expectation that spans a boundary (S9-02: reported, never hidden;
    the anchor TEXT itself never leaves the loader)."""

    entry: DatasetArtifact
    content: str
    data: bytes
    line_count: int
    sections: tuple[Section, ...]
    sectioning: str = SECTIONING_FIXED
    split_anchors: tuple[tuple[str, tuple[int, ...]], ...] = ()

    @property
    def section_count(self) -> int:
        return len(self.sections)


def _fixed_line_sections(content: str, line_count: int) -> tuple[Section, ...]:
    """The 1.1.0 sections: fixed 15-line blocks with the canonical
    `lines X-Y` locators (identical to the seeding the frozen dataset
    has always received)."""
    return tuple(
        Section(section_text(content, index), section_locator(line_count, index))
        for index in range(1, section_count_for(line_count) + 1)
    )


_PRODUCTION_PARSERS = {
    "txt": parse_txt,
    "csv": parse_csv,
    "docx": parse_docx,
}

#: The two entries the real `parse_docx` requires, plus the fixed zip
#: timestamp that makes the build byte-deterministic (the built DOCX's
#: sha256 lands in the seeded artifact row, so two builds must agree).
_DOCX_CONTENT_TYPES = '<?xml version="1.0"?><Types/>'
_DOCX_ZIP_DATE_TIME = (2026, 1, 1, 0, 0, 0)
_MAX_SOURCE_PARAGRAPHS = 500
_MAX_SOURCE_PARAGRAPH_CHARS = 10_000


def _build_docx(paragraphs: list[tuple[str, int | None]]) -> bytes:
    """Deterministically build a minimal DOCX from checked-in JSON
    source paragraphs (`{"text": ..., "heading_level": 1|2|null}`) with
    the stdlib `zipfile` -- no binary fixture ever lands in git (S9-03).
    The output parses through the REAL `parse_docx`."""
    from xml.sax.saxutils import escape

    body: list[str] = []
    for text, level in paragraphs:
        escaped = escape(text)
        if level is not None:
            body.append(
                f'<w:p><w:pPr><w:pStyle w:val="Heading{level}"/></w:pPr>'
                f"<w:r><w:t>{escaped}</w:t></w:r></w:p>"
            )
        else:
            body.append(f"<w:p><w:r><w:t>{escaped}</w:t></w:r></w:p>")
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(body)}</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in (
            ("[Content_Types].xml", _DOCX_CONTENT_TYPES),
            ("word/document.xml", xml),
        ):
            info = zipfile.ZipInfo(name, date_time=_DOCX_ZIP_DATE_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, payload)
    return buffer.getvalue()


def _docx_source_bytes(base: Path, entry: DatasetArtifact) -> bytes:
    """A production DOCX artifact has no binary file in git: its bytes
    are built deterministically from the checked-in JSON source sitting
    beside the declared path (`<file>.json`, paragraphs + heading
    levels). The source is untrusted input handled the strict way:
    size-capped, shape-validated, fail-closed codes -- never a
    defaulted paragraph."""
    source = base / (entry.file + ".json")
    try:
        raw = source.read_bytes()
    except OSError:
        raise MappingDatasetError(f"artifact_source_unreadable: {entry.file}") from None
    if len(raw) > MAX_MANIFEST_BYTES:
        raise MappingDatasetError(f"artifact_source_too_large: {entry.file}")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise MappingDatasetError(f"artifact_source_invalid: {entry.file}") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("paragraphs"), list):
        raise MappingDatasetError(f"artifact_source_invalid: {entry.file}")
    paragraphs = payload["paragraphs"]
    if not 1 <= len(paragraphs) <= _MAX_SOURCE_PARAGRAPHS:
        raise MappingDatasetError(f"artifact_source_invalid: {entry.file}")
    parsed: list[tuple[str, int | None]] = []
    for item in paragraphs:
        if not isinstance(item, dict):
            raise MappingDatasetError(f"artifact_source_invalid: {entry.file}")
        text = item.get("text")
        level = item.get("heading_level")
        if not isinstance(text, str) or not text.strip() or len(text) > _MAX_SOURCE_PARAGRAPH_CHARS:
            raise MappingDatasetError(f"artifact_source_invalid: {entry.file}")
        if level is not None and (
            isinstance(level, bool) or not isinstance(level, int) or not 1 <= level <= 9
        ):
            raise MappingDatasetError(f"artifact_source_invalid: {entry.file}")
        parsed.append((text, level))
    return _build_docx(parsed)


_MIME_TYPES = {
    "txt": "text/plain",
    "csv": "text/csv",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def _production_sections(entry: DatasetArtifact, data: bytes) -> tuple[Section, ...]:
    """The REAL parser's sections for the artifact's format. A parse
    that is not cleanly `parsed` (partial/empty/failed) refuses the
    dataset -- ground truth must never ride a truncated sectioning."""
    result = _PRODUCTION_PARSERS[entry.format](data)
    if result.status != "parsed":
        raise MappingDatasetError(f"production_parse_failed: {entry.file}")
    return tuple(result.sections)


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


# --- S9-02: anchor resolution -------------------------------------------------------


@dataclass(frozen=True)
class AnchorResolution:
    """Where one anchored expectation sits: the 1-based sections it
    overlaps (exactly one normally; adjacent sections for an anchor that
    spans a boundary) and whether it is a SPLIT (spanning) anchor."""

    section_indices: tuple[int, ...]
    split: bool


def _joined_with_offsets(
    sections: tuple[Section, ...], junction: str
) -> tuple[str, tuple[tuple[int, int], ...]]:
    """The sections' contents joined with `junction`, plus each section's
    half-open char span in the joined text (1-based ordinals ride the
    caller's index)."""
    parts: list[str] = []
    offsets: list[tuple[int, int]] = []
    pos = 0
    for section in sections:
        offsets.append((pos, pos + len(section.content)))
        parts.append(section.content)
        pos += len(section.content) + len(junction)
    return junction.join(parts), tuple(offsets)


def resolve_anchor(
    anchor: str, sections: tuple[Section, ...], file: str, *, junctions: tuple[str, ...]
) -> AnchorResolution:
    """Resolve one anchor (already bounds-checked by the schema) against
    an artifact's sections, within that artifact only (the S9-01b rule).

    An anchor must occur EXACTLY ONCE in the sectioned text: fully
    inside one section, or spanning adjacent section boundaries (it then
    resolves to ALL overlapping sections and is a SPLIT -- the report
    lists it, and a candidate on any overlapping section satisfies the
    expectation). Refusals are specific: `anchor_not_unique` when the
    text occurs more than once, `anchor_not_found` when it cannot be
    located at all.

    `junctions` is the set of strings that may sit between two adjacent
    sections' contents in the underlying document. `fixed_lines_15`
    passes exactly `("\\n",)` -- the line blocks joined with newlines
    reconstruct the artifact text byte-for-byte, so resolution there is
    EXACT for any number of overlapping sections. Production passes the
    split_text separators (the parser does not expose source ranges, so
    a junction outside that set -- or an anchor spanning three or more
    production chunks -- refuses loudly rather than guessing)."""
    if not sections:
        raise MappingDatasetError(f"anchor_not_found: {file}")
    if sum(section.content.count(anchor) for section in sections) > 1:
        raise MappingDatasetError(f"anchor_not_unique: {file}")
    best: AnchorResolution | None = None
    for junction in junctions:
        joined, offsets = _joined_with_offsets(sections, junction)
        # The joined scan sees contained AND boundary-spanning
        # occurrences, so it is the uniqueness authority: a second
        # occurrence under any candidate junction refuses.
        occurrences = joined.count(anchor)
        if occurrences > 1:
            raise MappingDatasetError(f"anchor_not_unique: {file}")
        if occurrences == 1 and best is None:
            start = joined.index(anchor)
            end = start + len(anchor)
            overlapped = tuple(
                i
                for i, (section_start, section_end) in enumerate(offsets, 1)
                if section_start < end and start < section_end
            )
            best = AnchorResolution(section_indices=overlapped, split=len(overlapped) > 1)
    if best is None:
        raise MappingDatasetError(f"anchor_not_found: {file}")
    return best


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


def _unadjudicated_overlaps_mapped(unadj_target: str, mapped_target: str) -> bool:
    """The S9-03c director ruling, narrowly: an `unadjudicated` target
    collides with an `expected_mappings` target (same artifact, same
    resolved section) only when the identifiers are identical, or one
    side is a BASE CONTROL (paren-free) and the other is that control or
    one of its enhancements. Two DIFFERENT sibling enhancements (e.g.
    `IA-5(1)` mapped, `IA-5(6)` unadjudicated) do NOT collide -- they
    are distinct targets, and the matchers already treat parenthesized
    identifiers as exact enhancement matches. The expected-vs-absent
    base-collision discipline is unchanged (it keeps the coarser base
    rule)."""
    if unadj_target == mapped_target:
        return True
    unadj_is_base = "(" not in unadj_target
    mapped_is_base = "(" not in mapped_target
    if unadj_is_base and not mapped_is_base:
        return unadj_target == mapped_target.split("(", 1)[0]
    if mapped_is_base and not unadj_is_base:
        return mapped_target == unadj_target.split("(", 1)[0]
    return False


def _check_ground_truth(
    artifact: LoadedArtifact, sectioning: str
) -> tuple[tuple[str, tuple[int, ...]], ...]:
    """Cross-check one artifact's ground truth against its actual
    sections: every declared section must exist, every authored locator
    must be the canonical echo, every anchor must resolve (S9-02), no
    duplicated target pair, and no (section, target) claimed by more
    than one of the three disposition lists -- expected, absent,
    unadjudicated (S9-01). Expected-vs-absent and unadjudicated-vs-
    absent collide at base control (so `AC-2` and the `AC-2(7)`
    enhancement collide); unadjudicated-vs-expected collides per the
    S9-03c director ruling -- identical identifiers, or one side a base
    control and the other that control or one of its enhancements --
    so two different sibling enhancements do not collide. Returns the
    split-anchor records (sha256 prefix, section indices) the artifact's
    anchored expectations produced."""
    entry = artifact.entry
    file = entry.file
    all_rows: tuple[ExpectedMapping | ExpectedAbsent | Unadjudicated, ...] = (
        *entry.expected_mappings,
        *entry.expected_absent,
        *entry.unadjudicated,
    )
    if sectioning == SECTIONING_PRODUCTION:
        # Section ordinals are not stable under the real parsers.
        if any(row.section_index is not None for row in all_rows):
            raise MappingDatasetError(f"section_index_in_production_mode: {file}")
    anchor_texts = [row.anchor for row in all_rows if row.anchor is not None]
    if len(set(anchor_texts)) != len(anchor_texts):
        raise MappingDatasetError(f"anchor_duplicate: {file}")

    resolved: dict[int, tuple[int, ...]] = {}
    splits: list[tuple[str, tuple[int, ...]]] = []
    for ordinal, row in enumerate(all_rows):
        if row.section_index is not None:
            resolved[ordinal] = (row.section_index,)
            continue
        assert row.anchor is not None
        if (
            sectioning == SECTIONING_PRODUCTION
            and artifact.content
            and row.anchor not in artifact.content
        ):
            # The parsed-section view for TXT is verbatim; an anchor
            # absent from the raw text is a fabrication, never a split.
            raise MappingDatasetError(f"anchor_not_found: {file}")
        junctions: tuple[str, ...] = (
            ("\n",) if sectioning == SECTIONING_FIXED else PRODUCTION_ANCHOR_JUNCTIONS
        )
        resolution = resolve_anchor(row.anchor, artifact.sections, file, junctions=junctions)
        resolved[ordinal] = resolution.section_indices
        if resolution.split:
            digest = hashlib.sha256(row.anchor.encode("utf-8")).hexdigest()
            splits.append((digest[:ANCHOR_SHA256_PREFIX_CHARS], resolution.section_indices))
    seen_pairs: set[tuple[int, str, str | None]] = set()
    mapped_bases: set[tuple[int, str]] = set()
    # The unadjudicated-vs-expected collision runs on the mapped row's
    # TARGET identifier (the enhancement when one is declared, else the
    # control) per the S9-03c director ruling.
    mapped_targets: set[tuple[int, str]] = set()
    for ordinal, mapping in enumerate(entry.expected_mappings):
        sections = resolved[ordinal]
        if mapping.section_index is not None:
            index = mapping.section_index
            if index > artifact.section_count:
                raise MappingDatasetError(f"ground_truth_out_of_range: {file}")
            expected_locator = section_locator(artifact.line_count, index)
            if mapping.section_locator != expected_locator:
                raise MappingDatasetError(f"ground_truth_locator_mismatch: {file}")
        for index in sections:
            pair = (index, mapping.control_identifier, mapping.enhancement_identifier)
            if pair in seen_pairs:
                raise MappingDatasetError(f"ground_truth_duplicate: {file}")
            seen_pairs.add(pair)
            mapped_bases.add((index, mapping.control_identifier.split("(", 1)[0]))
            mapped_targets.add(
                (
                    index,
                    (
                        mapping.enhancement_identifier
                        if mapping.enhancement_identifier is not None
                        else mapping.control_identifier
                    ),
                )
            )
    absent_bases: set[tuple[int, str]] = set()
    for ordinal, absent in enumerate(entry.expected_absent):
        sections = resolved[len(entry.expected_mappings) + ordinal]
        if absent.section_index is not None and absent.section_index > artifact.section_count:
            raise MappingDatasetError(f"ground_truth_out_of_range: {file}")
        for index in sections:
            base = absent.control_identifier.split("(", 1)[0]
            if (index, base) in mapped_bases:
                raise MappingDatasetError(f"ground_truth_overlap: {file}")
            absent_bases.add((index, base))
    unadjudicated_exact: set[tuple[int, str]] = set()
    unadjudicated_bases: set[tuple[int, str]] = set()
    unadj_offset = len(entry.expected_mappings) + len(entry.expected_absent)
    for ordinal, item in enumerate(entry.unadjudicated):
        sections = resolved[unadj_offset + ordinal]
        if item.section_index is not None and item.section_index > artifact.section_count:
            raise MappingDatasetError(f"ground_truth_out_of_range: {file}")
        for index in sections:
            base = item.control_identifier.split("(", 1)[0]
            # Unadjudicated-vs-expected: the S9-03c director ruling
            # (identical identifiers, or base-vs-its-own-element only --
            # sibling enhancements coexist). Unadjudicated-vs-absent:
            # the base discipline, unchanged.
            if (index, base) in absent_bases or any(
                _unadjudicated_overlaps_mapped(item.control_identifier, target)
                for section_index, target in mapped_targets
                if section_index == index
            ):
                raise MappingDatasetError(f"ground_truth_overlap: {file}")
            if (index, item.control_identifier) in unadjudicated_exact or (
                index,
                base,
            ) in unadjudicated_bases:
                raise MappingDatasetError(f"ground_truth_duplicate: {file}")
            unadjudicated_exact.add((index, item.control_identifier))
            unadjudicated_bases.add((index, base))
    return tuple(splits)


def load_artifacts(root: Path | None = None) -> tuple[LoadedArtifact, ...]:
    """Every manifest entry with its file content, each file checked
    against the byte cap, the ASCII/UTF-8 discipline, and the 30-120 line
    band (text modes; a production DOCX is binary and skips the text
    checks), and each entry's ground truth cross-checked against the
    actual sections under the manifest's sectioning mode (spec section
    10.2/10.3, S9-02). One bad file refuses the whole dataset."""
    manifest = load_manifest(root)
    base = dataset_root() if root is None else root
    loaded: list[LoadedArtifact] = []
    for entry in manifest.artifacts:
        path = base / entry.file
        source = base / (entry.file + ".json")
        if (
            manifest.sectioning == SECTIONING_PRODUCTION
            and entry.format == "docx"
            and source.is_file()
        ):
            # S9-03: a production DOCX whose bytes are not in git is
            # built in memory from its checked-in JSON source. An
            # explicitly checked-in binary DOCX (no JSON sibling) still
            # loads as-is (the S9-02 probe fixtures do exactly that).
            data = _docx_source_bytes(base, entry)
        else:
            try:
                data = path.read_bytes()
            except OSError:
                raise MappingDatasetError(f"artifact_unreadable: {entry.file}") from None
        if len(data) > MAX_ARTIFACT_BYTES:
            raise MappingDatasetError(f"artifact_too_large: {entry.file}")
        binary = manifest.sectioning == SECTIONING_PRODUCTION and entry.format == "docx"
        content = ""
        line_count = 0
        if not binary:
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
        sections = (
            _production_sections(entry, data)
            if manifest.sectioning == SECTIONING_PRODUCTION
            else _fixed_line_sections(content, line_count)
        )
        artifact = LoadedArtifact(
            entry=entry,
            content=content,
            data=data,
            line_count=line_count,
            sections=sections,
            sectioning=manifest.sectioning,
        )
        splits = _check_ground_truth(artifact, manifest.sectioning)
        loaded.append(replace(artifact, split_anchors=splits))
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
    """One seeded artifact row plus its deterministic section ids and
    the exact sections that were seeded (content + locator per 1-based
    section -- the parser's for `production` sectioning), in order."""

    artifact_id: str
    entry: DatasetArtifact
    section_ids: tuple[str, ...]
    sections: tuple[Section, ...] = ()


@dataclass(frozen=True)
class SeededDataset:
    assessment_id: str
    release_id: str
    artifacts: tuple[SeededArtifact, ...]
    sectioning: str = SECTIONING_FIXED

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
    content and locator come from the artifact's resolved sections (the
    exact 15-line blocks and canonical echoes for `fixed_lines_15` --
    byte-for-byte the 1.1.0 seeding -- or the real parser's sections for
    `production`). One write transaction per dependency level."""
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
        with database.session(write=True) as session:
            session.add(
                Artifact(
                    id=artifact_id,
                    assessment_id=ASSESSMENT_ID,
                    filename=PurePosixPath(artifact.entry.file).name,
                    sha256_hash=hashlib.sha256(artifact.data).hexdigest(),
                    size_bytes=len(artifact.data),
                    format=artifact.entry.format,
                    mime_type=_MIME_TYPES[artifact.entry.format],
                    parse_status="parsed",
                    section_count=artifact.section_count,
                )
            )
        section_ids = tuple(
            f"{artifact_id}-s{index:02d}" for index in range(1, artifact.section_count + 1)
        )
        with database.session(write=True) as session:
            for index, (section_id, section) in enumerate(
                zip(section_ids, artifact.sections, strict=True), start=1
            ):
                session.add(
                    ArtifactSection(
                        id=section_id,
                        artifact_id=artifact_id,
                        sequence_index=index - 1,
                        content=section.content,
                        locator=section.locator,
                    )
                )
        artifacts.append(
            SeededArtifact(
                artifact_id=artifact_id,
                entry=artifact.entry,
                section_ids=section_ids,
                sections=artifact.sections,
            )
        )
    return SeededDataset(
        assessment_id=ASSESSMENT_ID,
        release_id=release.id,
        artifacts=tuple(artifacts),
        sectioning=loaded[0].sectioning,
    )
