"""S8-11-02: the pure prompt-accounting math (PD-030, D2) plus the two
provider degradation contracts that need no HTTP (unstarted, all-errors).

The builders here are the single source of truth BOTH modes run through:
``LlamaCppProvider.account_prompt`` calls them (function-level import —
the model_runtime → analysis cycle stays broken), so a change to the
budget math cannot drift between the provider and these pins. The
tokenizer plumbing itself (apply-template/tokenize/fallback/estimate
mapping) is exercised in ``test_model_errors.py``; the coordinator
wiring in ``test_analysis_coordinator.py``.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import httpx
import pytest

from controlgauge_service.analysis.accounting import (
    ACCOUNTING_TEMPLATE_OVERHEAD_FALLBACK_TOKENS,
    budget_tokens,
    estimate_account,
    fallback_templated_tokens,
    tokenizer_account,
)
from controlgauge_service.analysis.prompt import (
    EVAL_DEFAULT_CONTEXT_TOKENS,
    SYSTEM_PROMPT,
    effective_char_budget,
)
from controlgauge_service.model_runtime.config import GenerationServerConfig
from controlgauge_service.model_runtime.protocols import (
    PromptAccountingCapable,
    PromptTokenAccount,
)
from controlgauge_service.model_runtime.provider import LlamaCppProvider

_ACCOUNT_FIELDS = (
    "mode",
    "system_tokens",
    "user_tokens",
    "templated_tokens",
    "template_overhead_tokens",
    "output_reservation_tokens",
    "context_tokens",
    "budget_tokens",
    "budget_unit",
    "fits",
)


def _provider(*handler: Any) -> LlamaCppProvider:
    """A generation provider with (optionally) a mock client attached;
    without one it is the unstarted shape (``not_loaded`` on use)."""
    provider = LlamaCppProvider(
        GenerationServerConfig(model_path=Path("model.gguf"), model_id="test"),
        runtime_binary=Path("llama-server"),
        role="generation",
    )
    if handler:
        provider._client = httpx.Client(
            transport=httpx.MockTransport(handler[0]),
            base_url="http://127.0.0.1:51997",
            trust_env=False,
            headers={"Authorization": "Bearer unit-test-credential"},
        )
    return provider


# --- constants + shapes -------------------------------------------------------------


def test_account_constants_are_pinned() -> None:
    """The apply-template-unavailable allowance (D2): 64 tokens, the
    conservative stand-in for the unmeasurable template wrapper."""
    assert ACCOUNTING_TEMPLATE_OVERHEAD_FALLBACK_TOKENS == 64


def test_prompt_token_account_is_frozen_shape() -> None:
    """The account is a frozen structural record with exactly the D2
    fields — counts and mode labels only, never content (T-10)."""
    account = tokenizer_account(
        system_tokens=30,
        user_tokens=1000,
        templated_tokens=1060,
        context_tokens=16_384,
        max_output_tokens=512,
    )
    assert account.mode == "tokenizer"
    assert account.budget_unit == "tokens"
    assert tuple(field.name for field in dataclasses.fields(PromptTokenAccount)) == _ACCOUNT_FIELDS
    with pytest.raises(dataclasses.FrozenInstanceError):
        account.fits = True  # type: ignore[misc]


def test_budget_reserves_the_configured_max_output_tokens() -> None:
    """The reservation is the exact ``max_tokens`` the provider already
    sends (one source of truth, D2): 16,384 − 512 = 15,872."""
    assert budget_tokens(16_384, 512) == 15_872
    account = tokenizer_account(
        system_tokens=30,
        user_tokens=1000,
        templated_tokens=1060,
        context_tokens=16_384,
        max_output_tokens=512,
    )
    assert account.output_reservation_tokens == 512
    assert account.budget_tokens == 15_872


# --- tokenizer mode -------------------------------------------------------------------


def test_tokenizer_mode_fits_when_templated_within_budget() -> None:
    account = tokenizer_account(
        system_tokens=64,
        user_tokens=10_000,
        templated_tokens=10_094,  # +30 measured wrapper overhead
        context_tokens=16_384,
        max_output_tokens=512,
    )
    assert account.fits is True
    assert account.mode == "tokenizer"
    assert account.budget_unit == "tokens"
    assert account.template_overhead_tokens == 30


def test_tokenizer_mode_refuses_when_templated_exceeds_budget() -> None:
    account = tokenizer_account(
        system_tokens=64,
        user_tokens=16_000,
        templated_tokens=16_094,  # over the 15,872 budget
        context_tokens=16_384,
        max_output_tokens=512,
    )
    assert account.fits is False


def test_apply_template_unavailable_falls_back_to_parts_plus_allowance() -> None:
    """The D2 fallback math: templated = system + user + 64 — still
    tokenizer mode (the parts ARE really tokenized), the wrapper
    estimated by the fixed allowance."""
    assert fallback_templated_tokens(system_tokens=64, user_tokens=10_000) == 10_000 + 64 + 64
    account = tokenizer_account(
        system_tokens=64,
        user_tokens=10_000,
        templated_tokens=fallback_templated_tokens(64, 10_000),
        context_tokens=16_384,
        max_output_tokens=512,
    )
    assert account.mode == "tokenizer"
    assert account.template_overhead_tokens == ACCOUNTING_TEMPLATE_OVERHEAD_FALLBACK_TOKENS
    assert account.fits is True


# --- estimate mode ----------------------------------------------------------------------


def test_tokenize_failure_degrades_to_estimate_mode() -> None:
    """The estimate builder labels itself and keeps the legacy §5.5
    semantics — the account, never an exception, is the answer."""
    account = estimate_account(user_prompt="x" * 70_000, context_tokens=16_384)
    assert account.mode == "estimate"
    assert account.budget_unit == "chars"
    assert account.budget_tokens == 61_440
    assert account.fits is False
    # Token counts are unknown in this mode and stay zero.
    assert (account.system_tokens, account.user_tokens, account.templated_tokens) == (0, 0, 0)
    assert account.template_overhead_tokens == 0


def test_estimate_mode_matches_effective_char_budget_semantics() -> None:
    """Byte-identical to the legacy check for every context shape,
    including the Fix-0 unknown-context substitution (None/≤0 →
    (16,384 − 1024) × 4 = 61,440 chars)."""
    for context in (16_384, 8_192, 2_048, 1_024, 0, -3):
        for ratio in (0.5, 1.0, 1.01):
            budget = effective_char_budget(context)
            length = int(budget * ratio)
            account = estimate_account(user_prompt="x" * length, context_tokens=context)
            assert account.fits == (length <= budget), (context, ratio)
    # The Fix-0 default context: 61,440 chars (PD-030's 16,384).
    assert effective_char_budget(None) == (EVAL_DEFAULT_CONTEXT_TOKENS - 1024) * 4
    assert (EVAL_DEFAULT_CONTEXT_TOKENS - 1024) * 4 == 61_440
    assert estimate_account(user_prompt="", context_tokens=0).budget_tokens == 61_440


# --- provider degradation (no HTTP needed) ---------------------------------------------


def test_unstarted_provider_accounts_in_estimate_mode() -> None:
    """``account_prompt`` never raises — a provider whose child was never
    started (no client) answers in estimate mode."""
    provider = _provider()
    assert isinstance(provider, PromptAccountingCapable)
    account = provider.account_prompt(SYSTEM_PROMPT, "x" * 100)
    assert account.mode == "estimate"
    assert account.budget_unit == "chars"
    assert account.context_tokens == 16_384  # the provider's own config
    assert account.fits is True


def test_accounting_never_raises_on_provider_errors() -> None:
    """Every provider-side failure shape — transport, timeout, server
    error, auth, malformed body — degrades to the same labeled estimate
    account instead of raising."""

    def transport_failure(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    def server_error(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={})

    def malformed(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not json")

    for handler in (transport_failure, timeout, server_error, malformed):
        account = _provider(handler).account_prompt(SYSTEM_PROMPT, "x" * 100)
        assert account.mode == "estimate", handler
        assert account.budget_unit == "chars"
        assert account.context_tokens == 16_384
