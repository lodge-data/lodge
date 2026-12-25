"""SQL fragments for relationships whose endpoints belong to another project.

A relationship type declares the project that owns each side's entity type
(``from_type_project_id`` / ``to_type_project_id``). Existing edges also keep
their endpoint owners, so removing a type cannot hide previously stored links.

An edge another project stores into this one (an inbound link) belongs to
the record it points at too: a record's own reads include it, so a link
written in project B to a record of A shows on that record in A. Its other
endpoint is then a foreign endpoint like any other.

An endpoint of another project is read the way its owner would read it on
Main (rule 3). Its canonical identity comes from the owner's persisted
effective memberships (rule 6), so a merge in the owner is followed by the
next read here. An endpoint the owner deleted keeps its edge: the entity row
stays, archived, with a tombstone that says why.

The fragments bind ``:project_id`` and are written for the statements of
``revision_relationship_candidates.canonical_relationship_ctes_sql``.
"""

from __future__ import annotations

#: The stamp naming the project of an edge's endpoint when it is not the edge's own.
ENDPOINT_PROJECT_COLUMNS = {
    "from_entity_id": "from_entity_project_id",
    "to_entity_id": "to_entity_project_id",
}


def _linking_projects_sql(stamp: str) -> str:
    """The projects storing an edge whose ``stamp`` side is in this project.

    A skip scan of the ``(stamp, project_id)`` partial index: each step seeks
    the next linking project, so the cost follows the number of linking
    projects rather than the number of their links into this one.
    """

    def next_after(bound: str) -> str:
        return f"""(SELECT edge.project_id FROM entity_relationships edge
                    WHERE edge.{stamp} = :project_id{bound}
                    ORDER BY edge.project_id LIMIT 1)"""

    return f"""SELECT linking.project_id FROM (
                    WITH RECURSIVE linking(project_id) AS (
                        SELECT {next_after("")}
                        UNION ALL
                        SELECT {next_after(" AND edge.project_id > linking.project_id")}
                        FROM linking WHERE linking.project_id IS NOT NULL
                    )
                    SELECT project_id FROM linking WHERE project_id IS NOT NULL
                ) linking"""


_INBOUND_LINK_EXISTS = "".join(
    f"""
                OR EXISTS (
                    SELECT 1 FROM entity_relationships edge
                    WHERE edge.{stamp} = :project_id
                )"""
    for stamp in ENDPOINT_PROJECT_COLUMNS.values()
)
_LINKING_PROJECTS = "".join(
    f"""UNION
                {_linking_projects_sql(stamp)}
                """
    for stamp in ENDPOINT_PROJECT_COLUMNS.values()
)

#: Whether the reading project links across projects at all: a stored edge with
#: a foreign endpoint, an edge of another project into it (partial-index probes)
#: or a type declaring a foreign side. A project that does not is read exactly
#: as before, without the arms below.
_LINKS_ACROSS_PROJECTS = f"""(
                EXISTS (
                    SELECT 1 FROM entity_relationships edge
                    WHERE edge.project_id = :project_id
                      AND (edge.from_entity_project_id IS NOT NULL
                           OR edge.to_entity_project_id IS NOT NULL)
                ){_INBOUND_LINK_EXISTS}
                OR EXISTS (
                    SELECT 1 FROM relationship_type_definitions declared
                    WHERE declared.project_id = :project_id
                      AND (declared.from_type_project_id IS NOT NULL
                           OR declared.to_type_project_id IS NOT NULL)
                )
            )"""

#: The foreign projects declared by the reading project's types or links, and
#: the projects whose edges point into it.
FOREIGN_PROJECTS_CTE = f"""foreign_projects AS MATERIALIZED (
            SELECT linked.project_id FROM (
                SELECT declared.from_type_project_id AS project_id
                FROM relationship_type_definitions declared
                WHERE declared.project_id = :project_id
                  AND declared.from_type_project_id IS NOT NULL
                UNION
                SELECT declared.to_type_project_id
                FROM relationship_type_definitions declared
                WHERE declared.project_id = :project_id
                  AND declared.to_type_project_id IS NOT NULL
                UNION
                SELECT edge.from_entity_project_id FROM entity_relationships edge
                WHERE edge.project_id = :project_id AND edge.from_entity_project_id IS NOT NULL
                UNION
                SELECT edge.to_entity_project_id FROM entity_relationships edge
                WHERE edge.project_id = :project_id AND edge.to_entity_project_id IS NOT NULL
                {_LINKING_PROJECTS}
            ) linked
            WHERE {_LINKS_ACROSS_PROJECTS}
        )"""


def in_linked_projects(column: str) -> str:
    """The writing project, compared first, or one of its foreign projects."""

    return (
        f"({column} = :project_id "
        f"OR {column} = ANY(ARRAY(SELECT project_id FROM foreign_projects)))"
    )


#: Each declared project's active revision on Main, when its memberships are
#: persisted (certified). An uncertified revision contributes no redirects.
FOREIGN_REVISIONS_CTE = """foreign_revisions AS MATERIALIZED (
            SELECT owner.active_entity_graph_revision_id AS revision_id
            FROM projects owner
            WHERE owner.id = ANY(ARRAY(SELECT project_id FROM foreign_projects))
              AND EXISTS (
                  SELECT 1 FROM entity_graph_effective_membership_completions completion
                  WHERE completion.revision_id = owner.active_entity_graph_revision_id
              )
        )"""


def foreign_canonical_join_sql(entity_sql: str, alias: str) -> str:
    """Join ``alias.canonical_entity_id``: the owner's survivor of a foreign endpoint, else NULL."""

    return f"""
        LEFT JOIN LATERAL (
            SELECT persisted.canonical_entity_id
            FROM entity_graph_effective_memberships persisted
            WHERE EXISTS (SELECT 1 FROM foreign_revisions)
              AND persisted.revision_id = ANY(ARRAY(SELECT revision_id FROM foreign_revisions))
              AND persisted.member_entity_id = {entity_sql}
              AND persisted.canonical_entity_id <> persisted.member_entity_id
            LIMIT 1
        ) {alias} ON TRUE"""


def live_or_tombstoned_foreign(entity_alias: str) -> str:
    """An endpoint is live, or it belongs to another project and was deleted with a tombstone."""

    return f"""(
                {entity_alias}.archived_at IS NULL
                OR ({entity_alias}.project_id <> :project_id AND EXISTS (
                    SELECT 1 FROM entity_tombstones gone WHERE gone.entity_id = {entity_alias}.id
                ))
              )"""


def same_project_endpoints_only(source_predicate: str, target_predicate: str) -> tuple[str, str]:
    """Keep cross-project edges out of a non-read operation until its gate covers them.

    The operation gate's denial probe lists the writing project's entities.
    An endpoint of another project is not in that list, so admitting it would
    skip its restrictions. Failing closed excludes the edge from the operation
    (an export, an embed, an aggregate) and keeps it in plain reads.
    """

    if source_predicate == "TRUE":
        return source_predicate, target_predicate
    return (
        f"({source_predicate} AND source_entity.project_id = :project_id)",
        f"({target_predicate} AND target_entity.project_id = :project_id)",
    )


#: A public read's foreign endpoints: the served app's live sources (bound as
#: ``:endpoint_source_projects`` from the request) that the database also answers
#: as approved for the stamped publication and that this project links to; then
#: the canonical endpoints there that the operation denies, probed in their own
#: project, once per statement. Follows ``canonical_relationships``.
SOURCE_ENDPOINT_DENIALS_CTES = """
        source_endpoint_projects AS MATERIALIZED (
            SELECT linked.project_id FROM foreign_projects linked
            WHERE linked.project_id = ANY(CAST(:endpoint_source_projects AS uuid[]))
              AND linked.project_id IN (
                  SELECT approved.project_id
                  FROM lodge_viewer_source_projects() AS approved(project_id)
              )
        ),
        source_endpoint_denials AS MATERIALIZED (
            SELECT denied.target_id
            FROM (
                SELECT endpoint.project_id, array_agg(DISTINCT endpoint.id) AS ids
                FROM (
                    SELECT canonical_from_entity_id AS id FROM canonical_relationships
                    UNION
                    SELECT canonical_to_entity_id FROM canonical_relationships
                ) candidate
                JOIN entities endpoint ON endpoint.id = candidate.id
                WHERE endpoint.project_id = ANY(
                    ARRAY(SELECT project_id FROM source_endpoint_projects)
                )
                GROUP BY endpoint.project_id
            ) source_project,
            unnest(CAST(:endpoint_operation_operations AS text[])) AS source_operation,
            LATERAL lodge_denied_access_operations(
                source_project.project_id, :endpoint_operation_kind, source_project.ids,
                source_operation
            ) AS denied
            WHERE denied.property_name = ''
        ),"""


def source_project_endpoints_only(source_predicate: str, target_predicate: str) -> tuple[str, str]:
    """A public read's gate: an endpoint of the app's project, or of a live source.

    The app's own endpoints keep ``*_predicate`` (its project's denial probe). An
    endpoint of another project is admitted only in a source of
    :data:`SOURCE_ENDPOINT_DENIALS_CTES` that does not deny it there; an edge
    touching any other project is excluded, as by :func:`same_project_endpoints_only`.
    """

    def admitted(alias: str, predicate: str) -> str:
        return (
            f"({predicate} AND ({alias}.project_id = :project_id OR ("
            f"{alias}.project_id = ANY(ARRAY(SELECT project_id FROM source_endpoint_projects)) "
            f"AND {alias}.id <> ALL(ARRAY(SELECT target_id FROM source_endpoint_denials))"
            f")))"
        )

    return admitted("source_entity", source_predicate), admitted("target_entity", target_predicate)


__all__ = [
    "ENDPOINT_PROJECT_COLUMNS",
    "FOREIGN_PROJECTS_CTE",
    "FOREIGN_REVISIONS_CTE",
    "SOURCE_ENDPOINT_DENIALS_CTES",
    "foreign_canonical_join_sql",
    "in_linked_projects",
    "live_or_tombstoned_foreign",
    "same_project_endpoints_only",
    "source_project_endpoints_only",
]
