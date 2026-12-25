"""StreamHop live-streaming hybrid indexer powered by Pathway.

Watches LIVE_DOCS_DIR in streaming mode, parses Markdown/text/PDF files,
splits text into overlapping token chunks, and maintains an incremental
hybrid index (Tantivy BM25 + BruteForce Cosine KNN) exposed over REST:
  - POST /v1/retrieve
  - GET  /v1/statistics
  - GET  /v1/inputs

Uses lightweight ONNX Runtime embeddings (fastembed) by default so no
PyTorch or sentence-transformers wheels are required. Also supports any
OpenAI-compatible /embeddings endpoint via PATHWAY_EMBEDDER_BACKEND=openai.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import urllib.request
from functools import lru_cache
from pathlib import Path
from typing import Any

from config import IndexerConfig

logger = logging.getLogger("streamhop.pathway_indexer")

_BINARY_NULL_RATIO_LIMIT = 0.10
_PDF_MAGIC = b"%PDF"
_WORD_RE = re.compile(r"\S+\s*")


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )


@lru_cache(maxsize=4)
def _get_encoding(encoding_name: str) -> Any | None:
    """Return a cached tiktoken encoding, or None if unavailable."""
    try:
        import tiktoken

        return tiktoken.get_encoding(encoding_name)
    except Exception as exc:  # pragma: no cover - defensive offline fallback
        logger.warning(
            "tiktoken encoding '%s' unavailable (%s); falling back to word chunking",
            encoding_name,
            exc,
        )
        return None


def extract_text_from_bytes(contents: bytes) -> list[tuple[str, dict[str, Any]]]:
    """Parse raw file bytes (.pdf, .md, .txt) into (text, metadata) pairs."""
    if not contents:
        return []

    if contents.lstrip()[:4] == _PDF_MAGIC:
        return _parse_pdf_bytes(contents)

    null_ratio = contents.count(b"\x00") / len(contents)
    if null_ratio > _BINARY_NULL_RATIO_LIMIT:
        logger.debug("Skipping binary payload (null_ratio=%.3f)", null_ratio)
        return []

    text = contents.decode("utf-8", errors="replace").replace("\r\n", "\n").strip()
    if not text:
        return []
    return [(text, {"source_type": "text"})]


def _parse_pdf_bytes(contents: bytes) -> list[tuple[str, dict[str, Any]]]:
    """Extract text page-by-page from a PDF byte payload using pypdf."""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(contents))
        pages: list[tuple[str, dict[str, Any]]] = []
        for page_index, page in enumerate(reader.pages, start=1):
            page_text = (page.extract_text() or "").strip()
            if page_text:
                pages.append(
                    (page_text, {"source_type": "pdf", "page": page_index})
                )
        return pages
    except Exception as exc:
        logger.warning("Failed to parse PDF document: %s", exc)
        return []


def _make_chunk_id(chunk_index: int, chunk_text: str) -> str:
    digest = hashlib.sha256(f"{chunk_index}:{chunk_text}".encode("utf-8")).hexdigest()
    return digest[:16]


def _snap_end_boundary(text: str) -> str:
    """Trim trailing partial sentence/line near the end when safe."""
    min_keep = int(len(text) * 0.85)
    for sep in ("\n\n", "\n", ". ", "? ", "! "):
        pos = text.rfind(sep, min_keep)
        if pos != -1:
            end = pos + (0 if sep.startswith("\n") else 1)
            candidate = text[:end].strip()
            if candidate:
                return candidate
    return text.strip()


def split_text_with_overlap(
    text: str,
    chunk_tokens: int,
    chunk_overlap: int,
    encoding_name: str = "cl100k_base",
) -> list[tuple[str, dict[str, Any]]]:
    """Split text into overlapping token windows with deterministic metadata."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if chunk_tokens <= 0 or not (0 <= chunk_overlap < chunk_tokens):
        raise ValueError(
            f"Invalid chunking params: chunk_tokens={chunk_tokens}, "
            f"chunk_overlap={chunk_overlap}"
        )

    stride = chunk_tokens - chunk_overlap
    encoding = _get_encoding(encoding_name)

    if encoding is not None:
        token_ids = encoding.encode(cleaned, disallowed_special=())
        total_tokens = len(token_ids)
        if total_tokens <= chunk_tokens:
            return [
                (
                    cleaned,
                    {
                        "chunk_id": _make_chunk_id(0, cleaned),
                        "chunk_index": 0,
                        "total_chunks": 1,
                        "token_count": total_tokens,
                    },
                )
            ]

        raw_chunks: list[tuple[str, int]] = []
        start = 0
        while start < total_tokens:
            end = min(start + chunk_tokens, total_tokens)
            decoded = encoding.decode(token_ids[start:end])
            chunk_text = (
                _snap_end_boundary(decoded) if end < total_tokens else decoded.strip()
            )
            if chunk_text:
                chunk_token_count = len(
                    encoding.encode(chunk_text, disallowed_special=())
                )
                raw_chunks.append((chunk_text, chunk_token_count))
            if end >= total_tokens:
                break
            start += stride
    else:
        words = _WORD_RE.findall(cleaned)
        total_words = len(words)
        raw_chunks = []
        start = 0
        while start < total_words:
            end = min(start + chunk_tokens, total_words)
            chunk_text = "".join(words[start:end]).strip()
            if chunk_text:
                raw_chunks.append((chunk_text, end - start))
            if end >= total_words:
                break
            start += stride

    total_chunks = len(raw_chunks)
    return [
        (
            chunk_text,
            {
                "chunk_id": _make_chunk_id(idx, chunk_text),
                "chunk_index": idx,
                "total_chunks": total_chunks,
                "token_count": token_count,
            },
        )
        for idx, (chunk_text, token_count) in enumerate(raw_chunks)
    ]


def _resolve_pathway_indexing_symbols() -> tuple[Any, Any, Any, Any]:
    """Import Pathway indexing factories compatibly across Pathway 0.x releases."""
    import pathway as pw
    from pathway.stdlib.indexing import BruteForceKnnFactory, HybridIndexFactory

    try:
        from pathway.stdlib.indexing.bm25 import TantivyBM25Factory
    except ImportError:
        from pathway.stdlib.indexing import TantivyBM25Factory

    metric_enum = getattr(getattr(pw, "engine", None), "BruteForceKnnMetricKind", None)
    if metric_enum is None:
        metric_enum = getattr(pw.stdlib.indexing, "BruteForceKnnMetricKind", None)
    if metric_enum is None:
        from pathway.stdlib.indexing.nearest_neighbors import BruteForceKnnMetricKind

        metric_enum = BruteForceKnnMetricKind

    return BruteForceKnnFactory, TantivyBM25Factory, HybridIndexFactory, metric_enum


def _build_embedder(config: IndexerConfig) -> Any:
    """Create a lightweight Pathway UDF embedder (fastembed ONNX or OpenAI-compatible)."""
    import pathway as pw

    if config.embedder_backend == "fastembed":
        from fastembed import TextEmbedding

        cache_dir = Path(config.fastembed_cache_dir)
        cache_dir.mkdir(parents=True, exist_ok=True)
        logger.info(
            "Initializing fastembed model=%s (dim=%d, threads=%d, cache=%s)",
            config.embedding_model,
            config.embedding_dim,
            config.fastembed_threads,
            cache_dir,
        )
        model = TextEmbedding(
            model_name=config.embedding_model,
            cache_dir=str(cache_dir),
            threads=config.fastembed_threads,
        )
        # Warm once so download/load finishes before serving traffic.
        warmup_vec = next(iter(model.embed(["streamhop warmup"])))
        actual_dim = len(warmup_vec)
        if actual_dim != config.embedding_dim:
            raise ValueError(
                f"Model {config.embedding_model} produced dim={actual_dim}, "
                f"expected PATHWAY_EMBEDDING_DIM={config.embedding_dim}"
            )

        class FastEmbedder(pw.UDF):
            def get_embedding_dimension(self) -> int:
                return actual_dim

            def __wrapped__(self, text: str) -> list[float]:
                return next(iter(model.embed([text]))).tolist()

        return FastEmbedder()

    endpoint = f"{config.embedding_api_base_url}/embeddings"
    logger.info(
        "Initializing OpenAI-compatible API embedder endpoint=%s model=%s (dim=%d)",
        endpoint,
        config.embedding_model,
        config.embedding_dim,
    )

    class OpenAICompatibleEmbedder(pw.UDF):
        def get_embedding_dimension(self) -> int:
            return config.embedding_dim

        def __wrapped__(self, text: str) -> list[float]:
            payload = json.dumps(
                {"model": config.embedding_model, "input": text}
            ).encode("utf-8")
            headers = {"Content-Type": "application/json"}
            if config.embedding_api_key:
                headers["Authorization"] = f"Bearer {config.embedding_api_key}"
            req = urllib.request.Request(
                endpoint, data=payload, headers=headers, method="POST"
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            return [float(x) for x in body["data"][0]["embedding"]]

    return OpenAICompatibleEmbedder()


def build_document_store(config: IndexerConfig) -> Any:
    """Construct the streaming Pathway hybrid DocumentStore."""
    import pathway as pw
    from pathway.xpacks.llm.document_store import DocumentStore

    docs_path = Path(config.live_docs_dir)
    docs_path.mkdir(parents=True, exist_ok=True)

    class StreamHopParser(pw.UDF):
        def __wrapped__(self, contents: bytes) -> list[tuple[str, dict[str, Any]]]:
            return extract_text_from_bytes(contents)

    class OverlappingTokenSplitter(pw.UDF):
        def __wrapped__(self, txt: str) -> list[tuple[str, dict[str, Any]]]:
            return split_text_with_overlap(
                txt,
                chunk_tokens=config.chunk_tokens,
                chunk_overlap=config.chunk_overlap,
                encoding_name=config.encoding_name,
            )

    (
        BruteForceKnnFactory,
        TantivyBM25Factory,
        HybridIndexFactory,
        metric_enum,
    ) = _resolve_pathway_indexing_symbols()

    logger.info("Loading Pathway streaming source: %s", docs_path)
    sources = pw.io.fs.read(
        path=str(docs_path),
        format="binary",
        mode="streaming",
        with_metadata=True,
        autocommit_duration_ms=config.autocommit_ms,
    )

    embedder = _build_embedder(config)

    knn_factory = BruteForceKnnFactory(
        reserved_space=config.reserved_space,
        embedder=embedder,
        metric=metric_enum.COS,
        dimensions=config.embedding_dim,
    )
    bm25_factory = TantivyBM25Factory(
        ram_budget=config.bm25_ram_budget,
        in_memory_index=True,
    )
    retriever_factory = HybridIndexFactory(
        retriever_factories=[knn_factory, bm25_factory]
    )

    return DocumentStore(
        docs=sources,
        parser=StreamHopParser(),
        splitter=OverlappingTokenSplitter(),
        retriever_factory=retriever_factory,
    )


def main() -> None:
    config = IndexerConfig.from_env()
    configure_logging(config.log_level)

    import pathway as pw
    from pathway.xpacks.llm.servers import DocumentStoreServer

    logger.info(
        "Starting StreamHop Pathway Indexer | pathway=%s backend=%s host=%s port=%d "
        "docs=%s model=%s chunk_tokens=%d overlap=%d autocommit_ms=%d bm25_ram=%d",
        getattr(pw, "__version__", "unknown"),
        config.embedder_backend,
        config.host,
        config.port,
        config.live_docs_dir,
        config.embedding_model,
        config.chunk_tokens,
        config.chunk_overlap,
        config.autocommit_ms,
        config.bm25_ram_budget,
    )

    document_store = build_document_store(config)
    server = DocumentStoreServer(
        host=config.host,
        port=config.port,
        document_store=document_store,
    )
    server.run(with_cache=config.with_cache)


if __name__ == "__main__":
    main()
