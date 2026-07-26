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
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from pathlib import Path

import tomli

from engram.core.paths import user_root
from engram.relevance.gate import Asset
from engram.relevance.semantic.base import Embedder, Reranker
from engram.relevance.semantic.cache import EmbeddingCache
from engram.relevance.semantic.chunking import chunk_body
from engram.relevance.semantic.config import SemanticConfig, parse_semantic_config
from engram.relevance.semantic.factory import build_embedder, build_reranker
from engram.relevance.semantic.reranking import ChunkedReranker, GuardedReranker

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
        self._reranker: Reranker | None = None
        self._reranker_build_failed = False
        # Persistent L2 (test seam: an injected cache wins; otherwise built
        # lazily from config — ~/.engram/cache/embeddings.db when enabled).
        self._l2 = embedding_cache
        self._l2_resolved = embedding_cache is not None
        # L1, chunk-keyed. Index: asset id -> (body fingerprint, chunk
        # fingerprints); vectors: chunk fingerprint -> vector. A body under
        # config.chunk_min_body_bytes is one chunk, so the pre-T-215 behavior
        # is the one-element case of this shape.
        self._cache: dict[str, tuple[str, list[str]]] = {}
        self._vectors: dict[str, list[float]] = {}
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
                # Max over an asset's chunks: the question is whether the
                # asset contains the evidence, and one strong chunk is
                # exactly that. Averaging would reintroduce the dilution
                # T-215 exists to remove.
                return {
                    a.id: max(_cosine(query_vec, vec) for vec in asset_vecs[a.id])
                    for a in assets
                }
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
                # ChunkedReranker OUTSIDE the guard: the guard truncates each
                # doc at 8192 chars, so guarding first would hide the tail of a
                # long body from the splitter — exactly the bug T-215 fixes.
                # Inside, the guard sees chunks (well under its cap), still
                # serializes the ONNX session and still logs the first crash.
                self._reranker = ChunkedReranker(GuardedReranker(inner), self._config)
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

    def _chunks_of(self, body: str) -> list[str]:
        """Split a body for embedding, or return it whole when chunking is off.

        A body at or under ``chunk_min_body_bytes`` comes back as one chunk,
        so short curated primers are embedded exactly as they were before
        T-215 — that identity is what keeps the frozen gold-set floors
        reproducible with chunking on by default.
        """
        if not self._config.chunk_enabled:
            return [body]
        return chunk_body(
            body,
            max_bytes=self._config.chunk_max_bytes,
            overlap_bytes=self._config.chunk_overlap_bytes,
            min_body_bytes=self._config.chunk_min_body_bytes,
        )

    def _embed_corpus(
        self, embedder: Embedder, query: str, assets: Sequence[Asset]
    ) -> tuple[list[float], dict[str, list[list[float]]]]:
        """Embed the query + every asset chunk not already cached.

        Chunks, not bodies, are the cached unit (T-215), and both layers are
        content-keyed by chunk:

        - L1, in memory: ``chunk fingerprint -> vector`` plus an index
          ``asset id -> (body fingerprint, chunk fingerprints)``. Both are
          pruned to the live corpus on every call.
        - L2, persistent: ``(model, chunk fingerprint) -> vector``, shared
          across processes.

        Because chunk boundaries are deterministic, editing one paragraph of
        a long article re-embeds only the chunks that changed — with or
        without the persistent cache — and two assets sharing a paragraph
        share its vector. The query is always embedded fresh. The L2 is
        guarded: EmbeddingCache degrades internally, but the scorer must not
        bet the semantic signal on that contract holding.
        """
        index, wanted = self._plan(assets)
        from_l2 = self._read_l2(list(wanted))
        missing = {fp: text for fp, text in wanted.items() if fp not in from_l2}
        query_vec, fresh = self._embed_texts(embedder, query, missing)
        repaired = self._repair_dimensions(embedder, from_l2, wanted, len(query_vec))
        self._write_l2({**fresh, **repaired})

        # Rebuilt, never mutated in place, so removed assets and orphaned
        # chunks drop out and both layers stay bounded by the live corpus.
        vectors = {**self._vectors, **from_l2, **repaired, **fresh}
        live_fps = {fp for _, fps in index.values() for fp in fps}
        self._vectors = {fp: vectors[fp] for fp in live_fps if fp in vectors}
        self._cache = index
        return query_vec, {
            asset_id: [self._vectors[fp] for fp in fps]
            for asset_id, (_, fps) in index.items()
        }

    def _plan(
        self, assets: Sequence[Asset]
    ) -> tuple[dict[str, tuple[str, list[str]]], dict[str, str]]:
        """Chunk index for the live corpus + the chunk texts still to embed.

        An asset whose body fingerprint is unchanged keeps its cached chunk
        list without re-splitting; a changed body is re-chunked, and only
        chunks whose fingerprint is absent from L1 become work.
        """
        index: dict[str, tuple[str, list[str]]] = {}
        wanted: dict[str, str] = {}
        for a in assets:
            body_fp = _fingerprint(a.body)
            cached = self._cache.get(a.id)
            if cached is not None and cached[0] == body_fp:
                index[a.id] = cached
                continue
            fps: list[str] = []
            for chunk in self._chunks_of(a.body):
                chunk_fp = _fingerprint(chunk)
                fps.append(chunk_fp)
                if chunk_fp not in self._vectors:
                    # dict keys deduplicate: one embed per distinct chunk,
                    # however many assets contain it.
                    wanted[chunk_fp] = chunk
            index[a.id] = (body_fp, fps)
        return index, wanted

    def _read_l2(self, fingerprints: list[str]) -> dict[str, list[float]]:
        if not fingerprints:
            return {}
        l2 = self._get_l2()
        if l2 is None:
            return {}
        try:
            return dict(l2.get_many(self._config.embed_model, fingerprints))
        except Exception:
            # A broken cache costs the cache, never the signal.
            return {}

    def _write_l2(self, vectors: Mapping[str, Sequence[float]]) -> None:
        if not vectors:
            return
        l2 = self._get_l2()
        if l2 is None:
            return
        with suppress(Exception):
            l2.put_many(self._config.embed_model, dict(vectors))

    def _embed_texts(
        self, embedder: Embedder, query: str, texts: dict[str, str]
    ) -> tuple[list[float], dict[str, list[float]]]:
        """One model call for the query plus every missing chunk."""
        keys = list(texts)
        batch = [query] + [texts[fp] for fp in keys]
        embedded = embedder.embed(batch)
        if len(embedded) != len(batch):
            raise ValueError(
                f"embedder returned {len(embedded)} vectors for {len(batch)} texts"
            )
        return embedded[0], dict(zip(keys, embedded[1:], strict=True))

    def _repair_dimensions(
        self,
        embedder: Embedder,
        from_l2: dict[str, list[float]],
        texts: dict[str, str],
        dim: int,
    ) -> dict[str, list[float]]:
        """Re-embed cached vectors whose dimensionality no longer matches.

        A model upgrade can change the output dimensionality while the L2
        still holds old-dim vectors under the same (model, fingerprint) key.
        Without this, the strict-zip cosine would raise and park retrieval on
        BM25 until the cache is cleared by hand.
        """
        stale = [fp for fp, vec in from_l2.items() if len(vec) != dim]
        if not stale:
            return {}
        revecs = embedder.embed([texts[fp] for fp in stale])
        if len(revecs) != len(stale):
            raise ValueError(
                f"embedder returned {len(revecs)} vectors for {len(stale)} texts"
            )
        return dict(zip(stale, revecs, strict=True))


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
