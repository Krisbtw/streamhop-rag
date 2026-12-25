"""Lightweight ONNX cross-encoder reranker built on fastembed (no PyTorch)."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from app.logging_config import get_logger
from app.schemas.query import RetrievedChunk

logger = get_logger(__name__)


class ONNXReranker:
    """Thread-safe async wrapper around fastembed TextCrossEncoder."""

    def __init__(
        self,
        model_name: str = "Xenova/ms-marco-MiniLM-L-6-v2",
        cache_dir: str = "/root/.cache/huggingface/fastembed",
        threads: int = 2,
        model: Any | None = None,
    ) -> None:
        self.model_name = model_name
        self.cache_dir = cache_dir
        self.threads = threads
        self._model: Any | None = model
        self._load_lock = threading.Lock()

    def _get_or_load_model(self) -> Any:
        if self._model is not None:
            return self._model

        with self._load_lock:
            if self._model is not None:
                return self._model

            from fastembed.rerank.cross_encoder import TextCrossEncoder

            Path(self.cache_dir).mkdir(parents=True, exist_ok=True)
            logger.info(
                "reranker_loading",
                model=self.model_name,
                cache_dir=self.cache_dir,
                threads=self.threads,
            )
            self._model = TextCrossEncoder(
                model_name=self.model_name,
                cache_dir=self.cache_dir,
                threads=self.threads,
            )
            logger.info("reranker_loaded", model=self.model_name)
            return self._model

    def _score_sync(self, query: str, documents: list[str]) -> list[float]:
        model = self._get_or_load_model()
        return [float(score) for score in model.rerank(query=query, documents=documents)]

    async def warmup(self) -> None:
        """Load the ONNX cross-encoder in a worker thread without blocking startup."""
        await asyncio.to_thread(self._get_or_load_model)

    async def rerank(
        self,
        query: str,
        chunks: Sequence[RetrievedChunk],
        top_n: int = 4,
    ) -> list[RetrievedChunk]:
        """Score candidate chunks against query via ONNX cross-encoder and return top_n."""
        if not chunks or top_n <= 0:
            return []

        documents = [chunk.text for chunk in chunks]
        scores = await asyncio.to_thread(self._score_sync, query, documents)

        if len(scores) != len(chunks):
            raise RuntimeError(
                f"Cross-encoder returned {len(scores)} scores for {len(chunks)} chunks"
            )

        rescored = [
            chunk.model_copy(update={"rerank_score": score})
            for chunk, score in zip(chunks, scores, strict=True)
        ]
        rescored.sort(
            key=lambda c: c.rerank_score if c.rerank_score is not None else float("-inf"),
            reverse=True,
        )
        return rescored[:top_n]
