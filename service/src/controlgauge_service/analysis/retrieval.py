"""Fusion, floors and top-N: the per-section retrieval scorer (S8_SPEC
§4.3, §4.9).

Pure and deterministic — no RNG, no I/O, no DB access: the caller (S8-05's
pipeline) supplies the section text, the snapshot targets, and the vectors
loaded under the run's ONE config digest; this module turns them into the
section's supplied-target set. Retrieval is NEVER a source of Mapping
Candidates — only evaluation output becomes one (AI_PIPELINE §5).

Configurability (owner ruling Q1, 2026-12-02 — §4.9): every number in the
scoring path is read from the single-sourced frozen `RetrievalConfig`
(no magic constants here beyond the pinned negative-similarity clip); a
sweep over `top_n ∈ {4, 8, 16, 32}`, fusion `∈ {50/50, 70/30, 90/10}` and
alternative floors is exactly "construct a config" — no code changes. A
run records `retrieval_top_n` + `retrieval_config_version`, so old runs
keep their recorded values under any later tuning.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .embedindex import similarity
from .framework_text import TargetText
from .lexical import lexical_score, tokenize

__all__ = [
    "DEFAULT_RETRIEVAL_CONFIG",
    "NEGATIVE_SIMILARITY_CLIP",
    "RETRIEVAL_CONFIG_VERSION",
    "RetrievalConfig",
    "RetrievalResult",
    "ScoredTarget",
    "retrieve_for_section",
]

#: The ratified retrieval configuration version (S8_SPEC §4.9): the
#: version string recorded on runs that used the default parameter set.
#: A future sweep that changes parameters must give its configs their own
#: version strings (runs record what they used — D-013 reproducibility).
RETRIEVAL_CONFIG_VERSION = "1"

#: The negative-similarity treatment (§4.9 pin, golden-tested): cosine of
#: L2-normalized nomic vectors is in [-1, 1], and a NEGATIVE-similarity
#: target must not be floor-eligible — so the similarity is clipped at
#: 0.0 BEFORE both the floor test and the fusion. A negative-similarity
#: target therefore behaves exactly like a target with no vector (zero
#: embedding contribution, eligible only through the lexical signal)
#: instead of dragging `fused` below zero or slipping under a zeroed
#: `emb_floor`. The clip is a fusion-eligibility treatment, not a metric
#: redefinition: raw (unclipped) similarity rides on `ScoredTarget.sim`
#: so a future evaluation batch can compute §10.4 metrics from it.
NEGATIVE_SIMILARITY_CLIP = 0.0


@dataclass(frozen=True)
class RetrievalConfig:
    """The single-sourced retrieval parameter object (§4.9).

    Defaults are the owner-ratified provisional pins (top-N 8 — inside
    the docs' 5–10 start-small band; fusion 70/30; floors 0.25/0.10) —
    engineering parameters, NOT experimentally validated optima (revisit
    at S8-11 or a later dedicated evaluation batch). Construction
    validates: `top_n >= 1`; both fusion weights in [0, 1] summing to 1
    (the pinned sweep sets 50/50, 70/30 and 90/10 all do — weights that
    do not sum to 1 would make `fused` scores incomparable across
    configs); both floors in [0, 1].
    """

    config_version: str
    top_n: int = 8
    w_emb: float = 0.7
    w_lex: float = 0.3
    emb_floor: float = 0.25
    lex_floor: float = 0.10

    def __post_init__(self) -> None:
        if not self.config_version:
            raise ValueError("retrieval config_version must not be empty")
        if self.top_n < 1:
            raise ValueError("retrieval top_n must be >= 1")
        for name, weight in (("w_emb", self.w_emb), ("w_lex", self.w_lex)):
            if not 0.0 <= weight <= 1.0:
                raise ValueError(f"retrieval {name} must be within [0, 1]")
        if abs(self.w_emb + self.w_lex - 1.0) > 1e-9:
            raise ValueError("retrieval fusion weights must sum to 1")
        for name, floor in (("emb_floor", self.emb_floor), ("lex_floor", self.lex_floor)):
            if not 0.0 <= floor <= 1.0:
                raise ValueError(f"retrieval {name} must be within [0, 1]")


#: The default configuration every consumer reads unless explicitly given
#: another (the sweep-readiness contract: changing behavior means
#: constructing a different config, never editing scoring code).
DEFAULT_RETRIEVAL_CONFIG = RetrievalConfig(config_version=RETRIEVAL_CONFIG_VERSION)


@dataclass(frozen=True)
class ScoredTarget:
    """One scored target. `sim` is the RAW similarity (possibly negative,
    or exactly 0.0 when the target or the section has no vector — the
    no-vector contribution, §4.3); `fused` is computed from the CLIPPED
    similarity. `has_vector` records whether a real similarity comparison
    happened (the text-missing/lexical-only honesty flag)."""

    control_id: str
    #: None = control-only target.
    enhancement_id: str | None
    identifier: str
    sim: float
    score_lex: float
    fused: float
    has_vector: bool


@dataclass(frozen=True)
class RetrievalResult:
    """The section's supplied-target set (§4.3): exactly the top-N list,
    in supplied order (`fused` DESC, `identifier` ASC), or empty. Empty is
    the valid `no_candidates_retrieved` outcome (D2)."""

    targets: tuple[ScoredTarget, ...]


def retrieve_for_section(
    *,
    section_text: str,
    targets: Sequence[TargetText],
    target_vectors: Mapping[str, Sequence[float]],
    section_vector: Sequence[float] | None,
    metric: str,
    config: RetrievalConfig = DEFAULT_RETRIEVAL_CONFIG,
) -> RetrievalResult:
    """Score one section against the snapshot targets and cut the top-N.

    `target_vectors` maps `TargetText.vector_subject_id` → the vector
    stored under the run's config digest (missing key = no vector). A
    `section_vector` of None (the section has no vector) makes every
    target score `sim = 0.0` — the lexical-only ranking. Both control-only
    and enhancement targets compete in one ranking; the tie-break beneath
    the pinned `fused` DESC / `identifier` ASC is the target identity
    (control_id, then enhancement id), which only fires if two targets of
    one release shared an identifier string — impossible from the
    importer, deterministic in theory.
    """
    query_tokens = tokenize(section_text)
    scored: list[ScoredTarget] = []
    for target in targets:
        score_lex = lexical_score(query_tokens, target.title_tokens, target.text_tokens)
        target_vector = target_vectors.get(target.vector_subject_id)
        if section_vector is not None and target_vector is not None:
            raw_sim = similarity(section_vector, target_vector, metric)
            has_vector = True
        else:
            # The §4.3 no-vector contribution: a target with no vector
            # (text-missing, lexical-only path) contributes sim = 0.0.
            raw_sim = 0.0
            has_vector = False
        effective_sim = max(raw_sim, NEGATIVE_SIMILARITY_CLIP)
        if effective_sim < config.emb_floor and score_lex < config.lex_floor:
            continue  # below both floors — not a candidate (OR-semantics: pass if EITHER is met)
        fused = config.w_emb * effective_sim + config.w_lex * score_lex
        scored.append(
            ScoredTarget(
                control_id=target.control_id,
                enhancement_id=target.enhancement_id,
                identifier=target.identifier,
                sim=raw_sim,
                score_lex=score_lex,
                fused=fused,
                has_vector=has_vector,
            )
        )
    scored.sort(key=_ranking_key)
    return RetrievalResult(targets=tuple(scored[: config.top_n]))


def _ranking_key(target: ScoredTarget) -> tuple[float, str, str, str]:
    """`fused` DESC, `identifier` ASC, then the identity keys. The float
    is negated for the descending primary key — never a reversed
    comparator, so equal-fused targets fall through to the pinned
    identifier ASC tie-break."""
    return (
        -target.fused,
        target.identifier,
        target.control_id,
        target.enhancement_id or "",
    )
