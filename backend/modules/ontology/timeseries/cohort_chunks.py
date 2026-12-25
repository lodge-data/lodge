"""Correctly bounded work partitions for canonical cohort aggregation."""

from __future__ import annotations

import uuid
from typing import Protocol, Sequence, TypeVar


class OwnedSource(Protocol):
    @property
    def owner_id(self) -> uuid.UUID: ...


SourceT = TypeVar("SourceT", bound=OwnedSource)


def owner_preserving_chunks(
    sources: Sequence[SourceT], target_size: int
) -> list[list[SourceT]]:
    """Pack complete canonical owners into bounded source chunks."""

    if target_size < 1:
        raise ValueError("Cohort chunk size must be positive.")
    by_owner: dict[uuid.UUID, list[SourceT]] = {}
    for source in sources:
        by_owner.setdefault(source.owner_id, []).append(source)
    chunks: list[list[SourceT]] = []
    pending: list[SourceT] = []
    for owner_sources in by_owner.values():
        if pending and len(pending) + len(owner_sources) > target_size:
            chunks.append(pending)
            pending = []
        pending.extend(owner_sources)
        if len(pending) >= target_size:
            chunks.append(pending)
            pending = []
    if pending:
        chunks.append(pending)
    return chunks


__all__ = ["owner_preserving_chunks"]
