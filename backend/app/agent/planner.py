"""Multi-hop query decomposer and cross-hop entity resolver."""

from __future__ import annotations

import time
from dataclasses import dataclass

from app.agent.state import HopFinding
from app.services.llm_gateway import FailoverCallback, LLMGateway, LLMResponse

PLANNER_SYSTEM_PROMPT = """You are the Multi-Hop Planner for StreamHop.
Decompose the user's complex question into an ordered list of 2 to {max_hops} atomic, sequential search sub-queries.
Rules:
1. Order sub-queries so foundational facts are retrieved first and dependent lookups come next.
2. Keep each sub-query concise, concrete, and optimized for hybrid BM25 + semantic vector search (preserve exact service names, CVE IDs, incident IDs, version numbers, or error codes).
3. If a later sub-query depends on an unknown entity from an earlier step, write a clear placeholder such as "[entity from step 1]".
4. Never produce more than {max_hops} sub-queries.

Return ONLY valid JSON with this exact schema:
{{
  "sub_queries": ["<sub-query 1>", "<sub-query 2>"]
}}"""

RESOLVER_SYSTEM_PROMPT = """You rewrite a planned follow-up search sub-query using concrete entities discovered in previous hops.
Rules:
1. Replace any placeholders or vague references with exact identifiers (service names, versions, incident IDs, dates, error codes) from the prior findings.
2. Keep the rewritten search query concise (under 25 words) and keyword-rich for BM25 + vector search.
3. Do NOT answer the question; only output the concrete search query.

Return ONLY valid JSON with this exact schema:
{
  "resolved_query": "<concrete search query>"
}"""


@dataclass(frozen=True)
class PlanResult:
    """Ordered sub-query plan returned by QueryPlanner.plan()."""

    sub_queries: list[str]
    latency_ms: float
    llm_response: LLMResponse


@dataclass(frozen=True)
class ResolveResult:
    """Resolved concrete query for hop N > 1."""

    resolved_query: str
    latency_ms: float
    llm_response: LLMResponse | None = None


class QueryPlanner:
    """Decomposes MULTI_HOP queries and resolves inter-hop dependencies."""

    def __init__(self, llm_gateway: LLMGateway) -> None:
        self._llm = llm_gateway

    async def plan(
        self,
        query: str,
        *,
        max_hops: int,
        simulate_primary_failure: bool = False,
        on_failover: FailoverCallback | None = None,
    ) -> PlanResult:
        """Decompose a multi-hop query into 2..max_hops ordered sub-queries."""
        started = time.perf_counter()
        bounded_max = max(1, max_hops)
        messages = [
            {
                "role": "system",
                "content": PLANNER_SYSTEM_PROMPT.format(max_hops=bounded_max),
            },
            {"role": "user", "content": f"User question:\n{query}"},
        ]

        data, llm_resp = await self._llm.complete_json(
            messages=messages,
            temperature=0.0,
            max_tokens=300,
            simulate_primary_failure=simulate_primary_failure,
            on_failover=on_failover,
        )

        raw_list = data.get("sub_queries")
        sub_queries: list[str] = []
        if isinstance(raw_list, list):
            for item in raw_list:
                cleaned = str(item).strip()
                if cleaned and cleaned not in sub_queries:
                    sub_queries.append(cleaned)

        if not sub_queries:
            sub_queries = [query.strip()]
        else:
            sub_queries = sub_queries[:bounded_max]

        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return PlanResult(
            sub_queries=sub_queries,
            latency_ms=latency_ms,
            llm_response=llm_resp,
        )

    async def resolve_sub_query(
        self,
        *,
        original_query: str,
        planned_sub_query: str,
        prior_findings: list[HopFinding],
        simulate_primary_failure: bool = False,
        on_failover: FailoverCallback | None = None,
    ) -> ResolveResult:
        """Substitute concrete entities learned in earlier hops into the next search query."""
        if not prior_findings:
            return ResolveResult(resolved_query=planned_sub_query, latency_ms=0.0)

        started = time.perf_counter()
        findings_text = "\n".join(
            f"- Hop {f.hop} ({f.resolved_query}): {f.finding}" for f in prior_findings
        )
        messages = [
            {"role": "system", "content": RESOLVER_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Original question: {original_query}\n\n"
                    f"Prior hop findings:\n{findings_text}\n\n"
                    f"Next planned sub-query: {planned_sub_query}"
                ),
            },
        ]

        data, llm_resp = await self._llm.complete_json(
            messages=messages,
            temperature=0.0,
            max_tokens=150,
            simulate_primary_failure=simulate_primary_failure,
            on_failover=on_failover,
        )
        resolved = str(data.get("resolved_query", "")).strip() or planned_sub_query
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return ResolveResult(
            resolved_query=resolved,
            latency_ms=latency_ms,
            llm_response=llm_resp,
        )
