"""Chunk splitter (T-215): deterministic, stdlib, byte-budgeted.

The splitter is the one piece of chunk-level retrieval with no model behind
it, so it carries the invariants the rest of the feature assumes: short
bodies come back untouched (the committed gold-set floors depend on it),
every chunk fits the byte budget, and no input can make it loop or lose
text.
"""

from __future__ import annotations

import pytest

from engram.relevance.semantic.chunking import chunk_body


def _b(text: str) -> int:
    return len(text.encode("utf-8"))


def test_short_body_is_one_untouched_chunk() -> None:
    """Below the threshold the model already sees the whole body, so the
    single-chunk path must be byte-identical — this is what keeps the frozen
    relevance/calibration floors reproducible."""
    body = "A short curated primer.\n\nTwo paragraphs, well under the limit."
    assert chunk_body(body, max_bytes=1536, overlap_bytes=192, min_body_bytes=2048) == [
        body
    ]


def test_body_at_the_threshold_is_still_one_chunk() -> None:
    body = "x" * 2048
    assert chunk_body(body, max_bytes=512, overlap_bytes=64, min_body_bytes=2048) == [
        body
    ]


def test_long_body_splits_on_blank_lines_within_budget() -> None:
    paragraphs = [f"paragraph {i} " + "word " * 30 for i in range(20)]
    body = "\n\n".join(paragraphs)
    assert _b(body) > 2048

    chunks = chunk_body(body, max_bytes=512, overlap_bytes=0, min_body_bytes=1024)
    assert len(chunks) > 1
    for chunk in chunks:
        assert _b(chunk) <= 512
    # Every paragraph survives somewhere: chunking must not drop content.
    joined = " ".join(chunks)
    for i in range(20):
        assert f"paragraph {i}" in joined


def test_overlap_carries_the_previous_tail() -> None:
    paragraphs = [f"block{i} " + "filler " * 20 for i in range(8)]
    body = "\n\n".join(paragraphs)

    plain = chunk_body(body, max_bytes=512, overlap_bytes=0, min_body_bytes=256)
    overlapped = chunk_body(body, max_bytes=512, overlap_bytes=128, min_body_bytes=256)

    assert len(overlapped) >= len(plain)
    # Each later chunk starts with text that appeared in its predecessor, so a
    # fact straddling a seam lands whole in at least one chunk.
    for i in range(1, len(overlapped)):
        head = overlapped[i][:40]
        assert head.strip()
        assert head.strip().split()[0] in overlapped[i - 1]
    for chunk in overlapped:
        assert _b(chunk) <= 512


def test_single_block_larger_than_the_budget_is_hard_split_at_whitespace() -> None:
    body = "word " * 400  # one block, no blank lines
    chunks = chunk_body(body, max_bytes=256, overlap_bytes=0, min_body_bytes=256)
    assert len(chunks) > 1
    for chunk in chunks:
        assert _b(chunk) <= 256
        # Split at whitespace: no chunk starts or ends mid-token.
        assert chunk == chunk.strip()
        assert "wor\n" not in chunk


def test_no_whitespace_blob_still_terminates_and_fits() -> None:
    body = "a" * 5000  # base64-ish: no split point anywhere
    chunks = chunk_body(body, max_bytes=512, overlap_bytes=0, min_body_bytes=512)
    assert len(chunks) == pytest.approx(10, abs=1)
    for chunk in chunks:
        assert _b(chunk) <= 512
    assert "".join(chunks) == body


def test_cjk_body_is_budgeted_in_bytes_not_characters() -> None:
    """A CJK character is 3 UTF-8 bytes, so a byte budget keeps chunks under
    the models' token limit for Chinese too — that is why the budget is in
    bytes rather than characters."""
    body = "\n\n".join("中文段落" + "内容" * 40 for _ in range(6))
    chunks = chunk_body(body, max_bytes=600, overlap_bytes=0, min_body_bytes=600)
    assert len(chunks) > 1
    for chunk in chunks:
        assert _b(chunk) <= 600


def test_empty_and_whitespace_bodies_are_a_single_chunk() -> None:
    assert chunk_body("", max_bytes=512, overlap_bytes=0, min_body_bytes=0) == [""]
    assert chunk_body("   \n\n  ", max_bytes=512, overlap_bytes=0, min_body_bytes=0) == [
        "   \n\n  "
    ]


def test_is_deterministic() -> None:
    body = "\n\n".join(f"para {i} " + "text " * 25 for i in range(10))
    first = chunk_body(body, max_bytes=400, overlap_bytes=50, min_body_bytes=256)
    second = chunk_body(body, max_bytes=400, overlap_bytes=50, min_body_bytes=256)
    assert first == second


def test_rejects_impossible_budgets() -> None:
    with pytest.raises(ValueError):
        chunk_body("body", max_bytes=0, overlap_bytes=0, min_body_bytes=0)
    with pytest.raises(ValueError):
        chunk_body("body", max_bytes=100, overlap_bytes=100, min_body_bytes=0)


def test_defaults_are_the_measured_selection() -> None:
    """The chunk defaults follow the 2026-07-26 LOCOMO sweep, not taste: 512
    bytes tied with 384 on every metric at 28% fewer chunks, and beat 1536+
    decisively. The split threshold stays at the models' window (2048) — no
    measurement says a shorter primer gains from being split."""
    from engram.relevance.semantic.config import SemanticConfig

    config = SemanticConfig()
    assert config.chunk_enabled is True
    assert config.chunk_max_bytes == 512
    assert config.chunk_overlap_bytes == 64
    assert config.chunk_min_body_bytes == 2048
