"""Mutable execution state, token-budgeted context assembly, and telemetry tracking."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np

from app.schemas.query import (
    Citation,
    QueryMode,
    RetrievedChunk,
    RouteType,
    Telemetry,
    TraceStep,
)
from app.services.llm_gateway import LLMResponse


@dataclass
class HopFinding:
    """Compact factual summary produced at the end of a single retrieval hop."""

    hop: int
    sub_query: str
    resolved_query: str
    finding: str
    chunk_ids: list[str] = field(default_factory=list)
    rewrite_count: int = 0


@dataclass
class AgentState:
    """Per-request state passed across Router, Planner, Grader, Synthesizer, and Verifier."""

    request_id: str
    query: str
    mode: QueryMode
    bypass_cache: bool = False
    simulate_primary_failure: bool = False
    index_version: str | None = None
    route: RouteType | None = None
    sub_queries: list[str] = field(default_factory=list)
    hop_findings: list[HopFinding] = field(default_factory=list)
    collected_chunks: dict[str, RetrievedChunk] = field(default_factory=dict)
    citations: list[Citation] = field(default_factory=list)
    trace: list[TraceStep] = field(default_factory=list)

    # Telemetry accumulators
    started_at: float = field(default_factory=time.perf_counter)
    cache_hit: bool = False
    cache_similarity: float | None = None
    query_embedding: np.ndarray | None = None
    active_provider: str | None = None
    active_model: str | None = None
    failover_occurred: bool = False
    retrieval_latency_ms: float = 0.0
    rerank_latency_ms: float = 0.0
    llm_latency_ms: float = 0.0
    hops_executed: int = 0
    rewrites_executed: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    faithfulness_score: float | None = None

    def record_llm_response(self, response: LLMResponse) -> None:
        """Accumulate LLM latency, token usage, active provider, and failover state."""
        self.active_provider = response.provider
        self.active_model = response.model
        self.llm_latency_ms = round(self.llm_latency_ms + response.latency_ms, 2)
        self.prompt_tokens += response.usage.prompt_tokens
        self.completion_tokens += response.usage.completion_tokens
        self.total_tokens += response.usage.total_tokens
        if response.failover_occurred:
            self.failover_occurred = True

    def add_chunks(self, chunks: list[RetrievedChunk]) -> None:
        """Merge retrieved chunks by chunk_id, keeping the highest-scored version."""
        for chunk in chunks:
            existing = self.collected_chunks.get(chunk.chunk_id)
            if existing is None or _chunk_rank_score(chunk) > _chunk_rank_score(existing):
                self.collected_chunks[chunk.chunk_id] = chunk

    def add_trace(
        self,
        *,
        step: str,
        summary: str,
        hop: int | None = None,
        status: Literal["ok", "skipped", "warning", "error"] = "ok",
        latency_ms: float = 0.0,
        details: dict[str, Any] | None = None,
    ) -> TraceStep:
        """Append a structured TraceStep to the execution trace."""
        entry = TraceStep(
            step=step,
            hop=hop,
            status=status,
            latency_ms=round(max(0.0, latency_ms), 2),
            summary=summary,
            details=details or {},
        )
        self.trace.append(entry)
        return entry

    def build_context_and_citations(
        self,
        *,
        max_context_tokens: int,
        excerpt_chars: int = 280,
    ) -> tuple[str, list[Citation]]:
        """Assemble a strictly token-budgeted numbered evidence block and Citation list."""
        ranked = sorted(
            self.collected_chunks.values(),
            key=_chunk_rank_score,
            reverse=True,
        )

        sections: list[str] = []
        citations: list[Citation] = []
        used_tokens = 0

        for chunk in ranked:
            est_tokens = chunk.token_count or max(1, len(chunk.text) // 4)
            header_overhead = 24
            if sections and (used_tokens + est_tokens + header_overhead) > max_context_tokens:
                break

            idx = len(citations) + 1
            text = chunk.text.strip()
            if not sections and (est_tokens + header_overhead) > max_context_tokens:
                # Never return empty context if a single chunk exceeds budget; truncate cleanly.
                max_chars = max(256, (max_context_tokens - header_overhead) * 4)
                text = text[:max_chars].rstrip() + "..."
                est_tokens = max_context_tokens - header_overhead

            page_tag = f", page={chunk.page}" if chunk.page is not None else ""
            sections.append(
                f"[{idx}] source={chunk.filename} (chunk_id={chunk.chunk_id}{page_tag})\n{text}"
            )
            citations.append(
                Citation(
                    index=idx,
                    chunk_id=chunk.chunk_id,
                    filename=chunk.filename,
                    path=chunk.path,
                    excerpt=_make_excerpt(text, max_chars=excerpt_chars),
                    rrf_score=chunk.rrf_score,
                    rerank_score=chunk.rerank_score,
                    page=chunk.page,
                )
            )
            used_tokens += est_tokens + header_overhead

        self.citations = citations
        return "\n\n".join(sections), citations

    def total_latency_ms(self) -> float:
        """Compute elapsed wall-clock latency in milliseconds."""
        return round((time.perf_counter() - self.started_at) * 1000.0, 2)

    def to_telemetry(self) -> Telemetry:
        """Materialize a Telemetry snapshot from accumulated state."""
        return Telemetry(
            request_id=self.request_id,
            mode=self.mode,
            route=self.route,
            cache_hit=self.cache_hit,
            cache_similarity=self.cache_similarity,
            index_version=self.index_version,
            active_provider=self.active_provider,
            active_model=self.active_model,
            failover_occurred=self.failover_occurred,
            total_latency_ms=self.total_latency_ms(),
            retrieval_latency_ms=round(self.retrieval_latency_ms, 2),
            rerank_latency_ms=round(self.rerank_latency_ms, 2),
            llm_latency_ms=round(self.llm_latency_ms, 2),
            hops_executed=self.hops_executed,
            rewrites_executed=self.rewrites_executed,
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
            total_tokens=self.total_tokens,
            faithfulness_score=self.faithfulness_score,
        )


def _chunk_rank_score(chunk: RetrievedChunk) -> float:
    if chunk.rerank_score is not None:
        return chunk.rerank_score
    return chunk.rrf_score


def _make_excerpt(text: str, *, max_chars: int) -> str:
    single_line = " ".join(text.split())
    if len(single_line) <= max_chars:
        return single_line
    return single_line[: max_chars - 3].rstrip() + "..."
