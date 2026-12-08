"""S9-04 (PD-032): OSCAL parameter rendering in framework text.

`snapshot_framework_text` renders `{{ insert: param, <id> }}` markers
from the stored official `control_parameter` fields:

- label -> ``[Assignment: organization-defined <label>]`` (no doubled
  prefix when the label already carries one);
- select -> ``[Selection (one or more): c1; c2]`` /
  ``[Selection: c1; c2]`` (single-choice form PROVISIONAL per PD-032);
- choices render recursively, depth bound 4, deeper markers verbatim +
  counted;
- a marker whose parameter row is missing (or whose parameter has
  neither label nor choices) stays verbatim + counted;
- never substituted: parameter values, guidelines, or anything not in
  label/choices.

The catalog-wide test pins the honesty equality over the REAL shipped
Rev5 release: every marker still visible in the assembled text is
exactly the ones the counters report (expected 0/0 given the data —
asserted as the equality, never as a magic number).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from controlgauge_service.analysis.framework_text import (
    ParamRenderCounters,
    snapshot_framework_text,
)
from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.models import CatalogRelease, ControlParameter
from controlgauge_service.oscal import INSERT_PARAM

from .conftest import SeedDataDir
from .test_analysis_framework_text import (
    _control,
    _enhancement,
    _part,
    _seed,
    _seed_release,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def env(tmp_path: Path) -> SimpleNamespace:
    database = initialize_database(tmp_path)
    return SimpleNamespace(database=database)


def _seed_param(
    env: SimpleNamespace,
    source_id: str,
    *,
    label: str | None = None,
    select_how_many: str | None = None,
    choices: list[str] | None = None,
    guidelines: list[str] | None = None,
    control_id: str = "c1",
) -> None:
    _seed(
        env,
        ControlParameter(
            id=f"par-{source_id}",
            catalog_release_id="rel-1",
            control_id=control_id,
            enhancement_id=None,
            position=0,
            source_id=source_id,
            label=label,
            guidelines=guidelines,
            select_how_many=select_how_many,
            choices=choices,
        ),
    )


def _seed_prose(env: SimpleNamespace, prose: str) -> None:
    _seed_release(env)
    _seed(env, _control("c1", "AC-1", "Title"))
    _seed(env, _part("p1", control_id="c1", prose=prose))


def _snapshot(env: SimpleNamespace) -> Any:
    with env.database.session() as session:
        return snapshot_framework_text(session, "rel-1")


# --- the rendering rules, one per test ----------------------------------------------


def test_label_param_renders_assignment(env: SimpleNamespace) -> None:
    _seed_prose(env, "Set {{ insert: param, p1 }} appropriately.")
    _seed_param(env, "p1", label="frequency")
    snapshot = _snapshot(env)
    target = snapshot.targets[0]
    assert target.text == "Set [Assignment: organization-defined frequency] appropriately."
    assert snapshot.param_counters == ParamRenderCounters(0, 0)


def test_label_with_existing_prefix_is_not_doubled(env: SimpleNamespace) -> None:
    _seed_prose(env, "Disseminate to {{ insert: param, p1 }}.")
    _seed_param(env, "p1", label="organization-defined personnel or roles")
    snapshot = _snapshot(env)
    assert snapshot.targets[0].text == (
        "Disseminate to [Assignment: organization-defined personnel or roles]."
    )


def test_select_one_or_more_renders_the_verified_form(env: SimpleNamespace) -> None:
    _seed_prose(env, "Apply {{ insert: param, p1 }} consistently.")
    _seed_param(
        env,
        "p1",
        select_how_many="one-or-more",
        choices=["organization-level", "mission/business process-level", "system-level"],
    )
    snapshot = _snapshot(env)
    assert snapshot.targets[0].text == (
        "Apply [Selection (one or more): organization-level; "
        "mission/business process-level; system-level] consistently."
    )


def test_select_without_how_many_renders_the_provisional_single_form(
    env: SimpleNamespace,
) -> None:
    _seed_prose(env, "Choose {{ insert: param, p1 }}.")
    _seed_param(env, "p1", select_how_many=None, choices=["weekly", "monthly"])
    snapshot = _snapshot(env)
    assert snapshot.targets[0].text == "Choose [Selection: weekly; monthly]."


def test_nested_insert_inside_choices_renders_recursively(env: SimpleNamespace) -> None:
    _seed_prose(env, "Configure {{ insert: param, s1 }}.")
    _seed_param(
        env, "s1", select_how_many="one-or-more", choices=["{{ insert: param, p1 }}", "plain"]
    )
    _seed_param(env, "p1", label="frequency")
    snapshot = _snapshot(env)
    assert snapshot.targets[0].text == (
        "Configure [Selection (one or more): "
        "[Assignment: organization-defined frequency]; plain]."
    )
    assert snapshot.param_counters == ParamRenderCounters(0, 0)


def test_depth_bound_leaves_deeper_markers_verbatim_and_counts_them(
    env: SimpleNamespace,
) -> None:
    """A select chain five levels deep: the fifth level's marker sits at
    render depth 4 (the bound) and stays verbatim, counted."""
    _seed_prose(env, "Configure {{ insert: param, s1 }}.")
    _seed_param(env, "s1", select_how_many="one-or-more", choices=["{{ insert: param, s2 }}"])
    _seed_param(env, "s2", select_how_many="one-or-more", choices=["{{ insert: param, s3 }}"])
    _seed_param(env, "s3", select_how_many="one-or-more", choices=["{{ insert: param, s4 }}"])
    _seed_param(env, "s4", select_how_many="one-or-more", choices=["{{ insert: param, s5 }}"])
    _seed_param(env, "s5", select_how_many="one-or-more", choices=["deepest"])
    snapshot = _snapshot(env)
    text = snapshot.targets[0].text
    # Levels 1-4 rendered; the level-5 marker left verbatim, counted.
    assert text.count("{{ insert: param, s5 }}") == 1
    assert "[Selection (one or more): deepest]" not in text
    assert snapshot.param_counters == ParamRenderCounters(0, 1)


def test_missing_param_row_stays_verbatim_and_counts(env: SimpleNamespace) -> None:
    _seed_prose(env, "Set {{ insert: param, missing }} appropriately.")
    snapshot = _snapshot(env)
    assert snapshot.targets[0].text == "Set {{ insert: param, missing }} appropriately."
    assert snapshot.param_counters == ParamRenderCounters(1, 0)


def test_param_with_neither_label_nor_choices_stays_verbatim_and_counts(
    env: SimpleNamespace,
) -> None:
    _seed_prose(env, "Set {{ insert: param, p1 }} appropriately.")
    _seed_param(env, "p1", guidelines=["Define the frequency."])
    snapshot = _snapshot(env)
    assert snapshot.targets[0].text == "Set {{ insert: param, p1 }} appropriately."
    # The guidelines text is NEVER substituted into the framework text.
    assert "Define the frequency." not in snapshot.targets[0].text
    assert snapshot.param_counters == ParamRenderCounters(1, 0)


def test_text_without_markers_is_returned_unchanged(env: SimpleNamespace) -> None:
    prose = "Require [assignment: frequency] for [organization-defined systems]."
    _seed_prose(env, prose)
    _seed_param(env, "p1", label="frequency")
    snapshot = _snapshot(env)
    assert snapshot.targets[0].text == prose
    assert snapshot.param_counters == ParamRenderCounters(0, 0)


def test_rendering_is_deterministic(env: SimpleNamespace) -> None:
    _seed_prose(env, "Set {{ insert: param, p1 }} and {{ insert: param, s1 }}.")
    _seed_param(env, "p1", label="frequency")
    _seed_param(env, "s1", select_how_many="one-or-more", choices=["{{ insert: param, p1 }}"])
    first = _snapshot(env)
    second = _snapshot(env)
    assert [t.text for t in first.targets] == [t.text for t in second.targets]
    assert [t.embedding_input for t in first.targets] == [t.embedding_input for t in second.targets]
    assert first.param_counters == second.param_counters


def test_enhancement_embedding_input_sees_the_rendered_text(env: SimpleNamespace) -> None:
    """The embedding index must see the rendered text too: an
    enhancement's §4.2 input is parent title + enhancement title + the
    RENDERED official text (the D-023 preprocessing identity bumped to
    version 3 for exactly this)."""
    _seed_release(env)
    _seed(env, _control("c1", "AC-1", "Title"))
    _seed(env, _enhancement("e1", "c1", "AC-1(1)", "Enhancement Title"))
    _seed(env, _part("p1", enhancement_id="e1", prose="Set {{ insert: param, p1 }}."))
    _seed_param(env, "p1", label="frequency")
    snapshot = _snapshot(env)
    enhancement = next(t for t in snapshot.targets if t.enhancement_id is not None)
    assert "[Assignment: organization-defined frequency]" in enhancement.text
    assert "[Assignment: organization-defined frequency]" in enhancement.embedding_input
    assert "{{ insert: param" not in enhancement.embedding_input


# --- catalog-wide over the pinned Rev5 release ---------------------------------------


@pytest.fixture()
def catalog_database(tmp_path: Path, seed_data_dir: SeedDataDir) -> Iterator[Database]:
    db = initialize_database(seed_data_dir(tmp_path / "data"))
    try:
        yield db
    finally:
        db.dispose()


def _current_release(database: Database) -> CatalogRelease:
    with database.session() as session:
        releases = list(session.scalars(select(CatalogRelease)).all())
        current = [release for release in releases if release.is_current]
        return (current or releases)[0]


def test_catalog_wide_no_unaccounted_markers_remain(
    catalog_database: Database, capsys: pytest.CaptureFixture[str]
) -> None:
    """Over the REAL shipped Rev5 release: after assembly, ZERO raw
    `{{ insert: param` markers remain except exactly the counted
    unresolved/depth-exceeded ones. The equality is the assertion — the
    counts are printed, never assumed."""
    release = _current_release(catalog_database)
    with catalog_database.session() as session:
        snapshot = snapshot_framework_text(session, release.id)
    raw_in_text = sum(len(INSERT_PARAM.findall(t.text)) for t in snapshot.targets)
    raw_in_embedding = sum(len(INSERT_PARAM.findall(t.embedding_input)) for t in snapshot.targets)
    counters = snapshot.param_counters
    accounted = counters.unresolved_params + counters.depth_exceeded_params
    print(
        f"\ncatalog-wide parameter rendering (release {release.id}): "
        f"targets={len(snapshot.targets)} "
        f"raw markers remaining: text={raw_in_text} embedding_input={raw_in_embedding} "
        f"counters: unresolved={counters.unresolved_params} "
        f"depth_exceeded={counters.depth_exceeded_params}"
    )
    assert raw_in_text == counters.unresolved_params
    assert raw_in_embedding == counters.unresolved_params
    assert accounted == 0
    assert snapshot.param_counters.unresolved_params == 0
    assert snapshot.param_counters.depth_exceeded_params == 0


def test_catalog_wide_rendering_is_deterministic(catalog_database: Database) -> None:
    release = _current_release(catalog_database)
    with catalog_database.session() as session:
        first = snapshot_framework_text(session, release.id)
    with catalog_database.session() as session:
        second = snapshot_framework_text(session, release.id)
    assert [t.text for t in first.targets] == [t.text for t in second.targets]
    assert first.param_counters == second.param_counters


def test_ac1_smoke_renders_the_official_presentation(catalog_database: Database) -> None:
    """The NIST OSCAL example page's verbatim AC-1 presentation, from the
    stored lowercase fields: the Assignment and the one-or-more Selection
    forms (the page capitalises the choices only for display; choices
    render exactly as stored)."""
    release = _current_release(catalog_database)
    with catalog_database.session() as session:
        snapshot = snapshot_framework_text(session, release.id)
    ac1 = next(t for t in snapshot.targets if t.identifier == "AC-1")
    assert "[Assignment: organization-defined personnel or roles]" in ac1.text
    assert (
        "[Selection (one or more): organization-level; "
        "mission/business process-level; system-level]" in ac1.text
    )


def test_catalog_wide_no_guidelines_text_substituted(catalog_database: Database) -> None:
    """Never substituted: no assembled text contains a parameter's
    guidelines strings (spot-checked exhaustively over the release's
    guideline lists that name no control vocabulary)."""
    release = _current_release(catalog_database)
    with catalog_database.session() as session:
        snapshot = snapshot_framework_text(session, release.id)
        parameters = list(
            session.scalars(
                select(ControlParameter).where(ControlParameter.catalog_release_id == release.id)
            ).all()
        )
    all_text = "\n".join(target.text for target in snapshot.targets)
    checked = 0
    for parameter in parameters:
        for guideline in parameter.guidelines or []:
            # A guideline that quotes the requirement prose itself would
            # legitimately appear; only distinctive long guidelines prove
            # substitution, so the check uses >= 40-char guidelines.
            if len(guideline) >= 40:
                assert guideline not in all_text, parameter.source_id
                checked += 1
    print(f"\nguideline non-substitution checked over {checked} long guidelines")
    assert checked > 0
