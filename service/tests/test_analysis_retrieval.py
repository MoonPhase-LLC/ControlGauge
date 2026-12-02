"""S8-04 golden tests for fusion, floors, top-N and deterministic
tie-breaks (`analysis/retrieval.py`, S8_SPEC §4.3/§4.9) — pure tests over
hand-built `TargetText` inputs and literal vectors.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import Any

import pytest

from controlgauge_service.analysis.framework_text import TargetText
from controlgauge_service.analysis.retrieval import (
    DEFAULT_RETRIEVAL_CONFIG,
    NEGATIVE_SIMILARITY_CLIP,
    RETRIEVAL_CONFIG_VERSION,
    RetrievalConfig,
    retrieve_for_section,
)


def _target(
    identifier: str,
    *,
    control_id: str | None = None,
    enhancement_id: str | None = None,
    title: str = "Access Control",
    text: str = "access control policy text",
    status: str | None = None,
) -> TargetText:
    if enhancement_id is None and control_id is None:
        control_id = f"c-{identifier}"
    return TargetText(
        control_id=control_id or f"c-{identifier}",
        enhancement_id=enhancement_id,
        identifier=identifier,
        title=title,
        status=status,
        text=text,
        embedding_input=text,
    )


def _retrieve(
    targets: list[TargetText],
    *,
    section_text: str = "access control policy for the organization",
    target_vectors: dict[str, Any] | None = None,
    section_vector: Any = (1.0, 0.0),
    metric: str = "cosine",
    config: RetrievalConfig = DEFAULT_RETRIEVAL_CONFIG,
) -> Any:
    return retrieve_for_section(
        section_text=section_text,
        targets=targets,
        target_vectors=target_vectors or {},
        section_vector=section_vector,
        metric=metric,
        config=config,
    )


class TestRetrievalConfig:
    def test_defaults_are_the_ratified_pins(self) -> None:
        assert DEFAULT_RETRIEVAL_CONFIG == RetrievalConfig(
            config_version=RETRIEVAL_CONFIG_VERSION,
            top_n=8,
            w_emb=0.7,
            w_lex=0.3,
            emb_floor=0.25,
            lex_floor=0.10,
        )
        assert RETRIEVAL_CONFIG_VERSION == "1"

    @pytest.mark.parametrize("top_n", [4, 8, 16, 32])
    def test_sweep_top_n_values_construct_without_code_changes(self, top_n: int) -> None:
        assert RetrievalConfig(config_version="sweep", top_n=top_n).top_n == top_n

    @pytest.mark.parametrize(("w_emb", "w_lex"), [(0.5, 0.5), (0.7, 0.3), (0.9, 0.1)])
    def test_sweep_fusion_weights_construct_without_code_changes(
        self, w_emb: float, w_lex: float
    ) -> None:
        config = RetrievalConfig(config_version="sweep", w_emb=w_emb, w_lex=w_lex)
        assert (config.w_emb, config.w_lex) == (w_emb, w_lex)

    def test_alternative_floors_and_top_n_construct(self) -> None:
        config = RetrievalConfig(config_version="sweep", top_n=16, emb_floor=0.05, lex_floor=0.02)
        assert (config.top_n, config.emb_floor, config.lex_floor) == (16, 0.05, 0.02)

    def test_invalid_configs_are_refused_at_construction(self) -> None:
        with pytest.raises(ValueError, match="top_n"):
            RetrievalConfig(config_version="1", top_n=0)
        with pytest.raises(ValueError, match="w_emb"):
            RetrievalConfig(config_version="1", w_emb=1.5, w_lex=-0.5)
        with pytest.raises(ValueError, match="sum to 1"):
            RetrievalConfig(config_version="1", w_emb=0.7, w_lex=0.2)
        with pytest.raises(ValueError, match="emb_floor"):
            RetrievalConfig(config_version="1", emb_floor=1.5)
        with pytest.raises(ValueError, match="lex_floor"):
            RetrievalConfig(config_version="1", lex_floor=-0.1)
        with pytest.raises(ValueError, match="config_version"):
            RetrievalConfig(config_version="")

    def test_config_is_frozen(self) -> None:
        with pytest.raises(FrozenInstanceError):
            DEFAULT_RETRIEVAL_CONFIG.top_n = 4  # type: ignore[misc]


class TestFusion:
    def test_fusion_golden_at_the_default_weights(self) -> None:
        # sim = cos((1,0), (1,0)) = 1.0; the target's title+text fully
        # answer the query => score_lex = 1.0.
        # fused = 0.7*1.0 + 0.3*1.0 = 1.0
        result = _retrieve(
            [_target("AC-1", title="access", text="access")],
            section_text="access",
            target_vectors={"c-AC-1": (1.0, 0.0)},
        )
        assert result.targets[0].fused == pytest.approx(1.0)
        assert result.targets[0].sim == pytest.approx(1.0)
        assert result.targets[0].score_lex == pytest.approx(1.0)
        assert result.targets[0].has_vector is True

    def test_fusion_golden_mixed_signals(self) -> None:
        # sim = cos((1,0), (0.6, 0.8)) = 0.6; query {access, second}:
        # title_hit = 1/1, text_hit = 1/2 => score_lex = 0.5 + 0.25 = 0.75
        # fused = 0.7*0.6 + 0.3*0.75 = 0.42 + 0.225 = 0.645
        result = _retrieve(
            [_target("AC-1", title="access", text="access unrelated")],
            section_text="access second",
            target_vectors={"c-AC-1": (0.6, 0.8)},
        )
        assert result.targets[0].fused == pytest.approx(0.645)

    def test_both_target_kinds_compete_in_one_ranking(self) -> None:
        control = _target("AC-1", control_id="c-1", title="access", text="access")
        enhancement = _target(
            "AC-1(1)", control_id="c-1", enhancement_id="e-1", title="no match", text="nothing"
        )
        result = _retrieve(
            [control, enhancement],
            section_text="access",
            target_vectors={"c-1": (1.0, 0.0), "e-1": (1.0, 0.0)},
        )
        # The control answers the query lexically (1.0 vs 0.0) at equal
        # similarity — it must outrank the enhancement.
        assert [t.identifier for t in result.targets] == ["AC-1", "AC-1(1)"]


class TestFloors:
    def test_or_semantics_embedding_side_alone_passes(self) -> None:
        # sim = 1.0 >= 0.25 passes even though score_lex = 0.
        result = _retrieve(
            [_target("AC-1", title="no overlap", text="nothing here")],
            target_vectors={"c-AC-1": (1.0, 0.0)},
        )
        assert len(result.targets) == 1

    def test_or_semantics_lexical_side_alone_passes(self) -> None:
        # score_lex = 0.5 * 1.0 = 0.5 >= 0.10 passes with no vector at all.
        result = _retrieve([_target("AC-1", title="access", text="nothing")])
        assert len(result.targets) == 1
        assert result.targets[0].has_vector is False
        assert result.targets[0].sim == 0.0

    def test_below_both_floors_is_excluded(self) -> None:
        # sim = cos((1,0),(0.24,1)) ~ 0.233 < 0.25; score_lex = 0.
        result = _retrieve(
            [_target("AC-1", title="no overlap", text="nothing here")],
            target_vectors={"c-AC-1": (0.24, 1.0)},
        )
        assert result.targets == ()

    def test_zero_passing_targets_is_an_empty_supplied_set(self) -> None:
        result = _retrieve(
            [_target("AC-1", title="no overlap", text="nothing here")],
            section_vector=None,
        )
        assert result.targets == ()

    def test_negative_similarity_is_clipped_and_never_floor_eligible(self) -> None:
        # The §4.9 pin: a negative-similarity target must not be
        # floor-eligible — it behaves exactly like a no-vector target
        # (zero embedding contribution, lexical path only).
        opposite = _retrieve(
            [_target("AC-1", title="no overlap", text="nothing here")],
            target_vectors={"c-AC-1": (-1.0, 0.0)},
        )
        assert opposite.targets == ()

        rescued_by_lexical = _retrieve(
            [_target("AC-1", title="access", text="nothing here")],
            target_vectors={"c-AC-1": (-1.0, 0.0)},
        )
        assert len(rescued_by_lexical.targets) == 1
        scored = rescued_by_lexical.targets[0]
        assert scored.sim == pytest.approx(-1.0)  # raw sim preserved for metrics
        assert scored.fused == pytest.approx(0.3 * 0.5)  # clipped sim contributes 0
        assert NEGATIVE_SIMILARITY_CLIP == 0.0

    def test_no_vector_target_contributes_sim_zero(self) -> None:
        result = _retrieve([_target("AC-1", title="access", text="nothing here")])
        scored = result.targets[0]
        assert scored.sim == 0.0
        assert scored.has_vector is False
        assert scored.fused == pytest.approx(0.3 * scored.score_lex)


class TestOrderingAndTopN:
    def _ranked_targets(self) -> list[TargetText]:
        # Ten identical-scoring targets (identifiers are zero-padded so
        # the pinned string-ASC tie-break has an obvious order).
        return [
            _target(f"AC-{i:02d}", title="shared topic", text="shared topic body")
            for i in range(1, 11)
        ]

    def _ranked_vectors(self) -> dict[str, tuple[float, float]]:
        return {f"c-AC-{i:02d}": (float(i) / 10.0, 1.0) for i in range(1, 11)}

    def test_top_n_cuts_at_eight_by_default(self) -> None:
        # Ten targets, no lexical overlap with the query (score_lex = 0),
        # distinct sims: exactly AC-03..AC-10 clear the 0.25 emb floor
        # (AC-01/AC-02 sit below it), and the default top-8 cut takes
        # those eight in fused DESC order.
        result = _retrieve(self._ranked_targets(), target_vectors=self._ranked_vectors())
        assert len(result.targets) == 8
        assert [t.identifier for t in result.targets] == [
            "AC-10",
            "AC-09",
            "AC-08",
            "AC-07",
            "AC-06",
            "AC-05",
            "AC-04",
            "AC-03",
        ]

    def test_alternative_top_n_config_cuts_at_four(self) -> None:
        config = RetrievalConfig(config_version="sweep", top_n=4)
        result = _retrieve(
            self._ranked_targets(), target_vectors=self._ranked_vectors(), config=config
        )
        assert [t.identifier for t in result.targets] == ["AC-10", "AC-09", "AC-08", "AC-07"]

    def test_tied_fused_falls_through_to_identifier_asc(self) -> None:
        # Identical scores and no vectors at all => identical fused; the
        # full order is the pinned identifier ASC.
        result = _retrieve(
            self._ranked_targets(), section_text="shared topic body", section_vector=None
        )
        assert [t.identifier for t in result.targets] == [f"AC-{i:02d}" for i in range(1, 9)]

    def test_ordering_is_fused_desc_then_identifier_asc(self) -> None:
        targets = [
            _target("AC-1", title="alpha", text="alpha body"),
            _target("AC-2", title="alpha", text="alpha body"),
            _target("AC-3", title="alpha", text="alpha body"),
        ]
        # score_lex = 0.5*1 + 0.5*1 = 1.0 for each (query {alpha, body});
        # identical fused => identifier ASC.
        result = _retrieve(targets, section_text="alpha body", section_vector=None)
        assert [t.identifier for t in result.targets] == ["AC-1", "AC-2", "AC-3"]

    def test_fused_desc_beats_identifier_order(self) -> None:
        targets = [
            _target("AC-1", title="weak", text="weak body"),
            _target("AC-9", title="strong", text="strong body"),
        ]
        result = _retrieve(targets, section_text="strong body", section_vector=None)
        # Both clear the default 0.10 lexical floor (AC-9: 0.5·1 + 0.5·1;
        # AC-1: 0.5·0 + 0.5·(1/2)), yet AC-9's higher fused score ranks
        # first — plain identifier ASC would have put AC-1 first.
        assert [t.identifier for t in result.targets] == ["AC-9", "AC-1"]

    def test_identity_keys_break_identifier_collisions_deterministically(self) -> None:
        # A control-only and an enhancement target sharing an identifier
        # string (impossible from the importer, constructible here): the
        # order beneath the pinned tie-break is the target identity.
        control = _target("AC-1", control_id="c-a", title="access", text="access")
        enhancement = _target(
            "AC-1", control_id="c-b", enhancement_id="e-1", title="access", text="access"
        )
        results = [
            _retrieve([control, enhancement], section_text="access", section_vector=None),
            _retrieve([enhancement, control], section_text="access", section_vector=None),
        ]
        keys = [[(t.control_id, t.enhancement_id) for t in result.targets] for result in results]
        assert keys[0] == keys[1]  # input order never matters
        assert keys[0] == [("c-a", None), ("c-b", "e-1")]

    def test_retrieval_is_deterministic_across_repeats(self) -> None:
        targets = self._ranked_targets()
        vectors = self._ranked_vectors()
        first = _retrieve(targets, target_vectors=vectors)
        second = _retrieve(targets, target_vectors=vectors)
        assert first == second

    def test_input_target_order_never_matters(self) -> None:
        targets = self._ranked_targets()
        vectors = self._ranked_vectors()
        forward = _retrieve(targets, target_vectors=vectors)
        backward = _retrieve(list(reversed(targets)), target_vectors=vectors)
        assert forward == backward

    def test_raw_sim_rides_on_the_score_for_later_metrics(self) -> None:
        # §10.4's retrieval metrics are computed from the supplied set;
        # the raw (unclipped) similarity stays visible on each ScoredTarget.
        result = _retrieve(
            [_target("AC-1", title="access", text="access")],
            section_text="access",
            target_vectors={"c-AC-1": (0.6, 0.8)},
        )
        assert result.targets[0].sim == pytest.approx(0.6)


class TestSweepReadiness:
    def test_alternative_config_changes_behavior_with_zero_code_changes(self) -> None:
        """The owner Q1 ruling, end-to-end at the scorer level: the same
        inputs under a 50/50, lower-floor, top-4 config produce a
        different — and correctly computed — supplied set."""
        targets = [
            _target("AC-1", title="access", text="access body"),
            _target("AC-2", title="weak", text="weak body"),
            _target("AC-3", title="faint", text="faint body"),
            _target("AC-4", title="thin", text="thin body"),
            _target("AC-5", title="barely", text="barely body"),
        ]
        # Query "access": AC-1 scores 1.0; the rest score 0.0 lexically
        # and have no vectors — under the DEFAULT config only AC-1 passes.
        default = _retrieve(targets, section_text="access", section_vector=None)
        assert [t.identifier for t in default.targets] == ["AC-1"]

        sweep = RetrievalConfig(
            config_version="sweep-5050",
            top_n=4,
            w_emb=0.5,
            w_lex=0.5,
            emb_floor=0.0,
            lex_floor=0.0,
        )
        alternative = _retrieve(targets, section_text="access", section_vector=None, config=sweep)
        # Floors of 0 admit everything; fused = 0.5*0 + 0.5*score_lex.
        assert [t.identifier for t in alternative.targets] == [
            "AC-1",
            "AC-2",
            "AC-3",
            "AC-4",
        ]  # top_n=4 of 5, ordered fused DESC then identifier ASC
        assert alternative.targets[0].fused == pytest.approx(0.5)  # 0.5·1.0 lex, no vector
        assert alternative.targets[1].fused == pytest.approx(0.0)

    def test_dot_product_metric_flows_through_the_configured_path(self) -> None:
        result = _retrieve(
            [_target("AC-1", title="access", text="access")],
            section_text="access",
            target_vectors={"c-AC-1": (2.0, 3.0)},
            metric="dot_product",
        )
        # dot((1,0),(2,3)) = 2.0; fused = 0.7*2.0 + 0.3*1.0 = 1.7.
        assert result.targets[0].sim == pytest.approx(2.0)
        assert result.targets[0].fused == pytest.approx(1.7)

    def test_unknown_metric_is_refused(self) -> None:
        # The metric reaches the similarity math only when a real
        # comparison happens — both vectors must exist.
        with pytest.raises(ValueError, match="unknown embedding similarity metric"):
            _retrieve(
                [_target("AC-1", title="access", text="access")],
                target_vectors={"c-AC-1": (1.0, 0.0)},
                metric="euclidean",
            )
