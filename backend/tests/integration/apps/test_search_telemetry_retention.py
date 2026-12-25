"""Retention coverage for search telemetry tables."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.core.ops.tasks.retention.purge import purge_expired_search_telemetry
from backend.models.access.users import User
from backend.models.agent_search_exploration import AgentSearchExploration
from backend.models.assets.embed_telemetry import PublicEmbedTelemetry
from backend.models.assets.embed_tokens import AssetEmbedToken
from backend.models.projects.projects import Project
from backend.models.search.clicks import SearchClickEvent
from backend.models.search.queries import SearchQuery

pytestmark = pytest.mark.integration


def test_purge_expired_search_telemetry_covers_all_search_tables(
    db_session: Session,
    provisioned_tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = provisioned_tenant.id
    user = User(
        email="retention-search@example.com",
        display_name="Search Retention",
        tenant_id=tenant_id,
    )
    project = Project(name="Search Retention Project", owner_id=user.id, tenant_id=tenant_id)
    db_session.add(user)
    db_session.add(project)
    embed_token = AssetEmbedToken(
        tenant_id=tenant_id,
        asset_kind="published_dataset",
        asset_id=uuid.uuid4(),
        token_hash="a" * 64,
        content_mode="interactive_network",
    )
    db_session.add(embed_token)
    db_session.commit()

    now = datetime(2026, 7, 1, tzinfo=timezone.utc)
    old = now - timedelta(days=31)
    fresh = now - timedelta(days=5)
    monkeypatch.setattr("backend.core.ops.tasks.retention.purge.settings.retention_days", 30)

    db_session.add_all(
        [
            SearchQuery(user_id=user.id, tenant_id=tenant_id, q="old", emitted_at=old),
            SearchQuery(user_id=user.id, tenant_id=tenant_id, q="fresh", emitted_at=fresh),
            SearchClickEvent(
                user_id=user.id,
                tenant_id=tenant_id,
                q="old",
                clicked_kind="document",
                clicked_id=uuid.uuid4(),
                emitted_at=old,
            ),
            SearchClickEvent(
                user_id=user.id,
                tenant_id=tenant_id,
                q="fresh",
                clicked_kind="document",
                clicked_id=uuid.uuid4(),
                emitted_at=fresh,
            ),
            AgentSearchExploration(
                user_id=user.id,
                tenant_id=tenant_id,
                project_id=project.id,
                query="old",
                created_at=old,
            ),
            AgentSearchExploration(
                user_id=user.id,
                tenant_id=tenant_id,
                project_id=project.id,
                query="fresh",
                created_at=fresh,
            ),
            PublicEmbedTelemetry(
                tenant_id=tenant_id,
                embed_token_id=embed_token.id,
                session_id=uuid.uuid4(),
                event_type="viewer_loaded",
                created_at=old,
            ),
            PublicEmbedTelemetry(
                tenant_id=tenant_id,
                embed_token_id=embed_token.id,
                session_id=uuid.uuid4(),
                event_type="viewer_loaded",
                created_at=fresh,
            ),
        ]
    )
    db_session.commit()

    result = purge_expired_search_telemetry(db_session, now=now)
    db_session.commit()

    assert result.search_queries_purged == 1
    assert result.search_clicks_purged == 1
    assert result.agent_search_explorations_purged == 1
    assert result.public_embed_events_purged == 1
    assert [row.q for row in db_session.exec(select(SearchQuery)).all()] == ["fresh"]
    assert [row.q for row in db_session.exec(select(SearchClickEvent)).all()] == ["fresh"]
    assert [row.query for row in db_session.exec(select(AgentSearchExploration)).all()] == ["fresh"]
    assert len(db_session.exec(select(PublicEmbedTelemetry)).all()) == 1
