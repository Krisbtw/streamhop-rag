"""Core Pydantic v2 request, retrieval, trace, telemetry, and response schemas."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


def _utc_now() -> datetime:
    return datetime.now(UTC)


class QueryMode(str, Enum):
    """Execution mode selectable per request."""

    AGENTIC = "agentic"
    NAIVE = "naive"


class RouteType(str, Enum):
    """Adaptive query routing classification produced by the router agent."""

    GENERAL = "general"
    DIRECT = "direct"
    MULTI_HOP = "multi_hop"


class CircuitState(str, Enum):
    """Circuit breaker state per LLM provider."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class QueryRequest(BaseModel):
    """Incoming request body for /api/v1/query and /api/v1/query/stream."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=4000)
    mode: QueryMode = Field(default=QueryMode.AGENTIC)
    bypass_cache: bool = Field(default=False)
    simulate_primary_failure: bool = Field(default=False)


class PathwayStatistics(BaseModel):
    """Parsed response from Pathway GET /v1/statistics."""

    file_count: int = Field(ge=0)
    last_modified: int | None = None
    last_indexed: int | None = None
    index_version: str


class RetrievedChunk(BaseModel):
    """Single document chunk returned by Pathway retrieval and/or ONNX reranking."""

    chunk_id: str
    text: str
    path: str
    filename: str
    rrf_score: float = Field(
        description="Positive relevance score converted from Pathway's negative RRF dist (-dist)."
    )
    raw_dist: float = Field(
        description="Original unmodified dist returned by Pathway /v1/retrieve."
    )
    rerank_score: float | None = Field(
        default=None,
        description="Cross-encoder logit/score assigned by fastembed TextCrossEncoder.",
    )
    chunk_index: int | None = None
    total_chunks: int | None = None
    token_count: int | None = None
    page: int | None = None
    modified_at: int | None = None
    seen_at: int | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class Citation(BaseModel):
    """Grounding citation linked to inline [1], [2] answer markers."""

    index: int = Field(ge=1)
    chunk_id: str
    filename: str
    path: str
    excerpt: str
    rrf_score: float | None = None
    rerank_score: float | None = None
    page: int | None = None


class TraceStep(BaseModel):
    """Single recorded step in the live execution trace."""

    step: str
    hop: int | None = None
    status: Literal["ok", "skipped", "warning", "error"] = "ok"
    latency_ms: float = Field(default=0.0, ge=0.0)
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=_utc_now)


class CircuitBreakerStatus(BaseModel):
    """Live health and transition telemetry for one LLM provider circuit breaker."""

    provider: str
    model: str
    state: CircuitState
    consecutive_failures: int = Field(default=0, ge=0)
    failure_threshold: int = Field(ge=1)
    recovery_seconds: float = Field(gt=0)
    opened_at: float | None = None
    retry_after_seconds: float | None = Field(default=None, ge=0.0)
    last_error: str | None = None
    total_requests: int = Field(default=0, ge=0)
    total_failures: int = Field(default=0, ge=0)
    total_failovers: int = Field(default=0, ge=0)


class Telemetry(BaseModel):
    """Per-request latency, cache, routing, LLM, token, and grounding metrics."""

    request_id: str
    mode: QueryMode
    route: RouteType | None = None
    cache_hit: bool = False
    cache_similarity: float | None = None
    index_version: str | None = None
    active_provider: str | None = None
    active_model: str | None = None
    failover_occurred: bool = False
    total_latency_ms: float = Field(default=0.0, ge=0.0)
    retrieval_latency_ms: float = Field(default=0.0, ge=0.0)
    rerank_latency_ms: float = Field(default=0.0, ge=0.0)
    llm_latency_ms: float = Field(default=0.0, ge=0.0)
    hops_executed: int = Field(default=0, ge=0)
    rewrites_executed: int = Field(default=0, ge=0)
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    faithfulness_score: float | None = Field(default=None, ge=0.0, le=1.0)


class QueryResponse(BaseModel):
    """Final structured answer payload returned by POST /api/v1/query and SSE final_response."""

    request_id: str
    query: str
    answer: str
    mode: QueryMode
    route: RouteType | None = None
    citations: list[Citation] = Field(default_factory=list)
    trace: list[TraceStep] = Field(default_factory=list)
    telemetry: Telemetry
    created_at: datetime = Field(default_factory=_utc_now)
