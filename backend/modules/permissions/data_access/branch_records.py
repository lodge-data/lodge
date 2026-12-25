"""Bounded effective-branch inputs for access-rule relationship traversal."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.core.db.row_security_joins import row_security_join
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_scope_sql import (
    branch_overlay_predicate_sql,
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.core.project_branches.contract import UNBRANCHED_PLANE_TABLES
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.evaluation import Record
from backend.modules.permissions.data_access.merged_graph import (
    MEMBERSHIPS_CTE,
    REQUESTED_CTE,
    MergedGraph,
    far_endpoint_sql,
)
from backend.modules.permissions.data_access.rules import RelationshipStep


def evaluation_records(
    session: Session, project: uuid.UUID, kind: AssetKind, records: Sequence[Record]
) -> dict[uuid.UUID, list[Record]]:
    """Every retained view of each physical row, excluding replaced inheritance."""
    by_id = {uuid.UUID(str(record["id"])): record for record in records}
    result: dict[uuid.UUID, list[Record]] = {identifier: [] for identifier in by_id}
    for identifier, scope in session.execute(
        text(
            "SELECT wanted.id,scope FROM unnest(CAST(:ids AS uuid[])) wanted(id) "
            "CROSS JOIN LATERAL lodge_private.access_evaluation_contexts(:p,:kind,wanted.id) scope"
        ),
        {"p": project, "kind": kind.value, "ids": list(by_id)},
    ):
        result[identifier].append(
            {**by_id[identifier], "_access_scope_id": str(scope) if scope else None}
        )
    if kind == AssetKind.RELATIONSHIP:
        from backend.modules.permissions.data_access.bundled_relationships import (
            bundled_evaluation_contexts,
        )

        bundled = bundled_evaluation_contexts(
            session, project, [identifier for identifier, views in result.items() if not views]
        )
        for identifier, scopes in bundled.items():
            result[identifier] = [
                {**by_id[identifier], "_access_scope_id": str(scope) if scope else None}
                for scope in scopes
            ]
    return result


def effective_records(
    session: Session, project: uuid.UUID, kind: AssetKind, identifiers: Sequence[uuid.UUID]
) -> dict[uuid.UUID, Record]:
    """Resolve each requested logical/physical ID without resurrecting tombstones."""
    from backend.modules.permissions.data_access.record_source import (
        _has_column,
        _row_json,
        table_of,
    )

    table = table_of(kind)
    scoped = table not in UNBRANCHED_PLANE_TABLES and _has_column(
        session, table, "project_branch_id"
    )
    scope = (
        branch_resource_overlay_predicate_sql("t", resource_kind=kind.value, table=table)
        if scoped
        else "true"
    )
    live = "AND t.archived_at IS NULL" if _has_column(session, table, "archived_at") else ""
    rows = session.execute(
        text(
            f"SELECT requested.id,{_row_json(kind)} "
            "FROM unnest(CAST(:ids AS uuid[])) requested(id) "
            "LEFT JOIN project_branch_changes change ON change.project_id=:project "
            "AND change.branch_id=CAST(:branch AS uuid) AND change.resource_kind=:kind "
            "AND change.logical_resource_id=requested.id "
            + row_security_join(table, "t", "change.resource_id, requested.id")
            + " JOIN projects p ON p.id=t.project_id "
            "WHERE t.project_id=:project AND t.tenant_id IS NOT DISTINCT FROM p.tenant_id "
            f"AND change.change_type IS DISTINCT FROM 'deleted' AND ({scope}) {live}"
        ),
        {
            **branch_scope_sql_params(),
            "project": project,
            "kind": kind.value,
            "branch": current_project_branch_id() if scoped else None,
            "ids": list(identifiers),
        },
    )
    found = {requested: record for requested, record in rows}
    if kind == AssetKind.RELATIONSHIP:
        from backend.modules.permissions.data_access.bundled_relationships import (
            bundled_records_by_id,
        )

        missing = [identifier for identifier in identifiers if identifier not in found]
        for record in bundled_records_by_id(session, project, missing, namespaces="visible"):
            found[uuid.UUID(str(record["id"]))] = record
    return found


def entity_relations(
    session: Session, project: uuid.UUID, step: RelationshipStep, identifiers: list[uuid.UUID]
) -> list[tuple[uuid.UUID, Record, Record]]:
    """Read inherited/replaced edges and resolve their endpoints in the same overlay.

    Endpoints resolve through entity merges as every graph read does (see
    ``merged_graph``): an entity's edges include those stored on the members
    merged into it, and a far endpoint that is a merged member is its survivor.
    """
    from backend.modules.permissions.data_access.record_source import _row_json

    near, far = (
        ("from_entity_id", "to_entity_id")
        if step.direction == "outgoing"
        else ("to_entity_id", "from_entity_id")
    )
    graph = MergedGraph.read(session, project, identifiers)
    if not graph.near:
        return []
    far_joins, far_predicate = far_endpoint_sql(f"r.{far}")
    edge_scope = branch_resource_overlay_predicate_sql(
        "r", resource_kind="relationship", table="entity_relationships"
    )
    entity_scope = branch_resource_overlay_predicate_sql(
        "e", resource_kind="entity", table="entities"
    )
    rows = session.execute(
        text(
            f"WITH RECURSIVE {MEMBERSHIPS_CTE}, {REQUESTED_CTE} "
            f"SELECT requested.id,{_row_json(AssetKind.ENTITY, 'e')},"
            f"{_row_json(AssetKind.RELATIONSHIP, 'r')} "
            "FROM requested JOIN projects p ON p.id=:project_id JOIN entity_relationships r "
            f"ON r.project_id=p.id AND r.{near}=requested.near_id {far_joins} "
            "WHERE r.relationship_type=:type AND r.tenant_id IS NOT DISTINCT FROM p.tenant_id "
            f"AND {far_predicate} AND ({edge_scope}) AND ({entity_scope})"
        ),
        {**graph.params, "type": step.relationship_type},
    )
    from backend.modules.permissions.data_access.bundled_relationships import (
        bundled_entity_relations,
    )

    physical = [(row[0], row[1], row[2]) for row in rows]
    bundled = bundled_entity_relations(
        session,
        step.relationship_type,
        step.direction,
        graph,
        _row_json(AssetKind.ENTITY, "e"),
        entity_scope,
    )
    return physical + bundled


def lineage_relations(
    session: Session,
    project: uuid.UUID,
    step: RelationshipStep,
    kind: str,
    identifiers: list[uuid.UUID],
) -> list[tuple[uuid.UUID, str, uuid.UUID, Record]]:
    """Keep inherited source identities, restricted to Main and the selected branch."""
    near, far = (
        ("upstream", "downstream") if step.direction == "outgoing" else ("downstream", "upstream")
    )
    scope = branch_overlay_predicate_sql("edge", table="asset_edges")
    rows = session.execute(
        text(
            "WITH requested AS (SELECT input.id,"
            "coalesce(i.logical_asset_id,input.id) AS logical_id "
            "FROM unnest(CAST(:ids AS uuid[])) input(id) "
            "LEFT JOIN lodge_private.asset_access_instances i "
            "ON i.project_id=:project AND i.asset_kind=:kind AND i.asset_id=input.id) "
            f"SELECT requested.id,edge.{far}_kind,edge.{far}_id, "
            "to_jsonb(edge)||jsonb_build_object('project_id',:project) "
            f"FROM requested JOIN asset_edges edge ON edge.{near}_kind=:kind "
            f"AND edge.{near}_id=ANY(ARRAY[requested.id,requested.logical_id]) "
            "WHERE edge.tenant_id IS NOT DISTINCT FROM "
            "(SELECT tenant_id FROM projects WHERE id=:project) "
            f"AND edge.edge_type=:type AND ({scope})"
        ),
        {
            **branch_scope_sql_params(),
            "project": project,
            "type": step.relationship_type,
            "ids": identifiers,
            "kind": kind,
        },
    )
    return [tuple(row) for row in rows]
