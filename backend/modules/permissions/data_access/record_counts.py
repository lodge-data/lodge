"""How many records a governance scan walks, so its progress has a total."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.record_source import live_filter, table_of


def estimated_record_count(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    *,
    include_archived: bool = False,
    include_branches: bool = False,
) -> int:
    """About how many records ``record_pages`` walks for ``kind``, for a progress bar.

    Physical rows are counted exactly. Bundled relationships are counted by
    their slots, which overcounts a relationship that several bundles observe,
    so a scan may finish below this number but never far above it.
    """
    table = table_of(kind)
    live = live_filter(
        session, table, include_archived=include_archived, include_branches=include_branches
    )
    count = int(
        session.execute(
            text(f"SELECT count(*) FROM {table} t WHERE t.project_id = :project{live}"),
            {"project": project_id},
        ).scalar_one()
    )
    if kind == AssetKind.RELATIONSHIP:
        count += int(
            session.execute(
                text(
                    "SELECT coalesce(sum(cardinality(relationship_ids)), 0) "
                    "FROM tabular_relationship_bundles WHERE project_id = :project"
                ),
                {"project": project_id},
            ).scalar_one()
        )
    return count
