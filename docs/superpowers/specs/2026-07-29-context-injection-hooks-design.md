# Context injection hooks (T-216)

Status: designed 2026-07-29, maintainer-approved (both events wired; new
`engram hooks install` with the shipped `engram observer install` kept as an
alias).

## 1. Problem

engram can already be *read* by an LLM (`engram mcp serve`, six tools) and
can already *watch* one (`engram observer install` writes a PostToolUse
hook). What is missing is the push direction: nothing puts the right
memories in front of the model before it answers. Today a user has to ask
their assistant to call an MCP tool, which means remembering that engram
exists — the opposite of what a memory system is for.

The retrieval quality that makes this safe now exists (T-215: on LOCOMO the
default stack leads BM25 on every metric). Injecting memories nobody asked
for is only a good idea when the retrieval is good; that gate has been
passed, with numbers, in `benchmarks/BENCHMARKS.md`.

## 2. The two constraints that shape everything

**Exit codes are dangerous.** On `UserPromptSubmit`, exit 2 is *blocking*:
stderr goes to the model and **the user's prompt is rejected and erased**.
Any other non-zero exit produces a hook error notice. So the injection path
must exit 0 unconditionally — a memory system that eats prompts is worse
than no memory system.

**Every hook is a cold process.** Measured on this machine:

| Path | One-shot process | Warm, in-process |
|---|---|---|
| BM25 (`backend = none`, the default) | **130 ms** | — |
| Semantic (`backend = local`) | **1.31 s** | 10 ms |
| Cross-encoder rerank, 20 docs | 3.5 s load + ~12 s | — |

The persistent embedding cache removes re-embedding but not the model load,
so semantic injection costs ~1.3 s *on every prompt*, and reranking is out
of the question entirely. This is not a tuning problem: it needs a resident
process, which is its own task (§9). Until then hooks run the fast path.

## 3. Scope

- `engram hooks run --from=<client> --event=<event>` — the hook entry point:
  host JSON on stdin, `hookSpecificOutput` JSON on stdout, always exit 0.
- `engram hooks install --target=<client> --events=<list>` — merges hook
  entries into the host's settings file. `engram observer install` becomes a
  thin alias that installs the `post-tool-use` event only, so the shipped
  T-205 command keeps working exactly as documented.
- Two injection events: `session-start` (once, a project primer) and
  `user-prompt-submit` (per turn, retrieval against the prompt text).
- claude-code target only. The other adapters (codex / cursor / gemini-cli /
  opencode) get their translators when their injection contracts are
  verified the way this one was — from their docs, not from memory.

Non-goals: PreCompact (its behavior is unverified here, so wiring it would
ship an assumption), streaming/partial injection, and any write-back from
the hook (injection reads; the observer already owns writing).

## 4. Architecture

New package `engram/hooks/` (DESIGN §4.2 — multi-file from the start):

| File | Role |
|---|---|
| `translate.py` | host JSON -> `HookRequest(event, session_id, cwd, task)`. Per-client translators keyed by `--from`, same convention as `engram observe --from=` |
| `inject.py` | `HookRequest` -> `additionalContext` string: loads the store, runs the Relevance Gate at the event's budget, renders the pack. Owns the deadline and every degradation rule |
| `render.py` | the injected text's shape: a short header saying these are engram memories, then the packed assets |
| `install.py` | settings-file merge per client + event, reusing the observer installer's hardened JSON merge |
| `commands.py` | thin click layer: `run`, `install`, `--list`, `--dry-run` |

Data flow: host process -> `adapters/claude-code/hooks/engram_inject_*.sh`
-> `engram hooks run` -> gate -> JSON on stdout -> host injects the string.

The shell wrapper stays (same reason the observer has one): it pins
`ENGRAM_BIN` so a project-local `bin/engram` cannot shadow the real binary,
and it swallows every failure so an uninstalled or broken engram is silence
rather than a hook error on every prompt.

## 5. Event semantics

**session-start** — no prompt text exists yet, so this is not a retrieval
query. It injects the assets that are true regardless of task: `mandatory`
enforcement first, then the highest-scope defaults, to the session budget.
This is the "who am I working with" primer.

**user-prompt-submit** — `prompt_text` is the query. This is where T-215's
retrieval quality is spent, at the per-turn budget.

Both are individually switchable, because their costs differ in kind: the
session primer is paid once, the per-turn injection is paid every turn in
both latency and tokens.

## 6. Budgets, deadline, degradation

| Knob (`[hooks]` in config.toml) | Default | Why |
|---|---|---|
| `enabled` | `true` | installing a hook is already the opt-in |
| `session_start_budget` | `1500` tokens | a primer, not a briefing |
| `user_prompt_budget` | `800` tokens | paid every turn; small enough to stay welcome |
| `deadline_ms` | `400` | under DESIGN §20's 500 ms hook cap, with room for process start |
| `semantic` | `false` | ~1.3 s per prompt (§2). Opt-in, with the cost documented rather than hidden |

The two budget defaults are judgment, not measurement — nothing here can
measure "useful amount of context" the way recall@k measures retrieval.
They are recorded as tunable and as unmeasured.

Degradation, in one rule: **any problem produces empty output and exit 0.**
No store, unparseable stdin, unknown event, gate exception, deadline
exceeded, empty result — all silent. The deadline is checked at
checkpoints (after store load, after the gate), so it bounds the common
case honestly; it is not a preemptive kill, and the docs say so.

## 7. Security

- `ENGRAM_BIN` pinning in the wrapper (observer security review F7).
- The prompt text is a query, never shell-interpolated: it arrives on stdin
  as JSON and stays in Python.
- Injected text is bounded by the token budget, and the renderer caps the
  final string so a pathological store cannot flood the host's context.
- No secrets: the hook reads the store the user already owns and writes
  nothing.
- Settings merges reuse the observer installer's refusals (non-dict `hooks`,
  non-list event arrays) rather than overwriting a config it does not
  understand.

## 8. Testing

- Translators: real captured payload shapes for both events; unknown event,
  missing fields, non-JSON stdin.
- The exit-0 invariant, asserted per failure mode (no store, gate raises,
  deadline exceeded, empty pack) — this is the test that protects users'
  prompts.
- Injection: the packed assets appear in `additionalContext`; budgets are
  respected; `hookSpecificOutput.hookEventName` matches the event.
- Installer: merge into an existing settings.json preserves unrelated keys
  and other hooks; idempotent; `observer install` alias still writes exactly
  the PostToolUse entry T-205 shipped.
- E2E: `engram hooks run` driven end to end over a temp store, per event.

## 9. Follow-up this design deliberately does not do

Semantic injection needs a resident retrieval process (a socket the hook
talks to, model held in memory) — the same shape as the observer daemon.
That is a separate task with its own security surface (a local socket that
answers queries), and it should be measured against the 400 ms deadline
before it is offered as a default. Filed as T-217 rather than half-built
here.
