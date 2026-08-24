"""Tests for the stdlib server-rendered web UI (SPEC §7)."""

from __future__ import annotations

import base64
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from click.testing import CliRunner

from engram.cli import cli
from engram.web.markdown import extract_headings, render_markdown
from engram.web.render import esc, layout
from engram.web.server import route, serve


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    proj = tmp_path / "proj"
    runner = CliRunner()
    assert runner.invoke(cli, ["--dir", str(proj), "init"]).exit_code == 0
    assert runner.invoke(
        cli,
        [
            "--dir", str(proj), "memory", "add",
            "--type", "feedback", "--enforcement", "mandatory",
            "--name", "confirm push", "--description", "ask before pushing",
            "--body", "**Why:** safety\n\n**How to apply:** always",
        ],
    ).exit_code == 0
    return proj


# ----------------------------------------------------------------------
# render helpers
# ----------------------------------------------------------------------


def test_esc_blocks_html_injection() -> None:
    assert esc("<script>alert(1)</script>") == "&lt;script&gt;alert(1)&lt;/script&gt;"
    assert "&quot;" in esc('a"b')


def test_layout_marks_active_nav() -> None:
    html = layout("Memory", "<p>x</p>", active="/memory")
    assert '<a href="/memory" class="active">Memory</a>' in html
    assert "engram" in html


# ----------------------------------------------------------------------
# routing
# ----------------------------------------------------------------------


def test_routes_render_200(project: Path) -> None:
    for path in ("/", "/memory", "/workflows", "/kb", "/inbox", "/context", "/health"):
        resp = route(path, {}, project)
        assert resp.status == 200, path
        assert "<html" in resp.body


def test_memory_detail_route(project: Path) -> None:
    resp = route("/memory/local/feedback_confirm_push", {}, project)
    assert resp.status == 200
    assert "confirm push" in resp.body
    assert "safety" in resp.body


def test_unknown_memory_is_404(project: Path) -> None:
    resp = route("/memory/local/ghost", {}, project)
    assert resp.status == 404


def test_unknown_path_is_404(project: Path) -> None:
    assert route("/nope", {}, project).status == 404


def test_dashboard_shows_counts(project: Path) -> None:
    body = route("/", {}, project).body
    assert "Dashboard" in body
    assert "Total assets" in body


def test_context_preview_runs_gate(project: Path) -> None:
    resp = route("/context", {"task": "confirm before pushing", "budget": "4000"}, project)
    assert resp.status == 200
    # The mandatory feedback asset must appear regardless of the query.
    assert "mandatory" in resp.body.lower()


def test_context_budget_is_clamped(project: Path) -> None:
    # Non-numeric budget falls back to default, no crash.
    assert route("/context", {"task": "x", "budget": "abc"}, project).status == 200


def test_memory_detail_escapes_content(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    proj = tmp_path / "proj"
    runner = CliRunner()
    runner.invoke(cli, ["--dir", str(proj), "init"])
    runner.invoke(
        cli,
        [
            "--dir", str(proj), "memory", "add", "--type", "project",
            "--name", "xss test", "--description", "d",
            "--body", "<script>alert('pwn')</script>",
        ],
    )
    body = route("/memory/local/project_xss_test", {}, proj).body
    assert "<script>alert('pwn')</script>" not in body
    assert "&lt;script&gt;" in body


# ----------------------------------------------------------------------
# server security (DESIGN §7.4)
# ----------------------------------------------------------------------


def test_non_loopback_without_auth_refuses(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="non-loopback"):
        serve(tmp_path, host="0.0.0.0", open_browser=False)


def test_non_loopback_with_auth_allowed(tmp_path: Path) -> None:
    # Binding 0.0.0.0 is allowed *with* auth; bind to port 0 then close.
    httpd = serve(tmp_path, host="0.0.0.0", port=0, auth=("u", "p"), open_browser=False)
    httpd.server_close()


def test_http_basic_auth_round_trip(project: Path) -> None:
    httpd = serve(project, port=0, auth=("u", "p"), open_browser=False)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{port}/"
        with pytest.raises(urllib.error.HTTPError) as ei:
            urllib.request.urlopen(url, timeout=5)
        assert ei.value.code == 401

        hdr = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
        resp = urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=5)
        assert resp.status == 200
        assert b"Dashboard" in resp.read()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_post_is_405(project: Path) -> None:
    httpd = serve(project, port=0, open_browser=False)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/", data=b"x", method="POST")
        with pytest.raises(urllib.error.HTTPError) as ei:
            urllib.request.urlopen(req, timeout=5)
        assert ei.value.code == 405
    finally:
        httpd.shutdown()
        httpd.server_close()


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------


def test_cli_web_serve_bad_auth(project: Path) -> None:
    res = CliRunner().invoke(cli, ["--dir", str(project), "web", "serve", "--auth", "noColon"])
    assert res.exit_code != 0
    assert "USER:PASS" in res.output


def test_context_preview_consults_semantic_channel(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    class StubScorer:
        def vector_scores(self, query: str, assets: object) -> dict[str, float]:
            calls.append(query)
            return {}

        def reranker(self) -> None:
            return None

        @property
        def config(self) -> object:
            from engram.relevance.semantic.config import SemanticConfig

            return SemanticConfig()

    monkeypatch.setattr("engram.web.pages._semantic_degraded", False)
    monkeypatch.setattr(
        "engram.relevance.semantic.scoring.get_process_scorer",
        lambda: StubScorer(),
    )
    resp = route("/context", {"task": "confirm before pushing", "budget": "4000"}, project)
    assert resp.status == 200
    assert calls == ["confirm before pushing"]


def test_context_preview_consults_reranker(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stage 5.5 wiring: the preview passes the scorer's reranker to the gate,
    so the cross-encoder sees the BM25-recalled bodies."""
    runner = CliRunner()
    for name, body in (
        ("deploy runbook", "How we deploy services safely."),
        ("deploy checklist", "Steps to deploy the web app."),
    ):
        assert (
            runner.invoke(
                cli,
                [
                    "--dir", str(project), "memory", "add",
                    "--type", "project", "--name", name,
                    "--description", name, "--body", body,
                ],
            ).exit_code
            == 0
        )

    rerank_calls: list[tuple[str, list[str]]] = []

    class StubScorer:
        def vector_scores(self, query: str, assets: object) -> dict[str, float]:
            return {}

        def reranker(self) -> object:
            class _Recorder:
                def rerank(self, query: str, docs: list[str]) -> list[float]:
                    rerank_calls.append((query, list(docs)))
                    return [0.0] * len(docs)

            return _Recorder()

        @property
        def config(self) -> object:
            from engram.relevance.semantic.config import SemanticConfig

            return SemanticConfig()

    monkeypatch.setattr("engram.web.pages._semantic_degraded", False)
    monkeypatch.setattr(
        "engram.relevance.semantic.scoring.get_process_scorer",
        lambda: StubScorer(),
    )
    resp = route("/context", {"task": "deploy", "budget": "4000"}, project)
    assert resp.status == 200
    assert len(rerank_calls) == 1
    assert rerank_calls[0][0] == "deploy"
    assert len(rerank_calls[0][1]) == 2  # both recalled bodies reached the model


def test_context_preview_survives_semantic_failure_and_degrades_once(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts: list[int] = []

    def boom() -> object:
        attempts.append(1)
        raise ImportError("local semantic backend needs fastembed")

    monkeypatch.setattr("engram.web.pages._semantic_degraded", False)
    monkeypatch.setattr(
        "engram.relevance.semantic.scoring.get_process_scorer", boom
    )
    # The read-only preview degrades to BM25 — never a 500.
    first = route("/context", {"task": "confirm before pushing", "budget": "4000"}, project)
    assert first.status == 200
    # After the first failure the preview stops consulting the semantic
    # channel entirely (no per-request retry, no log flood).
    second = route("/context", {"task": "confirm before pushing", "budget": "4000"}, project)
    assert second.status == 200
    assert attempts == [1]


# ----------------------------------------------------------------------
# CSP nonce — the inline <style> must survive the policy
# ----------------------------------------------------------------------


def test_style_nonce_matches_csp_header(project: Path) -> None:
    """The nonce on the style block and the one in the policy must be the same
    string, or the browser drops every rule and the page renders unstyled."""
    resp = route("/", {}, project)
    style = re.search(r'<style nonce="([A-Za-z0-9_-]+)">', resp.body)
    policy = re.search(r"style-src 'nonce-([A-Za-z0-9_-]+)'", resp.csp)
    assert style is not None, "style block carries no nonce"
    assert policy is not None, "CSP names no style nonce"
    assert style.group(1) == policy.group(1)


def test_style_nonce_is_per_response(project: Path) -> None:
    a = re.search(r'<style nonce="([A-Za-z0-9_-]+)">', route("/", {}, project).body)
    b = re.search(r'<style nonce="([A-Za-z0-9_-]+)">', route("/kb", {}, project).body)
    assert a and b and a.group(1) != b.group(1)


def test_csp_does_not_allow_unsafe_inline(project: Path) -> None:
    """A nonce is the point — falling back to 'unsafe-inline' would admit any
    injected style, which is what the nonce exists to prevent."""
    assert "unsafe-inline" not in route("/", {}, project).csp


def test_layout_rejects_malformed_nonce() -> None:
    with pytest.raises(ValueError):
        layout("t", "<p>x</p>", style_nonce='" onload="alert(1)')


# ----------------------------------------------------------------------
# KB article detail
# ----------------------------------------------------------------------


def _make_kb(project: Path, topic: str = "demo") -> Path:
    art = project / ".memory" / "kb" / topic
    art.mkdir(parents=True)
    (art / "README.md").write_text(
        "---\nname: Demo Article\ndescription: a demo\ntype: kb\nscope: project\n"
        "chapters:\n  - 01-intro.md\nlifecycle_state: draft\n---\n\n## Abstract\n\nHello.\n",
        encoding="utf-8",
    )
    (art / "01-intro.md").write_text(
        "---\ntitle: Intro\n---\n\n# Intro\n\nBody text.\n\n"
        "| a | b |\n|---|---|\n| 1 | 2 |\n\n```c\nint x = 1;\n```\n",
        encoding="utf-8",
    )
    return art


def test_kb_detail_renders_chapters(project: Path) -> None:
    _make_kb(project)
    resp = route("/kb/demo", {}, project)
    assert resp.status == 200
    assert "Demo Article" in resp.body
    assert "<table>" in resp.body and "<pre><code" in resp.body
    assert 'class="kb-toc"' in resp.body


def test_kb_list_links_to_detail(project: Path) -> None:
    _make_kb(project)
    assert 'href="/kb/demo"' in route("/kb", {}, project).body


def test_kb_detail_unknown_topic_is_404(project: Path) -> None:
    assert route("/kb/nope", {}, project).status == 404


@pytest.mark.parametrize("topic", ["../etc", "a/b", ".hidden", ""])
def test_kb_detail_rejects_path_traversal(project: Path, topic: str) -> None:
    """`topic` comes straight off the URL; it must never escape the kb root."""
    assert route(f"/kb/{topic}", {}, project).status == 404


def test_kb_detail_escapes_chapter_content(project: Path) -> None:
    art = _make_kb(project)
    (art / "01-intro.md").write_text("# T\n\n<script>alert(1)</script>\n", encoding="utf-8")
    body = route("/kb/demo", {}, project).body
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;" in body


def test_kb_detail_skips_chapter_outside_article_dir(project: Path) -> None:
    """A `chapters:` entry is author-controlled and must not reach outside."""
    art = _make_kb(project)
    (art / "README.md").write_text(
        "---\nname: Demo\ndescription: d\ntype: kb\nscope: project\n"
        "chapters:\n  - ../../../etc/passwd\nlifecycle_state: draft\n---\n",
        encoding="utf-8",
    )
    resp = route("/kb/demo", {}, project)
    assert resp.status == 200
    assert "root:" not in resp.body


# ----------------------------------------------------------------------
# Markdown renderer
# ----------------------------------------------------------------------


def test_markdown_blocks() -> None:
    html = render_markdown(
        "# H1\n\npara\n\n- one\n- two\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n"
        "```py\nx=1\n```\n\n> quote\n\n---\n"
    )
    for frag in ("<h1", "<p>para</p>", "<ul>", "<table>", "<pre><code", "<blockquote>", "<hr>"):
        assert frag in html, frag


def test_markdown_inline() -> None:
    html = render_markdown("**b** and `c` and [x](/y) and *i*")
    assert "<strong>b</strong>" in html
    assert "<code>c</code>" in html
    assert '<a href="/y">x</a>' in html
    assert "<em>i</em>" in html


def test_markdown_escapes_html() -> None:
    assert "<script>" not in render_markdown("<script>alert(1)</script>")


def test_markdown_rejects_javascript_href() -> None:
    """A link target is author text; only same-document and http(s) targets render
    as links, everything else degrades to its label."""
    html = render_markdown("[click](javascript:alert(1))")
    assert "href=\"javascript" not in html
    assert "click" in html


def test_markdown_code_span_is_not_reparsed() -> None:
    html = render_markdown("`**not bold**`")
    assert "<strong>" not in html


def test_markdown_unterminated_fence_does_not_hang() -> None:
    assert "<pre><code" in render_markdown("```\nunclosed\n")


def test_extract_headings_skips_fenced_code() -> None:
    heads = extract_headings("# real\n\n```\n# not a heading\n```\n")
    assert [t for _lv, t, _a in heads] == ["real"]


def test_heading_anchors_are_unique() -> None:
    anchors = [a for _lv, _t, a in extract_headings("## dup\n\n## dup\n")]
    assert len(set(anchors)) == 2
