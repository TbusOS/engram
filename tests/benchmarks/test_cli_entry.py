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
    assert payload["recall_at_5"] == pytest.approx(0.800, abs=1e-3)
    assert payload["mrr_at_10"] == pytest.approx(0.670, abs=1e-3)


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
