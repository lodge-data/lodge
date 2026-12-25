"""SCIM Group provisioning endpoints."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse

from backend.api.deps import get_session
from backend.enterprise.scim import (
    delete_group_from_scim,
    group_to_scim_resource,
    list_groups_for_scim,
    upsert_group_from_scim,
)
from backend.models.access.scim_idp_groups import ScimIdpGroup

from .common import (
    SCIM_LIST_SCHEMA,
    _audit,
    _parse_scim_eq_filter,
    _require_scim_token,
    _scim_base_url,
    _scim_error,
)

router = APIRouter()


@router.get("/Groups", dependencies=[Depends(_require_scim_token)])
def list_groups(
    request: Request,
    startIndex: int = 1,
    count: int = 100,
    filter: str | None = None,  # noqa: A002 - SCIM spec uses this name.
) -> dict[str, Any]:
    """List cached IdP-group snapshots."""
    try:
        filter_display = _parse_scim_eq_filter(filter, attribute="displayName")
    except ValueError as exc:
        return _scim_error(400, str(exc))  # type: ignore[return-value]

    with get_session() as session:
        rows, total = list_groups_for_scim(
            session,
            start_index=startIndex,
            count=count,
            filter_display=filter_display,
        )
        base = _scim_base_url(request)
        return {
            "schemas": [SCIM_LIST_SCHEMA],
            "totalResults": total,
            "startIndex": startIndex,
            "itemsPerPage": len(rows),
            "Resources": [group_to_scim_resource(g, base) for g in rows],
        }


@router.get("/Groups/{group_id}", dependencies=[Depends(_require_scim_token)])
def get_group(group_id: uuid.UUID, request: Request) -> Any:
    with get_session() as session:
        snapshot = session.get(ScimIdpGroup, group_id)
        if snapshot is None:
            return _scim_error(404, f"Group {group_id} not found")
        return group_to_scim_resource(snapshot, _scim_base_url(request))


@router.post(
    "/Groups",
    dependencies=[Depends(_require_scim_token)],
    status_code=status.HTTP_201_CREATED,
)
def create_group(payload: dict[str, Any], request: Request) -> Any:
    with get_session() as session:
        try:
            snapshot, promoted = upsert_group_from_scim(session, payload)
        except ValueError as exc:
            return _scim_error(400, str(exc))
    _audit(
        event_type="scim.group.upsert",
        target_id=str(snapshot.id),
        request=request,
        details={
            "idp_group_id": snapshot.idp_group_id,
            "display_name": snapshot.display_name,
            "member_count": len(snapshot.member_user_ids),
            "promoted_user_ids": [str(u) for u in promoted],
        },
    )
    body = group_to_scim_resource(snapshot, _scim_base_url(request))
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=body)


@router.patch("/Groups/{group_id}", dependencies=[Depends(_require_scim_token)])
def patch_group(group_id: uuid.UUID, payload: dict[str, Any], request: Request) -> Any:
    """Apply the SCIM Group PATCH subset emitted by enterprise IdPs."""
    with get_session() as session:
        existing = session.get(ScimIdpGroup, group_id)
        if existing is None:
            return _scim_error(404, f"Group {group_id} not found")
        operations = payload.get("Operations") or payload.get("operations") or []
        new_members: list[dict[str, Any]] = [
            {"value": uid, "type": "User"} for uid in existing.member_user_ids
        ]
        new_display = existing.display_name
        if isinstance(operations, list):
            for op in operations:
                if not isinstance(op, dict):
                    continue
                verb = str(op.get("op", "")).lower()
                if verb not in {"replace", "add"}:
                    continue
                path = op.get("path")
                value = op.get("value")
                if path == "members":
                    if isinstance(value, list):
                        new_members = value
                elif path == "displayName":
                    new_display = str(value) if value else new_display
                elif path is None and isinstance(value, dict):
                    if "members" in value and isinstance(value["members"], list):
                        new_members = value["members"]
                    if value.get("displayName"):
                        new_display = str(value["displayName"])
        rebuilt = {
            "externalId": existing.idp_group_id,
            "displayName": new_display,
            "members": new_members,
        }
        try:
            snapshot, promoted = upsert_group_from_scim(session, rebuilt, snapshot_id=existing.id)
        except ValueError as exc:
            return _scim_error(400, str(exc))
    _audit(
        event_type="scim.group.patch",
        target_id=str(group_id),
        request=request,
        details={
            "idp_group_id": snapshot.idp_group_id,
            "display_name": snapshot.display_name,
            "member_count": len(snapshot.member_user_ids),
            "promoted_user_ids": [str(u) for u in promoted],
        },
    )
    return group_to_scim_resource(snapshot, _scim_base_url(request))


@router.delete("/Groups/{group_id}", dependencies=[Depends(_require_scim_token)])
def delete_group(group_id: uuid.UUID, request: Request) -> Any:
    with get_session() as session:
        snapshot = delete_group_from_scim(session, group_id)
        if snapshot is None:
            return _scim_error(404, f"Group {group_id} not found")
    _audit(
        event_type="scim.group.delete",
        target_id=str(group_id),
        request=request,
        details={
            "idp_group_id": snapshot.idp_group_id,
            "display_name": snapshot.display_name,
        },
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
