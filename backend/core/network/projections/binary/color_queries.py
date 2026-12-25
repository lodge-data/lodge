"""Scoped registry and selected-value queries for graph colors."""

from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

from backend.core.network.projections.binary.queries import (
    _OPEN_ENTITY_PREDICATE,
    open_property_value_predicate,
)
from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql


def _declared_entity_type_properties_sql():
    """Declared property entries per live entity type, with the branch overlay.

    ``DISTINCT ON (name)`` with the branch-specific row ordered first is the
    same overlay every other projection-scoped registry read uses: a branch may
    redefine a type, and the branch's definition is the one this projection was
    built against.
    """

    main_owned = main_owned_sql("type_definition", table="entity_type_definitions")
    branch_owned = branch_owned_sql("type_definition", table="entity_type_definitions")
    return text(
        f"""
        SELECT DISTINCT ON (type_definition.name)
               type_definition.name,
               type_definition.properties
          FROM entity_type_definitions type_definition
         WHERE type_definition.project_id = :project_id
           AND type_definition.tenant_id IS NOT DISTINCT FROM :tenant_id
           AND type_definition.deprecated_at IS NULL
           AND (
                {main_owned}
                OR {branch_owned}
           )
         ORDER BY type_definition.name, ({main_owned}) ASC
        """
    ).bindparams(
        bindparam("project_id", type_=PG_UUID(as_uuid=True)),
        bindparam("tenant_id", type_=PG_UUID(as_uuid=True)),
        bindparam("project_branch_id", type_=PG_UUID(as_uuid=True)),
    )


def _node_property_values_sql(*, bounded: bool):
    """Typed sidecar values for the artifact's own nodes.

    Reads ``ontology_property_values`` rather than the ``entities.properties``
    JSONB display model: the sidecar has already parsed "1,200 units" into a
    number and canonicalized "Wisconsin" into "WI" against the property's
    aliases, so the colouring agrees with what the filter surface would select.
    Re-parsing here would be a second parser to keep in step with the first.

    Branch overlay per entity, for the same reason as the type read above.

    Restricted entities are excluded on the same predicate every packed node
    read uses (``queries.open_entity_predicate``). The artifact is cached per
    projection and served to every reader, so a colour value of a restricted
    entity would be a channel out of a record some reader may not see. An
    excluded entity codes as "no value" like any other node the property does
    not describe, which is the one answer that is true for every caller.

    ``bounded`` chooses how the node set is NAMED, and nothing else: the
    predicates, the overlay and the open-record filter are the same statement
    either way, which is why there is one builder rather than two to keep in
    agreement. Bounded passes the ids as a ``uuid[]``, which is right for a
    viewport of a few thousand nodes and wrong for a full artifact -- a
    million-node projection would ship ~16 MB of UUIDs per request to describe
    the set the projection join names for free.

    The projection-node join is present in BOTH forms; it is a no-op filter
    for the bounded form because every id a builder passes is a node of this
    projection.
    """

    node_filter = (
        "\n           AND pv.entity_id = ANY(CAST(:entity_ids AS uuid[]))" if bounded else ""
    )
    statement = text(
        f"""
        SELECT DISTINCT ON (pv.entity_id)
               pv.entity_id,
               pv.value_text,
               pv.value_number
          FROM ontology_property_values pv
          JOIN network_graph_projection_nodes pn
            ON pn.entity_id = pv.entity_id
           AND pn.projection_id = :projection_id
          JOIN entities e ON e.id = pv.entity_id
         WHERE pv.property_name = :property_name
           AND pv.project_id = :project_id
           AND pv.tenant_id IS NOT DISTINCT FROM :tenant_id
           AND (
                {main_owned_sql("pv", table="ontology_property_values")}
                OR {branch_owned_sql("pv", table="ontology_property_values")}
           ){node_filter}
           AND e.archived_at IS NULL
           {open_property_value_predicate("pv")}
           {_OPEN_ENTITY_PREDICATE}
         ORDER BY pv.entity_id, ({main_owned_sql("pv", table="ontology_property_values")}) ASC
        """
    )
    params: list[Any] = [
        bindparam("projection_id", type_=PG_UUID(as_uuid=True)),
        bindparam("project_id", type_=PG_UUID(as_uuid=True)),
        bindparam("tenant_id", type_=PG_UUID(as_uuid=True)),
        bindparam("project_branch_id", type_=PG_UUID(as_uuid=True)),
    ]
    if bounded:
        params.append(bindparam("entity_ids", type_=ARRAY(PG_UUID(as_uuid=True))))
    return statement.bindparams(*params)
