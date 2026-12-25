"""Bundled tabular relationships as access records.

An aggregate tabular mapping stores its relationships as observation slots of
``tabular_relationship_bundles`` rows instead of ``entity_relationships`` rows.
Rules classify, traverse and depend on those relationships exactly as on
physical ones, so this module presents each bundled relationship as the same
record shape (one record per relationship id), read through the canonical
bundled-observation source the graph readers use. A physical row with the same
id is the record; bundled observations of it are not repeated.

Every query runs on the governance worker's connection, outside row-level
security, and reads all observations; the readers' per-slot visibility test is
inert there.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope_sql import (
    branch_scope_sql_params,
    unreplaced_by_branch_sql,
)
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.core.ontology.branch_visibility_arms import main_arms_sql, visible_rows_sql
from backend.core.ontology.logical_relationships import (
    bundle_source_row_exists_sql,
    bundled_relationship_observations_sql,
)
from backend.modules.permissions.data_access.evaluation import Record
from backend.modules.permissions.data_access.merged_graph import (
    MEMBERSHIPS_CTE,
    REQUESTED_CTE,
    MergedGraph,
    far_endpoint_sql,
)

_BUNDLES = "tabular_relationship_bundles"
_ALL_NAMESPACES = f"(SELECT * FROM {_BUNDLES} WHERE project_id=:project)"
_MAIN_NAMESPACES = visible_rows_sql(
    _BUNDLES, branch="CAST(NULL AS uuid)", where="project_id=:project"
)
_TYPE_SQL = (
    "mapping.mapping_config->'relationship_mappings'->observation.ordinal->>'relationship_type'"
)


def _tenant_check(alias: str) -> str:
    return f"{alias}.tenant_id IS NOT DISTINCT FROM CAST(:tenant AS uuid)"


def _source(rows: str | None, bounds: str, *, branch: str = "CAST(NULL AS uuid)") -> str:
    return bundled_relationship_observations_sql(
        project=":project",
        tenant="CAST(:tenant AS uuid)",
        branch=branch,
        tenant_check=_tenant_check,
        bounds=bounds,
        rows=rows,
    )


def _ordinal_source(rows: str | None, bounds: str, *, branch: str = "CAST(NULL AS uuid)") -> str:
    """``_source`` with each observation's 1-based ``slot`` in its bundle."""
    plain = "AS observation(id,target_id,ordinal,valid_from,valid_to,access_tuple_id)"
    source = _source(rows, bounds, branch=branch)
    if source.count(plain) != 1:
        raise RuntimeError("bundled observation source changed shape")
    return source.replace(
        plain,
        "WITH ORDINALITY AS observation(id,target_id,ordinal,valid_from,valid_to,"
        "access_tuple_id,slot)",
    )


#: One observation as a relationship record, shaped like an
#: ``entity_relationships`` row (``record_source._row_json``).
_OBSERVATION_JSON = f"""jsonb_build_object(
    'id', observation.id, 'project_id', bundle.project_id, 'tenant_id', bundle.tenant_id,
    'project_branch_id', bundle.project_branch_id,
    'from_entity_id', bundle.source_entity_id, 'to_entity_id', observation.target_id,
    'relationship_type', {_TYPE_SQL}, 'properties', '{{}}'::jsonb,
    'source_chunk_id', NULL, 'created_at', bundle.created_at, 'updated_at', bundle.updated_at,
    'projection_run_id', projection.id, 'source_asset_kind', projection.source_asset_kind,
    'source_asset_id', projection.source_asset_id,
    'source_materialization_id', projection.source_materialization_id,
    'source_locator', projection.source_locator, 'output_locator', NULL,
    'projector_id', projection.projector_id, 'write_scope', projection.write_scope,
    'confidence', governance.confidence,
    'review_status', coalesce(governance.review_status, 'accepted'),
    'valid_from', observation.valid_from, 'valid_to', observation.valid_to,
    'source_mapping_id', bundle.mapping_id,
    'asset_kind', 'relationship',
    '_access_logical_id', coalesce((SELECT i.logical_asset_id
        FROM lodge_private.asset_access_instances i WHERE i.project_id=bundle.project_id
        AND i.asset_kind='relationship' AND i.asset_id=observation.id), observation.id))"""

_NOT_PHYSICAL = (
    "AND NOT EXISTS (SELECT 1 FROM entity_relationships physical "
    "WHERE physical.id=observation.id AND physical.project_id=:project)"
)


def _tenant(session: Session, project: uuid.UUID) -> uuid.UUID | None:
    return session.scalar(text("SELECT tenant_id FROM projects WHERE id=:p"), {"p": project})


def _lock(session: Session, keys: Sequence[tuple[uuid.UUID, uuid.UUID]]) -> None:
    """Hold the bundles a classification reads, like ``FOR UPDATE NOWAIT`` on records."""
    if not keys:
        return
    scopes, bundles = zip(*sorted(set(keys)), strict=True)
    session.execute(
        text(
            f"SELECT 1 FROM {_BUNDLES} b JOIN unnest(CAST(:scopes AS uuid[]), "
            "CAST(:bundles AS uuid[])) k(scope, bundle) ON b.branch_scope_id=k.scope "
            "AND b.bundle_id=k.bundle ORDER BY b.branch_scope_id, b.bundle_id "
            "FOR UPDATE OF b NOWAIT"
        ),
        {"scopes": list(scopes), "bundles": list(bundles)},
    )


def bundled_records_by_id(
    session: Session,
    project: uuid.UUID,
    ids: Sequence[uuid.UUID],
    *,
    namespaces: Literal["main", "all", "visible"],
    for_update: bool = False,
) -> list[Record]:
    """Records of the bundled relationships among ``ids`` that have no physical row.

    ``namespaces`` selects Main's bundles, every namespace's, or those visible
    from the current branch (Main and the branch, the branch's replacements
    excluded).
    """
    if not ids:
        return []
    rows_sql = {"main": _MAIN_NAMESPACES, "all": _ALL_NAMESPACES, "visible": None}[namespaces]
    # The branch's own copies stay; Main's observations of a relationship the
    # branch replaced do not (``unreplaced_by_branch_sql``).
    replaced = (
        "AND (bundle.project_branch_id = CAST(:current_project_branch_id AS uuid) "
        "OR NOT EXISTS (SELECT 1 FROM project_branch_changes branch_change "
        "WHERE branch_change.branch_id = CAST(:current_project_branch_id AS uuid) "
        "AND branch_change.resource_kind = 'relationship' "
        "AND branch_change.logical_resource_id = observation.id))"
        if namespaces == "visible"
        else ""
    )
    rows = session.execute(
        text(
            "SELECT DISTINCT ON (observation.id) "
            f"{_OBSERVATION_JSON}, bundle.branch_scope_id, bundle.bundle_id "
            + _ordinal_source(
                rows_sql,
                "AND bundle.relationship_ids && CAST(:ids AS uuid[]) "
                f"AND observation.id = ANY(CAST(:ids AS uuid[])) {_NOT_PHYSICAL} {replaced}",
                branch="CAST(:current_project_branch_id AS uuid)",
            )
            + " ORDER BY observation.id, bundle.branch_scope_id, bundle.bundle_id, "
            "observation.slot"
        ),
        {
            **branch_scope_sql_params(),
            "project": project,
            "tenant": _tenant(session, project),
            "ids": list(ids),
        },
    ).all()
    if for_update:
        _lock(session, [(row[1], row[2]) for row in rows])
    return [row[0] for row in rows]


@dataclass(frozen=True)
class BundleCursor:
    """Position after one observation slot, in bundle primary-key order."""

    branch_scope_id: uuid.UUID
    bundle_id: uuid.UUID
    slot: int


def bundled_record_positions(
    session: Session,
    project: uuid.UUID,
    *,
    limit: int,
    relationship_types: Sequence[str] = (),
    include_branches: bool = False,
    selected_ids: Sequence[uuid.UUID] | None = None,
    for_update: bool = False,
    mapping_source: uuid.UUID | None = None,
    start: BundleCursor | None = None,
) -> Iterator[tuple[list[Record], BundleCursor]]:
    """Every bundled relationship record once, with the position after each page.

    ``start`` resumes after a position an earlier walk yielded, so a job that
    lost its transaction continues where it stopped instead of rescanning.

    A relationship observed by several bundles of one namespace is emitted by
    the first bundle (primary-key order) that exposes it, at its first slot
    there, so pages walk the bundle key index instead of sorting every
    observation of the project. Each namespace (Main, a branch) emits its own
    record, as each branch holds its own physical copies.
    """
    tenant = _tenant(session, project)
    rows_sql = _ALL_NAMESPACES if include_branches else _MAIN_NAMESPACES
    other_rows = (
        f"{_BUNDLES} other WHERE other.project_id=:project"
        if include_branches
        else f"{_MAIN_NAMESPACES} other WHERE true"
    )
    types = f"AND {_TYPE_SQL} = ANY(CAST(:types AS text[]))" if relationship_types else ""
    selected = (
        "AND observation.id = ANY(CAST(:selected AS uuid[])) "
        "AND bundle.relationship_ids && CAST(:selected AS uuid[])"
        if selected_ids is not None
        else ""
    )
    source_filter = "AND bundle.mapping_id=:source_mapping" if mapping_source else ""
    other_exposed = bundle_source_row_exists_sql(
        "other", project=":project", tenant="CAST(:tenant AS uuid)"
    )
    bounds = f"""
        AND (CAST(:scope AS uuid) IS NULL OR (bundle.branch_scope_id, bundle.bundle_id)
             >= (CAST(:scope AS uuid), CAST(:bundle AS uuid)))
        AND (CAST(:scope AS uuid) IS NULL
             OR (bundle.branch_scope_id, bundle.bundle_id, observation.slot)
             > (CAST(:scope AS uuid), CAST(:bundle AS uuid), CAST(:slot AS integer)))
        AND array_position(bundle.relationship_ids, observation.id) = observation.slot
        AND NOT EXISTS (
            SELECT 1 FROM {other_rows}
              AND other.relationship_ids @> ARRAY[observation.id]
              AND other.branch_scope_id = bundle.branch_scope_id
              AND other.bundle_id < bundle.bundle_id
              AND {other_exposed}
        )
        {types} {selected} {source_filter} {_NOT_PHYSICAL}
    """
    source = _ordinal_source(rows_sql, bounds)
    statement = text(
        f"SELECT {_OBSERVATION_JSON}, bundle.branch_scope_id, bundle.bundle_id, "
        f"observation.slot {source} "
        "ORDER BY bundle.branch_scope_id, bundle.bundle_id, observation.slot LIMIT :limit"
    )
    cursor = start
    while True:
        rows = session.execute(
            statement,
            {
                "project": project,
                "tenant": tenant,
                "types": list(relationship_types),
                "selected": list(selected_ids or ()),
                "scope": cursor.branch_scope_id if cursor else None,
                "bundle": cursor.bundle_id if cursor else None,
                "slot": cursor.slot if cursor else None,
                "limit": limit,
                "source_mapping": mapping_source,
            },
        ).all()
        if not rows:
            return
        if for_update:
            _lock(session, [(row[1], row[2]) for row in rows])
        cursor = BundleCursor(rows[-1][1], rows[-1][2], rows[-1][3])
        yield [row[0] for row in rows], cursor


def bundled_entity_relations(
    session: Session,
    relationship_type: str,
    direction: str,
    graph: MergedGraph,
    entity_json: str,
    entity_scope: str,
) -> list[tuple[uuid.UUID, Record, Record]]:
    """Bundled edges of ``relationship_type`` from each requested entity, in the current branch.

    ``graph`` names every id each requested entity's edges may be stored on,
    and far endpoints resolve through ``far_endpoint_sql``, as for physical
    edges. ``entity_json`` and ``entity_scope`` are the caller's builder-owned
    far-endpoint expressions over alias ``e``, so both edge shapes resolve
    endpoints identically.
    """
    if not graph.near:
        return []
    if direction == "outgoing":
        bounds = "AND bundle.source_entity_id = ANY(CAST(:near AS uuid[]))"
        near, far = "bundle.source_entity_id", "observation.target_id"
    else:
        bounds = (
            "AND bundle.target_entity_ids && CAST(:near AS uuid[]) "
            "AND observation.target_id = ANY(CAST(:near AS uuid[]))"
        )
        near, far = "observation.target_id", "bundle.source_entity_id"
    edges = (
        f"SELECT {near} AS near_id, {far} AS far_id, {_OBSERVATION_JSON} AS edge, "
        "bundle.branch_scope_id, bundle.bundle_id, observation.slot "
        + _ordinal_source(
            None,
            f"{bounds} AND {_TYPE_SQL} = :type {_NOT_PHYSICAL}",
            branch="CAST(:current_project_branch_id AS uuid)",
        )
    )
    replaced = unreplaced_by_branch_sql("r", resource_kind="relationship")
    far_joins, far_predicate = far_endpoint_sql("r.far_id")
    params = graph.params
    rows = session.execute(
        text(
            f"WITH RECURSIVE {MEMBERSHIPS_CTE}, {REQUESTED_CTE}, "
            f"bundled AS ({edges}), r AS (SELECT (edge->>'id')::uuid AS id, "
            "(edge->>'project_branch_id')::uuid AS project_branch_id, near_id, far_id, edge, "
            "branch_scope_id, bundle_id, slot "
            "FROM bundled) "
            f"SELECT DISTINCT ON (requested.id, r.id, e.id) requested.id, {entity_json}, r.edge "
            "FROM requested JOIN projects p ON p.id=:project_id "
            f"JOIN r ON r.near_id=requested.near_id {far_joins} "
            f"WHERE {far_predicate} AND ({replaced}) AND ({entity_scope}) "
            "ORDER BY requested.id, r.id, e.id, r.branch_scope_id, r.bundle_id, r.slot"
        ),
        {
            **params,
            # The bundled observation source binds the project and tenant by these names.
            "project": params["project_id"],
            "tenant": params["tenant_id"],
            "type": relationship_type,
        },
    )
    return [(row[0], row[1], row[2]) for row in rows]


def bundled_endpoint_pairs(
    session: Session,
    project: uuid.UUID,
    *,
    entities: Sequence[uuid.UUID] = (),
    relationships: Sequence[uuid.UUID] = (),
    relationship_type: str | None = None,
    side: Literal["source", "target", "either"] = "either",
) -> set[tuple[uuid.UUID, uuid.UUID]]:
    """(source, target) of each bundled observation touching ``entities`` or in ``relationships``.

    Like the physical neighborhood, every namespace counts: a change can
    reach records in any branch. ``side`` keeps only observations whose source
    (or target) is one of ``entities``, and ``relationship_type`` only those
    whose mapping slot declares that type, read as every bundled reader reads it.
    """
    if not entities and not relationships:
        return set()
    typed, type_filter = "", ""
    if relationship_type is not None:
        typed = (
            "JOIN tabular_ontology_mappings mapping ON mapping.id=b.mapping_id "
            "AND mapping.project_id=:project "
        )
        type_filter = f" AND {_TYPE_SQL} = :type"
    observations = (
        "SELECT b.source_entity_id, observation.target_id FROM tabular_relationship_bundles b "
        "CROSS JOIN LATERAL unnest(b.relationship_ids, b.target_entity_ids, b.mapping_ordinals) "
        f"observation(id, target_id, ordinal) {typed}"
        "WHERE b.project_id=:project AND {bundle} AND {slot}" + type_filter
    )
    arms = []
    if entities and side in ("source", "either"):
        arms.append(
            observations.format(
                bundle="b.source_entity_id = ANY(CAST(:entities AS uuid[]))", slot="true"
            )
        )
    if entities and side in ("target", "either"):
        # Incoming slots are indexed per label side (base rows, labelled rows):
        # one arm per partial target index.
        base = main_arms_sql("b", table=_BUNDLES)[0]
        arms += [
            observations.format(
                bundle=f"{label} AND b.target_entity_ids && CAST(:entities AS uuid[])",
                slot="observation.target_id = ANY(CAST(:entities AS uuid[]))",
            )
            for label in (base, f"NOT ({base})")
        ]
    if relationships:
        arms.append(
            observations.format(
                bundle="b.relationship_ids && CAST(:relationships AS uuid[])",
                slot="observation.id = ANY(CAST(:relationships AS uuid[]))",
            )
        )
    rows = session.execute(
        text(" UNION ".join(arms)),
        {
            "project": project,
            "entities": list(entities),
            "relationships": list(relationships),
            "type": relationship_type,
        },
    )
    return {(row[0], row[1]) for row in rows}


def bundled_evaluation_contexts(
    session: Session, project: uuid.UUID, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[uuid.UUID | None]]:
    """Branch contexts a bundled relationship is evaluated in, as for a physical record.

    A Main-owned relationship is evaluated on Main and in every open user
    branch that has not replaced it; a branch-only one in its branch only
    (``lodge_private.access_evaluation_contexts``).
    """
    if not ids:
        return {}
    main = main_owned_sql("b", table=_BUNDLES)
    rows = session.execute(
        text(
            "SELECT o.id, bool_or(" + main + "), "
            "array_agg(DISTINCT b.project_branch_id) FILTER (WHERE NOT (" + main + ")) "
            f"FROM {_BUNDLES} b CROSS JOIN LATERAL unnest(b.relationship_ids) o(id) "
            "WHERE b.project_id=:project AND b.relationship_ids && CAST(:ids AS uuid[]) "
            "AND o.id = ANY(CAST(:ids AS uuid[])) GROUP BY o.id"
        ),
        {"project": project, "ids": list(ids)},
    ).all()
    contexts: dict[uuid.UUID, list[uuid.UUID | None]] = {}
    for identifier, main_owned, branches in rows:
        if not main_owned:
            contexts[identifier] = sorted(branch for branch in branches or () if branch)
            continue
        open_branches = session.scalars(
            text(
                "SELECT branch.id FROM project_branches branch "
                "WHERE branch.project_id=:project AND branch.purpose='user' "
                "AND branch.merged_at IS NULL AND NOT EXISTS (SELECT 1 FROM "
                "project_main_members member WHERE member.branch_id=branch.id) "
                "AND NOT EXISTS (SELECT 1 FROM project_branch_changes change "
                "WHERE change.branch_id=branch.id AND change.project_id=:project "
                "AND change.resource_kind='relationship' AND change.logical_resource_id=:id) "
                "ORDER BY branch.id"
            ),
            {"project": project, "id": identifier},
        ).all()
        contexts[identifier] = [None, *open_branches]
    return contexts


__all__ = [
    "BundleCursor",
    "bundled_endpoint_pairs",
    "bundled_entity_relations",
    "bundled_evaluation_contexts",
    "bundled_record_positions",
    "bundled_records_by_id",
]
