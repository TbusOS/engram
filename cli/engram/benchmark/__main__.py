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
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING

from engram.benchmark.runner import VectorScoresFn, run_retrieval_benchmark_grouped
from engram.relevance.semantic.base import Reranker

if TYPE_CHECKING:
    from engram.relevance.semantic.config import SemanticConfig


def _scorer_config(
    backend: str,
    embed_model: str | None,
    *,
    chunk_enabled: bool = True,
    chunk_max_bytes: int | None = None,
) -> SemanticConfig:
    """Benchmark scorer config.

    The persistent embedding cache is disabled so measurements come from the
    model, not whatever a previous run left in ~/.engram/cache (hermetic
    harness, same reason the ratchet pins fastembed). The chunk knobs (T-215)
    are exposed so the size sweep in the design's measurement plan runs
    through the same code path production uses.
    """
    from engram.relevance.semantic.config import SemanticConfig

    kwargs: dict[str, object] = {
        "backend": backend,
        "embed_cache_enabled": False,
        "chunk_enabled": chunk_enabled,
    }
    if embed_model:
        kwargs["embed_model"] = embed_model
    if chunk_max_bytes is not None:
        kwargs["chunk_max_bytes"] = chunk_max_bytes
        # Overlap and the split threshold follow the chunk size, so a sweep
        # varies one dimension instead of three.
        kwargs["chunk_overlap_bytes"] = chunk_max_bytes // 8
        kwargs["chunk_min_body_bytes"] = chunk_max_bytes
    return SemanticConfig(**kwargs)  # type: ignore[arg-type]


def _build_scorer_fn(
    backend: str,
    embed_model: str | None,
    *,
    chunk_enabled: bool = True,
    chunk_max_bytes: int | None = None,
) -> VectorScoresFn | None:
    if backend == "none":
        return None
    from engram.relevance.semantic.scoring import SemanticScorer

    return SemanticScorer(
        _scorer_config(
            backend,
            embed_model,
            chunk_enabled=chunk_enabled,
            chunk_max_bytes=chunk_max_bytes,
        )
    ).vector_scores


def _build_reranker(
    enabled: bool,
    rerank_model: str | None,
    *,
    chunk_enabled: bool = True,
    chunk_max_bytes: int | None = None,
) -> Reranker | None:
    """Build the local cross-encoder for ``--rerank``.

    Independent of ``--backend`` so the harness can isolate the rerank
    lift: ``--backend none --rerank`` measures BM25 + rerank without the
    vector channel; ``--backend local --rerank`` measures the full stack.
    """
    if not enabled:
        return None
    from engram.relevance.semantic.scoring import SemanticScorer

    cfg = _scorer_config(
        "local",
        None,
        chunk_enabled=chunk_enabled,
        chunk_max_bytes=chunk_max_bytes,
    )
    if rerank_model:
        cfg = replace(cfg, rerank_model=rerank_model)
    return SemanticScorer(cfg).reranker()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m engram.benchmark",
        description="Run the retrieval benchmark over a fixture store + gold-set.",
    )
    parser.add_argument("--store", required=True, type=Path, help="fixture store dir")
    parser.add_argument(
        "--goldset",
        required=True,
        type=Path,
        action="append",
        help="gold-set .jsonl (repeatable: one scorer, one embedding pass, "
        "one result line per gold-set — how per-category breakdowns run)",
    )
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
    parser.add_argument(
        "--rerank",
        action="store_true",
        help="Stage 5.5 cross-encoder rerank (works with either --backend; "
        "needs engram[ml] and downloads the rerank model on first use)",
    )
    parser.add_argument(
        "--rerank-model",
        default=None,
        help="cross-encoder model for --rerank (default: the config default)",
    )
    parser.add_argument(
        "--by-difficulty",
        action="store_true",
        help="also report per gold-set category from the same scoring pass "
        "(use instead of passing category gold-sets that are subsets of the "
        "full one — those rank, and rerank, every query twice)",
    )
    parser.add_argument(
        "--sample",
        type=int,
        default=None,
        help="score a stratified sample of N queries instead of the whole "
        "gold-set (bounds an expensive rerank run; report N and --seed)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=0,
        help="sampling seed, so a published sampled number is reproducible",
    )
    parser.add_argument(
        "--no-chunk",
        action="store_true",
        help="disable chunk-level retrieval (T-215) — the pre-chunking "
        "single-vector, head-only-rerank path, for measuring the delta",
    )
    parser.add_argument(
        "--chunk-max-bytes",
        type=int,
        default=None,
        help="chunk size in bytes; overlap (1/8) and the split threshold "
        "follow it, so a sweep varies one dimension",
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    if args.sample is not None and args.sample < 1:
        print("error: --sample must be >= 1", file=sys.stderr)
        return 2
    for gold in args.goldset:
        if not gold.is_file():
            print(f"error: gold-set not found: {gold}", file=sys.stderr)
            return 2
    if not (args.store / "local").is_dir():
        print(f"error: fixture store not found: {args.store}", file=sys.stderr)
        return 2

    try:
        chunk_enabled = not args.no_chunk
        fn = _build_scorer_fn(
            args.backend,
            args.embed_model,
            chunk_enabled=chunk_enabled,
            chunk_max_bytes=args.chunk_max_bytes,
        )
        reranker = _build_reranker(
            args.rerank,
            args.rerank_model,
            chunk_enabled=chunk_enabled,
            chunk_max_bytes=args.chunk_max_bytes,
        )
        if args.rerank and reranker is None:
            # The scorer degrades a non-ImportError build crash to None; for
            # retrieval that is the right call, but the harness must not
            # publish embed-only numbers labeled rerank=true.
            print(
                "error: --rerank requested but the reranker failed to build "
                "(bad model id? see the warning log)",
                file=sys.stderr,
            )
            return 2
        for gold in args.goldset:
            overall, by_difficulty = run_retrieval_benchmark_grouped(
                args.store, gold, fn, reranker, sample=args.sample, seed=args.seed
            )
            rows = [("ALL", overall)]
            if args.by_difficulty:
                rows.extend(by_difficulty.items())
            for name, report in rows:
                if args.json:
                    payload = {
                        "backend": args.backend,
                        "embed_model": args.embed_model,
                        "rerank": bool(args.rerank),
                        "rerank_model": args.rerank_model,
                        "goldset": str(gold),
                        "sample": args.sample,
                        "seed": args.seed,
                        "chunk": chunk_enabled,
                        "chunk_max_bytes": args.chunk_max_bytes,
                    }
                    if args.by_difficulty:
                        payload["difficulty"] = name
                    payload.update(asdict(report))
                    # One compact line per report: machine-splittable output
                    # however many gold-sets one process evaluates.
                    print(json.dumps(payload, ensure_ascii=False))
                else:
                    rerank_note = " rerank=on" if args.rerank else ""
                    category = f" difficulty={name}" if args.by_difficulty else ""
                    print(
                        f"backend={args.backend}{rerank_note} goldset={gold}"
                        f"{category} n={report.n_queries}"
                    )
                    print(f"recall@5  = {report.recall_at_5:.3f}")
                    print(f"recall@10 = {report.recall_at_10:.3f}")
                    print(f"MRR@10    = {report.mrr_at_10:.3f}")
                    print(f"nDCG@10   = {report.ndcg_at_10:.3f}")
    except (ImportError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
