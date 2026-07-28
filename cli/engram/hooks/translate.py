"""Host hook payload -> :class:`HookRequest`.

One translator per client, keyed by the ``--from`` value, the same
convention ``engram observe --from=`` uses. Translation never raises: a
payload we cannot read means "inject nothing", and the caller turns that
into silence plus exit 0. Raising here would surface as a non-zero exit,
which on ``UserPromptSubmit`` erases the user's prompt.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

__all__ = ["SUPPORTED_EVENTS", "HookRequest", "translate"]

# engram's event names (kebab-case, our vocabulary) and the host event name
# each one must echo back in hookSpecificOutput.hookEventName.
SUPPORTED_EVENTS: dict[str, str] = {
    "session-start": "SessionStart",
    "user-prompt-submit": "UserPromptSubmit",
}


@dataclass(frozen=True)
class HookRequest:
    event: str
    session_id: str
    cwd: str
    # The retrieval query. Empty for session-start, which fires before the
    # user has typed anything — that event injects the always-true primer
    # instead of running a query.
    task: str


def _claude_code(event: str, payload: dict[str, Any]) -> HookRequest | None:
    task = payload.get("prompt_text", "") if event == "user-prompt-submit" else ""
    if not isinstance(task, str):
        return None
    if event == "user-prompt-submit" and not task.strip():
        # No prompt text means we did not understand the payload (or there is
        # nothing to retrieve against). Injecting the session primer here
        # would spend context on a turn nobody asked about.
        return None
    session_id = payload.get("session_id", "")
    cwd = payload.get("cwd", "")
    if not isinstance(session_id, str) or not isinstance(cwd, str):
        return None
    return HookRequest(event=event, session_id=session_id, cwd=cwd, task=task)


_TRANSLATORS: dict[str, Callable[[str, dict[str, Any]], HookRequest | None]] = {
    "claude-code": _claude_code,
}


def translate(client: str, event: str, raw_stdin: str) -> HookRequest | None:
    """Parse a host payload, or ``None`` when anything is off."""
    if client not in _TRANSLATORS or event not in SUPPORTED_EVENTS:
        return None
    try:
        payload = json.loads(raw_stdin or "{}")
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    return _TRANSLATORS[client](event, payload)
