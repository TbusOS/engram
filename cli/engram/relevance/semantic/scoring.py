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
from pathlib import Path

import tomli

from engram.core.paths import user_root
from engram.relevance.gate import Asset
from engram.relevance.semantic.base import Embedder
from engram.relevance.semantic.config import SemanticConfig, parse_semantic_config
from engram.relevance.semantic.factory import build_embedder

__all__ = [
    "SemanticScorer",
    "get_process_scorer",
    "load_semantic_config",
    "reset_process_scorer",
]

_LOG = logging.getLogger("engram.relevance.semantic")

EmbedderFactory = Callable[[SemanticConfig], Embedder | None]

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
    ) -> None:
        self._config = config
        self._factory = embedder_factory
        self._embedder: Embedder | None = None
        self._build_failed = False
        self._logged_embed_failure = False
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

    def _get_embedder(self) -> Embedder | None:
        """Build the embedder once; a non-ImportError build crash degrades permanently."""
        if self._build_failed:
            return None
        if self._embedder is None:
            try:
                self._embedder = self._factory(self._config)
            except ImportError:
                # Actionable config problem ("pip install engram[ml]") —
                # surface it, do not silently run without semantics.
                raise
            except Exception:
                self._build_failed = True
                _LOG.warning(
                    "semantic backend failed to initialize; retrieval continues on BM25",
                    exc_info=True,
                )
                return None
        return self._embedder

    def _embed_corpus(
        self, embedder: Embedder, query: str, assets: Sequence[Asset]
    ) -> tuple[list[float], dict[str, list[float]]]:
        """Embed the query + any asset bodies not already cached."""
        pending: list[tuple[str, str, str]] = []  # (id, fingerprint, body)
        for a in assets:
            fp = _fingerprint(a.body)
            cached = self._cache.get(a.id)
            if cached is None or cached[0] != fp:
                pending.append((a.id, fp, a.body))

        texts = [query] + [body for _, _, body in pending]
        embedded = embedder.embed(texts)
        if len(embedded) != len(texts):
            raise ValueError(
                f"embedder returned {len(embedded)} vectors for {len(texts)} texts"
            )
        query_vec = embedded[0]

        fresh = {
            asset_id: (fp, vec)
            for (asset_id, fp, _), vec in zip(pending, embedded[1:], strict=True)
        }
        live_ids = {a.id for a in assets}
        # Rebuilt (not mutated in place) so removed assets drop out and the
        # cache stays bounded by the live corpus.
        self._cache = {
            asset_id: fresh[asset_id] if asset_id in fresh else self._cache[asset_id]
            for asset_id in live_ids
            if asset_id in fresh or asset_id in self._cache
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
