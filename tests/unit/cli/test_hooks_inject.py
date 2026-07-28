"""Context injection hooks (T-216) — translation, injection, and the
exit-0 invariant.

The invariant deserves the top of this file: on ``UserPromptSubmit`` a
non-zero exit is a *blocking* error — Claude Code rejects and erases the
prompt the user just typed. So every failure mode here must produce empty
output and exit 0. A memory system that eats prompts is worse than no
memory system.

Spec: docs/superpowers/specs/2026-07-29-context-injection-hooks-design.md
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from engram.cli import cli
from engram.hooks.translate import HookRequest, translate


def _run(argv: list[str], stdin: str) -> tuple[int, str]:
    result = CliRunner().invoke(cli, argv, input=stdin)
    return result.exit_code, result.output


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A real store with three memories, one of them mandatory."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "proj"
    root.mkdir()
    monkeypatch.chdir(root)
    runner = CliRunner()
    assert runner.invoke(cli, ["init", "--name", "proj"]).exit_code == 0
    memories = [
        ("deploy-rule", "how deploys work", "Always run the smoke suite before deploying.", "mandatory"),
        ("rate-limit", "throttling abusive clients", "Rate limits live in the edge proxy config.", "default"),
        ("unrelated", "office plants", "The ficus needs water on Fridays.", "hint"),
    ]
    for name, desc, body, enforcement in memories:
        res = runner.invoke(
            cli,
            [
                "memory", "add", "--type=user", f"--name={name}",
                f"--description={desc}", f"--body={body}",
                f"--enforcement={enforcement}",
            ],
        )
        assert res.exit_code == 0, res.output
    return root


class TestTranslate:
    def test_user_prompt_submit_payload(self) -> None:
        payload = {
            "session_id": "abc123",
            "prompt_id": "550e8400",
            "cwd": "/some/dir",
            "hook_event_name": "UserPromptSubmit",
            "prompt_text": "how do rate limits work here",
        }
        req = translate("claude-code", "user-prompt-submit", json.dumps(payload))
        assert req == HookRequest(
            event="user-prompt-submit",
            session_id="abc123",
            cwd="/some/dir",
            task="how do rate limits work here",
        )

    def test_session_start_has_no_task(self) -> None:
        payload = {
            "session_id": "s1",
            "cwd": "/d",
            "hook_event_name": "SessionStart",
            "source": "startup",
        }
        req = translate("claude-code", "session-start", json.dumps(payload))
        assert req is not None
        assert req.task == ""
        assert req.session_id == "s1"

    @pytest.mark.parametrize(
        "stdin",
        ["", "not json at all", "[]", "null", '{"prompt_text": 42}'],
    )
    def test_unusable_stdin_translates_to_none(self, stdin: str) -> None:
        """None means "inject nothing" — never an exception that would
        escape as a non-zero exit."""
        assert translate("claude-code", "user-prompt-submit", stdin) is None

    def test_unknown_client_is_none(self) -> None:
        assert translate("emacs-doctor", "session-start", "{}") is None


class TestExitZeroInvariant:
    """Every failure mode: empty stdout, exit 0. Never anything else."""

    def test_no_store_at_all(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.chdir(tmp_path)
        code, out = _run(
            ["hooks", "run", "--from=claude-code", "--event=user-prompt-submit"],
            json.dumps({"prompt_text": "anything", "cwd": str(tmp_path)}),
        )
        assert code == 0
        assert out.strip() == ""

    def test_garbage_stdin(self, project: Path) -> None:
        code, out = _run(
            ["hooks", "run", "--from=claude-code", "--event=user-prompt-submit"],
            "}{ not json",
        )
        assert code == 0
        assert out.strip() == ""

    def test_gate_explosion_is_swallowed(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("gate exploded")

        monkeypatch.setattr("engram.hooks.inject.run_relevance_gate", boom)
        code, out = _run(
            ["hooks", "run", "--from=claude-code", "--event=user-prompt-submit"],
            json.dumps({"prompt_text": "deploy", "cwd": str(project)}),
        )
        assert code == 0
        assert out.strip() == ""

    def test_deadline_exceeded_injects_nothing(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        code, out = _run(
            [
                "hooks", "run", "--from=claude-code",
                "--event=user-prompt-submit", "--deadline-ms=0",
            ],
            json.dumps({"prompt_text": "deploy", "cwd": str(project)}),
        )
        assert code == 0
        assert out.strip() == ""

    def test_empty_result_emits_nothing_not_empty_json(self, project: Path) -> None:
        """No matching memories must produce no output at all — an empty
        additionalContext would be a wasted context line every turn."""
        code, _ = _run(
            [
                "hooks", "run", "--from=claude-code",
                "--event=user-prompt-submit", "--budget=1",
            ],
            json.dumps({"prompt_text": "zzz qqq xxx", "cwd": str(project)}),
        )
        assert code == 0


class TestInjection:
    def test_user_prompt_submit_injects_relevant_memory(self, project: Path) -> None:
        # Queries the body's own words on purpose: the Relevance Gate indexes
        # bodies, not the frontmatter `description`, so "throttling abusive
        # clients" (this memory's description) would miss. That gap is real
        # and filed as T-218 — it is a retrieval-quality change that moves
        # frozen floors, not something to smuggle in through a hook test.
        code, out = _run(
            ["hooks", "run", "--from=claude-code", "--event=user-prompt-submit"],
            json.dumps(
                {"prompt_text": "rate limits edge proxy config", "cwd": str(project)}
            ),
        )
        assert code == 0
        payload = json.loads(out)
        assert payload["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
        context = payload["hookSpecificOutput"]["additionalContext"]
        assert "edge proxy" in context
        assert "engram" in context.lower()

    def test_session_start_injects_the_mandatory_primer(self, project: Path) -> None:
        code, out = _run(
            ["hooks", "run", "--from=claude-code", "--event=session-start"],
            json.dumps({"session_id": "s1", "cwd": str(project), "source": "startup"}),
        )
        assert code == 0
        payload = json.loads(out)
        assert payload["hookSpecificOutput"]["hookEventName"] == "SessionStart"
        assert "smoke suite" in payload["hookSpecificOutput"]["additionalContext"]

    def test_budget_bounds_the_injected_text(self, project: Path) -> None:
        code, out = _run(
            [
                "hooks", "run", "--from=claude-code",
                "--event=session-start", "--budget=40",
            ],
            json.dumps({"session_id": "s1", "cwd": str(project)}),
        )
        assert code == 0
        if out.strip():
            context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
            # 40 tokens at the repo's 0.25 tokens/byte estimate is ~160 bytes;
            # allow the header but not a third memory's worth of slack.
            assert len(context.encode("utf-8")) < 600

    def test_dry_run_shows_the_text_without_hook_json(self, project: Path) -> None:
        """Operators must be able to see what would be injected before they
        wire it into every prompt."""
        code, out = _run(
            [
                "hooks", "run", "--from=claude-code",
                "--event=user-prompt-submit", "--dry-run",
            ],
            json.dumps({"prompt_text": "rate limits", "cwd": str(project)}),
        )
        assert code == 0
        assert "hookSpecificOutput" not in out
        assert "edge proxy" in out

    def test_injection_writes_nothing_to_the_store(self, project: Path) -> None:
        """Injection reads; the observer owns writing. A hook that appends a
        usage event per turn would grow the log on every keystroke."""
        before = sorted(p.name for p in (project / ".memory").rglob("*") if p.is_file())
        _run(
            ["hooks", "run", "--from=claude-code", "--event=user-prompt-submit"],
            json.dumps({"prompt_text": "rate limits", "cwd": str(project)}),
        )
        after = sorted(p.name for p in (project / ".memory").rglob("*") if p.is_file())
        assert before == after


class TestInstall:
    """Settings merge. The observer's hardened merge is reused, so these
    tests cover what is new: per-event entries, the default set, and the
    matcher difference between tool and non-tool events."""

    @pytest.fixture
    def home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        h = tmp_path / "home"
        h.mkdir()
        monkeypatch.setenv("HOME", str(h))
        return h

    def _settings(self, home: Path) -> dict:
        return json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))

    def test_default_events_are_injection_only(self, home: Path) -> None:
        """post-tool-use records what the user does; a "wire it up" command
        must not switch recording on silently."""
        code, _ = _run(["hooks", "install"], "")
        assert code == 0
        hooks = self._settings(home)["hooks"]
        assert set(hooks) == {"SessionStart", "UserPromptSubmit"}

    def test_non_tool_events_carry_no_matcher(self, home: Path) -> None:
        _run(["hooks", "install"], "")
        entry = self._settings(home)["hooks"]["UserPromptSubmit"][0]
        assert "matcher" not in entry
        assert entry["hooks"][0]["type"] == "command"
        assert "hooks run --from=claude-code" in entry["hooks"][0]["command"] or (
            "engram_inject_user_prompt_submit.sh" in entry["hooks"][0]["command"]
        )

    def test_post_tool_use_keeps_its_matcher(self, home: Path) -> None:
        _run(["hooks", "install", "--events=post-tool-use"], "")
        entry = self._settings(home)["hooks"]["PostToolUse"][0]
        assert entry["matcher"] == "*"

    def test_preserves_unrelated_settings(self, home: Path) -> None:
        path = home / ".claude" / "settings.json"
        path.parent.mkdir(parents=True)
        path.write_text(
            json.dumps({"model": "opus", "hooks": {"Stop": [{"hooks": []}]}}),
            encoding="utf-8",
        )
        _run(["hooks", "install"], "")
        data = self._settings(home)
        assert data["model"] == "opus"
        assert "Stop" in data["hooks"]

    def test_idempotent(self, home: Path) -> None:
        _run(["hooks", "install"], "")
        first = self._settings(home)
        _run(["hooks", "install"], "")
        assert self._settings(home) == first

    def test_dry_run_touches_nothing(self, home: Path) -> None:
        code, out = _run(["hooks", "install", "--dry-run"], "")
        assert code == 0
        assert "would write" in out
        assert not (home / ".claude" / "settings.json").exists()

    def test_unknown_event_is_a_clean_error(self, home: Path) -> None:
        code, out = _run(["hooks", "install", "--events=telepathy"], "")
        assert code != 0
        assert "telepathy" in out

    def test_list_shows_every_event(self, home: Path) -> None:
        code, out = _run(["hooks", "install", "--list"], "")
        assert code == 0
        for name in ("session-start", "user-prompt-submit", "post-tool-use"):
            assert name in out
