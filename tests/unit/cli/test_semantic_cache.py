"""Tests for engram.relevance.semantic.cache — the persistent embedding cache.

Content-addressed L2 behind the scorer's in-memory L1: SQLite (WAL) at
``~/.engram/cache/embeddings.db``, keyed by ``(embed_model, sha256(body))``.
A pure cache — deleting the file rebuilds it transparently; any cache
failure degrades to "no persistent cache", never breaks retrieval.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from engram.relevance.semantic.cache import EmbeddingCache


def _db(tmp_path: Path) -> Path:
    return tmp_path / "cache" / "embeddings.db"


def test_roundtrip_put_then_get(tmp_path: Path) -> None:
    cache = EmbeddingCache(_db(tmp_path))
    cache.put_many("acme/model", {"fp1": [1.0, 2.5, -3.25]})
    got = cache.get_many("acme/model", ["fp1"])
    assert list(got) == ["fp1"]
    assert got["fp1"] == [1.0, 2.5, -3.25]


def test_get_missing_returns_empty(tmp_path: Path) -> None:
    cache = EmbeddingCache(_db(tmp_path))
    assert cache.get_many("acme/model", ["absent"]) == {}


def test_parent_directory_created(tmp_path: Path) -> None:
    path = tmp_path / "deep" / "nested" / "embeddings.db"
    EmbeddingCache(path).put_many("m", {"fp": [0.5]})
    assert path.exists()


def test_model_partitions_the_keyspace(tmp_path: Path) -> None:
    """The same fingerprint under two models is two entries — switching
    embed_model must never serve another model's vectors."""
    cache = EmbeddingCache(_db(tmp_path))
    cache.put_many("model-a", {"fp": [1.0]})
    cache.put_many("model-b", {"fp": [2.0]})
    assert cache.get_many("model-a", ["fp"])["fp"] == [1.0]
    assert cache.get_many("model-b", ["fp"])["fp"] == [2.0]


def test_get_many_partial_hit(tmp_path: Path) -> None:
    cache = EmbeddingCache(_db(tmp_path))
    cache.put_many("m", {"a": [1.0], "b": [2.0]})
    got = cache.get_many("m", ["a", "b", "c"])
    assert set(got) == {"a", "b"}


def test_float32_precision_is_stable(tmp_path: Path) -> None:
    """Vectors are packed as float32 (the models' native dtype): a value
    that survived one roundtrip must be byte-stable on every later one."""
    cache = EmbeddingCache(_db(tmp_path))
    cache.put_many("m", {"fp": [0.1, 1e-8, 123456.789]})
    once = cache.get_many("m", ["fp"])["fp"]
    cache.put_many("m", {"fp": once})
    twice = cache.get_many("m", ["fp"])["fp"]
    assert twice == once


def test_persists_across_instances(tmp_path: Path) -> None:
    """A second process (new instance, same path) sees the first's writes —
    the point of the persistent layer."""
    EmbeddingCache(_db(tmp_path)).put_many("m", {"fp": [4.0, 5.0]})
    fresh = EmbeddingCache(_db(tmp_path))
    assert fresh.get_many("m", ["fp"])["fp"] == [4.0, 5.0]


def test_put_overwrites_same_key(tmp_path: Path) -> None:
    cache = EmbeddingCache(_db(tmp_path))
    cache.put_many("m", {"fp": [1.0]})
    cache.put_many("m", {"fp": [9.0]})
    assert cache.get_many("m", ["fp"])["fp"] == [9.0]


def test_eviction_drops_least_recently_used(tmp_path: Path) -> None:
    """Beyond max_entries the least-recently-used rows go first; a row kept
    warm by reads survives. Timestamps are a day apart because reads only
    refresh ``last_used_at`` past the touch interval (reads must not turn
    into a write per query)."""
    day = 100_000  # > the 86_400 s touch interval
    cache = EmbeddingCache(_db(tmp_path), max_entries=3)
    cache.put_many("m", {"old": [1.0]}, now=1 * day)
    cache.put_many("m", {"warm": [2.0]}, now=2 * day)
    cache.get_many("m", ["warm"], now=5 * day)  # touch: warm is now freshest
    cache.put_many("m", {"mid": [3.0]}, now=3 * day)
    cache.put_many("m", {"new": [4.0]}, now=4 * day)  # 4th row -> evict "old"
    remaining = cache.get_many("m", ["old", "warm", "mid", "new"], now=6 * day)
    assert set(remaining) == {"warm", "mid", "new"}


def test_fresh_read_does_not_rewrite_last_used(tmp_path: Path) -> None:
    """A hit inside the touch interval leaves ``last_used_at`` alone —
    otherwise every retrieval becomes an fsync'd write transaction and a
    read-only cache could serve nothing."""
    cache = EmbeddingCache(_db(tmp_path), max_entries=2)
    cache.put_many("m", {"a": [1.0]}, now=100)
    cache.get_many("m", ["a"], now=200)  # within 86_400 s: no refresh
    cache.put_many("m", {"b": [2.0]}, now=150)
    cache.put_many("m", {"c": [3.0]}, now=300)  # evicts the true LRU
    remaining = cache.get_many("m", ["a", "b", "c"], now=400)
    # "a" (stamp still 100) was evicted despite the later read.
    assert set(remaining) == {"b", "c"}


def test_corrupt_database_file_is_rebuilt(tmp_path: Path) -> None:
    """A corrupt cache file is discarded and rebuilt — it is a cache, and
    the alternative (every query failing forever) is worse than a cold
    start. No exception escapes."""
    path = _db(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"this is not a sqlite database")
    cache = EmbeddingCache(path)
    cache.put_many("m", {"fp": [1.0]})
    assert cache.get_many("m", ["fp"])["fp"] == [1.0]


def test_mismatched_blob_is_a_miss_not_a_crash(tmp_path: Path) -> None:
    """A row whose blob length disagrees with its dim column (partial write,
    disk corruption) reads as a miss, never as a garbage vector."""
    path = _db(tmp_path)
    cache = EmbeddingCache(path)
    cache.put_many("m", {"fp": [1.0, 2.0]})
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE embeddings SET vector = X'00'")
    assert cache.get_many("m", ["fp"]) == {}


def test_cache_files_are_owner_only(tmp_path: Path) -> None:
    """Embeddings are partially invertible, and the bodies they derive from
    land at 0600 — the cache must not hand other local users a side door
    (0700 dir, 0600 db file; same precedent as the observer raw files)."""
    path = _db(tmp_path)
    EmbeddingCache(path).put_many("m", {"fp": [1.0]})
    assert (path.parent.stat().st_mode & 0o777) == 0o700
    assert (path.stat().st_mode & 0o777) == 0o600


def test_oversized_vector_is_not_stored(tmp_path: Path) -> None:
    """A vector past MAX_VECTOR_DIM is skipped: max_entries bounds row
    count, this bounds row size — a misbehaving (future remote) embedder
    must not fill the disk through the cache."""
    from engram.relevance.semantic.cache import MAX_VECTOR_DIM

    cache = EmbeddingCache(_db(tmp_path))
    cache.put_many(
        "m", {"huge": [0.0] * (MAX_VECTOR_DIM + 1), "ok": [1.0]}
    )
    got = cache.get_many("m", ["huge", "ok"])
    assert set(got) == {"ok"}


def test_empty_vector_is_not_stored(tmp_path: Path) -> None:
    cache = EmbeddingCache(_db(tmp_path))
    cache.put_many("m", {"empty": [], "ok": [1.0]})
    assert set(cache.get_many("m", ["empty", "ok"])) == {"ok"}


def test_lock_timeout_never_discards_the_shared_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """sqlite3.OperationalError (busy timeout, unable to open, disk I/O) is
    a *subclass* of DatabaseError but is NOT corruption: it must degrade to
    a miss, never trigger the corrupt-file discard — deleting the shared db
    under a live concurrent writer loses that writer's rows (review
    CRITICAL)."""
    from contextlib import contextmanager

    path = _db(tmp_path)
    cache = EmbeddingCache(path)
    cache.put_many("m", {"fp": [7.0]})

    @contextmanager
    def wedged():  # type: ignore[no-untyped-def]
        raise sqlite3.OperationalError("database is locked")
        yield

    monkeypatch.setattr(cache, "_connect", wedged)
    assert cache.get_many("m", ["fp"]) == {}  # degrades, no exception
    cache.put_many("m", {"fp2": [8.0]})  # no-op, no exception
    assert path.exists()
    # A fresh instance still sees the original row — nothing was discarded.
    assert EmbeddingCache(path).get_many("m", ["fp"])["fp"] == [7.0]


def test_nonnumeric_vector_degrades_not_raises(tmp_path: Path) -> None:
    """A garbage element (wrong type) inside a vector is a degrade, not an
    escape — the cache's 'never raises' contract holds for direct callers,
    not only behind the scorer's suppress."""
    cache = EmbeddingCache(_db(tmp_path))
    cache.put_many("m", {"fp": ["oops"]})  # type: ignore[dict-item]
    assert cache.get_many("m", ["fp"]) == {}


def test_operational_failure_degrades_to_miss(tmp_path: Path) -> None:
    """If the cache cannot operate at all (here: the path is a directory),
    get returns misses and put is a no-op — retrieval must never depend on
    the cache working."""
    path = tmp_path / "isadir"
    path.mkdir()
    cache = EmbeddingCache(path)  # opening this as sqlite will fail
    cache.put_many("m", {"fp": [1.0]})  # must not raise
    assert cache.get_many("m", ["fp"]) == {}  # must not raise
