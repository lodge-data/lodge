"""Discovery and summary catalog for all entity time-series storage modes."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Literal

from sqlmodel import Session

from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef
from backend.modules.ontology.timeseries.observations import list_direct_observations
from backend.modules.ontology.timeseries.source_refs import (
    list_entity_timeseries_refs as list_normalized_entity_timeseries_refs,
)


def list_entity_timeseries_refs(
    session: Session,
    *,
    entity_ids: list[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    property_names: Collection[str] | None = None,
    owners: Mapping[uuid.UUID, set[uuid.UUID]] | None = None,
) -> dict[uuid.UUID, list[EntityTimeSeriesPropertyRef]]:
    """Batch-load refs within one authorized project scope."""
    refs = list_normalized_entity_timeseries_refs(
        session,
        entity_ids=entity_ids,
        project_id=project_id,
        tenant_id=tenant_id,
        property_names=property_names,
        owners=owners,
    )
    from backend.modules.ontology.timeseries.source_ref_access import admitted_property_refs

    return admitted_property_refs(
        session,
        project_id=project_id,
        refs_by_owner={
            entity_id: [ref for ref in values if ref.project_id == project_id]
            for entity_id, values in refs.items()
        },
        operation="read",
    )


@dataclass(frozen=True)
class TimeSeriesPropertySummary:
    """One discoverable timeline collapsed across all of its sources."""

    property_name: str
    value_type: str
    datatable_id: uuid.UUID | None
    timestamp_column: str | None
    value_column: str | None
    source_count: int
    source_kind: Literal["datatable", "direct", "mixed"]


def summarize_timeseries_refs(
    refs: list[EntityTimeSeriesPropertyRef],
    *,
    project_id: uuid.UUID,
) -> list[TimeSeriesPropertySummary]:
    by_property: dict[str, list[EntityTimeSeriesPropertyRef]] = {}
    for ref in refs:
        if ref.project_id == project_id:
            by_property.setdefault(ref.property_name, []).append(ref)
    return [
        TimeSeriesPropertySummary(
            property_name=name,
            value_type=group[0].value_type,
            datatable_id=group[0].datatable_id,
            timestamp_column=group[0].timestamp_column,
            value_column=group[0].value_column,
            source_count=len(group),
            source_kind="datatable",
        )
        for name, group in sorted(by_property.items())
    ]


def list_direct_observations_by_entity(
    session: Session,
    *,
    entity_ids: list[uuid.UUID],
    tenant_id: uuid.UUID | None,
) -> dict[uuid.UUID, list[EntityTimeSeriesObservation]]:
    by_entity: dict[uuid.UUID, list[EntityTimeSeriesObservation]] = {}
    for observation in list_direct_observations(
        session,
        entity_ids=entity_ids,
        tenant_id=tenant_id,
    ):
        by_entity.setdefault(observation.entity_id, []).append(observation)
    return by_entity


def summarize_timeseries_sources(
    refs: list[EntityTimeSeriesPropertyRef],
    observations: list[EntityTimeSeriesObservation],
    *,
    project_id: uuid.UUID,
) -> list[TimeSeriesPropertySummary]:
    summaries = {
        item.property_name: item for item in summarize_timeseries_refs(refs, project_id=project_id)
    }
    direct_by_property: dict[str, list[EntityTimeSeriesObservation]] = {}
    for observation in observations:
        if observation.project_id == project_id:
            direct_by_property.setdefault(observation.property_name, []).append(observation)
    for property_name, rows in direct_by_property.items():
        current = summaries.get(property_name)
        if current is None:
            summaries[property_name] = TimeSeriesPropertySummary(
                property_name=property_name,
                value_type=rows[0].value_type,
                datatable_id=None,
                timestamp_column=None,
                value_column=None,
                source_count=1,
                source_kind="direct",
            )
            continue
        summaries[property_name] = TimeSeriesPropertySummary(
            property_name=current.property_name,
            value_type=current.value_type,
            datatable_id=current.datatable_id,
            timestamp_column=current.timestamp_column,
            value_column=current.value_column,
            source_count=current.source_count + 1,
            source_kind="mixed",
        )
    return [summaries[name] for name in sorted(summaries)]


__all__ = [
    "TimeSeriesPropertySummary",
    "list_direct_observations_by_entity",
    "list_entity_timeseries_refs",
    "summarize_timeseries_refs",
    "summarize_timeseries_sources",
]
