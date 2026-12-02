"""S8-04 tests for the framework-text layer (`analysis/framework_text.py`,
S8_SPEC §4.1/§4.2): official-text assembly goldens, the honest
`has_text`/text-missing flag, lifecycle-annotated targets, and the
snapshot's determinism — over a real seeded database.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from controlgauge_service.analysis.framework_text import (
    FrameworkTextError,
    snapshot_framework_text,
)
from controlgauge_service.db import initialize_database
from controlgauge_service.db.models import (
    CatalogRelease,
    Control,
    ControlEnhancement,
    ControlFamily,
    ControlParameter,
    ControlPart,
    Framework,
)


@pytest.fixture()
def env(tmp_path: Path) -> SimpleNamespace:
    database = initialize_database(tmp_path)
    return SimpleNamespace(database=database)


# --- seeding (one write transaction per level: the flush-order rule) ---------


def _seed(env: SimpleNamespace, *rows: Any) -> None:
    # One write transaction per DEPENDENCY LEVEL: cross-mapper flush order
    # ignores FKs (no declared relationships), so a parent and its child
    # must never share a transaction (the S7 seeding rule).
    with env.database.session(write=True) as session:
        for row in rows:
            session.add(row)


def _seed_release(env: SimpleNamespace, *, release_id: str = "rel-1") -> None:
    _seed(env, Framework(id="fw-1", name="Test Framework", version="rev5"))
    _seed(
        env,
        CatalogRelease(
            id=release_id,
            framework_id="fw-1",
            version="rev5",
            title="Test Release",
            source_format="oscal",
            source_file_name="catalog.json",
            source_sha256="0" * 64,
            license_notice="notice",
            attribution="attribution",
        ),
    )


def _control(
    control_id: str,
    identifier: str,
    title: str,
    *,
    position: int = 0,
    status: str | None = None,
) -> Control:
    return Control(
        id=control_id,
        framework_id="fw-1",
        catalog_release_id="rel-1",
        family_id=None,
        source_id=identifier.lower(),
        identifier=identifier,
        title=title,
        status=status,
        position=position,
    )


def _enhancement(
    enhancement_id: str,
    control_id: str,
    identifier: str,
    title: str,
    *,
    position: int = 0,
    status: str | None = None,
) -> ControlEnhancement:
    return ControlEnhancement(
        id=enhancement_id,
        control_id=control_id,
        catalog_release_id="rel-1",
        source_id=identifier.lower(),
        identifier=identifier,
        title=title,
        status=status,
        position=position,
    )


def _part(
    part_id: str,
    *,
    control_id: str | None = None,
    enhancement_id: str | None = None,
    parent_id: str | None = None,
    position: int = 0,
    prose: str | None = "prose",
) -> ControlPart:
    return ControlPart(
        id=part_id,
        catalog_release_id="rel-1",
        family_id=None,
        control_id=control_id,
        enhancement_id=enhancement_id,
        parent_id=parent_id,
        position=position,
        name="statement" if position == 0 else "guidance",
        source_id=None,
        label=None,
        title=None,
        prose=prose,
    )


def _targets(env: SimpleNamespace, release_id: str = "rel-1") -> list[Any]:
    with env.database.session() as session:
        return list(snapshot_framework_text(session, release_id).targets)


def _target(env: SimpleNamespace, release_id: str, enhancement_id: str | None) -> Any:
    for target in _targets(env, release_id):
        if target.enhancement_id == enhancement_id:
            return target
    raise AssertionError(f"target with enhancement_id={enhancement_id!r} not in snapshot")


class TestControlAssembly:
    def test_parts_flatten_in_preorder_position_order(self, env: SimpleNamespace) -> None:
        _seed_release(env)
        _seed(env, _control("c1", "AC-1", "Policy and Procedures"))
        _seed(
            env,
            # statement (pos 0) with two children, then guidance (pos 1):
            # the tree flattens statement, item-a, item-b, guidance —
            # source order, not the flat position numbers (which restart
            # per level in the importer).
            _part("p-stmt", control_id="c1", position=0, prose="statement prose"),
            _part("p-item-a", control_id="c1", parent_id="p-stmt", position=0, prose="item a"),
            _part("p-item-b", control_id="c1", parent_id="p-stmt", position=1, prose="item b"),
            _part("p-guid", control_id="c1", position=1, prose="guidance prose"),
        )

        target = _target(env, "rel-1", None)

        assert target.text == "statement prose\nitem a\nitem b\nguidance prose"
        assert target.has_text is True
        # A control's embedding input IS its assembled official text
        # (§4.2): the title rides separately.
        assert target.embedding_input == target.text
        assert target.title == "Policy and Procedures"
        assert target.identifier == "AC-1"
        assert target.enhancement_id is None
        assert target.control_id == "c1"
        assert target.subject_kind == "control"
        assert target.vector_subject_id == "c1"

    def test_title_and_identifier_ride_outside_the_assembled_text(
        self, env: SimpleNamespace
    ) -> None:
        _seed_release(env)
        _seed(env, _control("c1", "AC-1", "Audit Title Words"))
        _seed(env, _part("p1", control_id="c1"))
        target = _target(env, "rel-1", None)
        assert "audit" not in target.text  # title never mixed into the text
        assert target.title_tokens == frozenset({"audit", "title", "words"})

    def test_parameter_markers_stay_verbatim_and_parameters_are_not_resolved(
        self, env: SimpleNamespace
    ) -> None:
        _seed_release(env)
        prose = "Require [assignment: frequency] for [organization-defined systems]."
        _seed(env, _control("c1", "AC-1", "Title"))
        _seed(
            env,
            _part("p1", control_id="c1", prose=prose),
            ControlParameter(
                id="par-1",
                catalog_release_id="rel-1",
                control_id="c1",
                enhancement_id=None,
                position=0,
                source_id="ac-1_prm_1",
                label="frequency",
                guidelines=["Define the frequency."],
                select_how_many=None,
                choices=None,
            ),
        )

        target = _target(env, "rel-1", None)

        # Framework text is data: the marker survives verbatim, the
        # parameter's guidelines/choices are never invented into it (Q9).
        assert target.text == prose
        assert "[assignment: frequency]" in target.text

    def test_parts_without_prose_contribute_order_but_no_text(self, env: SimpleNamespace) -> None:
        _seed_release(env)
        _seed(env, _control("c1", "AC-1", "Title"))
        _seed(
            env,
            _part("p1", control_id="c1", position=0, prose="first"),
            _part("p2", control_id="c1", position=1, prose=None),
            _part("p3", control_id="c1", position=2, prose="third"),
        )
        target = _target(env, "rel-1", None)
        assert target.text == "first\nthird"

    def test_all_prose_null_is_text_missing(self, env: SimpleNamespace) -> None:
        _seed_release(env)
        _seed(env, _control("c1", "AC-1", "Title"))
        _seed(env, _part("p1", control_id="c1", prose=None))
        target = _target(env, "rel-1", None)
        assert target.text == ""
        assert target.has_text is False

    def test_no_parts_at_all_is_text_missing(self, env: SimpleNamespace) -> None:
        _seed_release(env)
        _seed(env, _control("c1", "AC-1", "Title"))
        target = _target(env, "rel-1", None)
        assert target.has_text is False
        assert target.embedding_input == ""
        assert target.title_tokens == frozenset({"title"})

    def test_whitespace_only_prose_is_honestly_text_missing(self, env: SimpleNamespace) -> None:
        _seed_release(env)
        _seed(env, _control("c1", "AC-1", "Title"))
        _seed(env, _part("p1", control_id="c1", prose="  \n "))
        target = _target(env, "rel-1", None)
        assert target.has_text is False

    def test_family_owned_parts_are_never_assembled_into_control_text(
        self, env: SimpleNamespace
    ) -> None:
        _seed_release(env)
        family_part = ControlPart(
            id="p-fam",
            catalog_release_id="rel-1",
            family_id="fam-1",
            control_id=None,
            enhancement_id=None,
            parent_id=None,
            position=0,
            name="overview",
            source_id=None,
            label=None,
            title=None,
            prose="family-level overview text",
        )
        _seed(
            env,
            ControlFamily(
                id="fam-1",
                framework_id="fw-1",
                catalog_release_id="rel-1",
                source_id="ac",
                identifier="AC",
                name="Access Control",
                position=0,
            ),
            _control("c1", "AC-1", "Title"),
        )
        _seed(env, family_part, _part("p1", control_id="c1"))
        target = _target(env, "rel-1", None)
        assert target.text == "prose"
        assert "family-level" not in target.text

    def test_orphan_parent_reference_is_treated_as_a_root(self, env: SimpleNamespace) -> None:
        # A parent_id pointing outside the owner's own parts (here: another
        # control's part — insertable by hand, structurally impossible from
        # the importer) is treated as a root — deterministic, never a crash.
        _seed_release(env)
        _seed(env, _control("c1", "AC-1", "Title"), _control("c2", "AC-2", "Other"))
        _seed(
            env,
            _part("p-other", control_id="c2", prose="other owner"),
            _part("p1", control_id="c1", parent_id="p-other", position=1, prose="second"),
            _part("p2", control_id="c1", position=0, prose="first"),
        )
        target = _target(env, "rel-1", None)
        assert target.text == "first\nsecond"


class TestEnhancementAssembly:
    def test_official_text_is_own_parts_only(self, env: SimpleNamespace) -> None:
        _seed_release(env)
        _seed(env, _control("c1", "AC-1", "Parent Title"))
        _seed(env, _enhancement("e1", "c1", "AC-1(1)", "Enhancement Title"))
        _seed(
            env,
            _part("p1", control_id="c1", prose="parent body text"),
            _part("pe1", enhancement_id="e1", prose="enhancement body text"),
        )

        target = _target(env, "rel-1", "e1")

        assert target.text == "enhancement body text"
        assert "parent body text" not in target.text
        assert target.has_text is True

    def test_embedding_input_prepends_parent_and_enhancement_titles(
        self, env: SimpleNamespace
    ) -> None:
        _seed_release(env)
        _seed(env, _control("c1", "AC-1", "Parent Title"))
        _seed(env, _enhancement("e1", "c1", "AC-1(1)", "Enhancement Title"))
        _seed(
            env,
            _part("p1", control_id="c1", prose="parent body text"),
            _part("pe1", enhancement_id="e1", prose="enhancement body text"),
        )

        target = _target(env, "rel-1", "e1")

        # §4.2: parent control TITLE + enhancement title + assembled
        # text; parent TEXT deliberately excluded so the enhancement's
        # vector distinguishes it from its parent (Q9).
        assert target.embedding_input == ("Parent Title\nEnhancement Title\nenhancement body text")
        assert "parent body text" not in target.embedding_input
        assert target.subject_kind == "enhancement"
        assert target.vector_subject_id == "e1"

    def test_parts_less_enhancement_is_text_missing_but_title_only_embeddable(
        self, env: SimpleNamespace
    ) -> None:
        # Documented §4.4 pin: the complete set is evaluated on the §4.2
        # embedding input, so a parts-less enhancement whose titles
        # survive HAS a title-only vector — while a parts-less control
        # (input = assembled text) has none. Lexically it is still
        # text-missing (has_text False, title tokens only).
        _seed_release(env)
        _seed(env, _control("c1", "AC-1", "Parent Title"))
        _seed(env, _enhancement("e1", "c1", "AC-1(1)", "Enhancement Title"))

        enhancement = _target(env, "rel-1", "e1")
        control = _target(env, "rel-1", None)

        assert enhancement.has_text is False
        assert enhancement.text == ""
        assert enhancement.embedding_input == "Parent Title\nEnhancement Title\n"
        assert control.has_text is False
        assert control.embedding_input == ""


class TestSnapshotShape:
    def test_lifecycle_annotated_targets_stay_candidates(self, env: SimpleNamespace) -> None:
        _seed_release(env)
        _seed(env, _control("c1", "AC-1", "Title", status="withdrawn"))
        _seed(env, _enhancement("e1", "c1", "AC-1(1)", "E Title", status="withdrawn"))
        _seed(env, _part("p1", control_id="c1"), _part("pe1", enhancement_id="e1"))
        targets = _targets(env)
        assert len(targets) == 2  # nothing filtered out (Q10 stays open)
        assert all(target.status == "withdrawn" for target in targets)

    def test_snapshot_order_is_deterministic_control_then_its_enhancements(
        self, env: SimpleNamespace
    ) -> None:
        _seed_release(env)
        _seed(
            env,
            _control("c2", "AC-2", "Second", position=1),
            _control("c1", "AC-1", "First", position=0),
        )
        _seed(
            env,
            _enhancement("e2b", "c2", "AC-2(2)", "E B", position=1),
            _enhancement("e2a", "c2", "AC-2(1)", "E A", position=0),
        )
        _seed(
            env,
            _part("p2", control_id="c2"),
            _part("p1", control_id="c1"),
            _part("pe2b", enhancement_id="e2b"),
            _part("pe2a", enhancement_id="e2a"),
        )
        identifiers = [target.identifier for target in _targets(env)]
        assert identifiers == ["AC-1", "AC-2", "AC-2(1)", "AC-2(2)"]

    def test_snapshot_is_repeatable_and_frozen(self, env: SimpleNamespace) -> None:
        _seed_release(env)
        _seed(env, _control("c1", "AC-1", "Title"))
        _seed(env, _part("p1", control_id="c1"))
        with env.database.session() as session:
            first = snapshot_framework_text(session, "rel-1")
            second = snapshot_framework_text(session, "rel-1")
        assert first == second
        assert first.framework_id == "fw-1"
        assert first.framework_version == "rev5"
        assert first.catalog_release_id == "rel-1"
        with pytest.raises(FrozenInstanceError):
            first.targets = ()  # type: ignore[misc]

    def test_tokens_derive_from_the_framework_text_layer(self, env: SimpleNamespace) -> None:
        _seed_release(env)
        _seed(env, _control("c1", "AC-1", "Access Control"))
        _seed(env, _part("p1", control_id="c1", prose="The policy is documented"))
        target = _target(env, "rel-1", None)
        assert target.title_tokens == frozenset({"access", "control"})
        assert target.text_tokens == frozenset({"policy", "documented"})

    def test_missing_release_fails_closed_with_the_sanitized_category(
        self, env: SimpleNamespace
    ) -> None:
        _seed_release(env)
        with env.database.session() as session:
            with pytest.raises(FrameworkTextError) as excinfo:
                snapshot_framework_text(session, "rel-nope")
        assert excinfo.value.category == "framework_data_missing"

    def test_error_type_refuses_unknown_categories(self) -> None:
        with pytest.raises(ValueError, match="unknown analysis failure category"):
            FrameworkTextError("made_up_category")

    def test_error_message_carries_no_text_content(self) -> None:
        # T-10: the typed error's message is the category alone.
        error = FrameworkTextError("framework_data_missing")
        assert str(error) == "framework_data_missing"
        assert "prose" not in str(error)
        assert "framework_data_missing" in repr(error)
        assert "prose" not in repr(error)
