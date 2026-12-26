"""Tests for AgentOrchestrator state machine and FastAPI API endpoints."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
from pydantic import SecretStr

from app.agent.orchestrator import AgentOrchestrator
from app.config import Settings
from app.main import create_app
from app.schemas.events import SSEEventType
from app.schemas.query import (
    CircuitBreakerStatus,
    CircuitState,
    PathwayStatistics,
    QueryMode,
    QueryRequest,
    QueryResponse,
    RetrievedChunk,
    RouteType,
    Telemetry,
)
from app.services.llm_gateway import LLMGateway, LLMResponse, LLMUsage
from app.services.semantic_cache import CacheLookupResult


def _settings(
    *,
    max_hops: int = 3,
    max_rewrites_per_hop: int = 1,
    verifier_min_score: float = 0.75,
    enable_chaos_testing: bool = True,
    live_docs_dir: str = "/tmp",
    eval_results_dir: str = "/tmp",
) -> Settings:
    return Settings(
        primary_llm_base_url="https://primary.test/v1",
        primary_llm_api_key=SecretStr("test-primary"),
        primary_llm_model="primary-m",
        fallback_llm_base_url="https://fallback.test/v1",
        fallback_llm_api_key=SecretStr("test-fallback"),
        fallback_llm_model="fallback-m",
        max_hops=max_hops,
        max_rewrites_per_hop=max_rewrites_per_hop,
        verifier_min_score=verifier_min_score,
        enable_chaos_testing=enable_chaos_testing,
        llm_max_retries=0,
        live_docs_dir=live_docs_dir,
        eval_results_dir=eval_results_dir,
    )


def _chunk(cid: str, filename: str, text: str, score: float = 0.03) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=cid,
        filename=filename,
        path=f"/app/data/live_docs/{filename}",
        text=text,
        rrf_score=score,
        raw_dist=-score,
        token_count=max(10, len(text) // 4),
    )


def _llm_resp(
    content: str,
    *,
    provider: str = "primary",
    model: str = "primary-m",
    failover: bool = False,
) -> LLMResponse:
    return LLMResponse(
        content=content,
        provider=provider,
        model=model,
        latency_ms=5.0,
        usage=LLMUsage(prompt_tokens=20, completion_tokens=10, total_tokens=30),
        failover_occurred=failover,
    )


class FakePathway:
    def __init__(self, chunks_by_call: list[list[RetrievedChunk]] | None = None) -> None:
        self.calls: list[tuple[str, int]] = []
        self._chunks_by_call = list(chunks_by_call or [])
        self.stats = PathwayStatistics(
            file_count=3,
            last_modified=1000,
            last_indexed=1000,
            index_version="3:1000:1000",
        )

    async def get_statistics(self) -> PathwayStatistics:
        return self.stats

    async def get_index_version(self) -> str:
        return self.stats.index_version

    async def retrieve(self, query: str, k: int = 12) -> list[RetrievedChunk]:
        self.calls.append((query, k))
        if self._chunks_by_call:
            return self._chunks_by_call.pop(0)
        return [_chunk("c1", "sample_architecture.md", "Team Orion owns ledger-core.")]

    async def aclose(self) -> None:
        return None


class FakeReranker:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    async def rerank(
        self, query: str, chunks: list[RetrievedChunk], top_n: int = 4
    ) -> list[RetrievedChunk]:
        self.calls.append((query, top_n))
        return [
            c.model_copy(update={"rerank_score": float(len(chunks) - idx)})
            for idx, c in enumerate(chunks[:top_n])
        ]


class FakeCache:
    def __init__(self, hit_result: CacheLookupResult | None = None) -> None:
        self._hit_result = hit_result
        self.stored: list[dict[str, Any]] = []
        self.lookup_calls = 0

    async def ping(self) -> bool:
        return True

    async def size(self) -> int:
        return len(self.stored)

    async def lookup(
        self, *, query: str, mode: QueryMode, index_version: str
    ) -> CacheLookupResult:
        self.lookup_calls += 1
        if self._hit_result is not None:
            return self._hit_result
        return CacheLookupResult(
            hit=False,
            index_version=index_version,
            threshold=0.94,
            similarity=0.51,
            latency_ms=1.5,
            query_embedding=np.asarray([1.0, 0.0], dtype=np.float32),
        )

    async def store(self, **kwargs: Any) -> str:
        self.stored.append(kwargs)
        return "cached-entry-1"

    async def aclose(self) -> None:
        return None


class ScriptedLLM:
    def __init__(self, script: list[dict[str, Any] | str]) -> None:
        self._script = list(script)
        self.prompts: list[list[dict[str, str]]] = []
        self.simulate_flags: list[bool] = []

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        simulate_primary_failure: bool = False,
        on_failover: Any = None,
        **_kwargs: Any,
    ) -> LLMResponse:
        self.prompts.append(messages)
        self.simulate_flags.append(simulate_primary_failure)
        item = self._script.pop(0)
        assert isinstance(item, str)
        return _llm_resp(item)

    async def complete_json(
        self,
        messages: list[dict[str, str]],
        *,
        simulate_primary_failure: bool = False,
        on_failover: Any = None,
        **_kwargs: Any,
    ) -> tuple[dict[str, Any], LLMResponse]:
        self.prompts.append(messages)
        self.simulate_flags.append(simulate_primary_failure)
        item = self._script.pop(0)
        assert isinstance(item, dict)
        return item, _llm_resp(json.dumps(item))

    async def get_status(self) -> dict[str, CircuitBreakerStatus]:
        return {
            "primary": CircuitBreakerStatus(
                provider="primary",
                model="primary-m",
                state=CircuitState.CLOSED,
                failure_threshold=3,
                recovery_seconds=60.0,
            )
        }

    async def aclose(self) -> None:
        return None


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw.strip().split("\n\n"):
        event_name = ""
        data_line = ""
        for line in block.splitlines():
            if line.startswith("event: "):
                event_name = line[7:]
            elif line.startswith("data: "):
                data_line = line[6:]
        if event_name and data_line:
            events.append((event_name, json.loads(data_line)))
    return events


@pytest.mark.asyncio
async def test_general_route_skips_retrieval_and_stores_cache() -> None:
    pathway = FakePathway()
    reranker = FakeReranker()
    cache = FakeCache()
    llm = ScriptedLLM([
        {"route": "general", "reason": "chitchat"},
        "Hello! I am StreamHop.",
    ])
    orch = AgentOrchestrator(
        pathway_client=pathway,  # type: ignore[arg-type]
        reranker=reranker,  # type: ignore[arg-type]
        semantic_cache=cache,  # type: ignore[arg-type]
        llm_gateway=llm,  # type: ignore[arg-type]
        settings=_settings(),
    )

    resp = await orch.run(QueryRequest(query="Hi there!"))
    assert resp.route is RouteType.GENERAL
    assert resp.answer == "Hello! I am StreamHop."
    assert resp.citations == []
    assert resp.telemetry.hops_executed == 0
    assert pathway.calls == []
    assert reranker.calls == []
    assert len(cache.stored) == 1


@pytest.mark.asyncio
async def test_direct_route_single_hop_and_verification() -> None:
    pathway = FakePathway([
        [_chunk("c1", "sample_architecture.md", "ledger-core is owned by Team Orion.")],
    ])
    reranker = FakeReranker()
    cache = FakeCache()
    llm = ScriptedLLM([
        {"route": "direct", "reason": "single service lookup"},
        {
            "relevant": True,
            "relevance_score": 0.92,
            "reason": "exact match",
            "rewritten_query": None,
            "hop_finding": "Team Orion owns ledger-core.",
            "chunk_ids": ["c1"],
        },
        "Team Orion owns ledger-core [1].",
        {"score": 0.98, "unsupported_claims": [], "revised_answer": None},
    ])
    orch = AgentOrchestrator(
        pathway_client=pathway,  # type: ignore[arg-type]
        reranker=reranker,  # type: ignore[arg-type]
        semantic_cache=cache,  # type: ignore[arg-type]
        llm_gateway=llm,  # type: ignore[arg-type]
        settings=_settings(),
    )

    resp = await orch.run(QueryRequest(query="Who owns ledger-core?"))
    assert resp.route is RouteType.DIRECT
    assert resp.telemetry.hops_executed == 1
    assert resp.telemetry.faithfulness_score == 0.98
    assert len(resp.citations) == 1
    assert resp.citations[0].chunk_id == "c1"
    assert len(reranker.calls) == 1
    assert len(cache.stored) == 1


@pytest.mark.asyncio
async def test_multi_hop_entity_resolution_into_hop_2() -> None:
    pathway = FakePathway([
        [_chunk("c1", "sample_architecture.md", "Team Orion owns ledger-core.")],
        [_chunk("c2", "sample_incidents.md", "INC-2026-014 hit ledger-core, fixed in v2.5.1.")],
    ])
    reranker = FakeReranker()
    cache = FakeCache()
    llm = ScriptedLLM([
        {"route": "multi_hop", "reason": "team -> service -> incident"},
        {"sub_queries": ["Which service does Team Orion own?", "Which release fixed [entity from step 1] 503?"]},
        {
            "relevant": True,
            "relevance_score": 0.95,
            "reason": "found owner",
            "rewritten_query": None,
            "hop_finding": "Team Orion owns ledger-core.",
            "chunk_ids": ["c1"],
        },
        {"resolved_query": "ledger-core HTTP 503 incident release fix"},
        {
            "relevant": True,
            "relevance_score": 0.93,
            "reason": "found fix",
            "rewritten_query": None,
            "hop_finding": "INC-2026-014 on ledger-core was fixed in v2.5.1.",
            "chunk_ids": ["c2"],
        },
        "Release v2.5.1 fixed INC-2026-014 affecting ledger-core [1][2].",
        {"score": 0.96, "unsupported_claims": [], "revised_answer": None},
    ])
    orch = AgentOrchestrator(
        pathway_client=pathway,  # type: ignore[arg-type]
        reranker=reranker,  # type: ignore[arg-type]
        semantic_cache=cache,  # type: ignore[arg-type]
        llm_gateway=llm,  # type: ignore[arg-type]
        settings=_settings(max_hops=3),
    )

    resp = await orch.run(
        QueryRequest(query="Which release fixed the 503 incident on Team Orion's service?")
    )
    assert resp.route is RouteType.MULTI_HOP
    assert resp.telemetry.hops_executed == 2
    assert pathway.calls[1][0] == "ledger-core HTTP 503 incident release fix"
    assert len(resp.citations) == 2


@pytest.mark.asyncio
async def test_max_hops_cap_enforced() -> None:
    pathway = FakePathway()
    reranker = FakeReranker()
    cache = FakeCache()
    llm = ScriptedLLM([
        {"route": "multi_hop", "reason": "many steps"},
        {"sub_queries": ["q1", "q2", "q3", "q4", "q5"]},
        {"relevant": True, "relevance_score": 0.9, "reason": "ok", "rewritten_query": None, "hop_finding": "f1", "chunk_ids": ["c1"]},
        {"resolved_query": "q2 resolved"},
        {"relevant": True, "relevance_score": 0.9, "reason": "ok", "rewritten_query": None, "hop_finding": "f2", "chunk_ids": ["c1"]},
        "Answer [1].",
        {"score": 0.95, "unsupported_claims": [], "revised_answer": None},
    ])
    orch = AgentOrchestrator(
        pathway_client=pathway,  # type: ignore[arg-type]
        reranker=reranker,  # type: ignore[arg-type]
        semantic_cache=cache,  # type: ignore[arg-type]
        llm_gateway=llm,  # type: ignore[arg-type]
        settings=_settings(max_hops=2),
    )

    resp = await orch.run(QueryRequest(query="Five-step question"))
    assert resp.telemetry.hops_executed == 2
    assert len(pathway.calls) == 2


@pytest.mark.asyncio
async def test_max_rewrites_per_hop_cap_enforced() -> None:
    pathway = FakePathway()
    reranker = FakeReranker()
    cache = FakeCache()
    llm = ScriptedLLM([
        {"route": "direct", "reason": "single"},
        {
            "relevant": False,
            "relevance_score": 0.2,
            "reason": "too vague",
            "rewritten_query": "sharper query",
            "hop_finding": "weak",
            "chunk_ids": [],
        },
        {
            "relevant": False,
            "relevance_score": 0.3,
            "reason": "still weak",
            "rewritten_query": "second rewrite must be ignored",
            "hop_finding": "best effort",
            "chunk_ids": [],
        },
        "Best effort answer [1].",
        {"score": 0.8, "unsupported_claims": [], "revised_answer": None},
    ])
    orch = AgentOrchestrator(
        pathway_client=pathway,  # type: ignore[arg-type]
        reranker=reranker,  # type: ignore[arg-type]
        semantic_cache=cache,  # type: ignore[arg-type]
        llm_gateway=llm,  # type: ignore[arg-type]
        settings=_settings(max_rewrites_per_hop=1),
    )

    resp = await orch.run(QueryRequest(query="Vague query"))
    assert resp.telemetry.hops_executed == 1
    assert resp.telemetry.rewrites_executed == 1
    assert len(pathway.calls) == 2
    assert pathway.calls[1][0] == "sharper query"


@pytest.mark.asyncio
async def test_verifier_revises_low_faithfulness_draft() -> None:
    pathway = FakePathway()
    reranker = FakeReranker()
    cache = FakeCache()
    llm = ScriptedLLM([
        {"route": "direct", "reason": "single"},
        {"relevant": True, "relevance_score": 0.9, "reason": "ok", "rewritten_query": None, "hop_finding": "Team Orion owns ledger-core.", "chunk_ids": ["c1"]},
        "Team Orion owns ledger-core and runs on port 9999 [1].",
        {
            "score": 0.45,
            "unsupported_claims": ["runs on port 9999"],
            "revised_answer": "Team Orion owns ledger-core [1].",
        },
    ])
    orch = AgentOrchestrator(
        pathway_client=pathway,  # type: ignore[arg-type]
        reranker=reranker,  # type: ignore[arg-type]
        semantic_cache=cache,  # type: ignore[arg-type]
        llm_gateway=llm,  # type: ignore[arg-type]
        settings=_settings(verifier_min_score=0.75),
    )

    events = [e async for e in orch.stream(QueryRequest(query="Who owns ledger-core?"))]
    verify_evt = next(e for e in events if e.event is SSEEventType.VERIFICATION_COMPLETE)
    assert verify_evt.data["passed"] is False
    assert verify_evt.data["revised"] is True
    assert verify_evt.data["score"] == 0.45

    final_evt = events[-1]
    assert final_evt.data["response"]["answer"] == "Team Orion owns ledger-core [1]."
    assert final_evt.data["telemetry"]["faithfulness_score"] == 0.45


@pytest.mark.asyncio
async def test_naive_mode_single_shot_no_rerank_or_verify() -> None:
    pathway = FakePathway()
    reranker = FakeReranker()
    cache = FakeCache()
    llm = ScriptedLLM(["Naive answer [1]."])
    orch = AgentOrchestrator(
        pathway_client=pathway,  # type: ignore[arg-type]
        reranker=reranker,  # type: ignore[arg-type]
        semantic_cache=cache,  # type: ignore[arg-type]
        llm_gateway=llm,  # type: ignore[arg-type]
        settings=_settings(),
    )

    resp = await orch.run(QueryRequest(query="Who owns ledger-core?", mode=QueryMode.NAIVE))
    assert resp.mode is QueryMode.NAIVE
    assert resp.answer == "Naive answer [1]."
    assert resp.telemetry.hops_executed == 1
    assert resp.telemetry.faithfulness_score is None
    assert reranker.calls == []
    assert len(pathway.calls) == 1
    assert pathway.calls[0][1] == 4


@pytest.mark.asyncio
async def test_semantic_cache_hit_short_circuits_pipeline() -> None:
    cached_resp = QueryResponse(
        request_id="req-old",
        query="Who owns ledger-core?",
        answer="Cached answer [1].",
        mode=QueryMode.AGENTIC,
        route=RouteType.DIRECT,
        telemetry=Telemetry(
            request_id="req-old",
            mode=QueryMode.AGENTIC,
            route=RouteType.DIRECT,
            prompt_tokens=120,
            completion_tokens=45,
            total_tokens=165,
            llm_latency_ms=340.0,
            retrieval_latency_ms=42.0,
            rerank_latency_ms=28.0,
            hops_executed=2,
            rewrites_executed=1,
            failover_occurred=True,
            active_provider="primary",
            active_model="primary-m",
        ),
    )
    cache = FakeCache(
        hit_result=CacheLookupResult(
            hit=True,
            index_version="3:1000:1000",
            threshold=0.94,
            similarity=0.97,
            cached_query="Who owns ledger-core?",
            response=cached_resp,
            latency_ms=2.0,
        )
    )
    pathway = FakePathway()
    reranker = FakeReranker()
    llm = ScriptedLLM([])
    orch = AgentOrchestrator(
        pathway_client=pathway,  # type: ignore[arg-type]
        reranker=reranker,  # type: ignore[arg-type]
        semantic_cache=cache,  # type: ignore[arg-type]
        llm_gateway=llm,  # type: ignore[arg-type]
        settings=_settings(),
    )

    events = [e async for e in orch.stream(QueryRequest(query="Who owns ledger core?"))]
    names = [e.event for e in events]
    assert SSEEventType.CACHE_HIT in names
    assert SSEEventType.FINAL_RESPONSE in names
    assert pathway.calls == []
    assert llm.prompts == []
    telem = events[-1].data["telemetry"]
    assert telem["cache_hit"] is True
    assert telem["cache_similarity"] == 0.97
    assert telem["prompt_tokens"] == 0
    assert telem["completion_tokens"] == 0
    assert telem["total_tokens"] == 0
    assert telem["llm_latency_ms"] == 0.0
    assert telem["retrieval_latency_ms"] == 0.0
    assert telem["rerank_latency_ms"] == 0.0
    assert telem["hops_executed"] == 0
    assert telem["rewrites_executed"] == 0
    assert telem["failover_occurred"] is False
    assert telem["active_provider"] == "redis-cache"
    assert telem["active_model"] == "semantic-lru"


@pytest.mark.asyncio
async def test_chaos_failover_emits_sse_and_skips_cache_store() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "primary.test":
            raise AssertionError("Primary should not be called in chaos mode")
        payload = json.loads(request.content.decode("utf-8"))
        if payload.get("response_format") == {"type": "json_object"}:
            content = json.dumps({"route": "general", "reason": "chitchat"})
        else:
            content = "Fallback chaos answer."
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )

    settings = _settings(enable_chaos_testing=True)
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = LLMGateway(settings=settings, http_client=http_client)
    cache = FakeCache()
    orch = AgentOrchestrator(
        pathway_client=FakePathway(),  # type: ignore[arg-type]
        reranker=FakeReranker(),  # type: ignore[arg-type]
        semantic_cache=cache,  # type: ignore[arg-type]
        llm_gateway=gateway,
        settings=settings,
    )

    async with http_client:
        events = [
            e
            async for e in orch.stream(
                QueryRequest(query="hello", simulate_primary_failure=True)
            )
        ]

    failover_events = [e for e in events if e.event is SSEEventType.LLM_FAILOVER]
    assert len(failover_events) >= 1
    assert failover_events[0].data["simulated"] is True
    assert failover_events[0].data["to_provider"] == "fallback"
    assert events[-1].data["telemetry"]["failover_occurred"] is True
    assert cache.lookup_calls == 0
    assert cache.stored == []


@pytest.mark.asyncio
async def test_fastapi_query_and_sse_stream_endpoints(tmp_path: Path) -> None:
    cfg = _settings(
        live_docs_dir=str(tmp_path / "docs"),
        eval_results_dir=str(tmp_path / "eval"),
    )
    app = create_app(cfg)
    app.state.settings = cfg
    app.state.pathway_client = FakePathway()
    app.state.reranker = FakeReranker()
    app.state.semantic_cache = FakeCache()
    app.state.llm_gateway = ScriptedLLM([])
    app.state.orchestrator = AgentOrchestrator(
        pathway_client=app.state.pathway_client,
        reranker=app.state.reranker,
        semantic_cache=app.state.semantic_cache,
        llm_gateway=ScriptedLLM([
            {"route": "general", "reason": "hi"},
            "General JSON answer.",
            {"route": "general", "reason": "hi"},
            "General SSE answer.",
        ]),
        settings=cfg,
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_json = await client.post("/api/v1/query", json={"query": "hello"})
        assert r_json.status_code == 200
        assert r_json.json()["answer"] == "General JSON answer."

        r_sse = await client.post("/api/v1/query/stream", json={"query": "hello"})
        assert r_sse.status_code == 200
        assert r_sse.headers["content-type"].startswith("text/event-stream")
        assert r_sse.headers["cache-control"] == "no-cache"
        assert r_sse.headers["x-accel-buffering"] == "no"
        parsed = _parse_sse(r_sse.text)
        assert parsed[-1][0] == "final_response"
        assert parsed[-1][1]["data"]["response"]["answer"] == "General SSE answer."


@pytest.mark.asyncio
async def test_fastapi_documents_crud_and_security(tmp_path: Path) -> None:
    docs_dir = tmp_path / "live_docs"
    docs_dir.mkdir()
    outside = tmp_path / "secret.md"
    outside.write_text("TOP SECRET", encoding="utf-8")

    # Create a symlink inside live_docs pointing outside (skip only if OS forbids symlinks).
    symlink_name = "escape.md"
    symlink_created = False
    try:
        os.symlink(outside, docs_dir / symlink_name)
        symlink_created = True
    except OSError:
        pass

    cfg = _settings(live_docs_dir=str(docs_dir), eval_results_dir=str(tmp_path / "eval"))
    app = create_app(cfg)
    app.state.settings = cfg
    app.state.pathway_client = FakePathway()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # CRUD lifecycle
        r_create = await client.post(
            "/api/v1/documents",
            json={"filename": "notes.md", "content": "# Notes\nHello live docs."},
        )
        assert r_create.status_code == 201
        assert r_create.json()["created"] is True

        r_list = await client.get("/api/v1/documents")
        assert r_list.status_code == 200
        assert [d["filename"] for d in r_list.json()["documents"]] == ["notes.md"]
        assert r_list.json()["index_stats"]["file_count"] == 3

        r_read = await client.get("/api/v1/documents/notes.md")
        assert r_read.status_code == 200
        assert "Hello live docs." in r_read.json()["content"]

        r_update = await client.post(
            "/api/v1/documents",
            json={"filename": "notes.md", "content": "# Notes\nUpdated."},
        )
        assert r_update.status_code == 200
        assert r_update.json()["created"] is False

        r_del = await client.delete("/api/v1/documents/notes.md")
        assert r_del.status_code == 200
        assert r_del.json() == {"deleted": True, "filename": "notes.md"}

        # Path traversal & extension validation -> HTTP 400
        # Note: use %2e%2e for URL path checks because httpx normalizes literal /.. per RFC 3986.
        for bad_name in ("..%2Fsecret.md", "a%5Cb.md", ".env", "evil.sh", "%2e%2e"):
            r_bad_get = await client.get(f"/api/v1/documents/{bad_name}")
            assert r_bad_get.status_code == 400, f"GET {bad_name} -> {r_bad_get.status_code}"
            r_bad_del = await client.delete(f"/api/v1/documents/{bad_name}")
            assert r_bad_del.status_code == 400, f"DELETE {bad_name} -> {r_bad_del.status_code}"

        for bad_post in ("../secret.md", "..", "sub/file.md", "a\\b.md", ".hidden.md", "run.py"):
            r_bad_post = await client.post(
                "/api/v1/documents",
                json={"filename": bad_post, "content": "nope"},
            )
            assert r_bad_post.status_code == 400, f"POST {bad_post} -> {r_bad_post.status_code}"

        if symlink_created:
            assert (await client.get(f"/api/v1/documents/{symlink_name}")).status_code == 400
            assert (
                await client.post(
                    "/api/v1/documents",
                    json={"filename": symlink_name, "content": "overwrite"},
                )
            ).status_code == 400
            assert (await client.delete(f"/api/v1/documents/{symlink_name}")).status_code == 400
            assert outside.read_text(encoding="utf-8") == "TOP SECRET"


@pytest.mark.asyncio
async def test_fastapi_system_health_and_benchmarks_latest(tmp_path: Path) -> None:
    eval_dir = tmp_path / "eval"
    eval_dir.mkdir()
    cfg = _settings(live_docs_dir=str(tmp_path / "docs"), eval_results_dir=str(eval_dir))
    app = create_app(cfg)
    app.state.settings = cfg
    app.state.pathway_client = FakePathway()
    app.state.semantic_cache = FakeCache()
    app.state.llm_gateway = ScriptedLLM([])

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_health = await client.get("/api/v1/system/health")
        assert r_health.status_code == 200
        body = r_health.json()
        assert body["status"] == "ok"
        assert body["services"]["pathway"]["index_version"] == "3:1000:1000"
        assert body["services"]["redis"]["status"] == "ok"
        assert body["services"]["llm_gateway"]["primary"]["state"] == "closed"

        assert (await client.get("/api/v1/benchmarks/latest")).status_code == 404

        (eval_dir / "latest.json").write_text(
            json.dumps({"modes": {"streamhop_agentic": {"recall_at_5": 0.92}}}),
            encoding="utf-8",
        )
        r_bench = await client.get("/api/v1/benchmarks/latest")
        assert r_bench.status_code == 200
        assert r_bench.json()["modes"]["streamhop_agentic"]["recall_at_5"] == 0.92


@pytest.mark.asyncio
async def test_reset_request_id_handles_cross_task_value_error() -> None:
    from app.logging_config import bind_request_id, get_request_id, reset_request_id

    token = bind_request_id("req-cross-task")

    async def _reset_in_other_task() -> None:
        reset_request_id(token)
        assert get_request_id() is None

    # Create a separate task context where resetting parent token raises ValueError.
    import asyncio

    await asyncio.create_task(_reset_in_other_task())
    reset_request_id(token)
    assert get_request_id() is None


@pytest.mark.asyncio
async def test_orchestrator_run_closes_stream_on_error() -> None:
    from app.agent.orchestrator import OrchestratorError
    from app.schemas.events import ErrorPayload, make_sse_event

    orch = AgentOrchestrator(
        pathway_client=FakePathway(),  # type: ignore[arg-type]
        reranker=FakeReranker(),  # type: ignore[arg-type]
        semantic_cache=FakeCache(),  # type: ignore[arg-type]
        llm_gateway=ScriptedLLM([]),  # type: ignore[arg-type]
        settings=_settings(),
    )

    closed = False

    async def _failing_stream(_request: QueryRequest, *, request_id: str | None = None):
        nonlocal closed
        try:
            yield make_sse_event(
                SSEEventType.ERROR,
                request_id or "req-err",
                ErrorPayload(code="llm_gateway_error", message="boom", recoverable=True),
            )
            yield make_sse_event(
                SSEEventType.ERROR,
                request_id or "req-err",
                ErrorPayload(code="unreachable", message="should not reach"),
            )
        finally:
            closed = True

    orch.stream = _failing_stream  # type: ignore[method-assign]
    with pytest.raises(OrchestratorError, match="boom"):
        await orch.run(QueryRequest(query="trigger error"))
    assert closed is True


@pytest.mark.asyncio
async def test_bypass_cache_skips_lookup_and_store() -> None:
    pathway = FakePathway()
    reranker = FakeReranker()
    cache = FakeCache()
    llm = ScriptedLLM([
        {"route": "general", "reason": "chitchat"},
        "Fresh uncached answer.",
    ])
    orch = AgentOrchestrator(
        pathway_client=pathway,  # type: ignore[arg-type]
        reranker=reranker,  # type: ignore[arg-type]
        semantic_cache=cache,  # type: ignore[arg-type]
        llm_gateway=llm,  # type: ignore[arg-type]
        settings=_settings(),
    )

    resp = await orch.run(QueryRequest(query="Hi there!", bypass_cache=True))
    assert resp.answer == "Fresh uncached answer."
    assert resp.telemetry.cache_hit is False
    assert cache.lookup_calls == 0
    assert cache.stored == []
