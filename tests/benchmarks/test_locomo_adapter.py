"""Tests for engram.benchmark.locomo — LOCOMO dataset -> harness adapter.

The adapter converts the public LOCOMO JSON (long multi-session
conversations + QA pairs with evidence turn ids) into the retrieval
harness's on-disk shape: one Memory asset per conversation session, one
gold-set line per answerable question whose ``relevant`` ids are the
sessions containing its evidence turns. The existing runner
(``python -m engram.benchmark``) then measures it unchanged.

Fixtures here are synthetic and generic — schema-shaped only, no real
dataset text is committed (dataset licenses + the public-docs rule).
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from engram.benchmark.locomo import (
    convert_sample,
    materialize,
    parse_session_datetime,
)
from engram.benchmark.runner import load_assets, load_goldset


def _sample() -> dict:
    return {
        "sample_id": "conv-1",
        "conversation": {
            "speaker_a": "Pat",
            "speaker_b": "Sam",
            "session_1_date_time": "1:56 pm on 8 May, 2023",
            "session_1": [
                {"speaker": "Pat", "dia_id": "D1:1", "text": "I adopted a rescue dog named Biscuit."},
                {"speaker": "Sam", "dia_id": "D1:2", "text": "Congrats! What breed is Biscuit?"},
            ],
            "session_2_date_time": "10:02 am on 21 June, 2023",
            "session_2": [
                {"speaker": "Pat", "dia_id": "D2:1", "text": "Biscuit finished obedience training today."},
                {"speaker": "Sam", "dia_id": "D2:2", "text": "I started a pottery class this month."},
            ],
        },
        "qa": [
            {
                "question": "What is the name of the adopted dog?",
                "answer": "Biscuit",
                "evidence": ["D1:1"],
                "category": 4,
            },
            {
                "question": "What did Sam start recently?",
                "answer": "a pottery class",
                "evidence": ["D2:2"],
                "category": 4,
            },
            {
                "question": "When did the dog finish training relative to adoption?",
                "answer": "about six weeks later",
                "evidence": ["D1:1", "D2:1"],
                "category": 2,
            },
            {
                # Adversarial: unanswerable, no evidence — retrieval eval skips it.
                "question": "What car does Pat drive?",
                "answer": "Not answerable",
                "category": 5,
            },
        ],
    }


# ------------------------------------------------------------------
# convert_sample
# ------------------------------------------------------------------


def test_one_asset_per_session() -> None:
    converted = convert_sample(_sample())
    ids = [a.asset_id for a in converted.assets]
    assert ids == ["local/conv-1_session_1", "local/conv-1_session_2"]


def test_session_body_holds_the_transcript() -> None:
    converted = convert_sample(_sample())
    body = converted.assets[0].body
    assert "Pat: I adopted a rescue dog named Biscuit." in body
    assert "Sam: Congrats! What breed is Biscuit?" in body


def test_session_date_parsed_into_updated() -> None:
    converted = convert_sample(_sample())
    assert converted.assets[0].updated == date(2023, 5, 8)
    assert converted.assets[1].updated == date(2023, 6, 21)


def test_evidence_maps_to_owning_sessions() -> None:
    converted = convert_sample(_sample())
    multi = converted.queries[2]
    assert multi.relevant == {"local/conv-1_session_1", "local/conv-1_session_2"}


def test_category_carried_as_difficulty() -> None:
    converted = convert_sample(_sample())
    assert converted.queries[0].difficulty == "single-hop"
    assert converted.queries[2].difficulty == "temporal"


def test_adversarial_without_evidence_is_skipped_and_counted() -> None:
    converted = convert_sample(_sample())
    assert len(converted.queries) == 3  # 4 QA - 1 adversarial
    assert converted.skipped_no_evidence == 1


def test_mixed_evidence_partial_resolution_is_skipped() -> None:
    """One resolvable + one unresolvable evidence id must skip the question:
    scoring against half its evidence would inflate the metrics. Pins the
    strictness invariant a naive `if not relevant` would silently lose."""
    sample = _sample()
    sample["qa"].append(
        {
            "question": "half-evidenced?",
            "answer": "x",
            "evidence": ["D1:1", "D9:9"],
            "category": 1,
        }
    )
    converted = convert_sample(sample)
    assert converted.skipped_bad_evidence == 1
    assert all("half-evidenced" not in q.query for q in converted.queries)


def test_evidence_pointing_nowhere_is_skipped() -> None:
    sample = _sample()
    sample["qa"].append(
        {"question": "ghost?", "answer": "x", "evidence": ["D9:9"], "category": 4}
    )
    converted = convert_sample(sample)
    assert converted.skipped_bad_evidence == 1
    assert all("ghost" not in q.query for q in converted.queries)


def test_parse_session_datetime_variants() -> None:
    assert parse_session_datetime("1:56 pm on 8 May, 2023") == date(2023, 5, 8)
    assert parse_session_datetime("10:02 am on 21 June, 2023") == date(2023, 6, 21)
    # Unparseable -> None; the materializer falls back to a fixed date so
    # the harness stays deterministic.
    assert parse_session_datetime("whenever") is None


# ------------------------------------------------------------------
# materialize — full round-trip through the real runner loaders
# ------------------------------------------------------------------


def test_materialize_round_trips_through_the_runner(tmp_path: Path) -> None:
    out = tmp_path / "generated"
    summary = materialize([_sample()], out)

    assets = load_assets(out / "store")
    assert {a.id for a in assets} == {
        "local/conv-1_session_1",
        "local/conv-1_session_2",
    }
    # Bodies survive the frontmatter round-trip intact.
    by_id = {a.id: a for a in assets}
    assert "rescue dog named Biscuit" in by_id["local/conv-1_session_1"].body
    assert by_id["local/conv-1_session_1"].updated == date(2023, 5, 8)

    goldset = load_goldset(out / "goldset.jsonl")
    assert len(goldset) == 3
    assert summary.n_assets == 2
    assert summary.n_queries == 3
    assert summary.skipped == 1


def test_materialize_writes_per_category_goldsets(tmp_path: Path) -> None:
    out = tmp_path / "generated"
    materialize([_sample()], out)
    single_hop = load_goldset(out / "goldset_single-hop.jsonl")
    temporal = load_goldset(out / "goldset_temporal.jsonl")
    assert len(single_hop) == 2
    assert len(temporal) == 1


def test_hostile_sample_id_cannot_escape_the_store(tmp_path: Path) -> None:
    """Dataset ids become filenames — a crafted sample_id with path
    separators must not write outside the generated store."""
    sample = _sample()
    sample["sample_id"] = "../../evil"
    out = tmp_path / "generated"
    materialize([sample], out)
    store_local = (out / "store" / "local").resolve()
    written = list(store_local.glob("*.md"))
    assert written, "assets must land inside the store"
    assert not (tmp_path / "evil_session_1.md").exists()
    assert not (tmp_path.parent / "evil_session_1.md").exists()
    for path in written:
        assert path.parent == store_local


def test_materialize_two_samples_do_not_collide(tmp_path: Path) -> None:
    second = json.loads(json.dumps(_sample()))
    second["sample_id"] = "conv-2"
    out = tmp_path / "generated"
    summary = materialize([_sample(), second], out)
    assert summary.n_assets == 4
    ids = {a.id for a in load_assets(out / "store")}
    assert "local/conv-2_session_1" in ids
