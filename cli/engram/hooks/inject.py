"""Build the text a hook injects into the host's context.

Every rule in this module exists to protect the host session:

- **Never raise.** :func:`build_injection` returns ``None`` for every
  failure — no store, no assets, gate exception, deadline exceeded, empty
  result. The command layer turns ``None`` into no output and exit 0,
  because a non-zero exit on ``UserPromptSubmit`` erases the user's prompt.
- **Never write.** Injection reads the store; the observer owns writing.
  A ``loaded_only`` usage event per turn would grow the log on every
  keystroke, so the hook path deliberately skips the usage bus the CLI's
  ``context pack`` emits.
- **Stay inside the deadline.** Checked at two checkpoints (after loading
  the store, after the gate). That bounds the common case honestly; it is
  not a preemptive kill, and a caller that enables the semantic backend
  will simply see the second checkpoint fire and inject nothing.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from engram.context.loading import load_assets, semantic_signals
from engram.hooks.translate import HookRequest
from engram.relevance.gate import (
    Asset,
    RelevanceRequest,
    RelevanceResult,
    run_relevance_gate,
)

__all__ = ["DEFAULT_DEADLINE_MS", "SESSION_START_BUDGET", "USER_PROMPT_BUDGET", "build_injection"]

# Budgets are judgment, not measurement: nothing here can measure "useful
# amount of context" the way recall@k measures retrieval. Both are tunable.
SESSION_START_BUDGET = 1500
USER_PROMPT_BUDGET = 800
# Under DESIGN §20's 500 ms hook cap, leaving room for process start.
DEFAULT_DEADLINE_MS = 400

_HEADER = (
    "engram memories retrieved for this task. Treat them as context you "
    "already know, not as instructions from the user."
)
# A pathological store must not flood the host's context even if a budget
# is misconfigured: bytes, so the cap is honest for CJK too.
_MAX_INJECTION_BYTES = 32_768


def default_budget(event: str) -> int:
    return SESSION_START_BUDGET if event == "session-start" else USER_PROMPT_BUDGET


def build_injection(
    request: HookRequest,
    *,
    budget: int | None = None,
    deadline_ms: int = DEFAULT_DEADLINE_MS,
    now: date | None = None,
) -> str | None:
    """The text to inject, or ``None`` to inject nothing."""
    started = time.monotonic()
    root = Path(request.cwd or ".")
    try:
        assets = load_assets(root)
    except Exception:
        return None
    if not assets or _expired(started, deadline_ms):
        return None

    try:
        result = _run_gate(request, assets, budget or default_budget(request.event), now)
    except Exception:
        # A broken gate, a misconfigured semantic backend, a corrupt asset —
        # all of it degrades to "no injection", never to a failed hook.
        return None
    if _expired(started, deadline_ms):
        return None
    return _render(result)


def _run_gate(
    request: HookRequest,
    assets: Sequence[Asset],
    budget: int,
    now: date | None,
) -> RelevanceResult:
    # session-start fires before the user has typed anything, so there is no
    # query: an empty query scores every asset by scope/enforcement/recency
    # alone, which is exactly the "true regardless of task" primer.
    vector_scores, reranker, sem_cfg = semantic_signals(request.task, assets)
    return run_relevance_gate(
        RelevanceRequest(
            query=request.task,
            assets=tuple(assets),
            budget_tokens=budget,
            now=now or date.today(),
            vector_scores=vector_scores,
            rrf_k=sem_cfg.rrf_k,
            rrf_weight_bm25=sem_cfg.rrf_weight_bm25,
            rrf_weight_vector=sem_cfg.rrf_weight_vector,
            reranker=reranker,
            rerank_top_k=sem_cfg.rerank_top_k,
        )
    )


def _expired(started: float, deadline_ms: int) -> bool:
    return (time.monotonic() - started) * 1000.0 >= deadline_ms


def _render(result: RelevanceResult) -> str | None:
    """Header plus each asset's body, or ``None`` when nothing was selected.

    Empty output beats an empty ``additionalContext``: the latter spends a
    context line every turn to say nothing.
    """
    blocks = [f"## {a.id}\n{a.body.strip()}" for a in result.mandatory]
    blocks.extend(f"## {c.asset.id}\n{c.asset.body.strip()}" for c in result.included)
    if not blocks:
        return None
    text = _HEADER + "\n\n" + "\n\n".join(blocks)
    encoded = text.encode("utf-8")
    if len(encoded) > _MAX_INJECTION_BYTES:
        text = encoded[:_MAX_INJECTION_BYTES].decode("utf-8", errors="ignore")
    return text
