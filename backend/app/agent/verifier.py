"""Grounded answer synthesis and hallucination/faithfulness verification."""

from __future__ import annotations

import time
from dataclasses import dataclass

from app.agent.state import HopFinding
from app.services.llm_gateway import FailoverCallback, LLMGateway, LLMResponse

GENERAL_SYSTEM_PROMPT = """You are StreamHop, a precise technical assistant.
Answer the user's general question clearly and concisely. Do not fabricate citations to internal documents."""

SYNTHESIZER_SYSTEM_PROMPT = """You are the Grounded Synthesizer for StreamHop.
Answer the user's question using ONLY the numbered Evidence Chunks provided below.

Strict Grounding Rules:
1. Every factual claim MUST include an inline numeric citation matching the evidence block, such as [1] or [1][2].
2. Do NOT use outside knowledge or extrapolate facts not explicitly supported by the Evidence Chunks.
3. If the evidence is incomplete or does not answer part of the question, state clearly what is missing instead of guessing.
4. Keep the answer direct, structured, and technically accurate."""

VERIFIER_SYSTEM_PROMPT = """You are a strict Citation & Faithfulness Auditor for StreamHop.
Audit every factual claim in the Draft Answer against the numbered Evidence Chunks.

Scoring Rules:
1. Check whether each factual sentence is directly supported by the exact chunk(s) it cites (or another provided chunk).
2. Compute faithfulness "score" in [0.0, 1.0]:
   - 1.0: Every factual claim is strictly supported by the evidence with accurate citations.
   - 0.75-0.99: Minor wording imprecision, all core facts supported.
   - < 0.75: One or more unsupported claims, invented numbers/versions, or wrong citations.
3. List every unsupported or mis-cited claim in "unsupported_claims".
4. If score < {min_score}, write a "revised_answer" that removes or explicitly qualifies all unsupported claims while preserving accurate inline citations [1], [2]. If score >= {min_score}, set "revised_answer" to null.

Return ONLY valid JSON with this exact schema:
{{
  "score": 0.0,
  "unsupported_claims": ["<claim 1>"],
  "revised_answer": "<corrected grounded answer or null>"
}}"""


@dataclass(frozen=True)
class SynthesisResult:
    """Draft answer returned by GroundedSynthesizer."""

    answer: str
    latency_ms: float
    llm_response: LLMResponse


@dataclass(frozen=True)
class VerificationResult:
    """Faithfulness audit result and optional corrected answer."""

    score: float
    passed: bool
    revised: bool
    unsupported_claims: list[str]
    final_answer: str
    latency_ms: float
    llm_response: LLMResponse


class GroundedSynthesizer:
    """Generates general or strictly cited answers from budgeted evidence."""

    def __init__(self, llm_gateway: LLMGateway) -> None:
        self._llm = llm_gateway

    async def answer_general(
        self,
        query: str,
        *,
        simulate_primary_failure: bool = False,
        on_failover: FailoverCallback | None = None,
    ) -> SynthesisResult:
        """Answer a GENERAL route query without retrieval."""
        started = time.perf_counter()
        messages = [
            {"role": "system", "content": GENERAL_SYSTEM_PROMPT},
            {"role": "user", "content": query},
        ]
        llm_resp = await self._llm.complete(
            messages=messages,
            temperature=0.1,
            max_tokens=700,
            simulate_primary_failure=simulate_primary_failure,
            on_failover=on_failover,
        )
        return SynthesisResult(
            answer=llm_resp.content.strip(),
            latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
            llm_response=llm_resp,
        )

    async def synthesize(
        self,
        *,
        query: str,
        context_block: str,
        hop_findings: list[HopFinding],
        simulate_primary_failure: bool = False,
        on_failover: FailoverCallback | None = None,
    ) -> SynthesisResult:
        """Synthesize a cited answer from collected evidence chunks and hop notes."""
        started = time.perf_counter()
        findings_section = ""
        if hop_findings:
            lines = "\n".join(
                f"- Hop {f.hop} ({f.resolved_query}): {f.finding}" for f in hop_findings
            )
            findings_section = f"\n\nIntermediate Hop Findings:\n{lines}"

        messages = [
            {"role": "system", "content": SYNTHESIZER_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Question:\n{query}\n\n"
                    f"Evidence Chunks:\n{context_block}"
                    f"{findings_section}"
                ),
            },
        ]
        llm_resp = await self._llm.complete(
            messages=messages,
            temperature=0.0,
            max_tokens=900,
            simulate_primary_failure=simulate_primary_failure,
            on_failover=on_failover,
        )
        return SynthesisResult(
            answer=llm_resp.content.strip(),
            latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
            llm_response=llm_resp,
        )


class AnswerVerifier:
    """Verifies factual grounding of a draft answer and applies one corrective revision if needed."""

    def __init__(self, llm_gateway: LLMGateway) -> None:
        self._llm = llm_gateway

    async def verify(
        self,
        *,
        query: str,
        draft_answer: str,
        context_block: str,
        min_score: float,
        simulate_primary_failure: bool = False,
        on_failover: FailoverCallback | None = None,
    ) -> VerificationResult:
        """Audit draft answer against evidence and revise once if below min_score."""
        started = time.perf_counter()
        messages = [
            {
                "role": "system",
                "content": VERIFIER_SYSTEM_PROMPT.format(min_score=min_score),
            },
            {
                "role": "user",
                "content": (
                    f"Question:\n{query}\n\n"
                    f"Evidence Chunks:\n{context_block}\n\n"
                    f"Draft Answer:\n{draft_answer}"
                ),
            },
        ]

        data, llm_resp = await self._llm.complete_json(
            messages=messages,
            temperature=0.0,
            max_tokens=900,
            simulate_primary_failure=simulate_primary_failure,
            on_failover=on_failover,
        )

        score = _clamp_score(data.get("score"), default=0.0)
        raw_claims = data.get("unsupported_claims")
        unsupported_claims = (
            [str(c).strip() for c in raw_claims if str(c).strip()]
            if isinstance(raw_claims, list)
            else []
        )

        passed = score >= min_score
        revised = False
        final_answer = draft_answer

        if not passed:
            candidate = data.get("revised_answer")
            if isinstance(candidate, str) and candidate.strip():
                final_answer = candidate.strip()
                revised = True

        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return VerificationResult(
            score=score,
            passed=passed,
            revised=revised,
            unsupported_claims=unsupported_claims,
            final_answer=final_answer,
            latency_ms=latency_ms,
            llm_response=llm_resp,
        )


def _clamp_score(value: object, *, default: float) -> float:
    try:
        numeric = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return round(max(0.0, min(1.0, numeric)), 4)
