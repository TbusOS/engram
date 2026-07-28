"""Wire injection hooks into a host client's settings file.

Reuses the observer installer's hardened merge (T-205, security review F6 /
F7): refuse to overwrite a settings block we do not understand, and pin
``ENGRAM_BIN`` so a project-local ``bin/engram`` cannot shadow the real
binary at hook-fire time.

One command covers both directions — `post-tool-use` (observation, what
``engram observer install`` shipped) and the two injection events — but
observation is not in the default set: it records what the user does, and
recording is a choice someone should make on purpose.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engram.core.fs import write_atomic
from engram.observer.install import (
    HooksMergeError,
    _build_claude_code_command,
    _merge_claude_code_settings,
    hook_script_path,
)

__all__ = [
    "DEFAULT_EVENTS",
    "EVENTS",
    "HookInstallPlan",
    "install_events",
    "plan_events",
]


@dataclass(frozen=True)
class HookEvent:
    """One host hook engram can occupy."""

    name: str  # engram's kebab-case name, the --events value
    host_event: str  # the key under `hooks` in the host settings file
    script: str  # adapters/<client>/hooks/<script>
    matcher: str | None  # tool events take a matcher; session/prompt ones do not
    describe: str


EVENTS: dict[str, HookEvent] = {
    "session-start": HookEvent(
        name="session-start",
        host_event="SessionStart",
        script="engram_inject_session_start.sh",
        matcher=None,
        describe="Inject the always-true memory primer once per session",
    ),
    "user-prompt-submit": HookEvent(
        name="user-prompt-submit",
        host_event="UserPromptSubmit",
        script="engram_inject_user_prompt_submit.sh",
        matcher=None,
        describe="Retrieve against each prompt and inject what matches",
    ),
    "post-tool-use": HookEvent(
        name="post-tool-use",
        host_event="PostToolUse",
        script="engram_observe_post_tool_use.sh",
        matcher="*",
        describe="Observe tool use (what `engram observer install` wires)",
    ),
}

# Injection only. `post-tool-use` writes a record of the user's session; that
# is opt-in, not something a "wire it up" command should switch on silently.
DEFAULT_EVENTS: tuple[str, ...] = ("session-start", "user-prompt-submit")


@dataclass(frozen=True)
class HookInstallPlan:
    target: str
    events: tuple[str, ...]
    config_path: Path
    commands: tuple[str, ...]


def _claude_code_settings_path() -> Path:
    return Path.home() / ".claude" / "settings.json"


def _script_path(client: str, event: HookEvent) -> Path:
    """Absolute path to the bundled wrapper for this event.

    ``hook_script_path`` resolves the observer's PostToolUse script; the
    injection scripts live beside it, so we swap the filename rather than
    re-deriving the adapters root.
    """
    return hook_script_path(client).with_name(event.script)


def plan_events(target: str, events: tuple[str, ...]) -> HookInstallPlan:
    """What ``install_events`` would write. Touches no disk."""
    if target != "claude-code":
        raise KeyError(f"unknown hooks install target: {target!r}")
    unknown = [e for e in events if e not in EVENTS]
    if unknown:
        raise KeyError(f"unknown hook event(s): {', '.join(sorted(unknown))}")
    commands = tuple(
        _build_claude_code_command(_script_path(target, EVENTS[e])) for e in events
    )
    return HookInstallPlan(
        target=target,
        events=events,
        config_path=_claude_code_settings_path(),
        commands=commands,
    )


def install_events(target: str, events: tuple[str, ...]) -> HookInstallPlan:
    """Merge each event's hook entry into the host settings file.

    Idempotent per event: a second install upgrades legacy entries in place
    rather than appending duplicates (the observer merge's behavior, reused).
    """
    plan = plan_events(target, events)
    path = plan.config_path
    existing: dict[str, Any] = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8") or "{}")
        except json.JSONDecodeError as exc:
            raise HooksMergeError(
                f"{path} is not valid JSON; refusing to merge. Fix it and re-run."
            ) from exc
        if not isinstance(loaded, dict):
            raise HooksMergeError(f"{path} root is not a JSON object")
        existing = loaded

    for name in events:
        event = EVENTS[name]
        existing = _merge_claude_code_settings(
            existing,
            _script_path(target, event),
            event=event.host_event,
            matcher=event.matcher,
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, json.dumps(existing, indent=2) + "\n")
    return plan
