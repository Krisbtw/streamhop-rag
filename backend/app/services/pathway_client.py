"""Async HTTP client for the StreamHop Pathway hybrid streaming indexer."""

from __future__ import annotations

import hashlib
from pathlib import PurePosixPath
from types import TracebackType
from typing import Any, Self

import httpx

from app.logging_config import get_logger
from app.schemas.query import PathwayStatistics, RetrievedChunk

logger = get_logger(__name__)


class PathwayClientError(RuntimeError):
    """Raised when Pathway returns an unexpected response or cannot be reached."""


def _fallback_chunk_id(path: str, text: str) -> str:
    digest = hashlib.sha256(f"{path}:{text}".encode()).hexdigest()
    return digest[:16]


def _parse_optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_chunk(item: dict[str, Any]) -> RetrievedChunk:
    text = str(item.get("text", ""))
    raw_dist = float(item.get("dist", 0.0))
    metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}

    path = str(metadata.get("path", ""))
    filename = PurePosixPath(path).name if path else "unknown"
    chunk_id = str(metadata.get("chunk_id") or _fallback_chunk_id(path, text))

    # Pathway HybridIndexFactory returns negative RRF scores in `dist`
    # (more negative = better match). Expose positive `rrf_score = -raw_dist`.
    rrf_score = round(-raw_dist, 8)

    return RetrievedChunk(
        chunk_id=chunk_id,
        text=text,
        path=path,
        filename=filename,
        rrf_score=rrf_score,
        raw_dist=raw_dist,
        chunk_index=_parse_optional_int(metadata.get("chunk_index")),
        total_chunks=_parse_optional_int(metadata.get("total_chunks")),
        token_count=_parse_optional_int(metadata.get("token_count")),
        page=_parse_optional_int(metadata.get("page")),
        modified_at=_parse_optional_int(metadata.get("modified_at")),
        seen_at=_parse_optional_int(metadata.get("seen_at")),
        metadata=metadata,
    )


class PathwayClient:
    """Async httpx wrapper over Pathway DocumentStoreServer REST endpoints."""

    def __init__(
        self,
        base_url: str,
        timeout_seconds: float = 15.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout_seconds),
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc: BaseException | None,
        _tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying httpx.AsyncClient if owned by this instance."""
        if self._owns_client:
            await self._client.aclose()

    async def retrieve(
        self,
        query: str,
        k: int = 12,
        metadata_filter: str | None = None,
        filepath_globpattern: str | None = None,
    ) -> list[RetrievedChunk]:
        """Query Pathway POST /v1/retrieve and return chunks ordered by positive rrf_score."""
        payload: dict[str, Any] = {"query": query, "k": k}
        if metadata_filter:
            payload["metadata_filter"] = metadata_filter
        if filepath_globpattern:
            payload["filepath_globpattern"] = filepath_globpattern

        try:
            response = await self._client.post("/v1/retrieve", json=payload)
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.error("pathway_retrieve_failed", error=str(exc), k=k)
            raise PathwayClientError(f"Pathway /v1/retrieve failed: {exc}") from exc

        if not isinstance(data, list):
            raise PathwayClientError(
                f"Expected list from /v1/retrieve, got {type(data).__name__}"
            )

        chunks = [_parse_chunk(item) for item in data if isinstance(item, dict)]
        chunks.sort(key=lambda c: c.rrf_score, reverse=True)
        return chunks

    async def get_statistics(self) -> PathwayStatistics:
        """Fetch Pathway GET /v1/statistics and build the canonical index_version string."""
        try:
            response = await self._client.get("/v1/statistics")
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.error("pathway_statistics_failed", error=str(exc))
            raise PathwayClientError(f"Pathway /v1/statistics failed: {exc}") from exc

        if not isinstance(data, dict):
            raise PathwayClientError(
                f"Expected dict from /v1/statistics, got {type(data).__name__}"
            )

        file_count = _parse_optional_int(data.get("file_count")) or 0
        last_modified = _parse_optional_int(data.get("last_modified"))
        last_indexed = _parse_optional_int(data.get("last_indexed"))
        index_version = (
            f"{file_count}:{last_modified or 0}:{last_indexed or 0}"
        )

        return PathwayStatistics(
            file_count=file_count,
            last_modified=last_modified,
            last_indexed=last_indexed,
            index_version=index_version,
        )

    async def get_index_version(self) -> str:
        """Return Pathway's current index version as 'file_count:last_modified:last_indexed'."""
        stats = await self.get_statistics()
        return stats.index_version

    async def list_inputs(self) -> list[dict[str, Any]]:
        """Fetch metadata for all documents currently tracked by Pathway (/v1/inputs)."""
        try:
            response = await self._client.get("/v1/inputs")
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.error("pathway_inputs_failed", error=str(exc))
            raise PathwayClientError(f"Pathway /v1/inputs failed: {exc}") from exc

        if not isinstance(data, list):
            raise PathwayClientError(
                f"Expected list from /v1/inputs, got {type(data).__name__}"
            )
        return [item for item in data if isinstance(item, dict)]

    async def health_check(self) -> bool:
        """Return True if Pathway responds cleanly to /v1/statistics."""
        try:
            await self.get_statistics()
            return True
        except PathwayClientError:
            return False
