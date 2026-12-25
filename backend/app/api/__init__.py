"""FastAPI API routers for StreamHop."""

from app.api.routes_docs import router as docs_router
from app.api.routes_query import router as query_router
from app.api.routes_system import router as system_router

__all__ = ["docs_router", "query_router", "system_router"]
