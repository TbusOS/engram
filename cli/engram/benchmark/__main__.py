"""``python -m engram.benchmark`` — run the retrieval benchmark from the shell.

The unit-test ratchet (tests/benchmarks/test_ratchet.py) freezes the
deterministic ``backend = none`` floor; this entry exists so the CI
benchmark job — and anyone reproducing our numbers — can run the same
harness against a real embedding model:

    python -m engram.benchmark --store benchmarks/retrieval/store \\
        --goldset benchmarks/retrieval/goldset.jsonl \\
        --backend local --embed-model intfloat/multilingual-e5-large --json

``--backend local`` needs ``pip install engram[ml]`` and downloads the
model on first use; ``--backend none`` is stdlib-only and deterministic.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from engram.benchmark.runner import VectorScoresFn, run_retrieval_benchmark


def _build_scorer_fn(backend: str, embed_model: str | None) -> VectorScoresFn | None:
    if backend == "none":
        return None
    from engram.relevance.semantic.config import SemanticConfig
    from engram.relevance.semantic.scoring import SemanticScorer

    if embed_model:
        cfg = SemanticConfig(backend=backend, embed_model=embed_model)
    else:
        cfg = SemanticConfig(backend=backend)
    return SemanticScorer(cfg).vector_scores


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m engram.benchmark",
        description="Run the retrieval benchmark over a fixture store + gold-set.",
    )
    parser.add_argument("--store", required=True, type=Path, help="fixture store dir")
    parser.add_argument("--goldset", required=True, type=Path, help="gold-set .jsonl")
    parser.add_argument(
        "--backend",
        choices=("none", "local"),
        default="none",
        help="none = BM25 only (deterministic); local = fused with the embed model",
    )
    parser.add_argument(
        "--embed-model",
        default=None,
        help="embedding model for --backend local (default: the config default)",
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    if not args.goldset.is_file():
        print(f"error: gold-set not found: {args.goldset}", file=sys.stderr)
        return 2
    if not (args.store / "local").is_dir():
        print(f"error: fixture store not found: {args.store}", file=sys.stderr)
        return 2

    try:
        fn = _build_scorer_fn(args.backend, args.embed_model)
        report = run_retrieval_benchmark(args.store, args.goldset, fn)
    except ImportError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        payload = {"backend": args.backend, "embed_model": args.embed_model}
        payload.update(asdict(report))
        print(json.dumps(payload, indent=2))
    else:
        print(f"backend={args.backend} n={report.n_queries}")
        print(f"recall@5  = {report.recall_at_5:.3f}")
        print(f"recall@10 = {report.recall_at_10:.3f}")
        print(f"MRR@10    = {report.mrr_at_10:.3f}")
        print(f"nDCG@10   = {report.ndcg_at_10:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
