# Chunk-level retrieval for long assets (T-215)

Status: designed 2026-07-26, approved by the maintainer (default-on above a
size threshold). Follows `2026-06-27-retrieval-quality-design.md`, which this
extends at the caller side only.

## 1. Problem

Both semantic stages hit the same 512-token ceiling when an asset is long,
and the LOCOMO measurement (2026-07-25, `benchmarks/BENCHMARKS.md`) shows
both halves of the damage on a 600-query stratified sample:

- **The vector channel dilutes.** One embedding over a multi-thousand-token
  transcript covering dozens of topics loses the topic that matters: fused
  MRR@10 0.591 against BM25's 0.729.
- **The cross-encoder only reads the head.** `bge-reranker-base` truncates
  at 512 tokens while a LOCOMO session averages 3,456 characters, so it
  re-sorts on roughly the first 60% of each asset. Where BM25 had already
  ranked a proper-name match first, that re-sort is a loss: single-hop MRR
  −0.096, adversarial −0.051. It wins where ranking genuinely needs
  reasoning across the transcript (multi-hop +0.112, temporal +0.055).

One cause, one fix: retrieve at chunk granularity, score the asset by its
best chunk. engram's own Knowledge Base class is long-form articles, so this
is not a benchmark-only concern — it is the asset class the current
single-vector path serves worst.

## 2. Invariants preserved

- **The asset is the retrieval unit.** Chunks never leave the semantic
  layer. The gate ranks, packs, and returns assets, exactly as today.
- **The gate stays pure.** No new inputs, no new stages, no signature
  change. `RelevanceRequest.vector_scores` is still one score per asset id;
  `Reranker.rerank(query, docs)` still returns one score per doc.
- **BM25 is untouched.** It is the current winner on long documents;
  chunking it would fragment the IDF statistics that make it win.
- **Short assets are bit-identical.** A body under the threshold takes the
  single-chunk path, so the committed gold-set floors must not move.
- **Local-first, no new dependency.** Chunking is stdlib text handling.

## 3. Non-goals

- Chunk-level results in the gate output or the packed context (the caller
  gets assets; a chunk-quoting context pack is a separate product decision).
- Chunking the BM25 channel.
- Semantic / structure-aware splitting beyond markdown block boundaries (no
  sentence models, no embeddings-based segmentation).
- A chunk store on disk. Chunks are derived from the body on demand; the
  persistent cache already keys by content hash, which is all the
  persistence needed.

## 4. Architecture

All four changes live in `engram/relevance/semantic/`. The gate is not
edited.

| File | Role |
|---|---|
| `chunking.py` (new) | `chunk_body(body, *, max_bytes, overlap_bytes, min_body_bytes) -> list[str]` — pure, deterministic, stdlib |
| `reranking.py` (new) | `GuardedReranker` moved out of `scoring.py`, plus `ChunkedReranker`: same `Reranker` protocol, splits each doc, scores chunks in one call, returns max per doc |
| `scoring.py` (edited) | `vector_scores` embeds chunks and takes the per-asset max; cache layers become chunk-aware; file shrinks by the guard move |
| `config.py` (edited) | six validated knobs (§8) |

`reranking.py` exists because `scoring.py` is already ~400 lines and the
chunk-aware wrapper plus the boundary guard are one concern (adapting a
model to the gate's contract), separate from cache-and-embed orchestration.
Same discipline as DESIGN §4.2: split at the concern, not after it hurts.

## 5. Chunking algorithm

Deterministic, no model, no configuration guesswork beyond the three sizes:

1. If `len(body.encode("utf-8")) <= min_body_bytes`, return `[body]`. One
   chunk means today's behavior, byte-for-byte.
2. Split the body into blocks on blank lines (markdown paragraph / list /
   fence boundaries in practice, and dialogue turns in transcripts).
3. Any single block over `max_bytes` is hard-split at the last whitespace
   before the limit (and at the limit itself when a block has no
   whitespace, e.g. a base64 blob).
4. Pack blocks greedily into chunks up to `max_bytes`.
5. Prepend the tail of the previous chunk, up to `overlap_bytes`, cut at a
   whitespace boundary, so a fact spanning a chunk seam survives in at
   least one chunk whole.

Budgets are **bytes**, using the repo's single token estimator
(`_TOKENS_PER_BYTE = 0.25`, gate.py): bytes are language-aware for free
under UTF-8 — Latin text runs about 4 bytes per token, CJK about 3 bytes
per character at well under one token per byte — so one byte budget keeps
both languages under the models' 512-token limit with room for the query in
the cross-encoder pair. Defaults, after the §11 sweep: `max_bytes = 512`, `overlap_bytes = 64`,
`min_body_bytes = 2048` (≈512 tokens: below that the model already sees the
whole body, so chunking cannot help).

## 6. Scoring and caching

`vector_scores` becomes: chunk each body, embed every chunk not already
cached, and score the asset as `max(cosine(query, chunk))` over its chunks.
Max-pooling is the standard passage-retrieval aggregation and it is the
right one here — the question is "does this asset contain the evidence",
and one strong chunk is exactly that. Mean-pooling would reintroduce the
dilution being fixed.

Two cache layers, both already content-keyed, stay content-keyed:

- **L1 (in-memory, per scorer):** `chunk fingerprint -> vector`, plus an
  index `asset id -> (body fingerprint, chunk fingerprints)`. Keying L1 by
  chunk rather than by asset (as first drafted) means editing one paragraph
  re-embeds one chunk whether or not the persistent cache is enabled, and
  two assets sharing a paragraph share its vector. Both maps are rebuilt
  against the live corpus on every call, so removed assets and orphaned
  chunks drop out.
- **L2 (persistent, `~/.engram/cache/embeddings.db`):** keyed by
  `(embed_model, sha256(chunk_text))`. Chunks are just texts to the cache,
  so no schema change — and because chunk boundaries are deterministic,
  editing one paragraph of a long article re-embeds only the chunks that
  actually changed. The existing dimension-mismatch repair and
  degrade-on-failure behavior carry over unchanged.

## 7. Rerank cost control

Chunking multiplies cross-encoder pairs by the chunks per doc. Measured
cost is 620 ms per pair on an 8-core laptop, so the multiplier must be
bounded, not merely observed:

- `rerank_max_chunks_per_doc` (default 8) caps each doc; a doc with more
  chunks contributes its first 8. At the measured 512-byte default that is
  4 KB of body — the average LOCOMO session splits into 7.2 chunks, so the
  cap binds only on the long tail.
- `rerank_max_chunks_total` (default 200) caps the whole query. When the
  block would exceed it, docs keep at least one chunk each and the per-doc
  allowance is reduced uniformly until the total fits, so a large top-k
  never silently drops whole docs (dropping a doc's every chunk would give
  it no score at all — worse than a truncated read of it).

Both caps are reported in the measurement notes rather than left implicit:
a bounded run that looks complete is the failure mode to avoid.

## 8. Config schema — `[relevance.semantic]`

| Key | Default | Validation |
|---|---|---|
| `chunk_enabled` | `true` | bool |
| `chunk_max_bytes` | `512` | int, 256..65536 |
| `chunk_overlap_bytes` | `64` | int, 0..`chunk_max_bytes // 2` |
| `chunk_min_body_bytes` | `2048` | int, >= `chunk_max_bytes` |
| `rerank_max_chunks_per_doc` | `8` | int, 1..64 |
| `rerank_max_chunks_total` | `200` | int, >= `rerank_max_chunks_per_doc`, <= 4096 |

Invalid values raise `ValueError` from the parser, like every existing knob
— a misconfigured retrieval path must be loud, never silently degraded.
`chunk_enabled = false` restores the pre-T-215 single-vector path exactly.

## 9. Degradation

Chunking is pure text handling: it has no model, no network, no file
access, so it adds no new failure mode. The existing contracts hold
unchanged:

- Chunk embedding failure → the scorer's warn-once, return `{}`, gate runs
  BM25 for that query.
- `ChunkedReranker` failure (crash, wrong length, non-finite) → the gate's
  existing `_apply_rerank` returns `None` and keeps the Stage-5 order, with
  `rerank_degraded` set for the caller.
- A pathological body (no whitespace, one enormous line) still terminates:
  step 3 cuts at the byte limit when no whitespace boundary exists.

## 10. Testing

Unit (stdlib, no model): splitter boundaries and determinism, overlap
content and its whitespace cut, oversized single block, no-whitespace blob,
threshold behavior (one chunk below, many above), CJK bodies counted in
bytes, empty and whitespace-only bodies.

Scorer with a stub embedder: max-pooling picks the best chunk, an unchanged
body re-embeds nothing, editing one paragraph re-embeds only the affected
chunks, `chunk_enabled = false` reproduces the single-vector scores exactly.

`ChunkedReranker` with a stub reranker: max per doc, per-doc cap, total cap
with at-least-one-chunk-per-doc, wrong-length and crash paths reach the
gate's degradation, and the returned list length always equals the input
doc count (the protocol contract the gate validates).

Ratchet: the committed gold-sets keep their frozen floors — the assets are
short, so the single-chunk path must produce identical numbers.

## 11. Measurement plan

Quality is decided by measurement, in this order, each recorded in
`benchmarks/HISTORY.md`:

1. **Committed gold-sets** (`relevance`, `calibration`, fused and fused +
   rerank): must equal the frozen floors. Any movement here is a bug in the
   threshold path, not a tuning result.
2. **LOCOMO 600-query sample, chunked vector channel only** (minutes, no
   cross-encoder): the recall thesis. Expectation to confirm or refute —
   fused MRR rises from 0.591 toward BM25's 0.729 and recall@5 rises from
   0.716.
3. **Parameter check on the same sample**: `chunk_max_bytes` at 1024 / 1536
   / 2560 with overlap held at one eighth. Cheap because it is
   embedding-only, and it pins the default with data instead of taste.
4. **Chunked rerank** on the sample that step 2 and 3 used, for both
   `--backend none --rerank` and `--backend local --rerank`. Cost scales
   with chunks per doc (LOCOMO averages ~2–3), so the sample may shrink to
   300 queries; whatever is run gets its n and seed published.

Published numbers state the sample size, the seed, and both chunk caps.
Floors move only for the committed gold-sets, never for LOCOMO (an external
set stays a measurement, not a gate).

## 12. Decisions made

1. **Caller-side only** — the alternative (chunks as gate candidates, then
   collapse to assets) touches BM25, every Stage-5 multiplier, the budget
   pack, and every tie-break rule, for no measurable gain over max-pooling
   at the boundary. Rejected on blast radius.
2. **Default on, above a byte threshold** (maintainer decision, 2026-07-26)
   — short primers keep today's exact behavior, long assets get the fix
   without a config edit nobody would make.
3. **Max-pooling** over mean or sum: the retrieval question is containment.
4. **Byte budgets with the repo's existing token estimator** rather than a
   model tokenizer: keeps `chunking.py` dependency-free and correct for the
   remote backend, where no local tokenizer exists.
5. **Overlap on, small** (one eighth): seam-straddling facts are a real
   failure mode; large overlap costs embedding time and inflates
   near-duplicate chunk scores.
6. **BM25 unchanged** — it wins on long docs today.

## 13. Open questions

- ~~The default `chunk_max_bytes` is 1536 pending step 3~~ **Settled
  2026-07-26**: the sweep (384/512/768/1024/1536/2560 on the LOCOMO
  600-query sample) put 384 and 512 in a tie inside the sampling interval
  and 1536+ clearly behind, so the default is **512 bytes** with 64-byte
  overlap — the cheaper of the two tied sizes at 28% fewer chunks per
  asset. `chunk_min_body_bytes` stays 2048, decoupled from the chunk size,
  because that is where the models stop seeing a whole body. Numbers in
  `benchmarks/BENCHMARKS.md`.
- LOCOMO's BM25 tokenizer is `[a-z0-9]+`, so Chinese bodies get no lexical
  channel at all. Out of scope here, but it belongs on the board as its own
  task rather than being folded into chunking.
