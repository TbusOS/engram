"""``engram mcp install --target=<client>`` — write MCP server config for
mainstream MCP-aware clients with one command.

Two action modes per target:

- **write** — the target's config-file format and location are stable
  enough to merge in a JSON entry safely. ``install_target`` reads any
  existing config, deep-merges the engram entry under ``mcpServers``,
  and writes back with ``write_atomic``.
- **paste** — the target's config location varies too much across
  platforms, versions, or extensions for blind writes (codex / opencode /
  vscode-*). ``install_target`` returns a paste-ready snippet for the
  operator to copy.

The registry intentionally does not invent file paths it cannot test on
all OSes. Anything where we are not confident about the canonical
location stays in ``paste`` mode.
"""

from __future__ import annotations

import json
import platform
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from engram.core.fs import write_atomic

__all__ = [
    "INSTALL_TARGETS",
    "InstallPlan",
    "InstallTarget",
    "install_target",
    "plan_install",
]


# ------------------------------------------------------------------
# Common snippet
# ------------------------------------------------------------------


def _engram_command() -> str:
    """The command path operators should use to launch the engram MCP server.

    Prefers the absolute path to the installed `engram` binary so the
    config keeps working when the user's shell is launched from a GUI
    (Claude Desktop / Cursor / VS Code) without their venv on PATH.
    """
    found = shutil.which("engram")
    return found or "engram"


def _server_entry() -> dict[str, object]:
    return {
        "command": _engram_command(),
        "args": ["mcp", "serve"],
        "env": {},
    }


def _mcp_servers_snippet() -> dict[str, object]:
    return {"mcpServers": {"engram": _server_entry()}}


def _json_snippet() -> str:
    return json.dumps(_mcp_servers_snippet(), indent=2)


# ------------------------------------------------------------------
# Per-target writers
# ------------------------------------------------------------------


def _claude_desktop_config_path() -> Path:
    home = Path.home()
    if platform.system() == "Darwin":
        return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    if platform.system() == "Windows":
        # AppData is typically the right location on Windows; we fall back
        # to a sensible default that the operator can move post-write.
        return home / "AppData" / "Roaming" / "Claude" / "claude_desktop_config.json"
    return home / ".config" / "Claude" / "claude_desktop_config.json"


def _cursor_config_path() -> Path:
    return Path.home() / ".cursor" / "mcp.json"


def _gemini_cli_settings_path() -> Path:
    """gemini-cli user settings — same location on every platform.

    Documented at google-gemini/gemini-cli docs/tools/mcp-server.md: user
    level ``~/.gemini/settings.json``, project level ``.gemini/settings.json``.
    We write the user-level file so the server is available in every repo,
    matching what the other write-mode targets do.
    """
    return Path.home() / ".gemini" / "settings.json"


def _zed_settings_path() -> Path:
    if platform.system() == "Darwin":
        return Path.home() / ".config" / "zed" / "settings.json"
    return Path.home() / ".config" / "zed" / "settings.json"


def _merge_into_json_config(path: Path, *, servers_key: str = "mcpServers") -> str:
    """Read existing JSON (if any), merge the engram entry under
    ``servers_key``, return the serialized result.

    Additive by construction: unrelated keys and other servers survive
    untouched, because these files hold the client's whole configuration
    (theme, auth, keybindings), not just its MCP block.
    """
    existing: dict[str, object]
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8") or "{}")
        except json.JSONDecodeError as exc:
            # Operator's config is broken; refuse to merge silently.
            raise RuntimeError(
                f"{path} is not valid JSON; refusing to merge. Fix the file and re-run."
            ) from exc
        if not isinstance(existing, dict):
            raise RuntimeError(f"{path} root is not a JSON object")
    else:
        existing = {}

    servers = existing.setdefault(servers_key, {})
    if not isinstance(servers, dict):
        raise RuntimeError(f"{path}'s {servers_key} is not an object")
    servers["engram"] = _server_entry()
    return json.dumps(existing, indent=2) + "\n"


# ------------------------------------------------------------------
# Target registry
# ------------------------------------------------------------------


@dataclass(frozen=True)
class InstallTarget:
    name: str
    describe: str
    snippet: str
    action: str  # "write" or "paste"
    config_path_resolver: Callable[[], Path] | None = None
    # JSON key this client keeps its servers under. Registry-driven so a new
    # write target is one entry here, not an entry plus a branch in
    # install_target — the shape that silently RuntimeErrors when forgotten.
    servers_key: str = "mcpServers"


INSTALL_TARGETS: dict[str, InstallTarget] = {
    "claude-desktop": InstallTarget(
        name="claude-desktop",
        describe="Anthropic Claude Desktop (macOS / Linux / Windows)",
        snippet=_json_snippet(),
        action="write",
        config_path_resolver=_claude_desktop_config_path,
    ),
    "claude-code": InstallTarget(
        name="claude-code",
        describe="Claude Code CLI — recommended `claude mcp add`",
        snippet="claude mcp add engram engram mcp serve",
        action="paste",
    ),
    "cursor": InstallTarget(
        name="cursor",
        describe="Cursor IDE (~/.cursor/mcp.json)",
        snippet=_json_snippet(),
        action="write",
        config_path_resolver=_cursor_config_path,
    ),
    "zed": InstallTarget(
        name="zed",
        describe="Zed editor (~/.config/zed/settings.json `context_servers`)",
        snippet=json.dumps(
            {"context_servers": {"engram": _server_entry()}}, indent=2
        ),
        action="write",
        config_path_resolver=_zed_settings_path,
        servers_key="context_servers",
    ),
    "gemini-cli": InstallTarget(
        name="gemini-cli",
        describe="Google gemini-cli (~/.gemini/settings.json `mcpServers`)",
        snippet=_json_snippet(),
        action="write",
        config_path_resolver=_gemini_cli_settings_path,
    ),
    "codex": InstallTarget(
        name="codex",
        describe="OpenAI Codex CLI — paste snippet into your Codex MCP config",
        snippet=_json_snippet(),
        action="paste",
    ),
    "opencode": InstallTarget(
        name="opencode",
        describe="Opencode — paste snippet into your Opencode MCP config",
        snippet=_json_snippet(),
        action="paste",
    ),
    "vscode-continue": InstallTarget(
        name="vscode-continue",
        describe="VS Code Continue.dev extension — paste into ~/.continue/config.json",
        snippet=_json_snippet(),
        action="paste",
    ),
    "vscode-cline": InstallTarget(
        name="vscode-cline",
        describe="VS Code Cline extension — paste into Cline MCP settings",
        snippet=_json_snippet(),
        action="paste",
    ),
    "vscode-copilot": InstallTarget(
        name="vscode-copilot",
        describe="VS Code GitHub Copilot — paste into Copilot MCP settings",
        snippet=_json_snippet(),
        action="paste",
    ),
}


# ------------------------------------------------------------------
# Public API
# ------------------------------------------------------------------


@dataclass
class InstallPlan:
    target: str
    action: str  # "write" or "paste"
    snippet: str
    config_path: Path | None = None


def plan_install(target: str) -> InstallPlan:
    if target not in INSTALL_TARGETS:
        raise KeyError(f"unknown MCP install target: {target!r}")
    spec = INSTALL_TARGETS[target]
    config_path = spec.config_path_resolver() if spec.config_path_resolver else None
    return InstallPlan(
        target=target,
        action=spec.action,
        snippet=spec.snippet,
        config_path=config_path,
    )


def install_target(target: str) -> InstallPlan:
    """Apply the install plan: writes the config file (write mode) or
    leaves disk untouched (paste mode). Returns the InstallPlan with
    ``config_path`` filled when applicable."""
    plan = plan_install(target)
    if plan.action != "write" or plan.config_path is None:
        return plan

    config_path = plan.config_path
    config_path.parent.mkdir(parents=True, exist_ok=True)
    content = _merge_into_json_config(
        config_path, servers_key=INSTALL_TARGETS[target].servers_key
    )
    write_atomic(config_path, content)

    return plan


