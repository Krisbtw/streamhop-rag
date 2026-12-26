"""Full async multi-hop Agentic RAG state machine emitting typed SSE events."""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator

from app.agent.grader import RelevanceGrader
from app.agent.planner import QueryPlanner
from app.agent.router import QueryRouter
from app.agent.state import AgentState, HopFinding
from app.agent.verifier import AnswerVerifier, GroundedSynthesizer
from app.config import Settings, get_settings
from app.logging_config import bind_request_id, get_logger, reset_request_id
from app.schemas.events import (
    CacheCheckPayload,
    CacheHitPayload,
    ErrorPayload,
    FinalResponsePayload,
    HopStartedPayload,
    LLMFailoverPayload,
    PlanCreatedPayload,
    RerankCompletePayload,
    RetrievalCompletePayload,
    RewriteTriggeredPayload,
    RouteSelectedPayload,
    SSEEvent,
    SSEEventType,
    TokenPayload,
    VerificationCompletePayload,
    make_sse_event,
)
from app.schemas.query import (
    QueryMode,
    QueryRequest,
    QueryResponse,
    RouteType,
)
from app.services.llm_gateway import LLMGateway, LLMGatewayError
from app.services.pathway_client import PathwayClient, PathwayClientError
from app.services.reranker import ONNXReranker
from app.services.semantic_cache import SemanticCache

logger = get_logger(__name__)

_NO_EVIDENCE_ANSWER = (
    "I could not find relevant information in the currently indexed documents to answer this question."
)


class OrchestratorError(RuntimeError):
    """Raised by AgentOrchestrator.run() when the pipeline emits a terminal error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class AgentOrchestrator:
    """Executes StreamHop's end-to-end streaming RAG pipeline in AGENTIC or NAIVE mode."""

    def __init__(
        self,
        *,
        pathway_client: PathwayClient,
        reranker: ONNXReranker,
        semantic_cache: SemanticCache,
        llm_gateway: LLMGateway,
        settings: Settings | None = None,
    ) -> None:
        self._pathway = pathway_client
        self._reranker = reranker
        self._cache = semantic_cache
        self._llm = llm_gateway
        self._settings = settings or get_settings()

        self._router = QueryRouter(llm_gateway)
        self._planner = QueryPlanner(llm_gateway)
        self._grader = RelevanceGrader(llm_gateway)
        self._synthesizer = GroundedSynthesizer(llm_gateway)
        self._verifier = AnswerVerifier(llm_gateway)

    async def run(
        self,
        request: QueryRequest,
        *,
        request_id: str | None = None,
    ) -> QueryResponse:
        """Execute the full pipeline and return the final structured QueryResponse."""
        final_response: QueryResponse | None = None
        stream_gen = self.stream(request, request_id=request_id)
        try:
            async for event in stream_gen:
                if event.event is SSEEventType.FINAL_RESPONSE:
                    payload = FinalResponsePayload.model_validate(event.data)
                    final_response = payload.response
                elif event.event is SSEEventType.ERROR:
                    err = ErrorPayload.model_validate(event.data)
                    raise OrchestratorError(code=err.code, message=err.message)
        finally:
            await stream_gen.aclose()

        if final_response is None:
            raise OrchestratorError(
                code="incomplete_stream",
                message="Orchestrator stream ended without emitting final_response.",
            )
        return final_response

    async def stream(
        self,
        request: QueryRequest,
        *,
        request_id: str | None = None,
    ) -> AsyncIterator[SSEEvent]:
        """Run the state machine and yield typed SSEEvent envelopes in real time."""
        req_id = request_id or f"req-{uuid.uuid4().hex[:12]}"
        ctx_token = bind_request_id(req_id)

        state = AgentState(
            request_id=req_id,
            query=request.query.strip(),
            mode=request.mode,
            bypass_cache=request.bypass_cache,
            simulate_primary_failure=request.simulate_primary_failure,
        )

        # Ordered buffer populated synchronously by LLMGateway's on_failover callback.
        pending_events: list[SSEEvent] = []

        def _on_failover(payload: LLMFailoverPayload) -> None:
            state.failover_occurred = True
            state.add_trace(
                step="llm_failover",
                status="warning",
                summary=f"Failover {payload.from_provider} -> {payload.to_provider} ({payload.to_model})",
                details=payload.model_dump(mode="json"),
            )
            pending_events.append(
                make_sse_event(SSEEventType.LLM_FAILOVER, req_id, payload)
            )

        try:
            # 1. Fetch live Pathway index version for cache invalidation.
            index_version = await self._fetch_index_version(state)

            # 2. Semantic cache lookup (skip if bypassed or chaos-testing failover).
            should_check_cache = (
                not request.bypass_cache
                and not request.simulate_primary_failure
                and index_version is not None
            )
            if should_check_cache and index_version is not None:
                lookup = await self._cache.lookup(
                    query=state.query,
                    mode=state.mode,
                    index_version=index_version,
                )
                state.query_embedding = lookup.query_embedding
                state.cache_similarity = lookup.similarity
                yield make_sse_event(
                    SSEEventType.CACHE_CHECK,
                    req_id,
                    CacheCheckPayload(
                        hit=lookup.hit,
                        bypassed=False,
                        similarity=lookup.similarity,
                        threshold=lookup.threshold,
                        index_version=index_version,
                        latency_ms=lookup.latency_ms,
                    ),
                )
                state.add_trace(
                    step="cache_check",
                    status="ok",
                    latency_ms=lookup.latency_ms,
                    summary=(
                        f"Semantic cache HIT (similarity={lookup.similarity:.3f})"
                        if lookup.hit and lookup.similarity is not None
                        else f"Semantic cache MISS (best={lookup.similarity})"
                    ),
                    details={
                        "hit": lookup.hit,
                        "similarity": lookup.similarity,
                        "index_version": index_version,
                    },
                )

                if lookup.hit and lookup.response is not None and lookup.similarity is not None:
                    state.cache_hit = True
                    yield make_sse_event(
                        SSEEventType.CACHE_HIT,
                        req_id,
                        CacheHitPayload(
                            similarity=lookup.similarity,
                            cached_query=lookup.cached_query or state.query,
                            index_version=index_version,
                            latency_ms=lookup.latency_ms,
                        ),
                    )
                    cached_telemetry = lookup.response.telemetry.model_copy(
                        update={
                            "request_id": req_id,
                            "cache_hit": True,
                            "cache_similarity": lookup.similarity,
                            "index_version": index_version,
                            "total_latency_ms": state.total_latency_ms(),
                            "prompt_tokens": 0,
                            "completion_tokens": 0,
                            "total_tokens": 0,
                            "llm_latency_ms": 0.0,
                            "retrieval_latency_ms": 0.0,
                            "rerank_latency_ms": 0.0,
                            "hops_executed": 0,
                            "rewrites_executed": 0,
                            "failover_occurred": False,
                            "active_provider": "redis-cache",
                            "active_model": "semantic-lru",
                        }
                    )
                    cached_response = lookup.response.model_copy(
                        update={
                            "request_id": req_id,
                            "query": state.query,
                            "trace": [*state.trace, *lookup.response.trace],
                            "telemetry": cached_telemetry,
                        }
                    )
                    for token_chunk in _chunk_answer_for_stream(cached_response.answer):
                        yield make_sse_event(
                            SSEEventType.TOKEN,
                            req_id,
                            TokenPayload(text=token_chunk),
                        )
                    yield make_sse_event(
                        SSEEventType.FINAL_RESPONSE,
                        req_id,
                        FinalResponsePayload(
                            response=cached_response,
                            telemetry=cached_telemetry,
                        ),
                    )
                    return
            else:
                yield make_sse_event(
                    SSEEventType.CACHE_CHECK,
                    req_id,
                    CacheCheckPayload(
                        hit=False,
                        bypassed=True,
                        similarity=None,
                        threshold=self._settings.cache_similarity_threshold,
                        index_version=index_version,
                        latency_ms=0.0,
                    ),
                )
                state.add_trace(
                    step="cache_check",
                    status="skipped",
                    summary="Semantic cache bypassed for this request.",
                    details={
                        "bypass_cache": request.bypass_cache,
                        "simulate_primary_failure": request.simulate_primary_failure,
                    },
                )

            # 3. NAIVE baseline mode (single-shot top-N retrieval, no reranker/multi-hop/verifier).
            if request.mode is QueryMode.NAIVE:
                async for ev in self._run_naive_mode(
                    state=state,
                    pending_events=pending_events,
                    on_failover=_on_failover,
                ):
                    yield ev
                return

            # 4. AGENTIC mode: Route -> Plan -> Iterative Hops + Rerank + Grade -> Synthesize -> Verify.
            decision = await self._router.route(
                state.query,
                simulate_primary_failure=state.simulate_primary_failure,
                on_failover=_on_failover,
            )
            state.record_llm_response(decision.llm_response)
            while pending_events:
                yield pending_events.pop(0)

            state.route = decision.route
            state.add_trace(
                step="route_selected",
                latency_ms=decision.latency_ms,
                summary=f"Routed as {decision.route.value}: {decision.reason}",
                details={"route": decision.route.value, "reason": decision.reason},
            )
            yield make_sse_event(
                SSEEventType.ROUTE_SELECTED,
                req_id,
                RouteSelectedPayload(
                    route=decision.route,
                    reason=decision.reason,
                    latency_ms=decision.latency_ms,
                ),
            )

            # 4a. GENERAL shortcut (saves retrieval and reranker cost).
            if decision.route is RouteType.GENERAL:
                synth = await self._synthesizer.answer_general(
                    state.query,
                    simulate_primary_failure=state.simulate_primary_failure,
                    on_failover=_on_failover,
                )
                state.record_llm_response(synth.llm_response)
                while pending_events:
                    yield pending_events.pop(0)

                state.add_trace(
                    step="general_answer",
                    latency_ms=synth.latency_ms,
                    summary="Answered directly without document retrieval.",
                )
                async for ev in self._finalize_and_emit(
                    state=state,
                    answer=synth.answer,
                    index_version=index_version,
                ):
                    yield ev
                return

            # 4b. Plan sub-queries for DIRECT vs MULTI_HOP.
            if decision.route is RouteType.MULTI_HOP:
                plan = await self._planner.plan(
                    state.query,
                    max_hops=self._settings.max_hops,
                    simulate_primary_failure=state.simulate_primary_failure,
                    on_failover=_on_failover,
                )
                state.record_llm_response(plan.llm_response)
                while pending_events:
                    yield pending_events.pop(0)

                state.sub_queries = plan.sub_queries
                plan_latency = plan.latency_ms
            else:
                state.sub_queries = [state.query]
                plan_latency = 0.0

            state.add_trace(
                step="plan_created",
                latency_ms=plan_latency,
                summary=f"Planned {len(state.sub_queries)} hop(s).",
                details={
                    "sub_queries": state.sub_queries,
                    "max_hops": self._settings.max_hops,
                },
            )
            yield make_sse_event(
                SSEEventType.PLAN_CREATED,
                req_id,
                PlanCreatedPayload(
                    sub_queries=state.sub_queries,
                    max_hops=self._settings.max_hops,
                    latency_ms=plan_latency,
                ),
            )

            # 4c. Iterative Hop Loop bounded strictly by settings.max_hops.
            for hop_num, planned_query in enumerate(
                state.sub_queries[: self._settings.max_hops], start=1
            ):
                state.hops_executed += 1
                resolved = await self._planner.resolve_sub_query(
                    original_query=state.query,
                    planned_sub_query=planned_query,
                    prior_findings=state.hop_findings,
                    simulate_primary_failure=state.simulate_primary_failure,
                    on_failover=_on_failover,
                )
                if resolved.llm_response is not None:
                    state.record_llm_response(resolved.llm_response)
                while pending_events:
                    yield pending_events.pop(0)

                active_query = resolved.resolved_query
                rewrites_left = self._settings.max_rewrites_per_hop
                attempt = 1
                hop_rewrites = 0
                final_grade_finding = "No relevant evidence retrieved."
                final_chunk_ids: list[str] = []

                while True:
                    yield make_sse_event(
                        SSEEventType.HOP_STARTED,
                        req_id,
                        HopStartedPayload(
                            hop=hop_num,
                            sub_query=active_query,
                            attempt=attempt,
                        ),
                    )

                    # Hybrid retrieval via Pathway.
                    ret_started = time.perf_counter()
                    retrieved = await self._pathway.retrieve(
                        query=active_query,
                        k=self._settings.retrieval_top_k,
                    )
                    ret_ms = round((time.perf_counter() - ret_started) * 1000.0, 2)
                    state.retrieval_latency_ms = round(state.retrieval_latency_ms + ret_ms, 2)
                    state.add_trace(
                        step="retrieval_complete",
                        hop=hop_num,
                        latency_ms=ret_ms,
                        summary=f"Retrieved {len(retrieved)} hybrid chunks for hop {hop_num}.",
                        details={"query_used": active_query, "chunks_count": len(retrieved)},
                    )
                    yield make_sse_event(
                        SSEEventType.RETRIEVAL_COMPLETE,
                        req_id,
                        RetrievalCompletePayload(
                            hop=hop_num,
                            query_used=active_query,
                            chunks_count=len(retrieved),
                            chunks=retrieved,
                            latency_ms=ret_ms,
                        ),
                    )

                    # Local ONNX cross-encoder reranking.
                    rr_started = time.perf_counter()
                    reranked = await self._reranker.rerank(
                        query=active_query,
                        chunks=retrieved,
                        top_n=self._settings.rerank_top_n,
                    )
                    rr_ms = round((time.perf_counter() - rr_started) * 1000.0, 2)
                    state.rerank_latency_ms = round(state.rerank_latency_ms + rr_ms, 2)
                    state.add_chunks(reranked)
                    state.add_trace(
                        step="rerank_complete",
                        hop=hop_num,
                        latency_ms=rr_ms,
                        summary=f"Reranked to top {len(reranked)} chunks for hop {hop_num}.",
                        details={
                            "top_n": len(reranked),
                            "top_chunk_ids": [c.chunk_id for c in reranked],
                        },
                    )
                    yield make_sse_event(
                        SSEEventType.RERANK_COMPLETE,
                        req_id,
                        RerankCompletePayload(
                            hop=hop_num,
                            top_n=len(reranked),
                            chunks=reranked,
                            latency_ms=rr_ms,
                        ),
                    )

                    # Corrective relevance grading + optional single rewrite.
                    grade = await self._grader.grade(
                        original_query=state.query,
                        sub_query=active_query,
                        chunks=reranked,
                        allow_rewrite=rewrites_left > 0,
                        simulate_primary_failure=state.simulate_primary_failure,
                        on_failover=_on_failover,
                    )
                    if grade.llm_response is not None:
                        state.record_llm_response(grade.llm_response)
                    while pending_events:
                        yield pending_events.pop(0)

                    final_grade_finding = grade.hop_finding
                    final_chunk_ids = grade.supporting_chunk_ids

                    if not grade.relevant and rewrites_left > 0 and grade.rewritten_query:
                        rewrites_left -= 1
                        hop_rewrites += 1
                        state.rewrites_executed += 1
                        original_hop_query = active_query
                        active_query = grade.rewritten_query
                        attempt += 1

                        state.add_trace(
                            step="rewrite_triggered",
                            hop=hop_num,
                            status="warning",
                            latency_ms=grade.latency_ms,
                            summary=f"Low relevance ({grade.relevance_score:.2f}); rewrote hop {hop_num} query.",
                            details={
                                "original_query": original_hop_query,
                                "rewritten_query": active_query,
                                "relevance_score": grade.relevance_score,
                                "reason": grade.reason,
                            },
                        )
                        yield make_sse_event(
                            SSEEventType.REWRITE_TRIGGERED,
                            req_id,
                            RewriteTriggeredPayload(
                                hop=hop_num,
                                original_query=original_hop_query,
                                rewritten_query=active_query,
                                relevance_score=grade.relevance_score,
                                reason=grade.reason,
                            ),
                        )
                        continue

                    break

                state.hop_findings.append(
                    HopFinding(
                        hop=hop_num,
                        sub_query=planned_query,
                        resolved_query=active_query,
                        finding=final_grade_finding,
                        chunk_ids=final_chunk_ids,
                        rewrite_count=hop_rewrites,
                    )
                )

            # 5. Token-budgeted synthesis + citation faithfulness verification.
            context_block, citations = state.build_context_and_citations(
                max_context_tokens=self._settings.max_context_tokens,
            )
            if not citations:
                state.faithfulness_score = 1.0
                yield make_sse_event(
                    SSEEventType.VERIFICATION_COMPLETE,
                    req_id,
                    VerificationCompletePayload(
                        score=1.0,
                        passed=True,
                        revised=False,
                        unsupported_claims=[],
                        citations=[],
                        latency_ms=0.0,
                    ),
                )
                async for ev in self._finalize_and_emit(
                    state=state,
                    answer=_NO_EVIDENCE_ANSWER,
                    index_version=index_version,
                ):
                    yield ev
                return

            synth = await self._synthesizer.synthesize(
                query=state.query,
                context_block=context_block,
                hop_findings=state.hop_findings,
                simulate_primary_failure=state.simulate_primary_failure,
                on_failover=_on_failover,
            )
            state.record_llm_response(synth.llm_response)
            while pending_events:
                yield pending_events.pop(0)

            verification = await self._verifier.verify(
                query=state.query,
                draft_answer=synth.answer,
                context_block=context_block,
                min_score=self._settings.verifier_min_score,
                simulate_primary_failure=state.simulate_primary_failure,
                on_failover=_on_failover,
            )
            state.record_llm_response(verification.llm_response)
            while pending_events:
                yield pending_events.pop(0)

            state.faithfulness_score = verification.score
            state.add_trace(
                step="verification_complete",
                status="ok" if verification.passed else "warning",
                latency_ms=verification.latency_ms,
                summary=(
                    f"Faithfulness score={verification.score:.2f} "
                    f"({'passed' if verification.passed else 'revised'})"
                ),
                details={
                    "score": verification.score,
                    "passed": verification.passed,
                    "revised": verification.revised,
                    "unsupported_claims": verification.unsupported_claims,
                },
            )
            yield make_sse_event(
                SSEEventType.VERIFICATION_COMPLETE,
                req_id,
                VerificationCompletePayload(
                    score=verification.score,
                    passed=verification.passed,
                    revised=verification.revised,
                    unsupported_claims=verification.unsupported_claims,
                    citations=citations,
                    latency_ms=verification.latency_ms,
                ),
            )

            async for ev in self._finalize_and_emit(
                state=state,
                answer=verification.final_answer,
                index_version=index_version,
            ):
                yield ev

        except PathwayClientError as exc:
            logger.error("orchestrator_pathway_error", error=str(exc))
            yield make_sse_event(
                SSEEventType.ERROR,
                req_id,
                ErrorPayload(
                    code="pathway_retrieval_error",
                    message=str(exc),
                    recoverable=True,
                ),
            )
        except LLMGatewayError as exc:
            logger.error("orchestrator_llm_error", error=str(exc), provider=exc.provider)
            yield make_sse_event(
                SSEEventType.ERROR,
                req_id,
                ErrorPayload(
                    code="llm_gateway_error",
                    message=str(exc),
                    recoverable=True,
                ),
            )
        finally:
            reset_request_id(ctx_token)

    async def _run_naive_mode(
        self,
        *,
        state: AgentState,
        pending_events: list[SSEEvent],
        on_failover: object,
    ) -> AsyncIterator[SSEEvent]:
        """Single-shot baseline RAG: top-N Pathway retrieval -> single LLM synthesis."""
        state.route = RouteType.DIRECT
        state.hops_executed = 1
        yield make_sse_event(
            SSEEventType.HOP_STARTED,
            state.request_id,
            HopStartedPayload(hop=1, sub_query=state.query, attempt=1),
        )

        ret_started = time.perf_counter()
        chunks = await self._pathway.retrieve(
            query=state.query,
            k=self._settings.rerank_top_n,
        )
        ret_ms = round((time.perf_counter() - ret_started) * 1000.0, 2)
        state.retrieval_latency_ms = ret_ms
        state.add_chunks(chunks)
        state.add_trace(
            step="retrieval_complete",
            hop=1,
            latency_ms=ret_ms,
            summary=f"Naive RAG retrieved top {len(chunks)} chunks.",
            details={"query_used": state.query, "chunks_count": len(chunks)},
        )
        yield make_sse_event(
            SSEEventType.RETRIEVAL_COMPLETE,
            state.request_id,
            RetrievalCompletePayload(
                hop=1,
                query_used=state.query,
                chunks_count=len(chunks),
                chunks=chunks,
                latency_ms=ret_ms,
            ),
        )

        context_block, citations = state.build_context_and_citations(
            max_context_tokens=self._settings.max_context_tokens,
        )
        if not citations:
            async for ev in self._finalize_and_emit(
                state=state,
                answer=_NO_EVIDENCE_ANSWER,
                index_version=state.index_version,
            ):
                yield ev
            return

        synth = await self._synthesizer.synthesize(
            query=state.query,
            context_block=context_block,
            hop_findings=[],
            simulate_primary_failure=state.simulate_primary_failure,
            on_failover=on_failover,  # type: ignore[arg-type]
        )
        state.record_llm_response(synth.llm_response)
        while pending_events:
            yield pending_events.pop(0)

        async for ev in self._finalize_and_emit(
            state=state,
            answer=synth.answer,
            index_version=state.index_version,
        ):
            yield ev

    async def _finalize_and_emit(
        self,
        *,
        state: AgentState,
        answer: str,
        index_version: str | None,
    ) -> AsyncIterator[SSEEvent]:
        """Emit TOKEN chunks, build QueryResponse, persist to semantic cache, and emit FINAL_RESPONSE."""
        for token_chunk in _chunk_answer_for_stream(answer):
            yield make_sse_event(
                SSEEventType.TOKEN,
                state.request_id,
                TokenPayload(text=token_chunk),
            )

        telemetry = state.to_telemetry()
        response = QueryResponse(
            request_id=state.request_id,
            query=state.query,
            answer=answer,
            mode=state.mode,
            route=state.route,
            citations=state.citations,
            trace=state.trace,
            telemetry=telemetry,
        )

        # Do not pollute semantic cache when bypassing cache, chaos-testing, or missing index versions.
        if (
            index_version is not None
            and not state.bypass_cache
            and not state.simulate_primary_failure
        ):
            await self._cache.store(
                query=state.query,
                mode=state.mode,
                index_version=index_version,
                response=response,
                query_embedding=state.query_embedding,
            )

        yield make_sse_event(
            SSEEventType.FINAL_RESPONSE,
            state.request_id,
            FinalResponsePayload(response=response, telemetry=telemetry),
        )

    async def _fetch_index_version(self, state: AgentState) -> str | None:
        try:
            version = await self._pathway.get_index_version()
            state.index_version = version
            return version
        except PathwayClientError as exc:
            logger.warning("pathway_index_version_unavailable", error=str(exc))
            return None


def _chunk_answer_for_stream(answer: str, *, words_per_chunk: int = 8) -> list[str]:
    """Split verified answer into small token-like deltas for smooth SSE rendering."""
    if not answer:
        return []
    parts = answer.split(" ")
    chunks: list[str] = []
    for idx in range(0, len(parts), words_per_chunk):
        piece = " ".join(parts[idx : idx + words_per_chunk])
        if idx + words_per_chunk < len(parts):
            piece += " "
        chunks.append(piece)
    return chunks
