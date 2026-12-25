from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Optional

from backend.core.vectors.base import VectorRecord, VectorSearchResult, VectorStore

if TYPE_CHECKING:
    from backend.core.vectors.pgvector import PgVectorStore


class CollectionVectorStore(VectorStore):
    """VectorStore view pinned to one pgvector collection/table."""

    def __init__(self, parent: "PgVectorStore", collection: str, dimension: int):
        self._parent = parent
        self._collection = collection
        self._dimension = dimension

    async def ensure_ready(self) -> None:
        await self._parent.ensure_collection_exists(self._collection, self._dimension)

    async def ensure_collection(self, name: str, dimension: int) -> None:
        if name != self._collection:
            raise ValueError(
                f"CollectionVectorStore is bound to {self._collection!r}; "
                f"cannot ensure {name!r}"
            )
        if dimension != self._dimension:
            raise ValueError(
                f"CollectionVectorStore is bound to dimension {self._dimension}; "
                f"cannot ensure dimension {dimension}"
            )
        await self.ensure_ready()

    async def upsert(self, records: list[VectorRecord]) -> int:
        await self.ensure_ready()
        return await self._parent.upsert_in_collection(self._collection, records)

    async def search(
        self,
        query_vector: list[float],
        top_k: int = 10,
        filter_metadata: Optional[dict] = None,
        tenant_id: Optional[uuid.UUID] = None,
    ) -> list[VectorSearchResult]:
        await self.ensure_ready()
        return await self._parent.search_in_collection(
            self._collection,
            query_vector,
            top_k,
            filter_metadata,
            tenant_id,
        )

    async def delete(self, ids: list[str]) -> int:
        await self.ensure_ready()
        return await self._parent.delete_in_collection(self._collection, ids)

    async def delete_by_metadata(self, filter_metadata: dict) -> int:
        await self.ensure_ready()
        return await self._parent.delete_by_metadata_in_collection(
            self._collection,
            filter_metadata,
        )
