"""Live document management routes with strict path-traversal and symlink protection."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings
from app.services.pathway_client import PathwayClient, PathwayClientError

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])

_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_READ_DELETE_EXTENSIONS = frozenset({".md", ".txt", ".pdf"})
_WRITE_EXTENSIONS = frozenset({".md", ".txt"})
_MAX_CONTENT_BYTES = 2 * 1024 * 1024  # 2 MiB


class DocumentWriteRequest(BaseModel):
    """Payload for creating or updating a text/markdown file in live_docs."""

    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=128)
    content: str = Field(max_length=_MAX_CONTENT_BYTES)


def _get_settings(request: Request) -> Settings:
    return request.app.state.settings


def _get_pathway(request: Request) -> PathwayClient:
    return request.app.state.pathway_client


def _resolve_safe_doc_path(
    docs_dir: Path,
    raw_filename: str,
    *,
    allowed_extensions: frozenset[str],
) -> Path:
    """Validate filename and resolve safely inside docs_dir without symlink escapes."""
    decoded = unquote(raw_filename)
    if (
        not raw_filename
        or "\x00" in decoded
        or "/" in decoded
        or "\\" in decoded
        or ".." in decoded
        or decoded.startswith(".")
        or not _SAFE_FILENAME_RE.fullmatch(raw_filename)
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid document filename: {raw_filename!r}",
        )

    suffix = Path(raw_filename).suffix.lower()
    if suffix not in allowed_extensions:
        allowed = ", ".join(sorted(allowed_extensions))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported extension {suffix!r}; allowed: {allowed}",
        )

    docs_dir.mkdir(parents=True, exist_ok=True)
    root = docs_dir.resolve(strict=True)
    candidate = root / raw_filename

    if candidate.is_symlink():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Symlinked document paths are not permitted.",
        )

    resolved = candidate.resolve(strict=False)
    if not resolved.is_relative_to(root) or resolved.parent != root:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Document path escapes live_docs directory.",
        )

    return resolved


@router.get("")
async def list_documents(request: Request) -> dict[str, Any]:
    """List documents in live_docs alongside live Pathway index statistics."""
    settings = _get_settings(request)
    pathway = _get_pathway(request)
    docs_dir = Path(settings.live_docs_dir)
    docs_dir.mkdir(parents=True, exist_ok=True)

    documents: list[dict[str, Any]] = []
    for entry in sorted(docs_dir.iterdir(), key=lambda p: p.name):
        if (
            entry.name.startswith(".")
            or entry.is_symlink()
            or not entry.is_file()
            or entry.suffix.lower() not in _READ_DELETE_EXTENSIONS
        ):
            continue
        stat = entry.stat()
        documents.append(
            {
                "filename": entry.name,
                "extension": entry.suffix.lower(),
                "size_bytes": stat.st_size,
                "modified_at": int(stat.st_mtime),
            }
        )

    index_stats: dict[str, Any] | None = None
    try:
        stats = await pathway.get_statistics()
        index_stats = stats.model_dump(mode="json")
    except PathwayClientError:
        index_stats = None

    return {
        "documents": documents,
        "count": len(documents),
        "index_stats": index_stats,
    }


@router.get("/{filename:path}")
async def read_document(filename: str, request: Request) -> dict[str, Any]:
    """Read a UTF-8 text or markdown document from live_docs."""
    settings = _get_settings(request)
    path = _resolve_safe_doc_path(
        Path(settings.live_docs_dir),
        filename,
        allowed_extensions=_READ_DELETE_EXTENSIONS,
    )
    if not path.exists() or not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document not found: {filename}",
        )
    if path.suffix.lower() == ".pdf":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Binary PDF content cannot be returned as UTF-8 text.",
        )

    content = path.read_text(encoding="utf-8")
    stat = path.stat()
    return {
        "filename": path.name,
        "content": content,
        "size_bytes": stat.st_size,
        "modified_at": int(stat.st_mtime),
    }


@router.post("")
async def write_document(payload: DocumentWriteRequest, request: Request) -> JSONResponse:
    """Create or overwrite a markdown/text document inside live_docs."""
    settings = _get_settings(request)
    path = _resolve_safe_doc_path(
        Path(settings.live_docs_dir),
        payload.filename,
        allowed_extensions=_WRITE_EXTENSIONS,
    )

    encoded = payload.content.encode("utf-8")
    if len(encoded) > _MAX_CONTENT_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Document exceeds maximum size of {_MAX_CONTENT_BYTES} bytes.",
        )

    existed = path.exists()
    path.write_bytes(encoded)
    stat = path.stat()
    return JSONResponse(
        status_code=status.HTTP_200_OK if existed else status.HTTP_201_CREATED,
        content={
            "filename": path.name,
            "created": not existed,
            "size_bytes": stat.st_size,
            "modified_at": int(stat.st_mtime),
        },
    )


@router.delete("/{filename:path}")
async def delete_document(filename: str, request: Request) -> dict[str, Any]:
    """Delete a document from live_docs."""
    settings = _get_settings(request)
    path = _resolve_safe_doc_path(
        Path(settings.live_docs_dir),
        filename,
        allowed_extensions=_READ_DELETE_EXTENSIONS,
    )
    if not path.exists() or not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document not found: {filename}",
        )

    path.unlink()
    return {"deleted": True, "filename": path.name}
