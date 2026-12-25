"""Redis-backed bounded LRU semantic cache with NumPy cosine search and Pathway index-version invalidation."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.config import Settings, get_settings
from app.logging_config import get_logger
from app.schemas.query import QueryMode, QueryResponse

logger = get_logger(__name__)

EmbedFn = Callable[[str], Sequence[float] | np.ndarray]


@dataclass
class CacheLookupResult:
    """Structured result returned by SemanticCache.lookup()."""

    hit: bool
    index_version: str
    threshold: float
    similarity: float | None = None
    cached_query: str | None = None
    response: QueryResponse | None = None
    latency_ms: float = 0.0
    entry_id: str | None = None
    query_embedding: np.ndarray | None = None


class FastEmbedQueryEmbedder:
    """Thread-safe lazy ONNX TextEmbedding wrapper sharing Pathway's hf_cache."""

    def __init__(
        self,
        *,
        model_name: str,
        cache_dir: str,
        threads: int = 2,
    ) -> None:
        self._model_name = model_name
        self._cache_dir = cache_dir
        self._threads = threads
        self._lock = threading.Lock()
        self._model: Any = None

    def _get_model(self) -> Any:
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from fastembed import TextEmbedding

                    logger.info(
                        "loading_fastembed_query_embedder",
                        model=self._model_name,
                        cache_dir=self._cache_dir,
                        threads=self._threads,
                    )
                    self._model = TextEmbedding(
                        model_name=self._model_name,
                        cache_dir=self._cache_dir,
                        threads=self._threads,
                    )
        return self._model

    def embed_sync(self, text: str) -> np.ndarray:
        """Compute a float32 embedding vector for a single query string."""
        model = self._get_model()
        vector = next(iter(model.embed([text])))
        return np.asarray(vector, dtype=np.float32)


class SemanticCache:
    """Standard-Redis LRU semantic cache (no Redis Stack required).

    Redis layout:
    - `{prefix}:lru` (ZSET): member=entry_id, score=last_access_unix_ts
    - `{prefix}:entry:{entry_id}` (HASH with TTL): query, mode, index_version,
      embedding (base64 float32), response_json, created_at
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        redis_client: Redis | None = None,
        embed_fn: EmbedFn | None = None,
        key_prefix: str = "streamhop:semcache",
        time_fn: Callable[[], float] = time.time,
    ) -> None:
        self._settings = settings or get_settings()
        self._owns_redis = redis_client is None
        self._redis: Redis = redis_client or Redis.from_url(
            self._settings.redis_url,
            decode_responses=False,
        )
        self._key_prefix = key_prefix.rstrip(":")
        self._time = time_fn

        self._similarity_threshold = self._settings.cache_similarity_threshold
        self._max_entries = self._settings.cache_max_entries
        self._ttl_seconds = self._settings.cache_ttl_seconds
        self._embedding_dim = self._settings.embedding_dim

        self._custom_embed_fn = embed_fn
        self._default_embedder = (
            None
            if embed_fn is not None
            else FastEmbedQueryEmbedder(
                model_name=self._settings.backend_embedding_model,
                cache_dir=self._settings.fastembed_cache_path,
                threads=self._settings.fastembed_threads,
            )
        )

    @property
    def _lru_key(self) -> str:
        return f"{self._key_prefix}:lru"

    def _entry_key(self, entry_id: str) -> str:
        return f"{self._key_prefix}:entry:{entry_id}"

    async def aclose(self) -> None:
        """Close the Redis client if owned by this cache instance."""
        if self._owns_redis:
            await self._redis.aclose()

    async def ping(self) -> bool:
        """Check Redis connectivity for /api/v1/system/health."""
        try:
            return bool(await self._redis.ping())
        except RedisError as exc:
            logger.warning("semantic_cache_ping_failed", error=str(exc))
            return False

    async def embed_query(self, query: str) -> np.ndarray:
        """Compute an L2-normalized float32 query embedding off the event loop."""
        if self._custom_embed_fn is not None:
            raw = await asyncio.to_thread(self._custom_embed_fn, query)
        else:
            assert self._default_embedder is not None
            raw = await asyncio.to_thread(self._default_embedder.embed_sync, query)
        return _l2_normalize(np.asarray(raw, dtype=np.float32))

    async def lookup(
        self,
        *,
        query: str,
        mode: QueryMode,
        index_version: str,
        query_embedding: np.ndarray | None = None,
    ) -> CacheLookupResult:
        """Search Redis for a cached entry matching mode + index_version above threshold."""
        started = time.perf_counter()

        try:
            q_vec = (
                _l2_normalize(np.asarray(query_embedding, dtype=np.float32))
                if query_embedding is not None
                else await self.embed_query(query)
            )
        except Exception as exc:
            logger.warning("semantic_cache_embed_failed", error=str(exc))
            return CacheLookupResult(
                hit=False,
                index_version=index_version,
                threshold=self._similarity_threshold,
                latency_ms=_elapsed_ms(started),
            )

        if float(np.linalg.norm(q_vec)) == 0.0:
            return CacheLookupResult(
                hit=False,
                index_version=index_version,
                threshold=self._similarity_threshold,
                latency_ms=_elapsed_ms(started),
                query_embedding=q_vec,
            )

        try:
            raw_ids = await self._redis.zrevrange(self._lru_key, 0, -1)
            entry_ids = [_to_str(eid) for eid in raw_ids]
            if not entry_ids:
                return CacheLookupResult(
                    hit=False,
                    index_version=index_version,
                    threshold=self._similarity_threshold,
                    latency_ms=_elapsed_ms(started),
                    query_embedding=q_vec,
                )

            pipe = self._redis.pipeline(transaction=False)
            for eid in entry_ids:
                pipe.hmget(self._entry_key(eid), "mode", "index_version", "embedding", "query")
            rows = await pipe.execute()

            expired_ids: list[str] = []
            candidate_ids: list[str] = []
            candidate_queries: list[str] = []
            candidate_vectors: list[np.ndarray] = []

            for eid, row in zip(entry_ids, rows, strict=True):
                if not row or all(field is None for field in row):
                    expired_ids.append(eid)
                    continue

                raw_mode, raw_version, raw_emb, raw_query = row
                if raw_mode is None or raw_version is None or raw_emb is None:
                    expired_ids.append(eid)
                    continue

                if _to_str(raw_mode) != mode.value or _to_str(raw_version) != index_version:
                    continue

                vec = _decode_embedding(raw_emb)
                if vec is None or vec.shape != q_vec.shape:
                    continue

                candidate_ids.append(eid)
                candidate_queries.append(_to_str(raw_query) if raw_query is not None else "")
                candidate_vectors.append(vec)

            if expired_ids:
                await self._redis.zrem(self._lru_key, *expired_ids)

            if not candidate_vectors:
                return CacheLookupResult(
                    hit=False,
                    index_version=index_version,
                    threshold=self._similarity_threshold,
                    latency_ms=_elapsed_ms(started),
                    query_embedding=q_vec,
                )

            matrix = np.vstack(candidate_vectors)
            similarities = matrix @ q_vec
            best_idx = int(np.argmax(similarities))
            # Clamp to [0.0, 1.0] to prevent float32 rounding like 1.0000001 failing Pydantic le=1.0.
            best_sim = round(float(np.clip(similarities[best_idx], 0.0, 1.0)), 6)

            if best_sim < self._similarity_threshold:
                return CacheLookupResult(
                    hit=False,
                    index_version=index_version,
                    threshold=self._similarity_threshold,
                    similarity=best_sim,
                    latency_ms=_elapsed_ms(started),
                    query_embedding=q_vec,
                )

            best_id = candidate_ids[best_idx]
            raw_resp = await self._redis.hget(self._entry_key(best_id), "response_json")
            if raw_resp is None:
                await self._redis.zrem(self._lru_key, best_id)
                return CacheLookupResult(
                    hit=False,
                    index_version=index_version,
                    threshold=self._similarity_threshold,
                    similarity=best_sim,
                    latency_ms=_elapsed_ms(started),
                    query_embedding=q_vec,
                )

            response = QueryResponse.model_validate_json(_to_str(raw_resp))
            # Refresh LRU recency without extending TTL so expiry remains deterministic.
            await self._redis.zadd(self._lru_key, {best_id: self._time()})

            latency_ms = _elapsed_ms(started)
            logger.info(
                "semantic_cache_hit",
                entry_id=best_id,
                mode=mode.value,
                similarity=best_sim,
                index_version=index_version,
                latency_ms=latency_ms,
            )
            return CacheLookupResult(
                hit=True,
                index_version=index_version,
                threshold=self._similarity_threshold,
                similarity=best_sim,
                cached_query=candidate_queries[best_idx],
                response=response,
                latency_ms=latency_ms,
                entry_id=best_id,
                query_embedding=q_vec,
            )

        except (RedisError, ValueError) as exc:
            logger.warning("semantic_cache_lookup_failed", error=str(exc))
            return CacheLookupResult(
                hit=False,
                index_version=index_version,
                threshold=self._similarity_threshold,
                latency_ms=_elapsed_ms(started),
                query_embedding=q_vec,
            )

    async def store(
        self,
        *,
        query: str,
        mode: QueryMode,
        index_version: str,
        response: QueryResponse,
        query_embedding: np.ndarray | None = None,
    ) -> str | None:
        """Persist a QueryResponse with its normalized embedding and enforce bounded LRU size."""
        try:
            q_vec = (
                _l2_normalize(np.asarray(query_embedding, dtype=np.float32))
                if query_embedding is not None
                else await self.embed_query(query)
            )
            if float(np.linalg.norm(q_vec)) == 0.0:
                return None

            entry_id = _make_entry_id(mode=mode, index_version=index_version, query=query)
            now = self._time()
            entry_key = self._entry_key(entry_id)

            mapping = {
                "query": query,
                "mode": mode.value,
                "index_version": index_version,
                "embedding": _encode_embedding(q_vec),
                "response_json": response.model_dump_json(),
                "created_at": str(now),
            }

            pipe = self._redis.pipeline(transaction=False)
            pipe.hset(entry_key, mapping=mapping)
            pipe.expire(entry_key, self._ttl_seconds)
            pipe.zadd(self._lru_key, {entry_id: now})
            await pipe.execute()

            await self._evict_overflow()
            return entry_id

        except (RedisError, ValueError) as exc:
            logger.warning("semantic_cache_store_failed", error=str(exc))
            return None

    async def invalidate_all(self) -> int:
        """Clear all semantic cache entries under this prefix."""
        try:
            raw_ids = await self._redis.zrange(self._lru_key, 0, -1)
            entry_ids = [_to_str(eid) for eid in raw_ids]
            if not entry_ids:
                return 0

            keys = [self._entry_key(eid) for eid in entry_ids]
            pipe = self._redis.pipeline(transaction=False)
            pipe.delete(*keys)
            pipe.delete(self._lru_key)
            await pipe.execute()
            return len(entry_ids)
        except RedisError as exc:
            logger.warning("semantic_cache_invalidate_failed", error=str(exc))
            return 0

    async def size(self) -> int:
        """Return current number of tracked entries in the LRU index."""
        try:
            return int(await self._redis.zcard(self._lru_key))
        except RedisError:
            return 0

    async def _evict_overflow(self) -> None:
        total = int(await self._redis.zcard(self._lru_key))
        if total <= self._max_entries:
            return

        excess = total - self._max_entries
        raw_oldest = await self._redis.zrange(self._lru_key, 0, excess - 1)
        oldest_ids = [_to_str(eid) for eid in raw_oldest]
        if not oldest_ids:
            return

        pipe = self._redis.pipeline(transaction=False)
        pipe.zrem(self._lru_key, *oldest_ids)
        pipe.delete(*(self._entry_key(eid) for eid in oldest_ids))
        await pipe.execute()

        logger.info(
            "semantic_cache_lru_evicted",
            evicted_count=len(oldest_ids),
            max_entries=self._max_entries,
        )


def _make_entry_id(*, mode: QueryMode, index_version: str, query: str) -> str:
    canonical = f"{mode.value}|{index_version}|{query.strip().lower()}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def _l2_normalize(vector: np.ndarray) -> np.ndarray:
    vec = np.asarray(vector, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(vec))
    if norm == 0.0 or not np.isfinite(norm):
        return np.zeros_like(vec, dtype=np.float32)
    return (vec / norm).astype(np.float32)


def _encode_embedding(vector: np.ndarray) -> str:
    return base64.b64encode(vector.astype(np.float32).tobytes()).decode("ascii")


def _decode_embedding(raw: Any) -> np.ndarray | None:
    try:
        encoded = raw if isinstance(raw, bytes) else str(raw).encode("ascii")
        buf = base64.b64decode(encoded)
        return np.frombuffer(buf, dtype=np.float32).copy()
    except Exception:
        return None


def _to_str(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000.0, 2)