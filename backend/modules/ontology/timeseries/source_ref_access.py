"""Filter individual time-series refs through source and disclosure policy."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence

from sqlmodel import Session

from backend.core.middleware.principal_context import get_access_principal
from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef
from backend.modules.ontology.timeseries.direct_access import admitted_direct_fields
from backend.modules.ontology.timeseries.source_asset_access import source_asset_access
from backend.modules.ontology.timeseries.summary_projection_wait import (
    unavailable_error,
    warming_error,
)
from backend.modules.permissions.data_access.caller_dependence import summary_inputs_are_open
from backend.modules.permissions.data_access.rules import AccessOperation


def admitted_property_refs(
    session: Session,
    *,
    project_id: uuid.UUID,
    refs_by_owner: Mapping[uuid.UUID, Sequence[EntityTimeSeriesPropertyRef]],
    operation: AccessOperation,
) -> dict[uuid.UUID, list[EntityTimeSeriesPropertyRef]]:
    """Withhold sources and properties the current operation may not disclose."""
    refs = [ref for items in refs_by_owner.values() for ref in items]
    if not refs or get_access_principal() is None or summary_inputs_are_open(session, project_id):
        return {owner: list(items) for owner, items in refs_by_owner.items()}
    assets = source_asset_access(
        session,
        project_id=project_id,
        table_ids=[ref.datatable_id for ref in refs],
        mapping_ids=[ref.mapping_id for ref in refs],
        operation=operation,
    )
    allowed = admitted_direct_fields(
        session,
        source_ids={ref.entity_id for ref in refs},
        property_names={ref.property_name for ref in refs},
        operation=operation,
    )

    def permitted(ref: EntityTimeSeriesPropertyRef) -> bool:
        if ref.datatable_id not in assets.tables or ref.mapping_id not in assets.mappings:
            return False
        if ref.property_name not in allowed.get(ref.entity_id, set()):
            return False
        if (
            not isinstance(ref.value_column, str)
            or not isinstance(ref.timestamp_column, str)
            or (ref.identity_filter is not None and not isinstance(ref.identity_filter, dict))
        ):
            raise unavailable_error()
        columns = {ref.value_column.casefold(), ref.timestamp_column.casefold()}
        columns.update(str(name).casefold() for name in (ref.identity_filter or {}))
        return not columns.intersection(assets.hidden_columns[ref.datatable_id])

    return {
        owner: [ref for ref in items if permitted(ref)] for owner, items in refs_by_owner.items()
    }


def assert_refs_current(
    session: Session,
    *,
    project_id: uuid.UUID,
    original: Mapping[uuid.UUID, Sequence[EntityTimeSeriesPropertyRef]],
    admitted: Mapping[uuid.UUID, Sequence[EntityTimeSeriesPropertyRef]],
    operation: AccessOperation,
) -> None:
    if (
        admitted_property_refs(
            session, project_id=project_id, refs_by_owner=original, operation=operation
        )
        != admitted
    ):
        raise warming_error()


def assert_shared_summary_current(session: Session, project_id: uuid.UUID, context: object) -> None:
    if context is not None and not summary_inputs_are_open(session, project_id):
        raise warming_error()
