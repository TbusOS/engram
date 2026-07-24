"""LongMemEval dataset -> retrieval-harness adapter (T-187).

LongMemEval (Wu et al., ICLR 2025) evaluates long-term chat memory: each
question ships a haystack of timestamped chat sessions and
``answer_session_ids`` marking the sessions holding the evidence. The
adapter emits one Memory asset per distinct haystack session and one
gold-set line per question with evidence, so the existing runner
measures it unchanged:

    python -m engram.benchmark.longmemeval --input longmemeval_s.json \\
        --out benchmarks/longmemeval/generated
    python -m engram.benchmark --store benchmarks/longmemeval/generated/store \\
        --goldset benchmarks/longmemeval/generated/goldset.jsonl --backend local

Same honesty note as the LOCOMO adapter: these are retrieval-stage
metrics, not the answer-accuracy protocol other systems publish.
Abstention questions (the right answer is "that was never said") have
no evidence sessions — skipped and counted, since retrieval metrics
cannot express them. Generated output is a dataset derivative and is
never committed; tests use synthetic schema-shaped fixtures.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from engram.benchmark.locomo import (
    AssetDoc,
    MaterializeSummary,
    goldset_line,
    render_asset,
    sanitize_id,
)
from engram.benchmark.runner import GoldQuery

__all__ = [
    "ConvertedQuestions",
    "convert_questions",
    "main",
    "materialize",
    "parse_haystack_date",
]

FALLBACK_DATE = date(2026, 1, 1)


@dataclass(frozen=True)
class ConvertedQuestions:
    assets: tuple[AssetDoc, ...]
    queries: tuple[GoldQuery, ...]
    skipped_no_evidence: int
    skipped_bad_evidence: int


def parse_haystack_date(raw: str) -> date | None:
    """Parse LongMemEval's ``"2023/05/01 (Mon) 10:00"`` shape."""
    head = raw.strip().split(" ", 1)[0]
    try:
        return datetime.strptime(head, "%Y/%m/%d").date()
    except ValueError:
        return None


def convert_questions(questions: list[dict[str, Any]]) -> ConvertedQuestions:
    """Convert LongMemEval questions into deduplicated assets + queries.

    Haystack sessions repeat across questions (same ``haystack_session_id``);
    the first occurrence wins — the dataset repeats identical content.
    """
    assets: dict[str, AssetDoc] = {}
    queries: list[GoldQuery] = []
    skipped_no_evidence = 0
    skipped_bad_evidence = 0

    for q in questions:
        session_ids = [sanitize_id(str(s)) for s in q.get("haystack_session_ids", [])]
        sessions = q.get("haystack_sessions", [])
        dates = q.get("haystack_dates", [])
        for pos, session_id in enumerate(session_ids):
            asset_id = f"local/{session_id}"
            if asset_id in assets or pos >= len(sessions):
                continue
            lines = [
                f"{turn.get('role', '?')!s}: {str(turn.get('content', '')).strip()}"
                for turn in sessions[pos]
                if isinstance(turn, dict) and str(turn.get("content", "")).strip()
            ]
            if not lines:
                continue
            updated = (
                parse_haystack_date(str(dates[pos])) if pos < len(dates) else None
            ) or FALLBACK_DATE
            assets[asset_id] = AssetDoc(
                asset_id=asset_id,
                name=f"session {session_id}",
                body="\n\n".join(lines),
                updated=updated,
            )

        question = str(q.get("question", "")).strip()
        answer_ids = [sanitize_id(str(s)) for s in q.get("answer_session_ids", [])]
        if not question or not answer_ids:
            skipped_no_evidence += 1
            continue
        relevant = {f"local/{s}" for s in answer_ids}
        if not relevant.issubset(assets.keys()):
            # Evidence session absent (or content-empty) in every haystack
            # seen SO FAR — the check runs at question-processing time, so
            # it can only drop a query, never poison the gold-set. Real
            # data repeats identical session content across questions.
            skipped_bad_evidence += 1
            continue
        queries.append(
            GoldQuery(
                query=question,
                relevant=relevant,
                difficulty=str(q.get("question_type", "unknown")),
            )
        )

    return ConvertedQuestions(
        assets=tuple(assets.values()),
        queries=tuple(queries),
        skipped_no_evidence=skipped_no_evidence,
        skipped_bad_evidence=skipped_bad_evidence,
    )


def materialize(questions: list[dict[str, Any]], out_dir: Path) -> MaterializeSummary:
    """Write the harness store + gold-sets under ``out_dir``."""
    converted = convert_questions(questions)
    local = out_dir / "store" / "local"
    local.mkdir(parents=True, exist_ok=True)
    for doc in converted.assets:
        filename = doc.asset_id.removeprefix("local/") + ".md"
        (local / filename).write_text(render_asset(doc), encoding="utf-8")

    header = (
        "# Generated from the LongMemEval dataset by engram.benchmark.longmemeval — "
        "do not commit (dataset derivative).\n"
    )
    (out_dir / "goldset.jsonl").write_text(
        header + "".join(goldset_line(q) + "\n" for q in converted.queries),
        encoding="utf-8",
    )
    for question_type in sorted({q.difficulty for q in converted.queries}):
        subset = [q for q in converted.queries if q.difficulty == question_type]
        (out_dir / f"goldset_{sanitize_id(question_type)}.jsonl").write_text(
            header + "".join(goldset_line(q) + "\n" for q in subset),
            encoding="utf-8",
        )

    return MaterializeSummary(
        n_assets=len(converted.assets),
        n_queries=len(converted.queries),
        skipped=converted.skipped_no_evidence + converted.skipped_bad_evidence,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m engram.benchmark.longmemeval",
        description="Convert the LongMemEval dataset into the retrieval-harness layout.",
    )
    parser.add_argument(
        "--input", required=True, type=Path, help="longmemeval_s.json / _m.json"
    )
    parser.add_argument("--out", required=True, type=Path, help="output directory")
    args = parser.parse_args(argv)

    if not args.input.is_file():
        print(f"error: dataset not found: {args.input}", file=sys.stderr)
        return 2
    try:
        questions = json.loads(args.input.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        print(f"error: invalid dataset JSON: {exc}", file=sys.stderr)
        return 2
    if not isinstance(questions, list):
        print("error: expected a top-level JSON array of questions", file=sys.stderr)
        return 2

    summary = materialize(questions, args.out)
    print(
        f"questions={len(questions)} assets={summary.n_assets} "
        f"queries={summary.n_queries} skipped={summary.skipped}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
