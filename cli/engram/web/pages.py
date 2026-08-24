"""Server-rendered page bodies for the web UI (read-only P0).

Every page is a pure ``render_*(root, ...) -> str`` returning a body
HTML fragment that the server wraps with :func:`engram.web.render.layout`.
All dynamic content is escaped via :func:`esc`; ids that index into the
store are resolved through graph.db / typed parsers (never by joining raw
request input into a filesystem path).
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from urllib.parse import quote
from typing import Any

from engram.web.render import card, esc, table

_LOG = logging.getLogger("engram.web")


@contextmanager
def _ro_conn(db: Path) -> Iterator[sqlite3.Connection]:
    """Open graph.db strictly read-only.

    The web server promises to never mutate the store, but the shared
    ``open_graph_db`` helper is read-write (it mkdirs, sets WAL, and runs
    migrations on open). A GET request must not migrate or create
    anything, so the UI opens the DB in SQLite ``mode=ro`` instead.
    """
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()

__all__ = [
    "render_context",
    "render_dashboard",
    "render_health",
    "render_inbox",
    "render_kb",
    "render_memory_detail",
    "render_memory_list",
    "render_workflows",
]


# ----------------------------------------------------------------------
# Dashboard
# ----------------------------------------------------------------------


def render_dashboard(root: Path) -> str:
    from engram.commands.review import run_review
    from engram.commands.status import run_status

    status = run_status(root)
    if not status.initialized:
        return (
            "<h1>Dashboard</h1>"
            '<p class="sub">No engram store here. Run <code>engram init</code>.</p>'
        )
    review = run_review(root)

    cards = [
        card("Total assets", status.total_assets),
        card("Store version", status.store_version or "—"),
        card("Validation errors", review.by_severity.get("error", 0)),
        card("Validation warnings", review.by_severity.get("warning", 0)),
    ]
    cards += [card(f"{k} memories", v) for k, v in sorted(status.by_subtype.items())]
    cards.append(card("Workflows", _count_dir(root, "workflows")))
    cards.append(card("KB articles", _count_dir(root, "kb")))

    by_life = table(
        ["Lifecycle", "Count"],
        [[esc(k), esc(v)] for k, v in sorted(status.by_lifecycle.items())],
        empty="(no assets yet)",
    )
    return (
        "<h1>Dashboard</h1>"
        f'<p class="sub">{esc(root)}</p>'
        f'<div class="cards">{"".join(cards)}</div>'
        "<h2 style='margin-top:28px'>By lifecycle</h2>"
        f"{by_life}"
    )


def _count_dir(root: Path, kind: str) -> int:
    d = root / ".memory" / kind
    if not d.is_dir():
        return 0
    doc = {"workflows": "workflow.md", "kb": "README.md"}.get(kind, "")
    return sum(
        1
        for c in d.iterdir()
        if c.is_dir() and not c.is_symlink() and (not doc or (c / doc).is_file())
    )


# ----------------------------------------------------------------------
# Memory
# ----------------------------------------------------------------------


def _memory_rows(root: Path) -> list[dict[str, Any]]:
    from engram.commands.memory import graph_db_path

    db = graph_db_path(root)
    if not db.exists():
        return []
    with _ro_conn(db) as conn:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT id, subtype, scope, lifecycle_state, enforcement, path "
                "FROM assets WHERE kind='memory' ORDER BY id"
            ).fetchall()
        ]


def render_memory_list(root: Path) -> str:
    rows = _memory_rows(root)
    body = table(
        ["ID", "Type", "Scope", "Enforcement", "Lifecycle"],
        [
            [
                f'<a href="/memory/{esc(r["id"])}">{esc(r["id"])}</a>',
                esc(r["subtype"]),
                esc(r["scope"]),
                _enf_pill(r["enforcement"]),
                esc(r["lifecycle_state"]),
            ]
            for r in rows
        ],
        empty="(no memories — add one with `engram memory add`)",
    )
    return f"<h1>Memory</h1><p class='sub'>{len(rows)} asset(s)</p>{body}"


def _enf_pill(enforcement: str) -> str:
    cls = "mandatory" if enforcement == "mandatory" else ""
    return f'<span class="pill {cls}">{esc(enforcement)}</span>'


def render_memory_detail(root: Path, asset_id: str) -> str | None:
    """Render one memory. Returns None (-> 404) if the id is unknown.

    Security: the id is matched against graph.db; the file path read is
    the stored ``path`` column, never a path built from request input.
    """
    from engram.core.frontmatter import FrontmatterError, parse_file
    from engram.core.paths import memory_dir

    row = next((r for r in _memory_rows(root) if r["id"] == asset_id), None)
    if row is None:
        return None
    path = memory_dir(root) / row["path"]
    try:
        fm, body = parse_file(path)
    except (FrontmatterError, OSError):
        return None
    meta = table(
        ["Field", "Value"],
        [
            [esc("name"), esc(fm.name)],
            [esc("type"), esc(fm.type.value)],
            [esc("scope"), esc(fm.scope.value)],
            [esc("enforcement"), _enf_pill(fm.enforcement.value)],
            [esc("description"), esc(fm.description)],
            [esc("tags"), esc(", ".join(fm.tags) or "—")],
        ],
    )
    return (
        f"<h1>{esc(fm.name)}</h1><p class='sub'>{esc(asset_id)}</p>"
        f"{meta}<h2>Body</h2><pre>{esc(body)}</pre>"
    )


# ----------------------------------------------------------------------
# Workflows
# ----------------------------------------------------------------------


def render_workflows(root: Path) -> str:
    from engram.workflow import parse_workflow_file, workflows_root
    from engram.workflow.format import WorkflowFormatError
    from engram.workflow.rev import current_revision

    wr = workflows_root(root)
    rows: list[list[str]] = []
    if wr.is_dir():
        for child in sorted(wr.iterdir()):
            doc = child / "workflow.md"
            if not doc.is_file() or child.is_symlink():
                continue
            try:
                fm, _ = parse_workflow_file(doc)
            except WorkflowFormatError:
                continue
            rows.append(
                [
                    esc(child.name),
                    f'<span class="pill">{esc(fm.lifecycle_state)}</span>',
                    esc(fm.spine_lang),
                    esc(current_revision(child) or "—"),
                    esc(fm.description),
                ]
            )
    body = table(
        ["Name", "Lifecycle", "Spine", "Rev", "Description"],
        rows,
        empty="(no workflows — create one with `engram workflow add`)",
    )
    return f"<h1>Workflows</h1><p class='sub'>{len(rows)} workflow(s)</p>{body}"


# ----------------------------------------------------------------------
# Knowledge Base
# ----------------------------------------------------------------------


def render_kb(root: Path) -> str:
    from engram.kb import check_staleness, kb_root, parse_readme
    from engram.kb.format import KbFormatError

    kr = kb_root(root)
    rows: list[list[str]] = []
    if kr.is_dir():
        for child in sorted(kr.iterdir()):
            readme = child / "README.md"
            if not readme.is_file() or child.is_symlink():
                continue
            try:
                fm, _ = parse_readme(readme)
            except KbFormatError:
                continue
            stale = (
                check_staleness(child).is_stale
                if (child / "_compile_state.toml").is_file()
                else None
            )
            stale_pill = (
                '<span class="pill warn">stale</span>'
                if stale
                else ('<span class="pill ok">fresh</span>' if stale is False else "—")
            )
            rows.append(
                [
                    f'<a href="/kb/{quote(child.name)}">{esc(child.name)}</a>',
                    f'<span class="pill">{esc(fm.lifecycle_state)}</span>',
                    esc(len(fm.chapters)),
                    stale_pill,
                    esc(fm.name),
                ]
            )
    body = table(
        ["Topic", "Lifecycle", "Chapters", "Digest", "Title"],
        rows,
        empty="(no KB articles — create one with `engram kb new-article`)",
    )
    return f"<h1>Knowledge Base</h1><p class='sub'>{len(rows)} article(s)</p>{body}"


def render_kb_detail(root: Path, topic: str) -> str | None:
    """One KB article: chapter body, table of contents, and metadata.

    Returns ``None`` when the topic does not resolve to a readable article so
    the caller can answer 404 — an unreadable article and a missing one are the
    same thing to a reader, and distinguishing them would leak directory shape.
    """
    from engram.kb import check_staleness, kb_root, parse_readme
    from engram.kb.format import KbFormatError

    from engram.web.markdown import extract_headings, render_markdown, strip_frontmatter

    if not _safe_topic(topic):
        return None
    art = kb_root(root) / topic
    readme = art / "README.md"
    if art.is_symlink() or not readme.is_file():
        return None
    try:
        fm, readme_body = parse_readme(readme)
    except KbFormatError:
        return None

    chapters: list[tuple[str, str, str]] = []  # (file, title, html)
    toc: list[str] = []
    words = 0
    for name in fm.chapters:
        # `chapters:` is author-controlled; keep it inside the article dir.
        if "/" in name or "\\" in name or name.startswith("."):
            continue
        f = art / name
        if not f.is_file():
            toc.append(f'<li class="miss">{esc(name)} — missing</li>')
            continue
        raw = f.read_text(encoding="utf-8", errors="replace")
        meta, body = strip_frontmatter(raw)
        words += len(body.split())
        title = meta.get("title") or name
        anchor_id = f"ch-{len(chapters)}"
        chapters.append((name, title, render_markdown(body)))
        subs = "".join(
            f'<li class="lvl{lv}"><a href="#{esc(a)}">{esc(t)}</a></li>'
            for lv, t, a in extract_headings(body)
            # h1 duplicates the chapter title rendered just above it
            if 2 <= lv <= 3
        )
        toc.append(
            f'<li><a href="#{anchor_id}"><b>{esc(title)}</b></a>'
            f'<ul class="sub">{subs}</ul></li>'
        )

    stale = check_staleness(art).is_stale if (art / "_compile_state.toml").is_file() else None
    if stale is True:
        badge = '<span class="pill warn">digest stale</span>'
    elif stale is False:
        badge = '<span class="pill ok">digest fresh</span>'
    else:
        badge = '<span class="pill">not compiled</span>'

    meta_rows = [
        ("Lifecycle", esc(fm.lifecycle_state)),
        ("Scope", esc(getattr(fm, "scope", "") or "—")),
        ("Author", esc(getattr(fm, "primary_author", "") or "—")),
        ("Chapters", str(len(fm.chapters))),
        ("Words", f"{words:,}"),
    ]
    meta_html = "".join(
        f'<div class="kv"><span class="k">{k}</span><span class="v">{v}</span></div>'
        for k, v in meta_rows
    )

    bodies = "".join(
        f'<section class="chapter" id="ch-{n}">'
        f'<h2 class="chapter-title">{esc(title)}</h2>{html}</section>'
        for n, (_f, title, html) in enumerate(chapters)
    )
    abstract = render_markdown(readme_body) if readme_body.strip() else ""

    return (
        f'<p class="crumb"><a href="/kb">Knowledge Base</a> › {esc(topic)}</p>'
        f"<h1>{esc(fm.name)}</h1>"
        f'<p class="sub">{esc(fm.description)}</p>'
        f'<p class="sub">{badge} · {len(chapters)} chapter(s) · {words:,} words</p>'
        f'<div class="kb-grid">'
        f'<nav class="kb-toc"><div class="toc-head">Contents</div><ul>{"".join(toc)}</ul></nav>'
        f'<article class="kb-body">{abstract}{bodies}</article>'
        f'<aside class="kb-meta"><div class="toc-head">Metadata</div>{meta_html}</aside>'
        f"</div>"
    )


def _safe_topic(topic: str) -> bool:
    """Reject anything that is not a plain directory name."""
    return bool(topic) and "/" not in topic and "\\" not in topic and not topic.startswith(".")


# ----------------------------------------------------------------------
# Inbox
# ----------------------------------------------------------------------


def render_inbox(root: Path) -> str:
    from engram.inbox import list_messages, resolve_repo_id

    repo = resolve_repo_id(root)
    sections = []
    for status in ("pending", "acknowledged", "resolved", "rejected"):
        msgs = list_messages(recipient_id=repo, status=status)
        rows = [
            [
                esc(m.get("from", "?")),
                esc(m.get("intent", "?")),
                _sev_pill(m.get("severity", "info")),
                esc(m.get("message_id", "")),
                esc(m.get("created", "")),
            ]
            for m in msgs
        ]
        sections.append(
            f"<h2>{esc(status)} ({len(rows)})</h2>"
            + table(["From", "Intent", "Severity", "Message ID", "Created"], rows, empty="(none)")
        )
    return f"<h1>Inbox</h1><p class='sub'>recipient: {esc(repo)}</p>{''.join(sections)}"


def _sev_pill(sev: str) -> str:
    cls = {"critical": "error", "warning": "warn"}.get(sev, "")
    return f'<span class="pill {cls}">{esc(sev)}</span>'


# ----------------------------------------------------------------------
# Context Preview — the critical debug page (DESIGN §7.1)
# ----------------------------------------------------------------------


def render_context(root: Path, *, task: str = "", budget: int = 4000) -> str:
    form = (
        '<form class="ctx" method="get" action="/context">'
        f'<textarea name="task" rows="2" placeholder="Describe a task…">{esc(task)}</textarea>'
        f'<input type="number" name="budget" value="{esc(budget)}" min="500" max="32000">'
        "<button type=\"submit\">Run</button></form>"
    )
    if not task.strip():
        return (
            "<h1>Context Preview</h1>"
            "<p class='sub'>Simulate exactly what the LLM would see for a task, "
            "before any LLM is invoked.</p>" + form
        )

    result = _run_gate(root, task, budget)
    mand_rows = [[esc(a_id), esc(scope), '<span class="pill mandatory">mandatory</span>']
                 for a_id, scope in result["mandatory"]]
    inc_rows = [
        [esc(c["id"]), esc(c["scope"]), esc(round(c["score"], 3)), esc(c["tokens"]), "included"]
        for c in result["included"]
    ]
    exc_rows = [
        [esc(c["id"]), esc(c["scope"]), esc(round(c["score"], 3)), esc(c["tokens"]), "over budget"]
        for c in result["excluded"]
    ]
    mand = table(["ID", "Scope", ""], mand_rows, empty="(no mandatory assets)")
    boundary = [["<span class='bound'>— budget boundary —</span>", "", "", "", ""]]
    ranked_rows = [*inc_rows, *boundary, *exc_rows] if exc_rows else inc_rows
    ranked = table(
        ["ID", "Scope", "Score", "Tokens", "Status"],
        ranked_rows,
        empty="(no ranked matches)",
    )
    return (
        "<h1>Context Preview</h1>"
        f'<p class="sub">{result["total_tokens"]} / {budget} tokens used</p>'
        f"{form}<h2>Mandatory (always included)</h2>{mand}"
        f"<h2>Ranked</h2>{ranked}"
    )


# One-shot degradation for the read-only preview: the only exceptions that
# escape the scorer are permanent-until-restart problems (missing engram[ml]
# extra, invalid config), so after the first failure the preview stops
# consulting the semantic channel — no per-request retry, no log flood.
_semantic_degraded = False


def _preview_semantic(
    task: str, assets: list[Any]
) -> tuple[dict[str, float], Any, Any]:
    """Stage-3 + Stage-5.5 signals ``(vector_scores, reranker, config)`` for
    the preview; degrades to BM25, never raises. The degraded path returns
    the default config — with no vector scores and no reranker its gate
    knobs are inert."""
    global _semantic_degraded
    from engram.relevance.semantic.config import SemanticConfig

    if _semantic_degraded:
        return ({}, None, SemanticConfig())
    from engram.relevance.semantic import scoring as semantic_scoring

    try:
        scorer = semantic_scoring.get_process_scorer()
        return (
            dict(scorer.vector_scores(task, assets)),
            scorer.reranker(),
            scorer.config,
        )
    except Exception:
        _semantic_degraded = True
        _LOG.warning(
            "semantic backend unavailable; context preview falls back to BM25 "
            "(restart the web server after fixing the config)",
            exc_info=True,
        )
        return ({}, None, SemanticConfig())


def _run_gate(root: Path, task: str, budget: int) -> dict[str, Any]:
    from engram.commands.memory import graph_db_path
    from engram.core.frontmatter import FrontmatterError, parse_file
    from engram.core.paths import memory_dir
    from engram.relevance.gate import Asset, RelevanceRequest, run_relevance_gate

    mem = memory_dir(root)
    assets: list[Asset] = []
    db = graph_db_path(root)
    if db.exists():
        with _ro_conn(db) as conn:
            rows = conn.execute(
                "SELECT id, path FROM assets WHERE kind='memory'"
            ).fetchall()
        for r in rows:
            p = mem / r["path"]
            if not p.exists():
                continue
            try:
                fm, body = parse_file(p)
            except FrontmatterError:
                continue
            assets.append(
                Asset(
                    id=r["id"],
                    scope=fm.scope.value,
                    enforcement=fm.enforcement.value,
                    subscribed_at=fm.subscribed_at.value if fm.subscribed_at else None,
                    body=body,
                    updated=fm.updated or date.today(),
                    size_bytes=p.stat().st_size,
                )
            )
    vector_scores, reranker, sem_cfg = _preview_semantic(task, assets)
    res = run_relevance_gate(
        RelevanceRequest(
            query=task,
            assets=tuple(assets),
            budget_tokens=budget,
            now=date.today(),
            vector_scores=vector_scores,
            rrf_k=sem_cfg.rrf_k,
            rrf_weight_bm25=sem_cfg.rrf_weight_bm25,
            rrf_weight_vector=sem_cfg.rrf_weight_vector,
            reranker=reranker,
            rerank_top_k=sem_cfg.rerank_top_k,
        )
    )
    return {
        "mandatory": [(a.id, a.scope) for a in res.mandatory],
        "included": [
            {
                "id": c.asset.id,
                "scope": c.asset.scope,
                "score": c.final_score,
                "tokens": c.tokens_est,
            }
            for c in res.included
        ],
        "excluded": [
            {
                "id": c.asset.id,
                "scope": c.asset.scope,
                "score": c.final_score,
                "tokens": c.tokens_est,
            }
            for c in res.excluded_due_to_budget
        ],
        "total_tokens": res.total_tokens,
    }


# ----------------------------------------------------------------------
# Health
# ----------------------------------------------------------------------


def render_health(root: Path) -> str:
    from engram.commands.review import run_review

    review = run_review(root)
    rows = [
        [
            _sev_pill_validation(i.severity),
            esc(i.code),
            esc(i.file or "—"),
            esc(i.message),
        ]
        for i in review.issues
    ]
    body = table(["Severity", "Code", "File", "Message"], rows, empty="No validation issues.")
    return (
        "<h1>Health</h1>"
        f'<p class="sub">{review.by_severity.get("error", 0)} error(s), '
        f'{review.by_severity.get("warning", 0)} warning(s)</p>{body}'
    )


def _sev_pill_validation(sev: object) -> str:
    s = getattr(sev, "value", str(sev))
    cls = {"error": "error", "warning": "warn"}.get(s, "")
    return f'<span class="pill {cls}">{esc(s)}</span>'
