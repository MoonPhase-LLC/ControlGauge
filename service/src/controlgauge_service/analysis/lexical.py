"""Deterministic lexical scoring for retrieval (S8_SPEC §4.3).

Pure functions, no RNG, no I/O: for a given query and target the score is
always identical. The tokenizer and the score formula are pinned here and
unit-tested against golden values; the fusion weights that combine this
score with embedding similarity live in `retrieval.RetrievalConfig` (the
single-sourced parameter object, §4.9) — nothing in this module reads or
duplicates them.

Known limitation, recorded not widened (S7 N5 precedent): the token
pattern `[a-z0-9]+` drops non-ASCII letters after `str.casefold()`, so
NFC/NFD variants of accented words tokenize identically-but-truncated.
Owner call deferred; changing the pattern is a `RetrievalConfig`
`config_version` bump away.
"""

from __future__ import annotations

import re

__all__ = [
    "LEXICAL_TEXT_WEIGHT",
    "LEXICAL_TITLE_WEIGHT",
    "STOPWORDS",
    "lexical_score",
    "tokenize",
]

#: The compiled token pattern (S8_SPEC §4.3, verbatim): casefolded ASCII
#: letter and digit runs. Non-ASCII letters are dropped by the pattern.
#: (The pattern string is deliberately not exported as a module constant:
#: golden tests pin the tokenizer's BEHAVIOR, and the spec text is the
#: pattern's single source.)
_TOKEN_RE = re.compile(r"[a-z0-9]+")

#: The pinned stopword frozenset (S8_SPEC §4.3, verbatim list — 22 words).
#: Frozen so no consumer can mutate the shared vocabulary.
STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "of",
        "and",
        "to",
        "in",
        "a",
        "for",
        "or",
        "on",
        "be",
        "is",
        "are",
        "that",
        "this",
        "with",
        "as",
        "by",
        "an",
        "from",
        "at",
        "not",
        "it",
    }
)

#: The lexical score's internal weights (S8_SPEC §4.3, pinned formula):
#: `score_lex = 0.5·title_hit + 0.5·text_hit`. These are formula constants
#: covered by the retrieval `config_version` pin, NOT the fusion weights
#: (`RetrievalConfig.w_emb`/`w_lex` — different numbers, different layer).
LEXICAL_TITLE_WEIGHT = 0.5
LEXICAL_TEXT_WEIGHT = 0.5


def tokenize(text: str) -> frozenset[str]:
    """The unique lexical tokens of `text` (S8_SPEC §4.3).

    `re.findall(r"[a-z0-9]+", text.casefold())` minus the pinned stopword
    frozenset, deduplicated: every downstream quantity (`|Q|`,
    `|Q ∩ T|`) is a set cardinality.
    """
    return frozenset(
        token for token in _TOKEN_RE.findall(text.casefold()) if token not in STOPWORDS
    )


def lexical_score(
    query_tokens: frozenset[str],
    title_tokens: frozenset[str],
    text_tokens: frozenset[str],
) -> float:
    """The lexical score for one (section query, target) pair (§4.3).

    ```
    title_hit = |Q ∩ title_tokens(T)| / max(1, |uniq title_tokens(T)|)
    text_hit  = |Q ∩ text_tokens(T)|  / max(1, |uniq Q|)
    score_lex = 0.5·title_hit + 0.5·text_hit
    ```

    The two hits are deliberately asymmetric (pinned, unit-tested): the
    title hit is normalized by the TARGET's title length (a short title
    fully covered by the query scores 1.0), while the text hit is
    normalized by the QUERY's length (how much of the section's vocabulary
    the target's text answers). `max(1, …)` keeps empty token sets
    (text-missing targets, empty queries) at 0.0 instead of dividing by
    zero. Always in [0.0, 1.0] by construction (§4.9 comparability pin).
    """
    title_hit = len(query_tokens & title_tokens) / max(1, len(title_tokens))
    text_hit = len(query_tokens & text_tokens) / max(1, len(query_tokens))
    return LEXICAL_TITLE_WEIGHT * title_hit + LEXICAL_TEXT_WEIGHT * text_hit
