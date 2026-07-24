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
