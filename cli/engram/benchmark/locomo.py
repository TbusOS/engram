"""LOCOMO dataset -> retrieval-harness adapter (T-187).

LOCOMO (Maharana et al., ACL 2024) is a public benchmark of very long
multi-session conversations with QA pairs whose ``evidence`` fields
point at dialogue turns. This adapter maps it onto engram's existing
harness — one Memory asset per conversation *session* (engram's
retrieval granularity), one gold-set line per answerable question whose
``relevant`` set is the sessions owning its evidence turns — so
``python -m engram.benchmark`` measures LOCOMO with zero runner changes:

    python -m engram.benchmark.locomo --input locomo10.json --out benchmarks/locomo/generated
    python -m engram.benchmark --store benchmarks/locomo/generated/store \\
        --goldset benchmarks/locomo/generated/goldset.jsonl --backend local --rerank

What this measures — and honestly does not: these are *retrieval-stage*
metrics (did the gate surface the evidence sessions). Published
mem0 / Zep / Letta LOCOMO numbers are *answer accuracy* from a full
retrieve-generate-judge loop — a different protocol; the two are not
directly comparable and the README scoreboard labels them as such.

Adversarial questions (category 5) are unanswerable by design and carry
no evidence — they are skipped and counted, not silently dropped. The
generated store is a dataset derivative and is never committed
(``benchmarks/locomo/.gitignore``); tests use synthetic schema-shaped
fixtures only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from engram.benchmark.runner import GoldQuery

__all__ = [
    "CATEGORY_NAMES",
    "AssetDoc",
    "ConvertedSample",
    "MaterializeSummary",
    "convert_sample",
    "goldset_line",
    "main",
    "materialize",
    "parse_session_datetime",
    "render_asset",
]

# LOCOMO category ids -> names (the paper's five question types).
CATEGORY_NAMES = {
    1: "multi-hop",
    2: "temporal",
    3: "open-domain",
    4: "single-hop",
    5: "adversarial",
}

# Unparseable session dates fall back to the runner's fixed "now" so the
# harness stays deterministic (no wall-clock dependence).
FALLBACK_DATE = date(2026, 1, 1)

_SESSION_KEY = re.compile(r"^session_(\d+)$")
_ID_SAFE = re.compile(r"[^A-Za-z0-9_-]")


def sanitize_id(raw: str) -> str:
    """Dataset ids become filenames: strip everything path-like.

    A crafted ``sample_id`` / session id containing ``../`` must not
    write outside the generated store. Real dataset ids are plain
    (``conv-26``, hash strings), so collisions after substitution are
    a non-concern.
    """
    return _ID_SAFE.sub("-", raw) or "id"


@dataclass(frozen=True)
class AssetDoc:
    asset_id: str
    name: str
    body: str
    updated: date


@dataclass(frozen=True)
class ConvertedSample:
    assets: tuple[AssetDoc, ...]
    queries: tuple[GoldQuery, ...]
    skipped_no_evidence: int
    skipped_bad_evidence: int


@dataclass(frozen=True)
class MaterializeSummary:
    n_assets: int
    n_queries: int
    skipped: int


def parse_session_datetime(raw: str) -> date | None:
    """Parse LOCOMO's ``"1:56 pm on 8 May, 2023"`` shape into a date."""
    text = raw.split(" on ", 1)[-1].strip()
    for fmt in ("%d %B, %Y", "%d %B %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def convert_sample(sample: dict[str, Any]) -> ConvertedSample:
    """Convert one LOCOMO conversation into assets + gold queries."""
    sample_id = sanitize_id(str(sample.get("sample_id", "sample")))
    conversation = sample.get("conversation", {})

    session_numbers = sorted(
        int(m.group(1))
        for key in conversation
        if (m := _SESSION_KEY.match(key)) and isinstance(conversation[key], list)
    )

    assets: list[AssetDoc] = []
    dia_to_session: dict[str, str] = {}
    for n in session_numbers:
        turns = conversation[f"session_{n}"]
        asset_id = f"local/{sample_id}_session_{n}"
        lines: list[str] = []
        for turn in turns:
            if not isinstance(turn, dict):
                continue
            speaker = str(turn.get("speaker", "?"))
            text = str(turn.get("text", "")).strip()
            if not text:
                continue
            lines.append(f"{speaker}: {text}")
            dia_id = turn.get("dia_id")
            if dia_id:
                dia_to_session[str(dia_id)] = asset_id
        if not lines:
            continue
        updated = (
            parse_session_datetime(str(conversation.get(f"session_{n}_date_time", "")))
            or FALLBACK_DATE
        )
        assets.append(
            AssetDoc(
                asset_id=asset_id,
                name=f"{sample_id} session {n}",
                body="\n\n".join(lines),
                updated=updated,
            )
        )

    queries: list[GoldQuery] = []
    skipped_no_evidence = 0
    skipped_bad_evidence = 0
    for qa in sample.get("qa", []):
        question = str(qa.get("question", "")).strip()
        evidence = qa.get("evidence") or []
        if not question or not evidence:
            skipped_no_evidence += 1
            continue
        relevant = {
            dia_to_session[str(e)] for e in evidence if str(e) in dia_to_session
        }
        # Strict: any unresolvable evidence id disqualifies the question —
        # scoring against half its evidence would inflate the metrics.
        if not relevant or any(str(e) not in dia_to_session for e in evidence):
            skipped_bad_evidence += 1
            continue
        category = CATEGORY_NAMES.get(qa.get("category"), "uncategorized")
        queries.append(
            GoldQuery(query=question, relevant=relevant, difficulty=category)
        )

    return ConvertedSample(
        assets=tuple(assets),
        queries=tuple(queries),
        skipped_no_evidence=skipped_no_evidence,
        skipped_bad_evidence=skipped_bad_evidence,
    )


def render_asset(doc: AssetDoc) -> str:
    day = doc.updated.isoformat()
    return (
        "---\n"
        f"name: {doc.name}\n"
        f"description: LOCOMO transcript {doc.name} ({day})\n"
        "type: project\n"
        "scope: project\n"
        "enforcement: default\n"
        f"created: {day}\n"
        f"updated: {day}\n"
        "---\n\n"
        f"{doc.body}\n"
    )


def goldset_line(q: GoldQuery) -> str:
    return json.dumps(
        {
            "query": q.query,
            "relevant": sorted(q.relevant),
            "difficulty": q.difficulty,
        },
        ensure_ascii=False,
    )


def materialize(samples: list[dict[str, Any]], out_dir: Path) -> MaterializeSummary:
    """Write the harness store + gold-sets for ``samples`` under ``out_dir``.

    Layout: ``store/local/*.md``, ``goldset.jsonl`` (all questions), and
    one ``goldset_<category>.jsonl`` per category for breakdowns.
    """
    local = out_dir / "store" / "local"
    local.mkdir(parents=True, exist_ok=True)

    n_assets = 0
    all_queries: list[GoldQuery] = []
    skipped = 0
    for sample in samples:
        converted = convert_sample(sample)
        for doc in converted.assets:
            filename = doc.asset_id.removeprefix("local/") + ".md"
            (local / filename).write_text(render_asset(doc), encoding="utf-8")
            n_assets += 1
        all_queries.extend(converted.queries)
        skipped += converted.skipped_no_evidence + converted.skipped_bad_evidence

    header = (
        "# Generated from the LOCOMO dataset by engram.benchmark.locomo — "
        "do not commit (dataset derivative).\n"
    )
    (out_dir / "goldset.jsonl").write_text(
        header + "".join(goldset_line(q) + "\n" for q in all_queries),
        encoding="utf-8",
    )
    for category in sorted({q.difficulty for q in all_queries}):
        subset = [q for q in all_queries if q.difficulty == category]
        (out_dir / f"goldset_{sanitize_id(category)}.jsonl").write_text(
            header + "".join(goldset_line(q) + "\n" for q in subset),
            encoding="utf-8",
        )

    return MaterializeSummary(
        n_assets=n_assets, n_queries=len(all_queries), skipped=skipped
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m engram.benchmark.locomo",
        description="Convert the LOCOMO dataset into the retrieval-harness layout.",
    )
    parser.add_argument("--input", required=True, type=Path, help="locomo10.json")
    parser.add_argument("--out", required=True, type=Path, help="output directory")
    args = parser.parse_args(argv)

    if not args.input.is_file():
        print(f"error: dataset not found: {args.input}", file=sys.stderr)
        return 2
    try:
        samples = json.loads(args.input.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        print(f"error: invalid dataset JSON: {exc}", file=sys.stderr)
        return 2
    if not isinstance(samples, list):
        print("error: expected a top-level JSON array of conversations", file=sys.stderr)
        return 2

    summary = materialize(samples, args.out)
    print(
        f"conversations={len(samples)} assets={summary.n_assets} "
        f"queries={summary.n_queries} skipped={summary.skipped}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
