"""S8-11-02 D6: the worst-case prompt-capacity regression over the REAL
shipped NIST 800-53 Rev5 text (PD-030).

Model-env-free: the session-scoped catalog template carries the real
imported release, the production `snapshot_framework_text` assembles the
official texts, and the top-8-longest-assembled targets ARE the retrieval
appetite's worst case (top_n=8, §5.5 caps included). The D2 accounting is
run through the pure builders in their most conservative offline form:
the estimate budget (the §5.5 char math) AND a tokenizer-mode derivation
that assumes the 4-chars-per-token fraction for every count PLUS the full
64-token apply-template-unavailable allowance — if the worst case fits
THAT, it fits any real tokenizer measurement the benchmark could produce.

The S8-10 measured band is pinned as the floor (29,156 chars): these
tests fail loudly if the shipped Rev5 text or the §5.5 caps ever shrink
the worst case below what S8-10 measured live.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from controlgauge_service import storage
from controlgauge_service.analysis.accounting import (
    ACCOUNTING_TEMPLATE_OVERHEAD_FALLBACK_TOKENS,
    estimate_account,
    tokenizer_account,
)
from controlgauge_service.analysis.framework_text import snapshot_framework_text
from controlgauge_service.analysis.prompt import (
    EVAL_CHARS_PER_TOKEN,
    EVAL_SECTION_CHAR_CAP,
    EVAL_TARGET_CHAR_CAP,
    SYSTEM_PROMPT,
    SuppliedTarget,
    effective_char_budget,
    render_user_prompt,
)
from controlgauge_service.db import Database, initialize_database
from controlgauge_service.db.models import CatalogRelease

#: The S8-10 live-measured floor for the top-8 worst case (run #2): the
#: assembled prompt over real Rev5 text has never measured below this.
MEASURED_WORST_CASE_FLOOR_CHARS = 29_156

#: The pre-PD-030 default context whose §5.5 budget could NOT fit the
#: worst case (the S8-10 finding) — the legacy boundary this batch must
#: preserve for non-accounting providers.
LEGACY_CONTEXT_TOKENS = 8_192

#: The ratified defaults (PD-030) under test here.
DEFAULT_CONTEXT_TOKENS = 16_384
OUTPUT_RESERVATION_TOKENS = 512

#: The evidence passage: the §5.5 section cap, fully used — the worst
#: case supplies the largest passage the assembly can ever produce.
SECTION_TEXT = "Evidence passage prose. " * (
    EVAL_SECTION_CHAR_CAP // len("Evidence passage prose. ") + 1
)


@pytest.fixture(scope="module")
def database(
    tmp_path_factory: pytest.TempPathFactory, catalog_template: Path
) -> Iterator[Database]:
    """The session-scoped catalog template (real imported Rev5 release),
    copied per module — the integration-module pattern (the session
    `seed_data_dir` helper is function-scoped)."""
    data_dir = tmp_path_factory.mktemp("mapping-capacity")
    shutil.copyfile(catalog_template, storage.database_path(data_dir))
    db = initialize_database(data_dir)
    try:
        yield db
    finally:
        db.dispose()


def _snapshot_targets(database: Database) -> Any:
    """The real shipped release's assembled snapshot (the current
    release; the template carries exactly the frameworks/ import)."""
    with database.session() as session:
        releases = list(session.scalars(select(CatalogRelease)).all())
        assert releases, "the catalog template carries no imported release"
        current = [release for release in releases if release.is_current]
        release = current[0] if current else releases[0]
        return snapshot_framework_text(session, release.id)


def _top8_targets(snapshot: Any) -> list[tuple[Any, Any | None]]:
    """The retrieval appetite's worst case: the 8 targets whose ASSEMBLED
    prompt block is longest. An enhancement target's block carries THREE
    capped texts (the outer control text, the enhancement text, and the
    parent control text AGAIN inside the bracket region — the A1
    rendering), so block weight counts the parent text twice; ranking by
    the target's own text alone would understate the real worst case
    (measured 22,760 vs the true ~53k).

    The tie-break is the business ``identifier`` — UNIQUE per target and
    imported verbatim from the catalog — never the uuid PKs: at the
    §5.5 caps the weight saturates (live count: 129 enhancement blocks
    tie at the 6,000 maximum), so a uuid tie-break would make the top-8
    a fresh random sample of that club on every database build (caught
    live in the S8-11-02 benchmark runs: 55,646 / 55,732 / 55,794 /
    55,749 chars across four builds of the identical template). Within
    the club the choice is deterministic but ARBITRARY — all members
    render bounded blocks — which is why the fit guarantee below is
    asserted against a selection-independent upper bound, not just the
    chosen 8."""
    by_pair = {(target.control_id, target.enhancement_id): target for target in snapshot.targets}

    def _block_weight(target: Any) -> int:
        if target.enhancement_id is not None:
            parent = by_pair[(target.control_id, None)]
            return min(len(parent.text), EVAL_TARGET_CHAR_CAP) * 2 + min(
                len(target.text), EVAL_TARGET_CHAR_CAP
            )
        return min(len(target.text), EVAL_TARGET_CHAR_CAP)

    with_text = [target for target in snapshot.targets if target.has_text]
    ranked = sorted(with_text, key=lambda t: (-_block_weight(t), t.identifier))
    top8 = ranked[:8]
    assert len(top8) == 8
    return [
        (target, by_pair[(target.control_id, None)] if target.enhancement_id else None)
        for target in top8
    ]


@pytest.fixture(scope="module")
def worst_case(database: Database) -> str:
    """The top-8-longest-assembled-targets user prompt over the real
    shipped Rev5 official text, with a full-cap evidence passage — the
    §5.5 appetite's absolute worst case, rendered by the production
    assembly path."""
    snapshot = _snapshot_targets(database)
    targets: list[SuppliedTarget] = []
    for order, (target, parent) in enumerate(_top8_targets(snapshot)):
        if target.enhancement_id is not None and parent is not None:
            targets.append(
                SuppliedTarget(
                    n=order + 1,
                    control_identifier=parent.identifier,
                    control_title=parent.title,
                    control_text=parent.text,
                    enhancement_identifier=target.identifier,
                    enhancement_title=target.title,
                    enhancement_text=target.text,
                    parent_control_text=parent.text,
                )
            )
        else:
            targets.append(
                SuppliedTarget(
                    n=order + 1,
                    control_identifier=target.identifier,
                    control_title=target.title,
                    control_text=target.text,
                )
            )
    return render_user_prompt(
        framework_name=snapshot.framework_id,
        framework_version=snapshot.framework_version,
        section_id="capacity-worst-case-section",
        locator="lines 1-15",
        section_text=SECTION_TEXT,
        targets=targets,
    )


def test_longest_rev5_top_n_prompt_fits_the_default_context(
    worst_case: str, database: Database
) -> None:
    """The ratified 16,384 default admits the REAL worst case: the
    measured-band floor holds, the §5.5 estimate budget (61,440 chars)
    fits, and the maximally conservative tokenizer-mode derivation (every
    count at the 4-chars-per-token fraction PLUS the full 64-token
    template allowance, against the 15,872 reserved budget) fits too.

    The fit guarantee is then made selection-independent: at the §5.5
    caps the block weight saturates (129 enhancement blocks tie at the
    6,000 maximum), so the chosen top-8 is an arbitrary — though
    deterministic — member of that club. The bound below renders the
    LARGEST block any target of this release could produce (max title
    lengths measured from the snapshot, all three texts at the cap) and
    asserts that even 8 of those PLUS the full-cap section fit both
    budgets — no top-8 draw can exceed them."""
    assert len(worst_case) >= MEASURED_WORST_CASE_FLOOR_CHARS
    estimate = estimate_account(user_prompt=worst_case, context_tokens=DEFAULT_CONTEXT_TOKENS)
    assert estimate.mode == "estimate"
    assert estimate.budget_tokens == 61_440
    assert estimate.fits is True

    def _floor_tokens(text: str) -> int:
        return -(-len(text) // EVAL_CHARS_PER_TOKEN)  # ceil at the §5.5 fraction

    conservative = tokenizer_account(
        system_tokens=_floor_tokens(SYSTEM_PROMPT),
        user_tokens=_floor_tokens(worst_case),
        templated_tokens=(
            _floor_tokens(SYSTEM_PROMPT)
            + _floor_tokens(worst_case)
            + ACCOUNTING_TEMPLATE_OVERHEAD_FALLBACK_TOKENS
        ),
        context_tokens=DEFAULT_CONTEXT_TOKENS,
        max_output_tokens=OUTPUT_RESERVATION_TOKENS,
    )
    assert conservative.mode == "tokenizer"
    assert conservative.budget_tokens == DEFAULT_CONTEXT_TOKENS - OUTPUT_RESERVATION_TOKENS
    assert conservative.fits is True

    # --- the selection-independent upper bound (any 8 of this release) ---
    snapshot = _snapshot_targets(database)
    with_text = [target for target in snapshot.targets if target.has_text]
    max_control_title = max(len(target.title) for target in with_text)
    max_enhancement_title = max(
        (len(target.title) for target in with_text if target.enhancement_id is not None),
        default=0,
    )
    max_identifier = max(len(target.identifier) for target in with_text)
    heaviest_control = render_user_prompt(
        framework_name="",
        framework_version="",
        section_id="",
        locator="",
        section_text="",
        targets=[
            SuppliedTarget(
                n=1,
                control_identifier="C" * max_identifier,
                control_title="T" * max_control_title,
                control_text="x" * EVAL_TARGET_CHAR_CAP,
            )
        ],
    )
    heaviest_enhancement = render_user_prompt(
        framework_name="",
        framework_version="",
        section_id="",
        locator="",
        section_text="",
        targets=[
            SuppliedTarget(
                n=1,
                control_identifier="C" * max_identifier,
                control_title="T" * max_control_title,
                control_text="x" * EVAL_TARGET_CHAR_CAP,
                enhancement_identifier="E" * max_identifier,
                enhancement_title="T" * max_enhancement_title,
                enhancement_text="x" * EVAL_TARGET_CHAR_CAP,
                parent_control_text="x" * EVAL_TARGET_CHAR_CAP,
            )
        ],
    )
    # The empty-prompt render carries the fixed template text and the
    # full-cap evidence passage; blocks join with single newlines. The
    # heaviest-block renders above each carry the same fixed boilerplate,
    # so the block itself is the difference against the empty render.
    fixed = len(
        render_user_prompt(
            framework_name=snapshot.framework_id,
            framework_version=snapshot.framework_version,
            section_id="capacity-worst-case-section",
            locator="lines 1-15",
            section_text=SECTION_TEXT,
            targets=[],
        )
    )
    base = len(
        render_user_prompt(
            framework_name="",
            framework_version="",
            section_id="",
            locator="",
            section_text="",
            targets=[],
        )
    )
    block_max = max(len(heaviest_control) - base, len(heaviest_enhancement) - base)
    total_max = fixed + 8 * block_max + 7
    assert total_max <= 61_440, f"upper bound {total_max} exceeds the §5.5 budget"
    bounded = tokenizer_account(
        system_tokens=_floor_tokens(SYSTEM_PROMPT),
        user_tokens=_floor_tokens("x" * total_max),
        templated_tokens=(
            _floor_tokens(SYSTEM_PROMPT)
            + _floor_tokens("x" * total_max)
            + ACCOUNTING_TEMPLATE_OVERHEAD_FALLBACK_TOKENS
        ),
        context_tokens=DEFAULT_CONTEXT_TOKENS,
        max_output_tokens=OUTPUT_RESERVATION_TOKENS,
    )
    assert bounded.fits is True


def test_assembled_prompt_contains_full_capped_texts_for_the_top_n(
    database: Database, worst_case: str
) -> None:
    """No silent truncation beyond the §5.5 caps: every supplied target's
    capped official text (the parent's twice for an enhancement block —
    outer + bracket) and the capped evidence passage appear VERBATIM in
    the assembled prompt — the caps are the only shaping (D4)."""
    snapshot = _snapshot_targets(database)
    for target, parent in _top8_targets(snapshot):
        if target.enhancement_id is not None and parent is not None:
            assert parent.text[:EVAL_TARGET_CHAR_CAP] in worst_case
            assert target.text[:EVAL_TARGET_CHAR_CAP] in worst_case
        else:
            assert target.text[:EVAL_TARGET_CHAR_CAP] in worst_case
    assert SECTION_TEXT[:EVAL_SECTION_CHAR_CAP] in worst_case


def test_char_budget_refusal_boundary_unchanged_for_legacy_path(worst_case: str) -> None:
    """The S8-10 finding preserved for non-accounting providers: at the
    pre-PD-030 8,192 default the legacy §5.5 budget (28,672 chars) still
    refuses the real worst case — the char path was never weakened."""
    legacy_budget = effective_char_budget(LEGACY_CONTEXT_TOKENS)
    assert legacy_budget == 28_672
    assert len(worst_case) > legacy_budget
    legacy = estimate_account(user_prompt=worst_case, context_tokens=LEGACY_CONTEXT_TOKENS)
    assert legacy.mode == "estimate"
    assert legacy.budget_tokens == 28_672
    assert legacy.fits is False
