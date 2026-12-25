from __future__ import annotations

import uuid

from starlette.datastructures import Headers
from starlette.requests import Request

from backend.api.auth.dependencies import HEADER_NAME, _request_tenant_id
from backend.core.auth.base import AuthUser


def _request_with_tenant_header(tenant_id: uuid.UUID) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/admin/assets",
            "headers": Headers({HEADER_NAME: str(tenant_id)}).raw,
            "query_string": b"",
            "server": ("testserver", 80),
            "scheme": "http",
            "client": ("127.0.0.1", 12345),
            "root_path": "",
        }
    )


def _admin_user(*, tenant_id: uuid.UUID | None) -> AuthUser:
    return AuthUser(
        user_id=str(uuid.uuid4()),
        email="admin@example.com",
        display_name="Admin",
        is_admin=True,
        tenant_id=tenant_id,
    )


def test_tenant_admin_cannot_override_request_tenant_header() -> None:
    own_tenant = uuid.uuid4()
    other_tenant = uuid.uuid4()

    resolved = _request_tenant_id(
        _admin_user(tenant_id=own_tenant),
        _request_with_tenant_header(other_tenant),
    )

    assert resolved == own_tenant


def test_system_admin_can_use_request_tenant_header() -> None:
    requested_tenant = uuid.uuid4()

    resolved = _request_tenant_id(
        _admin_user(tenant_id=None),
        _request_with_tenant_header(requested_tenant),
    )

    assert resolved == requested_tenant
