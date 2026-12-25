"""Reseed asset edge type vocabulary.

Revision ID: 0292
Revises: 0291
Create Date: 2026-06-08
"""

from __future__ import annotations

import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0292"
down_revision: Union[str, None] = "0291"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_EDGE_TYPES: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "0e2c8a44-5d23-5f5b-9b6d-3b1f0e90a8e7",
        "derived_from",
        "Derived from",
        "Downstream asset was computed from the upstream asset.",
        "system",
    ),
    (
        "c1a3a17b-6c8d-5e4a-9a2c-7d5f1c4b8a2d",
        "publishes",
        "Publishes",
        "Upstream source was published into the downstream artifact.",
        "system",
    ),
    (
        "f7e1b4c2-3d9a-5e6f-8b0a-1c2d3e4f5a6b",
        "edited_from",
        "Edited from",
        "Downstream asset was created from the upstream by user or agent edit.",
        "system",
    ),
    (
        "a8b7c6d5-e4f3-5a2b-9c1d-0e9f8a7b6c5d",
        "deidentified_from",
        "Deidentified from",
        "Downstream document is a redacted or deidentified copy of the upstream document.",
        "system",
    ),
    (
        "5b4a3c2d-1e0f-5a9b-8c7d-6e5f4a3b2c1d",
        "produces",
        "Produces",
        "Upstream asset produced the downstream as a structured output.",
        "system",
    ),
    (
        "1d8c7a4b-3e6f-5a2c-9d1b-8c7e6f5a4b3c",
        "consumed_by",
        "Consumed by",
        "Upstream asset is an input to the downstream transform.",
        "system",
    ),
    (
        "8ef3e1b2-0a9c-5193-04a8-f34efd0b1c2a",
        "placed_on",
        "Placed on",
        "Upstream asset is pinned onto the downstream workspace.",
        "system",
    ),
    (
        "0e2efb72-9d53-5d3b-9a56-c0e87710c6d6",
        "agent_action",
        "Agent action",
        "Agent conversation or tool call mutated or configured the downstream asset.",
        "system",
    ),
    (
        "d7f8a2cd-67a8-52a3-8f7b-8f63d5742cf4",
        "generated_from",
        "Generated from",
        "Downstream content or data region was generated directly from an agent conversation.",
        "system",
    ),
    (
        "2e9d8b5c-4f7a-5b3d-ae2c-9d8e7f6a5b4c",
        "cites",
        "Cites",
        "Generic citation from downstream to upstream.",
        "citation",
    ),
    (
        "3fae9c6d-5a8b-5c4e-bf3d-aef9a8b7c6d5",
        "quotes_from",
        "Quotes from",
        "Downstream contains a verbatim quote from the upstream.",
        "citation",
    ),
    (
        "4abfad7e-6b9c-5d5f-c04e-bf0ab9c8d7e6",
        "summarizes",
        "Summarizes",
        "Downstream is a summary or paraphrase of the upstream.",
        "citation",
    ),
    (
        "5bc0be8f-7cad-5e60-d15f-c01bcad9e8f7",
        "evidence_for",
        "Evidence for",
        "Upstream supports a claim or finding in the downstream.",
        "citation",
    ),
    (
        "6cd1cf90-8dbe-5f71-e260-d12cdbeaf908",
        "contradicts",
        "Contradicts",
        "Upstream contradicts or refutes a claim in the downstream.",
        "citation",
    ),
    (
        "7de2d0a1-9ecf-5082-f371-e23decfba019",
        "inspired_by",
        "Inspired by",
        "Downstream draws conceptual inspiration from the upstream.",
        "citation",
    ),
)


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _has_table("asset_edge_type_definitions"):
        return
    for row_id, name, display, description, category in _EDGE_TYPES:
        op.execute(
            sa.text(
                "WITH updated AS ("
                "    UPDATE asset_edge_type_definitions "
                "       SET tenant_id = NULL, "
                "           name = :name, "
                "           display_name = :display, "
                "           description = :description, "
                "           category = :category, "
                "           deprecated_at = NULL, "
                "           updated_at = NOW() "
                "     WHERE id = :id "
                "        OR (tenant_id IS NULL AND name = :name) "
                "     RETURNING 1"
                ") "
                "INSERT INTO asset_edge_type_definitions "
                "(id, tenant_id, name, display_name, description, category, "
                "created_at, updated_at) "
                "SELECT :id, NULL, :name, :display, :description, :category, NOW(), NOW() "
                "WHERE NOT EXISTS (SELECT 1 FROM updated)"
            ).bindparams(
                id=uuid.UUID(row_id),
                name=name,
                display=display,
                description=description,
                category=category,
            )
        )


def downgrade() -> None:
    if not _has_table("asset_edge_type_definitions"):
        return
    op.execute(
        sa.text(
            "DELETE FROM asset_edge_type_definitions "
            "WHERE tenant_id IS NULL AND name = ANY(:names)"
        ).bindparams(names=[name for _, name, _, _, _ in _EDGE_TYPES])
    )
