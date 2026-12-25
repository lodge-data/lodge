"""An event with no tenant must not be offered to every tenant.

``subscriptions_for_event`` applied its tenant predicate only when the event
carried a tenant, so an unattributed event -- a legacy NULL-tenant row, or
anything emitted from a background sweep where there is no ambient tenant --
matched every enabled subscription in the deployment. "Unknown tenant" silently
meant "all tenants".
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.models.projects.projects import Project
from backend.modules.webhooks.service import subscriptions_for_event

pytestmark = pytest.mark.unit


def _subscription(
    session: Session,
    *,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    name: str,
) -> WebhookSubscription:
    subscription = WebhookSubscription(
        tenant_id=tenant_id,
        user_id=user_id,
        project_id=None,
        name=name,
        url="https://example.invalid/hook",
        secret="0123456789abcdef0123",
        event_patterns=["ontology.*"],
        enabled=True,
    )
    session.add(subscription)
    session.flush()
    return subscription


def test_an_untenanted_event_does_not_reach_another_tenants_subscription(
    db_session: Session, project: Project, admin_user
) -> None:
    other_tenant = uuid.uuid4()
    _subscription(
        db_session, user_id=admin_user.id, tenant_id=other_tenant, name="other tenant"
    )

    matched = subscriptions_for_event(
        db_session,
        verb="ontology.object.property_changed",
        project_id=project.id,
        tenant_id=None,
    )

    assert [s.name for s in matched] == []


def test_an_untenanted_event_still_reaches_an_untenanted_subscription(
    db_session: Session, project: Project, admin_user
) -> None:
    """Failing closed must not mean failing silent for the matching case."""
    _subscription(db_session, user_id=admin_user.id, tenant_id=None, name="no tenant")

    matched = subscriptions_for_event(
        db_session,
        verb="ontology.object.property_changed",
        project_id=project.id,
        tenant_id=None,
    )

    assert [s.name for s in matched] == ["no tenant"]


def test_a_tenanted_event_still_reaches_its_own_and_untenanted_subscriptions(
    db_session: Session, project: Project, admin_user
) -> None:
    """The pre-existing behavior for attributed events is unchanged."""
    _subscription(
        db_session, user_id=admin_user.id, tenant_id=project.tenant_id, name="mine"
    )
    _subscription(db_session, user_id=admin_user.id, tenant_id=None, name="global")
    _subscription(
        db_session, user_id=admin_user.id, tenant_id=uuid.uuid4(), name="theirs"
    )

    matched = subscriptions_for_event(
        db_session,
        verb="ontology.object.property_changed",
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert sorted(s.name for s in matched) == ["global", "mine"]
