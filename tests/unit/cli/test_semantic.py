"""Tests for engram.relevance.semantic — interfaces, factory, config, fallback.

These exercise the engram-side contract without the model: backend=none, the
missing-``engram[ml]`` actionable error, the protocol contract via stubs, and
config parsing. The real fastembed backend is exercised by the benchmark job.
"""

from __future__ import annotations

import importlib.util

import pytest

from engram.relevance.semantic import (
    Embedder,
    Reranker,
    SemanticConfig,
    build_embedder,
    build_reranker,
    parse_semantic_config,
)


def test_backend_none_returns_none() -> None:
    cfg = SemanticConfig(backend="none")
    assert build_embedder(cfg) is None
    assert build_reranker(cfg) is None


def test_local_without_fastembed_raises_actionable() -> None:
    if importlib.util.find_spec("fastembed") is not None:
        pytest.skip("fastembed installed; this test asserts the missing-extra path")
    with pytest.raises(ImportError, match=r"engram\[ml\]"):
        build_embedder(SemanticConfig(backend="local"))
    with pytest.raises(ImportError, match=r"engram\[ml\]"):
        build_reranker(SemanticConfig(backend="local"))


def test_remote_not_yet_implemented() -> None:
    with pytest.raises(NotImplementedError):
        build_embedder(SemanticConfig(backend="remote"))
    with pytest.raises(NotImplementedError):
        build_reranker(SemanticConfig(backend="remote"))


def test_stub_backends_satisfy_protocols() -> None:
    class StubEmbedder:
        def embed(self, texts: list[str]) -> list[list[float]]:
            return [[0.0, 0.0, 0.0] for _ in texts]

    class StubReranker:
        def rerank(self, query: str, docs: list[str]) -> list[float]:
            return [0.0 for _ in docs]

    assert isinstance(StubEmbedder(), Embedder)
    assert isinstance(StubReranker(), Reranker)


def test_parse_defaults() -> None:
    assert parse_semantic_config(None) == SemanticConfig()
    assert parse_semantic_config({}).backend == "none"


def test_parse_local_overrides() -> None:
    cfg = parse_semantic_config(
        {"backend": "LOCAL", "rerank_top_k": 30, "embed_model": "x"}
    )
    assert cfg.backend == "local"  # lower-cased
    assert cfg.rerank_top_k == 30
    assert cfg.embed_model == "x"


def test_parse_rejects_unknown_backend() -> None:
    with pytest.raises(ValueError, match="backend must be one of"):
        parse_semantic_config({"backend": "bogus"})


def test_parse_rejects_nonpositive_top_k() -> None:
    with pytest.raises(ValueError, match="rerank_top_k"):
        parse_semantic_config({"backend": "local", "rerank_top_k": 0})


def test_parse_rejects_oversized_top_k() -> None:
    """Every reranked doc is a cross-encoder inference; an unbounded top_k
    lets one config line turn each query into thousands of inferences on
    the long-running servers (security review M1). 200 = 10x the default."""
    with pytest.raises(ValueError, match="rerank_top_k"):
        parse_semantic_config({"backend": "local", "rerank_top_k": 201})
    assert parse_semantic_config({"backend": "local", "rerank_top_k": 200}).rerank_top_k == 200


def test_parse_rerank_enabled_toggle() -> None:
    """``rerank_enabled = false`` keeps the vector channel but skips the
    cross-encoder — the opt-out for machines that don't want a second model
    download (review MEDIUM: local must not imply both models silently)."""
    assert parse_semantic_config({"backend": "local"}).rerank_enabled is True
    cfg = parse_semantic_config({"backend": "local", "rerank_enabled": False})
    assert cfg.rerank_enabled is False


def test_parse_embed_cache_knobs() -> None:
    """Persistent-cache defaults: enabled, 50k-row LRU cap; both overridable."""
    cfg = parse_semantic_config({"backend": "local"})
    assert cfg.embed_cache_enabled is True
    assert cfg.embed_cache_max_entries == 50_000
    cfg = parse_semantic_config(
        {"backend": "local", "embed_cache_enabled": False, "embed_cache_max_entries": 10}
    )
    assert cfg.embed_cache_enabled is False
    assert cfg.embed_cache_max_entries == 10


def test_parse_rejects_nonpositive_cache_entries() -> None:
    with pytest.raises(ValueError, match="embed_cache_max_entries"):
        parse_semantic_config({"backend": "local", "embed_cache_max_entries": 0})


def test_api_keys_never_in_repr() -> None:
    cfg = SemanticConfig(
        backend="remote", embed_api_key="SECRET-EMBED", rerank_api_key="SECRET-RERANK"
    )
    rendered = repr(cfg)
    assert "SECRET-EMBED" not in rendered
    assert "SECRET-RERANK" not in rendered


def test_default_models_are_the_measured_selection() -> None:
    """Freeze the 2026-07-04 model selection (benchmarks/HISTORY.md).

    jina-v2-base-zh won the three-candidate CI fly-off (relevance
    recall@10 1.00, nDCG 0.833) and is fastembed-native + Apache-2.0;
    bge-reranker-base is the only fastembed-native commercially-licensed
    reranker. Changing a default means re-running the benchmark workflow
    per candidate and recording the numbers — not an edit in passing.
    """
    cfg = SemanticConfig()
    assert cfg.embed_model == "jinaai/jina-embeddings-v2-base-zh"
    assert cfg.rerank_model == "BAAI/bge-reranker-base"
    assert parse_semantic_config({}).embed_model == cfg.embed_model
    assert parse_semantic_config({}).rerank_model == cfg.rerank_model
