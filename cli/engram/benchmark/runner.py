"""Drive the Relevance Gate over a fixture store + gold-set, compute metrics.

The gate is run at an effectively-unbounded budget so the *full* ranking is
measured (not the budget-packed subset). ``Asset.body`` is body-only, mirroring
``engram context pack`` — the retrieval path this benchmark scores.

The runner is backend-agnostic: it scores whatever the Relevance Gate does
today (BM25). When the semantic layer lands, the same runner measures it — the
only difference is the gate's configured backend.
"""

from __future__ import annotations

import json
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from engram.benchmark.metrics import mrr_at_k, ndcg_at_k, recall_at_k
from engram.context.loading import lexical_text
from engram.core.frontmatter import FrontmatterError, parse_file
from engram.relevance.gate import Asset, RelevanceRequest, run_relevance_gate
from engram.relevance.semantic.base import Reranker

# Fixed "now" so the benchmark is deterministic. The gold-set's temporal
# queries resolve relative to this date (e.g. "last week" -> 2025-12-25), and
# the calibration fixtures are dated around it, so the temporal stage is
# exercised reproducibly rather than against a moving wall clock.
_FIXED_DATE = date(2026, 1, 1)
_UNBOUNDED_BUDGET = 10_000_000

# Optional Stage-3 vector channel: (query, assets) -> per-asset cosine
# similarities. ``SemanticScorer.vector_scores`` (bound method) satisfies
# this directly, so the benchmark job measures ``backend = local`` through
# the exact code path production callers use. ``None`` keeps the
# deterministic BM25 path the ratchet freezes.
VectorScoresFn = Callable[[str, Sequence[Asset]], Mapping[str, float]]


@dataclass(frozen=True)
class GoldQuery:
    query: str
    relevant: set[str]
    difficulty: str


@dataclass(frozen=True)
class QueryScore:
    """One query's metrics, tagged with its gold-set category.

    Scoring and aggregation are split so a single scoring pass can be
    reported overall *and* per category. On the adapted datasets the
    per-category gold-set files are strict subsets of the full one, so
    scoring them as separate runs pays for every query twice — with a
    cross-encoder in the loop that is hours of duplicate CPU.
    """

    difficulty: str
    recall_at_5: float
    recall_at_10: float
    mrr_at_10: float
    ndcg_at_10: float


@dataclass(frozen=True)
class BenchmarkReport:
    n_queries: int
    recall_at_5: float
    recall_at_10: float
    mrr_at_10: float
    ndcg_at_10: float


def load_assets(store_dir: Path) -> list[Asset]:
    """Parse every ``local/*.md`` in the fixture store into a gate Asset.

    Asset id is ``local/<filename-stem>`` so it lines up with the gold-set.
    """
    local = store_dir / "local"
    assets: list[Asset] = []
    for path in sorted(local.glob("*.md")):
        try:
            fm, body = parse_file(path)
        except FrontmatterError:
            continue
        assets.append(
            Asset(
                id=f"local/{path.stem}",
                # Same hydration the CLI uses (T-218): the benchmark must
                # measure the assets production actually retrieves over.
                lexical_text=lexical_text(fm, body),
                scope=fm.scope.value,
                enforcement=fm.enforcement.value,
                subscribed_at=fm.subscribed_at.value if fm.subscribed_at else None,
                body=body,
                updated=fm.updated or _FIXED_DATE,
                size_bytes=len(body.encode("utf-8")),
            )
        )
    return assets


def load_goldset(goldset_path: Path) -> list[GoldQuery]:
    """Read a jsonl gold-set: one ``{query, relevant: [...], difficulty}`` per line."""
    queries: list[GoldQuery] = []
    # split("\n"), not splitlines(): json.dumps(ensure_ascii=False) leaves
    # U+2028/U+2029 raw inside values, and splitlines() would break there.
    for raw in goldset_path.read_text(encoding="utf-8").split("\n"):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        obj = json.loads(line)
        queries.append(
            GoldQuery(
                query=obj["query"],
                relevant=set(obj["relevant"]),
                difficulty=obj.get("difficulty", "unknown"),
            )
        )
    return queries


def ranked_ids(
    assets: Sequence[Asset],
    query: str,
    vector_scores_fn: VectorScoresFn | None = None,
    reranker: Reranker | None = None,
    rerank_top_k: int = 20,
) -> list[str]:
    """Run the gate and return ranked asset ids: mandatory first, then by score."""
    vector_scores: Mapping[str, float] = (
        vector_scores_fn(query, assets) if vector_scores_fn is not None else {}
    )
    req = RelevanceRequest(
        query=query,
        assets=assets,
        budget_tokens=_UNBOUNDED_BUDGET,
        now=_FIXED_DATE,
        vector_scores=vector_scores,
        reranker=reranker,
        rerank_top_k=rerank_top_k,
    )
    result = run_relevance_gate(req)
    ids = [a.id for a in result.mandatory]
    ids.extend(c.asset.id for c in result.included)
    return ids


def score_queries(
    assets: Sequence[Asset],
    goldset: Sequence[GoldQuery],
    vector_scores_fn: VectorScoresFn | None = None,
    reranker: Reranker | None = None,
    rerank_top_k: int = 20,
) -> list[QueryScore]:
    """Rank once per gold query and keep the per-query metrics."""
    return [
        _score_one(
            gq, ranked_ids(assets, gq.query, vector_scores_fn, reranker, rerank_top_k)
        )
        for gq in goldset
    ]


def _score_one(gq: GoldQuery, ranked: Sequence[str]) -> QueryScore:
    return QueryScore(
        difficulty=gq.difficulty,
        recall_at_5=recall_at_k(ranked, gq.relevant, 5),
        recall_at_10=recall_at_k(ranked, gq.relevant, 10),
        mrr_at_10=mrr_at_k(ranked, gq.relevant, 10),
        ndcg_at_10=ndcg_at_k(ranked, gq.relevant, 10),
    )


def aggregate(scores: Sequence[QueryScore]) -> BenchmarkReport:
    """Mean of the per-query metrics."""
    n = len(scores)
    if n == 0:
        raise ValueError("no scored queries to aggregate")
    return BenchmarkReport(
        n_queries=n,
        recall_at_5=sum(s.recall_at_5 for s in scores) / n,
        recall_at_10=sum(s.recall_at_10 for s in scores) / n,
        mrr_at_10=sum(s.mrr_at_10 for s in scores) / n,
        ndcg_at_10=sum(s.ndcg_at_10 for s in scores) / n,
    )


def aggregate_by_difficulty(scores: Sequence[QueryScore]) -> dict[str, BenchmarkReport]:
    """Per-category reports, category name order."""
    grouped: dict[str, list[QueryScore]] = {}
    for score in scores:
        grouped.setdefault(score.difficulty, []).append(score)
    return {name: aggregate(grouped[name]) for name in sorted(grouped)}


def stratified_sample(
    goldset: Sequence[GoldQuery], n: int, seed: int
) -> list[GoldQuery]:
    """Draw ``n`` queries, keeping each category's share of the gold-set.

    Deterministic given ``seed`` (per-category streams, so adding a
    category does not reshuffle the others) and returned in gold-set order
    so two runs over the same sample are line-comparable. ``n`` at or above
    the gold-set size returns the whole gold-set.
    """
    total = len(goldset)
    if n >= total:
        return list(goldset)

    positions: dict[str, list[int]] = {}
    for i, gq in enumerate(goldset):
        positions.setdefault(gq.difficulty, []).append(i)

    names = sorted(positions)
    exact = {name: len(positions[name]) * n / total for name in names}
    quota = {name: int(exact[name]) for name in names}
    # Largest-remainder: hand the rounding shortfall to the categories cut
    # hardest by truncation, so the quotas sum to exactly n.
    shortfall = n - sum(quota.values())
    for name in sorted(names, key=lambda k: (-(exact[k] % 1.0), k))[:shortfall]:
        quota = {**quota, name: quota[name] + 1}

    chosen = [
        i
        for name in names
        for i in random.Random(f"{seed}:{name}").sample(positions[name], quota[name])
    ]
    return [goldset[i] for i in sorted(chosen)]


def run_retrieval_benchmark(
    store_dir: Path,
    goldset_path: Path,
    vector_scores_fn: VectorScoresFn | None = None,
    reranker: Reranker | None = None,
    rerank_top_k: int = 20,
    sample: int | None = None,
    seed: int = 0,
) -> BenchmarkReport:
    """Score the current Relevance Gate over the gold-set; averaged metrics."""
    overall, _ = run_retrieval_benchmark_grouped(
        store_dir, goldset_path, vector_scores_fn, reranker, rerank_top_k, sample, seed
    )
    return overall


def run_retrieval_benchmark_grouped(
    store_dir: Path,
    goldset_path: Path,
    vector_scores_fn: VectorScoresFn | None = None,
    reranker: Reranker | None = None,
    rerank_top_k: int = 20,
    sample: int | None = None,
    seed: int = 0,
) -> tuple[BenchmarkReport, dict[str, BenchmarkReport]]:
    """One scoring pass, reported overall and per gold-set category."""
    assets = load_assets(store_dir)
    goldset = load_goldset(goldset_path)
    if not goldset:
        raise ValueError(f"empty gold-set: {goldset_path}")
    if sample is not None:
        goldset = stratified_sample(goldset, sample, seed)

    scores = score_queries(assets, goldset, vector_scores_fn, reranker, rerank_top_k)
    return aggregate(scores), aggregate_by_difficulty(scores)
