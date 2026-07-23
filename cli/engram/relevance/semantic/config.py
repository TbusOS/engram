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
