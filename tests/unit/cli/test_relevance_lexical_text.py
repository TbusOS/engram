"""T-218 — the BM25 channel matches on curated metadata, not just the body.

A memory's frontmatter `name` and `description` are hand-written summaries:
the single best lexical-match material in the store, and until now invisible
to retrieval. A memory described as "throttling abusive clients" could not be
found by that phrase unless its body happened to repeat it.

The split this introduces: assets carry an optional ``lexical_text`` (what
retrieval matches against) alongside ``body`` (what gets rendered and
budgeted). Nothing about the *output* changes — the pack still contains
bodies, and token accounting still uses the file size.
"""

from __future__ import annotations

from datetime import date

from engram.relevance.gate import Asset, RelevanceRequest, run_relevance_gate


def _asset(asset_id: str, body: str, lexical_text: str | None = None) -> Asset:
    return Asset(
        id=asset_id,
        scope="project",
        enforcement="default",
        subscribed_at=None,
        body=body,
        updated=date(2026, 1, 1),
        size_bytes=len(body.encode("utf-8")),
        lexical_text=lexical_text,
    )


def _ranked(query: str, assets: list[Asset]) -> list[str]:
    result = run_relevance_gate(
        RelevanceRequest(
            query=query,
            assets=tuple(assets),
            budget_tokens=10_000,
            now=date(2026, 1, 1),
        )
    )
    return [a.id for a in result.mandatory] + [c.asset.id for c in result.included]


def test_description_terms_make_an_asset_findable() -> None:
    """The case that motivated this: the phrase lives only in the
    description, never in the body."""
    target = _asset(
        "local/rate-limit",
        body="Limits live in the edge proxy config.",
        lexical_text="Rate limits\nthrottling abusive clients\n\nLimits live in the edge proxy config.",
    )
    distractor = _asset("local/plants", body="The ficus needs water on Fridays.")

    assert _ranked("throttling abusive clients", [target, distractor])[0] == target.id


def test_lexical_text_defaults_to_body() -> None:
    """Callers that do not set it keep the pre-T-218 behavior exactly — this
    is what keeps every existing gate test and frozen floor meaningful."""
    with_default = _asset("local/a", body="deployment rollback procedure")
    explicit = _asset(
        "local/b",
        body="deployment rollback procedure",
        lexical_text="deployment rollback procedure",
    )
    assert _ranked("rollback", [with_default]) == ["local/a"]
    assert _ranked("rollback", [explicit]) == ["local/b"]


def test_rendered_output_is_still_the_body_only() -> None:
    """Matching on metadata must not leak metadata into the pack: the model
    should read the memory, not our index."""
    asset = _asset(
        "local/a",
        body="Ship behind a feature flag.",
        lexical_text="Release policy\nhow features roll out\n\nShip behind a feature flag.",
    )
    result = run_relevance_gate(
        RelevanceRequest(
            query="feature flag",
            assets=(asset,),
            budget_tokens=10_000,
            now=date(2026, 1, 1),
        )
    )
    assert result.included[0].asset.body == "Ship behind a feature flag."
    assert "Release policy" not in result.included[0].asset.body


def test_budget_accounting_ignores_lexical_text() -> None:
    """A long description must not eat the caller's token budget: only the
    body is ever injected, so only the body is ever paid for."""
    big_index = "x " * 5000
    asset = _asset(
        "local/a",
        body="short body about caching",
        lexical_text=f"{big_index}\n\nshort body about caching",
    )
    result = run_relevance_gate(
        RelevanceRequest(
            query="caching",
            assets=(asset,),
            budget_tokens=20,
            now=date(2026, 1, 1),
        )
    )
    assert [c.asset.id for c in result.included] == ["local/a"]


def test_reranker_reads_the_body_not_the_metadata() -> None:
    """The cross-encoder gets the body alone, deliberately.

    Metadata indexing is a *lexical* decision: BM25's IDF discounts
    boilerplate that repeats across a corpus, and a cross-encoder has no
    equivalent defense. Measured on LOCOMO, whose generated descriptions all
    carry a date, feeding metadata to the dense stages cost 0.056 MRR@10
    overall and 0.139 on temporal queries (benchmarks/BENCHMARKS.md).
    """
    seen: list[list[str]] = []

    class _Recorder:
        def rerank(self, query: str, docs: list[str]) -> list[float]:
            seen.append(list(docs))
            return [1.0] * len(docs)

    asset = _asset(
        "local/a",
        body="Limits live in the edge proxy config.",
        lexical_text="Rate limits\nthrottling abusive clients\n\nLimits live in the edge proxy config.",
    )
    run_relevance_gate(
        RelevanceRequest(
            query="throttling",
            assets=(asset,),
            budget_tokens=10_000,
            now=date(2026, 1, 1),
            reranker=_Recorder(),
        )
    )
    assert seen == [["Limits live in the edge proxy config."]]
