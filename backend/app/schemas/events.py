"""Typed Server-Sent Events (SSE) event payloads streamed by /api/v1/query/stream."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.query import (
    CircuitState,
    Citation,
    QueryResponse,
    RetrievedChunk,
    RouteType,
    Telemetry,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class SSEEventType(str, Enum):
    """Canonical SSE event names emitted by StreamHop."""

    CACHE_CHECK = "cache_check"
    CACHE_HIT = "cache_hit"
    ROUTE_SELECTED = "route_selected"
    PLAN_CREATED = "plan_created"
    HOP_STARTED = "hop_started"
    RETRIEVAL_COMPLETE = "retrieval_complete"
    RERANK_COMPLETE = "rerank_complete"
    REWRITE_TRIGGERED = "rewrite_triggered"
    LLM_FAILOVER = "llm_failover"
    VERIFICATION_COMPLETE = "verification_complete"
    TOKEN = "token"
    FINAL_RESPONSE = "final_response"
    ERROR = "error"


class CacheCheckPayload(BaseModel):
    """Emitted after checking the Redis semantic cache."""

    hit: bool
    bypassed: bool = False
    similarity: float | None = None
    threshold: float = Field(ge=0.0, le=1.0)
    index_version: str | None = None
    latency_ms: float = Field(default=0.0, ge=0.0)


class CacheHitPayload(BaseModel):
    """Emitted when a valid semantic cache entry satisfies the request."""

    similarity: float = Field(ge=0.0, le=1.0)
    cached_query: str
    index_version: str
    latency_ms: float = Field(default=0.0, ge=0.0)


class RouteSelectedPayload(BaseModel):
    """Emitted when the router classifies the incoming query."""

    route: RouteType
    reason: str
    latency_ms: float = Field(default=0.0, ge=0.0)


class PlanCreatedPayload(BaseModel):
    """Emitted when the planner decomposes a query into ordered sub-queries."""

    sub_queries: list[str] = Field(min_length=1)
    max_hops: int = Field(ge=1)
    latency_ms: float = Field(default=0.0, ge=0.0)


class HopStartedPayload(BaseModel):
    """Emitted at the start of each iterative retrieval hop."""

    hop: int = Field(ge=1)
    sub_query: str
    attempt: int = Field(default=1, ge=1)


class RetrievalCompletePayload(BaseModel):
    """Emitted after Pathway hybrid retrieval completes for a hop."""

    hop: int = Field(ge=1)
    query_used: str
    chunks_count: int = Field(ge=0)
    chunks: list[RetrievedChunk] = Field(default_factory=list)
    latency_ms: float = Field(default=0.0, ge=0.0)


class RerankCompletePayload(BaseModel):
    """Emitted after ONNX cross-encoder reranking completes for a hop."""

    hop: int = Field(ge=1)
    top_n: int = Field(ge=0)
    chunks: list[RetrievedChunk] = Field(default_factory=list)
    latency_ms: float = Field(default=0.0, ge=0.0)


class RewriteTriggeredPayload(BaseModel):
    """Emitted when the relevance grader triggers a corrective query rewrite."""

    hop: int = Field(ge=1)
    original_query: str
    rewritten_query: str
    relevance_score: float = Field(ge=0.0, le=1.0)
    reason: str


class LLMFailoverPayload(BaseModel):
    """Emitted when the LLM gateway trips/bypasses primary and fails over."""

    from_provider: str
    to_provider: str
    from_model: str
    to_model: str
    circuit_state: CircuitState
    reason: str
    simulated: bool = False


class VerificationCompletePayload(BaseModel):
    """Emitted after the grounding/faithfulness verifier evaluates the draft answer."""

    score: float = Field(ge=0.0, le=1.0)
    passed: bool
    revised: bool = False
    unsupported_claims: list[str] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    latency_ms: float = Field(default=0.0, ge=0.0)


class TokenPayload(BaseModel):
    """Single streamed output token delta."""

    text: str


class FinalResponsePayload(BaseModel):
    """Terminal success payload carrying full answer, citations, trace, and telemetry."""

    response: QueryResponse
    telemetry: Telemetry


class ErrorPayload(BaseModel):
    """Terminal error payload emitted when request execution fails."""

    code: str
    message: str
    recoverable: bool = False


SSEEventPayload = (
    CacheCheckPayload
    | CacheHitPayload
    | RouteSelectedPayload
    | PlanCreatedPayload
    | HopStartedPayload
    | RetrievalCompletePayload
    | RerankCompletePayload
    | RewriteTriggeredPayload
    | LLMFailoverPayload
    | VerificationCompletePayload
    | TokenPayload
    | FinalResponsePayload
    | ErrorPayload
)


class SSEEvent(BaseModel):
    """Standard envelope serialized onto the text/event-stream wire format."""

    event: SSEEventType
    request_id: str
    timestamp: datetime = Field(default_factory=_utc_now)
    data: dict[str, Any]

    def to_sse(self) -> str:
        """Format this event as a valid SSE frame."""
        envelope = {
            "event": self.event.value,
            "request_id": self.request_id,
            "timestamp": self.timestamp.isoformat(),
            "data": self.data,
        }
        return f"event: {self.event.value}\ndata: {json.dumps(envelope, ensure_ascii=False)}\n\n"


def make_sse_event(
    event_type: SSEEventType,
    request_id: str,
    payload: SSEEventPayload | dict[str, Any],
) -> SSEEvent:
    """Construct an SSEEvent envelope from a typed payload model or plain dict."""
    data = payload.model_dump(mode="json") if isinstance(payload, BaseModel) else payload
    return SSEEvent(event=event_type, request_id=request_id, data=data)
