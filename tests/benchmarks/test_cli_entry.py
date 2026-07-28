"""``python -m engram.benchmark`` — the shell entry the CI benchmark job drives."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engram.benchmark.__main__ import main

_ROOT = Path(__file__).resolve().parents[2]
_STORE = _ROOT / "benchmarks" / "retrieval" / "store"
_GOLDSET = _ROOT / "benchmarks" / "retrieval" / "goldset.jsonl"


def test_backend_none_prints_json_metrics(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(
        [
            "--store",
            str(_STORE),
            "--goldset",
            str(_GOLDSET),
            "--backend",
            "none",
            "--json",
        ]
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["backend"] == "none"
    assert payload["n_queries"] == 10
    # The committed BM25 baseline (benchmarks/BENCHMARKS.md) — deterministic.
    # Raised by T-218: the lexical channel indexes curated name + description.
    assert payload["recall_at_5"] == pytest.approx(0.800, abs=1e-3)
    assert payload["mrr_at_10"] == pytest.approx(0.764, abs=1e-3)


def test_multiple_goldsets_one_process(capsys: pytest.CaptureFixture[str]) -> None:
    """--goldset repeats: the corpus is scored once per gold-set inside one
    process (one scorer, one embedding pass) — required for per-category
    breakdowns over big adapted datasets (LOCOMO)."""
    calibration = _ROOT / "benchmarks" / "retrieval" / "goldset_calibration.jsonl"
    exit_code = main(
        [
            "--store",
            str(_STORE),
            "--goldset",
            str(_GOLDSET),
            "--goldset",
            str(calibration),
            "--backend",
            "none",
            "--json",
        ]
    )
    assert exit_code == 0
    lines = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if line.strip().startswith("{")
    ]
    assert len(lines) == 2
    assert lines[0]["goldset"].endswith("goldset.jsonl")
    assert lines[0]["n_queries"] == 10
    assert lines[1]["goldset"].endswith("goldset_calibration.jsonl")
    assert lines[1]["n_queries"] == 5


def test_text_output_has_metric_names(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(
        ["--store", str(_STORE), "--goldset", str(_GOLDSET), "--backend", "none"]
    )
    assert exit_code == 0
    out = capsys.readouterr().out
    for token in ("recall@5", "recall@10", "MRR@10", "nDCG@10"):
        assert token in out


def test_missing_goldset_fails_cleanly(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(
        ["--store", str(_STORE), "--goldset", "/nonexistent/gold.jsonl"]
    )
    assert exit_code == 2
    assert "gold-set" in capsys.readouterr().err


def test_rerank_flag_without_fastembed_fails_actionably(
    capsys: pytest.CaptureFixture[str],
) -> None:
    import importlib.util

    if importlib.util.find_spec("fastembed") is not None:
        pytest.skip("fastembed installed; this asserts the missing-extra path")
    exit_code = main(
        [
            "--store",
            str(_STORE),
            "--goldset",
            str(_GOLDSET),
            "--backend",
            "none",
            "--rerank",
        ]
    )
    assert exit_code == 2
    assert "engram[ml]" in capsys.readouterr().err


def test_rerank_build_degrade_fails_loudly_not_silently(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the reranker build degrades to None (bad model id, network), the
    harness must exit 2, not publish embed-only numbers labeled rerank=true
    (review LOW: the CI floor would gate a lie)."""
    monkeypatch.setattr(
        "engram.benchmark.__main__._build_reranker",
        lambda enabled, model, **kw: None
    )
    exit_code = main(
        [
            "--store",
            str(_STORE),
            "--goldset",
            str(_GOLDSET),
            "--backend",
            "none",
            "--rerank",
        ]
    )
    assert exit_code == 2
    assert "rerank" in capsys.readouterr().err


def test_json_payload_reports_rerank_state(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = main(
        [
            "--store",
            str(_STORE),
            "--goldset",
            str(_GOLDSET),
            "--backend",
            "none",
            "--json",
        ]
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["rerank"] is False
    assert payload["rerank_model"] is None


def test_benchmark_scorer_config_is_hermetic() -> None:
    """The harness must not read or write the user's persistent embedding
    cache — measurements come from the model, not whatever a previous run
    left in ~/.engram/cache."""
    from engram.benchmark.__main__ import _scorer_config

    cfg = _scorer_config("local", None)
    assert cfg.embed_cache_enabled is False


def test_local_backend_without_fastembed_fails_actionably(
    capsys: pytest.CaptureFixture[str],
) -> None:
    import importlib.util

    if importlib.util.find_spec("fastembed") is not None:
        pytest.skip("fastembed installed; this asserts the missing-extra path")
    exit_code = main(
        [
            "--store",
            str(_STORE),
            "--goldset",
            str(_GOLDSET),
            "--backend",
            "local",
            "--embed-model",
            "intfloat/multilingual-e5-large",
        ]
    )
    assert exit_code == 2
    assert "engram[ml]" in capsys.readouterr().err


def test_by_difficulty_emits_one_line_per_category_plus_all(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--by-difficulty replaces per-category gold-set files: one scoring pass,
    an ALL line plus one line per category."""
    exit_code = main(
        [
            "--store",
            str(_STORE),
            "--goldset",
            str(_GOLDSET),
            "--backend",
            "none",
            "--by-difficulty",
            "--json",
        ]
    )
    assert exit_code == 0
    lines = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if line.strip().startswith("{")
    ]
    assert [row["difficulty"] for row in lines] == ["ALL", "easy", "hard"]
    assert lines[0]["n_queries"] == 10
    assert sum(row["n_queries"] for row in lines[1:]) == 10
    assert lines[0]["recall_at_5"] == pytest.approx(0.800, abs=1e-3)


def test_sample_draws_a_reproducible_subset(capsys: pytest.CaptureFixture[str]) -> None:
    """--sample bounds an expensive rerank run; --seed makes the published
    number reproducible, and both land in the JSON payload so a result line
    says which subset it measured."""
    argv = [
        "--store",
        str(_STORE),
        "--goldset",
        str(_GOLDSET),
        "--backend",
        "none",
        "--sample",
        "5",
        "--seed",
        "7",
        "--json",
    ]
    assert main(argv) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["n_queries"] == 5
    assert first["sample"] == 5
    assert first["seed"] == 7

    assert main(argv) == 0
    assert json.loads(capsys.readouterr().out) == first


def test_sample_rejects_non_positive(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(
        [
            "--store",
            str(_STORE),
            "--goldset",
            str(_GOLDSET),
            "--backend",
            "none",
            "--sample",
            "0",
        ]
    )
    assert exit_code == 2
    assert "sample" in capsys.readouterr().err
