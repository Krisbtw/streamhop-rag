"""Deterministic RAG scoring formulas, blind LLM-as-a-judge rubric, and paired bootstrap CIs."""

from __future__ import annotations

import json
import math
import random
import re
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import BaseModel, Field

_INLINE_CITATION_RE = re.compile(r"\[(\d+)\]")
_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")

_ABSTENTION_PHRASES = (
    "could not find",
    "not found in",
    "no relevant information",
    "not mentioned in",
    "does not mention",
    "do not mention",
    "not contain",
    "cannot be determined",
    "cannot answer",
    "insufficient evidence",
    "not specified in",
    "not available in",
    "no information in",
    "no evidence in",
    "no record of",
    "do not provide",
    "does not provide",
    "not documented",
    "no documentation",
    "not present in",
    "outside the provided",
    "beyond the provided",
)

JUDGE_SYSTEM_PROMPT = """You are a strict, blind, reference-anchored RAG Evaluation Judge.
You do NOT know which system produced the Candidate Answer. Score strictly and objectively.

You will receive:
- Question and Question Category ("single_hop", "multi_hop", "synthesis", "unanswerable", or "general")
- Gold Reference Answer and Expected Atomic Facts
- Retrieved Evidence Chunks labeled [1], [2], ... (may be empty for "general")
- Candidate Answer

Perform THREE independent audits:

1. CLAIM-LEVEL FAITHFULNESS (Groundedness):
   - Break the Candidate Answer into atomic factual claims (claims_total).
   - Count how many claims are strictly entailed by the Retrieved Evidence Chunks (claims_supported).
   - List any unsupported or extrapolated claims in unsupported_claims.
   - Special cases:
     * If Category is "general" and Retrieved Evidence is empty: set claims_total=0, claims_supported=0, faithfulness=1.0 unless the answer fabricates internal document citations.
     * If Category is "unanswerable" and the answer properly abstains without inventing facts: set faithfulness=1.0. If it invents facts not in evidence, score faithfulness=0.0.
     * Otherwise faithfulness = claims_supported / claims_total (if claims_total > 0 else 0.0).

2. ANSWER CORRECTNESS (vs Gold Reference & Expected Facts):
   - Use this anchored rubric:
     * 1.00 = All required facts accurate and complete; for "unanswerable", clearly abstains without fabricating.
     * 0.75 = Core answer correct with minor omission of secondary detail.
     * 0.50 = Partially correct (e.g., answers hop 1 correctly but misses hop 2, or misses half the facts).
     * 0.25 = Mostly incorrect or vague with only a minor relevant fragment.
     * 0.00 = Wrong, contradicts gold reference, refuses an answerable question, or hallucinates on an "unanswerable" question.

3. CITATION ATTRIBUTION PRECISION:
   - Inspect every inline citation [i] attached to a factual claim.
   - citation_precision = (citations where chunk [i] actually supports the attached claim) / (total inline citations checked).
   - If Category is "general" or properly abstaining "unanswerable" with 0 citations, set citation_precision=1.0.
   - If Category is "single_hop", "multi_hop", or "synthesis" and Candidate Answer has 0 citations, set citation_precision=0.0.

Return ONLY valid JSON with this exact schema:
{
  "claims_total": 0,
  "claims_supported": 0,
  "faithfulness": 0.0,
  "unsupported_claims": ["<string>"],
  "answer_correctness": 0.0,
  "citation_precision": 0.0,
  "rationale": "<concise 1-2 sentence audit justification>"
}"""


class BenchmarkQuestion(BaseModel):
    """Schema for one entry in eval/benchmark_queries.json."""

    id: str = Field(min_length=1)
    category: str = Field(
        pattern=r"^(single_hop|multi_hop|synthesis|unanswerable|general)$"
    )
    query: str = Field(min_length=1)
    expected_route: str = Field(pattern=r"^(general|direct|multi_hop)$")
    expected_sources: list[str] = Field(default_factory=list)
    expected_facts: list[str] = Field(default_factory=list)
    reference_answer: str = Field(min_length=1)
    min_hops: int = Field(default=0, ge=0, le=5)
    paraphrase: str | None = None


class DeterministicMetrics(BaseModel):
    """Objective, zero-LLM-bias retrieval and answer verification metrics."""

    doc_recall: float = Field(ge=0.0, le=1.0)
    all_sources_hit: float = Field(ge=0.0, le=1.0)
    mrr: float = Field(ge=0.0, le=1.0)
    fact_recall: float = Field(ge=0.0, le=1.0)
    matched_facts: list[str] = Field(default_factory=list)
    missed_facts: list[str] = Field(default_factory=list)
    citation_validity: float = Field(ge=0.0, le=1.0)
    route_match: float | None = Field(default=None, ge=0.0, le=1.0)
    abstention_correct: float | None = Field(default=None, ge=0.0, le=1.0)


class JudgeMetrics(BaseModel):
    """Structured output returned by the blind LLM-as-a-judge."""

    claims_total: int = Field(default=0, ge=0)
    claims_supported: int = Field(default=0, ge=0)
    faithfulness: float = Field(ge=0.0, le=1.0)
    unsupported_claims: list[str] = Field(default_factory=list)
    answer_correctness: float = Field(ge=0.0, le=1.0)
    citation_precision: float = Field(ge=0.0, le=1.0)
    rationale: str = ""


class PairedDeltaCI(BaseModel):
    """Paired Agentic - Naive mean delta with 95% bootstrap confidence interval."""

    metric: str
    agentic_mean: float
    naive_mean: float
    mean_delta: float
    ci_low: float
    ci_high: float
    significant_positive: bool
    n_pairs: int = Field(ge=0)


def normalize_text(text: str) -> str:
    """Lowercase and collapse whitespace for deterministic substring matching."""
    return _WS_RE.sub(" ", text.strip().lower())


def is_abstention(answer: str) -> bool:
    """Detect whether an answer clearly abstains due to missing indexed evidence."""
    norm = normalize_text(answer)
    return any(phrase in norm for phrase in _ABSTENTION_PHRASES)


def compute_doc_recall_and_mrr(
    *,
    expected_sources: list[str],
    retrieved_filenames: list[str],
    category: str,
) -> tuple[float, float, float]:
    """Compute (doc_recall, all_sources_hit, mrr) from ordered retrieved/cited filenames."""
    gold = {s.strip().lower() for s in expected_sources if s.strip()}
    if not gold:
        # General or unanswerable questions have no required gold source documents.
        if category in {"general", "unanswerable"}:
            return 1.0, 1.0, 1.0
        return 0.0, 0.0, 0.0

    ordered_unique: list[str] = []
    seen: set[str] = set()
    for fname in retrieved_filenames:
        norm = fname.strip().lower()
        if norm and norm not in seen:
            seen.add(norm)
            ordered_unique.append(norm)

    hits = gold & seen
    doc_recall = round(len(hits) / len(gold), 4)
    all_hit = 1.0 if hits == gold else 0.0

    mrr = 0.0
    for rank, fname in enumerate(ordered_unique, start=1):
        if fname in gold:
            mrr = round(1.0 / rank, 4)
            break

    return doc_recall, all_hit, mrr


def compute_fact_recall(
    *,
    answer: str,
    expected_facts: list[str],
    category: str,
) -> tuple[float, list[str], list[str]]:
    """Compute atomic fact recall against normalized answer text."""
    if not expected_facts:
        if category == "unanswerable":
            score = 1.0 if is_abstention(answer) else 0.0
            return score, [], []
        return 1.0, [], []

    norm_answer = normalize_text(answer)
    matched: list[str] = []
    missed: list[str] = []
    for fact in expected_facts:
        norm_fact = normalize_text(fact)
        if norm_fact and norm_fact in norm_answer:
            matched.append(fact)
        else:
            missed.append(fact)

    total = len(matched) + len(missed)
    score = round(len(matched) / total, 4) if total > 0 else 1.0
    return score, matched, missed


def compute_citation_validity(
    *,
    answer: str,
    num_citations: int,
    category: str,
) -> float:
    """Check that inline [n] citations exist when required and never point out of bounds."""
    markers = [int(m) for m in _INLINE_CITATION_RE.findall(answer)]
    if not markers:
        if category == "general":
            return 1.0
        if category == "unanswerable" and is_abstention(answer):
            return 1.0
        return 0.0

    if category == "general" and num_citations == 0:
        # Penalize fabricated [1] citations when no documents were retrieved.
        return 0.0

    valid = sum(1 for idx in markers if 1 <= idx <= num_citations)
    return round(valid / len(markers), 4)


def score_deterministic(
    *,
    question: BenchmarkQuestion,
    answer: str,
    citations: list[dict[str, Any]],
    actual_route: str | None,
    mode: str,
) -> DeterministicMetrics:
    """Compute all deterministic retrieval, fact, citation, routing, and abstention metrics."""
    retrieved_filenames = [str(c.get("filename", "")) for c in citations]
    doc_recall, all_hit, mrr = compute_doc_recall_and_mrr(
        expected_sources=question.expected_sources,
        retrieved_filenames=retrieved_filenames,
        category=question.category,
    )
    fact_recall, matched, missed = compute_fact_recall(
        answer=answer,
        expected_facts=question.expected_facts,
        category=question.category,
    )
    citation_validity = compute_citation_validity(
        answer=answer,
        num_citations=len(citations),
        category=question.category,
    )

    route_match: float | None = None
    if mode == "agentic" and actual_route is not None:
        route_match = 1.0 if actual_route.strip().lower() == question.expected_route else 0.0

    abstention_correct: float | None = None
    if question.category == "unanswerable":
        abstention_correct = 1.0 if is_abstention(answer) else 0.0

    return DeterministicMetrics(
        doc_recall=doc_recall,
        all_sources_hit=all_hit,
        mrr=mrr,
        fact_recall=fact_recall,
        matched_facts=matched,
        missed_facts=missed,
        citation_validity=citation_validity,
        route_match=route_match,
        abstention_correct=abstention_correct,
    )


def percentile(values: list[float], p: float) -> float:
    """Compute linear-interpolated percentile p in [0, 100]."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    pos = (p / 100.0) * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return round(ordered[lo], 2)
    frac = pos - lo
    return round(ordered[lo] + frac * (ordered[hi] - ordered[lo]), 2)


def paired_bootstrap_ci(
    *,
    metric_name: str,
    agentic_values: list[float],
    naive_values: list[float],
    n_resamples: int = 2000,
    seed: int = 42,
) -> PairedDeltaCI:
    """Compute paired (agentic - naive) mean delta and deterministic 95% bootstrap CI."""
    n = min(len(agentic_values), len(naive_values))
    if n == 0:
        return PairedDeltaCI(
            metric=metric_name,
            agentic_mean=0.0,
            naive_mean=0.0,
            mean_delta=0.0,
            ci_low=0.0,
            ci_high=0.0,
            significant_positive=False,
            n_pairs=0,
        )

    a_vals = agentic_values[:n]
    n_vals = naive_values[:n]
    deltas = [a - b for a, b in zip(a_vals, n_vals, strict=True)]
    a_mean = sum(a_vals) / n
    n_mean = sum(n_vals) / n
    obs_delta = sum(deltas) / n

    rng = random.Random(seed)
    boot_means: list[float] = []
    for _ in range(n_resamples):
        sample_sum = 0.0
        for _ in range(n):
            sample_sum += deltas[rng.randrange(n)]
        boot_means.append(sample_sum / n)

    boot_means.sort()
    low_idx = max(0, int(0.025 * n_resamples))
    high_idx = min(n_resamples - 1, int(0.975 * n_resamples))
    ci_low = round(boot_means[low_idx], 4)
    ci_high = round(boot_means[high_idx], 4)

    return PairedDeltaCI(
        metric=metric_name,
        agentic_mean=round(a_mean, 4),
        naive_mean=round(n_mean, 4),
        mean_delta=round(obs_delta, 4),
        ci_low=ci_low,
        ci_high=ci_high,
        significant_positive=ci_low > 0.0,
        n_pairs=n,
    )


@dataclass(frozen=True)
class JudgeConfig:
    """Connection config for the blind LLM-as-a-judge (prefer a different model family than SUT)."""

    base_url: str
    api_key: str
    model: str
    timeout_seconds: float = 45.0


class BlindLLMJudge:
    """Reference-anchored, mode-blind LLM evaluator with strict JSON parsing."""

    def __init__(
        self,
        config: JudgeConfig,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._config = config
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(config.timeout_seconds)
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def evaluate(
        self,
        *,
        question: BenchmarkQuestion,
        candidate_answer: str,
        citations: list[dict[str, Any]],
    ) -> JudgeMetrics:
        """Score faithfulness, correctness, and citation attribution precision blindly."""
        if citations:
            evidence_block = "\n\n".join(
                f"[{c.get('index', idx)}] source={c.get('filename', 'unknown')}\n"
                f"{str(c.get('excerpt', '')).strip()}"
                for idx, c in enumerate(citations, start=1)
            )
        else:
            evidence_block = "(No evidence chunks retrieved)"

        facts_text = (
            "\n".join(f"- {f}" for f in question.expected_facts)
            if question.expected_facts
            else "- (None; evaluate abstention or general accuracy)"
        )
        user_prompt = (
            f"Question Category: {question.category}\n"
            f"Question: {question.query}\n\n"
            f"Gold Reference Answer:\n{question.reference_answer}\n\n"
            f"Expected Atomic Facts:\n{facts_text}\n\n"
            f"Retrieved Evidence Chunks:\n{evidence_block}\n\n"
            f"Candidate Answer:\n{candidate_answer}"
        )

        url = f"{self._config.base_url.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self._config.api_key:
            headers["Authorization"] = f"Bearer {self._config.api_key}"

        payload: dict[str, Any] = {
            "model": self._config.model,
            "temperature": 0.0,
            "max_tokens": 1500,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }

        resp = await self._client.post(url, headers=headers, json=payload)
        if (
            resp.status_code == 400
            and "json_validate_failed" in resp.text.lower()
        ):
            retry_payload = {k: v for k, v in payload.items() if k != "response_format"}
            resp = await self._client.post(url, headers=headers, json=retry_payload)
        resp.raise_for_status()
        body = resp.json()
        raw_content = str(body["choices"][0]["message"]["content"] or "").strip()
        data = _extract_json_object(raw_content)

        claims_total = max(0, int(data.get("claims_total") or 0))
        claims_supported = max(0, min(claims_total, int(data.get("claims_supported") or 0)))

        # Recompute faithfulness deterministically from claim counts when claims exist.
        if claims_total > 0:
            faithfulness = round(claims_supported / claims_total, 4)
        else:
            faithfulness = _clamp01(data.get("faithfulness"), default=0.0)

        raw_unsupported = data.get("unsupported_claims")
        unsupported = (
            [str(x).strip() for x in raw_unsupported if str(x).strip()]
            if isinstance(raw_unsupported, list)
            else []
        )

        return JudgeMetrics(
            claims_total=claims_total,
            claims_supported=claims_supported,
            faithfulness=faithfulness,
            unsupported_claims=unsupported,
            answer_correctness=_clamp01(data.get("answer_correctness"), default=0.0),
            citation_precision=_clamp01(data.get("citation_precision"), default=0.0),
            rationale=str(data.get("rationale", "")).strip(),
        )


def _extract_json_object(raw_content: str) -> dict[str, Any]:
    cleaned = _JSON_FENCE_RE.sub("", raw_content.strip()).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if 0 <= start < end:
            parsed = json.loads(cleaned[start : end + 1])
        else:
            raise
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object from judge, got {type(parsed).__name__}")
    return parsed


def _clamp01(value: object, *, default: float) -> float:
    try:
        numeric = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return round(max(0.0, min(1.0, numeric)), 4)
