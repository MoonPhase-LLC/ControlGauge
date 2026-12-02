"""The framework-text layer: official-text assembly + the run's target
snapshot (S8_SPEC §4.1, §4.2).

The assessment's pinned `catalog_release_id` selects the release; the run
snapshots every target of that release once, at claim time, and every
later stage reads from the snapshot (no mid-run drift). Pure reads + pure
assembly — no provider calls, no writes.

Assembly rules pinned here (S8_SPEC §4.1, owner ruling Q9):

- A **target** is a control (pair `(control_id, None)`) or a control
  enhancement (pair `(control_id, enhancement_id)`) of the release.
- A control's official text is the prose of its own `control_part` rows —
  the whole `parent_id` tree flattened in source `position` order (a
  pre-order walk: each part before its children, siblings ordered by
  `position`) — joined with `"\n"`. Enhancement text is assembled the
  same way from the enhancement's own parts. `title` and `identifier`
  always ride separately (they are fields of `TargetText`, never mixed
  into the assembled text). Parameter-insertion markers stay verbatim in
  the prose; `control_parameter` rows are never resolved into the text
  (framework text is data; V0.1 invents no parameter values).
- `EMBEDDING_PREPROCESSING_VERSION` (embedindex) covers the §4.2 input
  rule on top of the assembled text: a control's embedding input is its
  assembled official text; an enhancement's embedding input prepends the
  parent control TITLE and the enhancement title (parent TEXT is
  deliberately excluded so an enhancement's vector distinguishes it from
  its parent — provisional, owner-gated with Q9).
- A target with empty assembled text (no parts, or all-prose-NULL) is
  `text_missing` (`has_text` is False): never silently excluded — it
  stays lexical-path eligible via its title tokens, and if supplied, its
  section fails with `framework_data_missing` at evaluation (A2; the
  evaluation-side failure is S8-05's — this layer only exposes the honest
  flag).
- Lifecycle-annotated targets (non-NULL source `status`, e.g.
  `withdrawn`) stay candidates: the status rides verbatim on the target
  and nothing here filters on it (owner question Q10 covers exclusion).

T-10: nothing here logs, and the module's error carries a fixed sanitized
category — never assembled text.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from controlgauge_service.db.models import (
    ANALYSIS_FAILURE_CATEGORIES,
    CatalogRelease,
    Control,
    ControlEnhancement,
    ControlPart,
)

from .lexical import tokenize

__all__ = [
    "FrameworkTextError",
    "FrameworkTextSnapshot",
    "TargetText",
    "snapshot_framework_text",
]


class FrameworkTextError(Exception):
    """A framework-text failure with a fixed sanitized category (T-10).

    The category is validated against the closed
    `ANALYSIS_FAILURE_CATEGORIES` vocabulary at construction, so an
    unmapped failure cannot reach a persistence or route layer under a
    made-up name. This layer only ever raises `framework_data_missing`:
    the run-level guard that keeps an absent release from reaching here
    is S8-05's (spec §4.5/§7.2).
    """

    def __init__(self, category: str) -> None:
        if category not in ANALYSIS_FAILURE_CATEGORIES:
            raise ValueError(f"unknown analysis failure category: {category!r}")
        self.category = category
        super().__init__(category)


@dataclass(frozen=True)
class TargetText:
    """One target of the release with its assembled official text.

    `text` is the §4.1 official text (the target's own part prose in
    source order); `embedding_input` is the §4.2 embedding text (control:
    the official text; enhancement: parent control title + enhancement
    title + official text). `title_tokens`/`text_tokens` are derived once
    here so every section's lexical scoring reads the same token sets —
    the tokens come FROM this layer, never re-derived per consumer.
    """

    control_id: str
    #: None = control-only target.
    enhancement_id: str | None
    identifier: str
    title: str
    #: Source lifecycle status verbatim (e.g. `withdrawn`); None when the
    #: source states none. Carried, never filtered on (Q10 open).
    status: str | None
    text: str
    embedding_input: str
    title_tokens: frozenset[str] = field(init=False)
    text_tokens: frozenset[str] = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "title_tokens", tokenize(self.title))
        object.__setattr__(self, "text_tokens", tokenize(self.text))

    @property
    def has_text(self) -> bool:
        """The honest text-missing flag (A2): False when the assembled
        official text is blank. A text-missing target is never silently
        dropped — it stays lexical-eligible via its title tokens."""
        return bool(self.text.strip())

    @property
    def subject_kind(self) -> str:
        """The `embedding_vector.subject_kind` value for this target."""
        return "enhancement" if self.enhancement_id is not None else "control"

    @property
    def vector_subject_id(self) -> str:
        """The `embedding_vector.subject_id` for this target (the
        enhancement's own id, or the control's id for a control-only
        target)."""
        return self.enhancement_id if self.enhancement_id is not None else self.control_id


@dataclass(frozen=True)
class FrameworkTextSnapshot:
    """The run's framework-text identity: the pinned release plus every
    target of it, assembled once. Immutable for the run."""

    catalog_release_id: str
    framework_id: str
    framework_version: str
    #: Every control and enhancement of the release. Order is
    #: deterministic (controls by `(position, id)`; each control followed
    #: by its enhancements by `(position, id)`) — retrieval re-sorts by
    #: score, but the snapshot order itself is pinned and tested.
    targets: tuple[TargetText, ...]


def snapshot_framework_text(session: Session, catalog_release_id: str) -> FrameworkTextSnapshot:
    """Assemble the snapshot for one catalog release (§4.1). Pure reads on
    the given session — the caller owns the transaction scope (S8-05 may
    snapshot inside the claim transaction)."""
    release: Any = session.get(CatalogRelease, catalog_release_id)
    if release is None:
        raise FrameworkTextError("framework_data_missing")

    controls: list[Control] = list(
        session.scalars(
            select(Control)
            .where(Control.catalog_release_id == catalog_release_id)
            .order_by(Control.position, Control.id)
        ).all()
    )
    enhancements: list[ControlEnhancement] = list(
        session.scalars(
            select(ControlEnhancement)
            .where(ControlEnhancement.catalog_release_id == catalog_release_id)
            .order_by(ControlEnhancement.position, ControlEnhancement.id)
        ).all()
    )
    parts: Sequence[ControlPart] = session.scalars(
        select(ControlPart).where(ControlPart.catalog_release_id == catalog_release_id)
    ).all()

    parts_by_control: dict[str, list[ControlPart]] = {}
    parts_by_enhancement: dict[str, list[ControlPart]] = {}
    for part in parts:
        if part.control_id is not None:
            parts_by_control.setdefault(part.control_id, []).append(part)
        elif part.enhancement_id is not None:
            parts_by_enhancement.setdefault(part.enhancement_id, []).append(part)
        # Family-owned parts are family-level text, not a target's
        # official text — deliberately not assembled here.

    # Enhancements grouped under their parent control, preserving the
    # query's (position, id) order — the snapshot walks one control at a
    # time (each control target followed by its enhancement targets).
    enhancements_by_control: dict[str, list[ControlEnhancement]] = {}
    for enhancement in enhancements:
        enhancements_by_control.setdefault(enhancement.control_id, []).append(enhancement)

    targets: list[TargetText] = []
    for control in controls:
        control_text = _assemble_official_text(parts_by_control.get(control.id, []))
        targets.append(
            TargetText(
                control_id=control.id,
                enhancement_id=None,
                identifier=control.identifier,
                title=control.title,
                status=control.status,
                text=control_text,
                # §4.2: a control's embedding input IS its assembled
                # official text (the title rides separately).
                embedding_input=control_text,
            )
        )
        for enhancement in enhancements_by_control.get(control.id, []):
            # The grouping guarantees enhancement.control_id == control.id;
            # the parent control IS `control` (FK-RESTRICT backs this).
            text = _assemble_official_text(parts_by_enhancement.get(enhancement.id, []))
            targets.append(
                TargetText(
                    control_id=control.id,
                    enhancement_id=enhancement.id,
                    identifier=enhancement.identifier,
                    title=enhancement.title,
                    status=enhancement.status,
                    text=text,
                    # §4.2: parent TITLE + enhancement title + assembled
                    # text; parent TEXT deliberately excluded.
                    embedding_input="\n".join((control.title, enhancement.title, text)),
                )
            )

    return FrameworkTextSnapshot(
        catalog_release_id=catalog_release_id,
        framework_id=release.framework_id,
        framework_version=release.version,
        targets=tuple(targets),
    )


def _assemble_official_text(parts: Sequence[ControlPart]) -> str:
    """Flatten one owner's `control_part` tree into its official text.

    Pre-order walk of the `parent_id` tree (each part before its
    children), siblings ordered by `(position, id)` — the source
    `position` order; the importer assigns positions per level and writes
    parents before children, so this reconstruction is the source order.
    Prose values are joined with `"\n"`; parts without prose contribute
    order but no text. A `parent_id` pointing outside the owner's own
    parts (structurally impossible from the importer; insertable by hand)
    is treated as a root — deterministic, never a crash.
    """
    by_parent: dict[str | None, list[ControlPart]] = {}
    ids = {part.id for part in parts}
    for part in parts:
        parent: str | None = part.parent_id if part.parent_id in ids else None
        by_parent.setdefault(parent, []).append(part)

    prose: list[str] = []

    def walk(node_parts: list[ControlPart]) -> None:
        for part in sorted(node_parts, key=lambda p: (p.position, p.id)):
            if part.prose is not None:
                prose.append(part.prose)
            walk(by_parent.get(part.id, []))

    walk(by_parent.get(None, []))
    return "\n".join(prose)
