"""Relevance Gate pipeline (T-40, DESIGN §5.1).

Orchestrates six stages of candidate selection for a given query:

1. **Mandatory bypass** — every ``enforcement=mandatory`` asset is
   unconditionally returned (DESIGN §5.1 Stage 1).
2. **BM25 recall** — keyword score on the asset's index text: its
   curated `name` + `description` plus the body (T-42, T-218).
3. **Vector recall + fusion** — when the caller supplies
   ``vector_scores`` (cosine similarities from a configured embedder),
   they are fused with BM25 by reciprocal-rank fusion; with none, the
   gate runs BM25-only (identical to before, zero dependency).
4. **Temporal boost** — when the query contains a "last week" /
   "yesterday" / "N weeks ago" phrase, candidates whose ``updated``
   date falls near the reference receive up to 40% distance reduction
   (T-43).
5. **Scope + enforcement weighting** — project > user > team > org;
   mandatory > default > hint (T-38).
5.5. **Cross-encoder rerank** — when the caller supplies a built
   ``Reranker``, the top ``rerank_top_k`` candidates are reordered by
   the cross-encoder before packing; absent or failing, the Stage-5
   order stands (T-151r).
6. **Budget pack** — greedy fill by score-per-token; the tail that
   doesn't fit is reported as ``excluded_due_to_budget`` for the
   caller's diagnostics.

The gate is a pure function: no IO, no DB, no network. Callers (the
M2 search subcommand today, ``engram context pack`` tomorrow) hydrate
the ``Asset`` tuples from ``graph.db`` + filesystem and interpret the
``RelevanceResult``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date

from engram.relevance.bm25 import bm25_scores
from engram.relevance.semantic.base import Reranker
from engram.relevance.temporal import (
    parse_temporal_hint,
    temporal_distance_multiplier,
)
from engram.relevance.weights import (
    ENFORCEMENT_WEIGHTS,
    SCOPE_WEIGHTS,
)

__all__ = [
    "STAGE0_DEFAULT_BUDGET_FRACTION",
    "STAGE0_MAX_SESSIONS",
    "Asset",
    "RankedCandidate",
    "RelevanceRequest",
    "RelevanceResult",
    "SessionContinuation",
    "run_relevance_gate",
    "select_session_continuations",
]


_TOKENS_PER_BYTE = 0.25
"""DESIGN §5.1.3 token estimator — 4 bytes per token on average."""

# Stage 0 (T-206): cross-session continuation budget cap. Sessions
# matching the request's task_hash are injected before the mandatory
# bypass stage but their total cost is capped so they cannot starve
# Stage 1 / 5 / 6.
STAGE0_DEFAULT_BUDGET_FRACTION = 0.25
STAGE0_MAX_SESSIONS = 3


@dataclass(frozen=True, slots=True)
class Asset:
    """Minimum asset view the Relevance Gate needs.

    Callers hydrate this from ``graph.db`` + the asset file on disk.
    Keeping the view small lets the gate stay pure (no Path dependence,
    no re-reads) and simplifies testing.
    """

    id: str
    scope: str
    enforcement: str
    subscribed_at: str | None
    body: str
    updated: date
    size_bytes: int
    # What the BM25 channel matches against (T-218): curated metadata
    # (`name` + `description`) plus the body, so a memory can be found by
    # the summary a human wrote for it. ``None`` means "the body", which is
    # what every pre-T-218 caller gets.
    #
    # Lexical ONLY, and that is a measured decision, not an oversight. BM25
    # has IDF: metadata that repeats across the corpus costs nothing.
    # Embeddings have no such defense — on LOCOMO, whose generated
    # descriptions all carry a date, feeding metadata to the vector channel
    # dropped temporal MRR@10 from 0.709 to 0.570 by making every asset look
    # slightly date-relevant (benchmarks/BENCHMARKS.md, 2026-07-29).
    #
    # Only the *body* is ever rendered or charged against the token budget:
    # this field changes what matches, never what the model reads.
    lexical_text: str | None = None


@dataclass(frozen=True, slots=True)
class RankedCandidate:
    """One asset's position in the Gate's output ranking.

    ``bm25`` is the raw keyword score. In fused mode it is informational only —
    ``final_score`` derives from the fused rank, not from ``bm25`` (a
    vector-rescued doc carries ``bm25=0.0`` yet a positive ``final_score``).
    """

    asset: Asset
    bm25: float
    temporal_mult: float
    scope_weight: float
    enforcement_weight: float
    final_score: float
    tokens_est: int
    # Stage 5.5 (T-151r) diagnostics: the cross-encoder's raw relevance score
    # when this candidate was in the reranked block, ``None`` for the tail (or
    # when no reranker ran). ``final_score`` already reflects the rerank.
    rerank_score: float | None = None


@dataclass(frozen=True, slots=True)
class SessionContinuation:
    """One Episodic session selected by Stage 0 for context injection.

    Body is the rendered Markdown narrative produced by Tier 1; size is
    used by the Stage 0 budget cap so sessions cannot starve the rest
    of the gate.
    """

    session_id: str
    task_hash: str
    body: str
    size_bytes: int
    ended_at: date | None = None


@dataclass(frozen=True, slots=True)
class RelevanceRequest:
    query: str
    assets: Sequence[Asset]
    budget_tokens: int = 8000
    now: date = date(1970, 1, 1)  # overridden by caller; default is epoch
    recency_halflife_days: float = 30.0
    # Stage 0 (T-206): if ``task_hash`` is set, sessions in
    # ``sessions`` with a matching task_hash get injected first, capped
    # at ``stage0_max_sessions`` and ``stage0_budget_fraction`` of the
    # total budget. Default empty so existing callers are unaffected.
    task_hash: str | None = None
    sessions: Sequence[SessionContinuation] = ()
    stage0_max_sessions: int = STAGE0_MAX_SESSIONS
    stage0_budget_fraction: float = STAGE0_DEFAULT_BUDGET_FRACTION
    # Stage 3 (T-41): optional vector recall. The caller computes per-asset
    # cosine similarities with a configured embedder (built once, reused) and
    # passes them here keyed by asset id; the gate fuses them with BM25 via
    # reciprocal-rank fusion. Empty (default) keeps the pure BM25 path —
    # identical behavior, zero dependency.
    vector_scores: Mapping[str, float] = field(default_factory=dict)
    rrf_k: int = 60
    rrf_weight_bm25: float = 1.0
    rrf_weight_vector: float = 1.0
    # Stage 5.5 (T-151r): optional cross-encoder rerank. The caller supplies a
    # built ``Reranker`` (build once, reuse — a local model load is hundreds of
    # MB); the gate reranks the top ``rerank_top_k`` Stage-5 candidates before
    # the budget pack. ``None`` (default) keeps the Stage-5 order — identical
    # behavior, zero dependency. A reranker that crashes, returns the wrong
    # count, or returns non-finite scores degrades to the Stage-5 order for
    # this query (``RelevanceResult.rerank_degraded``); retrieval never fails.
    reranker: Reranker | None = None
    rerank_top_k: int = 20


@dataclass(frozen=True, slots=True)
class RelevanceResult:
    included: tuple[RankedCandidate, ...]
    excluded_due_to_budget: tuple[RankedCandidate, ...]
    mandatory: tuple[Asset, ...]
    total_tokens: int
    budget: int
    # Stage 0 output: sessions that survived task_hash matching + the
    # max-count cap + the per-call budget cap. Empty when no
    # ``task_hash`` was supplied or no sessions matched.
    sessions: tuple[SessionContinuation, ...] = ()
    sessions_tokens: int = 0
    # Stage 5.5: True when a reranker was supplied but its output could not be
    # used (crash / wrong length / non-finite scores) — the ranking fell back
    # to the Stage-5 order. The caller decides whether to log.
    rerank_degraded: bool = False


def _tokens(asset: Asset) -> int:
    return max(1, int(asset.size_bytes * _TOKENS_PER_BYTE))


def _scope_weight_for(asset: Asset) -> float:
    if asset.scope == "pool" and asset.subscribed_at in SCOPE_WEIGHTS:
        return SCOPE_WEIGHTS[asset.subscribed_at]
    return SCOPE_WEIGHTS.get(asset.scope, 1.0)


def _recency_decay(asset: Asset, now: date, halflife_days: float) -> float:
    """DESIGN §5.1 Stage 5 recency decay: exp(-days / halflife_days)."""
    days = max(0, (now - asset.updated).days)
    return math.exp(-days / halflife_days) if halflife_days > 0 else 1.0


def _rrf_fuse(
    bm25: Mapping[str, float],
    vector: Mapping[str, float],
    *,
    k: int,
    w_bm25: float,
    w_vector: float,
) -> dict[str, float]:
    """Reciprocal-rank fusion of two score maps into one score per id.

    Each ranker contributes ``weight / (k + rank)`` for the ids it scores
    positively (1-based competition rank, descending score). Being rank-based,
    the two rankers' incomparable score scales (BM25 magnitude vs cosine) never
    need normalizing, and a doc only one ranker found still survives — that is
    how a zero-BM25 paraphrase gets recalled by the vector side.

    Ties share a rank (competition ranking, no id tie-break): two equally-scored
    docs get the same rank in every channel, hence equal fused scores, so the
    *caller* can let scope/enforcement — not id spelling — settle the tie.
    """

    def _ranks(scores: Mapping[str, float]) -> dict[str, int]:
        positive = sorted(
            ((i, s) for i, s in scores.items() if s > 0.0),
            key=lambda x: (-x[1], x[0]),
        )
        out: dict[str, int] = {}
        last_score: float | None = None
        last_rank = 0
        for pos, (i, s) in enumerate(positive, start=1):
            if s != last_score:
                last_rank = pos
                last_score = s
            out[i] = last_rank
        return out

    br = _ranks(bm25)
    vr = _ranks(vector)
    fused: dict[str, float] = {}
    for id_ in br.keys() | vr.keys():
        score = 0.0
        # Guard each term's denominator: rank >= 1 always, so this skips only
        # the terms a non-positive k would zero/invert. Safe for any int k
        # (a negative k just drops its lowest ranks); never divides by zero.
        if id_ in br and k + br[id_] > 0:
            score += w_bm25 / (k + br[id_])
        if id_ in vr and k + vr[id_] > 0:
            score += w_vector / (k + vr[id_])
        fused[id_] = score
    return fused


def _apply_rerank(
    reranker: Reranker,
    query: str,
    block: Sequence[RankedCandidate],
) -> list[RankedCandidate] | None:
    """Rerank ``block`` (Stage-5 order) with the cross-encoder.

    Returns the reordered block with the block's final-score multiset
    re-assigned positionally (best rerank -> highest existing score), or
    ``None`` when the reranker's output is unusable — a crash, a wrong-length
    result, or non-finite scores. The caller treats ``None`` as "keep the
    Stage-5 order"; a bad model must degrade retrieval, never break it.
    """
    try:
        scores = [float(s) for s in reranker.rerank(query, [c.asset.body for c in block])]
    except Exception:
        return None
    if len(scores) != len(block) or not all(math.isfinite(s) for s in scores):
        return None

    scored = sorted(
        zip(block, scores, strict=True),
        key=lambda cs: (
            -cs[1],
            -cs[0].scope_weight,
            -cs[0].enforcement_weight,
            cs[0].asset.id,
        ),
    )
    envelope = sorted((c.final_score for c in block), reverse=True)
    return [
        replace(c, final_score=env, rerank_score=s)
        for (c, s), env in zip(scored, envelope, strict=True)
    ]


def select_session_continuations(
    *,
    task_hash: str | None,
    sessions: Sequence[SessionContinuation],
    budget_tokens: int,
    max_count: int = STAGE0_MAX_SESSIONS,
    budget_fraction: float = STAGE0_DEFAULT_BUDGET_FRACTION,
) -> tuple[tuple[SessionContinuation, ...], int]:
    """Stage 0 selector — pick at most ``max_count`` sessions matching ``task_hash``.

    Returns ``(picked, tokens_consumed)``. The total ``tokens_consumed``
    is bounded by ``int(budget_tokens * budget_fraction)``: when adding
    the next session would exceed the cap, selection stops. Sessions
    are picked in ``ended_at`` descending order (most-recent first); the
    returned tuple keeps that order so the caller can render newest-first.
    """
    if not task_hash:
        return ((), 0)
    if budget_tokens <= 0 or budget_fraction <= 0.0:
        return ((), 0)

    matching = [s for s in sessions if s.task_hash == task_hash]
    if not matching:
        return ((), 0)

    # Most recent first. ``ended_at`` may be None for in-flight sessions;
    # sort those last so closed sessions are preferred when both apply.
    def _sort_key(s: SessionContinuation) -> tuple[int, date]:
        if s.ended_at is None:
            return (0, date(1970, 1, 1))
        return (1, s.ended_at)

    matching.sort(key=_sort_key, reverse=True)

    cap_tokens = int(budget_tokens * budget_fraction)
    picked: list[SessionContinuation] = []
    spent = 0
    for s in matching:
        if len(picked) >= max_count:
            break
        cost = max(1, int(s.size_bytes * _TOKENS_PER_BYTE))
        if spent + cost > cap_tokens:
            break
        picked.append(s)
        spent += cost
    return (tuple(picked), spent)


def run_relevance_gate(request: RelevanceRequest) -> RelevanceResult:
    """Run the full pipeline. Pure function; safe to call in any context."""
    assets = list(request.assets)

    # ------------- Stage 0 — session continuation (T-206) -------
    sessions, sessions_tokens = select_session_continuations(
        task_hash=request.task_hash,
        sessions=request.sessions,
        budget_tokens=request.budget_tokens,
        max_count=request.stage0_max_sessions,
        budget_fraction=request.stage0_budget_fraction,
    )

    # ------------- Stage 1 — mandatory bypass -------------
    mandatory_assets = tuple(a for a in assets if a.enforcement == "mandatory")
    ranking_pool = [a for a in assets if a.enforcement != "mandatory"]

    # ------------- Stage 2 — BM25 recall ------------------
    documents = [(a.id, a.lexical_text or a.body) for a in ranking_pool]
    raw = dict(bm25_scores(request.query, documents))

    # ------------- Stage 3 — vector recall + RRF fusion (T-41) -----
    # When the caller supplies vector_scores, fuse them with BM25 by
    # reciprocal rank. Empty → fused is None → the pure BM25 base below.
    # Fuse only when the caller actually supplied a positive vector signal.
    # An empty or all-non-positive map must not switch the base off BM25's
    # scale (which would silently change ranking magnitudes for no gain).
    #
    # RRF gives a robust combined ORDER from the BM25 + vector ranks, but its
    # scores are compressed (~1.02x between adjacent ranks). DESIGN §5.1 Stage 6
    # multiplies the base by scope/enforcement/recency, weights tuned for BM25's
    # much wider range — against a compressed RRF base those multipliers dominate
    # and flip rankings (measured on the calibration goldset: scope MRR 0.33 vs
    # 1.00). So we keep RRF only for the order, then assign a harmonic base
    # 1/(rank) whose spread (1, 1/2, 1/3, …) is BM25-like: multipliers break
    # near-ties, relevance still wins large gaps. See the retrieval-quality spec.
    #
    # RRF ties (equally-relevant docs — competition ranking gives them equal
    # scores) are settled by scope then enforcement, not id, so an equally-
    # relevant project doc still outranks an org one at the very top, matching
    # DESIGN §5.1 Stage 6 and BM25 mode. Distinct relevance never reaches the
    # tie-break, so this cannot flip a genuinely more-relevant doc.
    fused_base: dict[str, float] | None = None
    if any(s > 0.0 for s in request.vector_scores.values()):
        rrf = _rrf_fuse(
            raw,
            request.vector_scores,
            k=request.rrf_k,
            w_bm25=request.rrf_weight_bm25,
            w_vector=request.rrf_weight_vector,
        )
        pool_by_id = {a.id: a for a in ranking_pool}

        def _fused_tiebreak(i: str) -> tuple[float, float, float, str]:
            # i is always in pool_by_id (the sort filters on it), so scope and
            # enforcement always resolve; RRF ties settle by scope, then
            # enforcement, then id.
            a = pool_by_id[i]
            return (
                -rrf[i],
                -_scope_weight_for(a),
                -ENFORCEMENT_WEIGHTS.get(a.enforcement, 1.0),
                i,
            )

        fused_order = sorted((i for i in rrf if i in pool_by_id), key=_fused_tiebreak)
        fused_base = {id_: 1.0 / (rank + 1) for rank, id_ in enumerate(fused_order)}

    # ------------- Stage 4 — temporal boost ----------------
    ref_date = parse_temporal_hint(request.query, now=request.now)

    # ------------- Stage 5 — scope + enforcement weighting -----
    # Recency decay + temporal multiplier both activate only when the
    # query contains a temporal phrase. A task query with no "last week"
    # / "yesterday" / "N days ago" hint should rank on relevance + scope
    # + enforcement alone, so old curated rules don't get decayed out.
    ranked: list[RankedCandidate] = []
    for a in ranking_pool:
        bm = raw.get(a.id, 0.0)
        # Fused mode uses the harmonic-rank base (1/rank over the RRF order);
        # BM25-only mode keeps the raw keyword score. Either way a non-positive
        # base means neither signal recalled the asset, so it is dropped.
        base = fused_base.get(a.id, 0.0) if fused_base is not None else bm
        if not base > 0.0:  # also drops NaN (NaN > 0 is False)
            continue
        temp_mult = temporal_distance_multiplier(a.updated, ref_date)
        scope_w = _scope_weight_for(a)
        enf_w = ENFORCEMENT_WEIGHTS.get(a.enforcement, 1.0)
        if ref_date is None:
            score_temp = 1.0
            decay = 1.0
        else:
            # temporal multiplier is distance-space — invert into score-space.
            score_temp = 1.0 / temp_mult if temp_mult > 0 else 1.0
            decay = _recency_decay(a, request.now, request.recency_halflife_days)
        final = base * scope_w * enf_w * decay * score_temp
        ranked.append(
            RankedCandidate(
                asset=a,
                bm25=bm,
                temporal_mult=temp_mult,
                scope_weight=scope_w,
                enforcement_weight=enf_w,
                final_score=final,
                tokens_est=_tokens(a),
            )
        )

    # id as a deterministic final tie-break: equal final scores still occur from
    # multiplier coincidences (e.g. rank-0 * hint == rank-1 * default); without it
    # tied output order would track caller hydration order — fragile for a frozen
    # benchmark. (Scope/enforcement already settled fused-base ties upstream.)
    ranked.sort(key=lambda c: (-c.final_score, c.asset.id))

    # ------------- Stage 5.5 — cross-encoder rerank (T-151r) -----
    # The cross-encoder reads the full query x body text, so within the top
    # block its order replaces Stage 5's. The block's *scores* are not
    # replaced: the cross-encoder emits raw logits on an arbitrary scale, so
    # the block's existing final-score multiset is re-assigned to the new
    # order instead. That keeps the block's score envelope — the tail's
    # *ranking* stays below the block's (inclusion is still Stage 6's
    # density call under tight budgets), and the density pack values the
    # promoted doc as the block's best. Rerank-score ties settle by scope
    # then enforcement then id, the same discipline as the fused path.
    rerank_degraded = False
    if request.reranker is not None and ranked:
        block = ranked[: request.rerank_top_k]
        if block:
            reranked = _apply_rerank(request.reranker, request.query, block)
            if reranked is None:
                rerank_degraded = True
            else:
                ranked = reranked + ranked[len(block) :]

    # ------------- Stage 6 — budget pack -------------------
    # Greedy fill by score-per-token descending (DESIGN §5.1 Stage 7).
    remaining_budget = request.budget_tokens
    included: list[RankedCandidate] = []
    excluded: list[RankedCandidate] = []
    by_density = sorted(
        ranked,
        key=lambda c: (-(c.final_score / max(1, c.tokens_est)), c.asset.id),
    )
    for c in by_density:
        if c.tokens_est <= remaining_budget:
            included.append(c)
            remaining_budget -= c.tokens_est
        else:
            excluded.append(c)

    # Re-sort kept candidates by their final score so the caller's output
    # respects the ranking order, not the packing order. Equal final scores
    # (envelope re-assignment hands a Stage-5 tie the same score) settle by
    # the cross-encoder's own score first — id must not override the
    # reranker's decision between near-duplicates — then id for determinism.
    included.sort(
        key=lambda c: (
            -c.final_score,
            -(c.rerank_score if c.rerank_score is not None else float("-inf")),
            c.asset.id,
        )
    )

    return RelevanceResult(
        included=tuple(included),
        excluded_due_to_budget=tuple(excluded),
        mandatory=mandatory_assets,
        total_tokens=sum(c.tokens_est for c in included),
        budget=request.budget_tokens,
        sessions=sessions,
        sessions_tokens=sessions_tokens,
        rerank_degraded=rerank_degraded,
    )
