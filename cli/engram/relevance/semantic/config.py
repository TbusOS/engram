"""``[relevance.semantic]`` config — backend selection + model ids.

Default ``backend = "none"`` keeps the zero-dependency BM25 path: no model
download, no surprise. ``local`` needs ``pip install engram[ml]``; ``remote``
lands in the design's §5 step 5.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from engram.relevance.semantic.cache import DEFAULT_MAX_ENTRIES

VALID_BACKENDS = ("none", "local", "remote")
RERANK_TOP_K_MAX = 200
# Chunk budget bounds (T-215): below 256 bytes a chunk cannot hold a
# paragraph; 64 KiB is far past any model window and exists only to stop a
# typo from disabling chunking silently.
CHUNK_MIN_BYTES = 256
CHUNK_MAX_BYTES = 65536
RERANK_MAX_CHUNKS_PER_DOC_MAX = 64
RERANK_MAX_CHUNKS_TOTAL_MAX = 4096


@dataclass(frozen=True)
class SemanticConfig:
    backend: str = "none"
    # Defaults selected by measured CI runs (2026-07-04, benchmarks/HISTORY.md):
    # jina-v2-base-zh won the three-candidate fly-off (relevance recall@10 1.00,
    # nDCG 0.833) and is fastembed-native, Apache-2.0, zh+en, 8192-token context.
    # bge-reranker-base is the only fastembed-native commercially-licensed
    # reranker (measured in step 4). Any fastembed-supported id is configurable.
    embed_model: str = "jinaai/jina-embeddings-v2-base-zh"
    rerank_model: str = "BAAI/bge-reranker-base"
    # Reserved: the local fastembed backend pins via its own version (pyproject)
    # + the model name, so this is not plumbed to it. Kept for the remote
    # backend / future use.
    model_revision: str | None = None
    # Opt-out for the cross-encoder while keeping the vector channel:
    # backend=local loads BOTH models by default; a machine that can't
    # afford the second download/inference sets rerank_enabled = false.
    rerank_enabled: bool = True
    rerank_top_k: int = 20
    # Chunk-level retrieval (T-215): both semantic stages truncate around 512
    # tokens, so a long asset is embedded as one diluted vector and reranked on
    # its head only (measured on LOCOMO, benchmarks/BENCHMARKS.md). Bodies at or
    # under chunk_min_body_bytes take the single-chunk path — identical
    # behavior, which is what keeps the frozen gold-set floors reproducible.
    # 512 bytes measured best on LOCOMO (2026-07-26 sweep, benchmarks/
    # BENCHMARKS.md): tied with 384 on every metric and 28% cheaper in chunks
    # per asset, clearly ahead of 1536+. The split threshold is deliberately
    # NOT tied to the chunk size — 2048 bytes is where the models stop seeing
    # the whole body, and nothing measured says a shorter primer gains from
    # being split.
    chunk_enabled: bool = True
    chunk_max_bytes: int = 512
    chunk_overlap_bytes: int = 64
    chunk_min_body_bytes: int = 2048
    # Every chunk is one cross-encoder inference; these two caps keep a long
    # asset from pinning a long-running server's CPU.
    rerank_max_chunks_per_doc: int = 8
    rerank_max_chunks_total: int = 200
    # Persistent embedding cache (~/.engram/cache/embeddings.db): the CLI is
    # one-shot, so without it every invocation re-embeds the whole corpus.
    # Content-addressed by (embed_model, sha256(body)); LRU-capped.
    embed_cache_enabled: bool = True
    embed_cache_max_entries: int = DEFAULT_MAX_ENTRIES
    # Stage-3 RRF fusion knobs (retrieval spec §4.2), carried in config so
    # callers plumb them into RelevanceRequest instead of hardcoding.
    rrf_k: int = 60
    rrf_weight_bm25: float = 1.0
    rrf_weight_vector: float = 1.0
    remote_timeout_seconds: float = 30.0
    # remote backend (§5 step 5):
    embed_endpoint: str | None = None
    embed_api_model: str | None = None
    # repr=False: keys must never land in repr/logs/traceback locals.
    embed_api_key: str | None = field(default=None, repr=False)
    rerank_endpoint: str | None = None
    rerank_api_key: str | None = field(default=None, repr=False)


def _opt_str(raw: dict[str, Any], key: str) -> str | None:
    val = raw.get(key)
    return str(val) if val not in (None, "") else None


def _parse_chunk_knobs(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate the six chunk knobs (T-215, design §8).

    Bounds exist for concrete reasons, not decoration: a chunk under
    CHUNK_MIN_BYTES cannot hold a paragraph, an overlap over half the chunk
    makes the window crawl, a min-body under the chunk size would split what
    already fits the model, and the two rerank caps bound cross-encoder
    inferences per query.
    """
    max_bytes = int(raw.get("chunk_max_bytes", 512))
    if not CHUNK_MIN_BYTES <= max_bytes <= CHUNK_MAX_BYTES:
        raise ValueError(
            f"[relevance.semantic] chunk_max_bytes must be in "
            f"{CHUNK_MIN_BYTES}..{CHUNK_MAX_BYTES}, got {max_bytes}"
        )

    overlap = int(raw.get("chunk_overlap_bytes", 64))
    if overlap < 0 or overlap * 2 > max_bytes:
        raise ValueError(
            f"[relevance.semantic] chunk_overlap_bytes must be in "
            f"0..{max_bytes // 2} (at most half of chunk_max_bytes), got {overlap}"
        )

    min_body = int(raw.get("chunk_min_body_bytes", 2048))
    if min_body < max_bytes:
        raise ValueError(
            f"[relevance.semantic] chunk_min_body_bytes ({min_body}) must be "
            f">= chunk_max_bytes ({max_bytes}) — a body that already fits one "
            f"chunk must not be split"
        )

    per_doc = int(raw.get("rerank_max_chunks_per_doc", 8))
    if not 1 <= per_doc <= RERANK_MAX_CHUNKS_PER_DOC_MAX:
        raise ValueError(
            f"[relevance.semantic] rerank_max_chunks_per_doc must be in "
            f"1..{RERANK_MAX_CHUNKS_PER_DOC_MAX}, got {per_doc}"
        )

    total = int(raw.get("rerank_max_chunks_total", 200))
    if not per_doc <= total <= RERANK_MAX_CHUNKS_TOTAL_MAX:
        raise ValueError(
            f"[relevance.semantic] rerank_max_chunks_total must be in "
            f"{per_doc}..{RERANK_MAX_CHUNKS_TOTAL_MAX} (at least "
            f"rerank_max_chunks_per_doc), got {total}"
        )

    return {
        "chunk_enabled": bool(raw.get("chunk_enabled", True)),
        "chunk_max_bytes": max_bytes,
        "chunk_overlap_bytes": overlap,
        "chunk_min_body_bytes": min_body,
        "rerank_max_chunks_per_doc": per_doc,
        "rerank_max_chunks_total": total,
    }


def parse_semantic_config(raw: dict[str, Any] | None) -> SemanticConfig:
    """Build a :class:`SemanticConfig` from a parsed ``[relevance.semantic]`` table."""
    if not raw:
        return SemanticConfig()

    backend = str(raw.get("backend", "none")).lower()
    if backend not in VALID_BACKENDS:
        raise ValueError(
            f"[relevance.semantic] backend must be one of {VALID_BACKENDS}, got {backend!r}"
        )

    top_k = int(raw.get("rerank_top_k", 20))
    # Upper clamp (security review M1): every reranked doc is one
    # cross-encoder inference per query — an unbounded top_k lets a single
    # config line pin the long-running servers' CPU. 200 = 10x the default.
    if top_k <= 0 or top_k > RERANK_TOP_K_MAX:
        raise ValueError(
            f"[relevance.semantic] rerank_top_k must be in 1..{RERANK_TOP_K_MAX}, "
            f"got {top_k}"
        )

    cache_max = int(raw.get("embed_cache_max_entries", DEFAULT_MAX_ENTRIES))
    if cache_max <= 0:
        raise ValueError(
            f"[relevance.semantic] embed_cache_max_entries must be > 0, got {cache_max}"
        )

    rrf_k = int(raw.get("rrf_k", 60))
    if rrf_k < 1:
        raise ValueError(f"[relevance.semantic] rrf_k must be >= 1, got {rrf_k}")

    weights = {
        "rrf_weight_bm25": float(raw.get("rrf_weight_bm25", 1.0)),
        "rrf_weight_vector": float(raw.get("rrf_weight_vector", 1.0)),
    }
    for name, weight in weights.items():
        if not math.isfinite(weight) or weight < 0.0:
            raise ValueError(
                f"[relevance.semantic] {name} must be finite and >= 0, got {weight}"
            )
    if all(weight == 0.0 for weight in weights.values()):
        raise ValueError(
            "[relevance.semantic] rrf_weight_bm25 and rrf_weight_vector "
            "cannot both be zero — every candidate would fuse to 0 and be dropped"
        )

    chunk = _parse_chunk_knobs(raw)

    timeout = float(raw.get("remote_timeout_seconds", 30.0))
    if not math.isfinite(timeout) or timeout <= 0.0:
        raise ValueError(
            f"[relevance.semantic] remote_timeout_seconds must be > 0, got {timeout}"
        )

    return SemanticConfig(
        backend=backend,
        embed_model=str(
            raw.get("embed_model", "jinaai/jina-embeddings-v2-base-zh")
        ),
        rerank_model=str(raw.get("rerank_model", "BAAI/bge-reranker-base")),
        model_revision=_opt_str(raw, "model_revision"),
        rerank_enabled=bool(raw.get("rerank_enabled", True)),
        rerank_top_k=top_k,
        **chunk,
        embed_cache_enabled=bool(raw.get("embed_cache_enabled", True)),
        embed_cache_max_entries=cache_max,
        rrf_k=rrf_k,
        rrf_weight_bm25=weights["rrf_weight_bm25"],
        rrf_weight_vector=weights["rrf_weight_vector"],
        remote_timeout_seconds=timeout,
        embed_endpoint=_opt_str(raw, "embed_endpoint"),
        embed_api_model=_opt_str(raw, "embed_api_model"),
        embed_api_key=_opt_str(raw, "embed_api_key"),
        rerank_endpoint=_opt_str(raw, "rerank_endpoint"),
        rerank_api_key=_opt_str(raw, "rerank_api_key"),
    )
