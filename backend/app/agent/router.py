"""Adaptive query classifier deciding GENERAL vs DIRECT vs MULTI_HOP execution."""

from __future__ import annotations

import time
from dataclasses import dataclass

from app.logging_config import get_logger
from app.schemas.query import RouteType
from app.services.llm_gateway import FailoverCallback, LLMGateway, LLMResponse

logger = get_logger(__name__)

ROUTER_SYSTEM_PROMPT = """You are the Query Router for StreamHop, a technical document intelligence engine.
Classify the user's query into EXACTLY ONE route:
- "general": Pure greeting, chitchat, or general computer-science/math question that does NOT ask about internal systems, incidents, architecture, services, changelogs, policies, or uploaded documents.
- "direct": Asks for a single fact, definition, metric, version, or lookup that can likely be answered from one document or one search step.
- "multi_hop": Requires combining facts across multiple documents, tracing a dependency chain (e.g., incident -> affected service -> changelog/remediation), comparing two or more entities/events, or answering a question where step 2 depends on an entity discovered in step 1.

When uncertain between "general" and "direct", prefer "direct" so answers stay grounded in indexed documents.

Return ONLY valid JSON with this exact schema:
{
  "route": "general" | "direct" | "multi_hop",
  "reason": "<concise 1-sentence justification>"
}"""


@dataclass(frozen=True)
class RouteDecision:
    """Output of QueryRouter.route()."""

    route: RouteType
    reason: str
    latency_ms: float
    llm_response: LLMResponse


class QueryRouter:
    """Routes incoming queries to save tokens on general prompts and expand multi-hop prompts."""

    def __init__(self, llm_gateway: LLMGateway) -> None:
        self._llm = llm_gateway

    async def route(
        self,
        query: str,
        *,
        simulate_primary_failure: bool = False,
        on_failover: FailoverCallback | None = None,
    ) -> RouteDecision:
        """Classify query into GENERAL, DIRECT, or MULTI_HOP."""
        started = time.perf_counter()
        messages = [
            {"role": "system", "content": ROUTER_SYSTEM_PROMPT},
            {"role": "user", "content": f"User query:\n{query}"},
        ]

        data, llm_resp = await self._llm.complete_json(
            messages=messages,
            temperature=0.0,
            max_tokens=160,
            simulate_primary_failure=simulate_primary_failure,
            on_failover=on_failover,
        )

        raw_route = str(data.get("route", "")).strip().lower()
        reason = str(data.get("reason", "")).strip() or "Classified by adaptive query router."

        try:
            selected = RouteType(raw_route)
        except ValueError:
            logger.warning("router_invalid_route_defaulting_direct", raw_route=raw_route)
            selected = RouteType.DIRECT
            reason = f"Defaulted to direct lookup (unrecognized route '{raw_route}')."

        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return RouteDecision(
            route=selected,
            reason=reason,
            latency_ms=latency_ms,
            llm_response=llm_resp,
        )
