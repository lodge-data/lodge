"""Geography as a second coordinate space on the network projection.

The projection already stores force-layout ``x``/``y`` per node. This adds
``geo_x``/``geo_y`` beside them: the same nodes, the same edges, a different
coordinate space, selected by a ``space`` token at read time. Nodes with no
placement keep ``geo_x IS NULL`` and are excluded from every geographic query
by predicate, so nothing is ever rendered at null island.

``geo_lod_rank`` is the geographic answer to a relational assumption. ``lod_rank``
is a GLOBAL degree rank, which samples a relational viewport fairly because the
force layout co-locates a bounding box with a community. Geographic density is
metro-clustered instead, so a global rank inside a Dallas or Huntsville box
returns the primes and hides the single-source small suppliers the readiness
question is about. The rank is recomputed per fixed geographic cell.

``network_graph_projection_edges.evidence_class`` separates model-inferred
edges from source-backed ones so the two can be drawn differently. On a
defense-industrial-base map, an LLM's guess at a supply link and a link with a
contract row behind it must not look the same.

Revision ID: 0404
Revises: 0403
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0406"
down_revision = "0405"
branch_labels = None
depends_on = None

_NODES = "network_graph_projection_nodes"
_EDGES = "network_graph_projection_edges"
_PROJECTIONS = "network_graph_projections"
_CONTRIBUTIONS = "ontology_relationship_contributions"

# The corroboration probe below filters on polarity and projector_id, once per
# relationship on every materialization. The existing index keys
# (project_id, tenant_id, status, relationship_id) and INCLUDEs only the two
# locators, so today every candidate row needs a heap fetch. Widening the
# INCLUDE makes the probe index-only. Kept in lockstep with the Index in
# backend/models/knowledge/ontology_relationship_contributions.py.
_CONTRIB_EVIDENCE_INDEX = "ix_rel_contrib_project_tenant_status_rel"
_CONTRIB_EVIDENCE_KEYS = ["project_id", "tenant_id", "status", "relationship_id"]
_CONTRIB_EVIDENCE_INCLUDE_OLD = ["evidence_locator", "source_locator"]
_CONTRIB_EVIDENCE_INCLUDE_NEW = [
    "evidence_locator",
    "source_locator",
    "polarity",
    "projector_id",
]

# Bound on the rows ONE UPDATE statement touches. It is not lock relief: the
# whole backfill runs inside the migration's single transaction, so every row
# lock it takes is held until that transaction commits, and committing per
# batch here would break alembic's transactional DDL (a failure mid-backfill
# could no longer roll the schema change back with it). What the bound buys is
# bounded memory and WAL per statement on a project with tens of millions of
# edges, and a loop that makes observable progress instead of one statement
# that either finishes or does not.
_BATCH_SIZE = 50_000

def _backfill_batch_sql() -> str:
    """The backfill statement, built from THE rule rather than a copy of it.

    ``MODEL_INFERRED_PREDICATE_SQL`` is imported instead of transcribed. The
    backfill and a fresh materialization must classify the same rows the same
    way, and two copies of a fifteen-line predicate agree only until someone
    edits one of them -- at which point the fleet holds old edges and new edges
    classified by different rules and nothing fails.

    Imported inside the function, which is the repo's pattern for a migration
    that needs application code (see ``0076_audit_hash_chain`` and
    ``0046_backfill_pipeline_audit``): the module still imports with nothing
    but alembic and sqlalchemy available, and the backend package is only
    required at the moment the backfill actually runs.
    """

    from backend.core.network.projections.evidence import MODEL_INFERRED_PREDICATE_SQL

    return f"""
        WITH batch AS (
            SELECT e.id
              FROM {_EDGES} e
              JOIN entity_relationships rel ON rel.id = e.relationship_id
             WHERE e.projection_id = :projection_id
               AND e.evidence_class = 1
               AND {MODEL_INFERRED_PREDICATE_SQL}
             LIMIT :batch_size
        )
        UPDATE {_EDGES} e
           SET evidence_class = 0
          FROM batch
         WHERE e.id = batch.id
    """


def _backfill_evidence_class(connection: sa.engine.Connection) -> None:
    batch_sql = _backfill_batch_sql()
    projections = connection.execute(
        sa.text(f"SELECT id, project_id, tenant_id FROM {_PROJECTIONS} ORDER BY id")
    ).all()
    for projection_id, project_id, tenant_id in projections:
        while True:
            result = connection.execute(
                sa.text(batch_sql),
                {
                    "projection_id": projection_id,
                    "project_id": project_id,
                    "tenant_id": tenant_id,
                    "batch_size": _BATCH_SIZE,
                },
            )
            # The batch CTE only selects rows still at 1, and the UPDATE moves
            # them to 0, so this terminates.
            if result.rowcount < _BATCH_SIZE:
                break


def upgrade() -> None:
    op.add_column(_NODES, sa.Column("geo_x", sa.Float(), nullable=True))
    op.add_column(_NODES, sa.Column("geo_y", sa.Float(), nullable=True))
    op.add_column(_NODES, sa.Column("geo_lod_rank", sa.Integer(), nullable=True))
    # Mirrors ix_network_graph_projection_nodes_projection_spatial exactly, so
    # the node-first geographic window has no new query shape. Partial: in a
    # project where only facilities carry a binding, most nodes are unplaced.
    op.create_index(
        "ix_network_graph_projection_nodes_projection_geo",
        _NODES,
        ["projection_id", "geo_x", "geo_y"],
        postgresql_where=sa.text("geo_x IS NOT NULL"),
    )
    op.create_index(
        "ix_network_graph_projection_nodes_projection_geo_rank",
        _NODES,
        ["projection_id", "geo_lod_rank"],
        postgresql_where=sa.text("geo_x IS NOT NULL"),
    )

    # Placement freshness is its own gate with its own inputs: a corrected
    # latitude must invalidate the map without forcing a full force-layout
    # re-materialization, and unrelated entity churn must not re-run placement.
    op.add_column(_PROJECTIONS, sa.Column("geo_placement_signature", sa.Text(), nullable=True))
    op.add_column(
        _PROJECTIONS,
        sa.Column("geo_placement_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        _PROJECTIONS,
        sa.Column("geo_node_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        _PROJECTIONS,
        sa.Column("geo_unplaceable_count", sa.Integer(), nullable=False, server_default="0"),
    )

    # server_default on the column, not only on the model: the projection
    # materializer writes edges through COPY, which bypasses ORM defaults.
    op.add_column(
        _EDGES,
        sa.Column("evidence_class", sa.SmallInteger(), nullable=False, server_default="1"),
    )

    # Recreated before the backfill, so the backfill's own anti-EXISTS is the
    # first reader to benefit from the wider INCLUDE.
    op.drop_index(_CONTRIB_EVIDENCE_INDEX, table_name=_CONTRIBUTIONS)
    op.create_index(
        _CONTRIB_EVIDENCE_INDEX,
        _CONTRIBUTIONS,
        _CONTRIB_EVIDENCE_KEYS,
        postgresql_include=_CONTRIB_EVIDENCE_INCLUDE_NEW,
    )

    _backfill_evidence_class(op.get_bind())


def downgrade() -> None:
    op.drop_index(_CONTRIB_EVIDENCE_INDEX, table_name=_CONTRIBUTIONS)
    op.create_index(
        _CONTRIB_EVIDENCE_INDEX,
        _CONTRIBUTIONS,
        _CONTRIB_EVIDENCE_KEYS,
        postgresql_include=_CONTRIB_EVIDENCE_INCLUDE_OLD,
    )
    op.drop_column(_EDGES, "evidence_class")
    op.drop_column(_PROJECTIONS, "geo_unplaceable_count")
    op.drop_column(_PROJECTIONS, "geo_node_count")
    op.drop_column(_PROJECTIONS, "geo_placement_version")
    op.drop_column(_PROJECTIONS, "geo_placement_signature")
    op.drop_index("ix_network_graph_projection_nodes_projection_geo_rank", table_name=_NODES)
    op.drop_index("ix_network_graph_projection_nodes_projection_geo", table_name=_NODES)
    op.drop_column(_NODES, "geo_lod_rank")
    op.drop_column(_NODES, "geo_y")
    op.drop_column(_NODES, "geo_x")
