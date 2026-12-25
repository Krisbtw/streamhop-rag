"""SemanticCache tests against live Redis using isolated key prefixes."""

from __future__ import annotations

import asyncio
import math
from uuid import uuid4

import numpy as np
import pytest
import pytest_asyncio
from redis.asyncio import Redis

from app.config import Settings, get_settings
from app.schemas.query import QueryMode, QueryResponse, RouteType, Telemetry
from app.services.semantic_cache import SemanticCache


def _vec_with_cosine(cos_sim: float) -> np.ndarray:
    """Return a 4D unit vector whose cosine similarity with [1, 0, 0, 0] is cos_sim."""
    sin_val = math.sqrt(max(0.0, 1.0 - cos_sim * cos_sim))
    return np.asarray([cos_sim, sin_val, 0.0, 0.0], dtype=np.float32)


def _make_response(query: str, answer: str, mode: QueryMode = QueryMode.AGENTIC) -> QueryResponse:
    return QueryResponse(
        request_id=f"req-{uuid4().hex[:8]}",
        query=query,
        answer=answer,
        mode=mode,
        route=RouteType.DIRECT,
        telemetry=Telemetry(
            request_id="req-cache-test",
            mode=mode,
            route=RouteType.DIRECT,
            active_provider="primary",
            active_model="test-model",
            total_latency_ms=42.0,
        ),
    )


def _make_settings(
    *,
    redis_url: str | None = None,
    threshold: float = 0.94,
    max_entries: int = 500,
    ttl_seconds: int = 60,
) -> Settings:
    base = get_settings()
    return base.model_copy(
        update={
            "redis_url": redis_url or base.redis_url,
            "cache_similarity_threshold": threshold,
            "cache_max_entries": max_entries,
            "cache_ttl_seconds": ttl_seconds,
            "embedding_dim": 4,
        }
    )


@pytest_asyncio.fixture
async def redis_client() -> Redis:
    client = Redis.from_url(get_settings().redis_url, decode_responses=False)
    try:
        yield client
    finally:
        await client.aclose()


@pytest_asyncio.fixture
async def prefix() -> str:
    return f"streamhop:test:semcache:{uuid4().hex}"


@pytest.mark.asyncio
async def test_similarity_hit_and_miss_thresholds(redis_client: Redis, prefix: str) -> None:
    vectors = {
        "base": _vec_with_cosine(1.0),
        "near_hit": _vec_with_cosine(0.95),
        "miss": _vec_with_cosine(0.90),
    }
    cache = SemanticCache(
        _make_settings(threshold=0.94),
        redis_client=redis_client,
        embed_fn=lambda q: vectors[q],
        key_prefix=prefix,
    )
    try:
        assert await cache.ping() is True
        await cache.store(
            query="base",
            mode=QueryMode.AGENTIC,
            index_version="3:100:100",
            response=_make_response("base", "cached answer"),
        )

        hit = await cache.lookup(
            query="near_hit",
            mode=QueryMode.AGENTIC,
            index_version="3:100:100",
        )
        assert hit.hit is True
        assert hit.similarity is not None and hit.similarity >= 0.94
        assert hit.cached_query == "base"
        assert hit.response is not None
        assert hit.response.answer == "cached answer"

        miss = await cache.lookup(
            query="miss",
            mode=QueryMode.AGENTIC,
            index_version="3:100:100",
        )
        assert miss.hit is False
        assert miss.similarity is not None and miss.similarity < 0.94
        assert miss.response is None
    finally:
        await cache.invalidate_all()


@pytest.mark.asyncio
async def test_index_version_invalidation(redis_client: Redis, prefix: str) -> None:
    cache = SemanticCache(
        _make_settings(threshold=0.94),
        redis_client=redis_client,
        embed_fn=lambda _q: _vec_with_cosine(1.0),
        key_prefix=prefix,
    )
    try:
        await cache.store(
            query="ledger-core pool",
            mode=QueryMode.AGENTIC,
            index_version="3:100:100",
            response=_make_response("ledger-core pool", "old index answer"),
        )

        assert (
            await cache.lookup(
                query="ledger-core pool",
                mode=QueryMode.AGENTIC,
                index_version="3:100:100",
            )
        ).hit is True

        # Simulated file addition changes index_version -> cache miss.
        assert (
            await cache.lookup(
                query="ledger-core pool",
                mode=QueryMode.AGENTIC,
                index_version="4:200:200",
            )
        ).hit is False

        # Simulated file deletion changes index_version -> cache miss.
        assert (
            await cache.lookup(
                query="ledger-core pool",
                mode=QueryMode.AGENTIC,
                index_version="2:200:201",
            )
        ).hit is False
    finally:
        await cache.invalidate_all()


@pytest.mark.asyncio
async def test_mode_isolation(redis_client: Redis, prefix: str) -> None:
    cache = SemanticCache(
        _make_settings(threshold=0.94),
        redis_client=redis_client,
        embed_fn=lambda _q: _vec_with_cosine(1.0),
        key_prefix=prefix,
    )
    try:
        await cache.store(
            query="same query",
            mode=QueryMode.AGENTIC,
            index_version="3:100:100",
            response=_make_response("same query", "agentic answer", QueryMode.AGENTIC),
        )

        naive_lookup = await cache.lookup(
            query="same query",
            mode=QueryMode.NAIVE,
            index_version="3:100:100",
        )
        assert naive_lookup.hit is False

        agentic_lookup = await cache.lookup(
            query="same query",
            mode=QueryMode.AGENTIC,
            index_version="3:100:100",
        )
        assert agentic_lookup.hit is True
        assert agentic_lookup.response is not None
        assert agentic_lookup.response.answer == "agentic answer"
    finally:
        await cache.invalidate_all()


@pytest.mark.asyncio
async def test_bounded_lru_eviction(redis_client: Redis, prefix: str) -> None:
    now = 1000.0

    def clock() -> float:
        return now

    vectors = {
        "qA": np.asarray([1.0, 0.0, 0.0, 0.0], dtype=np.float32),
        "qB": np.asarray([0.0, 1.0, 0.0, 0.0], dtype=np.float32),
        "qC": np.asarray([0.0, 0.0, 1.0, 0.0], dtype=np.float32),
        "qD": np.asarray([0.0, 0.0, 0.0, 1.0], dtype=np.float32),
    }
    cache = SemanticCache(
        _make_settings(threshold=0.94, max_entries=3),
        redis_client=redis_client,
        embed_fn=lambda q: vectors[q],
        key_prefix=prefix,
        time_fn=clock,
    )
    try:
        for q in ("qA", "qB", "qC"):
            now += 1.0
            await cache.store(
                query=q,
                mode=QueryMode.AGENTIC,
                index_version="3:100:100",
                response=_make_response(q, f"ans-{q}"),
            )
        assert await cache.size() == 3

        # Touch qA so qB becomes the least recently used entry.
        now += 1.0
        assert (
            await cache.lookup(query="qA", mode=QueryMode.AGENTIC, index_version="3:100:100")
        ).hit is True

        # Insert qD -> exceeds max_entries=3 -> qB must be evicted.
        now += 1.0
        await cache.store(
            query="qD",
            mode=QueryMode.AGENTIC,
            index_version="3:100:100",
            response=_make_response("qD", "ans-qD"),
        )
        assert await cache.size() == 3

        assert (
            await cache.lookup(query="qB", mode=QueryMode.AGENTIC, index_version="3:100:100")
        ).hit is False
        for survivor in ("qA", "qC", "qD"):
            assert (
                await cache.lookup(
                    query=survivor,
                    mode=QueryMode.AGENTIC,
                    index_version="3:100:100",
                )
            ).hit is True
    finally:
        await cache.invalidate_all()


@pytest.mark.asyncio
async def test_ttl_expiration(redis_client: Redis, prefix: str) -> None:
    cache = SemanticCache(
        _make_settings(threshold=0.94, ttl_seconds=1),
        redis_client=redis_client,
        embed_fn=lambda _q: _vec_with_cosine(1.0),
        key_prefix=prefix,
    )
    try:
        await cache.store(
            query="ephemeral",
            mode=QueryMode.AGENTIC,
            index_version="3:100:100",
            response=_make_response("ephemeral", "short-lived"),
        )
        assert (
            await cache.lookup(
                query="ephemeral",
                mode=QueryMode.AGENTIC,
                index_version="3:100:100",
            )
        ).hit is True

        await asyncio.sleep(1.3)

        expired = await cache.lookup(
            query="ephemeral",
            mode=QueryMode.AGENTIC,
            index_version="3:100:100",
        )
        assert expired.hit is False
        assert await cache.size() == 0
    finally:
        await cache.invalidate_all()


@pytest.mark.asyncio
async def test_graceful_degradation_when_redis_unreachable(prefix: str) -> None:
    dead_redis = Redis.from_url(
        "redis://127.0.0.1:1/0",
        decode_responses=False,
        socket_connect_timeout=0.2,
        socket_timeout=0.2,
    )
    cache = SemanticCache(
        _make_settings(threshold=0.94),
        redis_client=dead_redis,
        embed_fn=lambda _q: _vec_with_cosine(1.0),
        key_prefix=prefix,
    )
    try:
        assert await cache.ping() is False
        stored_id = await cache.store(
            query="offline",
            mode=QueryMode.AGENTIC,
            index_version="3:100:100",
            response=_make_response("offline", "never stored"),
        )
        assert stored_id is None

        res = await cache.lookup(
            query="offline",
            mode=QueryMode.AGENTIC,
            index_version="3:100:100",
        )
        assert res.hit is False
        assert await cache.size() == 0
        assert await cache.invalidate_all() == 0
    finally:
        await dead_redis.aclose()
