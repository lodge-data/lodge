"""SCIM User provisioning endpoints."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse

from backend.api.deps import get_session
from backend.enterprise.scim import (
    create_user_from_scim,
    list_users_for_scim,
    patch_user_from_scim,
    soft_delete_user_for_scim,
    user_to_scim_resource,
)
from backend.models.access.users import User
from backend.modules.billing.plan_features import PlanFeatureUnavailableError
from backend.modules.tenants.limits import TenantLimitExceededError

from .common import (
    SCIM_LIST_SCHEMA,
    _audit,
    _parse_scim_eq_filter,
    _require_scim_token,
    _scim_base_url,
    _scim_error,
)

router = APIRouter()


@router.get("/Users", dependencies=[Depends(_require_scim_token)])
def list_users(
    request: Request,
    startIndex: int = 1,
    count: int = 100,
    filter: str | None = None,  # noqa: A002 - SCIM spec uses this name.
) -> dict[str, Any]:
    """SCIM list-users with optional ``filter=userName eq "x@y.com"``."""
    try:
        filter_email = _parse_scim_eq_filter(filter, attribute="userName")
    except ValueError as exc:
        return _scim_error(400, str(exc))  # type: ignore[return-value]

    with get_session() as session:
        rows, total = list_users_for_scim(
            session,
            start_index=startIndex,
            count=count,
            filter_email=filter_email,
        )
        base = _scim_base_url(request)
        return {
            "schemas": [SCIM_LIST_SCHEMA],
            "totalResults": total,
            "startIndex": startIndex,
            "itemsPerPage": len(rows),
            "Resources": [user_to_scim_resource(u, base) for u in rows],
        }


@router.get("/Users/{user_id}", dependencies=[Depends(_require_scim_token)])
def get_user(user_id: uuid.UUID, request: Request) -> Any:
    with get_session() as session:
        user = session.get(User, user_id)
        if user is None:
            return _scim_error(404, f"User {user_id} not found")
        return user_to_scim_resource(user, _scim_base_url(request))


@router.post(
    "/Users",
    dependencies=[Depends(_require_scim_token)],
    status_code=status.HTTP_201_CREATED,
)
def create_user(payload: dict[str, Any], request: Request) -> Any:
    with get_session() as session:
        try:
            user, created = create_user_from_scim(session, payload)
        except ValueError as exc:
            return _scim_error(400, str(exc))
        except (TenantLimitExceededError, PlanFeatureUnavailableError) as exc:
            return _scim_error(403, str(exc))
    _audit(
        event_type="scim.user.create" if created else "scim.user.upsert",
        target_id=str(user.id),
        request=request,
        details={"email": user.email, "is_active": user.is_active, "created": created},
    )
    body = user_to_scim_resource(user, _scim_base_url(request))
    return JSONResponse(
        status_code=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        content=body,
    )


@router.patch("/Users/{user_id}", dependencies=[Depends(_require_scim_token)])
def patch_user(user_id: uuid.UUID, payload: dict[str, Any], request: Request) -> Any:
    with get_session() as session:
        try:
            user = patch_user_from_scim(session, user_id, payload)
        except ValueError as exc:
            return _scim_error(400, str(exc))
        except (TenantLimitExceededError, PlanFeatureUnavailableError) as exc:
            return _scim_error(403, str(exc))
        if user is None:
            return _scim_error(404, f"User {user_id} not found")
        body = user_to_scim_resource(user, _scim_base_url(request))
    _audit(
        event_type="scim.user.patch",
        target_id=str(user_id),
        request=request,
        details={
            "email": body["userName"],
            "active": body["active"],
            "operations": payload.get("Operations") or payload.get("operations"),
        },
    )
    return body


@router.delete(
    "/Users/{user_id}",
    dependencies=[Depends(_require_scim_token)],
)
def delete_user(user_id: uuid.UUID, request: Request) -> Any:
    with get_session() as session:
        user = soft_delete_user_for_scim(session, user_id)
        if user is None:
            return _scim_error(404, f"User {user_id} not found")
    _audit(
        event_type="scim.user.deactivate",
        target_id=str(user_id),
        request=request,
        details={"email": user.email},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
