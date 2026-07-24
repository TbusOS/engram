"""Runner plumbing: the optional vector channel reaches the gate.

The ratchet (test_ratchet.py) freezes the deterministic BM25 floor; this
file only proves the runner can carry a semantic scoring function so the
benchmark job measures ``backend = local`` with the exact same code path.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from engram.benchmark.runner import load_assets, ranked_ids
from engram.relevance.gate import Asset

_STORE = Path(__file__).resolve().parents[2] / "benchmarks" / "retrieval" / "store"
_GOLDSET = Path(__file__).resolve().parents[2] / "benchmarks" / "retrieval" / "goldset.jsonl"


def test_vector_scores_fn_rescues_zero_bm25_doc() -> None:
    assets = load_assets(_STORE)
    non_mandatory = [a for a in assets if a.enforcement != "mandatory"]
    assert non_mandatory, "fixture store must contain rankable assets"
    target = non_mandatory[0].id

    def fn(query: str, corpus: Sequence[Asset]) -> Mapping[str, float]:
        return {target: 1.0}

    # Nonsense query: BM25 recalls nothing, so the ranked tail is exactly
    # the vector-rescued doc (mandatory assets still lead the list).
    ranked = ranked_ids(assets, "zzz qqq xxx", vector_scores_fn=fn)
    mandatory_ids = {a.id for a in assets if a.enforcement == "mandatory"}
    tail = [i for i in ranked if i not in mandatory_ids]
    assert tail == [target]


def test_default_path_is_unchanged_without_fn() -> None:
    assets = load_assets(_STORE)
    assert ranked_ids(assets, "zzz qqq xxx") == ranked_ids(
        assets, "zzz qqq xxx", vector_scores_fn=None
    )


def test_reranker_reorders_the_ranked_tail() -> None:
    """A reranker carried through the runner changes the ranked order —
    the benchmark job measures rerank through the same path production uses."""
    assets = load_assets(_STORE)
    mandatory_ids = {a.id for a in assets if a.enforcement == "mandatory"}
    query = "release deployment rollback"

    plain_tail = [
        i for i in ranked_ids(assets, query) if i not in mandatory_ids
    ]
    assert len(plain_tail) >= 2, "query must BM25-recall at least two docs"
    promoted = plain_tail[-1]
    body_of = {a.id: a.body for a in assets}

    class _PromoteLast:
        def rerank(self, q: str, docs: list[str]) -> list[float]:
            return [1.0 if d == body_of[promoted] else 0.0 for d in docs]

    reranked_tail = [
        i
        for i in ranked_ids(assets, query, reranker=_PromoteLast())
        if i not in mandatory_ids
    ]
    assert reranked_tail[0] == promoted
    assert sorted(reranked_tail) == sorted(plain_tail)  # same recall set


def test_goldset_query_with_unicode_line_separator_loads(tmp_path: Path) -> None:
    """json.dumps(ensure_ascii=False) leaves U+2028/U+2029 raw; the reader
    must split on real newlines only, or one such query aborts the run."""
    import json as _json

    from engram.benchmark.runner import load_goldset

    line = _json.dumps(
        {"query": "before after", "relevant": ["local/x"], "difficulty": "easy"},
        ensure_ascii=False,
    )
    path = tmp_path / "gold.jsonl"
    path.write_text(line + "\n", encoding="utf-8")
    loaded = load_goldset(path)
    assert len(loaded) == 1
    assert loaded[0].query == "before after"


def test_reranker_none_is_the_default_path() -> None:
    assets = load_assets(_STORE)
    query = "release deployment rollback"
    assert ranked_ids(assets, query) == ranked_ids(assets, query, reranker=None)


def test_by_difficulty_equals_running_each_category_as_its_own_goldset() -> None:
    """One pass over the full gold-set must produce exactly the per-category
    numbers that separate per-category runs produce.

    This is what makes the category gold-set files redundant: on LOCOMO the
    five category files are strict subsets of the full one, so running them
    as extra --goldset arguments reranked every query twice (~13 CPU-hours
    of duplicate cross-encoder work).
    """
    from engram.benchmark.runner import run_retrieval_benchmark, run_retrieval_benchmark_grouped

    overall, by_difficulty = run_retrieval_benchmark_grouped(_STORE, _GOLDSET)
    assert overall == run_retrieval_benchmark(_STORE, _GOLDSET)
    assert set(by_difficulty) == {"easy", "hard"}
    assert sum(r.n_queries for r in by_difficulty.values()) == overall.n_queries

    from engram.benchmark.runner import aggregate, load_goldset, score_queries

    for name, report in by_difficulty.items():
        subset = [q for q in load_goldset(_GOLDSET) if q.difficulty == name]
        assert report == aggregate(score_queries(load_assets(_STORE), subset))


def test_stratified_sample_is_deterministic_and_keeps_category_shares() -> None:
    from engram.benchmark.runner import load_goldset, stratified_sample

    goldset = load_goldset(_GOLDSET)  # 6 hard + 4 easy
    first = stratified_sample(goldset, 5, seed=7)
    assert [q.query for q in first] == [q.query for q in stratified_sample(goldset, 5, seed=7)]
    assert len(first) == 5
    assert sum(1 for q in first if q.difficulty == "hard") == 3
    assert sum(1 for q in first if q.difficulty == "easy") == 2
    # A different seed draws a different subset (the sample is not a prefix).
    assert {q.query for q in first} != {q.query for q in stratified_sample(goldset, 5, seed=8)}
    # Sampled queries keep gold-set order, so reported subsets are comparable.
    order = [q.query for q in goldset]
    assert [q.query for q in first] == [q for q in order if q in {x.query for x in first}]


def test_stratified_sample_returns_everything_when_n_is_not_smaller() -> None:
    from engram.benchmark.runner import load_goldset, stratified_sample

    goldset = load_goldset(_GOLDSET)
    assert stratified_sample(goldset, len(goldset), seed=1) == goldset
    assert stratified_sample(goldset, 999, seed=1) == goldset
