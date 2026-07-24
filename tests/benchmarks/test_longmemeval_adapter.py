"""Tests for engram.benchmark.longmemeval — LongMemEval -> harness adapter.

LongMemEval (Wu et al., ICLR 2025) gives each question a haystack of
chat sessions plus ``answer_session_ids`` marking the sessions that
contain the evidence. The adapter emits one asset per haystack session
and one gold-set line per question; abstention questions (``_abs``
suffix — the right behavior is refusing to answer) carry no evidence
sessions in the haystack and are skipped with a count.

Fixtures are synthetic and schema-shaped — no dataset text committed.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from engram.benchmark.longmemeval import convert_questions, materialize
from engram.benchmark.runner import load_assets, load_goldset


def _questions() -> list[dict]:
    return [
        {
            "question_id": "q1",
            "question_type": "single-session-user",
            "question": "What instrument does the user practice?",
            "answer": "the cello",
            "question_date": "2023/05/20 (Sat) 02:21",
            "haystack_session_ids": ["S1", "S2"],
            "haystack_dates": ["2023/05/01 (Mon) 10:00", "2023/05/10 (Wed) 11:30"],
            "haystack_sessions": [
                [
                    {"role": "user", "content": "I started practicing the cello."},
                    {"role": "assistant", "content": "How often do you practice?"},
                ],
                [
                    {"role": "user", "content": "I repotted my ferns today."},
                    {"role": "assistant", "content": "Ferns like indirect light."},
                ],
            ],
            "answer_session_ids": ["S1"],
        },
        {
            "question_id": "q2_abs",
            "question_type": "single-session-user",
            "question": "What car does the user drive?",
            "answer": "The user never mentioned a car.",
            "question_date": "2023/06/01 (Thu) 09:00",
            "haystack_session_ids": ["S1"],
            "haystack_dates": ["2023/05/01 (Mon) 10:00"],
            "haystack_sessions": [
                [{"role": "user", "content": "I started practicing the cello."}]
            ],
            "answer_session_ids": [],
        },
    ]


def test_one_asset_per_haystack_session() -> None:
    converted = convert_questions(_questions())
    assert [a.asset_id for a in converted.assets] == ["local/S1", "local/S2"]


def test_session_shared_across_questions_deduplicates() -> None:
    """S1 appears in both questions' haystacks — one asset, not two."""
    converted = convert_questions(_questions())
    assert len(converted.assets) == 2


def test_body_holds_role_tagged_turns() -> None:
    converted = convert_questions(_questions())
    body = converted.assets[0].body
    assert "user: I started practicing the cello." in body
    assert "assistant: How often do you practice?" in body


def test_haystack_date_parsed_into_updated() -> None:
    converted = convert_questions(_questions())
    assert converted.assets[0].updated == date(2023, 5, 1)


def test_relevant_is_answer_sessions() -> None:
    converted = convert_questions(_questions())
    assert len(converted.queries) == 1
    q = converted.queries[0]
    assert q.query == "What instrument does the user practice?"
    assert q.relevant == {"local/S1"}
    assert q.difficulty == "single-session-user"


def test_abstention_without_answer_sessions_skipped_and_counted() -> None:
    converted = convert_questions(_questions())
    assert converted.skipped_no_evidence == 1


def test_answer_session_with_only_empty_turns_is_skipped() -> None:
    """An answer session whose turns are all empty never becomes an asset —
    the question must be skipped, not emitted with an unreachable relevant
    id that poisons the gold-set."""
    qs = [
        {
            "question_id": "q3",
            "question_type": "single-session-user",
            "question": "What did the user say?",
            "answer": "nothing",
            "question_date": "2023/06/01 (Thu) 09:00",
            "haystack_session_ids": ["S9"],
            "haystack_dates": ["2023/05/01 (Mon) 10:00"],
            "haystack_sessions": [[{"role": "user", "content": "   "}]],
            "answer_session_ids": ["S9"],
        }
    ]
    converted = convert_questions(qs)
    assert converted.queries == ()
    assert converted.skipped_bad_evidence == 1
    assert converted.assets == ()


def test_hostile_session_id_cannot_escape_the_store(tmp_path: Path) -> None:
    """haystack_session_ids become filenames — path separators in a
    crafted dataset must not write outside the generated store."""
    qs = _questions()[:1]
    qs[0]["haystack_session_ids"] = ["../../evil"]
    qs[0]["answer_session_ids"] = ["../../evil"]
    out = tmp_path / "generated"
    materialize(qs, out)
    store_local = (out / "store" / "local").resolve()
    written = list(store_local.glob("*.md"))
    assert written
    assert not (tmp_path / "evil.md").exists()
    for path in written:
        assert path.parent == store_local


def test_hostile_question_type_cannot_escape_the_store(tmp_path: Path) -> None:
    """question_type becomes a per-category goldset FILENAME — the same
    traversal class as session ids (security review HIGH). The raw label
    stays inside the JSON; only the path is sanitized."""
    qs = _questions()[:1]
    qs[0]["question_type"] = "../../pwned"
    out = tmp_path / "generated"
    materialize(qs, out)
    assert not (tmp_path / "pwned.jsonl").exists()
    assert not (tmp_path.parent / "pwned.jsonl").exists()
    escaped = [p for p in out.glob("goldset_*.jsonl")]
    assert escaped, "per-category goldset still written, inside out_dir"
    for p in escaped:
        assert p.parent == out
    # The query line keeps the raw label for traceability.
    line = next(
        ln
        for ln in (out / "goldset.jsonl").read_text().splitlines()
        if ln.startswith("{")
    )
    assert '"../../pwned"' in line


def test_materialize_round_trips_through_the_runner(tmp_path: Path) -> None:
    out = tmp_path / "generated"
    summary = materialize(_questions(), out)
    assets = load_assets(out / "store")
    assert {a.id for a in assets} == {"local/S1", "local/S2"}
    goldset = load_goldset(out / "goldset.jsonl")
    assert len(goldset) == 1
    per_type = load_goldset(out / "goldset_single-session-user.jsonl")
    assert len(per_type) == 1
    assert summary.n_assets == 2
    assert summary.n_queries == 1
    assert summary.skipped == 1
