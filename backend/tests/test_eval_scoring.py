"""Deterministic unit tests for eval/scoring.py and eval/benchmark_queries.json."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import httpx
import pytest


def _find_eval_dir() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "eval"
        if (candidate / "scoring.py").exists():
            return candidate
    raise RuntimeError("Could not locate eval/scoring.py")


EVAL_DIR = _find_eval_dir()
REPO_ROOT = EVAL_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eval.scoring import (
    BenchmarkQuestion,
    BlindLLMJudge,
    JudgeConfig,
    compute_citation_validity,
    compute_doc_recall_and_mrr,
    compute_fact_recall,
    paired_bootstrap_ci,
)


def _load_dataset() -> list[BenchmarkQuestion]:
    raw = json.loads((EVAL_DIR / "benchmark_queries.json").read_text(encoding="utf-8"))
    assert isinstance(raw, list)
    return [BenchmarkQuestion.model_validate(item) for item in raw]


def test_benchmark_dataset_schema_counts_and_grounding() -> None:
    questions = _load_dataset()
    assert len(questions) == 50

    ids = [q.id for q in questions]
    assert len(ids) == len(set(ids)), "Duplicate question IDs detected"

    counts = Counter(q.category for q in questions)
    assert counts == {
        "single_hop": 15,
        "multi_hop": 20,
        "synthesis": 5,
        "unanswerable": 5,
        "general": 5,
    }

    paraphrase_count = sum(1 for q in questions if q.paraphrase)
    assert paraphrase_count >= 10

    valid_docs = {
        "sample_architecture.md",
        "sample_incidents.md",
        "sample_changelog.md",
    }
    docs_dir = REPO_ROOT / "data" / "live_docs"
    corpus_text = (
        "\n".join(p.read_text(encoding="utf-8") for p in sorted(docs_dir.glob("*.md"))).lower()
        if docs_dir.exists()
        else None
    )

    for q in questions:
        assert set(q.expected_sources).issubset(valid_docs)
        if q.category == "single_hop":
            assert q.expected_route == "direct"
            assert q.min_hops == 1
            assert len(q.expected_sources) == 1
            assert len(q.expected_facts) >= 1
        elif q.category in {"multi_hop", "synthesis"}:
            assert q.expected_route == "multi_hop"
            assert q.min_hops >= 2
            assert 2 <= len(q.expected_sources) <= 3
            assert len(q.expected_facts) >= 2
        elif q.category == "unanswerable":
            assert q.expected_route == "direct"
            assert q.expected_sources == []
            assert q.expected_facts == []
        elif q.category == "general":
            assert q.expected_route == "general"
            assert q.expected_sources == []
            assert q.expected_facts == []

        if corpus_text is not None:
            for fact in q.expected_facts:
                assert fact.lower() in corpus_text, (
                    f"Question {q.id} fact {fact!r} not found verbatim in live_docs"
                )


def test_compute_doc_recall_and_mrr() -> None:
    recall, all_hit, mrr = compute_doc_recall_and_mrr(
        expected_sources=["sample_architecture.md", "sample_changelog.md"],
        retrieved_filenames=[
            "sample_incidents.md",
            "sample_changelog.md",
            "sample_changelog.md",
            "sample_architecture.md",
        ],
        category="multi_hop",
    )
    assert recall == 1.0
    assert all_hit == 1.0
    assert mrr == 0.5

    recall_partial, all_hit_partial, mrr_partial = compute_doc_recall_and_mrr(
        expected_sources=["sample_architecture.md", "sample_changelog.md"],
        retrieved_filenames=["sample_architecture.md"],
        category="multi_hop",
    )
    assert recall_partial == 0.5
    assert all_hit_partial == 0.0
    assert mrr_partial == 1.0

    # General / unanswerable have no required gold docs.
    assert compute_doc_recall_and_mrr(
        expected_sources=[], retrieved_filenames=[], category="general"
    ) == (1.0, 1.0, 1.0)
    assert compute_doc_recall_and_mrr(
        expected_sources=[], retrieved_filenames=[], category="unanswerable"
    ) == (1.0, 1.0, 1.0)


def test_compute_fact_recall() -> None:
    score, matched, missed = compute_fact_recall(
        answer="Team Orion owns ledger-core and v2.5.1 raised LEDGER_DB_POOL_MAX to 40.",
        expected_facts=["Team Orion", "v2.5.1", "max_overflow=10"],
        category="multi_hop",
    )
    assert score == round(2 / 3, 4)
    assert matched == ["Team Orion", "v2.5.1"]
    assert missed == ["max_overflow=10"]

    abstain_score, _, _ = compute_fact_recall(
        answer="I could not find Q4 revenue figures in the indexed documents.",
        expected_facts=[],
        category="unanswerable",
    )
    assert abstain_score == 1.0

    hallucinate_score, _, _ = compute_fact_recall(
        answer="Revenue was $42M in Q4.",
        expected_facts=[],
        category="unanswerable",
    )
    assert hallucinate_score == 0.0


def test_compute_citation_validity() -> None:
    assert compute_citation_validity(
        answer="Fact A [1] and Fact B [2].", num_citations=2, category="multi_hop"
    ) == 1.0
    assert compute_citation_validity(
        answer="Fact A [1] and bad [5].", num_citations=2, category="direct"
    ) == 0.5
    assert compute_citation_validity(
        answer="No citations here.", num_citations=2, category="single_hop"
    ) == 0.0
    assert compute_citation_validity(
        answer="Pure CS answer.", num_citations=0, category="general"
    ) == 1.0
    assert compute_citation_validity(
        answer="Fabricated cite [1].", num_citations=0, category="general"
    ) == 0.0
    assert compute_citation_validity(
        answer="I could not find that in the documents.",
        num_citations=0,
        category="unanswerable",
    ) == 1.0


def test_paired_bootstrap_ci_deterministic_and_significant() -> None:
    agentic = [1.0, 0.9, 1.0, 0.8, 1.0, 0.95, 1.0, 0.85]
    naive = [0.5, 0.4, 0.6, 0.3, 0.5, 0.45, 0.55, 0.4]

    ci1 = paired_bootstrap_ci(
        metric_name="fact_recall",
        agentic_values=agentic,
        naive_values=naive,
        n_resamples=1000,
        seed=42,
    )
    ci2 = paired_bootstrap_ci(
        metric_name="fact_recall",
        agentic_values=agentic,
        naive_values=naive,
        n_resamples=1000,
        seed=42,
    )
    assert ci1 == ci2
    assert ci1.significant_positive is True
    assert ci1.ci_low > 0.0
    assert ci1.ci_low <= ci1.mean_delta <= ci1.ci_high
    assert ci1.n_pairs == len(agentic)

    empty = paired_bootstrap_ci(
        metric_name="fact_recall",
        agentic_values=[],
        naive_values=[],
    )
    assert empty.n_pairs == 0
    assert empty.significant_positive is False


@pytest.mark.asyncio
async def test_blind_llm_judge_json_parsing_and_faithfulness_recompute() -> None:
    fenced_json = (
        "```json\n"
        + json.dumps(
            {
                "claims_total": 4,
                "claims_supported": 3,
                "faithfulness": 0.99,  # Judge mis-computed; scorer must recompute 3/4 = 0.75.
                "unsupported_claims": ["Claim 4"],
                "answer_correctness": 0.75,
                "citation_precision": 1.0,
                "rationale": "Three of four claims supported.",
            }
        )
        + "\n```"
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": fenced_json}}]},
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        judge = BlindLLMJudge(
            JudgeConfig(
                base_url="https://judge.test/v1",
                api_key="test-key",
                model="judge-model",
            ),
            client=client,
        )
        question = BenchmarkQuestion(
            id="t1",
            category="single_hop",
            query="Who owns ledger-core?",
            expected_route="direct",
            expected_sources=["sample_architecture.md"],
            expected_facts=["Team Orion"],
            reference_answer="Team Orion owns ledger-core.",
            min_hops=1,
        )
        result = await judge.evaluate(
            question=question,
            candidate_answer="Team Orion owns ledger-core [1].",
            citations=[
                {
                    "index": 1,
                    "filename": "sample_architecture.md",
                    "excerpt": "ledger-core | Team Orion",
                }
            ],
        )

    assert result.claims_total == 4
    assert result.claims_supported == 3
    assert result.faithfulness == 0.75
    assert result.unsupported_claims == ["Claim 4"]
    assert result.answer_correctness == 0.75
    assert result.citation_precision == 1.0
    assert "Three of four" in result.rationale


@pytest.mark.asyncio
async def test_blind_llm_judge_uses_1500_max_tokens_and_retries_json_validate_failed() -> None:
    requests_seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        requests_seen.append(body)
        if len(requests_seen) == 1:
            return httpx.Response(
                400,
                json={"error": {"code": "json_validate_failed", "message": "schema fail"}},
            )
        prose_wrapped = (
            "Audit complete:\n"
            + json.dumps(
                {
                    "claims_total": 2,
                    "claims_supported": 2,
                    "faithfulness": 1.0,
                    "unsupported_claims": [],
                    "answer_correctness": 1.0,
                    "citation_precision": 1.0,
                    "rationale": "Fully supported.",
                }
            )
            + "\nEnd of audit."
        )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": prose_wrapped}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        judge = BlindLLMJudge(
            JudgeConfig(
                base_url="https://judge.test/v1",
                api_key="test-key",
                model="openai/gpt-oss-120b",
            ),
            client=client,
        )
        question = BenchmarkQuestion(
            id="t2",
            category="single_hop",
            query="Who owns ledger-core?",
            expected_route="direct",
            expected_sources=["sample_architecture.md"],
            expected_facts=["Team Orion"],
            reference_answer="Team Orion owns ledger-core.",
            min_hops=1,
        )
        result = await judge.evaluate(
            question=question,
            candidate_answer="Team Orion owns ledger-core [1].",
            citations=[{"index": 1, "filename": "sample_architecture.md", "excerpt": "Team Orion"}],
        )

    assert len(requests_seen) == 2
    assert requests_seen[0]["max_tokens"] == 1500
    assert requests_seen[0]["response_format"] == {"type": "json_object"}
    assert requests_seen[1]["max_tokens"] == 1500
    assert "response_format" not in requests_seen[1]
    assert result.faithfulness == 1.0
    assert result.answer_correctness == 1.0


@pytest.mark.asyncio
async def test_run_eval_retries_429_and_503_with_backoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from eval import run_eval

    attempts = 0
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, text="rate limit")
        if attempts == 2:
            return httpx.Response(503, text="overloaded")
        return httpx.Response(
            200,
            json={
                "answer": "Team Orion owns ledger-core [1].",
                "citations": [{"index": 1, "filename": "sample_architecture.md"}],
                "route": "direct",
                "telemetry": {"total_latency_ms": 120.0, "hops_executed": 1, "total_tokens": 50},
            },
        )

    monkeypatch.setattr(run_eval.asyncio, "sleep", fake_sleep)
    question = BenchmarkQuestion(
        id="t3",
        category="single_hop",
        query="Who owns ledger-core?",
        expected_route="direct",
        expected_sources=["sample_architecture.md"],
        expected_facts=["Team Orion"],
        reference_answer="Team Orion owns ledger-core.",
        min_hops=1,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rec = await run_eval._run_single_query(
            client=client,
            backend_url="http://backend.test",
            question=question,
            mode="agentic",
            judge=None,
            delay_seconds=0.0,
        )

    assert attempts == 3
    assert sleeps == [20.0, 40.0]
    assert rec["deterministic"]["fact_recall"] == 1.0


def test_expanded_abstention_phrases_detected() -> None:
    for answer in (
        "There is no record of INC-2026-099 in the incident log.",
        "The indexed documents do not provide Q4 revenue figures.",
        "The architecture doc does not provide Tokyo zone details.",
        "Release v3.0.0 is not documented here.",
        "There is no documentation for a multi-currency tax engine.",
        "That salary figure is not present in the indexed files.",
        "This question falls outside the provided evidence.",
        "Answering this goes beyond the provided sources.",
    ):
        score, _, _ = compute_fact_recall(
            answer=answer,
            expected_facts=[],
            category="unanswerable",
        )
        assert score == 1.0, f"Missed abstention phrase in: {answer!r}"
