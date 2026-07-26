"""Adapt a cross-encoder to the gate's ``Reranker`` contract.

Two wrappers, one concern — making a model safe and useful at the gate
boundary, kept apart from the embed-and-cache orchestration in
``scoring.py``:

- :class:`GuardedReranker` bounds the text handed to the model and logs the
  first inference crash. The gate catches the exception and keeps the
  Stage-5 order, so this log line is the only place that says why.
- :class:`ChunkedReranker` (T-215) scores an asset by its best chunk. The
  cross-encoder truncates around 512 tokens, so on a long body it otherwise
  judges the head alone — measured as a loss on exact-match questions
  (LOCOMO single-hop MRR −0.096, benchmarks/BENCHMARKS.md).

Both keep the protocol the gate validates: one finite score per input doc,
in input order. A wrapper that returned a different length would make the
gate discard the rerank entirely.
"""

from __future__ import annotations

import logging
import threading

from engram.relevance.semantic.base import Reranker
from engram.relevance.semantic.chunking import chunk_body
from engram.relevance.semantic.config import SemanticConfig

_LOG = logging.getLogger("engram.relevance.semantic")

# Per-doc cap for the cross-encoder: the tokenizer does O(len) work on the
# full string before its ~512-token truncation, and rerank has no content
# cache (every query re-tokenizes each body) — so an oversized body must not
# buy per-query CPU on the long-running servers (security review M1).
DOC_RERANK_MAX_CHARS = 8192
# Adversarially long task strings arrive over the MCP / web surfaces; the
# cross-encoder truncates around 512 tokens anyway.
QUERY_RERANK_MAX_CHARS = 8192


class GuardedReranker:
    """Boundary guard around the built reranker, handed to the gate.

    Inference is serialized: one ONNX session shared by threaded callers
    (web), one query at a time.
    """

    def __init__(self, inner: Reranker) -> None:
        self._inner = inner
        self._logged_failure = False
        self._lock = threading.Lock()

    def rerank(self, query: str, docs: list[str]) -> list[float]:
        with self._lock:
            try:
                return self._inner.rerank(
                    query[:QUERY_RERANK_MAX_CHARS],
                    [d[:DOC_RERANK_MAX_CHARS] for d in docs],
                )
            except Exception:
                if not self._logged_failure:
                    # NOTE for the remote backend: provider clients must never
                    # put API keys / Authorization headers into exception
                    # messages — exc_info lands in logs.
                    _LOG.warning(
                        "semantic rerank failed; keeping the pre-rerank order "
                        "for this query",
                        exc_info=True,
                    )
                    self._logged_failure = True
                raise


class ChunkedReranker:
    """Score each doc by its best chunk (max-pooling), in one model call.

    Chunk fan-out is bounded twice, because every chunk is one inference
    (measured 620 ms on an 8-core laptop): ``rerank_max_chunks_per_doc``
    caps each doc, and ``rerank_max_chunks_total`` caps the query by
    lowering the per-doc allowance — never by dropping a doc, which would
    leave it with no score at all.
    """

    def __init__(self, inner: Reranker, config: SemanticConfig) -> None:
        self._inner = inner
        self._config = config

    def rerank(self, query: str, docs: list[str]) -> list[float]:
        if not docs:
            return []
        if not self._config.chunk_enabled:
            return [float(s) for s in self._inner.rerank(query, docs)]

        per_doc = self._allowance(len(docs))
        # Flat list for one batched call, plus the owning doc index per chunk.
        chunks: list[str] = []
        owners: list[int] = []
        for i, doc in enumerate(docs):
            for chunk in self._chunks_of(doc)[:per_doc]:
                chunks.append(chunk)
                owners.append(i)

        scores = [float(s) for s in self._inner.rerank(query, chunks)]
        if len(scores) != len(chunks):
            raise ValueError(
                f"reranker returned {len(scores)} scores for {len(chunks)} chunks"
            )

        # Max over each doc's chunks: the question is whether the asset
        # contains the evidence, and one strong chunk is exactly that.
        best: dict[int, float] = {}
        for owner, score in zip(owners, scores, strict=True):
            if owner not in best or score > best[owner]:
                best[owner] = score
        return [best[i] for i in range(len(docs))]

    def _chunks_of(self, doc: str) -> list[str]:
        return chunk_body(
            doc,
            max_bytes=self._config.chunk_max_bytes,
            overlap_bytes=self._config.chunk_overlap_bytes,
            min_body_bytes=self._config.chunk_min_body_bytes,
        )

    def _allowance(self, doc_count: int) -> int:
        """Per-doc chunk allowance that satisfies both caps (at least 1)."""
        per_doc = self._config.rerank_max_chunks_per_doc
        if doc_count * per_doc <= self._config.rerank_max_chunks_total:
            return per_doc
        return max(1, self._config.rerank_max_chunks_total // doc_count)
