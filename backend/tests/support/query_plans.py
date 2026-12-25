"""Plan helpers for tests that pin a query's shape under the runtime role."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

from sqlalchemy import text
from sqlmodel import Session

from backend.tests.support.owner_privileges import schema_owner


def plan_nodes(node: dict) -> Iterator[dict]:
    """Every node of an ``EXPLAIN (FORMAT JSON)`` plan tree, the root first."""
    yield node
    for child in node.get("Plans", []):
        yield from plan_nodes(child)


def seed_filler_entities(session: Session, project_id: uuid.UUID, tenant_id, count: int) -> None:
    """Enough unrelated entities that a sequential scan is visibly the wrong plan."""
    session.execute(
        text(
            """
            INSERT INTO entities (
                id, project_id, tenant_id, entity_type, canonical_name, created_at, updated_at
            )
            SELECT gen_random_uuid(), :project_id, :tenant_id, 'organization', 'Filler ' || i,
                   now(), now()
            FROM generate_series(1, :count) i
            """
        ),
        {"project_id": project_id, "tenant_id": tenant_id, "count": count},
    )


def analyze_as_owner(session: Session, *tables: str) -> None:
    """Refresh planner statistics; only the owner may, the plan stays the runtime role's."""
    with schema_owner(session):
        for table in tables:
            session.execute(text(f"ANALYZE {table}"))
