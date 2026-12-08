"""S8-04 golden tests for the deterministic lexical scorer
(`analysis/lexical.py`, S8_SPEC §4.3).

The tokenizer (`[a-z0-9]+` over the casefolded text minus the pinned
stopword frozenset) and the asymmetric score formula are pinned exactly:
every golden value below is hand-computable from the spec's formula.
"""

from __future__ import annotations

import pytest

from controlgauge_service.analysis.lexical import (
    LEXICAL_TEXT_WEIGHT,
    LEXICAL_TITLE_WEIGHT,
    STOPWORDS,
    lexical_score,
    tokenize,
)

#: The pinned stopword list, verbatim from S8_SPEC §4.3 (22 words).
_SPEC_STOPWORDS = {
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


class TestStopwords:
    def test_stopwords_are_exactly_the_pinned_list(self) -> None:
        assert STOPWORDS == frozenset(_SPEC_STOPWORDS)

    @pytest.mark.parametrize("word", sorted(_SPEC_STOPWORDS))
    def test_each_stopword_is_dropped(self, word: str) -> None:
        assert tokenize(word) == frozenset()

    def test_stopwords_are_frozen(self) -> None:
        with pytest.raises(AttributeError):
            STOPWORDS.add("control")  # type: ignore[attr-defined]


class TestTokenize:
    def test_casefolds_and_splits_on_non_alphanumerics(self) -> None:
        assert tokenize("Access Control and Monitoring") == frozenset(
            {"access", "control", "monitoring"}
        )

    def test_digits_are_kept(self) -> None:
        assert tokenize("rev 5 controls 3.1") == frozenset({"rev", "5", "controls", "3", "1"})

    def test_deduplicates_into_a_set(self) -> None:
        assert tokenize("audit audit audit") == frozenset({"audit"})

    def test_empty_text_yields_no_tokens(self) -> None:
        assert tokenize("") == frozenset()
        assert tokenize("   ") == frozenset()

    def test_non_ascii_letters_are_dropped_by_the_pattern(self) -> None:
        # Recorded limitation (S7 N5 precedent): the pattern keeps ASCII
        # runs only, so "café" contributes "caf" and the accented letter
        # is silently dropped — same NFC/NFD family of gaps, deferred,
        # never silently widened.
        assert tokenize("café naïve") == frozenset({"caf", "na", "ve"})

    def test_stopwords_removed_after_casefolding(self) -> None:
        # "The" casefolds to "the" and is then dropped.
        assert tokenize("The Policy") == frozenset({"policy"})

    def test_matches_the_spec_expression_verbatim(self) -> None:
        text = "The organization defines an incident-response plan"
        expected = frozenset(
            token
            for token in __import__("re").findall(r"[a-z0-9]+", text.casefold())
            if token not in _SPEC_STOPWORDS
        )
        assert tokenize(text) == expected


class TestLexicalScore:
    def test_full_overlap_on_title_and_text_scores_one(self) -> None:
        query = frozenset({"access", "control"})
        title = frozenset({"access", "control"})
        text = frozenset({"access", "control", "policy"})
        # title_hit = 2/2 = 1.0; text_hit = 2/2 = 1.0 (denominator |Q|).
        assert lexical_score(query, title, text) == pytest.approx(1.0)

    def test_golden_partial_overlap(self) -> None:
        query = frozenset({"incident", "response", "plan"})
        title = frozenset({"incident", "response"})
        text = frozenset({"plan", "exercise"})
        # title_hit = 2/2 = 1.0; text_hit = 1/3.
        expected = 0.5 * 1.0 + 0.5 * (1 / 3)
        assert lexical_score(query, title, text) == pytest.approx(expected)

    def test_title_hit_normalizes_by_the_title_not_the_query(self) -> None:
        # One query token ("audit") hits a five-token title: title_hit =
        # 1/5 (title-side denominator), while a five-token query hitting a
        # one-token text: text_hit = 1/5 (query-side denominator) — the
        # asymmetry is pinned by the two branches of this test.
        one_word_query = frozenset({"audit"})
        long_title = frozenset({"audit", "and", "accountability", "policy", "controls"})
        empty_text: frozenset[str] = frozenset()
        assert lexical_score(one_word_query, long_title, empty_text) == pytest.approx(
            LEXICAL_TITLE_WEIGHT * (1 / 5) + LEXICAL_TEXT_WEIGHT * 0.0
        )

        long_query = frozenset({"audit", "and", "accountability", "policy", "controls"})
        one_word_text = frozenset({"audit"})
        assert lexical_score(long_query, frozenset({"audit"}), one_word_text) == pytest.approx(
            LEXICAL_TITLE_WEIGHT * 1.0 + LEXICAL_TEXT_WEIGHT * (1 / 5)
        )

    def test_empty_query_scores_zero(self) -> None:
        assert lexical_score(
            frozenset(), frozenset({"access"}), frozenset({"access", "control"})
        ) == pytest.approx(0.0)

    def test_empty_title_tokens_use_the_max_one_guard(self) -> None:
        # A text-missing target still scores through its text hit; the
        # empty title contributes 0 via max(1, 0), never ZeroDivisionError.
        query = frozenset({"control"})
        assert lexical_score(query, frozenset(), frozenset({"control"})) == pytest.approx(
            0.5 * 0.0 + 0.5 * 1.0
        )

    def test_fully_empty_target_scores_zero(self) -> None:
        query = frozenset({"control"})
        assert lexical_score(query, frozenset(), frozenset()) == pytest.approx(0.0)

    def test_score_is_always_within_unit_range(self) -> None:
        query = frozenset({"a", "b", "c", "d", "e"})
        assert 0.0 <= lexical_score(query, frozenset({"a"}), frozenset({"a"})) <= 1.0

    def test_weights_are_the_pinned_halves(self) -> None:
        assert LEXICAL_TITLE_WEIGHT == 0.5
        assert LEXICAL_TEXT_WEIGHT == 0.5
        assert LEXICAL_TITLE_WEIGHT + LEXICAL_TEXT_WEIGHT == 1.0
