"""Remote HTTP embedder + reranker — stdlib urllib, observer discipline.

Wire formats (retrieval-quality design §4.1, narrowed 2026-07-24):

- **Embeddings: OpenAI-compatible** ``POST <endpoint>/embeddings`` with
  ``{"model", "input": [texts]}`` → ``{"data": [{"index", "embedding"}]}``.
  One format covers OpenAI, ollama's ``/v1`` shim, vLLM, and TEI, so no
  per-vendor branches; native ollama ``/api/embeddings`` can be added
  later if someone actually needs it.
- **Rerank: the Cohere-v2 / Jina / Voyage shape** — ``POST <endpoint>``
  (the *full* URL; vendors disagree on paths, so nothing is appended)
  with ``{"model", "query", "documents"}`` →
  ``{"results" | "data": [{"index", "relevance_score"}]}``.

Security discipline is shared with the observer providers via
:mod:`engram.core.provider_http`: http(s)-only endpoints, Authorization
stripped on cross-host redirects, and the error taxonomy is the
observer's ``ProviderError`` family so callers degrade uniformly.
Exception messages carry status codes and reasons, never the key.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from engram.core.provider_http import safe_opener, validate_http_endpoint
from engram.observer.providers.base import (
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderTimeout,
    ProviderUnavailable,
)

__all__ = ["DEFAULT_TIMEOUT_SECONDS", "MAX_RESPONSE_BYTES", "RemoteEmbedder", "RemoteReranker"]

DEFAULT_TIMEOUT_SECONDS = 30.0
# Response-size cap (security review L1): a hostile or broken endpoint
# streaming an unbounded body must cost a degraded query, not the
# long-running server's memory. 64 MB comfortably fits any legitimate
# embedding batch (100 texts x 4096 dims is ~8 MB of JSON).
MAX_RESPONSE_BYTES = 64 * 1024 * 1024


def _post_json(
    *,
    url: str,
    payload: dict[str, Any],
    api_key: str | None,
    timeout_seconds: float,
    opener: Any | None,
    label: str,
) -> dict[str, Any]:
    """POST ``payload`` as JSON; map failures onto the provider taxonomy.

    Messages carry the label, HTTP status, and reason — never the key.
    """
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=body, method="POST", headers=headers)
    try:
        if opener is not None:
            resp = opener(req, timeout=timeout_seconds)
        else:
            resp = safe_opener().open(req, timeout=timeout_seconds)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise ProviderAuthError(
                f"{label} auth failure (HTTP {exc.code}): {exc.reason}"
            ) from exc
        if exc.code == 429:
            raise ProviderRateLimitError(
                f"{label} rate limited (HTTP 429): {exc.reason}"
            ) from exc
        if 500 <= exc.code < 600:
            raise ProviderUnavailable(
                f"{label} server error (HTTP {exc.code}): {exc.reason}"
            ) from exc
        raise ProviderError(f"{label} HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        if "timed out" in str(exc).lower():
            raise ProviderTimeout(
                f"{label} call timed out after {timeout_seconds}s: {exc}"
            ) from exc
        raise ProviderUnavailable(f"{label} unreachable: {exc}") from exc
    except TimeoutError as exc:
        raise ProviderTimeout(
            f"{label} call timed out after {timeout_seconds}s: {exc}"
        ) from exc

    with resp:
        try:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
        except OSError as exc:
            # Mid-stream failures (connection reset, incomplete read, TLS
            # errors) are OSError, not URLError — keep them in the taxonomy.
            raise ProviderUnavailable(
                f"{label} connection failed while reading the response: {exc}"
            ) from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ProviderError(
                f"{label} response exceeds {MAX_RESPONSE_BYTES} bytes; refusing"
            )
        try:
            data = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ProviderError(f"{label} returned invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ProviderError(f"{label} response is not a JSON object")
    return data


def _indexed_rows(
    data: dict[str, Any], *, keys: tuple[str, ...], label: str
) -> list[Any]:
    for key in keys:
        rows = data.get(key)
        if isinstance(rows, list):
            return rows
    raise ProviderError(f"{label} response has no {' / '.join(keys)} array")


def _by_index(
    rows: list[Any],
    *,
    count: int,
    value_key: str,
    label: str,
) -> list[Any]:
    """Reassemble per-input values by each row's ``index`` field.

    Vendors may return rows out of order; alignment comes from the index,
    never the response position. Any gap or duplicate is a contract
    violation — the caller must not mis-assign scores to documents.
    """
    if len(rows) != count:
        raise ProviderError(f"{label} returned {len(rows)} rows for {count} inputs")
    out: dict[int, Any] = {}
    for row in rows:
        if not isinstance(row, dict) or "index" not in row or value_key not in row:
            raise ProviderError(f"{label} row missing index / {value_key}: {row!r}")
        try:
            out[int(row["index"])] = row[value_key]
        except (TypeError, ValueError) as exc:
            raise ProviderError(
                f"{label} row has a non-integer index: {row['index']!r}"
            ) from exc
    if sorted(out) != list(range(count)):
        raise ProviderError(
            f"{label} returned {len(out)} rows for {count} inputs"
        )
    return [out[i] for i in range(count)]


class RemoteEmbedder:
    """OpenAI-compatible ``/embeddings`` client (satisfies ``Embedder``)."""

    def __init__(
        self,
        *,
        endpoint: str,
        model: str,
        api_key: str | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        opener: Any | None = None,
    ) -> None:
        try:
            validate_http_endpoint(endpoint, label="remote embedder")
        except ValueError as exc:
            raise ProviderError(str(exc)) from exc
        if endpoint.rstrip("/").endswith("/embeddings"):
            self._url = endpoint
        else:
            self._url = endpoint.rstrip("/") + "/embeddings"
        self._model = model
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._opener = opener

    def embed(self, texts: list[str]) -> list[list[float]]:
        data = _post_json(
            url=self._url,
            payload={"model": self._model, "input": texts},
            api_key=self._api_key,
            timeout_seconds=self._timeout,
            opener=self._opener,
            label="remote embedder",
        )
        rows = _indexed_rows(data, keys=("data",), label="remote embedder")
        vectors = _by_index(
            rows, count=len(texts), value_key="embedding", label="remote embedder"
        )
        try:
            return [[float(x) for x in vec] for vec in vectors]
        except (TypeError, ValueError) as exc:
            raise ProviderError(
                f"remote embedder returned a non-numeric embedding: {exc}"
            ) from exc


class RemoteReranker:
    """Cohere-v2 / Jina / Voyage-shaped rerank client (satisfies ``Reranker``)."""

    def __init__(
        self,
        *,
        endpoint: str,
        model: str,
        api_key: str | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        opener: Any | None = None,
    ) -> None:
        try:
            validate_http_endpoint(endpoint, label="remote reranker")
        except ValueError as exc:
            raise ProviderError(str(exc)) from exc
        self._url = endpoint  # full URL — vendors disagree on paths
        self._model = model
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._opener = opener

    def rerank(self, query: str, docs: list[str]) -> list[float]:
        data = _post_json(
            url=self._url,
            payload={"model": self._model, "query": query, "documents": docs},
            api_key=self._api_key,
            timeout_seconds=self._timeout,
            opener=self._opener,
            label="remote reranker",
        )
        rows = _indexed_rows(data, keys=("results", "data"), label="remote reranker")
        scores = _by_index(
            rows, count=len(docs), value_key="relevance_score", label="remote reranker"
        )
        try:
            return [float(s) for s in scores]
        except (TypeError, ValueError) as exc:
            raise ProviderError(
                f"remote reranker returned a non-numeric score: {exc}"
            ) from exc
