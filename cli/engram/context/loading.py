"""Turn a project's memory store into Relevance Gate ``Asset``s, and build
the optional semantic signals that go with them.

Moved verbatim out of ``engram.commands.context`` (T-216) so callers that
are not the CLI — the injection hooks today, MCP and the web preview when
they are reconciled — share one definition instead of each keeping their
own. Behavior is unchanged; the CLI delegates here.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path

from engram.commands.memory import graph_db_path
from engram.core.frontmatter import FrontmatterError, parse_file
from engram.core.graph_db import open_graph_db
from engram.core.paths import memory_dir
from engram.relevance.gate import Asset
from engram.relevance.semantic.base import Reranker
from engram.relevance.semantic.config import SemanticConfig

__all__ = ["lexical_text", "load_assets", "semantic_signals"]


def load_assets(project_root: Path) -> list[Asset]:
    """Every indexed memory asset in the project, as gate ``Asset``s.

    Rows whose file has disappeared or no longer parses are skipped rather
    than raising: a half-stale index must degrade retrieval, never break it.
    """
    mem = memory_dir(project_root)
    with open_graph_db(graph_db_path(project_root)) as conn:
        rows = conn.execute(
            "SELECT id, path FROM assets WHERE kind = 'memory'"
        ).fetchall()

    assets: list[Asset] = []
    for r in rows:
        path = mem / r["path"]
        if not path.exists():
            continue
        try:
            fm, body = parse_file(path)
        except FrontmatterError:
            continue
        size = path.stat().st_size
        assets.append(
            Asset(
                lexical_text=lexical_text(fm, body),
                id=r["id"],
                scope=fm.scope.value,
                enforcement=fm.enforcement.value,
                # Asset.subscribed_at is a str key into SCOPE_WEIGHTS; pass the
                # enum value, not the Scope enum (else pool assets mis-weight).
                subscribed_at=fm.subscribed_at.value if fm.subscribed_at else None,
                body=body,
                updated=fm.updated or date.today(),
                size_bytes=size,
            )
        )
    return assets


def lexical_text(fm: object, body: str) -> str | None:
    """Curated metadata + body — what retrieval matches against (T-218).

    ``name`` and ``description`` are hand-written summaries of the memory,
    which makes them the best lexical-match material in the store. Returns
    ``None`` when an asset has neither, so such assets keep the exact
    pre-T-218 scoring.
    """
    parts = [
        str(getattr(fm, field, "") or "").strip() for field in ("name", "description")
    ]
    header = "\n".join(p for p in parts if p)
    return f"{header}\n\n{body}" if header else None


def semantic_signals(
    task: str, assets: Sequence[Asset]
) -> tuple[Mapping[str, float], Reranker | None, SemanticConfig]:
    """Stage-3 + Stage-5.5 semantic signals: ``(vector_scores, reranker, config)``.

    The config rides along so the gate knobs ([relevance.semantic] rrf_k /
    rrf weights / rerank_top_k) reach RelevanceRequest from one source.
    A one-shot caller gets build-once for free; long-running callers (MCP /
    web) hold the process scorer instead. ``backend = none`` (the default)
    returns ``({}, None, config)`` without touching any ML dependency.
    """
    # Local import — the default BM25 path must not pay semantic imports.
    from engram.relevance.semantic.scoring import SemanticScorer, load_semantic_config

    scorer = SemanticScorer(load_semantic_config())
    return (
        scorer.vector_scores(task, assets),
        scorer.reranker(),
        scorer.config,
    )
