# Retrieval Benchmarks

Retrieval quality of the Relevance Gate over a committed gold-set
(`benchmarks/retrieval/`) — so quality is a number that only improves, not a
vibe. Design: `docs/superpowers/specs/2026-06-27-retrieval-quality-design.md`.

Reproduce with the ratchet test `tests/benchmarks/test_ratchet.py`, or from the shell:

```bash
python -m engram.benchmark --store benchmarks/retrieval/store \
    --goldset benchmarks/retrieval/goldset.jsonl --backend none --json

# semantic (needs `pip install engram[ml]`; downloads the model on first run)
python -m engram.benchmark --store benchmarks/retrieval/store \
    --goldset benchmarks/retrieval/goldset.jsonl \
    --backend local --embed-model intfloat/multilingual-e5-large --json

# full stack: fused + Stage 5.5 cross-encoder rerank (T-151r)
python -m engram.benchmark --store benchmarks/retrieval/store \
    --goldset benchmarks/retrieval/goldset.jsonl \
    --backend local --rerank --json
```

The CI job `.github/workflows/benchmark.yml` runs both and publishes the
numbers to the run summary; the unit-test ratchet freezes the `backend = none`
floor on every push.

Two gold-sets over one 18-doc store:

- **relevance** (`goldset.jsonl`, n=10): 6 hard (paraphrase) + 4 easy (lexical).
- **calibration** (`goldset_calibration.jsonl`, n=5): 3 scope + 2 temporal
  queries over docs that vary scope (org/user/project) and date — exercises the
  Stage-5 multiplier composition the relevance set's uniform docs cannot.

## Results

| Date | Gold-set | Backend | recall@5 | recall@10 | MRR@10 | nDCG@10 | n |
|------|----------|---------|----------|-----------|--------|---------|---|
| 2026-07-24 | relevance | **local + rerank (jina + bge-reranker-base — the full stack)** | **1.000** | **1.000** | **0.950** | **0.963** | 10 |
| 2026-07-24 | calibration | local + rerank (jina + bge-reranker-base) | 0.600 | 0.600 | 0.600 | 0.600 | 5 |
| 2026-07-24 | relevance | none + rerank (BM25 + bge-reranker-base) | 0.800 | 0.800 | 0.750 | 0.763 | 10 |
| 2026-07-24 | calibration | none + rerank (BM25 + bge-reranker-base) | 0.600 | 0.600 | 0.600 | 0.600 | 5 |
| 2026-07-04 | relevance | **local (jina-v2-base-zh, CI — selected)** | 0.900 | 1.000 | 0.781 | 0.833 | 10 |
| 2026-07-04 | calibration | **local (jina-v2-base-zh, CI — selected)** | 0.600 | 0.600 | 0.600 | 0.600 | 5 |
| 2026-07-04 | relevance | local (e5-large, CI) | 0.900 | 1.000 | 0.746 | 0.808 | 10 |
| 2026-07-04 | relevance | local (bge-small-en, CI) | 0.900 | 0.900 | 0.750 | 0.789 | 10 |
| 2026-07-04 | calibration | local (e5-large, CI) | 0.600 | 0.600 | 0.600 | 0.600 | 5 |
| 2026-07-04 | calibration | local (bge-small-en, CI) | 0.600 | 0.600 | 0.600 | 0.600 | 5 |
| 2026-06-29 | relevance | none (BM25) | 0.800 | 0.800 | 0.670 | 0.702 | 10 |
| 2026-06-29 | relevance | local (proxy) | 0.900 | 0.900 | 0.750 | 0.789 | 10 |
| 2026-06-29 | calibration | none (BM25) | 0.600 | 0.600 | 0.500 | 0.526 | 5 |
| 2026-06-29 | calibration | local (proxy) | 0.600 | 0.600 | 0.600 | 0.600 | 5 |
| 2026-06-27 | relevance | none (BM25, 12-doc) | 0.800 | 0.800 | 0.675 | 0.706 | 10 |

Backend: `none` = lexical BM25 only (zero-dependency default; the ratchet floor).
The three 2026-07-04 `local` rows are the model-selection fly-off, all measured
on GitHub Actions with fastembed 0.8 (runs 28693853722 / 28694107407 /
28694108566; the fastembed version matters — 0.6 changed e5-family pooling from
CLS to mean, hence the `fastembed>=0.8` floor in the `ml` extra).

**Selection (2026-07-04): `jinaai/jina-embeddings-v2-base-zh`** — best MRR@10
(0.781) and nDCG@10 (0.833) with perfect recall@10, and it dominates on every
tie-breaker from the design spec §12: Apache-2.0 (vs MIT is fine too, but jina
also wins the metrics), zh+en bilingual (engram's audience), 8192-token context
(vs e5's 512 — long memory bodies embed whole), ~320 MB (a third of e5-large),
fastembed-native (works out of the box, no custom ONNX export). The official
semantic floors are committed in `floor_semantic.json`; the benchmark workflow
gates on them whenever it runs the selected model. `local (proxy)` = the
earlier dev preview with cached `bge-small-en-v1.5`. The 2026-06-27 row is the
pre-expansion 12-doc baseline, kept for history.

**Rerank (2026-07-24, T-151r): Stage 5.5 cross-encoder over the top-20** —
measured with the same harness, fastembed 0.8, `BAAI/bge-reranker-base` (the
only fastembed-native commercially-licensed cross-encoder). The predicted
largest lift landed: full stack relevance MRR@10 0.781 → **0.950** (9 of 10
queries rank the relevant doc first), nDCG@10 0.833 → **0.963**, recall@5
0.900 → **1.000**. The isolation run (`--backend none --rerank`) shows the
rerank alone lifts BM25 MRR 0.670 → 0.750 but cannot recover recall (0.800 —
a reranker only reorders what recall already surfaced): recall belongs to the
vector channel, precision-at-top to the cross-encoder, which is exactly the
two-stage design. Calibration is unchanged (0.600 across semantic modes) —
rerank-score ties settle by scope/enforcement, so the Stage-5 multiplier
discipline survives reranking. Full-stack floors frozen in
`floor_semantic.json` (`relevance_rerank` / `calibration_rerank`).

## LOCOMO (external, retrieval-stage) — 2026-07-24

Public-benchmark results via the LOCOMO adapter (`benchmarks/locomo/`,
T-187): 10 conversations → 272 session assets (pooled into ONE store —
strictly harder than the official per-conversation protocol, and how a
real engram store works), 1,973 evidence-bearing questions. These are
**retrieval-stage** metrics (did the gate surface the evidence
sessions); published mem0 / Zep / Letta LOCOMO numbers are *answer
accuracy* from a retrieve-generate-judge loop — a different protocol,
not directly comparable.

| Config | Gold-set | recall@5 | recall@10 | MRR@10 | nDCG@10 | n |
|---|---|---|---|---|---|---|
| BM25 | ALL | 0.827 | 0.898 | 0.735 | 0.761 | 1973 |
| BM25 | single-hop | 0.925 | 0.963 | 0.790 | 0.832 | 840 |
| BM25 | multi-hop | 0.508 | 0.673 | 0.582 | 0.530 | 278 |
| BM25 | temporal | 0.822 | 0.913 | 0.698 | 0.743 | 320 |
| BM25 | open-domain | 0.537 | 0.659 | 0.506 | 0.505 | 89 |
| BM25 | adversarial (evidence-bearing) | 0.904 | 0.953 | 0.798 | 0.836 | 446 |
| fused (jina) | ALL | 0.723 | 0.848 | 0.599 | 0.644 | 1973 |

**The honest headline: BM25 beats the fused channel on LOCOMO** (ALL
MRR 0.735 vs 0.599) — the opposite of the committed gold-set, and the
measurement is the point. LOCOMO assets are multi-thousand-token
conversation transcripts; one embedding vector over a transcript
covering dozens of topics dilutes into mush, while the questions are
named-entity factual lookups where BM25's exact term match excels.
engram's real memories are short curated primers (where fused wins
decisively, see above) — but this pins the actionable conclusion for
long-document corpora: the vector channel needs **chunk-level recall**
before it helps transcripts.

### LOCOMO + rerank (2026-07-25) — measured on a 600-query sample

A cross-encoder pass over the whole gold-set is 1,973 x top-20 = 39,460
forward passes per configuration, measured at 620 ms each on an 8-core
laptop (threads 4 / 8 / default all land within 6% — ONNX stops scaling
past 4 threads; batch_size 64 already covers top-20). Four configurations
that way is ~27 CPU-hours, so these rows are a **stratified sample of 600
of the 1,973 questions** (`--sample 600 --seed 20260725`), each category
keeping its share, all four configurations scored on the identical subset.

Sample fidelity, BM25 on 600 vs the full 1,973 above:
0.828/0.904/0.729/0.757 vs 0.827/0.898/0.735/0.761 — every metric within
0.007.

| Config | recall@5 | recall@10 | MRR@10 | nDCG@10 |
|---|---|---|---|---|
| **BM25** | **0.828** | **0.904** | **0.729** | **0.757** |
| BM25 + rerank | 0.755 | 0.844 | 0.702 | 0.718 |
| fused (jina) | 0.716 | 0.838 | 0.591 | 0.635 |
| fused + rerank | 0.741 | 0.818 | 0.694 | 0.706 |

MRR@10 per category (n of the sample in brackets):

| Category | BM25 | BM25+rerank | fused | fused+rerank | rerank effect |
|---|---|---|---|---|---|
| single-hop (255) | **0.789** | 0.693 | 0.620 | 0.684 | −0.096 |
| multi-hop (85) | 0.561 | **0.673** | 0.566 | 0.649 | **+0.112** |
| temporal (97) | 0.667 | **0.722** | 0.553 | 0.717 | **+0.055** |
| open-domain (27) | **0.559** | 0.546 | 0.417 | 0.556 | −0.013 |
| adversarial (136) | **0.801** | 0.750 | 0.615 | 0.749 | −0.051 |

**Rerank splits by question type, and the split is the finding.** It is a
clear win where ranking needs reasoning across a transcript (multi-hop MRR
+0.112, temporal +0.055, and it rescues fused's open-domain collapse
0.417 → 0.556) and a clear loss where the answer is a proper-name exact
match BM25 already ranked first (single-hop −0.096, adversarial −0.051).
single-hop is 42.5% of the set, so the weighted total still favors plain
BM25 — reported as measured, not as hoped.

The mechanism is the same 512-token ceiling both semantic stages hit:
`bge-reranker-base` truncates at 512 tokens while a LOCOMO session
averages 3,456 characters (max 5,223), so the cross-encoder scores each
session on roughly its first 60% and re-sorts a top-20 that BM25 had
already ordered correctly for name lookups. Recall drops with rerank
(0.904 → 0.844) for the same reason: reordering the top-20 block can push
a correct doc past rank 5 or 10, and a reranker never adds recall.

So the actionable conclusion is one task, not two: **chunk-level
retrieval** — chunk long assets, embed and rerank chunks, score the asset
by its best chunk. That fixes the diluted single vector and the 512-token
rerank window at once. Neither engram default changes on this evidence:
short curated primers (the committed gold-set, and what engram actually
stores) still measure best with fused + rerank.

### Chunk-level retrieval (2026-07-26, T-215) — the deficit was the chunking

Same 600-query sample, same store, vector channel only (no cross-encoder).
`chunk N` is `--chunk-max-bytes N` with overlap at one eighth; "chunks"
is the mean number of chunks an asset splits into.

| Config | recall@5 | recall@10 | MRR@10 | nDCG@10 | chunks/asset |
|---|---|---|---|---|---|
| BM25 (no chunking involved) | 0.828 | 0.904 | **0.729** | 0.757 | — |
| fused, no chunking | 0.716 | 0.838 | 0.591 | 0.635 | 1.0 |
| fused, chunk 384 | **0.834** | **0.923** | 0.722 | **0.759** | 10.0 |
| **fused, chunk 512 (default)** | 0.832 | 0.915 | 0.727 | 0.758 | 7.2 |
| fused, chunk 768 | 0.823 | 0.917 | 0.711 | 0.745 | 4.8 |
| fused, chunk 1024 | 0.823 | 0.909 | 0.715 | 0.745 | 3.6 |
| fused, chunk 1536 | 0.794 | 0.892 | 0.662 | 0.702 | 2.5 |
| fused, chunk 2560 | 0.789 | 0.888 | 0.664 | 0.701 | 1.6 |

**The vector channel does not lose on long transcripts — the whole-asset
embedding did.** Chunked at 512 bytes the fused channel matches BM25 on
precision (MRR 0.727 vs 0.729, nDCG 0.758 vs 0.757) and beats it on recall
(recall@10 0.915 vs 0.904, recall@5 0.832 vs 0.828), against 0.591 MRR for
the same channel one day earlier. Per category (MRR@10) it wins multi-hop
0.603 vs 0.561, temporal 0.709 vs 0.667 and open-domain 0.586 vs 0.559,
and still trails on the proper-name lookups: single-hop 0.773 vs 0.789,
adversarial 0.759 vs 0.801.

The default is 512 because 384 and 512 are tied — every gap between them
is 0.008 or less, inside the sampling interval — and 512 needs 28% fewer
chunks per asset. 1536 and up are decisively worse, which is exactly why
the first guess (1536) was measured instead of shipped.

`chunk_min_body_bytes` stays 2048 and is deliberately *not* tied to the
chunk size: 2048 bytes is where the models stop seeing a whole body, and
nothing measured says a shorter primer gains from being split. The
committed gold-sets (bodies at most 432 bytes) reproduce their frozen
floors exactly with chunking on — fused 0.900/1.000/0.781/0.833, full
stack 1.000/1.000/0.950/0.963 — so this change is inert for short assets
by construction, not by luck.

### Chunked rerank (2026-07-27) — the rerank regressions were truncation

A chunked rerank pass costs ~132 cross-encoder inferences per query (20
docs x 6.6 chunks after the per-doc cap) at a measured 620 ms each, so
this run uses a **300-query stratified sample, seed 20260726**, with every
arm scored on the identical subset and the shipped defaults (512-byte
chunks, 8 chunks per doc, 200 per query).

| Config | recall@5 | recall@10 | MRR@10 | nDCG@10 |
|---|---|---|---|---|
| BM25 | 0.816 | 0.893 | 0.735 | 0.754 |
| fused, no chunking | 0.741 | 0.849 | 0.640 | 0.673 |
| fused, chunked | 0.837 | 0.899 | 0.736 | 0.757 |
| BM25 + rerank, chunked | **0.840** | 0.897 | **0.791** | **0.798** |
| **fused + rerank, chunked (the default stack)** | 0.832 | **0.903** | 0.787 | 0.795 |

MRR@10 per category, against BM25 on the same sample, with the
whole-asset rerank delta from 2026-07-25 for contrast:

| Category | BM25 | + rerank, chunked | delta | delta, whole-asset rerank |
|---|---|---|---|---|
| single-hop (128) | 0.788 | 0.831 | **+0.043** | −0.096 |
| adversarial (68) | 0.769 | 0.860 | **+0.091** | −0.051 |
| multi-hop (42) | 0.577 | 0.662 | **+0.085** | +0.112 |
| temporal (49) | 0.744 | 0.777 | **+0.033** | +0.055 |
| open-domain (13) | 0.504 | 0.509 | +0.005 | −0.013 |

**Rerank is now positive in every category.** The two regressions that
made whole-asset rerank a net loss — proper-name lookups where BM25 was
already right — reverse to solid gains once the cross-encoder reads whole
passages instead of the first 512 tokens of a transcript. Nothing about
the model changed; only what it was allowed to see.

The full default stack on LOCOMO now beats BM25 on every aggregate
metric: recall@5 0.832 vs 0.816, recall@10 0.903 vs 0.893, MRR 0.787 vs
0.735, nDCG 0.795 vs 0.754.

Two honest caveats. The vector channel adds little on top of a chunked
rerank here (BM25 + rerank and fused + rerank are within 0.004 MRR of each
other; fused's edge is recall@10, 0.903 vs 0.897) — on this corpus the
cross-encoder is doing most of the ranking work. And the whole-asset
rerank rows come from the 600-query 20260725 sample while these come from
the 300-query 20260726 one; the shared BM25 anchor differs by 0.006 MRR
between the two, which is the scale of cross-sample noise to keep in mind
when reading the delta column.

## Curated metadata in the lexical channel (2026-07-29, T-218)

A memory's frontmatter `name` and `description` are hand-written summaries
— the best lexical-match material in a store — and retrieval could not see
them. A memory described as "throttling abusive clients" was unfindable by
that phrase unless its body repeated it.

Assets now carry a `lexical_text` (curated metadata + body) that the BM25
channel matches against. Only the body is ever rendered or charged against
the token budget: this changes what matches, never what the model reads.

| Config | recall@5 | recall@10 | MRR@10 | nDCG@10 |
|---|---|---|---|---|
| BM25 relevance, before | 0.800 | 0.800 | 0.670 | 0.702 |
| **BM25 relevance, after** | 0.800 | **0.900** | **0.764** | **0.796** |
| fused relevance, before | 0.900 | 1.000 | 0.781 | 0.833 |
| **fused relevance, after** | **1.000** | 1.000 | **0.858** | **0.893** |
| full stack relevance | 1.000 | 1.000 | 0.950 | 0.963 | 
| calibration (all modes) | 0.600 | 0.600 | 0.600 | 0.600 |

Calibration is unchanged, so the Stage-5 multiplier composition survives.
Both raised floors are frozen (`test_ratchet.py`, `floor_semantic.json`).

### Why the metadata stops at the lexical channel

Feeding the same text to the dense stages was measured, and it is worse.
On the LOCOMO sample, whose adapter-generated descriptions all carry a
date, metadata in the embedder cost **MRR@10 0.727 → 0.671** overall and
**0.709 → 0.570 on temporal queries** — every asset became slightly
date-relevant. Restricting metadata to BM25 recovers it: 0.716, within
noise of the 0.727 baseline on the same sample.

The asymmetry is the point, and it generalizes beyond engram: **BM25 has
IDF and dense retrieval does not.** Text that repeats across a corpus
costs a lexical index nothing — every document carries it, so it carries
no information — while in an embedding it pulls every vector toward a
common direction and manufactures systematic false positives. Metadata
that is safe to index is not automatically safe to embed.

On the committed gold-set the fused gain survives the restriction intact
(0.858 either way) because it arrives through BM25's contribution to the
RRF fusion, not through the vector channel.

One measured trade-off is left on the table: feeding metadata to the
*cross-encoder* as well took the full stack to a perfect
1.000/1.000/1.000/1.000 on the committed relevance set. That configuration
ships only when its LOCOMO rerank arm has been measured too (T-219) — a
flagship number is not a reason to ship an unmeasured default.

## Reading the baselines

**Relevance** — BM25 misses the two zero-overlap paraphrase queries entirely
("throttling abusive clients" → rate-limit doc; "major customer-facing outage" →
postmortem doc) and ranks the auth doc 4th against lexical distractors. The
semantic layer recovers both (recall 0.80→0.90, MRR 0.67→0.75).

**Calibration** — scope queries check that a more-relevant low-scope (org, 0.8)
doc still beats a less-relevant high-scope (project, 1.5) distractor, and that
project wins genuine near-ties; temporal queries check the recency boost. These
proved the fused-base calibration (harmonic rank: raw-RRF scope MRR 0.33 → 1.00).
BM25 leaves headroom (0.50 MRR) the semantic layer lifts.
