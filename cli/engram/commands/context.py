"""``engram context pack`` — Relevance-Gate-driven context assembly (T-56).

Builds a token-budgeted context pack for a given task description by
driving the Relevance Gate over the project's memory assets. Output
goes to stdout in one of three formats:

- ``prompt`` (default) — a compact system-prompt ready to pipe into an
  LLM. Mandatory assets first, ranked tail follows.
- ``json`` — structured for programmatic consumption (MCP server /
  SDKs); carries ``included`` / ``excluded`` / ``mandatory`` with
  scores.
- ``markdown`` — human-readable preview; what ``engram review --simulate``
  would show if we had a simulate flag.

This is the user-facing demo of the Relevance Gate. Without it, the
Gate is library-only; with it, a user can ``engram context pack ... |
ollama run ...`` on day one.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import click

from engram.commands.memory import graph_db_path
from engram.config_types import GlobalConfig
from engram.core.frontmatter import FrontmatterError, parse_file
from engram.core.graph_db import open_graph_db
from engram.core.paths import memory_dir
from engram.relevance.gate import (
    Asset,
    RelevanceRequest,
    RelevanceResult,
    run_relevance_gate,
)
from engram.relevance.semantic.base import Reranker
from engram.relevance.semantic.config import SemanticConfig

__all__ = ["context_cmd"]


_DEFAULT_BUDGET = 4000
_VALID_FORMATS = ("prompt", "json", "markdown")


def _load_assets(project_root: Path) -> list[Asset]:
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


def _semantic_signals(
    task: str, assets: Sequence[Asset]
) -> tuple[Mapping[str, float], Reranker | None, SemanticConfig]:
    """Stage-3 + Stage-5.5 semantic signals: ``(vector_scores, reranker, config)``.

    The config rides along so the gate knobs ([relevance.semantic] rrf_k /
    rrf weights / rerank_top_k) reach RelevanceRequest from one source.
    The CLI is one-shot, so a fresh scorer per invocation IS build-once;
    long-running callers (MCP / web) hold the process scorer instead.
    ``backend = none`` (the default) returns ``({}, None, config)`` without
    touching any ML dependency.
    """
    # Local import — the default BM25 path must not pay semantic imports.
    from engram.relevance.semantic.scoring import SemanticScorer, load_semantic_config

    scorer = SemanticScorer(load_semantic_config())
    return (
        scorer.vector_scores(task, assets),
        scorer.reranker(),
        scorer.config,
    )


def _render_prompt(result: RelevanceResult, task: str) -> str:
    lines: list[str] = [
        "# Context pack",
        "",
        f"Task: {task}",
        "",
    ]
    if result.sessions:
        lines.append("## Recent session continuation (Stage 0)")
        lines.append("")
        for s in result.sessions:
            lines.append(f"### {s.session_id}  (task_hash={s.task_hash})")
            lines.append("")
            lines.append(s.body.strip())
            lines.append("")
    if result.mandatory:
        lines.append("## Mandatory rules")
        lines.append("")
        for a in result.mandatory:
            lines.append(f"### {a.id}")
            lines.append("")
            lines.append(a.body.strip())
            lines.append("")
    if result.included:
        lines.append("## Ranked memories")
        lines.append("")
        for c in result.included:
            lines.append(f"### {c.asset.id}  (score={c.final_score:.2f})")
            lines.append("")
            lines.append(c.asset.body.strip())
            lines.append("")
    if not result.sessions and not result.mandatory and not result.included:
        lines.append("_(no memories matched the query within the budget)_")
    return "\n".join(lines).rstrip() + "\n"


def _render_markdown(result: RelevanceResult, task: str, budget: int) -> str:
    lines: list[str] = [
        f"# `engram context pack` preview — task: {task!r}",
        "",
        f"- budget: {budget} tokens",
        f"- used: {result.total_tokens} tokens",
        f"- mandatory: {len(result.mandatory)}",
        f"- ranked included: {len(result.included)}",
        f"- excluded due to budget: {len(result.excluded_due_to_budget)}",
        "",
        "## Mandatory (Stage 1 bypass)",
        "",
    ]
    if result.mandatory:
        for a in result.mandatory:
            lines.append(f"- `{a.id}` · scope={a.scope} · enforcement=mandatory")
    else:
        lines.append("_(none)_")
    lines.extend(["", "## Ranked included", ""])
    if result.included:
        for c in result.included:
            lines.append(
                f"- `{c.asset.id}` · score={c.final_score:.3f} "
                f"(bm25={c.bm25:.2f} · scope x{c.scope_weight} · "
                f"enf x{c.enforcement_weight}) · ~{c.tokens_est} tokens"
            )
    else:
        lines.append("_(none)_")
    if result.excluded_due_to_budget:
        lines.extend(["", "## Excluded — budget tail", ""])
        for c in result.excluded_due_to_budget:
            lines.append(
                f"- `{c.asset.id}` · score={c.final_score:.3f} · "
                f"~{c.tokens_est} tokens"
            )
    return "\n".join(lines).rstrip() + "\n"


def _render_json(result: RelevanceResult, task: str, budget: int) -> str:
    payload: dict[str, Any] = {
        "task": task,
        "budget": budget,
        "total_tokens": result.total_tokens,
        "sessions_tokens": result.sessions_tokens,
        "sessions": [
            {
                "session_id": s.session_id,
                "task_hash": s.task_hash,
                "size_bytes": s.size_bytes,
                "ended_at": s.ended_at.isoformat() if s.ended_at else None,
            }
            for s in result.sessions
        ],
        "mandatory": [
            {"id": a.id, "scope": a.scope, "enforcement": a.enforcement}
            for a in result.mandatory
        ],
        "included": [
            {
                "id": c.asset.id,
                "score": round(c.final_score, 4),
                "bm25": round(c.bm25, 4),
                "scope": c.asset.scope,
                "enforcement": c.asset.enforcement,
                "tokens_est": c.tokens_est,
            }
            for c in result.included
        ],
        "excluded_due_to_budget": [
            {"id": c.asset.id, "tokens_est": c.tokens_est}
            for c in result.excluded_due_to_budget
        ],
    }
    return json.dumps(payload)


@click.group("context")
def context_cmd() -> None:
    """Assemble and preview context packs (DESIGN §5.1, §6.3)."""


@context_cmd.command("pack")
@click.option(
    "--task",
    required=True,
    metavar="TEXT",
    help="Task description — used as the Relevance Gate query.",
)
@click.option(
    "--budget",
    default=_DEFAULT_BUDGET,
    show_default=True,
    type=int,
    help="Token budget for the pack (DESIGN §5.1 Stage 6).",
)
@click.option(
    "--format",
    "output_format",
    type=click.Choice(_VALID_FORMATS),
    default="prompt",
    show_default=True,
    help="Output format: prompt (default), json, markdown.",
)
@click.option(
    "--task-hash",
    "task_hash",
    metavar="HASH",
    default=None,
    help=(
        "Stage 0 (T-206) task hash. Same-hash Session assets are injected "
        "before mandatory bypass, capped by budget_fraction. Defaults to "
        "T-173 git-derived hash; pass empty string to disable Stage 0."
    ),
)
@click.option(
    "--no-continuation",
    is_flag=True,
    default=False,
    help="Disable Stage 0 session continuation injection for this call.",
)
@click.pass_obj
def pack_cmd(
    cfg: GlobalConfig,
    task: str,
    budget: int,
    output_format: str,
    task_hash: str | None,
    no_continuation: bool,
) -> None:
    """Run the Relevance Gate against ``task`` and emit the pack to stdout."""
    root = cfg.resolve_project_root()
    assets = _load_assets(root)

    # Stage 0 (T-206): task_hash + Session loader.
    sessions: tuple[Any, ...] = ()
    effective_task_hash: str | None = None
    if not no_continuation:
        if task_hash is None:
            from engram.usage.task_hash import derive_task_hash

            effective_task_hash = derive_task_hash(cwd=root, explicit=None)
        elif task_hash == "":
            effective_task_hash = None
        else:
            effective_task_hash = task_hash

        if effective_task_hash:
            from engram.observer.loader import load_session_continuations

            sessions = tuple(load_session_continuations(project_root=root))

    # Stage 3 vector channel + Stage 5.5 reranker. A misconfigured backend
    # (missing engram[ml] extra, bad config value) is the user's to fix —
    # surface it as a clean CLI error instead of silently running lexical-only.
    try:
        vector_scores, reranker, sem_cfg = _semantic_signals(task, assets)
    except (ImportError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    req = RelevanceRequest(
        query=task,
        assets=tuple(assets),
        budget_tokens=budget,
        now=date.today(),
        task_hash=effective_task_hash,
        sessions=sessions,
        vector_scores=vector_scores,
        rrf_k=sem_cfg.rrf_k,
        rrf_weight_bm25=sem_cfg.rrf_weight_bm25,
        rrf_weight_vector=sem_cfg.rrf_weight_vector,
        reranker=reranker,
        rerank_top_k=sem_cfg.rerank_top_k,
    )
    result = run_relevance_gate(req)

    # Emit one usage event per loaded asset before rendering. Failures here
    # MUST NOT break the user's pack — usage bus is observability, not a
    # blocking dependency. Event types/kinds per SPEC-AMEND v0.2.1 (T-172).
    _emit_loaded_events(result, task, root)

    # Global --format overrides the per-command --format when user asked
    # for global JSON (stay consistent with other subcommands).
    if cfg.output_format == "json":
        output_format = "json"

    if output_format == "json":
        click.echo(_render_json(result, task, budget))
    elif output_format == "markdown":
        click.echo(_render_markdown(result, task, budget))
    else:  # prompt
        click.echo(_render_prompt(result, task))


def _emit_loaded_events(result: RelevanceResult, task: str, root: Path) -> None:
    """Append one ``loaded_only`` usage event per included asset.

    ``co_assets`` lists every other asset loaded for the same task so
    downstream confidence derivation can attribute LLM-self-report
    successes proportionally (preventing 1-of-N inflation).
    """
    # Local import — keep cold start cheap and avoid pulling usage bus
    # into modules that do not need it.
    from engram.usage import (
        ActorType,
        EventType,
        EvidenceKind,
        UsageEvent,
        append_usage_event,
        derive_task_hash,
    )

    included_ids = [c.asset.id for c in result.included]
    if not included_ids:
        return

    from contextlib import suppress

    task_hash = derive_task_hash(cwd=root, explicit=None)
    for asset_id in included_ids:
        co = tuple(other for other in included_ids if other != asset_id)
        # Observability never breaks the user's pack output.
        with suppress(Exception):
            append_usage_event(
                UsageEvent(
                    asset_uri=asset_id,
                    task_hash=task_hash,
                    event_type=EventType.LOADED,
                    actor_type=ActorType.LLM,
                    evidence_kind=EvidenceKind.LOADED_ONLY,
                    co_assets=co,
                )
            )
