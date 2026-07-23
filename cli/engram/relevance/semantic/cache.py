"""Persistent embedding cache — content-addressed L2 behind the scorer's L1.

SQLite (WAL) at ``~/.engram/cache/embeddings.db``, keyed by
``(embed_model, sha256(body))``. Content addressing makes the cache
project-agnostic: the same body embedded from any project or process hits
the same row, and no caller has to thread a project path into the scorer.

This is a *cache*, never the source of truth (retrieval-quality design §6):

- every failure mode degrades — ``get_many`` returns misses, ``put_many``
  becomes a no-op, one WARNING is logged per instance;
- a corrupt database file is discarded and rebuilt (a cold cache beats a
  permanently failing one);
- rows whose blob disagrees with their recorded dimension read as misses
  and are deleted.

Concurrency: CLI one-shots, the MCP server, and the threaded web preview
may all touch the file at once. Each operation opens a short-lived
connection (WAL + busy timeout) and commits — SQLite's own locking does
the multi-process work; no flock, no long-lived handles.

Vectors are packed as float32 (the ONNX models' native dtype), ~3 KB per
768-dim vector. Eviction is least-recently-used past ``max_entries``.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from array import array
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar

__all__ = ["DEFAULT_MAX_ENTRIES", "EmbeddingCache"]

_LOG = logging.getLogger("engram.relevance.semantic")

_T = TypeVar("_T")

DEFAULT_MAX_ENTRIES = 50_000
# Row-size ceiling (security review M2): max_entries bounds the row count,
# this bounds each row. Local models emit 384-4096 dims; a misbehaving
# (future remote) embedder must not fill the disk through the cache.
MAX_VECTOR_DIM = 8192
# Reads refresh a row's last_used_at only when it is older than this —
# otherwise every retrieval would be an fsync'd write transaction, and a
# read-only cache could serve nothing. Day-granularity LRU is plenty.
TOUCH_INTERVAL_SECONDS = 86_400
# Keep IN-clause parameter counts under SQLite's legacy 999-variable limit.
_CHUNK = 500

_SCHEMA = """
CREATE TABLE IF NOT EXISTS embeddings (
    model        TEXT    NOT NULL,
    fingerprint  TEXT    NOT NULL,
    dim          INTEGER NOT NULL,
    vector       BLOB    NOT NULL,
    last_used_at INTEGER NOT NULL,
    PRIMARY KEY (model, fingerprint)
);
CREATE INDEX IF NOT EXISTS idx_embeddings_lru ON embeddings (last_used_at);
"""


def _pack(vector: Sequence[float]) -> bytes:
    # Host-endian float32: fine for a per-machine cache; a ~/.engram shared
    # across mixed-endian hosts would read wrong values (not detectable by
    # the length check). Endianness has not varied on supported platforms.
    return array("f", vector).tobytes()


def _unpack(blob: bytes, dim: int) -> list[float] | None:
    """Decode a stored vector; ``None`` when the blob disagrees with dim."""
    if dim <= 0 or len(blob) != dim * 4:
        return None
    values = array("f")
    values.frombytes(blob)
    return [float(x) for x in values]


def _chunks(items: Sequence[str]) -> Iterator[Sequence[str]]:
    for start in range(0, len(items), _CHUNK):
        yield items[start : start + _CHUNK]


class EmbeddingCache:
    """Content-addressed persistent vector cache. Safe to share a path
    across processes; instances themselves are cheap (no held connection).
    """

    def __init__(
        self, path: Path, *, max_entries: int = DEFAULT_MAX_ENTRIES
    ) -> None:
        self._path = path
        self._max_entries = max_entries
        self._logged_failure = False
        self._rebuilt_once = False

    # -------------------------------------------------- public API

    def get_many(
        self, model: str, fingerprints: Sequence[str], *, now: int | None = None
    ) -> dict[str, list[float]]:
        """Cached vectors for ``fingerprints`` under ``model``; misses are
        simply absent.

        The lookup itself is read-only; maintenance (refreshing
        ``last_used_at`` past the touch interval, deleting undecodable
        rows) runs as a separate best-effort operation, so hits are served
        even when the maintenance write cannot land (read-only media, a
        wedged concurrent writer).
        """
        if not fingerprints:
            return {}
        stamp = int(time.time()) if now is None else now

        def read_op(
            conn: sqlite3.Connection,
        ) -> tuple[dict[str, list[float]], list[str], list[str]]:
            found: dict[str, list[float]] = {}
            bad: list[str] = []
            stale: list[str] = []
            for chunk in _chunks(fingerprints):
                marks = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT fingerprint, dim, vector, last_used_at "
                    f"FROM embeddings "
                    f"WHERE model = ? AND fingerprint IN ({marks})",
                    (model, *chunk),
                ).fetchall()
                for fingerprint, dim, blob, last_used in rows:
                    vector = _unpack(blob, dim)
                    if vector is None:
                        bad.append(fingerprint)
                    else:
                        found[fingerprint] = vector
                        if stamp - last_used > TOUCH_INTERVAL_SECONDS:
                            stale.append(fingerprint)
            return found, bad, stale

        result = self._run(read_op)
        if result is None:
            return {}
        found, bad, stale = result

        if bad or stale:

            def maintain_op(conn: sqlite3.Connection) -> None:
                for chunk in _chunks(stale):
                    marks = ",".join("?" for _ in chunk)
                    conn.execute(
                        f"UPDATE embeddings SET last_used_at = ? "
                        f"WHERE model = ? AND fingerprint IN ({marks})",
                        (stamp, model, *chunk),
                    )
                for chunk in _chunks(bad):
                    marks = ",".join("?" for _ in chunk)
                    conn.execute(
                        f"DELETE FROM embeddings "
                        f"WHERE model = ? AND fingerprint IN ({marks})",
                        (model, *chunk),
                    )

            self._run(maintain_op)  # best-effort; hits are already in hand
        return found

    def put_many(
        self,
        model: str,
        vectors: dict[str, Sequence[float]],
        *,
        now: int | None = None,
    ) -> None:
        """Store vectors, then evict least-recently-used rows past the cap."""
        storable = {
            fp: vec for fp, vec in vectors.items() if 0 < len(vec) <= MAX_VECTOR_DIM
        }
        if not storable:
            return
        stamp = int(time.time()) if now is None else now

        def op(conn: sqlite3.Connection) -> None:
            conn.executemany(
                "INSERT OR REPLACE INTO embeddings "
                "(model, fingerprint, dim, vector, last_used_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    (model, fp, len(vec), _pack(vec), stamp)
                    for fp, vec in storable.items()
                ),
            )
            (count,) = conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()
            excess = count - self._max_entries
            if excess > 0:
                conn.execute(
                    "DELETE FROM embeddings WHERE rowid IN ("
                    "SELECT rowid FROM embeddings "
                    "ORDER BY last_used_at ASC LIMIT ?)",
                    (excess,),
                )

        self._run(op)

    # -------------------------------------------------- internals

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        # Owner-only, matching the 0600 memory files these vectors derive
        # from (embeddings are partially invertible — security review M1).
        # The 0700 dir denies traversal regardless of the -wal/-shm modes.
        self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        created = not self._path.exists()
        conn = sqlite3.connect(self._path, timeout=2.0)
        try:
            if created:
                self._path.chmod(0o600)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(_SCHEMA)
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _run(self, op: Callable[[sqlite3.Connection], _T]) -> _T | None:
        """Run ``op`` against a fresh connection; degrade on any failure.

        Exception order is load-bearing. ``sqlite3.OperationalError``
        (busy timeout, unable to open, disk I/O) is a *subclass* of
        ``DatabaseError`` but is NOT corruption — it must be peeled off
        first, or a 2-second lock contention between the CLI, MCP, and web
        processes would route into the corrupt-file discard below and
        delete the shared database under a live writer. Only a genuine
        corrupt file (e.g. NOTADB) reaches the discard-and-rebuild branch:
        it is a cache, and a cold start beats failing every query until
        someone intervenes. TypeError/ValueError cover garbage vector
        elements — the "never raises" contract holds for direct callers.
        """
        try:
            with self._connect() as conn:
                return op(conn)
        except sqlite3.OperationalError:
            self._log_once()
            return None
        except sqlite3.DatabaseError:
            if not self._rebuilt_once and self._discard_file():
                self._rebuilt_once = True
                try:
                    with self._connect() as conn:
                        return op(conn)
                except (sqlite3.Error, OSError):
                    pass
            self._log_once()
            return None
        except (sqlite3.Error, OSError, TypeError, ValueError):
            self._log_once()
            return None

    def _discard_file(self) -> bool:
        try:
            for suffix in ("", "-wal", "-shm"):
                Path(f"{self._path}{suffix}").unlink(missing_ok=True)
            return True
        except OSError:
            return False

    def _log_once(self) -> None:
        if not self._logged_failure:
            _LOG.warning(
                "embedding cache unavailable at %s; embeddings will be "
                "recomputed each run",
                self._path,
                exc_info=True,
            )
            self._logged_failure = True
