import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException, Request

from backend.api.auth import memberships
from backend.core.auth.base import AuthUser


@pytest.mark.unit
@pytest.mark.asyncio
async def test_invalid_selection_cannot_fall_back_to_home(monkeypatch):
    home = uuid.uuid4()
    user = AuthUser(
        user_id=str(uuid.uuid4()), email="person@example.org", display_name="Person", tenant_id=home
    )
    monkeypatch.setattr(
        memberships, "resolve_request_host_tenant_async", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(memberships, "organizations", lambda _: {home: "Home"})
    for value in (b"invalid", str(uuid.uuid4()).encode()):
        request = Request(
            {"type": "http", "path": "/api/auth/me", "headers": [(b"x-tenant-id", value)]}
        )
        with pytest.raises(HTTPException) as caught:
            await memberships.resolve_session(user, request)
        assert caught.value.status_code == 403
