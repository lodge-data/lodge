"""seed citation edge type vocabulary + transform consumed_by

Revision ID: 0182
Revises: 0181
Create Date: 2026-05-11 00:00:00.000000

Pure-data migration that extends ``asset_edge_type_definitions`` with
the citation vocabulary surfaced by the lineage UI plus the
``consumed_by`` system type used by transform-as-node emission.

Citation types (category=citation): cites, quotes_from, summarizes,
evidence_for, contradicts, inspired_by. The set is small on purpose —
the design conversation pinned categorical types over numeric
confidence scores; finer distinctions (e.g. quotes_from vs.
paraphrases_from) belong in the admin edge-type management page.

System type added (category=system): consumed_by. Transform
finalization emits this relationship for each input consumed by the
downstream transform.

UUIDs are pinned literals so the same row has the same id across
environments and re-applies. Generated via uuid.uuid5(NAMESPACE_OID,
'lodge.asset_edge_type:' + name) at authoring time and frozen here.
"""

from __future__ import annotations

import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0182"
down_revision: Union[str, None] = "0181"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# (id, name, display_name, description, category)
_NEW_EDGE_TYPES: tuple[tuple[str, str, str, str, str], ...] = (
    # System addition.
    (
        "1d8c7a4b-3e6f-5a2c-9d1b-8c7e6f5a4b3c",
        "consumed_by",
        "Consumed by",
        "Upstream asset is an input to the downstream transform.",
        "system",
    ),
    # Citation vocabulary.
    (
        "2e9d8b5c-4f7a-5b3d-ae2c-9d8e7f6a5b4c",
        "cites",
        "Cites",
        "Generic citation: downstream references the upstream "
        "without a more specific relationship.",
        "citation",
    ),
    (
        "3fae9c6d-5a8b-5c4e-bf3d-aef9a8b7c6d5",
        "quotes_from",
        "Quotes from",
        "Downstream contains a verbatim quote from the upstream. "
        "Locator should pin the quoted span.",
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
        "Upstream is cited as supporting evidence for a claim or finding in the downstream.",
        "citation",
    ),
    (
        "6cd1cf90-8dbe-5f71-e260-d12cdbeaf908",
        "contradicts",
        "Contradicts",
        "Upstream is cited as contradicting or refuting a claim in the downstream.",
        "citation",
    ),
    (
        "7de2d0a1-9ecf-5082-f371-e23decfba019",
        "inspired_by",
        "Inspired by",
        "Downstream draws conceptual inspiration from the upstream "
        "without quoting or summarizing it directly.",
        "citation",
    ),
)


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _has_table("asset_edge_type_definitions"):
        # Defensive: the preceding migration creates the table. If it
        # is absent, skip the seed instead of obscuring startup with an
        # INSERT-into-missing-table failure.
        return
    for row_id, name, display, description, category in _NEW_EDGE_TYPES:
        # ON CONFLICT DO NOTHING so a partial re-apply or a manual
        # admin who already added the same name (tenant_id NULL,
        # name=...) doesn't error. The unique constraint is
        # (tenant_id, name) with NULLs not distinct.
        op.execute(
            sa.text(
                "INSERT INTO asset_edge_type_definitions "
                "(id, tenant_id, name, display_name, description, "
                " category, created_at, updated_at) "
                "VALUES (:id, NULL, :name, :display, :description, "
                " :category, NOW(), NOW()) "
                "ON CONFLICT (tenant_id, name) DO NOTHING"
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
    # Delete by pinned id rather than name so a tenant that happened
    # to add a same-named type after the fact (with a different id)
    # is left intact.
    for row_id, *_ in _NEW_EDGE_TYPES:
        op.execute(
            sa.text("DELETE FROM asset_edge_type_definitions WHERE id = :id").bindparams(
                id=uuid.UUID(row_id),
            )
        )
