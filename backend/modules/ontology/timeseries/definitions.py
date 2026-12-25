"""Whether a time-series property is defined for an entity's type.

A timeline read that finds no data must tell "this entity has no history for a
real property" (an empty series) apart from "this property does not exist" (not
found). Only the first is a normal answer: a player with no recorded games has
an empty game log, not a missing one.

Two things define a time-series property for an entity type in a project:

* an active ``time_series`` DataTable mapping for that entity type that lists
  the property in ``time_series_properties``; and
* a direct observation of that property on any entity of that type.

Both reads are ORM selects over the row that carries ``project_branch_id``, so
the ambient branch scope applies: a mapping or observation that only exists on
another branch does not define the property for this checkout.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import String, func
from sqlalchemy.dialects import postgresql
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.materialization.canonical_name_provenance import (
    NAME_WHITESPACE,
)
from backend.modules.ontology.timeseries.source_ref_membership import tenant_filter


@dataclass(frozen=True)
class DefinedTimeSeriesProperty:
    source_kind: Literal["datatable", "direct"]
    value_type: str


def timeseries_property_not_found(property_name: str) -> str:
    """The one 404 detail for a property that is undefined or hidden.

    The HTTP route uses it for policy and marking denials too, so the two
    cases cannot be told apart by their message.
    """
    return f"Time-series property {property_name!r} not found."


def defined_timeseries_property(
    session: Session,
    *,
    entity: Entity,
    property_name: str,
    tenant_id: uuid.UUID | None,
) -> DefinedTimeSeriesProperty | None:
    """The definition of ``property_name`` for ``entity``'s type, or None.

    Called only after a read found no data, so empty and not-found reads
    pay for it and reads with data never do. Mappings are checked first: a
    project has few of them per entity type. The observation check runs only
    when no mapping defines the name, which for a defined-by-mapping property
    (the common empty read) is never.
    """

    mapped = mapped_timeseries_properties(
        session,
        project_id=entity.project_id,
        entity_types=[entity.entity_type],
        tenant_id=tenant_id,
    ).get(entity.entity_type, {})
    if property_name in mapped:
        return DefinedTimeSeriesProperty("datatable", mapped[property_name])
    observed = observed_timeseries_properties(
        session,
        project_id=entity.project_id,
        entity_type=entity.entity_type,
        property_names=[property_name],
        tenant_id=tenant_id,
    )
    if property_name in observed:
        return DefinedTimeSeriesProperty("direct", observed[property_name])
    return None


def _active_mapping_specs(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_types: Collection[str],
    tenant_id: uuid.UUID | None,
    key: str,
    type_key: str,
    time_series_only: bool,
) -> dict[str, dict[str, str]]:
    """Entity type -> {property: type} from one list in each active mapping's config.

    When two mappings name one property, the first by mapping id wins.
    """

    if not entity_types:
        return {}
    config = col(TabularOntologyMapping.mapping_config)
    entity_type = func.btrim(config["entity_type"].astext, NAME_WHITESPACE)
    statement = (
        select(entity_type, config[key])
        .join(DataTable, col(DataTable.id) == col(TabularOntologyMapping.datatable_id))
        .where(
            col(TabularOntologyMapping.project_id) == project_id,
            col(TabularOntologyMapping.status) == "active",
            col(DataTable.archived_at).is_(None),
            entity_type.in_(sorted(entity_types)),
            # Explicit: a statement selecting expressions carries no entity
            # for the ambient branch hook to scope.
            branch_scope_clause(TabularOntologyMapping),
        )
        .order_by(col(TabularOntologyMapping.id))
    )
    if time_series_only:
        statement = statement.where(config["aggregation"].astext == "time_series")
    statement = tenant_filter(statement, TabularOntologyMapping, tenant_id)
    found: dict[str, dict[str, str]] = {}
    for type_name, specs in session.exec(statement):
        for spec in specs or ():
            # Names are matched the way validation normalizes them, so a stored
            # config with stray whitespace still defines the published name.
            name = str(spec.get("property") or "").strip() if isinstance(spec, dict) else ""
            if name:
                kind = str(spec.get(type_key) or "").strip()
                found.setdefault(str(type_name), {}).setdefault(name, kind)
    return found


def mapped_timeseries_properties(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_types: Collection[str],
    tenant_id: uuid.UUID | None,
) -> dict[str, dict[str, str]]:
    """Entity type -> {property: value type} defined by active time-series mappings."""

    return _active_mapping_specs(
        session,
        project_id=project_id,
        entity_types=entity_types,
        tenant_id=tenant_id,
        key="time_series_properties",
        type_key="value_type",
        time_series_only=True,
    )


def mapped_static_properties(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_types: Collection[str],
    tenant_id: uuid.UUID | None,
) -> dict[str, dict[str, str]]:
    """Entity type -> {property: mapped type} that active mappings write as plain values.

    A spreadsheet mapping's ``property_mappings`` declare the columns it writes
    onto the type's records, with a type each; the entity type need not repeat
    them.
    """

    return _active_mapping_specs(
        session,
        project_id=project_id,
        entity_types=entity_types,
        tenant_id=tenant_id,
        key="property_mappings",
        type_key="type",
        time_series_only=False,
    )


def observed_timeseries_properties(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_type: str,
    property_names: Collection[str],
    tenant_id: uuid.UUID | None,
) -> dict[str, str]:
    """{name: value type} for the ``property_names`` observed on live entities of the type.

    Both statements start from ix_entity_ts_observations_project_property. The
    first is one index probe per name: a name no observation in the project
    carries ends there. Only a name that exists somewhere reads its own rows
    and confirms the entity type per row by primary key. No ORDER BY:
    the first match ends the scan. Writers enforce one value type per entity
    and property, not per type, so this is the type another entity of the same
    type reported.
    """

    names = sorted({name for name in property_names if name})
    if not names:
        return {}
    names = _names_observed_in_project(session, project_id, names, tenant_id)
    if not names:
        return {}
    candidate = func.unnest(postgresql.array(names, type_=String)).table_valued("name")
    of_this_type = tenant_filter(
        select(Entity.id).where(
            col(Entity.id) == col(EntityTimeSeriesObservation.entity_id),
            col(Entity.project_id) == project_id,
            col(Entity.entity_type) == entity_type,
            col(Entity.archived_at).is_(None),
        ),
        Entity,
        tenant_id,
    )
    value_type = tenant_filter(
        select(EntityTimeSeriesObservation.value_type)
        .where(
            col(EntityTimeSeriesObservation.project_id) == project_id,
            col(EntityTimeSeriesObservation.property_name) == candidate.c.name,
            of_this_type.exists(),
            # Explicit: the ambient branch hook scopes only a statement's
            # top-level entities, and this select is a correlated subquery.
            branch_scope_clause(EntityTimeSeriesObservation),
        )
        .limit(1),
        EntityTimeSeriesObservation,
        tenant_id,
    ).scalar_subquery()
    rows = session.execute(select(candidate.c.name, value_type))
    return {str(name): str(kind) for name, kind in rows if kind is not None}


def _names_observed_in_project(
    session: Session, project_id: uuid.UUID, names: list[str], tenant_id: uuid.UUID | None
) -> list[str]:
    """The ``names`` any observation in the project carries: one index probe each.

    A name nothing carries (any random or misspelled name) ends here, without
    reading entities.
    """

    candidate = func.unnest(postgresql.array(names, type_=String)).table_valued("name")
    carried = tenant_filter(
        select(EntityTimeSeriesObservation.id).where(
            col(EntityTimeSeriesObservation.project_id) == project_id,
            col(EntityTimeSeriesObservation.property_name) == candidate.c.name,
        ),
        EntityTimeSeriesObservation,
        tenant_id,
    ).exists()
    return [str(name) for name in session.scalars(select(candidate.c.name).where(carried))]


__all__ = [
    "DefinedTimeSeriesProperty",
    "defined_timeseries_property",
    "mapped_static_properties",
    "mapped_timeseries_properties",
    "observed_timeseries_properties",
    "timeseries_property_not_found",
]
