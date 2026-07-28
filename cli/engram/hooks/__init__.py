"""Context injection hooks — push relevant memories to the host LLM.

The MCP server lets a client *pull* memories; the observer lets engram
*watch* one. This package is the third direction: when the host fires a
session-start or user-prompt-submit hook, engram answers with the memories
that matter for what the user is about to do.

Spec: docs/superpowers/specs/2026-07-29-context-injection-hooks-design.md
"""

from engram.hooks.translate import HookRequest, translate

__all__ = ["HookRequest", "translate"]
