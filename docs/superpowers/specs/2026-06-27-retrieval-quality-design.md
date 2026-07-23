# Retrieval Quality — Design Spec

**Date:** 2026-06-27
**Status:** proposed (brainstormed with user 2026-06-27; awaiting spec review)
**Relates to:** industry-comparison gaps G-01 / G-02 / G-03 (`docs/superpowers/specs/2026-04-25-industry-comparison-and-gaps.md`), TASKS T-150r (RRF), T-151r (rerank), T-187 (LOCOMO/LongMemEval), T-41 (embedder), M4.5 benchmark infra (T-58–T-62).

---

## 1. Problem

engram's value is retrieval: surface the right memory at the right moment into the LLM context. Today that is BM25 (lexical) + scope/enforcement weighting + a crude overlap penalty (`fused_dist = dist * (1 - 0.30 * overlap)`), with the Relevance Gate's Stage 3 vector recall a no-op placeholder. There is **no external benchmark** of retrieval quality. The 1268-test suite proves the code is correct and SPEC-conformant — not that retrieval surfaces the right memory. For a memory product people rely on for years, "does it retrieve well" is the first-order quality question, and it is currently unmeasured.

This spec adds two things:

1. A **benchmark harness** so retrieval quality is measurable and only-improves (a ratchet).
2. A **pluggable semantic layer** (embeddings + cross-encoder reranking) that lifts retrieval beyond lexical matching — without breaking engram's core invariants.

## 2. Invariants preserved

- **Zero required dependency.** Base engram stays pure-stdlib + click / PyYAML / tomli. Semantic is opt-in: a local `engram[ml]` extra (fastembed / ONNX, **no torch**) or remote providers over stdlib urllib. No backend configured → BM25, no error.
- **Local-first + offline.** The default semantic backend is local and runs offline. Remote (hosted APIs) is an explicit opt-in upgrade.
- **Reproducible ratchet.** The benchmark metric must be frozen and reproducible for years. The local model is pinned by id + revision; CI runs the deterministic BM25 path; hosted models (which drift) are never the ratchet's baseline.
- **Graceful degradation, never crash.** Every semantic layer falls back to BM25 on load failure / provider error / missing dependency. The Stage 1 mandatory bypass is untouched.
- **Markdown stays source of truth.** Embeddings are a derived cache (computed on demand, cached, recomputed when stale), never the system of record. No on-disk SPEC format change.

## 3. Non-goals

- No torch / sentence-transformers in the default install (fastembed / ONNX only for the local backend).
- No `SPEC.md` change. Embeddings are a derived index, not a frontmatter field. (A graph.db embedding-cache column, if chosen, is a separate additive migration — not this spec.)
- No auto-deletion or auto-mutation of memories (unchanged).
- Not building a vector database. Embeddings cache in the existing graph.db or a sidecar and are recomputed when an asset changes.

## 4. Architecture

### 4.1 Pluggable semantic layer — `engram/relevance/semantic/`

Two interfaces, mirroring the observer's `Provider` pattern:

- `Embedder`: `embed(texts: list[str]) -> list[list[float]]`
- `Reranker`: `rerank(query: str, docs: list[str]) -> list[float]` (per-doc relevance scores)

Three backends, selected by `config.toml [relevance.semantic] backend`:

- **`none`** (default): no embedder / reranker; the gate runs BM25-only. Zero dependency, zero config.
- **`local`**: fastembed (ONNX). `bge-m3` embeddings + `bge-reranker-v2-m3` cross-encoder, pinned by id + revision. Requires `pip install engram[ml]`; absent → a clear actionable error at config-resolve.
- **`remote`**: HTTP over stdlib urllib, reusing the observer provider discipline (endpoint scheme validation, `$ENV` key expansion, no cross-host auth redirect, error taxonomy). Embeddings via ollama `/api/embeddings` or OpenAI-compatible `/v1/embeddings`; reranking via Cohere / Voyage / Jina rerank APIs.

Lazy: the model / connection initializes on first use, not at import. A runtime failure (model crash, provider unreachable) logs once and falls back to BM25 for that query.

### 4.2 Relevance Gate changes — `gate.py`

- **Stage 3 vector recall (T-41):** when an `Embedder` is active, embed the query + candidate corpus (cached) and produce a semantic ranking. No-op when `backend = none`.
- **Stage 3 fusion → RRF (T-150r):** replace `fused_dist = dist * (1 - 0.30 * overlap)` with Reciprocal Rank Fusion of the BM25 rank and the vector rank: `score(d) = Σ_i 1 / (k + rank_i(d))`, k ≈ 60. With `backend = none` there is only the BM25 channel, so RRF degrades to BM25 order — **no behavior change** for the zero-dependency path.
  - **Implemented (step 3 + calibration):** the gate stays pure — the caller computes `vector_scores` (cosine sims, embedder built once / reused) and passes them in; the gate fuses ranks. Fusion triggers only on a positive vector signal; per-channel weights (`rrf_weight_bm25` / `rrf_weight_vector`) and `rrf_k` are tunable; ties break by id. Measured on the relevance goldset (cached `bge-small-en`): BM25 `0.80/0.675/0.706` → fused `0.90/0.80/0.826`.
  - **Base scaling = harmonic rank (calibration, resolved — see §11):** RRF supplies the combined *order*; the gate then sets `base = 1/rank` so the fused relevance regains a BM25-like dynamic range. DESIGN §5.1 Stage 6 multiplies `base` by scope/enforcement/recency; against raw (compressed ~1.02x) RRF scores those multipliers dominated and flipped rankings (measured scope MRR `0.33`). Harmonic spread restores "multipliers break near-ties, relevance wins large gaps" — scope MRR `1.00`, temporal `1.00`, relevance unchanged.
- **Stage 5.5 cross-encoder rerank (T-151r):** when a `Reranker` is active, rerank the top `rerank_top_k` (default 20) candidates after Stage 5 scoring, before the Stage 6 budget pack. No-op when absent. (The gate is Stage 0→6; the rerank inserts between scoring and packing — the industry-comparison note's "Stage 7.5" was loose numbering.)
- The Stage 1 mandatory bypass, scope/enforcement weighting, temporal multiplier, and greedy budget pack are unchanged. Every new stage is a pass-through when its backend is inactive.

### 4.3 Benchmark harness + ratchet — `benchmarks/retrieval/`

- A committed, generic-example fixture store (`acme-*` names per the public-docs rule) + `goldset.jsonl`: each line `{"query": "...", "relevant": ["local/<id>", ...], "difficulty": "easy|hard"}`.
- `runner`: init the store, run the Relevance Gate per query at a fixed budget, compute **recall@{5,10}, MRR@10, nDCG@10**, averaged over the goldset.
- `BENCHMARKS.md`: the committed results table (per backend: none / local). `HISTORY.md`: one row per benchmark run — date, metric, before, after, cause — the corrections log.
- **Ratchet:** `tests/benchmarks/test_ratchet.py` runs the harness on the **BM25 (`backend = none`)** path — deterministic, no model download — and fails if any metric drops below the committed baseline minus a small tolerance. Semantic numbers (`backend = local`) are produced by a release / manual job where the model is available and recorded to `HISTORY.md`; a model-cached CI job can run the semantic ratchet later.

## 5. Sequencing (each step = one commit, each measured against §4.3)

1. **Harness + baseline.** Build §4.3 (fixture store, goldset, runner, metrics, `BENCHMARKS.md`, `HISTORY.md`, ratchet) and record the current BM25 baseline. **Zero new dependency.** The foundation — everything after is measured against it.
2. **Semantic interface + local embedder.** §4.1 interfaces + the fastembed local `Embedder` (graceful fallback). `engram[ml]` extra. Unit-tested with a deterministic stub embedder; the real model runs in the benchmark job.
3. **RRF fusion.** §4.2 Stage 3 fusion. Measure recall / MRR / nDCG delta vs the step-1 baseline (`backend = local`).
4. **Cross-encoder rerank.** §4.2 Stage 7.5 + the local `Reranker`. Measure delta (expected the largest lift).
5. **Remote backend.** §4.1 remote embedder / reranker (ollama / OpenAI-compatible / Cohere / Voyage), config-driven.
6. **LOCOMO / LongMemEval adapters.** A download script (data not committed) mapping the external datasets into the harness, for an external-credibility scoreboard in the README.

## 6. Data flow

```
query
  → Stage 1  mandatory bypass            (unchanged)
  → Stage 2  BM25 recall                 (unchanged)
  → Stage 3  vector recall (Embedder, cached) + RRF fuse   [new / changed]
  → Stage 4  temporal multiplier         (unchanged)
  → Stage 5  scope / enforcement weight  (unchanged)
  → Stage 5.5 rerank top-K (Reranker)    [new]
  → Stage 6  greedy budget pack          (unchanged)
```

Embeddings cache keyed by `asset_id + content_hash` (recompute on change), stored in graph.db or a sidecar; never the source of truth.

## 7. Error handling / degradation

- `backend = local` but `fastembed` absent → actionable error at config-resolve ("pip install engram[ml]").
- `backend = remote` misconfigured (no endpoint) → actionable config error.
- Runtime: model load crash / provider unreachable / rate-limited → log once, fall back to BM25 for that query (reuse the observer `ProviderError` taxonomy). Never crash a retrieval.
- `backend = none` → BM25, silent.

## 8. Dependencies

- `engram[ml]` (new optional extra): `fastembed` (pulls onnxruntime; **no torch**), pinned.
- Remote backends: stdlib urllib only.
- Benchmark harness: stdlib only (metrics are pure Python).

## 9. Config schema — `config.toml`

```toml
[relevance.semantic]
backend = "none"                              # none | local | remote
# local backend:
embed_model = "BAAI/bge-m3"
rerank_model = "BAAI/bge-reranker-v2-m3"
model_revision = ""                           # empty = latest; pin to a revision for a reproducible ratchet
rerank_top_k = 20
# remote backend:
embed_endpoint = "http://localhost:11434/api/embeddings"
embed_api_model = "bge-m3"
embed_api_key = "$OLLAMA_API_KEY"             # $ENV expansion, like observer providers
rerank_endpoint = ""
rerank_api_key = ""
```

## 10. Testing

- Metrics unit tests (recall / MRR / nDCG on known fixtures).
- A deterministic stub `Embedder` / `Reranker` for gate tests (RRF fusion order, rerank wiring) — **no real model in the unit suite**.
- Graceful-degradation tests (none / missing dependency / provider error → BM25).
- The ratchet test (BM25 path ≥ committed baseline).
- Dual-review (code-reviewer + security-reviewer) on the semantic layer: it adds a dependency and sends memory content to (optionally remote) models — secret leakage, SSRF on remote endpoints, `$ENV` key handling, model-download integrity.
- TDD + ruff + mypy green at each step.

## 11. Decisions made

- **Semantic signal = local-default (fastembed / ONNX), optional remote, BM25 fallback** (user, 2026-06-27). Rationale: reranking is the biggest quality lever and the canonical strong reranker is a local cross-encoder; a pinned local model keeps the ratchet reproducible; hosted APIs drift and are not local. Remote is an opt-in ceiling-raiser.
  - **Ground-truth correction (verified against installed fastembed 0.8.0):** neither `bge-m3` (embed) nor `bge-reranker-v2-m3` (rerank) is in fastembed's native model list — both need `add_custom_model` + a pinned ONNX export. Native, commercially-licensed, multilingual options are narrow: embed `intfloat/multilingual-e5-large` (MIT, 512 ctx) or `jinaai/jina-embeddings-v2-base-zh` (Apache, zh+en, 8192 ctx); rerank only `BAAI/bge-reranker-base` (MIT). `embeddinggemma-300m` is **not** native (an earlier web-research claim, disproven by inspection). So the embedding pick is now a two-path choice — **native (zero custom-ONNX) vs custom-ONNX (`bge-m3` / `gte-multilingual-base`, higher ceiling)** — decided by benchmark in CI (see §12). Given the "others install and use it" goal, prefer pure-Apache over the Gemma license.
- **First dataset = a committed self-contained gold-set** (CI-runnable, reproducible) before LOCOMO / LongMemEval (external, download-script).
- **Default backend = `none`** (predictable, no surprise model download); explicit opt-in to local / remote.
- **Fused base = harmonic rank, not raw RRF score** (2026-06-29, measured). RRF decides the combined order; `base = 1/rank` gives it BM25-like spread so DESIGN §5.1's multiplicative scope/enforcement/recency compose as intended. Chosen over raw-RRF (scope MRR 0.33), normalized weighted-score (0.49), and a BM25-value remap (1.00 but distribution-dependent); harmonic tied best (1.00) and is the simplest + most deterministic. Calibration goldset: 10 relevance + 3 scope + 2 temporal queries, mixed scope/date.

## 12. Open questions (non-blocking; decided at the step that needs them)

- ~~Remote backend wire formats (§4.1 listed ollama `/api/embeddings` and per-vendor rerank APIs)~~ **RESOLVED 2026-07-24 (step 5 shipped): two formats, no per-vendor branches.** Embeddings speak OpenAI-compatible `POST <endpoint>/embeddings` (`{"model","input"}` → `data[{index,embedding}]`) — one format covers OpenAI, ollama's `/v1` shim, vLLM, and TEI; native ollama `/api/embeddings` can be added if someone actually needs it. Rerank speaks the Cohere-v2 / Jina / Voyage shape (`{"model","query","documents"}` → `results|data[{index,relevance_score}]`) against the *full* configured URL (vendors disagree on paths, nothing is appended). Rows re-assemble by the `index` field — gaps/duplicates are a `ProviderError`, never a mis-assigned score. The observer's security plumbing (F1 `$ENV` key allowlist, F2 cross-host-redirect Authorization stripping, http(s)-only endpoints) was extracted to `engram/core/provider_http.py` and is shared, not copied; config errors (missing endpoint, rejected key ref) raise `ValueError` and surface to the user — a misconfigured remote never silently downgrades to BM25. `rrf_k >= 1`, finite non-negative rrf weights (not both zero), and `remote_timeout_seconds > 0` validation landed in the config parser with this step, and the three production callers now plumb those knobs from config into the gate.

- ~~Embedding cache location: graph.db column vs sidecar file~~ **RESOLVED 2026-07-24: a user-global content-addressed SQLite cache at `~/.engram/cache/embeddings.db`** (`relevance/semantic/cache.py`), keyed by `(embed_model, sha256(body))`, float32 blobs, LRU past `embed_cache_max_entries` (default 50k ≈ 150 MB). Chosen over a graph.db column because (a) content addressing is project-agnostic — the process scorer needs no project context and identical bodies dedupe across projects; (b) SQLite WAL gives CLI/MCP/web multi-process safety without growing the hand-rolled flock surface (the observer's three concurrency bugs); (c) a separate file keeps pure-cache semantics — delete it and it rebuilds, graph.db's SCHEMA_VERSION is untouched. Every failure degrades (miss/no-op, one warning); a corrupt file is discarded and rebuilt. `embed_cache_enabled = false` opts out; the benchmark harness always runs cache-off (hermetic). The query is never cached — CLI cold-start is still dominated by the model load, which only a long-running process (MCP/web) avoids.
- nDCG gain formula and k values — finalize at step 1 with the goldset.
- RRF k constant (60 is standard) — tune at step 3 against the goldset.
- ~~RRF × Stage-5 multiplier composition (found in step-3 review)~~ **RESOLVED 2026-06-29 (§11): harmonic-rank base.** Extended the goldset with a 5-query calibration set (`goldset_calibration.jsonl`: 3 scope + 2 temporal, mixed scope/date), measured five base-scaling options through the real gate, and chose `base = 1/rank` (scope MRR 0.33→1.00, temporal →1.00, relevance unchanged). The fused path is now correct; caller wiring is unblocked.
- ~~Fused exact-relevance tie at the rank-1/2 boundary (step-3 review MEDIUM)~~ **RESOLVED 2026-06-29 (before caller wiring).** Root cause was deeper than the rank-1/2 gap: `_ranks` broke score ties by id, so even *exactly* equally-relevant docs got distinct ranks → distinct RRF → id decided the top. Fix is two-part: (1) `_ranks` uses **competition ranking** (equal scores share a rank, no id tiebreak) so equal relevance yields equal RRF; (2) the fused order settles RRF ties by **scope then enforcement then id**. Net: equal relevance → scope decides (project beats org, input-order-independent); distinct relevance never reaches the tiebreak, so a genuinely more-relevant doc is never flipped. The chosen fix needs no offset retuning (harmonic stays `1/rank`). Calibration scope/temporal/relevance unchanged (1.00 / 1.00 / 0.733). Locked by `test_fused_equal_relevance_scope_decides_not_id`.
- ~~Embedding model pick — native vs custom-ONNX~~ **RESOLVED 2026-07-04 (measured; native path selected).** Three-candidate fly-off on GitHub Actions (same harness, both gold-sets, fastembed 0.8): `jina-v2-base-zh` rel **0.900/1.000/0.781/0.833** beats `multilingual-e5-large` (0.900/1.000/0.746/0.808) and `bge-small-en-v1.5` (0.900/0.900/0.750/0.789); calibration identical across all three (0.6/0.6/0.6/0.6). jina also wins every stated tie-breaker: Apache-2.0, zh+en, 8192 ctx, ~320 MB, fastembed-native (no custom ONNX export). **Defaults switched to `jinaai/jina-embeddings-v2-base-zh` + `BAAI/bge-reranker-base`** (the old `bge-m3` / `bge-reranker-v2-m3` defaults could not even load — not fastembed-native); §4.1/§9 below kept as-written for history, the code + BENCHMARKS.md are authoritative. Official semantic floors frozen in `benchmarks/floor_semantic.json`, gated by the benchmark workflow on the selected model; `ml` extra floor raised to `fastembed>=0.8` (0.6 changed e5-family pooling — the floor pins the behavior it was measured under). The custom-ONNX path (`bge-m3` / `gte-multilingual-base` via `add_custom_model`) stays open as a config option and can be re-benchmarked any time via workflow dispatch; it must beat 0.781/0.833 to displace the default. Reranker measurement lands with step 4.
- **`rrf_k` / weight validation at the config boundary** (security review): `rrf_k >= 1`, weights finite and `>= 0` — enforce in the `[relevance.semantic]` config parser, not the gate, when the knobs become user-configurable.
