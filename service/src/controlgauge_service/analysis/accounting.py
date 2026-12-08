"""Prompt token accounting (PD-030, S8-11-02 D2): the pure budget math
behind ``PromptAccountingCapable``.

The contract types live in ``model_runtime.protocols`` (the interface the
coordinator ``isinstance``-checks against); this module owns the
CONSTANTS and the BUDGET MATH and re-exports the types so the analysis
side has one import home. ``LlamaCppProvider.account_prompt`` calls these
builders (through a function-level import — see the note in
``model_runtime.provider``), so every formula below is the single source
of truth for both modes:

- **Tokenizer mode** — the real counts from ``/apply-template`` +
  ``/tokenize``. ``budget_tokens = context_tokens − max_output_tokens``:
  the output reservation is the EXACT ``max_tokens`` the provider already
  sends on every generation call (``provider.py``) — one source of truth,
  no new constant. ``fits = templated_tokens <= budget_tokens``.
- **Apply-template-unavailable fallback** — still tokenizer mode: the
  parts are tokenized separately and a fixed allowance stands in for the
  unmeasurable template wrapper
  (``ACCOUNTING_TEMPLATE_OVERHEAD_FALLBACK_TOKENS``; the live probe
  measured the real wrapper overhead at 13 tokens on the dev model —
  the fixed 64 is conservative by ~5×).
- **Estimate mode** — any tokenizer-call failure (timeout, transport,
  closed client, not started, unmapped status) degrades here:
  ``fits = len(user_prompt) <= effective_char_budget(context_tokens)`` —
  byte-identical semantics to the legacy §5.5 coordinator check, labeled
  ``budget_unit="chars"``. Accounting never breaks a run that would
  otherwise work, and never raises.

T-10: every value here is a count — no prompt content ever rides in a
``PromptTokenAccount``.
"""

from __future__ import annotations

from typing import Any

from controlgauge_service.model_runtime.protocols import (
    PromptAccountingCapable,
    PromptTokenAccount,
)

from .prompt import effective_char_budget

__all__ = [
    "ACCOUNTING_TEMPLATE_OVERHEAD_FALLBACK_TOKENS",
    "PromptAccountingCapable",
    "PromptTokenAccount",
    "budget_tokens",
    "estimate_account",
    "fallback_templated_tokens",
    "tokenizer_account",
]

#: The apply-template-unavailable allowance (D2): when the runtime will
#: not render the chat template, the wrapper cost is unmeasurable — a
#: fixed 64-token allowance covers it conservatively (the live probe
#: measured the real wrapper overhead at 13 tokens on the dev model —
#: conservative by ~5×).
ACCOUNTING_TEMPLATE_OVERHEAD_FALLBACK_TOKENS = 64


def budget_tokens(context_tokens: int, max_output_tokens: int) -> int:
    """The tokenizer-mode generation budget: the context window minus the
    output reservation (the exact ``max_tokens`` the provider sends —
    ``provider.py`` is the one source of truth for that number)."""
    return context_tokens - max_output_tokens


def fallback_templated_tokens(system_tokens: int, user_tokens: int) -> int:
    """The templated-prompt estimate when ``/apply-template`` is
    unavailable: the tokenized parts plus the fixed wrapper allowance."""
    return system_tokens + user_tokens + ACCOUNTING_TEMPLATE_OVERHEAD_FALLBACK_TOKENS


def tokenizer_account(
    *,
    system_tokens: int,
    user_tokens: int,
    templated_tokens: int,
    context_tokens: int,
    max_output_tokens: int,
) -> PromptTokenAccount:
    """Build the tokenizer-mode account (real counts; the template
    overhead is accounted by construction and reported explicitly)."""
    budget = budget_tokens(context_tokens, max_output_tokens)
    return PromptTokenAccount(
        mode="tokenizer",
        system_tokens=system_tokens,
        user_tokens=user_tokens,
        templated_tokens=templated_tokens,
        template_overhead_tokens=templated_tokens - system_tokens - user_tokens,
        output_reservation_tokens=max_output_tokens,
        context_tokens=context_tokens,
        budget_tokens=budget,
        budget_unit="tokens",
        fits=templated_tokens <= budget,
    )


def estimate_account(*, user_prompt: str, context_tokens: int) -> PromptTokenAccount:
    """Build the estimate-mode account: the §5.5 char budget with
    byte-identical semantics to the legacy coordinator check (unknown
    contexts — ``<= 0`` — substitute ``EVAL_DEFAULT_CONTEXT_TOKENS``).
    Token counts are unknown here and stay 0; ``budget_tokens`` carries
    the CHAR budget (``budget_unit="chars"``). The output reservation is
    implicit in the §5.5 formula, so it reports 0."""
    budget = effective_char_budget(context_tokens)
    return PromptTokenAccount(
        mode="estimate",
        system_tokens=0,
        user_tokens=0,
        templated_tokens=0,
        template_overhead_tokens=0,
        output_reservation_tokens=0,
        context_tokens=context_tokens,
        budget_tokens=budget,
        budget_unit="chars",
        fits=len(user_prompt) <= budget,
    )


def account_log_fields(account: PromptTokenAccount) -> dict[str, Any]:
    """The sanitized over-budget log fields (T-10): numbers and mode
    labels only — never prompt content."""
    return {
        "accounting_mode": account.mode,
        "budget_unit": account.budget_unit,
        "system_tokens": account.system_tokens,
        "user_tokens": account.user_tokens,
        "templated_tokens": account.templated_tokens,
        "template_overhead_tokens": account.template_overhead_tokens,
        "output_reservation_tokens": account.output_reservation_tokens,
        "context_tokens": account.context_tokens,
        "budget_tokens": account.budget_tokens,
    }
