"""Tests for engram.relevance.semantic.remote — HTTP embedder + reranker.

Wire formats:

- Embeddings: OpenAI-compatible ``POST <endpoint>/embeddings`` with
  ``{"model", "input": [texts]}`` → ``{"data": [{"index", "embedding"}]}``.
  Covers OpenAI, ollama's ``/v1`` shim, vLLM, TEI — one format, no
  per-vendor branches.
- Rerank: ``POST <endpoint>`` (full URL, no path appending — vendors
  disagree) with ``{"model", "query", "documents"}`` →
  ``{"results" | "data": [{"index", "relevance_score"}]}`` — the shape
  shared by Cohere v2 / Jina / Voyage.

All tests drive a fake opener (no network); the error taxonomy is the
observer's ProviderError family per the retrieval-quality spec §7.
"""

from __future__ import annotations

import io
import json
import urllib.error
from typing import Any

import pytest

from engram.observer.providers.base import (
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderTimeout,
    ProviderUnavailable,
)
from engram.relevance.semantic.remote import RemoteEmbedder, RemoteReranker


class _FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_: Any) -> None:
        self._buf.close()


def _fake_opener(payload: dict[str, Any]) -> Any:
    captured: dict[str, Any] = {}

    def _opener(req: Any, timeout: float = 0) -> _FakeResponse:
        captured["url"] = req.full_url
        captured["body"] = json.loads(req.data.decode("utf-8"))
        captured["headers"] = dict(req.headers.items())
        captured["timeout"] = timeout
        return _FakeResponse(payload)

    _opener.captured = captured  # type: ignore[attr-defined]
    return _opener


def _raising_opener(exc: Exception) -> Any:
    def _opener(req: Any, timeout: float = 0) -> _FakeResponse:
        raise exc

    return _opener


# ------------------------------------------------------------------
# RemoteEmbedder
# ------------------------------------------------------------------


def _embed_payload(vectors: list[list[float]], *, shuffle: bool = False) -> dict[str, Any]:
    data = [{"index": i, "embedding": v} for i, v in enumerate(vectors)]
    if shuffle:
        data = list(reversed(data))
    return {"data": data}


def test_embedder_posts_openai_shape() -> None:
    opener = _fake_opener(_embed_payload([[1.0, 0.0], [0.0, 1.0]]))
    emb = RemoteEmbedder(
        endpoint="http://localhost:11434/v1",
        model="nomic-embed-text",
        api_key="k_TOKEN_VALUE",
        opener=opener,
    )
    out = emb.embed(["alpha", "beta"])
    assert out == [[1.0, 0.0], [0.0, 1.0]]
    cap = opener.captured
    assert cap["url"] == "http://localhost:11434/v1/embeddings"
    assert cap["body"] == {"model": "nomic-embed-text", "input": ["alpha", "beta"]}
    assert cap["headers"]["Authorization"] == "Bearer k_TOKEN_VALUE"


def test_embedder_does_not_double_append_path() -> None:
    opener = _fake_opener(_embed_payload([[1.0]]))
    emb = RemoteEmbedder(
        endpoint="https://api.example.com/v1/embeddings", model="m", opener=opener
    )
    emb.embed(["x"])
    assert opener.captured["url"] == "https://api.example.com/v1/embeddings"


def test_embedder_no_key_no_auth_header() -> None:
    opener = _fake_opener(_embed_payload([[1.0]]))
    RemoteEmbedder(endpoint="http://localhost:1/v1", model="m", opener=opener).embed(["x"])
    assert "Authorization" not in opener.captured["headers"]


def test_embedder_reassembles_by_index() -> None:
    """Vendors may return data out of order — vectors align to input order
    via the index field, never response position."""
    opener = _fake_opener(_embed_payload([[1.0, 0.0], [0.0, 1.0]], shuffle=True))
    emb = RemoteEmbedder(endpoint="http://h/v1", model="m", opener=opener)
    assert emb.embed(["a", "b"]) == [[1.0, 0.0], [0.0, 1.0]]


def test_embedder_rejects_file_scheme() -> None:
    with pytest.raises(ProviderError, match="http"):
        RemoteEmbedder(endpoint="file:///etc/passwd", model="m")


def test_embedder_wrong_count_is_provider_error() -> None:
    opener = _fake_opener(_embed_payload([[1.0]]))  # one vector for two texts
    emb = RemoteEmbedder(endpoint="http://h/v1", model="m", opener=opener)
    with pytest.raises(ProviderError, match="2"):
        emb.embed(["a", "b"])


def test_embedder_non_numeric_vector_is_provider_error() -> None:
    opener = _fake_opener({"data": [{"index": 0, "embedding": ["oops"]}]})
    emb = RemoteEmbedder(endpoint="http://h/v1", model="m", opener=opener)
    with pytest.raises(ProviderError):
        emb.embed(["a"])


@pytest.mark.parametrize(
    ("status", "exc_type"),
    [(401, ProviderAuthError), (403, ProviderAuthError),
     (429, ProviderRateLimitError), (500, ProviderUnavailable)],
)
def test_embedder_http_error_taxonomy(status: int, exc_type: type[Exception]) -> None:
    http_err = urllib.error.HTTPError("http://h", status, "boom", None, None)  # type: ignore[arg-type]
    emb = RemoteEmbedder(
        endpoint="http://h/v1", model="m", opener=_raising_opener(http_err)
    )
    with pytest.raises(exc_type):
        emb.embed(["a"])


def test_embedder_timeout_maps_to_provider_timeout() -> None:
    emb = RemoteEmbedder(
        endpoint="http://h/v1",
        model="m",
        opener=_raising_opener(urllib.error.URLError("timed out")),
    )
    with pytest.raises(ProviderTimeout):
        emb.embed(["a"])


def test_embedder_error_message_never_contains_the_key() -> None:
    """Provider exceptions land in logs via exc_info — the Bearer key must
    never appear in any exception message (spec §10 / scoring NOTE)."""
    secret = "sk_secret_TOKEN"
    http_err = urllib.error.HTTPError("http://h", 401, "denied", None, None)  # type: ignore[arg-type]
    emb = RemoteEmbedder(
        endpoint="http://h/v1",
        model="m",
        api_key=secret,
        opener=_raising_opener(http_err),
    )
    with pytest.raises(ProviderAuthError) as info:
        emb.embed(["a"])
    assert secret not in str(info.value)


# ------------------------------------------------------------------
# RemoteReranker
# ------------------------------------------------------------------


def test_reranker_posts_and_aligns_scores() -> None:
    opener = _fake_opener(
        {"results": [{"index": 1, "relevance_score": 0.9},
                     {"index": 0, "relevance_score": 0.2}]}
    )
    rr = RemoteReranker(
        endpoint="https://api.example.com/v2/rerank",
        model="rerank-2",
        api_key="k_TOKEN_VALUE",
        opener=opener,
    )
    scores = rr.rerank("q", ["doc a", "doc b"])
    assert scores == [0.2, 0.9]  # aligned to input order via index
    cap = opener.captured
    assert cap["url"] == "https://api.example.com/v2/rerank"  # no path appending
    assert cap["body"] == {"model": "rerank-2", "query": "q", "documents": ["doc a", "doc b"]}
    assert cap["headers"]["Authorization"] == "Bearer k_TOKEN_VALUE"


def test_reranker_accepts_data_key_variant() -> None:
    opener = _fake_opener({"data": [{"index": 0, "relevance_score": 0.7}]})
    rr = RemoteReranker(endpoint="http://h/rerank", model="m", opener=opener)
    assert rr.rerank("q", ["d"]) == [0.7]


def test_reranker_missing_index_is_provider_error() -> None:
    opener = _fake_opener({"results": [{"index": 0, "relevance_score": 0.7}]})
    rr = RemoteReranker(endpoint="http://h/rerank", model="m", opener=opener)
    with pytest.raises(ProviderError, match="2"):
        rr.rerank("q", ["a", "b"])


def test_reranker_rejects_file_scheme() -> None:
    with pytest.raises(ProviderError, match="http"):
        RemoteReranker(endpoint="file:///x", model="m")


def test_reranker_invalid_json_is_provider_error() -> None:
    class _Bad:
        def read(self, n: int = -1) -> bytes:
            return b"not json"

        def __enter__(self) -> _Bad:
            return self

        def __exit__(self, *_: Any) -> None:
            return None

    rr = RemoteReranker(
        endpoint="http://h/rerank",
        model="m",
        opener=lambda req, timeout=0: _Bad(),
    )
    with pytest.raises(ProviderError, match="JSON"):
        rr.rerank("q", ["d"])


def test_oversized_response_is_provider_error() -> None:
    """A hostile/broken endpoint streaming a huge body must not OOM the
    long-running servers: the read is capped (security review L1)."""
    from engram.relevance.semantic.remote import MAX_RESPONSE_BYTES

    class _Huge:
        def read(self, n: int = -1) -> bytes:
            size = n if n >= 0 else MAX_RESPONSE_BYTES + 1
            return b"x" * size

        def __enter__(self) -> _Huge:
            return self

        def __exit__(self, *_: Any) -> None:
            return None

    emb = RemoteEmbedder(
        endpoint="http://h/v1", model="m", opener=lambda req, timeout=0: _Huge()
    )
    with pytest.raises(ProviderError, match="exceeds"):
        emb.embed(["a"])


def test_redirect_to_non_http_scheme_is_refused() -> None:
    """Defense-in-depth (security review L2): a 302 to ftp:// (urllib would
    happily follow it) is refused outright, not just stripped of auth."""
    import urllib.request

    from engram.core.provider_http import NoCrossHostAuthRedirect

    handler = NoCrossHostAuthRedirect()
    req = urllib.request.Request("https://api.example.com/v1/embeddings")
    new = handler.redirect_request(
        req, fp=io.BytesIO(), code=302, msg="x", headers={}, newurl="ftp://internal/x"
    )
    assert new is None


def test_duplicate_index_is_provider_error() -> None:
    """Duplicate in-range indices must not silently last-wins into a
    mis-assigned vector: row count is part of the contract (review LOW)."""
    opener = _fake_opener(
        {
            "data": [
                {"index": 0, "embedding": [1.0]},
                {"index": 0, "embedding": [9.0]},
                {"index": 1, "embedding": [2.0]},
            ]
        }
    )
    emb = RemoteEmbedder(endpoint="http://h/v1", model="m", opener=opener)
    with pytest.raises(ProviderError, match="3 rows for 2"):
        emb.embed(["a", "b"])


def test_midstream_read_failure_maps_to_provider_unavailable() -> None:
    """A connection reset while reading the body is an OSError, not a
    URLError — it must still land in the provider taxonomy (review LOW)."""

    class _Resetting:
        def read(self, n: int = -1) -> bytes:
            raise ConnectionResetError("peer reset")

        def __enter__(self) -> _Resetting:
            return self

        def __exit__(self, *_: Any) -> None:
            return None

    emb = RemoteEmbedder(
        endpoint="http://h/v1", model="m", opener=lambda req, timeout=0: _Resetting()
    )
    with pytest.raises(ProviderUnavailable):
        emb.embed(["a"])


def test_factory_plumbs_remote_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """remote_timeout_seconds flows config -> factory -> client: the opener
    receives it on every call."""
    from engram.relevance.semantic.config import SemanticConfig
    from engram.relevance.semantic.factory import build_embedder

    cfg = SemanticConfig(
        backend="remote",
        embed_endpoint="http://h/v1",
        embed_api_model="m",
        remote_timeout_seconds=7.5,
    )
    embedder = build_embedder(cfg)
    assert embedder is not None
    opener = _fake_opener(_embed_payload([[1.0]]))
    embedder._opener = opener  # type: ignore[attr-defined]  # test seam
    embedder.embed(["x"])
    assert opener.captured["timeout"] == 7.5


def test_non_integer_index_is_provider_error() -> None:
    """A garbage index field maps into the provider taxonomy like every
    other malformed row (security review L3), not a bare TypeError."""
    opener = _fake_opener({"data": [{"index": "zero", "embedding": [1.0]}]})
    emb = RemoteEmbedder(endpoint="http://h/v1", model="m", opener=opener)
    with pytest.raises(ProviderError):
        emb.embed(["a"])
