"""Query endpoints: JSON (/api/v1/query) and SSE streaming (/api/v1/query/stream)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from app.agent.orchestrator import AgentOrchestrator, OrchestratorError
from app.schemas.query import QueryRequest, QueryResponse

router = APIRouter(prefix="/api/v1", tags=["query"])


def _get_orchestrator(request: Request) -> AgentOrchestrator:
    return request.app.state.orchestrator


@router.post("/query", response_model=QueryResponse)
async def run_query(payload: QueryRequest, request: Request) -> QueryResponse:
    """Execute the RAG pipeline and return the complete structured QueryResponse."""
    orchestrator = _get_orchestrator(request)
    req_id = f"req-{uuid.uuid4().hex[:12]}"
    try:
        return await orchestrator.run(payload, request_id=req_id)
    except OrchestratorError as exc:
        http_status = (
            status.HTTP_503_SERVICE_UNAVAILABLE
            if exc.code in {"pathway_retrieval_error", "llm_gateway_error"}
            else status.HTTP_502_BAD_GATEWAY
        )
        raise HTTPException(
            status_code=http_status,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc


@router.post("/query/stream")
async def stream_query(payload: QueryRequest, request: Request) -> StreamingResponse:
    """Execute the RAG pipeline and stream typed Server-Sent Events in real time."""
    orchestrator = _get_orchestrator(request)
    req_id = f"req-{uuid.uuid4().hex[:12]}"

    async def _event_stream() -> AsyncIterator[str]:
        async for event in orchestrator.stream(payload, request_id=req_id):
            yield event.to_sse()

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-Request-ID": req_id,
        },
    )
