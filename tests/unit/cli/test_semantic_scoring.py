"""Tests for engram.relevance.semantic.scoring — the caller-side scorer.

The Relevance Gate stays pure (it receives ``vector_scores`` and fuses
ranks); this module is the caller side: load ``[relevance.semantic]``
from ``~/.engram/config.toml``, build the embedder once per process,
embed asset bodies behind a content-keyed cache, and hand each query's
cosine map to the gate. All tests drive deterministic stub embedders —
the real fastembed model runs in the benchmark job, not the unit suite.
"""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

import pytest

from engram.relevance.gate import Asset
from engram.relevance.semantic import SemanticConfig
from engram.relevance.semantic.scoring import (
    SemanticScorer,
    get_process_scorer,
    load_semantic_config,
    reset_process_scorer,
)


@pytest.fixture(autouse=True)
def _isolated_home(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every test in this file gets a throwaway HOME.

    The scorer's persistent embedding cache defaults ON and lives under
    ``~/.engram/cache`` — without isolation, a stub-embedder test would
    write junk vectors into the developer's real cache and a later test
    would read them back (observed: the L2 served a cached body, so the
    embedder-mismatch test never reached its mismatch). Tests that care
    about HOME set their own inside the test body, which overrides this.
    """
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


def _asset(asset_id: str, body: str) -> Asset:
    return Asset(
        id=asset_id,
        scope="project",
        enforcement="default",
        subscribed_at=None,
        body=body,
        updated=date(2026, 1, 1),
        size_bytes=len(body.encode("utf-8")),
    )


class VocabEmbedder:
    """Deterministic embedder: axis per known keyword, counts calls."""

    _AXES = ("alpha", "beta", "gamma")

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        vectors = []
        for text in texts:
            vectors.append([float(text.count(axis)) for axis in self._AXES])
        return vectors


class ExplodingEmbedder:
    def embed(self, texts: list[str]) -> list[list[float]]:
        raise RuntimeError("onnx session crashed")


# ------------------------------------------------------------------
# SemanticScorer — backend gating + build-once
# ------------------------------------------------------------------


def test_backend_none_returns_empty_without_building() -> None:
    def factory(cfg: SemanticConfig) -> VocabEmbedder:
        raise AssertionError("factory must not be called for backend=none")

    scorer = SemanticScorer(SemanticConfig(), embedder_factory=factory)
    assert scorer.vector_scores("alpha", [_asset("local/a", "alpha")]) == {}


def test_embedder_built_once_across_queries() -> None:
    built: list[VocabEmbedder] = []

    def factory(cfg: SemanticConfig) -> VocabEmbedder:
        built.append(VocabEmbedder())
        return built[-1]

    scorer = SemanticScorer(
        SemanticConfig(backend="local"), embedder_factory=factory
    )
    assets = [_asset("local/a", "alpha alpha")]
    scorer.vector_scores("alpha", assets)
    scorer.vector_scores("beta", assets)
    assert len(built) == 1


def test_cosine_scores_rank_matching_body_higher() -> None:
    scorer = SemanticScorer(
        SemanticConfig(backend="local"), embedder_factory=lambda cfg: VocabEmbedder()
    )
    scores = scorer.vector_scores(
        "alpha",
        [_asset("local/hit", "alpha alpha"), _asset("local/miss", "beta")],
    )
    assert scores["local/hit"] == pytest.approx(1.0)
    assert scores["local/miss"] == pytest.approx(0.0)


def test_zero_norm_query_scores_all_zero() -> None:
    scorer = SemanticScorer(
        SemanticConfig(backend="local"), embedder_factory=lambda cfg: VocabEmbedder()
    )
    scores = scorer.vector_scores("unknown words", [_asset("local/a", "alpha")])
    assert scores == {"local/a": 0.0}


# ------------------------------------------------------------------
# Embedding cache — content-keyed, prunes removed assets
# ------------------------------------------------------------------


def test_unchanged_bodies_embed_once() -> None:
    embedder = VocabEmbedder()
    scorer = SemanticScorer(
        SemanticConfig(backend="local"), embedder_factory=lambda cfg: embedder
    )
    assets = [_asset("local/a", "alpha"), _asset("local/b", "beta")]
    scorer.vector_scores("alpha", assets)
    scorer.vector_scores("beta", assets)
    # First call embeds query + both bodies; second embeds only the query.
    embedded_texts = [text for call in embedder.calls for text in call]
    assert embedded_texts.count("alpha") == 2  # query once + body once
    assert embedded_texts.count("beta") == 2  # body once + query once


def test_changed_body_is_reembedded() -> None:
    embedder = VocabEmbedder()
    scorer = SemanticScorer(
        SemanticConfig(backend="local"), embedder_factory=lambda cfg: embedder
    )
    scorer.vector_scores("alpha", [_asset("local/a", "alpha")])
    scores = scorer.vector_scores("gamma", [_asset("local/a", "gamma gamma")])
    assert scores["local/a"] == pytest.approx(1.0)


def test_removed_assets_leave_no_scores() -> None:
    embedder = VocabEmbedder()
    scorer = SemanticScorer(
        SemanticConfig(backend="local"), embedder_factory=lambda cfg: embedder
    )
    scorer.vector_scores("alpha", [_asset("local/a", "alpha"), _asset("local/b", "beta")])
    scores = scorer.vector_scores("alpha", [_asset("local/a", "alpha")])
    assert set(scores) == {"local/a"}


# ------------------------------------------------------------------
# Degradation contract (design spec §7)
# ------------------------------------------------------------------


def test_missing_extra_import_error_propagates() -> None:
    def factory(cfg: SemanticConfig) -> VocabEmbedder:
        raise ImportError("local semantic backend needs fastembed — `pip install engram[ml]`")

    scorer = SemanticScorer(SemanticConfig(backend="local"), embedder_factory=factory)
    with pytest.raises(ImportError, match=r"engram\[ml\]"):
        scorer.vector_scores("alpha", [_asset("local/a", "alpha")])


def test_config_value_error_propagates_not_degrades() -> None:
    """A ValueError from the factory is a config problem (bad remote
    endpoint, rejected $ENV ref) the user must fix — like ImportError it
    surfaces; silent BM25 downgrade would hide it forever."""

    def factory(cfg: SemanticConfig) -> VocabEmbedder:
        raise ValueError("[relevance.semantic] embed_endpoint is required")

    scorer = SemanticScorer(SemanticConfig(backend="remote"), embedder_factory=factory)
    with pytest.raises(ValueError, match="embed_endpoint"):
        scorer.vector_scores("alpha", [_asset("local/a", "alpha")])


def test_reranker_config_value_error_propagates() -> None:
    def factory(cfg: SemanticConfig) -> object:
        raise ValueError("env var 'HOME' is not in the api_key allowlist")

    scorer = SemanticScorer(
        SemanticConfig(backend="remote"), reranker_factory=factory
    )
    with pytest.raises(ValueError, match="allowlist"):
        scorer.reranker()


def test_build_crash_degrades_permanently_and_logs_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls = {"n": 0}

    def factory(cfg: SemanticConfig) -> VocabEmbedder:
        calls["n"] += 1
        raise RuntimeError("model load crashed")

    scorer = SemanticScorer(SemanticConfig(backend="local"), embedder_factory=factory)
    with caplog.at_level(logging.WARNING, logger="engram.relevance.semantic"):
        assert scorer.vector_scores("alpha", [_asset("local/a", "alpha")]) == {}
        assert scorer.vector_scores("beta", [_asset("local/a", "alpha")]) == {}
    assert calls["n"] == 1  # no retry storm: one build attempt per scorer
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1


def test_embed_crash_degrades_query_and_logs_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    scorer = SemanticScorer(
        SemanticConfig(backend="local"),
        embedder_factory=lambda cfg: ExplodingEmbedder(),
    )
    with caplog.at_level(logging.WARNING, logger="engram.relevance.semantic"):
        assert scorer.vector_scores("alpha", [_asset("local/a", "alpha")]) == {}
        assert scorer.vector_scores("beta", [_asset("local/a", "alpha")]) == {}
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1


# ------------------------------------------------------------------
# load_semantic_config — ~/.engram/config.toml [relevance.semantic]
# ------------------------------------------------------------------


def test_load_config_missing_file_defaults(tmp_path: Path) -> None:
    cfg = load_semantic_config(config_path=tmp_path / "absent.toml")
    assert cfg == SemanticConfig()


def test_load_config_missing_section_defaults(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("[ui]\ntheme = 'dark'\n", encoding="utf-8")
    assert load_semantic_config(config_path=path) == SemanticConfig()


def test_load_config_reads_relevance_semantic_table(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        '[relevance.semantic]\nbackend = "local"\nembed_model = "acme/embed"\n',
        encoding="utf-8",
    )
    cfg = load_semantic_config(config_path=path)
    assert cfg.backend == "local"
    assert cfg.embed_model == "acme/embed"


def test_load_config_invalid_backend_raises(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('[relevance.semantic]\nbackend = "bogus"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="backend must be one of"):
        load_semantic_config(config_path=path)


def test_load_config_defaults_to_user_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    engram_dir = tmp_path / ".engram"
    engram_dir.mkdir()
    (engram_dir / "config.toml").write_text(
        '[relevance.semantic]\nbackend = "local"\n', encoding="utf-8"
    )
    assert load_semantic_config().backend == "local"


# ------------------------------------------------------------------
# get_process_scorer — one scorer per process (build-once for servers)
# ------------------------------------------------------------------


def test_process_scorer_is_singleton(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    reset_process_scorer()
    try:
        first = get_process_scorer()
        assert get_process_scorer() is first
    finally:
        reset_process_scorer()


def test_reset_process_scorer_forgets_instance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    reset_process_scorer()
    try:
        first = get_process_scorer()
        reset_process_scorer()
        assert get_process_scorer() is not first
    finally:
        reset_process_scorer()


# ------------------------------------------------------------------
# Threaded callers (web = ThreadingHTTPServer shares one scorer)
# ------------------------------------------------------------------


def test_concurrent_cold_start_builds_embedder_once() -> None:
    import threading
    import time

    built: list[VocabEmbedder] = []
    release = threading.Event()

    def slow_factory(cfg: SemanticConfig) -> VocabEmbedder:
        release.wait(timeout=5)
        time.sleep(0.01)  # widen the race window
        built.append(VocabEmbedder())
        return built[-1]

    scorer = SemanticScorer(SemanticConfig(backend="local"), embedder_factory=slow_factory)
    assets = [_asset("local/a", "alpha")]
    results: list[dict[str, float]] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            results.append(scorer.vector_scores("alpha", assets))
        except BaseException as exc:  # noqa: BLE001 - collected for assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    release.set()
    for t in threads:
        t.join(timeout=10)

    assert not errors
    assert len(built) == 1  # one model load, however many concurrent requests
    assert all(r == {"local/a": pytest.approx(1.0)} for r in results)


def test_empty_asset_list_never_builds_the_model() -> None:
    def factory(cfg: SemanticConfig) -> VocabEmbedder:
        raise AssertionError("empty corpus must not pay a model load")

    scorer = SemanticScorer(SemanticConfig(backend="local"), embedder_factory=factory)
    assert scorer.vector_scores("alpha", []) == {}


def test_vector_count_mismatch_degrades_not_raises(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class ShortEmbedder:
        def embed(self, texts: list[str]) -> list[list[float]]:
            return [[1.0, 0.0, 0.0]]  # always one vector, whatever was asked

    scorer = SemanticScorer(
        SemanticConfig(backend="local"), embedder_factory=lambda cfg: ShortEmbedder()
    )
    with caplog.at_level(logging.WARNING, logger="engram.relevance.semantic"):
        assert scorer.vector_scores("alpha", [_asset("local/a", "alpha")]) == {}
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_overlong_query_is_capped_before_embedding() -> None:
    from engram.relevance.semantic.scoring import QUERY_EMBED_MAX_CHARS

    embedder = VocabEmbedder()
    scorer = SemanticScorer(
        SemanticConfig(backend="local"), embedder_factory=lambda cfg: embedder
    )
    scorer.vector_scores("alpha " * 10_000, [_asset("local/a", "alpha")])
    assert len(embedder.calls[0][0]) == QUERY_EMBED_MAX_CHARS


# ------------------------------------------------------------------
# Persistent embedding cache (L2) integration
# ------------------------------------------------------------------


def test_persistent_cache_avoids_reembedding_across_scorers(tmp_path: Path) -> None:
    """A second scorer (fresh process, empty L1) sharing the cache path
    embeds only the query — the body vector comes from the L2 cache."""
    from engram.relevance.semantic.cache import EmbeddingCache

    cache = EmbeddingCache(tmp_path / "embeddings.db")
    assets = [_asset("local/a", "alpha alpha")]

    first_embedder = VocabEmbedder()
    first = SemanticScorer(
        SemanticConfig(backend="local"),
        embedder_factory=lambda cfg: first_embedder,
        embedding_cache=cache,
    )
    first.vector_scores("alpha", assets)
    assert ["alpha", "alpha alpha"] in first_embedder.calls  # query + body

    second_embedder = VocabEmbedder()
    second = SemanticScorer(
        SemanticConfig(backend="local"),
        embedder_factory=lambda cfg: second_embedder,
        embedding_cache=cache,
    )
    scores = second.vector_scores("alpha", assets)
    assert scores["local/a"] == pytest.approx(1.0)
    assert second_embedder.calls == [["alpha"]]  # query only — body was cached


def test_persistent_cache_partitioned_by_model(tmp_path: Path) -> None:
    """Switching embed_model must not serve the old model's vectors: the
    cache key includes the model, so a different model re-embeds."""
    from engram.relevance.semantic.cache import EmbeddingCache

    cache = EmbeddingCache(tmp_path / "embeddings.db")
    assets = [_asset("local/a", "alpha")]
    SemanticScorer(
        SemanticConfig(backend="local", embed_model="model-a"),
        embedder_factory=lambda cfg: VocabEmbedder(),
        embedding_cache=cache,
    ).vector_scores("alpha", assets)

    other = VocabEmbedder()
    SemanticScorer(
        SemanticConfig(backend="local", embed_model="model-b"),
        embedder_factory=lambda cfg: other,
        embedding_cache=cache,
    ).vector_scores("alpha", assets)
    assert other.calls == [["alpha", "alpha"]]  # body re-embedded under model-b


def test_cache_disabled_by_config_creates_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    scorer = SemanticScorer(
        SemanticConfig(backend="local", embed_cache_enabled=False),
        embedder_factory=lambda cfg: VocabEmbedder(),
    )
    scorer.vector_scores("alpha", [_asset("local/a", "alpha")])
    assert not (tmp_path / ".engram" / "cache" / "embeddings.db").exists()


def test_cache_enabled_by_default_writes_under_user_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    scorer = SemanticScorer(
        SemanticConfig(backend="local"),
        embedder_factory=lambda cfg: VocabEmbedder(),
    )
    scorer.vector_scores("alpha", [_asset("local/a", "alpha")])
    assert (tmp_path / ".engram" / "cache" / "embeddings.db").exists()


def test_l2_dim_mismatch_reembeds_instead_of_crashing(tmp_path: Path) -> None:
    """A model upgrade can change the output dimensionality while the L2
    still holds old-dim vectors under the same (model, fingerprint) key.
    Those stale hits must be re-embedded — not fed into a strict-zip cosine
    that would throw and silently park retrieval on BM25 forever."""
    import hashlib

    from engram.relevance.semantic.cache import EmbeddingCache

    cache = EmbeddingCache(tmp_path / "embeddings.db")
    body = "alpha alpha"
    fp = hashlib.sha256(body.encode("utf-8")).hexdigest()
    cfg = SemanticConfig(backend="local")
    # Stale entry: 5 dims, while VocabEmbedder emits 3.
    cache.put_many(cfg.embed_model, {fp: [0.1, 0.2, 0.3, 0.4, 0.5]})

    scorer = SemanticScorer(
        cfg, embedder_factory=lambda c: VocabEmbedder(), embedding_cache=cache
    )
    scores = scorer.vector_scores("alpha", [_asset("local/a", body)])
    assert scores["local/a"] == pytest.approx(1.0)  # re-embedded, not crashed
    # The corrected vector replaced the stale one in the L2.
    assert len(cache.get_many(cfg.embed_model, [fp])[fp]) == 3


def test_broken_cache_never_kills_the_semantic_signal(tmp_path: Path) -> None:
    """A cache that raises (contract violation — EmbeddingCache degrades
    internally, but the scorer must not bet on that) costs only the cache:
    scores still come back from the embedder."""

    class ExplodingCache:
        def get_many(self, model: str, fps: object, **kw: object) -> dict[str, list[float]]:
            raise RuntimeError("cache blew up")

        def put_many(self, model: str, vectors: object, **kw: object) -> None:
            raise RuntimeError("cache blew up")

    scorer = SemanticScorer(
        SemanticConfig(backend="local"),
        embedder_factory=lambda cfg: VocabEmbedder(),
        embedding_cache=ExplodingCache(),  # type: ignore[arg-type]
    )
    scores = scorer.vector_scores("alpha", [_asset("local/a", "alpha alpha")])
    assert scores["local/a"] == pytest.approx(1.0)


# ------------------------------------------------------------------
# SemanticScorer.reranker — caller-side Stage 5.5 (T-151r)
# ------------------------------------------------------------------


class RecordingReranker:
    """Deterministic Reranker stub: fixed score per doc, records calls."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str]]] = []

    def rerank(self, query: str, docs: list[str]) -> list[float]:
        self.calls.append((query, list(docs)))
        return [float(len(d)) for d in docs]


class ExplodingReranker:
    def rerank(self, query: str, docs: list[str]) -> list[float]:
        raise RuntimeError("onnx session crashed")


def test_reranker_backend_none_returns_none_without_building() -> None:
    def factory(cfg: SemanticConfig) -> RecordingReranker:
        raise AssertionError("factory must not be called for backend=none")

    scorer = SemanticScorer(SemanticConfig(), reranker_factory=factory)
    assert scorer.reranker() is None


def test_reranker_built_once_across_calls() -> None:
    built: list[RecordingReranker] = []

    def factory(cfg: SemanticConfig) -> RecordingReranker:
        built.append(RecordingReranker())
        return built[-1]

    scorer = SemanticScorer(SemanticConfig(backend="local"), reranker_factory=factory)
    first = scorer.reranker()
    second = scorer.reranker()
    assert first is not None
    assert first is second
    assert len(built) == 1


def test_reranker_import_error_propagates() -> None:
    def factory(cfg: SemanticConfig) -> RecordingReranker:
        raise ImportError("local semantic backend needs fastembed — `pip install engram[ml]`")

    scorer = SemanticScorer(SemanticConfig(backend="local"), reranker_factory=factory)
    with pytest.raises(ImportError, match=r"engram\[ml\]"):
        scorer.reranker()


def test_reranker_build_crash_degrades_permanently_and_logs_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls = {"n": 0}

    def factory(cfg: SemanticConfig) -> RecordingReranker:
        calls["n"] += 1
        raise RuntimeError("model load crashed")

    scorer = SemanticScorer(SemanticConfig(backend="local"), reranker_factory=factory)
    with caplog.at_level(logging.WARNING, logger="engram.relevance.semantic"):
        assert scorer.reranker() is None
        assert scorer.reranker() is None
    assert calls["n"] == 1  # no retry storm: one build attempt per scorer
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1


def test_reranker_wrapper_caps_overlong_query() -> None:
    from engram.relevance.semantic.scoring import QUERY_EMBED_MAX_CHARS

    inner = RecordingReranker()
    scorer = SemanticScorer(
        SemanticConfig(backend="local"), reranker_factory=lambda cfg: inner
    )
    reranker = scorer.reranker()
    assert reranker is not None
    scores = reranker.rerank("alpha " * 10_000, ["doc one", "doc two longer"])
    assert len(inner.calls[0][0]) == QUERY_EMBED_MAX_CHARS
    assert scores == [float(len("doc one")), float(len("doc two longer"))]


def test_reranker_disabled_by_config_returns_none_without_building() -> None:
    def factory(cfg: SemanticConfig) -> RecordingReranker:
        raise AssertionError("factory must not be called when rerank is disabled")

    scorer = SemanticScorer(
        SemanticConfig(backend="local", rerank_enabled=False),
        reranker_factory=factory,
    )
    assert scorer.reranker() is None


def test_reranker_wrapper_caps_overlong_docs() -> None:
    """Each doc is capped before it reaches the cross-encoder: the ONNX
    tokenizer does O(len) work on the full string before its 512-token
    truncation, so an oversized body must not buy per-query CPU on the
    long-running servers (security review M1)."""
    from engram.relevance.semantic.scoring import DOC_RERANK_MAX_CHARS

    inner = RecordingReranker()
    scorer = SemanticScorer(
        SemanticConfig(backend="local"), reranker_factory=lambda cfg: inner
    )
    reranker = scorer.reranker()
    assert reranker is not None
    reranker.rerank("alpha", ["x" * (DOC_RERANK_MAX_CHARS * 3), "short"])
    sent_docs = inner.calls[0][1]
    assert len(sent_docs[0]) == DOC_RERANK_MAX_CHARS
    assert sent_docs[1] == "short"


def test_reranker_wrapper_logs_inference_failure_once_and_reraises(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The wrapper logs the first inference crash (the gate silently falls
    back to the Stage-5 order — someone must say why) then re-raises so the
    gate's degradation path engages. Later crashes stay quiet."""
    scorer = SemanticScorer(
        SemanticConfig(backend="local"),
        reranker_factory=lambda cfg: ExplodingReranker(),
    )
    reranker = scorer.reranker()
    assert reranker is not None
    with caplog.at_level(logging.WARNING, logger="engram.relevance.semantic"):
        with pytest.raises(RuntimeError, match="onnx session crashed"):
            reranker.rerank("alpha", ["doc"])
        with pytest.raises(RuntimeError, match="onnx session crashed"):
            reranker.rerank("alpha", ["doc"])
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
