"""Request-local source inputs shared by snapshot and history reads."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, Sequence

from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef
from backend.modules.ontology.timeseries.cache_read import CachedSeries, load_cached_series
from backend.modules.ontology.timeseries.catalog import list_entity_timeseries_refs


class TimeSeriesEntity(Protocol):
    """The authorized identity and policy required by temporal readers."""

    @property
    def id(self) -> uuid.UUID: ...

    @property
    def project_id(self) -> uuid.UUID: ...

    @property
    def properties(self) -> dict[str, Any]: ...


@dataclass(frozen=True)
class TimeSeriesReadInputs:
    session: Session
    entity_scope: frozenset[tuple[uuid.UUID, uuid.UUID]]
    tenant_id: uuid.UUID | None
    branch_id: uuid.UUID | None
    property_names: frozenset[str]
    refs_by_entity: dict[uuid.UUID, list[EntityTimeSeriesPropertyRef]]
    cached: dict[uuid.UUID, CachedSeries]
    history_windowed: bool = False

    def validate(
        self,
        session: Session,
        entities: Sequence[TimeSeriesEntity],
        tenant_id: uuid.UUID | None,
        property_names: frozenset[str] | None,
    ) -> None:
        if (
            self.session is not session
            or self.entity_scope != frozenset((entity.id, entity.project_id) for entity in entities)
            or self.tenant_id != tenant_id
            or self.branch_id != current_project_branch_id()
            or self.property_names != property_names
        ):
            raise ValueError("Time-series inputs cannot be reused outside their read scope.")


def load_timeseries_read_inputs(
    session: Session,
    *,
    entities: Sequence[TimeSeriesEntity],
    tenant_id: uuid.UUID | None,
    property_names: frozenset[str],
    history_start: datetime | None = None,
    history_end: datetime | None = None,
) -> TimeSeriesReadInputs:
    """Load fresh scoped references and valid cached values once, never globally.

    The caller first selects authorized entities. Both consumers still apply
    their normal temporal, capacity, property-policy, and disclosure rules.
    """
    refs = load_timeseries_refs(
        session,
        entities=entities,
        tenant_id=tenant_id,
        property_names=property_names,
    )
    all_refs = [ref for values in refs.values() for ref in values]
    history_windowed = history_start is not None and history_end is not None
    if history_start is not None and history_end is not None:
        from backend.modules.ontology.timeseries.cache_window_read import (
            load_cached_series_window,
        )

        cached = load_cached_series_window(
            session, refs=all_refs, start=history_start, end=history_end
        )
    else:
        cached = load_cached_series(session, refs=all_refs)
    return TimeSeriesReadInputs(
        session=session,
        entity_scope=frozenset((entity.id, entity.project_id) for entity in entities),
        tenant_id=tenant_id,
        branch_id=current_project_branch_id(),
        property_names=property_names,
        refs_by_entity=refs,
        cached=cached,
        history_windowed=history_windowed,
    )


def load_timeseries_refs(
    session: Session,
    *,
    entities: Sequence[TimeSeriesEntity],
    tenant_id: uuid.UUID | None,
    property_names: frozenset[str],
) -> dict[uuid.UUID, list[EntityTimeSeriesPropertyRef]]:
    """Load authoritative scoped references without resolving their values."""
    ids_by_project: dict[uuid.UUID, list[uuid.UUID]] = {}
    for entity in entities:
        ids_by_project.setdefault(entity.project_id, []).append(entity.id)
    refs: dict[uuid.UUID, list[EntityTimeSeriesPropertyRef]] = {}
    for project_id, entity_ids in ids_by_project.items():
        refs.update(
            list_entity_timeseries_refs(
                session,
                entity_ids=entity_ids,
                project_id=project_id,
                tenant_id=tenant_id,
                property_names=property_names,
            )
        )
    return refs


__all__ = [
    "TimeSeriesEntity",
    "TimeSeriesReadInputs",
    "load_timeseries_read_inputs",
    "load_timeseries_refs",
]
