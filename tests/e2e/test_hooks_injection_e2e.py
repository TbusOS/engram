"""T-216 E2E — an engineer wires engram into Claude Code and gets memories
pushed at them without asking.

Walks the whole user-visible path, through the shipped shell wrappers
rather than around them:

  1. `engram init` + two memories, one mandatory.
  2. `engram hooks install` merges the two injection events into
     ~/.claude/settings.json.
  3. The SessionStart wrapper script runs and returns the primer.
  4. The UserPromptSubmit wrapper runs against a real prompt and returns
     the memory that matches it.
  5. A broken store still exits 0 with no output — the invariant that
     protects the user's prompt from being erased.

Hermetic: HOME and the project both live under tmp_path, and the wrappers
run with ENGRAM_BIN pinned at the venv's engram, exactly as the installer
writes it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from engram.cli import cli

_WRAPPERS = Path(__file__).resolve().parents[2] / "adapters" / "claude-code" / "hooks"


def _engram_bin() -> str:
    """The console script next to the interpreter running the tests."""
    candidate = Path(sys.executable).with_name("engram")
    if not candidate.exists():
        pytest.skip("engram console script not installed in this environment")
    return str(candidate)


def _run_wrapper(script: str, payload: dict, cwd: Path, home: Path) -> subprocess.CompletedProcess:
    env = {
        **os.environ,
        "HOME": str(home),
        "ENGRAM_BIN": _engram_bin(),
    }
    return subprocess.run(
        [str(_WRAPPERS / script)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=str(cwd),
        env=env,
        timeout=60,
    )


@pytest.fixture
def wired(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    home = tmp_path / "home"
    home.mkdir()
    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(project)

    runner = CliRunner()
    assert runner.invoke(cli, ["init", "--name", "proj"]).exit_code == 0
    assert runner.invoke(
        cli,
        [
            "memory", "add", "--type=user", "--name=release-gate",
            "--description=release discipline",
            "--body=Never ship on Friday without a rollback plan.",
            "--enforcement=mandatory",
        ],
    ).exit_code == 0
    assert runner.invoke(
        cli,
        [
            "memory", "add", "--type=user", "--name=migrations",
            "--description=database migrations",
            "--body=Database migrations run in a transaction and are reversible.",
        ],
    ).exit_code == 0
    assert runner.invoke(cli, ["hooks", "install"]).exit_code == 0
    return project, home


def test_installed_settings_name_both_injection_events(wired: tuple[Path, Path]) -> None:
    _, home = wired
    settings = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert set(settings["hooks"]) == {"SessionStart", "UserPromptSubmit"}
    command = settings["hooks"]["SessionStart"][0]["hooks"][0]["command"]
    assert command.endswith("engram_inject_session_start.sh")or "ENGRAM_BIN=" in command


def test_session_start_wrapper_returns_the_mandatory_primer(
    wired: tuple[Path, Path],
) -> None:
    project, home = wired
    proc = _run_wrapper(
        "engram_inject_session_start.sh",
        {"session_id": "s1", "cwd": str(project), "source": "startup"},
        project,
        home,
    )
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert payload["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert "rollback plan" in payload["hookSpecificOutput"]["additionalContext"]


def test_user_prompt_submit_wrapper_retrieves_against_the_prompt(
    wired: tuple[Path, Path],
) -> None:
    project, home = wired
    proc = _run_wrapper(
        "engram_inject_user_prompt_submit.sh",
        {
            "session_id": "s1",
            "cwd": str(project),
            "prompt_text": "are database migrations reversible here",
        },
        project,
        home,
    )
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert payload["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert "transaction" in payload["hookSpecificOutput"]["additionalContext"]


def test_wrapper_stays_silent_and_exits_zero_without_a_store(
    tmp_path: Path,
) -> None:
    """The invariant that protects the user's prompt: no store, no output,
    exit 0 — never the exit 2 that would erase what they typed."""
    empty = tmp_path / "not-a-project"
    empty.mkdir()
    home = tmp_path / "home2"
    home.mkdir()
    proc = _run_wrapper(
        "engram_inject_user_prompt_submit.sh",
        {"session_id": "s", "cwd": str(empty), "prompt_text": "anything at all"},
        empty,
        home,
    )
    assert proc.returncode == 0
    assert proc.stdout.strip() == ""


def test_wrapper_exits_zero_when_the_binary_is_missing(tmp_path: Path) -> None:
    """An uninstalled or moved engram must be silence, not a hook error on
    every prompt."""
    home = tmp_path / "home3"
    home.mkdir()
    proc = subprocess.run(
        [str(_WRAPPERS / "engram_inject_user_prompt_submit.sh")],
        input="{}",
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
        env={**os.environ, "HOME": str(home), "ENGRAM_BIN": "/nonexistent/engram"},
        timeout=30,
    )
    assert proc.returncode == 0
    assert proc.stdout.strip() == ""
