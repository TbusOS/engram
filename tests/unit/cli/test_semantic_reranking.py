"""Chunk-aware rerank wrapper (T-215) + the boundary guard it lives beside.

``ChunkedReranker`` must satisfy the same ``Reranker`` protocol the gate
validates — one finite score per input doc, in input order — while scoring
chunks underneath. The caps matter as much as the scores: every chunk is one
cross-encoder inference (measured 620 ms), so an unbounded fan-out would let
one long asset pin a long-running server.
"""

from __future__ import annotations

import logging

import pytest

from engram.relevance.semantic.config import SemanticConfig
from engram.relevance.semantic.reranking import ChunkedReranker, GuardedReranker


class _EchoLength:
    """Score = doc length, so the longest chunk of each doc wins."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def rerank(self, query: str, docs: list[str]) -> list[float]:
        self.calls.append(list(docs))
        return [float(len(d)) for d in docs]


def _config(**kw: object) -> SemanticConfig:
    base = {
        "backend": "local",
        "chunk_enabled": True,
        "chunk_max_bytes": 200,
        "chunk_overlap_bytes": 0,
        "chunk_min_body_bytes": 200,
    }
    return SemanticConfig(**{**base, "rerank_enabled": True, **kw})  # type: ignore[arg-type]


def test_score_per_doc_is_the_max_over_its_chunks() -> None:
    inner = _EchoLength()
    wrapper = ChunkedReranker(inner, _config())
    short = "tiny doc"
    # 150 + 2 + 60 = 212 bytes, past chunk_min_body_bytes=200, so it splits
    # into two chunks and the 150-byte one wins.
    long_doc = "\n\n".join(["x" * 150, "y" * 60])

    scores = wrapper.rerank("q", [short, long_doc])

    assert len(scores) == 2
    # The long doc split; its best chunk (150 chars) beats the short doc.
    assert scores[1] == 150.0
    assert scores[0] == float(len(short))
    # One batched call, not one call per doc: model round-trips are the cost.
    assert len(inner.calls) == 1


def test_docs_keep_input_order_regardless_of_score() -> None:
    inner = _EchoLength()
    wrapper = ChunkedReranker(inner, _config())
    docs = [
        "\n\n".join(["a" * 150, "b" * 60]),
        "short",
        "\n\n".join(["c" * 190, "d" * 30]),
    ]

    scores = wrapper.rerank("q", docs)

    assert scores == [150.0, 5.0, 190.0]


def test_per_doc_chunk_cap_bounds_the_fan_out() -> None:
    inner = _EchoLength()
    wrapper = ChunkedReranker(inner, _config(rerank_max_chunks_per_doc=2))
    doc = "\n\n".join(["p" * 150, "q" * 150, "r" * 150, "s" * 150])

    wrapper.rerank("query", [doc])

    assert len(inner.calls[0]) == 2


def test_total_cap_keeps_at_least_one_chunk_per_doc() -> None:
    """A doc with zero chunks would get no score at all — worse than a
    truncated read of it — so the total cap reduces the per-doc allowance
    instead of dropping docs."""
    inner = _EchoLength()
    wrapper = ChunkedReranker(
        inner, _config(rerank_max_chunks_per_doc=8, rerank_max_chunks_total=3)
    )
    docs = ["\n\n".join(["z" * 150] * 4) for _ in range(3)]

    scores = wrapper.rerank("query", docs)

    assert len(scores) == 3
    assert all(s > 0 for s in scores)
    assert len(inner.calls[0]) <= 3


def test_chunking_disabled_passes_bodies_through_untouched() -> None:
    inner = _EchoLength()
    wrapper = ChunkedReranker(inner, _config(chunk_enabled=False))
    docs = ["\n\n".join(["a" * 300, "b" * 300]), "second"]

    scores = wrapper.rerank("q", docs)

    assert inner.calls[0] == docs
    assert scores == [float(len(docs[0])), float(len(docs[1]))]


def test_empty_doc_list_makes_no_model_call() -> None:
    inner = _EchoLength()
    assert ChunkedReranker(inner, _config()).rerank("q", []) == []
    assert inner.calls == []


def test_wrong_length_inner_result_raises_so_the_gate_degrades() -> None:
    class _TooFew:
        def rerank(self, query: str, docs: list[str]) -> list[float]:
            return [1.0]

    wrapper = ChunkedReranker(_TooFew(), _config())
    with pytest.raises(ValueError):
        wrapper.rerank("q", ["\n\n".join(["a" * 150, "b" * 150]), "other"])


def test_guard_truncates_and_logs_the_first_failure_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _Boom:
        def __init__(self) -> None:
            self.seen: list[list[str]] = []

        def rerank(self, query: str, docs: list[str]) -> list[float]:
            self.seen.append(list(docs))
            raise RuntimeError("model exploded")

    inner = _Boom()
    guard = GuardedReranker(inner)
    with caplog.at_level(logging.WARNING, logger="engram.relevance.semantic"):
        for _ in range(3):
            with pytest.raises(RuntimeError):
                guard.rerank("q" * 20_000, ["d" * 20_000])

    assert len(inner.seen[0][0]) <= 8192
    assert sum(1 for r in caplog.records if "rerank failed" in r.message) == 1
