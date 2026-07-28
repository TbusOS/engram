"""``engram hooks`` — the click layer.

Deliberately thin, and deliberately paranoid about its exit code: the
``run`` command catches everything, because on ``UserPromptSubmit`` a
non-zero exit rejects and erases the prompt the user just typed.
"""

from __future__ import annotations

import json
import sys

import click

from engram.hooks.inject import DEFAULT_DEADLINE_MS, build_injection
from engram.hooks.install import DEFAULT_EVENTS, EVENTS, install_events, plan_events
from engram.hooks.translate import SUPPORTED_EVENTS, translate

__all__ = ["hooks_cmd"]


@click.group("hooks")
def hooks_cmd() -> None:
    """Wire engram into a host client's hooks (context injection)."""


@hooks_cmd.command("run")
@click.option(
    "--from",
    "client",
    required=True,
    help="Host client whose payload arrives on stdin (e.g. claude-code).",
)
@click.option(
    "--event",
    required=True,
    type=click.Choice(sorted(SUPPORTED_EVENTS)),
    help="Which hook fired.",
)
@click.option(
    "--budget",
    type=int,
    default=None,
    help="Token budget for the injected pack (default: per-event).",
)
@click.option(
    "--deadline-ms",
    type=int,
    default=DEFAULT_DEADLINE_MS,
    help="Give up and inject nothing past this wall-clock budget. Checked at "
    "checkpoints, not preemptive.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Print the text that would be injected, without the hook JSON "
    "envelope — see what a hook would add before wiring it into every prompt.",
)
def run_cmd(
    client: str, event: str, budget: int | None, deadline_ms: int, dry_run: bool
) -> None:
    """Read a host hook payload on stdin, emit hookSpecificOutput on stdout.

    Always exits 0. Any problem — unreadable payload, no store, gate
    failure, deadline — produces no output, which the host reads as "this
    hook had nothing to add".
    """
    try:
        raw = sys.stdin.read()
    except Exception:
        return
    try:
        request = translate(client, event, raw)
        text = (
            build_injection(request, budget=budget, deadline_ms=deadline_ms)
            if request is not None
            else None
        )
    except Exception:
        # build_injection already swallows its own failures; this is the
        # backstop for anything unforeseen on the way in.
        return
    if not text:
        return
    if dry_run:
        click.echo(text)
        return
    click.echo(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": SUPPORTED_EVENTS[event],
                    "additionalContext": text,
                }
            },
            ensure_ascii=False,
        )
    )


@hooks_cmd.command("install")
@click.option(
    "--target",
    default="claude-code",
    show_default=True,
    help="Host client to wire engram into.",
)
@click.option(
    "--events",
    default=",".join(DEFAULT_EVENTS),
    show_default=True,
    help="Comma-separated hook events. `post-tool-use` (observation) is not "
    "in the default set — it records what you do, so switch it on on purpose.",
)
@click.option(
    "--list",
    "list_events",
    is_flag=True,
    default=False,
    help="List the hook events this target supports and exit.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Show the exact commands that would be written, without touching "
    "the settings file.",
)
def install_cmd(target: str, events: str, list_events: bool, dry_run: bool) -> None:
    """Merge engram's hook entries into the host's settings file."""
    if list_events:
        for name, event in EVENTS.items():
            default_mark = " (default)" if name in DEFAULT_EVENTS else ""
            click.echo(f"{name:20s} {event.host_event:18s} {event.describe}{default_mark}")
        return

    selected = tuple(e.strip() for e in events.split(",") if e.strip())
    if not selected:
        raise click.ClickException("--events must name at least one event")
    try:
        plan = plan_events(target, selected) if dry_run else install_events(target, selected)
    except KeyError as exc:
        raise click.ClickException(str(exc).strip("'")) from exc
    except Exception as exc:  # merge refusals carry actionable messages
        raise click.ClickException(str(exc)) from exc

    verb = "would write" if dry_run else "wrote"
    click.echo(f"{verb} {plan.config_path}")
    for name, command in zip(plan.events, plan.commands, strict=True):
        click.echo(f"  {EVENTS[name].host_event}: {command}")
