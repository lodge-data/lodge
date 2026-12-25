from __future__ import annotations

import asyncio

import pytest

from backend.core.ingestion.pipeline import IngestionPipeline

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_collection_initialization_is_single_flight() -> None:
    class _Embedder:
        @staticmethod
        async def available_dimension() -> int:
            return 16

    class _Vectors:
        calls = 0

        async def ensure_collection(self, _name: str, _dimension: int) -> None:
            self.calls += 1
            await asyncio.sleep(0.01)

    vectors = _Vectors()
    pipeline = IngestionPipeline(
        embedder=_Embedder(),  # type: ignore[arg-type]
        vectors=vectors,  # type: ignore[arg-type]
        session_factory=lambda: None,  # type: ignore[arg-type]
    )

    await asyncio.gather(*(pipeline._document_vectors() for _ in range(6)))

    assert vectors.calls == 1
