"""Build NetworkX entity graphs from project ontology rows."""

import uuid
from typing import Any

import networkx as nx
from sqlalchemy import and_, column, func, not_, text
from sqlalchemy import select as core_select
from sqlmodel import Session, col, select

from backend.core.network.graph.revision_membership import revision_membership_map
from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.core.ontology.logical_relationships import network_relationships_sql
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.projects.projects import Project
from backend.modules.ontology.read_models.relationship_hydration import relationships_by_id
from backend.modules.ontology.read_models.service import relationship_graph_metadata_lookup

_PROJECT_GRAPH_EDGE_PAIR_CAP = 5_000


def build_project_graph(
    session: Session,
    project_id: uuid.UUID,
    entity_types: list[str] | None = None,
    relationship_types: list[str] | None = None,
    min_mention_count: int = 1,
    edge_pair_cap: int | None = _PROJECT_GRAPH_EDGE_PAIR_CAP,
    include_relationship_metadata: bool = True,
    node_limit: int | None = None,
    exclude_entity_types: set[str] | None = None,
    exclude_entity_type_prefixes: tuple[str, ...] = (),
    prefer_relationship_nodes: bool = False,
    entity_graph_revision_id: uuid.UUID | None = None,
) -> tuple[nx.DiGraph, dict[str, Entity]]:
    """Build a NetworkX DiGraph from the project's entities and relationships.

    Returns (graph, entity_lookup) where entity_lookup maps str(entity.id)
    to the Entity object for attribute access during serialization.
    """
    project = session.get(Project, project_id)
    if project is None:
        return nx.DiGraph(), {}
    relationship_source = (
        text(network_relationships_sql())
        .columns(
            *[
                column(name, getattr(EntityRelationship, "__table__").c[name].type)
                for name in (
                    "id",
                    "updated_at",
                    "project_id",
                    "from_entity_id",
                    "to_entity_id",
                    "relationship_type",
                    "properties",
                )
            ]
        )
        .subquery("logical_relationships")
    )
    relationship_params = {
        "project_id": project_id,
        "tenant_id": project.tenant_id,
        "current_project_branch_id": current_project_branch_id(),
    }
    member_to_canonical = (
        revision_membership_map(session, entity_graph_revision_id)
        if entity_graph_revision_id is not None
        else {}
    )
    entity_filters: list[Any] = [
        Entity.project_id == project_id,
        col(Entity.archived_at).is_(None),
        # Live graphs never draw test-sandbox rows; inside an active test
        # scope the run's own rows remain visible.
        branch_scope_clause(Entity),
    ]
    if entity_types:
        entity_filters.append(Entity.entity_type.in_(entity_types))  # type: ignore[attr-defined, union-attr]
    if exclude_entity_types:
        entity_filters.append(col(Entity.entity_type).notin_(exclude_entity_types))
    for prefix in exclude_entity_type_prefixes:
        entity_filters.append(not_(col(Entity.entity_type).like(f"{prefix}%")))
    if min_mention_count > 1:
        entity_filters.append(Entity.mention_count >= min_mention_count)

    rel_filters: list[Any] = [
        relationship_source.c.project_id == project_id,
    ]
    if relationship_types:
        rel_filters.append(
            relationship_source.c.relationship_type.in_(relationship_types)  # type: ignore[attr-defined, union-attr]
        )

    relationship_node_ids: list[uuid.UUID] = []
    if prefer_relationship_nodes and node_limit is not None:
        candidate_entity_ids = select(col(Entity.id)).where(*entity_filters)
        relationship_candidate_filters: list[Any] = [
            *rel_filters,
            relationship_source.c.from_entity_id.in_(candidate_entity_ids),
            relationship_source.c.to_entity_id.in_(candidate_entity_ids),
        ]
        candidate_pair_counts = (
            select(
                relationship_source.c.from_entity_id.label("from_entity_id"),
                relationship_source.c.to_entity_id.label("to_entity_id"),
                func.count().label("parallel_count"),
                func.max(relationship_source.c.updated_at).label("latest_updated_at"),
            )
            .where(*relationship_candidate_filters)
            .group_by(
                relationship_source.c.from_entity_id,
                relationship_source.c.to_entity_id,
            )
            .subquery()
        )
        ranked_candidate_pairs = (
            select(
                candidate_pair_counts.c.from_entity_id,
                candidate_pair_counts.c.to_entity_id,
                func.row_number()
                .over(
                    order_by=(
                        candidate_pair_counts.c.parallel_count.desc(),
                        candidate_pair_counts.c.latest_updated_at.desc().nulls_last(),
                        candidate_pair_counts.c.from_entity_id.asc(),
                        candidate_pair_counts.c.to_entity_id.asc(),
                    ),
                )
                .label("pair_rank"),
            )
            .select_from(candidate_pair_counts)
            .subquery()
        )
        ranked_candidate_stmt = select(
            ranked_candidate_pairs.c.from_entity_id,
            ranked_candidate_pairs.c.to_entity_id,
        ).order_by(ranked_candidate_pairs.c.pair_rank.asc())
        if edge_pair_cap is not None:
            ranked_candidate_stmt = ranked_candidate_stmt.where(
                ranked_candidate_pairs.c.pair_rank <= edge_pair_cap
            )
        seen_relationship_node_ids: set[uuid.UUID] = set()
        for from_entity_id, to_entity_id in session.exec(
            ranked_candidate_stmt, params=relationship_params
        ).all():
            for entity_id in (from_entity_id, to_entity_id):
                if entity_id in seen_relationship_node_ids:
                    continue
                seen_relationship_node_ids.add(entity_id)
                relationship_node_ids.append(entity_id)
                if len(relationship_node_ids) >= node_limit:
                    break
            if len(relationship_node_ids) >= node_limit:
                break

    total_entity_count = None
    if node_limit is not None:
        total_entity_count = session.exec(
            select(func.count(col(Entity.id))).where(*entity_filters)
        ).one()
    query = (
        select(Entity)
        .where(*entity_filters)
        .order_by(
            col(Entity.mention_count).desc(),
            col(Entity.updated_at).desc(),
            col(Entity.id).asc(),
        )
    )
    if relationship_node_ids:
        query = query.where(col(Entity.id).in_(relationship_node_ids))
    elif node_limit is not None:
        query = query.limit(node_limit)
    entities = session.exec(query).all()
    entity_lookup = {str(e.id): e for e in entities}
    entity_ids = set(entity_lookup.keys())
    selected_entity_ids = [entity.id for entity in entities]
    selected_relationship_entity_ids = selected_entity_ids
    if member_to_canonical and selected_entity_ids:
        selected_canonical_ids = set(selected_entity_ids)
        selected_relationship_entity_ids = sorted(
            selected_canonical_ids
            | {
                member_id
                for member_id, canonical_id in member_to_canonical.items()
                if canonical_id in selected_canonical_ids
            },
            key=str,
        )
    profile_lookup = _profile_lookup(session, [entity.id for entity in entities])

    G = nx.DiGraph()
    G.graph["entity_count"] = int(total_entity_count or len(entities))
    G.graph["entity_limit"] = node_limit
    G.graph["entities_truncated"] = (
        node_limit is not None and int(total_entity_count or 0) > node_limit
    )
    for eid, entity in entity_lookup.items():
        profile = profile_lookup.get(entity.id)
        if profile is not None:
            setattr(entity, "_lodge_entity_profile", profile)
        G.add_node(
            eid,
            label=profile.display_name if profile is not None else entity.canonical_name,
            entity_type=entity.entity_type,
            mention_count=entity.mention_count,
        )

    if selected_entity_ids:
        rel_filters.extend(
            [
                relationship_source.c.from_entity_id.in_(selected_relationship_entity_ids),
                relationship_source.c.to_entity_id.in_(selected_relationship_entity_ids),
            ]
        )
    else:
        return G, entity_lookup

    pair_counts = (
        select(
            relationship_source.c.from_entity_id.label("from_entity_id"),
            relationship_source.c.to_entity_id.label("to_entity_id"),
            func.count().label("parallel_count"),
            func.max(relationship_source.c.updated_at).label("latest_updated_at"),
        )
        .where(*rel_filters)
        .group_by(
            relationship_source.c.from_entity_id,
            relationship_source.c.to_entity_id,
        )
        .subquery()
    )
    ranked_pairs = (
        select(  # type: ignore[call-overload]
            pair_counts.c.from_entity_id,
            pair_counts.c.to_entity_id,
            pair_counts.c.parallel_count,
            func.count().over().label("total_pair_count"),
            func.row_number()
            .over(
                order_by=(
                    pair_counts.c.parallel_count.desc(),
                    pair_counts.c.latest_updated_at.desc().nulls_last(),
                    pair_counts.c.from_entity_id.asc(),
                    pair_counts.c.to_entity_id.asc(),
                ),
            )
            .label("pair_rank"),
        )
        .select_from(pair_counts)
        .subquery()
    )
    eligible_pairs = select(ranked_pairs)
    if edge_pair_cap is not None:
        eligible_pairs = eligible_pairs.where(ranked_pairs.c.pair_rank <= edge_pair_cap)
    eligible_pairs_subquery = eligible_pairs.subquery()
    ranked_relationships = (
        select(
            relationship_source.c.id.label("id"),
            eligible_pairs_subquery.c.parallel_count,
            eligible_pairs_subquery.c.total_pair_count,
            func.row_number()
            .over(
                partition_by=(
                    relationship_source.c.from_entity_id,
                    relationship_source.c.to_entity_id,
                ),
                order_by=(
                    relationship_source.c.updated_at.desc().nulls_last(),
                    relationship_source.c.id.desc(),
                ),
            )
            .label("relationship_rank"),
        )
        .join(
            eligible_pairs_subquery,
            and_(
                relationship_source.c.from_entity_id == eligible_pairs_subquery.c.from_entity_id,
                relationship_source.c.to_entity_id == eligible_pairs_subquery.c.to_entity_id,
            ),
        )
        .where(*rel_filters)
        .subquery()
    )
    relationship_rows = session.execute(
        core_select(
            relationship_source.c.id,
            relationship_source.c.from_entity_id,
            relationship_source.c.to_entity_id,
            relationship_source.c.relationship_type,
            relationship_source.c.properties,
            ranked_relationships.c.parallel_count,
            ranked_relationships.c.total_pair_count,
        )
        .join(ranked_relationships, relationship_source.c.id == ranked_relationships.c.id)
        .where(ranked_relationships.c.relationship_rank == 1),
        relationship_params,
    ).all()
    relationship_items = [
        (
            row.id,
            row.from_entity_id,
            row.to_entity_id,
            row.relationship_type,
            row.properties if include_relationship_metadata else {},
            int(row.parallel_count or 1),
        )
        for row in relationship_rows
    ]
    total_pair_count = int(relationship_rows[0].total_pair_count or 0) if relationship_rows else 0
    relationship_metadata = {}
    if include_relationship_metadata:
        records = relationships_by_id(
            session,
            [row.id for row in relationship_rows],
            project_id=project_id,
            tenant_id=project.tenant_id,
        )
        relationship_metadata = relationship_graph_metadata_lookup(session, list(records.values()))
    G.graph["relationship_pair_count"] = total_pair_count
    G.graph["relationship_pair_cap"] = edge_pair_cap
    G.graph["relationship_pairs_truncated"] = (
        edge_pair_cap is not None and total_pair_count > edge_pair_cap
    )
    for (
        rel_id,
        from_entity_id,
        to_entity_id,
        relationship_type,
        properties,
        parallel_count,
    ) in relationship_items:
        src = str(from_entity_id)
        tgt = str(to_entity_id)
        if member_to_canonical:
            mapped_source = member_to_canonical.get(from_entity_id, from_entity_id)
            mapped_target = member_to_canonical.get(to_entity_id, to_entity_id)
            if mapped_source == mapped_target:
                continue
            src = str(mapped_source)
            tgt = str(mapped_target)
        if src in entity_ids and tgt in entity_ids:
            metadata = dict(relationship_metadata.get(str(rel_id), {}))
            evidence_count = metadata.get("evidence_count")
            try:
                evidence_count_int = int(evidence_count or 0)
            except (TypeError, ValueError):
                evidence_count_int = 0
            metadata["parallel_relationship_count"] = parallel_count
            metadata["evidence_count"] = max(evidence_count_int, parallel_count)
            G.add_edge(
                src,
                tgt,
                id=str(rel_id),
                relationship_type=relationship_type,
                properties=properties,
                **metadata,
            )

    return G, entity_lookup


def _profile_lookup(
    session: Session,
    entity_ids: list[uuid.UUID],
) -> dict[uuid.UUID, EntityProfile]:
    if not entity_ids:
        return {}
    rows = session.exec(
        select(EntityProfile).where(col(EntityProfile.entity_id).in_(entity_ids))
    ).all()
    return {row.entity_id: row for row in rows}
