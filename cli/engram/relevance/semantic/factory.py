"""Build the configured Embedder / Reranker, or ``None`` for BM25-only.

``backend = none`` -> ``None`` (the gate stays on BM25). ``local`` lazy-imports
the fastembed backend (an actionable ImportError if the ``engram[ml]`` extra is
missing). ``remote`` builds the stdlib-urllib HTTP clients; configuration
problems (missing endpoint, rejected ``$ENV`` key ref, bad scheme) raise
``ValueError`` — actionable, surfaced to the user, never silently downgraded.

Each call constructs a fresh backend — for ``local`` that is a model load
(hundreds of MB). The consumer (the Relevance Gate, step 3) MUST build once and
reuse the backend across queries; never call the factory per query.
"""

from __future__ import annotations

from engram.core.provider_http import resolve_env_ref, validate_http_endpoint
from engram.relevance.semantic.base import Embedder, Reranker
from engram.relevance.semantic.config import SemanticConfig


def build_embedder(cfg: SemanticConfig) -> Embedder | None:
    if cfg.backend == "none":
        return None
    if cfg.backend == "local":
        from engram.relevance.semantic.local import LocalEmbedder

        return LocalEmbedder(cfg.embed_model)
    if cfg.backend == "remote":
        from engram.relevance.semantic.remote import RemoteEmbedder

        if not cfg.embed_endpoint:
            raise ValueError(
                "[relevance.semantic] embed_endpoint is required for backend=remote"
            )
        if not cfg.embed_api_model:
            raise ValueError(
                "[relevance.semantic] embed_api_model is required for backend=remote"
            )
        # Config errors (scheme, env allowlist) must be ValueError here so the
        # scorer surfaces them like ImportError instead of degrading silently.
        validate_http_endpoint(cfg.embed_endpoint, label="[relevance.semantic] embed")
        return RemoteEmbedder(
            endpoint=cfg.embed_endpoint,
            model=cfg.embed_api_model,
            api_key=resolve_env_ref(cfg.embed_api_key, field="embed_api_key"),
            timeout_seconds=cfg.remote_timeout_seconds,
        )
    raise ValueError(f"unknown semantic backend: {cfg.backend!r}")


def build_reranker(cfg: SemanticConfig) -> Reranker | None:
    if cfg.backend == "none":
        return None
    if cfg.backend == "local":
        from engram.relevance.semantic.local import LocalReranker

        return LocalReranker(cfg.rerank_model)
    if cfg.backend == "remote":
        from engram.relevance.semantic.remote import RemoteReranker

        # Remote embed-only is a valid setup: no rerank endpoint, no reranker.
        if not cfg.rerank_endpoint:
            return None
        validate_http_endpoint(cfg.rerank_endpoint, label="[relevance.semantic] rerank")
        return RemoteReranker(
            endpoint=cfg.rerank_endpoint,
            model=cfg.rerank_model,
            api_key=resolve_env_ref(cfg.rerank_api_key, field="rerank_api_key"),
            timeout_seconds=cfg.remote_timeout_seconds,
        )
    raise ValueError(f"unknown semantic backend: {cfg.backend!r}")
