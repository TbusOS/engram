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
before it helps transcripts. Rerank rows land when the measurement run
completes (cross-encoder over 1,973 x top-20 long docs is hours of CPU).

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
