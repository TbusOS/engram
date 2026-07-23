"""T-51/T-52 tests: MCP (Model Context Protocol) server.

The server is stateless, stdio-transport, and exposes engram's read
surface to any MCP-capable client — Claude Desktop, Zed, Cursor, and
VS Code (through ``continue.dev`` / ``cline`` / Copilot extensions that
speak MCP). Tests drive the ``dispatch()`` entry point directly; the
``serve_stdio()`` loop is a thin wrapper that is exercised by an
integration test at the end.
"""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path

import pytest
from click.testing import CliRunner

from engram.cli import cli
from engram.mcp.server import ServerContext, dispatch, serve_stdio


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "proj"
    runner = CliRunner()

    def _invoke(*args: str) -> None:
        result = runner.invoke(cli, list(args))
        assert result.exit_code == 0, result.output

    _invoke("--dir", str(root), "init", "--name", "mcp-test")
    _invoke(
        "--dir",
        str(root),
        "memory",
        "add",
        "--type",
        "user",
        "--name",
        "kernel",
        "--description",
        "reads mm fs",
        "--body",
        "The user reads kernel mm and fs regularly.",
    )
    _invoke(
        "--dir",
        str(root),
        "memory",
        "add",
        "--type",
        "feedback",
        "--enforcement",
        "mandatory",
        "--name",
        "confirm push",
        "--description",
        "confirm before pushing",
        "--body",
        "Ask before pushing.\n\n**Why:** safety.\n\n**How to apply:** always.",
    )
    return root


@pytest.fixture
def ctx(project: Path) -> ServerContext:
    return ServerContext(store_root=project)


def _rpc(method: str, params: dict | None = None, id_: int | str = 1) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": id_,
        "method": method,
        "params": params or {},
    }


# ------------------------------------------------------------------
# Protocol handshake
# ------------------------------------------------------------------


def test_initialize_returns_protocol_and_server_info(ctx: ServerContext) -> None:
    resp = dispatch(_rpc("initialize", {"protocolVersion": "2024-11-05"}), ctx)
    assert resp["jsonrpc"] == "2.0"
    assert resp["id"] == 1
    result = resp["result"]
    assert "protocolVersion" in result
    assert "serverInfo" in result
    assert result["serverInfo"]["name"] == "engram"
    assert "capabilities" in result
    assert result["capabilities"]["tools"] is not None


def test_unknown_method_returns_method_not_found(ctx: ServerContext) -> None:
    resp = dispatch(_rpc("wibble/flarn"), ctx)
    assert "error" in resp
    assert resp["error"]["code"] == -32601


def test_malformed_json_returns_parse_error() -> None:
    from engram.mcp.server import handle_line

    ctx = ServerContext(store_root=Path("/tmp/nonexistent"))
    out = handle_line("{not: valid json", ctx)
    payload = json.loads(out)
    assert payload["error"]["code"] == -32700


def test_missing_jsonrpc_field_is_invalid_request(ctx: ServerContext) -> None:
    resp = dispatch({"id": 1, "method": "initialize"}, ctx)
    assert resp["error"]["code"] == -32600


# ------------------------------------------------------------------
# tools/list
# ------------------------------------------------------------------


def test_tools_list_returns_known_tools(ctx: ServerContext) -> None:
    resp = dispatch(_rpc("tools/list"), ctx)
    tools = resp["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {
        "engram_memory_read",
        "engram_memory_search",
        "engram_context_pack",
        "engram_memory_add",
        "engram_inbox_send",
        "engram_inbox_list",
    }.issubset(names)
    # Every tool has a usable schema.
    for t in tools:
        assert "inputSchema" in t
        assert t["inputSchema"]["type"] == "object"


# ------------------------------------------------------------------
# tools/call — engram_memory_search
# ------------------------------------------------------------------


def test_tools_call_memory_search(ctx: ServerContext) -> None:
    resp = dispatch(
        _rpc(
            "tools/call",
            {"name": "engram_memory_search", "arguments": {"query": "kernel"}},
        ),
        ctx,
    )
    result = resp["result"]
    assert "content" in result
    payload = json.loads(result["content"][0]["text"])
    assert any("kernel" in hit["id"].lower() for hit in payload["hits"])


def test_tools_call_memory_read(ctx: ServerContext) -> None:
    # First find the asset id via search.
    resp = dispatch(
        _rpc(
            "tools/call",
            {"name": "engram_memory_search", "arguments": {"query": "kernel"}},
        ),
        ctx,
    )
    hits = json.loads(resp["result"]["content"][0]["text"])["hits"]
    assert hits
    asset_id = hits[0]["id"]

    resp2 = dispatch(
        _rpc(
            "tools/call",
            {
                "name": "engram_memory_read",
                "arguments": {"asset_id": asset_id},
            },
        ),
        ctx,
    )
    payload = json.loads(resp2["result"]["content"][0]["text"])
    assert payload["asset_id"] == asset_id
    assert "frontmatter" in payload
    assert "body" in payload


def test_tools_call_memory_read_missing_id(ctx: ServerContext) -> None:
    resp = dispatch(
        _rpc(
            "tools/call",
            {
                "name": "engram_memory_read",
                "arguments": {"asset_id": "local/does_not_exist"},
            },
        ),
        ctx,
    )
    # isError surface — MCP tool errors return result with isError=true
    assert resp["result"].get("isError") is True


# ------------------------------------------------------------------
# tools/call — engram_context_pack
# ------------------------------------------------------------------


def test_tools_call_context_pack_returns_mandatory(ctx: ServerContext) -> None:
    resp = dispatch(
        _rpc(
            "tools/call",
            {
                "name": "engram_context_pack",
                "arguments": {"task": "anything", "budget": 4000},
            },
        ),
        ctx,
    )
    payload = json.loads(resp["result"]["content"][0]["text"])
    # Mandatory rule seeded in fixture must appear regardless of query.
    assert len(payload["mandatory"]) >= 1
    assert "total_tokens" in payload


def test_tools_call_unknown_tool(ctx: ServerContext) -> None:
    resp = dispatch(
        _rpc("tools/call", {"name": "not_a_tool", "arguments": {}}),
        ctx,
    )
    assert resp["result"].get("isError") is True


def test_tools_call_missing_arguments(ctx: ServerContext) -> None:
    resp = dispatch(
        _rpc("tools/call", {"name": "engram_memory_search"}),
        ctx,
    )
    # Missing 'arguments' field entirely — expect schema-level error.
    assert resp["result"].get("isError") is True


# ------------------------------------------------------------------
# Stdio integration
# ------------------------------------------------------------------


def test_serve_stdio_round_trip(ctx: ServerContext) -> None:
    """Feed two requests through the stdio loop and parse the responses."""
    in_buf = StringIO()
    in_buf.write(json.dumps(_rpc("initialize")) + "\n")
    in_buf.write(json.dumps(_rpc("tools/list", id_=2)) + "\n")
    in_buf.seek(0)
    out_buf = StringIO()

    serve_stdio(ctx, stdin=in_buf, stdout=out_buf)

    lines = [line for line in out_buf.getvalue().splitlines() if line.strip()]
    assert len(lines) == 2
    r1 = json.loads(lines[0])
    r2 = json.loads(lines[1])
    assert r1["id"] == 1
    assert r2["id"] == 2
    assert "result" in r1
    assert "tools" in r2["result"]


# ------------------------------------------------------------------
# CLI wiring — engram mcp serve
# ------------------------------------------------------------------


def test_engram_mcp_help_lists_serve(project: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(cli, ["--dir", str(project), "mcp", "--help"])
    assert result.exit_code == 0
    assert "serve" in result.output


# ------------------------------------------------------------------
# tools/call — write tools (T-52 write + T-97 inbox)
# ------------------------------------------------------------------


def _call(ctx: ServerContext, name: str, arguments: dict) -> dict:
    return dispatch(_rpc("tools/call", {"name": name, "arguments": arguments}), ctx)


def test_memory_add_creates_and_is_searchable(ctx: ServerContext, project: Path) -> None:
    resp = _call(
        ctx,
        "engram_memory_add",
        {
            "type": "project",
            "name": "redis caching plan",
            "description": "cache hot keys in redis",
            "body": "Use redis for the hot-key cache layer.",
        },
    )
    assert "isError" not in resp["result"], resp["result"]
    added = json.loads(resp["result"]["content"][0]["text"])
    assert added["id"] == "local/project_redis_caching_plan"
    assert (project / ".memory" / "local" / "project_redis_caching_plan.md").is_file()

    # The new asset is immediately discoverable via search.
    search = _call(ctx, "engram_memory_search", {"query": "redis cache"})
    hits = json.loads(search["result"]["content"][0]["text"])["hits"]
    assert any(h["id"] == "local/project_redis_caching_plan" for h in hits)


def test_memory_add_feedback_records_enforcement(ctx: ServerContext) -> None:
    resp = _call(
        ctx,
        "engram_memory_add",
        {
            "type": "feedback",
            "name": "squash merges only",
            "description": "always squash-merge",
            "body": "**Why:** linear history.\n\n**How to apply:** squash on merge.",
            "enforcement": "mandatory",
        },
    )
    assert "isError" not in resp["result"]


def test_memory_add_bad_type_is_iserror(ctx: ServerContext) -> None:
    resp = _call(ctx, "engram_memory_add", {"type": "nonsense", "name": "x", "description": "y"})
    assert resp["result"]["isError"] is True


def test_memory_add_missing_name_is_iserror(ctx: ServerContext) -> None:
    resp = _call(ctx, "engram_memory_add", {"type": "project", "description": "y"})
    assert resp["result"]["isError"] is True


def test_memory_add_duplicate_is_iserror(ctx: ServerContext) -> None:
    args = {"type": "project", "name": "dup topic", "description": "d", "body": "b"}
    assert "isError" not in _call(ctx, "engram_memory_add", args)["result"]
    # Second add of the same name collides (no force on the MCP path).
    assert _call(ctx, "engram_memory_add", args)["result"]["isError"] is True


def test_inbox_send_and_list(ctx: ServerContext, project: Path) -> None:
    (project / ".engram" / "config.toml").write_text(
        '[project]\nrepo_id = "acme/platform"\n', encoding="utf-8"
    )
    send = _call(
        ctx,
        "engram_inbox_send",
        {
            "to": "acme/service-b",
            "intent": "bug-report",
            "summary": "null deref in handler",
            "what": "crash",
            "why": "users hit it",
            "how": "guard the nil case",
        },
    )
    assert "isError" not in send["result"], send["result"]
    assert json.loads(send["result"]["content"][0]["text"])["status"] == "sent"

    listed = _call(ctx, "engram_inbox_list", {"recipient": "acme/service-b"})
    payload = json.loads(listed["result"]["content"][0]["text"])
    assert len(payload["messages"]) == 1
    assert payload["messages"][0]["from"] == "acme/platform"
    assert payload["messages"][0]["intent"] == "bug-report"


def test_inbox_send_bad_intent_is_iserror(ctx: ServerContext) -> None:
    resp = _call(
        ctx,
        "engram_inbox_send",
        {"to": "acme/x", "intent": "telepathy", "summary": "s"},
    )
    assert resp["result"]["isError"] is True


def test_inbox_list_defaults_to_own_repo(ctx: ServerContext, project: Path) -> None:
    (project / ".engram" / "config.toml").write_text(
        '[project]\nrepo_id = "acme/self"\n', encoding="utf-8"
    )
    # No recipient -> lists this repo's own (empty) pending inbox.
    resp = _call(ctx, "engram_inbox_list", {})
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["recipient"] == "acme/self"
    assert payload["messages"] == []


def test_inbox_send_recipient_traversal_is_contained(ctx: ServerContext, project: Path, tmp_path: Path) -> None:
    """A model-supplied recipient '..' must not escape the inbox tree
    (security review): slugify_repo_id collapses traversal tokens."""
    (project / ".engram" / "config.toml").write_text(
        '[project]\nrepo_id = "acme/platform"\n', encoding="utf-8"
    )
    resp = _call(ctx, "engram_inbox_send", {"to": "..", "intent": "question", "summary": "s"})
    assert "isError" not in resp["result"], resp["result"]
    # Nothing was written one level above ~/.engram/inbox/.
    assert not (tmp_path / "home" / ".engram" / "pending").exists()


def test_memory_add_oversized_body_is_iserror(ctx: ServerContext) -> None:
    huge = "x" * (64 * 1024 + 1)
    resp = _call(
        ctx,
        "engram_memory_add",
        {"type": "project", "name": "big", "description": "d", "body": huge},
    )
    assert resp["result"]["isError"] is True


# ------------------------------------------------------------------
# tools/call — engram_context_pack semantic channel
# ------------------------------------------------------------------


def test_tools_call_context_pack_vector_rescues_zero_bm25_doc(
    ctx: ServerContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    class StubScorer:
        def vector_scores(self, query: str, assets: object) -> dict[str, float]:
            return {a.id: (1.0 if "kernel" in a.id else 0.0) for a in assets}  # type: ignore[attr-defined]

        def reranker(self) -> None:
            return None

        @property
        def config(self) -> object:
            from engram.relevance.semantic.config import SemanticConfig

            return SemanticConfig()

    monkeypatch.setattr(
        "engram.relevance.semantic.scoring.get_process_scorer",
        lambda: StubScorer(),
    )
    resp = dispatch(
        _rpc(
            "tools/call",
            {"name": "engram_context_pack", "arguments": {"task": "zzz qqq xxx"}},
        ),
        ctx,
    )
    payload = json.loads(resp["result"]["content"][0]["text"])
    included = [c["id"] for c in payload["included"]]
    assert any("kernel" in id_ for id_ in included)


def test_tools_call_context_pack_reranker_orders_top(
    ctx: ServerContext, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stage 5.5 wiring: the process scorer's reranker decides the top of the
    ranked pack — its preference flips the winner between two rescued docs."""
    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "--dir",
            str(project),
            "memory",
            "add",
            "--type",
            "project",
            "--name",
            "caching",
            "--description",
            "cache notes",
            "--body",
            "Cache invalidation strategy notes.",
        ],
    )
    assert result.exit_code == 0, result.output

    class StubScorer:
        def __init__(self, fragment: str) -> None:
            self._fragment = fragment

        def vector_scores(self, query: str, assets: object) -> dict[str, float]:
            return {a.id: 1.0 for a in assets}  # type: ignore[attr-defined]

        def reranker(self) -> object:
            fragment = self._fragment

            class _Prefer:
                def rerank(self, query: str, docs: list[str]) -> list[float]:
                    return [1.0 if fragment in d else 0.0 for d in docs]

            return _Prefer()

        @property
        def config(self) -> object:
            from engram.relevance.semantic.config import SemanticConfig

            return SemanticConfig()

    def top_for(fragment: str) -> str:
        monkeypatch.setattr(
            "engram.relevance.semantic.scoring.get_process_scorer",
            lambda: StubScorer(fragment),
        )
        resp = dispatch(
            _rpc(
                "tools/call",
                {"name": "engram_context_pack", "arguments": {"task": "zzz qqq xxx"}},
            ),
            ctx,
        )
        payload = json.loads(resp["result"]["content"][0]["text"])
        return str(payload["included"][0]["id"])

    assert "kernel" in top_for("kernel mm")
    assert "caching" in top_for("Cache invalidation")


def test_tools_call_context_pack_semantic_import_error_is_tool_error(
    ctx: ServerContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    class BrokenScorer:
        def vector_scores(self, query: str, assets: object) -> dict[str, float]:
            raise ImportError(
                "local semantic backend needs fastembed — `pip install engram[ml]`"
            )

    monkeypatch.setattr(
        "engram.relevance.semantic.scoring.get_process_scorer",
        lambda: BrokenScorer(),
    )
    resp = dispatch(
        _rpc(
            "tools/call",
            {"name": "engram_context_pack", "arguments": {"task": "anything"}},
        ),
        ctx,
    )
    result = resp["result"]
    assert result.get("isError") is True
    assert "engram[ml]" in result["content"][0]["text"]
    # The server survives a misconfigured semantic backend.
    follow_up = dispatch(_rpc("tools/list"), ctx)
    assert "result" in follow_up


def test_tools_call_context_pack_semantic_config_error_is_tool_error(
    ctx: ServerContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    def bad_config() -> object:
        raise ValueError(
            "[relevance.semantic] backend must be one of ('none', 'local', 'remote')"
        )

    monkeypatch.setattr(
        "engram.relevance.semantic.scoring.get_process_scorer", bad_config
    )
    resp = dispatch(
        _rpc(
            "tools/call",
            {"name": "engram_context_pack", "arguments": {"task": "anything"}},
        ),
        ctx,
    )
    result = resp["result"]
    assert result.get("isError") is True
    assert "backend must be one of" in result["content"][0]["text"]
