"""Normal webhook admission and delivery with a controlled, non-network receiver."""

import json
import uuid
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.local import LocalAuthProvider
from backend.core.middleware.authz_memo import AuthzMemoMiddleware
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.modules.permissions.tenant_roles import grant_tenant_role
from backend.modules.webhooks.dispatcher_delivery import dispatch_recent_events
from backend.modules.webhooks.dispatcher_types import PostResult
from backend.tests.support.http_fixtures import _token_for


def dispatch_terminal_webhook(app, f, monkeypatch, directory, *, status):
    from backend.api.auth import dependencies
    from backend.core.db import session as sessions

    with Session(f.world.owner_engine) as owner:
        role = RoleDefinition(
            tenant_id=f.world.f.tenant,
            scope="tenant",
            key=f"m2-events-{uuid.uuid4().hex}",
            name="Project integration operator",
            capabilities=["tenant.integration.manage"],
        )
        owner.add(role)
        owner.flush()
        grant_tenant_role(
            owner,
            tenant_id=f.world.f.tenant,
            role_id=role.id,
            user_id=f.requester,
            principal_kind="user",
        )
        owner.commit()
        role_id = role.id
        token = _token_for(owner.get(User, f.requester))

    def factory():
        return Session(f.world.engine)

    monkeypatch.setattr(sessions, "_session_factory", factory)
    monkeypatch.setattr(dependencies, "_auth_provider", LocalAuthProvider(session_factory=factory))
    app.add_middleware(AuthzMemoMiddleware)
    subscription_id = None
    try:
        with TestClient(
            app, headers={"Authorization": "Bearer " + token, "X-Tenant-Id": str(f.world.f.tenant)}
        ) as client:
            created = client.post(
                "/api/webhook-subscriptions",
                json={
                    "name": "Controlled terminal event receiver",
                    "url": "https://model-events.example.test/receive",
                    "secret": "controlled-webhook-fixture-secret",
                    "event_patterns": [f"entity.resolution.run.{status}"],
                    "project_id": str(f.world.f.project),
                },
            )
            assert created.status_code == 201, created.text
            subscription_id = uuid.UUID(created.json()["id"])
        captured = []

        def post(_url, **kwargs):
            captured.append(kwargs["raw_body"])
            return PostResult(200)

        monkeypatch.setattr(
            "socket.getaddrinfo", lambda *_a, **_k: [(0, 0, 0, "", ("8.8.8.8", 443))]
        )
        with Session(f.world.owner_engine) as owner:
            result = dispatch_recent_events(owner, poster=SimpleNamespace(post=post))
        assert result.sent == len(captured) and captured
        payloads = []
        for index, body in enumerate(captured):
            (directory / f"actual-{status}-webhook-{index}.json").write_bytes(body)
            payloads.append(json.loads(body)["payload"])
        return payloads
    finally:
        with Session(f.world.owner_engine) as owner:
            if subscription_id is not None:
                owner.delete(owner.get(WebhookSubscription, subscription_id))
            owner.execute(text("DELETE FROM tenant_role_grants WHERE role_id=:id"), {"id": role_id})
            owner.delete(owner.get(RoleDefinition, role_id))
            owner.commit()
