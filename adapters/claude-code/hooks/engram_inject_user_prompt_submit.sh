#!/usr/bin/env bash
# engram context injection — Claude Code UserPromptSubmit hook.
#
# Answers the host with the memories that matter for what the user is
# about to do (spec: docs/superpowers/specs/2026-07-29-context-injection-
# hooks-design.md).
#
# Contract:
#   stdin   the JSON object Claude Code feeds the hook.
#   stdout  {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
#           "additionalContext": "..."}} — or nothing at all.
#   exit    ALWAYS 0. On UserPromptSubmit a non-zero exit is not cosmetic:
#           exit 2 is a blocking error that rejects and erases the
#           user's prompt. Silence is the only acceptable failure.

# Deliberately no 'set -e': a failure here must not abort before the
# final 'exit 0'.
set -u

# Security: honour ENGRAM_BIN written by `engram hooks install` so a
# malicious project bin/ on $PATH cannot shadow our binary (observer
# security review F7). Fall back to PATH only when unset (dev checkouts).
engram_bin="${ENGRAM_BIN:-$(command -v engram 2>/dev/null || true)}"
[ -x "$engram_bin" ] || exit 0

"$engram_bin" hooks run --from=claude-code --event=user-prompt-submit 2>/dev/null || true
exit 0
