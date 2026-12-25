"""Stage existing current-viewer analytics for SQL without owner-derived layout."""

import uuid

from sqlalchemy import text

from backend.core.agent.pipeline_read_evidence import current_evidence
from backend.core.agent.project_sql_evidence import referenced_fields
from backend.core.agent.project_sql_relations import GRAPH_RELATIONS
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError

_METRICS = frozenset(
    {
        "degree",
        "pagerank",
        "betweenness",
        "community",
        "source_community",
        "target_community",
        "intra_community",
        "community_count",
    }
)
_LAYOUT = frozenset({"x", "y", "lod_rank"})


def uses_metrics(sql, refs):
    fields = referenced_fields(
        sql,
        {
            name: [
                item["name"]
                for item in GRAPH_RELATIONS[name]["columns"]
                if item["name"] in _METRICS
            ]
            for name in refs
            if name in GRAPH_RELATIONS
        },
    )
    return any(
        values is None or values & {"column:" + name for name in _METRICS}
        for values in fields.values()
    )


def layout_requested(sql):
    from sqlparse.tokens import Literal, Name

    from backend.core.transforms.sql.parse_limits import parse

    return any(
        (token.ttype in Name or token.ttype is Literal.String.Symbol)
        and token.value.strip('"').casefold() in _LAYOUT
        for statement in parse(sql)
        for token in statement.flatten()
    )


def _checkpoint(session):
    state = current_evidence()
    if state is None:
        return
    from backend.models.pipelines import ManagedPipelineRunNode

    node = session.get(ManagedPipelineRunNode, state.node.id, populate_existing=True)
    if node is None or node.status != "running":
        raise ManagedPipelineValidationError("The pipeline step stopped while preparing SQL inputs")


METRICS_WITHHELD_NOTE = (
    "Graph metrics (degree, pagerank, betweenness, community) are withheld: part of "
    "this graph is unavailable to the agent, and the metrics are computed over the "
    "whole graph you can analyse, so they would reveal it."
)


def agent_hides_topology(session, projection) -> bool:
    """Whether any projected node or edge is withheld from this person's agent.

    Viewer analysis admits topology for the ``aggregate`` operation and cannot
    also apply the ``agent`` operation, so a withheld node would still shape
    its visible neighbours' metrics.
    """
    from backend.core.agent.agent_disclosure import AGENT_OPERATION
    from backend.modules.assets.types import AssetKind
    from backend.modules.permissions.data_access.record_admission import required_operations

    operations = list(required_operations(AGENT_OPERATION))
    probes = (
        (
            AssetKind.ENTITY,
            "SELECT entity_id FROM network_graph_projection_nodes WHERE projection_id=:projection",
        ),
        (
            AssetKind.RELATIONSHIP,
            "SELECT relationship_id FROM network_graph_projection_edges "
            "WHERE projection_id=:projection AND relationship_id IS NOT NULL",
        ),
    )
    return any(
        session.execute(
            text(
                "SELECT EXISTS(SELECT 1 FROM unnest(CAST(:operations AS text[])) AS operation, "
                "LATERAL lodge_denied_access_operations(:project, :kind, "
                f"ARRAY({candidates}), operation) AS denied "
                "WHERE denied.property_name = '')"
            ),
            {
                "operations": operations,
                "project": projection.project_id,
                "kind": kind.value,
                "projection": projection.id,
            },
        ).scalar_one()
        for kind, candidates in probes
    )


def stage_metrics(session, projection) -> bool:
    """Stage per-node metrics for the graph views; ``False`` when withheld.

    Withheld metrics stage one row per projected node with every metric NULL,
    so the views keep their rows and columns.
    """
    from backend.core.network.projections.viewer_analysis_authority import read_analysis
    from backend.core.network.projections.viewer_requests import request_viewer_analysis

    session.execute(
        text("DROP VIEW IF EXISTS pg_temp.graph_projection,pg_temp.graph_edges,pg_temp.graph_nodes")
    )
    session.execute(text("DROP TABLE IF EXISTS pg_temp.agent_sql_metrics"))
    session.execute(
        text(
            "CREATE TEMP TABLE agent_sql_metrics(entity_id uuid PRIMARY KEY, "
            "degree bigint,pagerank double precision,"
            "betweenness double precision,community bigint) "
            "ON COMMIT DROP"
        )
    )
    if agent_hides_topology(session, projection):
        session.execute(
            text(
                "INSERT INTO pg_temp.agent_sql_metrics(entity_id) SELECT entity_id "
                "FROM network_graph_projection_nodes WHERE projection_id=:projection"
            ),
            {"projection": projection.id},
        )
        return False
    analysis = request_viewer_analysis(session, projection, "aggregate", entity_ids=())

    def insert(metrics):
        if metrics:
            session.execute(
                text(
                    "INSERT INTO pg_temp.agent_sql_metrics "
                    "(entity_id,degree,pagerank,betweenness,community) "
                    "VALUES(:entity_id,:degree,:pagerank,:betweenness,:community)"
                ),
                [
                    {
                        "entity_id": uuid.UUID(str(key)),
                        **{
                            name: value[name]
                            for name in ("degree", "pagerank", "betweenness", "community")
                        },
                    }
                    for key, value in metrics.items()
                ],
            )

    if analysis.request_id is None:
        insert(analysis.metrics)
    else:
        last = None
        while True:
            _checkpoint(session)
            identities = list(
                session.scalars(
                    text(
                        "SELECT entity_id FROM network_graph_projection_nodes "
                        "WHERE projection_id=:projection "
                        "AND (CAST(:last AS uuid) IS NULL OR entity_id>:last) "
                        "ORDER BY entity_id LIMIT 5000"
                    ),
                    {"projection": projection.id, "last": last},
                )
            )
            if not identities:
                break
            result = read_analysis(session, analysis.request_id, identities)
            if result is None:
                raise ManagedPipelineValidationError(
                    "The SQL graph analysis changed. Retry its preparation."
                )
            rows = {str(row["entity_id"]): row for row in result["metrics"]}
            if set(rows) != {str(identity) for identity in identities}:
                raise ManagedPipelineValidationError(
                    "The complete SQL graph analysis is unavailable"
                )
            insert(rows)
            last = identities[-1]
        if read_analysis(session, analysis.request_id, []) is None:
            raise ManagedPipelineValidationError(
                "The SQL graph analysis changed. Retry its preparation."
            )
    _checkpoint(session)
    return True
