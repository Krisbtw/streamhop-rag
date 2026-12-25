"""Configuration for the StreamHop Pathway hybrid streaming indexer."""

from __future__ import annotations

import os
from dataclasses import dataclass

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class IndexerConfig:
    """Validated runtime configuration loaded from environment variables."""

    host: str = "0.0.0.0"
    port: int = 8765
    live_docs_dir: str = "/app/data/live_docs"
    embedder_backend: str = "fastembed"  # "fastembed" | "openai"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    embedding_api_base_url: str = ""
    embedding_api_key: str = ""
    fastembed_cache_dir: str = "/root/.cache/huggingface/fastembed"
    fastembed_threads: int = 2
    chunk_tokens: int = 400
    chunk_overlap: int = 60
    encoding_name: str = "cl100k_base"
    autocommit_ms: int = 500
    bm25_ram_budget: int = 67_108_864  # 64 MiB (Tantivy min is ~15 MiB)
    reserved_space: int = 1000
    with_cache: bool = False
    log_level: str = "INFO"

    def __post_init__(self) -> None:
        if not (1 <= self.port <= 65535):
            raise ValueError(f"PATHWAY_PORT must be in 1..65535, got {self.port}")
        if self.embedder_backend not in {"fastembed", "openai"}:
            raise ValueError(
                "PATHWAY_EMBEDDER_BACKEND must be 'fastembed' or 'openai', "
                f"got {self.embedder_backend!r}"
            )
        if self.embedder_backend == "openai" and not self.embedding_api_base_url:
            raise ValueError(
                "EMBEDDING_API_BASE_URL is required when PATHWAY_EMBEDDER_BACKEND=openai"
            )
        if self.chunk_tokens <= 0:
            raise ValueError(
                f"PATHWAY_CHUNK_TOKENS must be positive, got {self.chunk_tokens}"
            )
        if not (0 <= self.chunk_overlap < self.chunk_tokens):
            raise ValueError(
                "PATHWAY_CHUNK_OVERLAP must satisfy 0 <= overlap < chunk_tokens, "
                f"got overlap={self.chunk_overlap}, chunk_tokens={self.chunk_tokens}"
            )
        if self.embedding_dim <= 0:
            raise ValueError(
                f"PATHWAY_EMBEDDING_DIM must be positive, got {self.embedding_dim}"
            )
        if self.fastembed_threads <= 0:
            raise ValueError(
                f"FASTEMBED_THREADS must be positive, got {self.fastembed_threads}"
            )
        if self.autocommit_ms < 50:
            raise ValueError(
                f"PATHWAY_AUTOCOMMIT_MS must be >= 50, got {self.autocommit_ms}"
            )
        if self.bm25_ram_budget < 15_000_000:
            raise ValueError(
                "PATHWAY_BM25_RAM_BUDGET must be >= 15000000 bytes (Tantivy minimum), "
                f"got {self.bm25_ram_budget}"
            )
        if self.reserved_space <= 0:
            raise ValueError(
                f"PATHWAY_RESERVED_SPACE must be positive, got {self.reserved_space}"
            )

    @classmethod
    def from_env(cls) -> "IndexerConfig":
        """Build and validate an IndexerConfig from environment variables."""
        return cls(
            host=os.getenv("PATHWAY_HOST", "0.0.0.0"),
            port=int(os.getenv("PATHWAY_PORT", "8765")),
            live_docs_dir=os.getenv("LIVE_DOCS_DIR", "/app/data/live_docs"),
            embedder_backend=os.getenv("PATHWAY_EMBEDDER_BACKEND", "fastembed")
            .strip()
            .lower(),
            embedding_model=os.getenv(
                "PATHWAY_EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5"
            ),
            embedding_dim=int(os.getenv("PATHWAY_EMBEDDING_DIM", "384")),
            embedding_api_base_url=os.getenv("EMBEDDING_API_BASE_URL", "").rstrip("/"),
            embedding_api_key=os.getenv("EMBEDDING_API_KEY", ""),
            fastembed_cache_dir=os.getenv(
                "FASTEMBED_CACHE_PATH", "/root/.cache/huggingface/fastembed"
            ),
            fastembed_threads=int(os.getenv("FASTEMBED_THREADS", "2")),
            chunk_tokens=int(os.getenv("PATHWAY_CHUNK_TOKENS", "400")),
            chunk_overlap=int(os.getenv("PATHWAY_CHUNK_OVERLAP", "60")),
            encoding_name=os.getenv("PATHWAY_ENCODING_NAME", "cl100k_base"),
            autocommit_ms=int(os.getenv("PATHWAY_AUTOCOMMIT_MS", "500")),
            bm25_ram_budget=int(os.getenv("PATHWAY_BM25_RAM_BUDGET", "67108864")),
            reserved_space=int(os.getenv("PATHWAY_RESERVED_SPACE", "1000")),
            with_cache=_parse_bool(os.getenv("PATHWAY_WITH_CACHE"), default=False),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        )
