import uuid
from abc import ABC, abstractmethod
from typing import Optional

from pydantic import BaseModel


class VectorRecord(BaseModel):
    id: str
    embedding: list[float]
    metadata: dict
    content: str


class VectorSearchResult(BaseModel):
    id: str
    score: float
    metadata: dict
    content: str


class VectorStore(ABC):
    @abstractmethod
    async def upsert(self, records: list[VectorRecord]) -> int:
        """Insert or update vector records. Returns the number of records upserted."""
        ...

    @abstractmethod
    async def search(
        self,
        query_vector: list[float],
        top_k: int = 10,
        filter_metadata: Optional[dict] = None,
        tenant_id: Optional[uuid.UUID] = None,
    ) -> list[VectorSearchResult]:
        """Search for the nearest vectors. Results are sorted by
        descending similarity. ``tenant_id`` becomes a
        ``metadata->>'tenant_id'`` predicate when supplied — pass
        ``None`` only for explicitly cross-tenant administrative
        searches."""
        ...

    @abstractmethod
    async def delete(self, ids: list[str]) -> int:
        """Delete records by ID. Returns the number of records deleted."""
        ...

    @abstractmethod
    async def delete_by_metadata(self, filter_metadata: dict) -> int:
        """Delete every record whose metadata matches all of
        ``filter_metadata`` (AND semantics). Returns the number of
        records deleted.

        The intended use is per-asset rematerialize: the
        ``document.vectors`` asset (and similar per-entity assets)
        cannot recover the pre-rematerialize chunk IDs from SQL
        (the upstream ``document.chunks`` asset has already
        DELETE'd them), so the only way to wipe stale vectors for
        a document is by metadata predicate.
        """
        ...

    @abstractmethod
    async def ensure_collection(self, name: str, dimension: int) -> None:
        """Ensure the backing collection/table exists with the given dimension."""
        ...
