[English](TASKS.md) · [中文](TASKS.zh.md)

# engram Task Board

**Version target**: v0.2.0 (first public release) and beyond
**Status**: active — claim tasks via GitHub Issue + self-assign
**Last updated**: 2026-07-24
**Canonical**: https://github.com/TbusOS/engram/blob/main/TASKS.md

> **Board reconciled against `git log` at HEAD `81a9b6f` on 2026-06-27.** The 2026-06-14 pass left several shipped tasks stale. This audit flips **T-96** → done and **T-189** → done, marks **T-92**/**T-97** partial, and reconciles **M7** (web UI shipped via stdlib server-side rendering, not FastAPI + SvelteKit — see the M7 note; T-110/T-114 abandoned as superseded). Verified status, not invented: each flip cites a commit or file. Authority chain unchanged: SPEC > DESIGN > TASKS.

---

## 1. Philosophy + how to use this board

This file is LIVE — edited via PR as tasks are claimed, completed, or split. Do not treat it as a static spec. If a task is underway and no PR exists, the task is not actually being done.

**Statuses**: `todo` / `doing` / `review` / `done` / `abandoned`

**Ownership**: GitHub handle in the Owner column; empty = available to claim.

**Dependencies**: explicit T-ID references. Do not start a task until its blockers are `done`.

**Claiming**: open an Issue titled `Claim T-XX`, self-assign it, then update this file's Owner and status to `doing` in the implementing PR. One owner per task.

**Splits**: any task estimated at >3 days MUST be split before work begins. Add sub-tasks inline with IDs like T-11a, T-11b. The parent row stays; update its Notes to point at sub-tasks.

**Discussion levels**:
- Direction-level debate (milestone ordering, P2 → P1 promotions) → GitHub Discussions
- Task-level clarification (ambiguous requirements, blocked work) → the Issue linked to that T-ID
- PR-level review → the PR itself

**Done criteria**: unit tests pass + integration tests pass (where applicable) + the feature appears in `--help` output or is accessible via MCP tools as documented in DESIGN.md. Status flips to `done` only after merge.

**Abandoned**: if a task is dropped, set status = `abandoned` and explain in Notes. Keep the row — do not delete.

---

## 2. Milestone overview

| Milestone | Goal | Hard blocker to exit |
|-----------|------|----------------------|
| **M1** — SPEC + DESIGN freeze | v0.2 SPEC and DESIGN reviewed and frozen | 5+ external readers + all open review issues resolved |
| **M2** — CLI core | `engram init / status / version / validate / review / memory (CRUD)` usable end-to-end | Empty project → init → add 10 memories → validate green |
| **M3** — Scope + Pool + Migrate | All 4 hierarchy scopes + pool subscription + `migrate --from=v0.1` work end-to-end | Real v0.1 store migrates with zero data loss |
| **M4** — Intelligence Phase 1-2 + Adapters + MCP | Relevance Gate + Consistency Phase 1-2 + Inter-Repo Messenger + Claude Code / Codex / Gemini CLI / Cursor / raw-api adapters + MCP server (read tools) | engram-cli installable via pip; all P0 CLI commands pass E2E |
| **M4.5** — Benchmark infrastructure | `benchmarks/BENCHMARKS.md` + consistency_test + scope_isolation_test + docs/HISTORY.md | Results reproducible from committed scripts |
| **M4.6** — 越用越好用 12 周主线(v0.2.1 + 6 wisdom curves + Evolve seeds) | Friction-zero entry + usage event bus + 6 SPEC-AMEND + LOCOMO/LongMemEval baseline + RRF/rerank + Consistency Phase 3/4 + Evolve Engine MVP | 6 wisdom curves render in `engram wisdom report`; LOCOMO public score table in README; one workflow autolearns 10 rounds with monotone improvement. See `docs/superpowers/specs/2026-04-25-越用越好用-12周主线.md` for the week-by-week plan |
| **M5** — Workflow + Autolearn | Workflow asset full + Autolearn Darwin ratchet + phase gate | Single workflow autolearns 10 rounds with monotone metric improvement |
| **M6** — KB + Inbox + Consistency Phase 3-4 | Knowledge Base compile + Inbox full + semantic + execution consistency phases | Cross-repo bug-report → acknowledge → resolve cycle works; KB `_compiled.md` auto-stales |
| **M7** — Web UI P0 | engram-web 6 P0 pages (Dashboard, Memory Detail, Workflow Detail, KB Article, Inbox, Context Preview) | `engram web serve` → click through 6 pages → no 500s; WCAG AA checks pass |
| **M8** — Evolve + Team full + TS SDK + remaining Web UI + migrate suite | Evolve Engine, Pool propagation notify+pinned, Wisdom dashboard, TypeScript SDK, remaining 5 Web UI pages, 6 additional migrate sources, Playbook command family | Complete P1 scope from DESIGN §13.2 |

After M8, work shifts to P2 items from DESIGN §13.3: multi-machine sync daemon, local small-model reranker, Obsidian plugin, IDE deep integration, multilingual embeddings. None of these require a SPEC change. They are listed to avoid duplicate design work when contributors propose them, not as scheduled milestones.

---

## 3. Tasks

### M1 — SPEC + DESIGN freeze

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-01 | Write SPEC v0.2 all 14 chapters | done | | | 14 chapters on main |
| T-02 | Write DESIGN v0.2 all 14 chapters | done | | | §0–§13 on main |
| T-03 | Set up docs/glossary.md + docs/superpowers/plans/ | done | | | |
| T-04 | Archive v0.1 to docs/archive/v0.1/ | done | | | |
| T-05 | Build GitHub Pages landing site (EN + ZH) | done | | | docs/index.html live |
| T-06 | Build Web UI mockup 11 pages (EN + ZH) | done | | | docs/design/ static pages |
| T-07 | External review of SPEC + DESIGN — 5+ readers | todo | | T-01, T-02 | Open GitHub Discussion, solicit reviewers; aggregate feedback into issues |
| T-08 | Resolve all open review issues from T-07 | todo | | T-07 | Each issue gets a resolution comment before closing |
| T-09 | Tag v0.2.0-pre after review issues resolved | todo | | T-08 | Triggers M2 implementation work |

---

### M2 — CLI core

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-10 | cli/ scaffold: pyproject.toml + click integration + package skeleton | done | | T-09 | Entry point `engram`; version from pyproject; `pip install -e "cli[dev]"` works. T-09 gate deferred per path B (M1 external review in parallel with M2 scaffold) |
| T-11 | `engram/core/paths.py` — project root detection + ENGRAM_DIR support | done | | T-10 | `find_project_root` walks up from cwd looking for `.memory/`; `ENGRAM_DIR` env var short-circuits; also exposes `user_root`, `memory_dir`, `engram_dir`. 100% unit coverage |
| T-12 | `engram/core/frontmatter.py` — YAML parse + validation per SPEC §4.1 | done | | T-10 | Typed `MemoryFrontmatter` + `Confidence` dataclasses (frozen+slots); 3 enums; strict validation on required / enum / scope-conditional (org/team/pool/subscribed_at) / subtype-specific (feedback→enforcement, workflow_ptr→workflow_ref, agent→source) / confidence block. Unknown fields preserved in `extra` per SPEC §4.1 (not raised on — SPEC wins over the earlier task-note wording). 39 unit tests, 96% line coverage |
| T-13 | `engram/core/fs.py` — atomic writes + locks + symlinks | done | | T-10 | `write_atomic(path, content)` tempfile+fsync+os.replace; `acquire_lock(path)` fcntl.flock context manager with shared/exclusive mode; `atomic_symlink(target, link)` swap via sibling tmp + rename. POSIX only (macOS+Linux). 19 unit tests incl. thread serialization, 93% coverage |
| T-14 | `engram/core/graph_db.py` — SQLite schema from DESIGN §3.2 + WAL mode + migrations | done | | T-10 | `open_graph_db(path)` ctx mgr applies PRAGMA journal_mode=WAL / synchronous=NORMAL / foreign_keys=ON. All 7 DESIGN §3.2 tables (assets, references_, subscriptions, inbox_messages, consistency_proposals, usage_events, schema_version) + 5 indexes created via forward-only migration runner keyed by SCHEMA_VERSION. AssetRow dataclass + insert_asset / get_asset / list_asset_ids helpers (other tables reserved for their consuming tasks). 19 unit tests 98% coverage. Note: original task row said "assets, references, scopes, journal" — that was imprecise wording; DESIGN §3.2 is authoritative, no `scopes` / `journal` tables exist (journal is JSONL on disk per §3.4) |
| T-15 | `engram/core/journal.py` — append-only JSONL helpers | done | | T-10 | `append_event(path, event)` with fcntl.flock (50×20 concurrent writers round-trip without loss or corruption); `read_events(path)` generator that skips blank lines, rejects non-object events, and tags parse errors with line numbers. 16 unit tests, 100% coverage |
| T-16 | `engram/cli.py` — click main dispatcher + global flags | done | | T-10 | Root group wires `--dir PATH` / `--format {text,json}` / `--quiet -q` / `--debug`. Typed `GlobalConfig` (frozen dataclass) stored on `ctx.obj`. `resolve_project_root()` honors DESIGN §9.3 resolution order (--dir > ENGRAM_DIR > cwd walk-up). Logging level set from flags (debug>quiet>info). 21 unit tests, 98% coverage |
| T-17 | `engram init` — interactive + non-interactive modes | done | | T-11, T-13 | `engram init` + pure `init_project()` create `.memory/{local,pools,workflows,kb}/` + `.engram/version=0.2` + SPEC §7.2-structured `MEMORY.md` skeleton + `pools.toml` stub. `--name` overrides directory basename; `--no-adapter` reserved no-op (full adapter wiring in T-55); `--force` re-writes skeleton without touching user content under local/workflows/kb. 19 unit + E2E click tests, 100% coverage on the command. Seeds directory population deferred — seeds/ still just placeholders in repo |
| T-18 | `engram version` + `engram config get/set` | done | | T-16 | `version` prints CLI semver + store schema + Python + platform (text/json). `config get/set/list` operates on `~/.engram/config.toml` via tomli + tomli-w; dotted keys address nested TOML tables; values auto-coerced (true / 42 / 3.14 / str); writes atomic via write_atomic; missing keys raise ConfigKeyError. 40 unit tests, 97% coverage on new code |
| T-19 | `engram memory add / list / read / update / archive / search` | done | | T-11, T-12, T-13, T-14 | All 6 subcommands working. add: flag-driven, enforces SPEC §4.1 subtype-specific fields via frontmatter round-trip; --body accepts `-` for stdin; --force overwrites. list: text table + json. read: file text + json frontmatter/body. update: --description / --body / --enforcement / --lifecycle / --tags; bumps `updated` date. archive: moves file to `~/.engram/archive/YYYY/MM/` and flips lifecycle_state. search: pure-Python BM25 over name+description+body, --limit flag, text + json output. **M2 decision**: graph.db at `<project>/.engram/graph.db` (DESIGN §3.2 specifies `~/.engram/graph.db` but that has a schema gap for cross-project uniqueness; M3 revisits). 45 unit tests, 94% coverage on memory.py |
| T-20 | `engram validate` — runs all SPEC §12 rules; JSON + text output; CI-friendly exit codes | done | | T-12, T-14 | M2 subset of SPEC §12: STR (§12.1), FM (§12.2), MEM (§12.3), IDX (§12.6), REF (§12.9). SCO/ENF/POOL/INBOX/WF/KB/CONS families land with their consuming milestones. Text + JSON output per §12.13; exit codes 0 clean / 1 warnings / 2 errors (note: original task row had the codes flipped — SPEC §12.13 is authoritative). 35 unit tests, 93% coverage on validator |
| T-21 | `engram review` — aggregated health summary | done | | T-14, T-20 | Wraps run_validate + graph.db asset counts. Typed `Review` dataclass (total_assets, by_subtype, by_lifecycle, by_severity, by_category, issues). text: sections Assets + Validation issues grouped by severity + category. json: nested {assets, validation} payload. Always exits 0 (informational, not CI gate). 11 unit tests, 100% coverage |
| T-22 | `engram status` — project + scope summary | done | | T-11, T-14 | Reads `.engram/version` + `.memory/pools.toml` + `.engram/graph.db`. Typed `Status` dataclass (project_root, initialized, store_version, total_assets, by_subtype, by_lifecycle, pool_subscriptions). Handles un-inited project (prints "run `engram init`"); tolerates malformed pools.toml. text + json output; always exit 0. 10 unit tests, 94% coverage |
| T-23 | Unit tests for all core modules (pytest + 80% coverage) | done | | T-11, T-12, T-13, T-14, T-15 | Achieved through TDD-alongside each preceding task: paths 100% / frontmatter 96% / fs 93% / graph_db 98% / journal 100%. Each new module shipped with its full test suite; T-23 flips to done as a milestone checkpoint rather than a separate work item |
| T-24 | E2E test: empty project → init → add 10 memories → review/validate green | done | | T-17, T-19, T-20, T-21 | `tests/e2e/test_m2_smoke.py` exercises the full M2 flow: init → add×10 (5 subtypes: user/feedback/project/reference/agent) → list → search → validate (errors==0) → review (10 assets, 5×2 by subtype) → status + second smoke for update + archive roundtrip. Also subprocess-level `engram --version` smoke. "Green" defined as `errors==0`; W-MEM-002 warnings on agents are expected (confidence flags come in M2 polish or M5) |

---

### M3 — Scope + Pool + Migrate

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-30 | `engram/pool/` module — subscribe / unsubscribe / list per SPEC §8 / §9 | done | | T-13, T-14 | `commands/pool.py` with subscribe/unsubscribe/list. Writes `[subscribe.<name>]` to pools.toml per SPEC §9.2 (fixed T-17 init stub which used wrong `[[subscription]]` schema; T-22 status reader updated accordingly). Creates `.memory/pools/<name>` symlink via `atomic_symlink`. Strict: errors if pool not at `~/.engram/pools/<name>/`. --at (org/team/user/project), --mode (auto-sync/notify/pinned), --revision (required with pinned), --force. 15 unit tests, 306 total passing |
| T-31 | `engram/pool/propagation.py` — auto-sync mode only | done | | T-30 | Symlink target resolution in commands/pool.py: auto-sync/notify → `rev/current` (falls back to pool root if no rev/); pinned → `rev/<revision>/` (must exist). `engram pool sync [name | --all]` refreshes `last_synced_rev` and appends `propagation_completed` events to `~/.engram/journal/propagation.jsonl` per SPEC §9.4. Pinned subscriptions skipped. Subscribe now auto-records last_synced_rev from current rev. 13 new unit tests, 319 total passing |
| T-32 | `engram/pool/git_sync.py` — git-based pool sync | done | | T-30 | `engram pool pull [<name> | --all]` runs `git pull --ff-only` via subprocess; reports added/modified/removed file counts from `git diff --name-status` between before/after HEAD. Refactored pool code into `engram/pool/{subscriptions,propagation,git_sync,commands}.py` per DESIGN §4.2 layout. 9 new unit tests (real git repos, skip if git missing), 328 total passing |
| T-33 | `engram/team/` + `engram/org/` — join / sync / publish / status | done | | T-14, T-30 | `engram/core/git.py` extracted (run_git / head_sha / diff_name_status / pull_ff / clone / commit_all / push / status_porcelain) — shared by pool propagation. `engram/scope/{git_ops,factory}.py` factor the identical team/org behaviour; `engram/team/__init__.py` + `engram/org/__init__.py` pick kind and export click group. Commands: join `<name> <url>`, sync `[<name> | --all]`, publish `<name> --message`, status `<name>`, list. 32 parametrized tests (real git), 360 total passing |
| T-34 | `engram/migrate/v0_1.py` — SPEC §13.4 contract; dry-run + live + rollback | done | | T-12, T-13 | `engram/migrate/{__init__, commands, v0_1}.py` multi-file per DESIGN §4.2. `engram migrate --from=v0.1` with --dry-run / --rollback. Creates `.memory.pre-v0.2.backup/` before any write; moves flat `*.md` into `local/`; injects `scope: project`; adds `enforcement: default` on feedback; adds zero-state `confidence` on agent (SPEC §13.4 says `{}` but parser demands sub-fields — zero block per §13.7 "additive default" rule). Unknown fields preserved; MEMORY.md regenerated with migrated assets indexed (Identity / Always-on rules / Topics sections populated by type); migration event journaled to `~/.engram/journal/migration.jsonl`; idempotent re-run. 26 unit tests + CLI smoke, 386 total passing, 94% coverage |
| T-35 | E2E: v0.1 store migration with real 20-memory sample | done | | T-34 | `tests/fixtures/v0.1_store/` — 20 generic-example assets (3 user / 5 feedback / 5 project / 4 reference / 3 agent) + v0.1 `MEMORY.md` + 2 custom fm fields (`priority`, `origin_tool`) + unicode body. `tests/e2e/test_m3_migration_e2e.py` — 14 tests asserting: (a) dry-run is byte-preserving, (b) every body byte-identical post-migration, (c) every v0.1 fm key preserved, (d) `scope: project` / `enforcement: default` / zero-state `confidence` injected where required, (e) backup mirrors original byte-for-byte, (f) migration journal records 20 assets, (g) migrated store validates with 0 errors, (h) rollback restores byte-for-byte, (i) re-run is no-op. Also fixed `plan_migration` to skip `MEMORY.md` (was reporting 21 moves while live migrated 20). 14 new tests, 400 total passing |
| T-36 | Update `engram init` to accept `--subscribe=<pool>` and `--org` / `--team` | done | | T-17, T-30, T-33 | `--subscribe <pool>` (repeatable) writes `[subscribe.<pool>]` to pools.toml + creates `.memory/pools/<pool>` symlink. `--org <name>` / `--team <name>` assert the scope is already joined at `~/.engram/<kind>/<name>/.git` (actionable error pointing at `engram <kind> join` if not). Pre-flight validation fails before the scaffold is written so misuse leaves no half-initialized project. Extracted `engram/pool/actions.py::subscribe_to_pool` as the canonical subscribe function; `engram pool subscribe` now delegates to it so init and the pool subcommand share one code path. 11 new unit tests, 411 total passing |
| T-37 | `pools.toml` schema validation in `engram validate` | done | | T-20, T-30 | New `engram/commands/validate_pool.py` adds POOL-family checks. SPEC §12.10 codes implemented: E-POOL-001 (pinned+no revision), E-POOL-002 (subscribed pool missing at `~/.engram/pools/<name>/`), E-POOL-003 (dangling rev/current for auto-sync/notify), W-POOL-002 (pool missing `.engram-pool.toml`). New codes (deviations documented): E-POOL-000 (malformed pools.toml as Issue, not crash), E-POOL-004 (subscribed_at enum), E-POOL-005 (propagation_mode enum), E-POOL-006 (pinned_revision with non-pinned mode), E-POOL-007 (pinned_revision points at missing rev dir). Deferred: W-POOL-001 (needs propagation engine), W-POOL-003 (needs pool manifest publisher-scope). 14 new tests, 425 total passing |
| T-38 | Scope-aware relevance ranking in `engram memory search` | done | | T-19, T-30, T-33 | `engram/commands/memory.py` exports `SCOPE_WEIGHTS` (project=1.5 / user=1.2 / team=1.0 / org=0.8 / pool=1.0 default) per DESIGN §5.1 Stage 6 and `ENFORCEMENT_WEIGHTS` (mandatory=2.0 / default=1.0 / hint=0.5). `apply_scope_weighting(ranked, meta)` folds both multipliers into the BM25 raw score; `scope=pool` assets project onto their `subscribed_at` level. Unknown enum values degrade to a neutral 1.0 rather than crashing. `engram memory search` now returns a JSON payload with `raw_score`, `score`, `scope`, `enforcement` per hit and text output tags each line `[scope/enforcement]`. Rationale for the M3 multiplier approach (vs M4 Relevance Gate's Stage-1 mandatory bypass) is documented inline. 11 new tests, 436 total passing |
| T-39 | Tests for scope conflict resolution per SPEC §8.4 decision tree | done | | T-30, T-33, T-38 | New `engram/core/scope_conflict.py` exposes pure `resolve_conflict(candidates) -> Resolution` encoding all five §8.4 rules (enforcement absolute → hierarchy specificity → native-before-pool → LLM-arbitrates → same-pool internal = raise). `ConflictCandidate`, `Resolution`, `PoolInternalConflict` public. 20 test scenarios in `tests/unit/cli/test_scope_conflict.py` (exceeds 15+ minimum): edge cases, all four §8.4 worked examples, rule 1 override of rule 2, pool at every level vs native, rule 4 arbitration at each enforcement level, rule 5 same-pool. Function is side-effect-free — M4 Relevance Gate (T-40) and `engram review` (later) both import it. 20 new tests, 456 total passing, ruff + mypy clean |

---

### M4 — Intelligence Phase 1-2 + Adapters + MCP

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-40 | `engram/relevance/gate.py` — DESIGN §5.1 7-stage pipeline | done | | T-14, T-42, T-43 | Pure function `run_relevance_gate(RelevanceRequest) -> RelevanceResult`. Six active stages: mandatory bypass (Stage 1) → BM25 recall (Stage 2/T-42) → vector recall (Stage 3, T-41 placeholder, no-op pass-through) → temporal boost (Stage 4/T-43) → scope + enforcement weighting (Stage 5, reads from `relevance/weights.py`) → greedy budget pack by score-per-token (Stage 6). Zero-match docs are dropped; mandatory assets are kept separate from the ranked list. Recency decay + temporal multiplier both gated on presence of a temporal phrase — old curated rules don't get decayed out when the query has no "yesterday"/"last week" intent. 11 new tests |
| T-41 | `engram/relevance/embedder.py` — bge-reranker-v2-m3 local default + config for cloud providers | done | | T-40 | [done 2026-07-04, superseded layout: shipped as `engram/relevance/semantic/{base,config,factory,local,scoring}.py` (retrieval-quality spec §4.1), not a single embedder.py. Lazy fastembed load, BM25 fallback, `engram[ml]` extra. Default models selected by measured CI fly-off: `jinaai/jina-embeddings-v2-base-zh` + `BAAI/bge-reranker-base` (bge-m3 family is not fastembed-native). Remote/cloud providers = retrieval spec §5 step 5, still open] |
| T-42 | `engram/relevance/bm25.py` + stop word list | done | | — | New module. `STOP_WORDS` frozenset(32) + `MIN_TOKEN_LENGTH=3` token filter per DESIGN §17. `tokenize()` lowercases, splits non-alnum, drops stop words + short tokens. Okapi-BM25 k1=1.5 b=0.75 (MemPalace baseline); zero-score docs dropped rather than appended with 0. `engram.commands.memory` re-exports `bm25_scores` for backward compat (old tests pass unchanged). 16 new tests |
| T-43 | `engram/relevance/temporal.py` — "N weeks ago" parsing + date boost | done | | — | New module. `parse_temporal_hint(query, now)` recognizes today/yesterday/last week/last month/N {days,weeks,months} ago; returns the earliest-matching reference date or None. `temporal_distance_multiplier(candidate, reference)` in `[0.6, 1.0]`; linear decay across a 30-day window (0 days → 0.6 = 40% distance reduction, ≥30 days → 1.0). Months normalized to 30 days for deterministic arithmetic (calendar-aware is M5+). 18 new tests |
| T-44 | Scope + enforcement weighting + recency decay in Relevance Gate | todo | | T-41, T-42, T-43 | `confidence_score` from DESIGN §9 feeds recency decay |
| T-45 | Relevance cache — LRU per DESIGN §3.3 | done | | T-40 | `engram/relevance/cache.py`. `RelevanceCache` class with ordered-dict LRU + per-entry timestamp TTL. `cache_key(request)` SHA256s (query, budget, now, sorted asset id+scope+enforcement+subscribed_at+updated+size_bytes). Defaults TTL=300s (DESIGN §3.3) + max_entries=128. Zero TTL = never expire. Expired entries evicted on read. LRU touch on hit. Stats API (hits/misses/size/max). 15 new tests |
| T-46 | `engram/consistency/engine.py` — 4-phase dispatcher | done | | T-14 | `engram/consistency/` multi-file per DESIGN §4.2: `engine.py` dispatcher + `types.py` (ConflictClass enum 7 classes, ConflictReport, Resolution, ResolutionKind, ConsistencyReport) + `phase1_static.py` (wraps validate, maps E-IDX-001/E-REF-001/003 → REFERENCE_ROT) + `phase2_semantic.py` (body-hash duplicates → FACTUAL; name-opposite detection via OPPOSITES pair list → RULE) + `phase3_references.py` / `phase4_staleness.py` explicit stubs with rationale + `evaluator.py` rule-based deterministic grader per productization-plan §3 (GAN pattern: rejects ARCHIVE on team/org scope per SPEC §8.3, SUPERSEDE/MERGE missing related target, UPDATE targeting wrong asset). `run_consistency_scan(store_root) -> ConsistencyReport` returns phase_counts + evaluator_rejected count. 14 new tests |
| T-47 | `engram/consistency/phase1_static.py` — SPEC §12 error detection at write time | todo | | T-12, T-46 | 7 conflict classes; returns structured ConflictReport list |
| T-48 | `engram/consistency/phase2_semantic.py` — DBSCAN clustering + 6 cluster rules | todo | | T-41, T-46 | Clusters by embedding; detects factual-conflict and topic-divergence |
| T-49 | `engram/consistency/resolve.py` — 6 action implementations | done | | T-47, T-48 | `engram/consistency/resolve.py`: `apply_resolution(store_root, Resolution, *, consent=False) -> ApplyResult`. Default dry-run per SPEC §1.2 principle 4 — `consent=True` required to touch disk. Six actions: ARCHIVE (move to `~/.engram/archive/<YYYY-MM>/`), DISMISS (no file change, journal event only), ESCALATE (write `~/.engram/escalations/<ts>-<slug>.md`), SUPERSEDE (inject `supersedes:` to target + archive superseded), MERGE (append source body to target + archive source), UPDATE (write `.proposed.md` sibling — never auto-patch). Every applied action appends a `consistency-resolve` event to `~/.engram/journal/consistency.jsonl` for auditability. 10 new tests |
| T-50 | `engram/inbox/` — SPEC §10 Inter-Repo Messenger + dedup + rate limit | done | | T-14, T-15 | `engram/inbox/` multi-file (identity / messenger / lifecycle / list_) + `engram/commands/inbox.py` CLI. Repo-id resolution: `[project] repo_id` > git remote SHA-256 prefix > path hash (SPEC §10.6). Send writes to `~/.engram/inbox/<recipient>/pending/<ts>-from-<sender>-<topic>.md` per §10.2. 3-way dedup: `dedup_key` > sorted `related_code_refs` hash > `from+first-line` fallback; duplicates append paragraph + bump `duplicate_count` + emit `message_duplicated` event. Rate limit per SPEC §10.5 defaults (**20 pending / 50 per 24h**; TASKS' "10/day" overridden per authority chain). Lifecycle: acknowledge/resolve/reject move file, update frontmatter, journal events, refuse terminal-state transitions (§10.4 one-way). `resolve` requires non-empty note; `reject` requires non-empty reason. `list_messages` sorts by severity→intent→deadline→created (§10.3). CLI: `engram inbox {send,list,acknowledge,resolve,reject}`. 21 new tests |
| T-51 | `engram/mcp/server.py` — stateless MCP server (stdio + SSE transports) | done (stdio) | | T-14, T-40 | `engram/mcp/server.py` stateless JSON-RPC 2.0 over line-delimited stdio. Protocol version 2024-11-05. Methods: `initialize` / `tools/list` / `tools/call` + notification ack. Pure `dispatch(payload, ctx) -> response` + thin `serve_stdio` wrapper. Zero non-essential deps (implemented the wire protocol directly vs pulling the MCP SDK). `engram mcp serve` CLI command. SSE transport deferred. 13 new tests (handshake / tools enumeration / tool calls with real store / error envelopes / stdio round-trip) |
| T-52 | `engram/mcp/tools.py` — JSON-Schema tools (read + inbox) | done (read subset) | | T-51 | `engram/mcp/tools.py` exposes 3 read tools with full JSON-Schema `inputSchema`: `engram_memory_search` (BM25 + scope/enforcement weighting, paginated), `engram_memory_read` (asset id → frontmatter + body), `engram_context_pack` (Relevance Gate pass-through, budgeted). Inbox tools (`engram_inbox_list` / `engram_inbox_send`) ship with T-50 once Inter-Repo Messenger lands. `docs/adapter-guides/MCP-CLIENTS.md` covers Claude Desktop / Claude Code CLI / Opencode / Codex / Zed / Cursor / VS Code (Continue.dev / Cline / Copilot) setup snippets |
| T-53 | `adapters/claude-code/` + hooks: `engram_stop.sh` + `engram_precompact.sh` | done | | T-40 | `adapters/claude-code/hooks/engram_stop.sh` + `engram_precompact.sh` (both <500ms best-effort per DESIGN §20; degrade silently on failure) + `adapters/claude-code/README.md` install instructions. Marker-bounded CLAUDE.md generation via `engram adapter install claude-code` |
| T-54 | `adapters/codex/` + `adapters/gemini-cli/` + `adapters/cursor/` + `adapters/raw-api/` | done | | T-53 | 5 adapter specs total in `engram/adapters/registry.py`: claude-code → CLAUDE.md, codex → AGENTS.md (shared w/ Opencode), gemini-cli → GEMINI.md, cursor → `.cursor/rules/engram.mdc` (with MDC frontmatter), raw-api → ENGRAM_PROMPT.md. All share the same `_COMMON_BODY` template (memory system overview, enforcement semantics, tool + write surfaces, rules of engagement). Cursor variant wraps body with `alwaysApply: true` MDC frontmatter |
| T-55 | `engram adapter <tool>` CLI — generate + regenerate with marker-bounded update | done | | T-53, T-54 | `engram/adapters/renderer.py::apply_managed_block` — tolerant of 3 shapes: empty file → write block; existing file no markers → prepend; existing with markers → replace between outermost BEGIN/END (handles malformed duplicates by collapsing to one region). CLI subcommands: `engram adapter list` / `install <name>` / `refresh [<name>]` (`refresh` without arg touches every installed adapter). User content outside markers preserved verbatim on refresh. 17 new tests (7 renderer + 10 CLI incl. hook file presence assertion) |
| T-56 | `engram context pack` — DESIGN §6.3 output format | done | | T-40 | `engram/commands/context.py` — `engram context pack --task=<text> [--budget=<tokens>] [--format=prompt\|json\|markdown]`. Loads project memories from graph.db, drives Relevance Gate, renders 3 formats: `prompt` (mandatory + ranked sections, stdout-pipeable into LLMs), `json` (structured for MCP/SDK), `markdown` (human preview showing bm25 × scope × enforcement breakdown). Mandatory assets appear first per DESIGN §5.1 Stage 1; ranked tail respects token budget. 7 new tests |
| T-57 | E2E: full P0 CLI parity test | done | | T-19, T-20, T-22, T-30, T-50, T-51, T-55 | `tests/e2e/test_m4_p0_parity.py` — 10 journeys covering init / memory CRUD+quick / validate / review / status / context pack / conformance / adapter / inbox send-ack-resolve-reject / mcp serve+install / migrate / pool subscribe-list-unsubscribe / observe+observer status / distill+propose review / doctor / config / version / wisdom. Expanding coverage surfaced + fixed a real bug: `distill`/`propose` ignored the global `--dir` flag (called `find_project_root()` directly) and crashed with a `ProjectNotFoundError` traceback on no-project; now route through `cfg.resolve_project_root()`, which raises a clean ClickException ("run `engram init`") for every command. |

---

### M4.5 — Benchmark infrastructure

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-58 | `benchmarks/BENCHMARKS.md` — template (MemPalace discipline: baseline before change, delta tracked) | todo | | T-57 | Includes reproducibility instructions; CI runs only on release tags |
| T-59 | `benchmarks/consistency_test/` — 50 synthetic samples × 7 conflict classes | todo | | T-47, T-48 | 7–8 samples per class; each is a pair of assets + expected ConflictReport |
| T-60 | `benchmarks/scope_isolation_test/` — 30 scope scenarios | todo | | T-38, T-39 | Covers mandatory/default/hint interactions + pool subscribed_at levels |
| T-61 | `docs/HISTORY.md` — corrections log starter (one entry per benchmark run) | todo | | T-58 | Format: date, metric name, before, after, cause |
| T-62 | CI hook: benchmarks run on release tag only (not every commit) | todo | | T-58, T-59, T-60 | GitHub Actions job triggered by `v*` tag; results appended to HISTORY.md |

---

### M4.6 — 越用越好用 12 周主线 sprint

**Authoritative spec**: `docs/superpowers/specs/2026-04-25-越用越好用-12周主线.md`. The sprint runs in 12 weekly nodes; T-IDs below cluster by week.

#### Week 1 — friction-zero entry (降 C3 用户写入摩擦)

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-160 | `engram memory quick "<body>"` one-line command (issue #2) | done | | T-19 | name/description auto-derived from body (first line ≤80 chars / first 150 chars); `--type` defaults to `project`; `--scope` defaults to `project`; collisions get `-1/-2/...` suffix; auto-derived assets must validate clean [reconciled 2026-06-14: engram memory quick shipped.]|
| T-161 | `engram init --adopt` default for existing `.memory/` (issue #1) | done | | T-17 | Detects SPEC-compliant `.memory/`; skips MEMORY.md write; scans `local/`/`workflows/`/`kb/` for valid frontmatter and registers to graph.db; invalid files become warnings, not errors [reconciled 2026-06-14: engram init --adopt shipped.]|
| T-162 | `engram doctor` health check + executable repair hints | done | | T-20, T-21 | `engram/doctor/` multi-file (types + 5 checks: layout / graph_db / index / pools / mandatory_budget) + `engram/commands/doctor.py` CLI. Every issue carries `code` (DOC-LAYOUT-* / DOC-GRAPH-* / DOC-INDEX-* / DOC-POOL-* / DOC-MAND-*) + severity + message + `fix_command` (runnable shell). Confidence anomalies deferred until T-170 usage bus lands. 12 unit tests, 668 total passing |
| T-163 | `engram mcp install --target=<client>` writes MCP config | done | | T-51 | `engram/mcp/install.py` registry of 10 targets with two action modes: **write** (claude-desktop / cursor / zed / gemini-cli — JSON deep-merge into stable config files) + **paste** (claude-code / codex / opencode / vscode-{continue,cline,copilot} — snippet printed for manual install when location varies). Idempotent (re-install does not duplicate `engram` entry). `--list` enumerates targets. `--dry-run` prints planned change without writing. 19 unit tests, 687 total [2026-07-29: +gemini-cli (write mode, ~/.gemini/settings.json `mcpServers` — same shape as cursor, documented user-level path). The write branch was a hardcoded {claude-desktop, cursor, zed} set that RuntimeErrored on any target someone forgot to add there; replaced with a registry `servers_key` field, which also folded zed's duplicate merger and a dead snippet special-case into the shared one. +4 tests, 1486 total] |

#### Week 2 — usage event bus (整个学习神经系统的脊柱)

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-170 | `engram/usage/` module — append-only `~/.engram/journal/usage.jsonl` | done | | T-15 | `engram/usage/` multi-file (DESIGN §4.2): types (UsageEvent + 3 enums + 8 EvidenceKind values) / trust_weights (DEFAULT_TRUST_WEIGHTS authoritative table per issue #9 + EVIDENCE_VERSION) / appender (typed wrapper around journal.append_event) / reader (filter by asset_uri/task_hash/event_type/actor_type/evidence_kind) / recompute (derive_confidence_cache with co_assets attribution: weight / N per asset). 14 unit tests, 701 total |
| T-171 | Wire all write paths into usage bus | partial | | T-170 | `context.py` ✓ emits `loaded_only` per included asset with `co_assets` populated; `consistency/resolve.py` ✓ DISMISS emits `false_positive_dismissed`; `validate.py` ⏳ deferred to T-184 (mandatory directive) so emission happens at meaningful task boundaries instead of on every validate run. 3 wire-in integration tests, 711 total |
| T-172 | trust_weight authoritative table → SPEC §11.4 | done | | T-170 | Draft amend `docs/superpowers/specs/2026-04-25-spec-amend-v0.2.1-usage-evidence.md` covers schema + 8 trust_weight defaults + co_assets attribution + DESIGN §5.1 confidence_multiplier + migration path. Final SPEC.md / DESIGN.md edit lands in T-185 v0.2.1 PR |
| T-173 | Auto-derive task_hash from git context | done | | T-170 | `engram/usage/task_hash.py::derive_task_hash` 4-level priority: explicit > ENGRAM_TASK_HASH env > git HEAD+branch SHA-256 prefix > 15-min time-window bucket (`tw-<hex>`). CLI / MCP / context.py never require user-supplied task_hash. 7 unit tests |

#### Week 3-4 — v0.2.1 SPEC-AMEND PR bundle (6 issues, one migration)

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-180 | graph.db canonical URI (issue #4) | partial | | T-14, T-161 | `engram/core/uri.py`: ✓ CanonicalURI dataclass + build_canonical_uri + parse_canonical_uri + resolve_store_root_id (reuses inbox SPEC §10.6 three-tier resolution: explicit config > git remote SHA > path hash). 11 unit tests. ⏳ graph.db schema migration (add `canonical_uri` column + backfill + change PK) deferred to T-186 v0.2.1 migrate so v0.2 → v0.2.1 is one atomic step. URI tool ready for use by Evolve Engine + cross-machine wisdom now |
| T-181 | MEMORY.md reachability vs directly-listed (issue #5) | todo | | T-20 | SPEC §7/§11/§12 amend: every asset reachable from L1 within 2 hops; new frontmatter fields `primary_topic` (required) + `tags` (optional); conformance INV-I1 split → reachability check + INV-I3 no-duplicate-primary |
| T-182 | ambiguous_conflict protocol (issue #6) | todo | | T-39 | SPEC §8.4 rule 4 → `ambiguous_conflict` (no winner); optional `[source_priority]` table in pools.toml restores determinism; LLM no longer in protocol-level decision; gate.py emits ambiguous flag |
| T-183 | pool notify mode → accepted_revision / available_revision (issue #7) | todo | | T-31 | New schema fields in pools.toml; new commands `engram pool accept <name> [--rev=]` / `engram pool diff <name>`; legacy `last_synced_rev` retained as display-only |
| T-184 | mandatory `directive` field + Stage 1 directive bypass (issue #8) | todo | | T-40 | SPEC §4.3 amend: mandatory feedback assets MUST have `directive` (≤200 chars); Relevance Gate Stage 1 bypass uses `directive` only; full body loaded on demand or via `--include-mandatory-bodies` |
| T-185 | confidence as derived cache + usage bus integration (issue #9) | todo | | T-170 | SPEC §4.8 frontmatter `confidence` re-defined: `validated_score` / `contradicted_score` / `exposure_count` / `last_validated` / `evidence_version`; tools never write frontmatter directly, only append to usage.jsonl; `engram graph rebuild --recompute-confidence` recomputes cache |
| T-186 | `engram migrate --from=v0.2 --to=v0.2.1` | todo | | T-180~T-185 | Backup → write `primary_topic` (default to current topic sub-index slug or `_unsorted`) → write `directive` (default to description / first sentence of body) → migrate `validated_count`/`contradicted_count` to `validated_score`/`contradicted_score` (assume trust_weight=0.5 per legacy count) → init `accepted_revision`/`available_revision` from `last_synced_rev` |

#### Week 5 — LOCOMO + LongMemEval public benchmark (C1 baseline)

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-187 | LOCOMO + LongMemEval wrappers + README scoreboard | done | | T-152 | [2026-07-24: both adapters shipped (`engram/benchmark/{locomo,longmemeval}.py` + dual review: 1 HIGH path-traversal via question_type fixed) and LOCOMO measured — 272 pooled session assets / 1,973 queries: BM25 ALL 0.827/0.898/0.735/0.761, fused 0.723/…/0.599 (long-transcript embedding dilution — chunk-level recall pinned as the fix for long docs; see BENCHMARKS.md). LongMemEval: adapter + oracle-split schema validation (500 q → 940 assets); `_s` haystack measurement pending (needs per-question protocol mode + chunked BM25 for 25k docs). Remaining for done: rerank rows (run in progress), README scoreboard with protocol-difference labeling] [2026-07-25: done — rerank measured on a 600-query stratified sample (seed 20260725, sample fidelity vs the full BM25 run within 0.007): BM25+rerank 0.755/0.844/0.702/0.718, fused+rerank 0.741/0.818/0.694/0.706. Rerank splits by question type (multi-hop MRR +0.112, temporal +0.055, single-hop −0.096, adversarial −0.051) because bge-reranker-base truncates at 512 tokens vs a 3,456-char average session — same 512-token ceiling as the diluted vector, one fix: chunk-level retrieval (new task). README scoreboard section added with the retrieval-stage vs answer-accuracy protocol note. Harness gained `--by-difficulty` / `--sample` / `--seed` (commit fb39cad): the per-category gold-sets are strict subsets of the full one, so scoring them separately was reranking every query twice] |

#### Week 6-7 — Relevance to SOTA (提升 C1)

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-150r | Replace Stage 3 fusion with RRF (G-01) | done | | T-40 | [done 2026-07-04 (`3be2887`..`8907023`): RRF fusion with harmonic-rank base + competition ranking; measured on the committed gold-sets (BM25 0.800/0.670 → fused 0.900/0.781 rel MRR); see benchmarks/BENCHMARKS.md] |
| T-151r | Stage 5.5 cross-encoder rerank (G-02) | done | | T-40, T-150r | [done 2026-07-24: `RelevanceRequest.reranker` + `rerank_top_k` (default 20), block score-envelope reassignment, degradation on crash/bad output; wired into context pack / MCP / web / benchmark. Measured full stack rel **1.000/1.000/0.950/0.963** (was 0.900/1.000/0.781/0.833); floors frozen. Model is `BAAI/bge-reranker-base` (the only fastembed-native commercial-licensed cross-encoder — the row's original bge-reranker-v2-m3 is not fastembed-native; custom-ONNX path stays a config option). CPU/ONNX only; GPU path not needed at this corpus size] |
| T-216 | Context injection hooks (`engram hooks run` / `hooks install`, SessionStart + UserPromptSubmit) | done | | T-215 | [opened 2026-07-29. engram can be read (MCP) and can watch (observer PostToolUse) but nothing pushes memories in front of the model — the user has to remember engram exists. Gated on retrieval quality, which T-215 delivered. Two measured constraints shape it: UserPromptSubmit exit 2 is BLOCKING (rejects and erases the user's prompt) so the path must exit 0 unconditionally; and every hook is a cold process — BM25 130 ms, semantic 1.31 s (model load, not embedding — the persistent cache cannot help), rerank ~12 s — so hooks run the fast path and semantic is opt-in with the cost documented. New `engram/hooks/` package; `engram observer install` becomes a thin alias installing post-tool-use only. Spec: docs/superpowers/specs/2026-07-29-context-injection-hooks-design.md] [2026-07-29 done: `engram/hooks/{translate,inject,install,commands}.py` + two wrapper scripts under adapters/claude-code/hooks/. `engram hooks install` defaults to the two INJECTION events only — post-tool-use records what the user does, so recording stays opt-in. `engram observer install` kept as-is rather than aliased: it still supports 4 paste-mode targets the injection installer does not, so aliasing would have removed function. Extracted `engram/context/loading.py` (load_assets + semantic_signals) so hooks were not the fourth private copy of asset loading; CLI delegates, behavior unchanged. Generalized the observer's settings merge to take an event + optional matcher (SessionStart/UserPromptSubmit take none). 31 unit + 5 e2e tests through the real wrappers, 1512 total] |
| T-218 | Index `description` alongside `body` in the Relevance Gate | done | | T-215 | [found 2026-07-29 while testing T-216: the gate indexes asset bodies only, so the hand-written frontmatter `description` — a human summary, ideal lexical-match material — is invisible to retrieval. A memory described as "throttling abusive clients" cannot be found by that phrase unless the body repeats it. Fixing it changes what BM25 and the vector channel see, so it moves the frozen gold-set floors and must be measured (committed gold-sets + LOCOMO sample) before the defaults change] [2026-07-29 done: `Asset.lexical_text` (curated name + description + body) feeds BM25; body alone still feeds the embedder, the reranker, the rendered pack and the token budget. Committed relevance: BM25 0.670 -> **0.764** MRR, fused 0.781 -> **0.858**, recall@5 to 1.000; calibration unchanged; both floors raised. **Restricted to the lexical channel by measurement**: metadata in the embedder cost LOCOMO MRR 0.727 -> 0.671 (temporal 0.709 -> 0.570) because its generated descriptions all carry a date and embeddings have no IDF to discount corpus-wide text. Also made the benchmark runner share the CLI's hydration — without that the feature was invisible to scoring and would have measured as "no change". Follow-up T-219] |
| T-219 | Measure metadata in the cross-encoder (the unshipped perfect-score variant) | todo | | T-218 | [2026-07-29: feeding `lexical_text` to the reranker as well took the committed relevance set to a perfect 1.000/1.000/1.000/1.000 (vs 0.950/0.963 shipped). Mechanism argues it may be safe where the embedder was not — a cross-encoder attends over the query-doc pair and can ignore irrelevant metadata, while a single embedding must compress everything — but the LOCOMO rerank arm is unmeasured and costs ~6.8 h per configuration. Ship only after that arm runs] |
| T-217 | Resident retrieval service so hooks can reach semantic quality | todo | | T-216 | [opened 2026-07-29 from the T-216 measurements. Semantic injection is 1.31 s per prompt because each hook is a fresh process that reloads a 320 MB ONNX model; the fix is a resident process holding the model (same shape as the observer daemon) with a local socket. Own security surface (a socket answering queries), must be measured against the 400 ms hook deadline before being offered as a default. Filed rather than half-built inside T-216] |
| T-215 | Chunk-level retrieval for long assets (embed + rerank chunks, asset scored by best chunk) | done | | T-187 | [opened 2026-07-25 from the LOCOMO measurement. Both semantic stages hit the same 512-token ceiling on long assets: one embedding vector over a multi-thousand-token transcript dilutes (LOCOMO fused MRR 0.591 vs BM25 0.729), and `bge-reranker-base` truncates at 512 tokens vs a 3,456-char average session, so it re-sorts on the head and loses exact-match questions BM25 had right (single-hop MRR −0.096). Scope: chunk long bodies, embed and rerank per chunk, score the asset by its best chunk (max-pooling), keep short primers on the current single-vector path. Measure on the LOCOMO sample the current numbers came from, and confirm no regression on the committed gold-set floors] [2026-07-26: implementation done (commits f8727ab, 6270fc6) — `chunking.py` + `reranking.py` (ChunkedReranker wraps OUTSIDE the guard, else the 8192-char cap hides the tail from the splitter) + chunk-keyed L1/L2 in scoring.py + 6 validated knobs; gate untouched, 1482 tests. Vector channel measured: fused 0.716/0.838/0.591/0.635 -> 0.832/0.915/0.727/0.758 at the 512-byte default, ahead of BM25 on recall and level on precision — the LOCOMO deficit was the whole-asset embedding, not the channel. Default picked by a 6-point size sweep (384 ties 512 within 0.008, 512 costs 28% fewer chunks). Committed floors reproduce exactly. [2026-07-27: chunked rerank measured (n=300, seed 20260726, shipped defaults) — BM25+rerank 0.840/0.897/0.791/0.798, fused+rerank 0.832/0.903/0.787/0.795, both above BM25 0.816/0.893/0.735/0.754. Rerank is positive in EVERY category now (single-hop -0.096 -> +0.043, adversarial -0.051 -> +0.091): the regressions were the 512-token truncation, not the model. Full default stack leads BM25 on all four metrics. Caveat recorded: vector channel adds little on top of chunked rerank here (within 0.004 MRR of BM25+rerank, ahead only on recall@10). BENCHMARKS/HISTORY/README/website synced] |
| T-214 | Remote semantic backend (`backend = remote`, stdlib urllib) | done | | T-41 | [done 2026-07-24: `relevance/semantic/remote.py` — OpenAI-compatible embeddings + Cohere/Jina/Voyage-shaped rerank, observer ProviderError taxonomy, index-field reassembly. Observer security plumbing (F1 key allowlist / F2 redirect stripping / scheme validation) extracted to `core/provider_http.py` and shared. Config errors raise ValueError and surface (never silent BM25 downgrade); `rrf_k`/rrf-weight/`remote_timeout_seconds` validation + caller plumbing landed with it. Wire-format decision in retrieval spec §12] |
| T-213 | Persistent embedding cache (`~/.engram/cache/embeddings.db`) | done | | T-41 | [done 2026-07-24: content-addressed `(embed_model, sha256(body))` SQLite WAL cache, float32 blobs, 50k-row LRU, full degradation (corrupt file rebuilt, any error = miss); L2 behind the scorer's in-memory L1, so a CLI invocation re-embeds only changed bodies. `embed_cache_enabled` / `embed_cache_max_entries` config; benchmark harness runs cache-off. Location decision recorded in retrieval-quality spec §12] |
| T-188 | `engram wisdom report` ASCII curves (6 metrics) | done | | T-170 | `engram/wisdom/` multi-file (DESIGN §4.2): types (Curve / Sample / WisdomReport) + curves.py (6 per-curve compute_* reading from usage.jsonl) + ascii_render.py (Unicode-block sparkline ▁▂▃▄▅▆▇█). All 6 curves implement empty-data graceful degradation (`insufficient` flag + actionable hint). text + json output formats. C5 / C2 still proxy-form pending T-189 / cross-task clustering. 11 unit tests, 722 total |

#### Week 8 — Consistency 4-phase + auto-merge proposals (提升 C5)

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-47r | Consistency Phase 3 references — full enable | done | | T-46 | Promotes Phase 3 from stub to full reference-graph traversal detecting REFERENCE_ROT [done 2026-06-14: supersedes-graph analysis — dangling/circular/fork detection, frontmatter-only, engram/consistency/phase3_references.py + 8 tests]|
| T-48r | Consistency Phase 4 staleness — full enable | todo | | T-46 | Time decay + DBSCAN topic clustering for topic-divergence detection |
| T-189 | Evaluator auto-proposes MERGE on body-hash similarity ≥ 0.85 | done | | T-46 | Phase 2 already detects body-hash dupes; this surfaces MERGE proposals automatically; user still confirms. [done (17a0cdc): `phase2_semantic.py` `_FUZZY_MERGE_THRESHOLD = 0.85`, 3-word Jaccard shingle → MERGE proposal.] |

#### Week 9-12 (M6) — Evolve Engine (从不退化升级到主动变好)

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-190 | `engram/evolve/` module skeleton | todo | | T-46, T-170 | `Proposal` abstract + 4 concrete kinds (SPLIT / PROMOTE / DEMOTE / FORK); shares evaluator/journal interface with Consistency Engine |
| T-191 | Workflow fork-and-evaluate loop | todo | | T-71, T-72, T-190 | `engram workflow evolve <name> --variants=N --budget=` pulls N variants from `rev/` archive, runs fixtures concurrently, ranks by metrics, top-1 → `rev/proposed`; human review → promote |
| T-192 | Memory promote/demote auto-proposals | todo | | T-185, T-190 | confidence-cache thresholds (e.g., validated_score ≥ 5.0 + zero contradictions over 30 days → suggest hint→default) trigger Evolve proposal; never auto-executes |
| T-193 | `engram autolearn run --duration=Nh` background daemon | todo | | T-190, T-191, T-192 | Karpathy NEVER STOP bounded variant; loops evolve + consistency + wisdom recompute within time window; appends `journal/autolearn.jsonl`; final summary report |
| T-194 | simplicity criterion hard rule | todo | | T-190 | Any evolve proposal that grows asset size > 30% or reference-graph complexity > 20% is auto-rejected by evaluator (autoresearch principle 7) |

#### Auto Session Continuation (T-200 ~ T-212) — engram 自动续接

**Spec frozen 2026-04-26**: `docs/superpowers/specs/2026-04-26-auto-continuation.md`. 三层认知模型(Episodic/Semantic/Procedural)+ 4-tier compactor(mechanical → local LLM → semantic distiller → procedural recognizer)+ Session 作为新增第 4 类资产(SPEC §3.x bump v0.2.1)+ Stage 0 注入(DESIGN §5.1 扩展)+ cross-session task linkage + confidence-driven decay。和 claude-mem 的代差:不绑 SDK / 离线降级 / markdown 主存 / scope 2 轴 / consent 通路。

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-200 | observer 协议 + `engram observe` CLI | done | | T-15 | `engram/observer/` 多文件:queue / protocol / cli。stdin 读 JSON 入 `~/.engram/observe-queue/<session>.jsonl`,fcntl.flock + os.O_APPEND 单 write 原子。p99 < 50 ms,队列满返回 ok=false 不阻塞 hook。永不 import 客户端 SDK。 [reconciled 2026-06-14: observer protocol + engram observe shipped.]|
| T-201 | observer daemon 骨架 | done | | T-200 | `engram/observer/daemon.py` 单例 lockfile (`~/.engram/observer.pid`)。fcntl.flock LOCK_EX\ [reconciled 2026-06-14: observer daemon shipped.]|LOCK_NB,死进程 steal + 接管孤儿队列。watcher 轮询(POSIX 通用,inotify/FSEvents 留待 web UI 复用 T-112)。SIGTERM 优雅关停。 |
| T-202 | Tier 0 mechanical compactor | done | | T-200, T-201 | `engram/observer/tier0.py` 永远跑无 LLM:从 queue jsonl 提取 tool name / file paths / errors / 时间戳 / token,写 `<session>.timeline.jsonl`。每条 ≤ 4 KB(超出 truncate),prompt/stderr 正文 不入 timeline 只入 raw(默认 30 天 TTL,opt-in 保留)。失败模式:不会失败。 [reconciled 2026-06-14: Tier 0 mechanical compactor shipped.]|
| T-203 | Session 资产类型 + SPEC §3.x | done | | T-12, T-202 | SPEC.md 加 §3.x Session 章节 + frontmatter schema(type:session / session_id / client / started_at / ended_at / task_hash / tool_calls / files_touched / outcome / prev_session / next_session / distilled_into / scope:project / enforcement:hint)。`engram/core/frontmatter.py` 加 SESSION 枚举。Session 写到 `.memory/sessions/<YYYY-MM-DD>/sess_<id>.md`。validate 通过 + git diff 可读。 [reconciled 2026-06-14: Session asset type shipped.]|
| T-204 | Tier 1 LLM compactor + 离线降级 | done | | T-202, T-203 | `engram/observer/{providers/{base,ollama,openai_compatible},config,tier1,runners}.py`。Provider 是 `Callable[[str], str]` TypeAlias(plain def/lambda 直接当 provider)。3 种 provider:mechanical(MECHANICAL_MARKER 哨兵)/ ollama(POST /api/generate stream=false)/ openai-compatible(POST /chat/completions,自动追加路径,API key 支持 `$ENV` 展开)。`config.toml [observer.compactor.tier1]` 缺失/解析错误/loader 异常都降级到 mechanical(永不 panic)。Tier 1 失败模式:provider 抛 ProviderError / 返回 marker / 返回空字符串 → Tier 0 mechanical 渲染兜底。`compact_to_session_asset` 写 Session 资产到 `<project>/.memory/sessions/<date>/sess_<id>.md`(有 project_root)或 `~/.engram/sessions/<date>/sess_<id>.md`。`make_tier1_runner` 注入到 ObserverDaemon。55 单测,整库 893。零 SDK 依赖,纯 stdlib urllib。 |
| T-205 | 5 adapter hook 脚本 + `engram observer install` | done | | T-200 | 5 个 hook 脚本 `adapters/<client>/hooks/engram_observe_post_tool_use.sh`(claude-code / codex / cursor / gemini-cli / opencode)+ `engram/observer/translators.py`(Claude Code + Codex hook payload → engram event 映射)+ `engram/observer/install.py`(注册表 + plan + apply,write/paste 两种 action)+ `engram observer install --target=<client>` CLI(claude-code 写 ~/.claude/settings.json PostToolUse,其余 paste)。`engram observe --from=<client>` 增加翻译路径。无 hook 客户端走 raw-api 直接传 engram-format JSON。`--list` / `--dry-run` / 幂等(重装不重复写)。31 单测。 |
| T-206 | Relevance Gate Stage 0 | done | | T-40, T-203 | DESIGN §5.1 加 Stage 0(`select_session_continuations` 纯函数 + 集成进 `run_relevance_gate`):输入 task_hash → 同 hash 最近 ≤ 3 个 session(按 ended_at 倒序,未结束的排后)→ 加入 `RelevanceResult.sessions` + `sessions_tokens`,budget 上限 25%(`stage0_budget_fraction` 可调)。`engram/observer/loader.py` 把磁盘 Session 资产 hydrate 成 `SessionContinuation`。Stage 0 与现有阶段独立,task_hash 缺省时完全无副作用。15 单测。 |
| T-207 | Cross-session task linkage | done | | T-203, T-173 | `engram/observer/linkage.py`:`find_predecessor`(同 hash 最近 ended_at 早于 self.started_at,排除 self_id)/ `set_next_session`(fcntl.flock LOCK_EX + write_atomic 原子重写)/ `link_session_to_predecessor`(同时写 prev + 回填 next,任一失败不抛)。Tier 1 `compact_to_session_asset` 在 `task_hash` 给定时自动调用,`with suppress(Exception)` 守护 —— linkage 失败永远不杀 Tier 1。E2E:跨 2 session 写完任务链完整(`prev_session`/`next_session` 双向)。15 单测。 |
| T-208 | Tier 2 semantic distiller | done | | T-204 | `engram/observer/tier2.py` 5 函数式入口(`load_session_for_distill` / `select_sessions_for_distill` / `build_distill_prompt` / `distill_sessions` / `run_tier2`)。Provider 沿用 T-204 抽象,JSON 数组解析(strip ```json fences,跳过缺字段的 entry,slug 去重,cap 6)。失败链:provider 异常 → empty / 无效 JSON → empty → mechanical fallback。Mechanical fallback 选 ≥2 session 触达过的 file 生成 `recurring-files` 候选,**永不幻觉**(只引用真实 file path)。distilled 文件 Memory 兼容 frontmatter(`type: agent` / `scope: project` / `enforcement: hint` + `source_sessions`),所以 `engram distill promote` 后直接成为合法 Memory 资产。distilled 文件不进 Relevance Gate(目录与 local/ 隔离)。21 单测。 |
| T-209 | distill review/promote/reject | done | | T-208 | `engram/commands/distill.py` `engram distill {review,promote,reject}`。promote 把 `.memory/distilled/<name>.proposed.md` 移到 `.memory/local/<name>.md`,可通过 `--scope` / `--enforcement` 在落盘时 override。反向回写:promote 后扫 sessions/(project + 用户全局)对每个 source session 追加 `distilled_into`(原子 write_atomic + frontmatter 字段保留)。reject 归档到 `~/.engram/archive/distilled/<YYYY-MM>/<name>.<ts>[-reason].md`(SPEC §1.2 6 月最低保留)。`--dry-run` / `--format=json`。LLM 也能 consent —— 跑命令就是显式动作。17 单测。 |
| T-210 | Tier 3 procedural recognizer | done | | T-208 | `engram/observer/tier3.py`(propose_procedures / build_procedure_prompt / run_tier3 + ProcedureProposal 数据类)+ `engram/commands/propose.py` `engram propose review/promote/reject`。LLM JSON 解析与 T-208 同形(strip fences / dedupe slug / cap 4)。Mechanical fallback 按 task_hash 分组,只在"≥ 3 个 session + ≥ 2 完成"时产候选(高 leverage 资产 = 严格门槛,recall 优先于 precision)。promote 把 `proposal.md` 升级为 Workflow scaffold(README.md + spine.toml placeholder + metrics.yaml + fixtures/),reject 整个目录归档到 archive/workflows/。23 单测。 |
| T-211 | Confidence-driven decay + C7/C8 wisdom curves | done | | T-46, T-203 | `engram/observer/decay.py` 纯函数 `compute_effective_ttl_days` + `decide_decay`(SPEC §7.1 公式:base 30d + exposure*3d cap 60d - contradicted*5d - abandoned 14d,floor 7d)。`engram/wisdom/curves.py` 加 C7(continuation hit rate = exposure_count > 0 的 session 比例/天)+ C8(distillation yield = distilled_into 非空的 session 比例/天)。两曲线扫 .memory/sessions/ + ~/.engram/sessions/ 双 root 去重。21 单测。**注**:Consistency Engine Phase 4 跨 session 矛盾扫描留作 T-48r 范围,此处只做 decay + curves。 |
| T-212 | E2E 跨 5 session 验收 | done | | T-200~T-211 | `tests/e2e/test_auto_continuation_e2e.py` 完整流水:5 client(claude-code / codex / cursor / raw-api 离线 / claude-code)→ 同一 task_hash → 5 段 enqueue + Tier 0 + Tier 1 → Stage 0 注入(s5 命中头部)→ Tier 2 蒸馏 → distill promote 反向链回写 distilled_into → wisdom C7/C8 显示 yield > 0。1 E2E 测试,Hermetic(HOME 隔离 + 测试用 stub provider,无网络)。 |

---

### M5 — Workflow + Autolearn

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-70 | `engram/workflow/` module + CLI subcommands: add / run / revise / promote / rollback / list / test | done | | T-13, T-14 | Workflow directory structure per SPEC §6; `add` creates skeleton [reconciled 2026-06-14: engram/workflow/ module + CLI (add/list/read/validate/run/test/history/revise/rollback/deprecate) shipped (SPEC §5).]|
| T-71 | `engram/workflow/runner.py` — spine execution (python / bash / toml) with sandbox | done | | T-70 | `toml` spine is declarative steps; `python` + `bash` run in subprocess; captures stdout/stderr [reconciled 2026-06-14: spine runner for python3/bash/toml in engram/workflow/runner.py; exceptions/timeouts -> failure outcome.]|
| T-72 | `engram/workflow/fixtures.py` — fixture harness | done | | T-70, T-71 | Loads `fixtures/`; runs spine; diffs actual vs expected output [reconciled 2026-06-14: fixture harness + 4 assertion types + outcome.tsv in engram/workflow/fixtures.py.]|
| T-73 | `engram/workflow/rev.py` — rev / current symlink management, git-native | done | | T-70, T-71 | Each revision is a git commit; `current` symlink points to active rev [reconciled 2026-06-14: rev/current copy-on-write + scaffold/snapshot/rollback in engram/workflow/rev.py.]|
| T-74 | `engram/autolearn/engine.py` — Darwin ratchet loop | todo | | T-71, T-72, T-73 | Ratchet: every round is a commit; metric regress → auto-revert; improve → keep |
| T-75 | `engram/autolearn/proposer.py` — separate LLM subagent for change proposals | todo | | T-74 | Called as subprocess; receives workflow + fixture results; proposes diff only |
| T-76 | `engram/autolearn/judge.py` — separate LLM evaluator | todo | | T-74, T-75 | Independent context from proposer; no self-assessment; grades against dual rubric |
| T-77 | Dual evaluation rubric: static 60 pts (SPEC compliance + fixtures + parseable + no secrets) + performance 40 pts (fixture pass + metric Δ > 0) | todo | | T-75, T-76 | Rubric is a TOML file in `engram/autolearn/rubric.toml`; versioned |
| T-78 | Phase gate: pause after K=5 consecutive autolearn rounds; write diff summary to `engram review` | todo | | T-74, T-76 | K is configurable; human must confirm before next phase begins |
| T-79 | `engram workflow autolearn <name>` CLI | todo | | T-74, T-75, T-76, T-77, T-78 | Flags: `--rounds=N`, `--dry-run`, `--phase-gate=K` |
| T-80 | E2E: release-checklist workflow autolearns 10 rounds with monotone improvement | todo | | T-79 | Fixture workflow in `tests/fixtures/workflows/release-checklist/`; metric must not regress |
| T-81 | `workflows/<name>/journal/evolution.tsv` writer | todo | | T-74, T-77 | Columns: round, score_static, score_perf, total, change_summary, kept |

---

### M6 — KB + Inbox full + Consistency Phase 3-4

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-90 | `engram/kb/` module + CLI subcommands: new-article / compile / list / read | done | | T-13, T-14 | KB directory structure per SPEC §7; `new-article` creates chapter skeleton [reconciled 2026-06-14: engram/kb/ module + CLI (new-article/list/read/compile) shipped (SPEC §6).]|
| T-91 | `engram/kb/compiler.py` — `_compiled.md` generation with `_compile_state.toml` | done | | T-90 | Calls LLM provider (configurable); writes digest; records chapter hashes [reconciled 2026-06-14: engram/kb/compiler.py rule-based offline digest + _compile_state.toml.]|
| T-92 | KB chapter watcher → stale digest detection in `engram review` | partial | | T-90, T-91 | Compares stored chapter hashes vs current; flags stale in review output. [reconciled 2026-06-27: `kb/compiler.py::check_staleness` + `engram kb compile --check` + the web UI KB page surface staleness; NOT yet wired into `engram review` output — that wiring is the remaining work.] |
| T-93 | `engram/consistency/phase3_llm.py` — LLM-assisted review (optional, opt-in per config) | todo | | T-46, T-47, T-48 | Disabled by default; provider-agnostic; prompts LLM to review conflict proposals |
| T-94 | `engram/consistency/phase4_execution.py` — fixture verification for workflows | todo | | T-71, T-72, T-93 | Runs workflow fixtures; marks workflow-decay conflicts when fixtures fail |
| T-95 | Pool propagation `notify` + `pinned` modes (beyond M3's auto-sync) | todo | | T-30, T-31 | `notify`: journal entry + `engram review` flag; `pinned`: lock to revision ID in pools.toml |
| T-96 | Inbox reverse notification: sender sees resolution on next session startup | done | | T-50 | Adds `resolved_at` + `resolution_note` to inbox journal; shown in startup summary. [done (a855e3e): `inbox/notify.py` wired into `engram review`; count-cursor watermark avoids same-second miss.] |
| T-97 | Full `engram_inbox_*` MCP tools (write tools: send / acknowledge / resolve / reject) | partial | | T-52, T-50 | Extends M4 read-only MCP to include write operations. [reconciled 2026-06-27: `engram_inbox_send` + `engram_inbox_list` + `engram_memory_add` shipped (d4c207d); `acknowledge`/`resolve`/`reject` MCP tools still todo.] |
| T-98 | Usage outcome journal → confidence update batch pipeline | todo | | T-14, T-15 | Reads outcome events from journal; recomputes `confidence_score` per DESIGN §9 |
| T-99 | E2E: cross-repo inbox roundtrip (send → acknowledge → resolve → reverse-notify) | todo | | T-50, T-96 | Two fixture repos in `tests/fixtures/`; asserts all four states reached |

**KB 写侧改造(plan: `docs/superpowers/plans/2026-08-21-kb-llm-authoring.md`)** — 把 KB 从「人写章节」改为「LLM 编译 + 人确认 + 机械兜底」。T-220 阻塞其余全部。

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-220 | 修 `adopt` 不认 `type: kb`;修正 `doctor` 的错误修复提示 | todo | | T-90 | **阻塞项,先做。现状**:`engram --dir X init --adopt` 对 KB 文件报 `invalid type 'kb'; expected one of ['user','feedback','project','reference','workflow_ptr','agent']`,`registered 0, skipped N` → `status` 恒显示 `Assets: 0`、`doctor` 恒报 `DOC-GRAPH-001`、Relevance Gate 看不见任何 KB。**根因**:`core/frontmatter.py:40` 的 `MemoryType` 是「六个 Memory 子类型」枚举,adopt 却拿它校验全部资产;而 KB 是与 Memory/Workflow 并列的第三类(`SPEC.md:181`),`kb/format.py:116` 强制 `type == 'kb'`。两模块假设从未对账。**做法**:adopt 按资产类别分派 —— `kb/` 下的文件走 `kb/format.py` 校验,不走 `MemoryType`(勿简单往 `MemoryType` 里加 `kb`,那会让 KB 变成 Memory 子类型,与 SPEC 三类资产模型冲突)。**附带**:`doctor` 提示的 `engram init --dir <p> --adopt` 是错的(`--dir` 是全局选项须前置),改为 `engram --dir <p> init --adopt`。**验收**:新建 KB 文章 → adopt → `status` 的 `Assets > 0`、`doctor` 无 `DOC-GRAPH-001`;doctor 输出的命令可直接复制执行成功;补回归测试覆盖三类资产各自的 adopt 路径 |
| T-221 | KB 写侧 Prompt Pack(`adapters/` 下的 agent 指令) | todo | | T-220 | **现状**:`adapters/*/hooks/` 五个脚本全是读侧与观测(observe / inject / stop / precompact),**写侧一个都没有**;架构图 Layer 4 列了 "Prompt Pack" 但目录是空的。**做法**:把 [TbusOS/llm-wiki](https://github.com/TbusOS/llm-wiki) 已验证的写侧指令(`compile` / `ingest` / `query` / `lint` / `audit` 五操作 + `references/` 的 article-guide / schema-guide / log-guide / audit-guide)改写成 engram KB 格式的 Prompt Pack。**硬要求写进 prompt**:每个结论必须带 `sources:` 溯源;拿不出来源的断言必须显式标注为推断;禁止杜撰文件路径与行号(照 T-208 mechanical fallback 的「永不幻觉」原则)。**验收**:一个未读过本仓的 agent,仅凭 Prompt Pack 能把一份长文档编译成合规的 `kb/<topic>/` 章节,`engram validate` 零 error |
| T-222 | `engram kb ingest <raw-file> --topic <topic>` | todo | | T-221 | **现状**:engram 完全没有从原始材料生成章节的通路,`kb new-article` 只产出空骨架模板。**做法**:新增 `ingest` 子命令 —— 读原始材料 → 调 Provider(沿用 T-204 抽象)→ 生成/更新 `NN-slug.proposed.md` → 同步更新 `README.md` 的 `chapters:` 列表。单份材料应能触动多个章节(llm-wiki 实测一份触动 5-15 页)。**失败链照 T-208**:provider 异常 → 空产出 → mechanical fallback(只做机械切分,不编造内容)。**验收**:对一份 ≥5000 词的多主题文档执行 ingest,产出 ≥2 个章节草稿,每章 frontmatter 的 `sources:` 指回原文件;provider 断网时命令仍退出 0 且不产生幻觉内容 |
| T-223 | `engram kb compile --model <provider>` 打通 LLM 摘要 | todo | | T-221 | **现状**:`kb/compiler.py:3` 声明 "rule-based and fully offline",`:217` 写死 `model="local/none"`;而 T-91 的原始计划栏就是 "Calls LLM provider (configurable)",交付时降级了。**做法**:补上 `--model`,走 T-204 Provider 抽象生成语义摘要,写进 `_compiled.md`,`_compile_state.toml` 的 `model` 字段记真实 provider。**不传 `--model` 时行为与现在完全一致**(rule-based),该通路作为永久兜底保留,不删。**验收**:同一篇文章分别用 `--model` 与不带跑,两份 `_compiled.md` 均合规、`_compile_state.toml` 的 `model` 字段分别为真实 provider 与 `local/none`;provider 报错时自动退回 rule-based 且退出 0 |
| T-224 | KB consent gate:`kb review / promote / reject` | todo | | T-222 | **现状**:KB 侧没有任何人工确认环节,而 Memory 侧的 T-209 已经跑通同一模式。**做法**:直接复用 `distill` 的形状 —— `.proposed.md` 为草稿态;`kb review <topic>` **默认输出 diff 而非只报数量**(防止闭眼 promote),`--yes` 须显式传;`promote` 把草稿转正式并更新 `chapters:`;`reject` 归档到 `~/.engram/archive/kb/<YYYY-MM>/`(照 `SPEC.md:114` 的六个月保留下限)。**验收**:草稿不进 Relevance Gate;promote 后进;reject 后归档文件存在且原目录干净;`--dry-run` 与 `--format=json` 可用 |
| T-225 | KB audit 回路:人划词提意见 → agent 处理 | todo | | T-224 | **现状**:人发现 KB 内容有错时,只能自己去改正文 —— 与「人退到审校位」的目标矛盾。**做法**:参照 llm-wiki 的 audit 设计,人在阅读界面(Web UI KB 页 / Obsidian)选中文本留下带严重级别的意见 → 写成 `audit/` 下的锚定 markdown → agent 读取、定位、修改、写 Resolution、移入 `audit/resolved/`。**验收**:一条 audit 从提出到 resolved 全程无需人手改正文;`engram review` 汇总未处理 audit 数;锚点在章节被改动后仍能定位或明确报失效 |
| T-226 | Obsidian 互通:`@memory:` 双写 + `_compiled.md` 移出阅读视野 | todo | | T-90 | **现状**:KB 格式绝大部分对 Obsidian 原生友好(纯 markdown + YAML frontmatter + `[[wikilink]]` + 相对路径 + `assets/` + mermaid),**两处摩擦**:① `@memory:<id>` / `@workflow:<name>`(`SPEC.md §6.3`)是私有语法,Obsidian 里是不可跳转的死文本 ② `_compiled.md` 会作为普通笔记出现在 vault 列表与搜索里,内容还与章节重复。**做法**:① 引用双写 —— 保留 `@memory:` 供 Relevance Gate 解析,同时渲染为 Obsidian 可跳转的相对路径链接 ② `_compiled.md` 移入隐藏目录或提供 vault exclude 配置(它按 `SPEC.md:1267`/`:1395` 定义是 cached derivation,本就不该进人的阅读视野)。**验收**:把 `kb/` 目录直接作为 Obsidian vault 打开,章节间链接、`@memory` 引用均可点击跳转;vault 的笔记列表中不出现 `_compiled.md` |
| T-227 | 改写 `SPEC.md §6.0` 的 Authorship model | todo | | T-222, T-223, T-224 | **现状**:`SPEC.md:1267` 写着 "Humans write the primary material (chapters)",与本计划确立的写侧模型直接冲突。**做法**:改写为「LLM 编译正文 → 人确认与校对 → 机械摘要兜底」,并补上三条约束:① 章节须带 `sources:` 溯源 ② 无来源的断言须标注为推断 ③ 已确认的正式章节不得被任何命令自动 mutate(项目原则:只建议不自动 mutate)。同步更新 `SPEC.zh.md`。**收尾任务**:前面任务的既成事实定型后再动笔,避免规范与实现二次背离。**验收**:`SPEC.md` 与 `SPEC.zh.md` 两版一致;`_compiled.md` 仍被明确定义为 cached derivation(`:1267` / `:1395` 那两处不动) |

---

### M7 — Web UI P0

> **Delivered via stdlib server-side rendering (commit `f3ae149`), not the FastAPI + SvelteKit stack these rows describe.** Per the zero-dependency core principle (authority SPEC > DESIGN > TASKS), the web UI is `http.server` + server-rendered HTML in `engram/web/{server,pages,render}.py`. The 6 P0 pages + Health ship **read-only** (POST → 405, optional HTTP Basic, non-loopback bind forces auth). Reconciled 2026-06-27: T-110/T-114 abandoned as superseded; T-111/T-112/T-115/T-122 (SSE / watcher / i18n / Playwright) deferred-not-dropped; T-120 inbox is read-only listing (send form deferred); other pages done. Live push + write controls are a later batch.

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-110 | `web/backend/` FastAPI scaffold + `engram web serve / open` CLI hook | abandoned | | T-14 | Python 3.11+; uvicorn; auto-open browser on `open` |
| T-111 | `web/backend/app/sse.py` — Server-Sent Events for live updates | todo | | T-110 | One SSE stream per connected client; sends asset-change events from watcher |
| T-112 | `web/backend/app/watcher.py` — inotify (Linux) / FSEvents (macOS) filesystem watcher | todo | | T-110 | Emits events to SSE; debounces at 200ms; ignores `.git/` and `__pycache__/` |
| T-113 | `web/backend/app/auth.py` — none / basic / token auth modes (config-driven) | done | | T-110 | Default = none (localhost only); basic and token via `config.toml`; no cloud auth |
| T-114 | `web/frontend/` SvelteKit scaffold | abandoned | | T-110 | SvelteKit + Vite; served from FastAPI static mount in dev; built to `web/frontend/build/` |
| T-115 | i18n files: `en.json` + `zh.json` | todo | | T-114 | All UI strings externalized from day 1; no hardcoded English in `.svelte` files |
| T-116 | Dashboard page (P0) | done | | T-114, T-115, T-111 | Asset counts, wisdom sparklines, attention items (validate errors + stale KB + inbox unread) |
| T-117 | Memory Detail page | done | | T-116 | Frontmatter + body read-only view; inbound/outbound references; blame timeline from journal |
| T-118 | Workflow Detail page (view only — run from CLI) | done | | T-116 | Shows doc + spine side-by-side; rev list with scores; last autolearn round summary |
| T-119 | KB Article page (read only) | done | | T-116 | Source chapters + `_compiled.md` side-by-side; stale badge when digest is out of date |
| T-120 | Inbox page | partial | | T-116, T-111 | Lists messages by state (unread / acknowledged / resolved); send form |
| T-121 | Context Preview page (the critical debug page from DESIGN §7.1) | done | | T-116, T-40 | Task input → simulated context pack → shows each loaded asset with rank + reason |
| T-122 | Playwright smoke tests for all 6 P0 pages | todo | | T-116, T-117, T-118, T-119, T-120, T-121 | No 500s; no broken links; WCAG AA via axe-playwright |
| T-123 | `engram web serve / open` CLI integration | done | | T-110, T-114 | `serve` starts backend; `open` opens browser; `--port` flag; graceful shutdown |

---

### M8 — Evolve + Team full + TS SDK + remaining Web UI + migrate sources

| ID | Task | Status | Owner | Depends on | Notes |
|----|------|--------|-------|------------|-------|
| T-130 | `engram/evolve/engine.py` — ReMem action-think-refine loop (evo-memory-inspired) | todo | | T-14, T-48 | Monthly cadence by default; proposals only; never auto-executes; writes to review queue |
| T-131 | 4 evolve refinement types: merge / split / promote-to-KB / rewrite | todo | | T-130 | Each type has a proposal schema and a diff preview in `engram review` |
| T-132 | Wisdom Metrics aggregation pipeline | todo | | T-15, T-77, T-98 | Reads journal; computes 4 curves; writes `wisdom_snapshot.json` |
| T-133 | `engram/wisdom/curves.py` — 4 curve calculations per DESIGN §5.6 | todo | | T-132 | Curves: workflow mastery, task recurrence efficiency, memory curation ratio, context efficiency |
| T-134 | Web UI Graph page (D3 force layout — assets + references + subscriptions) | todo | | T-116 | Nodes: Memory / Workflow / KB; edges: references + pool subscriptions; click → detail page |
| T-135 | Web UI Pools page | todo | | T-116, T-95 | Pools × subscribers table; propagate UI; shows propagation mode per subscriber |
| T-136 | Web UI Project Overview page | todo | | T-116, T-132 | All engram projects on the machine; wisdom metric comparison table |
| T-137 | Web UI Wisdom page | todo | | T-116, T-132, T-133 | 4 curve charts with regression annotations; `engram wisdom report` mirrors this as text |
| T-138 | Web UI Autolearn Console page | todo | | T-116, T-81 | Live `evolution.tsv` tail; start / pause controls; past runs with score history |
| T-139 | TypeScript SDK — `@engram/sdk` npm package | todo | | T-51, T-52 | Mirrors Python SDK base; MCP client wrapper; types generated from pydantic schemas |
| T-140 | 6 additional migrate sources: chatgpt / mem0 / obsidian / letta / mempalace / markdown | todo | | T-34 | Each is a standalone module in `engram/migrate/`; one sub-task per source is fine |
| T-141 | `engram playbook` command family: install / publish / list / uninstall | todo | | T-70, T-90 | Playbook = Workflows + KB articles + seed Memory; distributed via GitHub URL |

---

## 4. Parallelization guide

Most M2 core modules are sequential because each builds on the one before (paths → fs → graph_db → frontmatter). After T-14 (graph_db) and T-15 (journal) are done, subsequent tasks branch out.

Parallel opportunities by phase:

- **During M2**: T-10 through T-15 are sequential infrastructure; T-16 through T-22 can overlap once T-10 is done.
- **M3 and M4 overlap**: once M2 is merged, M3 scope tasks (T-30–T-39) and M4 adapter tasks (T-53–T-56) touch different modules and can run in parallel. Relevance Gate (T-40–T-45) and Consistency Engine (T-46–T-49) are independent of each other and of the adapter work.
- **M5 / M6 / M7 are independent features**: after M4 is tagged, all three milestones can run in parallel. Workflow (M5), KB (M6 T-90–T-92), and Web UI backend scaffold (M7 T-110–T-113) have no shared code paths.
- **M4.5 benchmarks** run alongside M5–M6. They require M4's consistency engine (T-47, T-48) and scope engine (T-38, T-39) but nothing from M5 or M6.
- **M8 Web UI pages** (T-134–T-138) can start in parallel with M8 migrate sources (T-140) and TypeScript SDK (T-139) — all are independent.
- **Cross-milestone dependency to watch**: T-98 (confidence update pipeline) is needed by T-132 (Wisdom aggregation). Do not start T-132 until T-98 is done.

---

## 5. Newcomer-friendly tasks

Good first issues — well-scoped, no deep architecture knowledge required:

- **T-07** — Join the external review of SPEC + DESIGN. Read two documents, open issues for anything unclear. No code.
- **T-61** — Write `docs/HISTORY.md` starter. One corrections log entry in the format: date, metric name, before, after, cause. Pure markdown.
- **T-53 / T-54 (any one adapter)** — Each adapter is a single template file. Pick one tool you already use (Cursor, Codex, raw-api). Well-scoped; self-contained; no shared state.
- **T-115** — i18n translation improvements. Add missing strings to `en.json` / `zh.json`. Use terms verbatim from `docs/glossary.md`.
- **T-59 or T-60 (add one fixture)** — Add one synthetic benchmark sample. T-59 = one asset pair + expected ConflictReport. T-60 = one scope conflict scenario. Each is a few files.
- **T-140 (pick one source)** — Each migrate source is a standalone module. Obsidian and markdown are the easiest starting points; they need no API access.

If you are new to the codebase, read `SPEC.md §4` (Memory format) and `DESIGN.md §3` (storage layer) before picking a task. The `docs/glossary.md` is the authoritative term list — use it, don't invent synonyms.

---

## 6. Contentious / deferred items

These are design questions that came up during SPEC + DESIGN review and were deliberately deferred. They are not tasks. If you want to re-open one, start a GitHub Discussion, not an Issue.

- **Cross-machine sync**: v0.2 recommends rsync or git for `~/.engram/user/` across machines. A first-party `engram sync` daemon (possibly CRDT-based) is P2. The sync story is intentionally minimal for v0.2 to avoid building infrastructure that turns engram into a cloud service.
- **LLM-side consistency enforcement**: the Consistency Engine currently works post-hoc (scan → propose → human acts). Runtime intercept of LLM outputs to block enforcement=mandatory violations is P2 and requires a proxy layer that does not exist in v0.2. This is a non-trivial trust and correctness problem.
- **Federated pool registry**: pools are installed by GitHub URL (`engram playbook install github:<owner>/<repo>`). A discoverable community registry is P2. The local-first design makes a centralized registry a significant trust and governance problem that the project is not ready to address.
- **Mobile web support**: the Web UI targets desktop browsers only in v0.2. Read-only browsing from mobile may work but receives no design investment. No native app is planned (see DESIGN §13.4 Non-Goals).
- **CRDT for concurrent Memory edits**: v0.2 uses optimistic concurrency (atomic rename) and escalates real conflicts to the Consistency Engine for human resolution. Full OT or CRDT is in P2; the use case (two people editing the same Memory asset simultaneously) is rare enough that the overhead is not justified.
- **Multilingual embeddings**: the default embedding model (bge-reranker-v2-m3) is trained primarily on English. Non-English retrieval quality is untested. Swapping the model is configurable; first-party non-English support is P2 pending hardware profiling and quality measurement.

---

## 7. Board maintenance rules

- Every PR touching a task MUST update the task's status in this file. The PR description should reference the T-ID.
- New tasks get the next available T-XX number. Do not reuse numbers from abandoned tasks.
- Completed tasks keep their row; set status = `done`. Do not delete rows.
- Split tasks: append sub-IDs inline (T-11a, T-11b). The parent row's Notes column points at the sub-tasks.
- Abandoned tasks: set status = `abandoned` with a short reason in Notes. Keep the row.
- Milestone ordering changes require a PR touching both this file and (if applicable) DESIGN §13. A milestone re-order is a direction decision — use GitHub Discussions first, then PR.
- The `Last updated` date in the header is updated in every PR that touches this file.

---

Board maintained by the engram community. Open a PR to add or update a task. For direction-level discussion (milestone ordering, P2 vs P1 promotions), use GitHub Discussions.
