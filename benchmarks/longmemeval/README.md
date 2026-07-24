# LongMemEval — retrieval-stage benchmark (T-187)

[LongMemEval](https://github.com/xiaowu0162/LongMemEval) (Wu et al.,
ICLR 2025): 500 questions over haystacks of timestamped chat sessions;
each question's `answer_session_ids` mark the evidence sessions. The
adapter emits one Memory asset per distinct haystack session and one
gold-set line per question with evidence; abstention questions (the
right behavior is refusing to answer) carry no evidence sessions and
are skipped with a count — retrieval metrics cannot express them.

**Protocol note:** retrieval-stage metrics only, same caveat as
`benchmarks/locomo/README.md` — not comparable with published
answer-accuracy numbers.

## Reproduce

```bash
# 1. Fetch longmemeval_s.json (larger download; see the LongMemEval repo
#    for the current distribution — Hugging Face `xiaowu0162/longmemeval`)
mkdir -p benchmarks/longmemeval/data

# 2. Convert
python -m engram.benchmark.longmemeval \
    --input benchmarks/longmemeval/data/longmemeval_s.json \
    --out benchmarks/longmemeval/generated

# 3. Measure
G=benchmarks/longmemeval/generated
python -m engram.benchmark --store $G/store \
    --goldset $G/goldset.jsonl --backend local --rerank --json
```

Numbers land in `benchmarks/BENCHMARKS.md` when measured; the adapter +
tests ship first so anyone can reproduce independently.
