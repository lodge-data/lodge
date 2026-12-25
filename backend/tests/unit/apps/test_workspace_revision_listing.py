"""Focused tests for revision-aware workspace listing queries."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, SortDirection, SortField, list_project_assets

pytestmark = pytest.mark.unit


def test_size_listing_reuses_one_revision_membership_relation(
    db_session: Session,
    project: Project,
) -> None:
    canonical = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="food_facility",
        canonical_name="Canonical Facility",
        mention_count=2,
    )
    member = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="food_facility",
        canonical_name="Retired Facility",
        mention_count=3,
    )
    independent = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="food_facility",
        canonical_name="Independent Facility",
        mention_count=4,
    )
    db_session.add_all([canonical, member, independent])
    db_session.flush()

    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="resolution_run",
        activated_at=datetime.now(timezone.utc),
    )
    db_session.add(revision)
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=member.id,
            membership_status="merged",
        )
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    revision_statements: list[str] = []
    bind = db_session.get_bind()

    def capture_revision_sql(
        _connection,
        _cursor,
        statement: str,
        _parameters,
        _context,
        _executemany,
    ) -> None:
        if "effective_revision_memberships_ranked" in statement:
            revision_statements.append(statement)

    event.listen(bind, "before_cursor_execute", capture_revision_sql)
    try:
        rows = list_project_assets(
            db_session,
            project.id,
            kinds=[AssetKind.ENTITY],
            sort=SortField.SIZE,
            direction=SortDirection.DESC,
            include_asset_details=False,
        )
    finally:
        event.remove(bind, "before_cursor_execute", capture_revision_sql)

    assert [row.id for row in rows] == [canonical.id, independent.id]
    assert rows[0].size_metric == 5
    assert rows[0].merged_record_count == 2
    assert (
        sum(
            statement.count("effective_revision_memberships_ranked AS")
            for statement in revision_statements
        )
        == 1
    )
