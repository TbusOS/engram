"""Caller-side semantic scoring — build the embedder once, hand the gate ``vector_scores``.

The Relevance Gate stays pure: it accepts per-asset cosine similarities
(``RelevanceRequest.vector_scores``) and fuses ranks. This module is the
caller side of that contract, shared by ``engram context pack``, the MCP
server, the web preview, and the benchmark runner:

- :func:`load_semantic_config` reads ``[relevance.semantic]`` from
  ``~/.engram/config.toml`` (default ``backend = "none"`` — the
  zero-dependency BM25 path, no file or section required).
- :class:`SemanticScorer` builds the configured embedder **once** and
  reuses it across queries (a local model load is hundreds of MB — never
  per query), embedding asset bodies behind a content-keyed cache so a
  long-running server re-embeds only what changed.
- :func:`get_process_scorer` holds one scorer per process for the
  long-running callers (MCP / web); the CLI builds one per invocation.

Degradation contract (retrieval-quality design §7):

- ``backend = none`` → :meth:`SemanticScorer.vector_scores` returns ``{}``
  at zero cost; the gate runs pure BM25.
- ``backend = local`` without the ``engram[ml]`` extra → the factory's
  actionable ``ImportError`` propagates (a config problem the user must
  fix, not silently mask).
- Runtime failure (model load crash, inference crash) → log once at
  WARNING, degrade to BM25 (``{}``). A *build* failure degrades the
  scorer permanently (no per-query retry storm); an *inference* failure
  degrades only the failing query. Retrieval never crashes.
"""

from __future__ import annotations

import hashlib
import logging
import math
import threading
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path

import tomli

from engram.core.paths import user_root
from engram.relevance.gate import Asset
from engram.relevance.semantic.base import Embedder, Reranker
from engram.relevance.semantic.cache import EmbeddingCache
from engram.relevance.semantic.config import SemanticConfig, parse_semantic_config
from engram.relevance.semantic.factory import build_embedder, build_reranker

__all__ = [
    "SemanticScorer",
    "get_process_scorer",
    "load_semantic_config",
    "reset_process_scorer",
]

_LOG = logging.getLogger("engram.relevance.semantic")

EmbedderFactory = Callable[[SemanticConfig], Embedder | None]
RerankerFactory = Callable[[SemanticConfig], Reranker | None]

# Embedding models truncate around 512 tokens anyway; capping the query text
# bounds the tokenizer's work when an adversarially long task string arrives
# over the MCP/web surfaces. Asset bodies are trusted local content.
QUERY_EMBED_MAX_CHARS = 8192
# Per-doc cap for the cross-encoder: the tokenizer does O(len) work on the
# full string before its ~512-token truncation, and rerank has no content
# cache (every query re-tokenizes each body) — so an oversized body must not
# buy per-query CPU on the long-running servers (security review M1).
DOC_RERANK_MAX_CHARS = 8192


def load_semantic_config(*, config_path: Path | None = None) -> SemanticConfig:
    """Read ``[relevance.semantic]`` from ``config.toml``.

    Missing file or missing section → the default config (``backend =
    "none"``). Invalid values raise ``ValueError`` — a misconfiguration
    is actionable and must not be silently swallowed.
    """
    path = config_path if config_path is not None else user_root() / "config.toml"
    if not path.exists():
        return SemanticConfig()
    data = tomli.loads(path.read_text(encoding="utf-8"))
    relevance = data.get("relevance")
    if not isinstance(relevance, dict):
        return SemanticConfig()
    section = relevance.get("semantic")
    return parse_semantic_config(section if isinstance(section, dict) else None)


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm > 0.0 else 0.0


class _GuardedReranker:
    """Boundary guard around the built reranker, handed to the gate.

    Caps the query (adversarially long task strings arrive over the MCP /
    web surfaces; the cross-encoder truncates around 512 tokens anyway) and
    logs the *first* inference crash before re-raising — the gate catches
    the exception and silently falls back to the Stage-5 order, so this log
    line is the only place that says why. Inference is serialized: one ONNX
    session shared by threaded callers (web), one query at a time.
    """

    def __init__(self, inner: Reranker) -> None:
        self._inner = inner
        self._logged_failure = False
        self._lock = threading.Lock()

    def rerank(self, query: str, docs: list[str]) -> list[float]:
        with self._lock:
            try:
                return self._inner.rerank(
                    query[:QUERY_EMBED_MAX_CHARS],
                    [d[:DOC_RERANK_MAX_CHARS] for d in docs],
                )
            except Exception:
                if not self._logged_failure:
                    # NOTE for the remote backend (design §5 step 5): provider
                    # clients must never put API keys / Authorization headers
                    # into exception messages — exc_info lands in logs.
                    _LOG.warning(
                        "semantic rerank failed; keeping the pre-rerank order "
                        "for this query",
                        exc_info=True,
                    )
                    self._logged_failure = True
                raise


class SemanticScorer:
    """Produce per-asset cosine similarities for the gate's ``vector_scores``.

    Build one scorer and reuse it: the embedder is constructed lazily on
    first use and kept for the scorer's lifetime, and asset embeddings
    are cached keyed by ``(asset id, body fingerprint)`` — an unchanged
    body is never re-embedded, an edited one always is, and ids absent
    from the current call are pruned so the cache tracks the live corpus.
    """

    def __init__(
        self,
        config: SemanticConfig,
        *,
        embedder_factory: EmbedderFactory = build_embedder,
        reranker_factory: RerankerFactory = build_reranker,
        embedding_cache: EmbeddingCache | None = None,
    ) -> None:
        self._config = config
        self._factory = embedder_factory
        self._reranker_factory = reranker_factory
        self._embedder: Embedder | None = None
        self._build_failed = False
        self._logged_embed_failure = False
        self._reranker: _GuardedReranker | None = None
        self._reranker_build_failed = False
        # Persistent L2 (test seam: an injected cache wins; otherwise built
        # lazily from config — ~/.engram/cache/embeddings.db when enabled).
        self._l2 = embedding_cache
        self._l2_resolved = embedding_cache is not None
        # asset id -> (body fingerprint, embedding vector)
        self._cache: dict[str, tuple[str, list[float]]] = {}
        # The web server is threaded (ThreadingHTTPServer) and shares the
        # process scorer: without this lock two cold-start requests would
        # both load the model (hundreds of MB, twice) and race the cache
        # rebuild. Embedding is serialized — one model, one inference queue.
        self._lock = threading.Lock()

    def vector_scores(self, query: str, assets: Sequence[Asset]) -> dict[str, float]:
        """Cosine similarity per asset id, or ``{}`` when semantic is off/degraded."""
        if self._config.backend == "none" or not assets:
            return {}
        with self._lock:
            embedder = self._get_embedder()
            if embedder is None:
                return {}
            try:
                query_vec, asset_vecs = self._embed_corpus(
                    embedder, query[:QUERY_EMBED_MAX_CHARS], assets
                )
                return {a.id: _cosine(query_vec, asset_vecs[a.id]) for a in assets}
            except Exception:
                if not self._logged_embed_failure:
                    # NOTE for the remote backend (design §5 step 5): provider
                    # clients must never put API keys / Authorization headers
                    # into exception messages — exc_info lands in logs.
                    _LOG.warning(
                        "semantic embedding failed; falling back to BM25 "
                        "for this query",
                        exc_info=True,
                    )
                    self._logged_embed_failure = True
                return {}

    @property
    def config(self) -> SemanticConfig:
        """The scorer's parsed config — callers plumb its gate knobs
        (rrf_k / rrf weights / rerank_top_k) into RelevanceRequest."""
        return self._config

    @property
    def rerank_top_k(self) -> int:
        """``RelevanceRequest.rerank_top_k`` for this scorer's config."""
        return self._config.rerank_top_k

    def reranker(self) -> Reranker | None:
        """The configured cross-encoder for ``RelevanceRequest.reranker``.

        Built once per scorer (same discipline as the embedder: a local
        model load is hundreds of MB) and wrapped in the boundary guard.
        ``None`` when the backend is off, ``rerank_enabled = false``, or the
        build crashed — the gate then keeps the Stage-5 order. An
        ``ImportError`` (the ``engram[ml]`` extra missing) propagates: that
        is an actionable config problem.
        """
        if self._config.backend == "none" or not self._config.rerank_enabled:
            return None
        with self._lock:
            if self._reranker_build_failed:
                return None
            if self._reranker is None:
                try:
                    inner = self._reranker_factory(self._config)
                except (ImportError, ValueError):
                    # Actionable config problems surface, same as the embedder.
                    raise
                except Exception:
                    self._reranker_build_failed = True
                    # NOTE for the remote backend (design §5 step 5): build
                    # errors must not echo API keys — exc_info lands in logs.
                    _LOG.warning(
                        "semantic reranker failed to initialize; "
                        "retrieval continues without rerank",
                        exc_info=True,
                    )
                    return None
                if inner is None:
                    self._reranker_build_failed = True
                    return None
                self._reranker = _GuardedReranker(inner)
            return self._reranker

    def _get_embedder(self) -> Embedder | None:
        """Build the embedder once; a non-ImportError build crash degrades permanently."""
        if self._build_failed:
            return None
        if self._embedder is None:
            try:
                self._embedder = self._factory(self._config)
            except (ImportError, ValueError):
                # Actionable config problems ("pip install engram[ml]",
                # missing remote endpoint, rejected $ENV key ref) —
                # surface them, do not silently run without semantics.
                raise
            except Exception:
                self._build_failed = True
                _LOG.warning(
                    "semantic backend failed to initialize; retrieval continues on BM25",
                    exc_info=True,
                )
                return None
        return self._embedder

    def _get_l2(self) -> EmbeddingCache | None:
        if not self._l2_resolved:
            self._l2_resolved = True
            if self._config.embed_cache_enabled:
                self._l2 = EmbeddingCache(
                    user_root() / "cache" / "embeddings.db",
                    max_entries=self._config.embed_cache_max_entries,
                )
        return self._l2

    def _embed_corpus(
        self, embedder: Embedder, query: str, assets: Sequence[Asset]
    ) -> tuple[list[float], dict[str, list[float]]]:
        """Embed the query + any asset bodies not already cached.

        Two cache layers, both keyed by content: the in-memory L1 (asset id
        -> fingerprint + vector, pruned to the live corpus) and the
        persistent L2 (model + fingerprint -> vector, shared across
        processes). Only bodies missing from both reach the model; the
        query is always embedded fresh. The L2 is guarded — EmbeddingCache
        degrades internally, but the scorer must not bet the semantic
        signal on that contract holding.
        """
        pending: list[tuple[str, str, str]] = []  # (id, fingerprint, body)
        for a in assets:
            fp = _fingerprint(a.body)
            cached = self._cache.get(a.id)
            if cached is None or cached[0] != fp:
                pending.append((a.id, fp, a.body))

        l2 = self._get_l2() if pending else None
        from_l2: dict[str, tuple[str, list[float]]] = {}
        if l2 is not None:
            try:
                found = l2.get_many(
                    self._config.embed_model, [fp for _, fp, _ in pending]
                )
            except Exception:
                found = {}
            still_pending = []
            for asset_id, fp, body in pending:
                if fp in found:
                    from_l2[asset_id] = (fp, found[fp])
                else:
                    still_pending.append((asset_id, fp, body))
            pending = still_pending

        texts = [query] + [body for _, _, body in pending]
        embedded = embedder.embed(texts)
        if len(embedded) != len(texts):
            raise ValueError(
                f"embedder returned {len(embedded)} vectors for {len(texts)} texts"
            )
        query_vec = embedded[0]

        # A model upgrade can change the output dimensionality while the L2
        # still holds old-dim vectors under the same (model, fingerprint)
        # key. Re-embed those instead of feeding them to a strict-zip cosine
        # that would raise and park retrieval on BM25 until the cache is
        # cleared by hand.
        stale_l2 = {
            asset_id: fp
            for asset_id, (fp, vec) in from_l2.items()
            if len(vec) != len(query_vec)
        }
        if stale_l2:
            bodies_by_id = {a.id: a.body for a in assets}
            revecs = embedder.embed([bodies_by_id[i] for i in stale_l2])
            if len(revecs) != len(stale_l2):
                raise ValueError(
                    f"embedder returned {len(revecs)} vectors "
                    f"for {len(stale_l2)} texts"
                )
            corrected = {
                asset_id: (fp, vec)
                for (asset_id, fp), vec in zip(stale_l2.items(), revecs, strict=True)
            }
            from_l2 = {**from_l2, **corrected}
            if l2 is not None:
                with suppress(Exception):
                    l2.put_many(
                        self._config.embed_model,
                        {fp: vec for fp, vec in corrected.values()},
                    )

        fresh = {
            asset_id: (fp, vec)
            for (asset_id, fp, _), vec in zip(pending, embedded[1:], strict=True)
        }
        if fresh and l2 is not None:
            # A broken cache costs the cache, never the signal.
            with suppress(Exception):
                l2.put_many(
                    self._config.embed_model,
                    {fp: vec for fp, vec in fresh.values()},
                )

        new_entries = {**from_l2, **fresh}
        live_ids = {a.id for a in assets}
        # Rebuilt (not mutated in place) so removed assets drop out and the
        # cache stays bounded by the live corpus.
        self._cache = {
            asset_id: (
                new_entries[asset_id]
                if asset_id in new_entries
                else self._cache[asset_id]
            )
            for asset_id in live_ids
            if asset_id in new_entries or asset_id in self._cache
        }
        return query_vec, {asset_id: vec for asset_id, (_, vec) in self._cache.items()}


_process_scorer: SemanticScorer | None = None
_process_lock = threading.Lock()


def get_process_scorer() -> SemanticScorer:
    """One :class:`SemanticScorer` per process.

    Long-running callers (MCP server, web preview) get build-once model
    reuse for free; one-shot CLI invocations simply build here. Config is
    read once per process — a config edit needs a restart, matching the
    observer providers' behavior. Thread-safe: concurrent web requests on
    a cold process construct exactly one scorer.
    """
    global _process_scorer
    with _process_lock:
        if _process_scorer is None:
            _process_scorer = SemanticScorer(load_semantic_config())
        return _process_scorer


def reset_process_scorer() -> None:
    """Drop the process scorer (tests / config reload)."""
    global _process_scorer
    with _process_lock:
        _process_scorer = None
