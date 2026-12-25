"""FastAPI application entrypoint, lifespan resource management, CORS, and routers."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.agent.orchestrator import AgentOrchestrator
from app.api import docs_router, query_router, system_router
from app.config import Settings, get_settings
from app.logging_config import configure_logging, get_logger
from app.services.llm_gateway import LLMGateway
from app.services.pathway_client import PathwayClient
from app.services.reranker import ONNXReranker
from app.services.semantic_cache import SemanticCache

logger = get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure the StreamHop FastAPI application."""
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(cfg.log_level)

        pathway_client = PathwayClient(
            base_url=cfg.pathway_url,
            timeout_seconds=cfg.pathway_timeout_seconds,
        )
        reranker = ONNXReranker(
            model_name=cfg.reranker_model,
            cache_dir=cfg.fastembed_cache_path,
            threads=cfg.fastembed_threads,
        )
        semantic_cache = SemanticCache(settings=cfg)
        llm_gateway = LLMGateway(settings=cfg)
        orchestrator = AgentOrchestrator(
            pathway_client=pathway_client,
            reranker=reranker,
            semantic_cache=semantic_cache,
            llm_gateway=llm_gateway,
            settings=cfg,
        )

        app.state.settings = cfg
        app.state.pathway_client = pathway_client
        app.state.reranker = reranker
        app.state.semantic_cache = semantic_cache
        app.state.llm_gateway = llm_gateway
        app.state.orchestrator = orchestrator

        logger.info(
            "streamhop_backend_started",
            environment=cfg.environment,
            pathway_url=cfg.pathway_url,
            chaos_testing=cfg.enable_chaos_testing,
        )
        try:
            yield
        finally:
            await pathway_client.aclose()
            await semantic_cache.aclose()
            await llm_gateway.aclose()
            logger.info("streamhop_backend_stopped")

    application = FastAPI(
        title="StreamHop Agentic RAG Engine",
        version="0.1.0",
        description="Live-streaming, multi-hop Agentic RAG observability backend.",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.include_router(query_router)
    application.include_router(docs_router)
    application.include_router(system_router)

    @application.get("/", tags=["system"])
    async def root() -> dict[str, str]:
        return {"service": "streamhop-backend", "status": "ok"}

    return application


app = create_app()
