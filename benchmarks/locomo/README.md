# LOCOMO — retrieval-stage benchmark (T-187)

[LOCOMO](https://github.com/snap-research/locomo) (Maharana et al., ACL
2024): 10 very long multi-session conversations, 1,986 QA pairs whose
`evidence` fields point at dialogue turns. The adapter maps one
conversation *session* to one Memory asset and each answerable question
to a gold-set line whose `relevant` set is the sessions owning its
evidence turns; the standard harness then measures recall@k / MRR@10 /
nDCG@10 through the exact production Relevance Gate.

**Protocol note (read before comparing numbers):** these are
*retrieval-stage* metrics — did the gate surface the evidence sessions.
Published mem0 / Zep / Letta LOCOMO scores are *answer accuracy* from a
retrieve-generate-judge loop (an LLM answers, an LLM judges). The two
are not comparable; see the root `benchmarks/BENCHMARKS.md` scoreboard
for both, labeled.

## Reproduce

```bash
# 1. Fetch the dataset (~2.8 MB; not committed — dataset license)
mkdir -p benchmarks/locomo/data
curl -sL -o benchmarks/locomo/data/locomo10.json \
    https://raw.githubusercontent.com/snap-research/locomo/main/data/locomo10.json
# sha256 (2026-07-24): 79fa87e90f04081343b8c8debecb80a9a6842b76a7aa537dc9fdf651ea698ff4
shasum -a 256 benchmarks/locomo/data/locomo10.json

# 2. Convert into the harness layout (272 session assets, 1,973 queries;
#    13 questions skipped: no evidence, or evidence ids that resolve to
#    no turn — counted, never silently dropped)
python -m engram.benchmark.locomo \
    --input benchmarks/locomo/data/locomo10.json \
    --out benchmarks/locomo/generated

# 3. Measure (BM25 is deterministic; local needs `pip install engram[ml]`)
G=benchmarks/locomo/generated
python -m engram.benchmark --store $G/store \
    --goldset $G/goldset.jsonl \
    --goldset $G/goldset_single-hop.jsonl \
    --goldset $G/goldset_multi-hop.jsonl \
    --goldset $G/goldset_temporal.jsonl \
    --goldset $G/goldset_open-domain.jsonl \
    --goldset $G/goldset_adversarial.jsonl \
    --backend local --rerank --json
```

Repeating `--goldset` evaluates every gold-set in one process — the
corpus embeds once, so the per-category breakdown costs one extra
evaluation pass per category, not one embedding pass.

Results live in `benchmarks/BENCHMARKS.md`; every run appends a row to
`benchmarks/HISTORY.md`.
