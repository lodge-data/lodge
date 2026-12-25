"""ProjectSqlViews helpers for identity-bound project SQL."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text

from backend.core.agent.agent_disclosure import AGENT_OPERATION
from backend.core.agent.project_sql_relations import (
    ENTITY_RELATIONS,
    _branch_visibility_sql,
)
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.record_admission import required_operations

#: NULL when graph metrics are withheld (every staged community is NULL).
COMMUNITY_COUNT_SQL = (
    "SELECT CASE WHEN count(*) > count(community) THEN NULL "
    "ELSE count(DISTINCT community) END FROM pg_temp.graph_nodes"
)

_OPERATION_NAMES = frozenset({"read", "write", "export", "embed", "agent", "aggregate"})


def _agent_denials_sql(project_id: str, kind: AssetKind, candidate_ids_sql: str) -> str:
    """One row per refused target: ``whole`` when the agent may not use it, and
    the field names (``fields``) whose values it may not disclose.

    Every view row reaches a prompt, which is the ``agent`` operation, and
    row-level security only answers for reads. The receiver is evaluated when
    the view is queried, as that statement's principal, and once per statement
    because ``candidate_ids_sql`` does not reference the enclosing row. Without
    a principal it refuses every candidate.
    """
    operations = required_operations(AGENT_OPERATION)
    if not set(operations) <= _OPERATION_NAMES:
        raise ValueError(f"unsupported operations {operations!r}")
    listed = ",".join(f"'{operation}'" for operation in operations)
    return (
        "SELECT denied.target_id, bool_or(denied.property_name = '') AS whole, "
        "coalesce(array_agg(denied.property_name) "
        "FILTER (WHERE denied.property_name <> ''), '{}'::text[]) AS fields "
        f"FROM unnest(ARRAY[{listed}]::text[]) AS agent_operation, "
        f"LATERAL lodge_denied_access_operations('{project_id}'::uuid, '{kind.value}', "
        f"ARRAY({candidate_ids_sql}), agent_operation) AS denied "
        "GROUP BY denied.target_id"
    )


class ProjectSqlViews:
    _project_id: uuid.UUID

    def _create_graph_temp_views(
        self, session: Any, *, projection_id: uuid.UUID, metrics: bool = False
    ) -> None:
        pid = str(projection_id)
        entity_scope = _branch_visibility_sql("e", AssetKind.ENTITY.value)
        source_scope = _branch_visibility_sql("source", AssetKind.ENTITY.value)
        target_scope = _branch_visibility_sql("target", AssetKind.ENTITY.value)
        node_metrics = (
            ",".join(
                f"metrics.{name}" for name in ("degree", "pagerank", "betweenness", "community")
            )
            + ","
            if metrics
            else ""
        )
        node_join = (
            "JOIN pg_temp.agent_sql_metrics metrics ON metrics.entity_id=pn.entity_id"
            if metrics
            else ""
        )
        edge_metrics = (
            (
                "source_metrics.community AS source_community,"
                "target_metrics.community AS target_community,"
                "(source_metrics.community=target_metrics.community) AS intra_community,"
            )
            if metrics
            else ""
        )
        edge_join = (
            (
                "JOIN pg_temp.agent_sql_metrics source_metrics "
                "ON source_metrics.entity_id=pe.from_entity_id "
                "JOIN pg_temp.agent_sql_metrics target_metrics "
                "ON target_metrics.entity_id=pe.to_entity_id"
            )
            if metrics
            else ""
        )
        communities = f"({COMMUNITY_COUNT_SQL}) AS community_count," if metrics else ""
        projection_entities = (
            "SELECT entity_id FROM network_graph_projection_nodes "
            f"WHERE projection_id='{pid}'::uuid"
        )
        entity_denials = _agent_denials_sql(
            str(self._project_id), AssetKind.ENTITY, projection_entities
        )
        relationship_denials = _agent_denials_sql(
            str(self._project_id),
            AssetKind.RELATIONSHIP,
            "SELECT relationship_id FROM network_graph_projection_edges "
            f"WHERE projection_id='{pid}'::uuid AND relationship_id IS NOT NULL",
        )
        projection_denials = _agent_denials_sql(
            str(self._project_id), AssetKind.NETWORK_GRAPH_PROJECTION, f"SELECT '{pid}'::uuid"
        )
        session.execute(text("DROP VIEW IF EXISTS pg_temp.graph_projection"))
        session.execute(text("DROP VIEW IF EXISTS pg_temp.graph_edges"))
        session.execute(text("DROP VIEW IF EXISTS pg_temp.graph_nodes"))
        session.execute(
            text(
                f"""
                CREATE TEMP VIEW graph_nodes AS
                WITH agent_denied AS MATERIALIZED ({entity_denials}),
                     projection_denied AS MATERIALIZED ({projection_denials})
                SELECT
                    pn.entity_id,
                    e.canonical_name AS label,
                    e.entity_type,
                    (e.properties::jsonb || coalesce((
                        SELECT jsonb_object_agg(p.property_name,p.value)
                        FROM entity_restricted_properties p WHERE p.entity_id=e.id
                            AND p.property_name<>'__lodge_context_summary__'
                    ),'{{}}'::jsonb)) - coalesce(denied.fields,'{{}}'::text[]) AS properties,
                    e.mention_count,
                    {node_metrics}
                    e.confidence,
                    e.review_status,
                    e.source_asset_kind,
                    e.source_asset_id
                FROM network_graph_projection_nodes pn
                JOIN entities e ON e.id = pn.entity_id
                {node_join}
                LEFT JOIN agent_denied denied ON denied.target_id = e.id
                WHERE pn.projection_id = '{pid}'::uuid
                  AND e.project_id = '{self._project_id}'::uuid
                  AND e.archived_at IS NULL
                  AND denied.whole IS NOT TRUE
                  AND NOT EXISTS (SELECT 1 FROM projection_denied WHERE projection_denied.whole)
                  {entity_scope}
                """
            )
        )
        session.execute(
            text(
                f"""
                CREATE TEMP VIEW graph_edges AS
                WITH entity_denied AS MATERIALIZED ({entity_denials}),
                     relationship_denied AS MATERIALIZED ({relationship_denials}),
                     projection_denied AS MATERIALIZED ({projection_denials})
                SELECT
                    pe.relationship_id,
                    pe.from_entity_id,
                    pe.to_entity_id,
                    pe.from_entity_id AS source_id,
                    pe.to_entity_id AS target_id,
                    source.canonical_name AS from_label,
                    target.canonical_name AS to_label,
                    source.canonical_name AS source_label,
                    target.canonical_name AS target_label,
                    source.entity_type AS from_entity_type,
                    target.entity_type AS to_entity_type,
                    source.entity_type AS source_entity_type,
                    target.entity_type AS target_entity_type,
                    pe.relationship_type,
                    pe.relationship_type AS edge_type,
                    {edge_metrics}
                    rel.confidence,
                    rel.review_status,
                    rel.source_asset_kind,
                    rel.source_asset_id
                FROM network_graph_projection_edges pe
                JOIN entities source ON source.id = pe.from_entity_id
                JOIN entities target ON target.id = pe.to_entity_id
                LEFT JOIN entity_relationships rel ON rel.id = pe.relationship_id
                {edge_join}
                LEFT JOIN relationship_denied rel_denied
                    ON rel_denied.target_id = pe.relationship_id
                LEFT JOIN entity_denied source_denied ON source_denied.target_id = source.id
                LEFT JOIN entity_denied target_denied ON target_denied.target_id = target.id
                WHERE pe.projection_id = '{pid}'::uuid
                  AND source.project_id = '{self._project_id}'::uuid
                  AND target.project_id = '{self._project_id}'::uuid
                  AND source.archived_at IS NULL
                  AND target.archived_at IS NULL
                  AND rel_denied.whole IS NOT TRUE
                  AND source_denied.whole IS NOT TRUE
                  AND target_denied.whole IS NOT TRUE
                  AND NOT EXISTS (SELECT 1 FROM projection_denied WHERE projection_denied.whole)
                  {source_scope}
                  {target_scope}
                """
            )
        )

        session.execute(
            text(
                f"""
                CREATE TEMP VIEW graph_projection AS
                WITH projection_denied AS MATERIALIZED ({projection_denials})
                SELECT
                    id AS projection_id,
                    project_id,
                    graph_signature,
                    layout_algorithm,
                    (SELECT count(*) FROM pg_temp.graph_nodes) AS node_count,
                    (SELECT count(*) FROM pg_temp.graph_edges) AS edge_count,
                    {communities}
                    created_at,
                    updated_at
                FROM network_graph_projections
                WHERE id = '{pid}'::uuid
                  AND NOT EXISTS (SELECT 1 FROM projection_denied WHERE projection_denied.whole)
                """
            )
        )

    @staticmethod
    def _drop_entity_temp_views(session: Any) -> None:
        """Drop the ontology temp views.

        ``ontology_object_states`` and ``ontology_operation_runs`` share a name
        with the table they read, and pg_temp precedes public in search_path,
        so these must not outlive the query that needs them.
        """
        for relation in ENTITY_RELATIONS:
            session.execute(text(f"DROP VIEW IF EXISTS pg_temp.{relation}"))

    def _create_entity_temp_views(self, session: Any) -> None:
        """Temp views over the live entity tables, project-scoped, no projection.

        Unlike graph_nodes/graph_edges these do not read the network projection,
        so they surface every live entity/relationship regardless of stratum --
        the only surface for operational facts, which the projection excludes.
        ``stratum`` is joined from the type registry so the agent can filter by
        it. Project-id is a validated UUID interpolated the same way as the graph
        views (the user SQL itself is parsed and relation-allowlisted upstream).
        """
        pid = str(self._project_id)
        entity_scope = _branch_visibility_sql("e", AssetKind.ENTITY.value)
        rel_scope = _branch_visibility_sql("r", AssetKind.RELATIONSHIP.value)
        source_scope = _branch_visibility_sql("source", AssetKind.ENTITY.value)
        target_scope = _branch_visibility_sql("target", AssetKind.ENTITY.value)
        entity_denials = _agent_denials_sql(
            pid, AssetKind.ENTITY, f"SELECT id FROM entities WHERE project_id='{pid}'::uuid"
        )
        relationship_denials = _agent_denials_sql(
            pid,
            AssetKind.RELATIONSHIP,
            f"SELECT id FROM entity_relationships WHERE project_id='{pid}'::uuid",
        )
        target_denials = _agent_denials_sql(
            pid,
            AssetKind.ENTITY,
            "SELECT target_entity_id FROM public.ontology_operation_runs "
            f"WHERE project_id='{pid}'::uuid AND target_entity_id IS NOT NULL",
        )
        run_denials = _agent_denials_sql(
            pid,
            AssetKind.ONTOLOGY_OPERATION,
            f"SELECT id FROM public.ontology_operation_runs WHERE project_id='{pid}'::uuid",
        )
        self._drop_entity_temp_views(session)
        session.execute(
            text(
                f"""
                CREATE TEMP VIEW ontology_entities AS
                WITH agent_denied AS MATERIALIZED ({entity_denials})
                SELECT
                    e.id AS entity_id,
                    e.canonical_name AS label,
                    e.entity_type,
                    etd.stratum,
                    (e.properties::jsonb || coalesce((
                        SELECT jsonb_object_agg(p.property_name,p.value)
                        FROM entity_restricted_properties p WHERE p.entity_id=e.id
                            AND p.property_name<>'__lodge_context_summary__'
                    ),'{{}}'::jsonb)) - coalesce(denied.fields,'{{}}'::text[]) AS properties,
                    e.mention_count,
                    e.confidence,
                    e.review_status,
                    e.project_branch_id,
                    e.created_at,
                    e.updated_at
                FROM entities e
                LEFT JOIN entity_type_definitions etd
                    ON etd.project_id = e.project_id AND etd.name = e.entity_type
                LEFT JOIN agent_denied denied ON denied.target_id = e.id
                WHERE e.project_id = '{pid}'::uuid
                  AND e.archived_at IS NULL
                  AND denied.whole IS NOT TRUE
                  {entity_scope}
                """
            )
        )
        session.execute(
            text(
                f"""
                CREATE TEMP VIEW ontology_relationships AS
                WITH entity_denied AS MATERIALIZED ({entity_denials}),
                     relationship_denied AS MATERIALIZED ({relationship_denials})
                SELECT
                    r.id AS relationship_id,
                    r.from_entity_id,
                    r.to_entity_id,
                    source.canonical_name AS from_label,
                    target.canonical_name AS to_label,
                    source.entity_type AS from_entity_type,
                    target.entity_type AS to_entity_type,
                    r.relationship_type,
                    (r.properties::jsonb || coalesce((
                        SELECT jsonb_object_agg(p.property_name,p.value)
                        FROM entity_restricted_properties p WHERE p.relationship_id=r.id
                    ),'{{}}'::jsonb)) - coalesce(rel_denied.fields,'{{}}'::text[]) AS properties,
                    r.confidence,
                    r.review_status,
                    r.valid_from,
                    r.valid_to,
                    r.project_branch_id,
                    r.created_at,
                    r.updated_at
                FROM entity_relationships r
                JOIN entities source ON source.id = r.from_entity_id
                JOIN entities target ON target.id = r.to_entity_id
                LEFT JOIN relationship_denied rel_denied ON rel_denied.target_id = r.id
                LEFT JOIN entity_denied source_denied ON source_denied.target_id = source.id
                LEFT JOIN entity_denied target_denied ON target_denied.target_id = target.id
                WHERE r.project_id = '{pid}'::uuid
                  AND source.project_id = '{pid}'::uuid
                  AND target.project_id = '{pid}'::uuid
                  AND source.archived_at IS NULL
                  AND target.archived_at IS NULL
                  -- The agent may use neither the edge nor an endpoint whose
                  -- label it would disclose.
                  AND rel_denied.whole IS NOT TRUE
                  AND source_denied.whole IS NOT TRUE
                  AND target_denied.whole IS NOT TRUE
                  {rel_scope}
                  -- Both endpoints too: an edge whose source or target the
                  -- writer cannot see would surface a label from a row that,
                  -- to every write tool, does not exist.
                  {source_scope}
                  {target_scope}
                """
            )
        )
        session.execute(
            text(
                f"""
                CREATE TEMP VIEW ontology_object_states AS
                WITH agent_denied AS MATERIALIZED ({entity_denials})
                SELECT
                    s.entity_id,
                    e.canonical_name AS label,
                    s.entity_type,
                    s.state,
                    s.state_context,
                    s.updated_by_operation_run_id,
                    s.project_branch_id,
                    s.created_at,
                    s.updated_at
                -- Schema-qualified: the temp view shares its name with the
                -- source table, and pg_temp precedes public in search_path.
                FROM public.ontology_object_states s
                JOIN public.entities e ON e.id = s.entity_id
                LEFT JOIN agent_denied denied ON denied.target_id = e.id
                WHERE s.project_id = '{pid}'::uuid
                  AND e.project_id = '{pid}'::uuid
                  AND e.archived_at IS NULL
                  AND denied.whole IS NOT TRUE
                  {entity_scope}
                  {_branch_visibility_sql("s", "ontology_object_state")}
                """
            )
        )
        session.execute(
            text(
                f"""
                CREATE TEMP VIEW ontology_operation_runs AS
                WITH run_denied AS MATERIALIZED ({run_denials}),
                     target_denied AS MATERIALIZED ({target_denials})
                SELECT
                    r.id AS operation_run_id,
                    r.operation_type_id,
                    otd.name AS operation_type_name,
                    r.status,
                    r.target_entity_id,
                    -- The run stays listed so it can still be cancelled, but
                    -- a target the agent may not use keeps its label hidden.
                    CASE WHEN target_denied.whole THEN NULL
                         ELSE e.canonical_name END AS target_label,
                    r.target_entity_ids,
                    r.parameters,
                    r.result,
                    r.error,
                    r.proposed_by_kind,
                    r.approved_at,
                    r.executed_at,
                    r.managed_pipeline_run_id,
                    r.project_branch_id,
                    r.created_at,
                    r.updated_at
                -- Schema-qualified for the same reason as the view above.
                FROM public.ontology_operation_runs r
                -- Both joins are project-scoped as well as keyed, matching the
                -- other views here. A run should never reference a type or
                -- entity from another project, but nothing in the schema
                -- enforces that, and an unscoped join would surface the other
                -- project's name/label if one ever did. Scoping in the ON
                -- clause keeps LEFT semantics: the run row still appears, with
                -- the joined columns NULL.
                LEFT JOIN public.ontology_operation_type_definitions otd
                    ON otd.id = r.operation_type_id
                    AND otd.project_id = r.project_id
                -- LEFT: a run whose target was archived must stay visible, or
                -- the stale run it represents becomes uncancellable again.
                LEFT JOIN public.entities e
                    ON e.id = r.target_entity_id
                    AND e.project_id = r.project_id
                    {entity_scope}
                LEFT JOIN target_denied ON target_denied.target_id = e.id
                LEFT JOIN run_denied ON run_denied.target_id = r.id
                WHERE r.project_id = '{pid}'::uuid
                  AND run_denied.whole IS NOT TRUE
                  {_branch_visibility_sql("r", AssetKind.ONTOLOGY_OPERATION.value)}
                """
            )
        )
