"""Serve every graph signature counter from an index instead of the heap.

Revision ID: 0543
Revises: 0542
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0543"
down_revision = "0542"
branch_labels = None
depends_on = None

# ``network_graph_signature`` counts rows and takes ``max(updated_at)`` per
# project for each of these tables at the start of every network graph
# projection run. None of them could answer that from an index: no index
# carried ``updated_at`` alongside the counter's full ``(project_id,
# tenant_id)`` scope, so the aggregate visited the heap for every project row
# and the planner preferred to scan. ``(project_id, tenant_id, updated_at)`` is
# the counter's exact scope plus its aggregate column, so the aggregate becomes
# an index-only scan over just this project's entries.
#
# ``entity_resolution_decisions`` is deliberately absent: its counter was
# already an index-only scan of ``ix_entity_resolution_decision_recency``
# (tenant_id, project_id, updated_at, id), so a dedicated index would add a
# seventeenth tree to that table to save a few milliseconds.
_COLUMNS = ["project_id", "tenant_id", "updated_at"]
_INDEXES = (
    ("ix_oec_graph_signature_freshness", "ontology_entity_contributions"),
    ("ix_edc_graph_signature_freshness", "entity_document_contributions"),
    ("ix_orc_graph_signature_freshness", "ontology_relationship_contributions"),
)
# The claim counter carries ``revoked_at IS NULL``, so its index carries the
# same predicate: a revoked claim can never satisfy the counter and does not
# belong in the tree.
_CLAIM_INDEX = "ix_eic_graph_signature_freshness"
_CLAIM_PREDICATE = sa.text("revoked_at IS NULL")

# Superseded by ix_orc_graph_signature_freshness. Migration 0272 built this for
# this same counter, but without ``tenant_id`` the counter's tenant predicate
# still needed the heap, so it never became index-only and no other reader
# filters this table on ``updated_at``.
_SUPERSEDED_INDEX = "ix_ontology_relationship_contrib_project_updated"
_SUPERSEDED_TABLE = "ontology_relationship_contributions"
_SUPERSEDED_COLUMNS = ["project_id", "updated_at"]


def upgrade() -> None:
    for name, table in _INDEXES:
        ensure_index_concurrently(
            op,
            index_name=name,
            table_name=table,
            columns=list(_COLUMNS),
            expected_fragments=(
                f".{table} using btree ",
                "(project_id, tenant_id, updated_at)",
            ),
            unexpected_fragments=("unique index", " where "),
        )
    ensure_index_concurrently(
        op,
        index_name=_CLAIM_INDEX,
        table_name="entity_identifier_claims",
        columns=list(_COLUMNS),
        where=_CLAIM_PREDICATE,
        expected_fragments=(
            ".entity_identifier_claims using btree ",
            "(project_id, tenant_id, updated_at)",
            "where (revoked_at is null)",
        ),
        unexpected_fragments=("unique index",),
    )
    drop_index_concurrently(op, _SUPERSEDED_INDEX)


def downgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_SUPERSEDED_INDEX,
        table_name=_SUPERSEDED_TABLE,
        columns=list(_SUPERSEDED_COLUMNS),
        expected_fragments=(
            f".{_SUPERSEDED_TABLE} using btree ",
            "(project_id, updated_at)",
        ),
        unexpected_fragments=("unique index", " where "),
    )
    drop_index_concurrently(op, _CLAIM_INDEX)
    for name, _table in reversed(_INDEXES):
        drop_index_concurrently(op, name)
