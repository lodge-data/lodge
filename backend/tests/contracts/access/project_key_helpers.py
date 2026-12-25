"""Shared setup for the project-scoped API key public-surface contracts."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.public_contract import public_operations
from backend.models.access.users import User

ALL_PUBLIC_SCOPES = sorted({scope for row in public_operations() for scope in row["scopes"]})

Request = tuple[str, str, dict[str, Any] | None]
RequestBuilder = Callable[[dict[str, uuid.UUID]], Request]


def issue_key(
    session: Session,
    owner: User,
    project_ids: list[uuid.UUID] | None,
    scopes: list[str],
) -> str:
    from backend.modules.api_keys.service import issue_api_key

    issued = issue_api_key(
        session,
        name=f"k-{uuid.uuid4().hex[:8]}",
        created_by=owner.id,
        user_id=owner.id,
        tenant_id=owner.tenant_id,
        project_ids=project_ids,
        scopes=scopes,
    )
    session.commit()
    return issued.plaintext


def call(client: TestClient, token: str, request: Request):
    method, path, body = request
    return client.request(method, path, json=body, headers={"Authorization": f"Bearer {token}"})


def assert_confined(
    client: TestClient,
    token: str,
    build: RequestBuilder,
    *,
    granted: dict[str, uuid.UUID],
    other: dict[str, uuid.UUID],
    control: bool,
) -> None:
    """Refused on ``other``'s resources; when ``control``, admitted on ``granted``'s."""
    denied = call(client, token, build(other))
    # A listing filtered to another project may answer with nothing at all.
    confined = denied.status_code in (403, 404) or (
        denied.status_code == 200 and denied.json() == []
    )
    assert confined, (
        f"a key granted one project reached another: {denied.status_code} {denied.text[:300]}"
    )
    if control:
        allowed = call(client, token, build(granted))
        assert allowed.status_code < 400, allowed.text[:300]
