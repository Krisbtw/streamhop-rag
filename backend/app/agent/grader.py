"""Corrective relevance grader, query rewriter, and per-hop finding extractor."""

from __future__ import annotations

import time
from dataclasses import dataclass

from app.schemas.query import RetrievedChunk
from app.services.llm_gateway import FailoverCallback, LLMGateway, LLMResponse

GRADER_SYSTEM_PROMPT = """You are the Corrective Relevance Grader for StreamHop.
Evaluate whether the retrieved document chunks contain sufficient concrete evidence to answer the current sub-query.

Rules:
1. Score relevance from 0.0 (completely irrelevant) to 1.0 (directly and completely answers the sub-query).
2. Set "relevant": true ONLY if the chunks contain specific facts that meaningfully answer or advance the sub-query (score >= 0.55).
3. If "relevant" is false, provide a sharper "rewritten_query" optimized for hybrid BM25 + semantic search (try alternate technical synonyms, component names, or narrower keywords).
4. Extract a concise 1-2 sentence "hop_finding" strictly grounded in the provided chunks (never invent facts not present in the chunks) and list the supporting "chunk_ids".

Return ONLY valid JSON with this exact schema:
{
  "relevant": true | false,
  "relevance_score": 0.0,
  "reason": "<brief explanation>",
  "rewritten_query": "<better search query or null if relevant>",
  "hop_finding": "<grounded 1-2 sentence summary of evidence found, or 'No sufficient evidence found.'>",
  "chunk_ids": ["<chunk_id_1>"]
}"""

DEFAULT_RELEVANCE_THRESHOLD = 0.55


@dataclass(frozen=True)
class GradeResult:
    """Structured relevance judgment and extracted finding for a retrieval hop."""

    relevant: bool
    relevance_score: float
    reason: str
    rewritten_query: str | None
    hop_finding: str
    supporting_chunk_ids: list[str]
    latency_ms: float
    llm_response: LLMResponse | None = None


class RelevanceGrader:
    """Grades reranked chunks in one LLM pass: decides rewrite vs grounded hop finding."""

    def __init__(
        self,
        llm_gateway: LLMGateway,
        *,
        relevance_threshold: float = DEFAULT_RELEVANCE_THRESHOLD,
    ) -> None:
        self._llm = llm_gateway
        self._threshold = relevance_threshold

    async def grade(
        self,
        *,
        original_query: str,
        sub_query: str,
        chunks: list[RetrievedChunk],
        allow_rewrite: bool,
        simulate_primary_failure: bool = False,
        on_failover: FailoverCallback | None = None,
    ) -> GradeResult:
        """Assess retrieved chunks and optionally suggest a sharper rewrite."""
        started = time.perf_counter()

        if not chunks:
            fallback_rewrite = _fallback_rewrite(sub_query, original_query) if allow_rewrite else None
            return GradeResult(
                relevant=False,
                relevance_score=0.0,
                reason="No candidate chunks were returned by retrieval.",
                rewritten_query=fallback_rewrite,
                hop_finding="No relevant evidence retrieved for this sub-query.",
                supporting_chunk_ids=[],
                latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
                llm_response=None,
            )

        valid_ids = {c.chunk_id for c in chunks}
        formatted_chunks = "\n\n".join(
            f"chunk_id={c.chunk_id} | file={c.filename} | rerank_score={c.rerank_score}\n{c.text[:1200]}"
            for c in chunks
        )
        messages = [
            {"role": "system", "content": GRADER_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Original user question: {original_query}\n"
                    f"Current sub-query: {sub_query}\n"
                    f"Rewrite permitted: {str(allow_rewrite).lower()}\n\n"
                    f"Retrieved chunks:\n{formatted_chunks}"
                ),
            },
        ]

        data, llm_resp = await self._llm.complete_json(
            messages=messages,
            temperature=0.0,
            max_tokens=320,
            simulate_primary_failure=simulate_primary_failure,
            on_failover=on_failover,
        )

        score = _clamp_score(data.get("relevance_score"), default=0.0)
        relevant = bool(data.get("relevant")) and score >= self._threshold
        reason = str(data.get("reason", "")).strip() or "Graded by relevance judge."

        raw_rewrite = data.get("rewritten_query")
        rewritten: str | None = None
        if allow_rewrite and not relevant:
            candidate = str(raw_rewrite).strip() if raw_rewrite is not None else ""
            if candidate and candidate.lower() != sub_query.strip().lower():
                rewritten = candidate
            else:
                rewritten = _fallback_rewrite(sub_query, original_query)

        hop_finding = (
            str(data.get("hop_finding", "")).strip()
            or "Evidence retrieved; see cited chunks."
        )
        raw_ids = data.get("chunk_ids")
        supporting_ids = (
            [str(cid) for cid in raw_ids if str(cid) in valid_ids]
            if isinstance(raw_ids, list)
            else []
        )
        if not supporting_ids and relevant:
            supporting_ids = [chunks[0].chunk_id]

        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return GradeResult(
            relevant=relevant,
            relevance_score=score,
            reason=reason,
            rewritten_query=rewritten,
            hop_finding=hop_finding,
            supporting_chunk_ids=supporting_ids,
            latency_ms=latency_ms,
            llm_response=llm_resp,
        )


def _clamp_score(value: object, *, default: float) -> float:
    try:
        numeric = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return round(max(0.0, min(1.0, numeric)), 4)


def _fallback_rewrite(sub_query: str, original_query: str) -> str | None:
    if sub_query.strip().lower() != original_query.strip().lower():
        return f"{sub_query.strip()} {original_query.strip()}"[:200]
    return f"{sub_query.strip()} architecture incident changelog details"
