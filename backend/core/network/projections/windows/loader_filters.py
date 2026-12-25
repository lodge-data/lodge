"""Shared property-filter clause construction for projection window loaders."""

from __future__ import annotations

from typing import Sequence

from sqlalchemy import ColumnElement
from sqlmodel import Session

from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.ontology.property_filters import (
    PropertyFilter,
    build_property_filter_clause,
)
from backend.modules.ontology.property_values.service import (
    property_definitions_for_project,
)


def _entity_property_clauses(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    property_filters: Sequence[PropertyFilter] | None,
) -> tuple[ColumnElement[bool], ...]:
    """Build the window's EXISTS clauses once per request; queries reuse them."""

    if not property_filters:
        return ()
    definitions_by_name = property_definitions_for_project(
        session,
        tenant_id=projection.tenant_id,
        project_id=projection.project_id,
    )
    return tuple(
        build_property_filter_clause(
            property_filters,
            target="entity",
            project_id=projection.project_id,
            tenant_id=projection.tenant_id,
            definitions_by_name=definitions_by_name,
        )
    )
