"""Centralized application settings loaded from environment / .env."""

from __future__ import annotations

from functools import lru_cache

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """StreamHop backend configuration validated via Pydantic v2."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    # --- General ---
    environment: str = Field(default="development")
    log_level: str = Field(default="INFO")
    enable_chaos_testing: bool = Field(default=True)
    live_docs_dir: str = Field(default="/app/data/live_docs")
    eval_results_dir: str = Field(default="/app/eval/results")
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )

    # --- Pathway Streaming Indexer ---
    pathway_url: str = Field(default="http://pathway-indexer:8765")
    pathway_timeout_seconds: float = Field(default=15.0, gt=0)

    # --- Redis Semantic Cache ---
    redis_url: str = Field(default="redis://redis:6379/0")
    cache_similarity_threshold: float = Field(default=0.94, ge=0.0, le=1.0)
    cache_max_entries: int = Field(default=500, ge=1)
    cache_ttl_seconds: int = Field(default=3600, ge=1)

    # --- Lightweight ONNX Models (fastembed, NO PyTorch) ---
    backend_embedding_model: str = Field(default="BAAI/bge-small-en-v1.5")
    embedding_dim: int = Field(default=384, ge=1)
    reranker_model: str = Field(default="Xenova/ms-marco-MiniLM-L-6-v2")
    fastembed_cache_path: str = Field(default="/root/.cache/huggingface/fastembed")
    fastembed_threads: int = Field(default=2, ge=1)

    # --- Primary LLM Provider (OpenAI-compatible) ---
    primary_llm_base_url: str = Field(
        default="https://generativelanguage.googleapis.com/v1beta/openai/"
    )
    primary_llm_api_key: SecretStr = Field(default=SecretStr(""))
    primary_llm_model: str = Field(default="gemini-3.5-flash-lite")

    # --- Fallback LLM Provider (OpenAI-compatible) ---
    fallback_llm_base_url: str = Field(default="https://api.groq.com/openai/v1")
    fallback_llm_api_key: SecretStr = Field(default=SecretStr(""))
    fallback_llm_model: str = Field(default="openai/gpt-oss-120b")

    # --- LLM Gateway & Circuit Breaker ---
    llm_timeout_seconds: float = Field(default=30.0, gt=0)
    llm_max_retries: int = Field(default=2, ge=0, le=5)
    cb_failure_threshold: int = Field(
        default=3,
        ge=1,
        validation_alias=AliasChoices(
            "CB_FAILURE_THRESHOLD", "CIRCUIT_BREAKER_FAILURE_THRESHOLD"
        ),
    )
    cb_recovery_seconds: float = Field(
        default=60.0,
        gt=0,
        validation_alias=AliasChoices(
            "CB_RECOVERY_SECONDS", "CIRCUIT_BREAKER_RECOVERY_SECONDS"
        ),
    )

    # --- Agentic Orchestrator Budgets & Thresholds ---
    max_hops: int = Field(default=3, ge=1, le=10)
    max_rewrites_per_hop: int = Field(default=1, ge=0, le=5)
    max_context_tokens: int = Field(default=6000, ge=256)
    verifier_min_score: float = Field(default=0.75, ge=0.0, le=1.0)
    retrieval_top_k: int = Field(default=12, ge=1, le=100)
    rerank_top_n: int = Field(default=4, ge=1, le=50)

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("pathway_url", "primary_llm_base_url", "fallback_llm_base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.strip().rstrip("/")

    @model_validator(mode="after")
    def _validate_retrieval_bounds(self) -> Settings:
        if self.rerank_top_n > self.retrieval_top_k:
            raise ValueError(
                f"rerank_top_n ({self.rerank_top_n}) cannot exceed "
                f"retrieval_top_k ({self.retrieval_top_k})"
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached singleton Settings instance."""
    return Settings()
