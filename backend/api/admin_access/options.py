"""Named choices for access rule editors, confined to their project and tenant."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import text

from backend.api.admin_access.common import (
    can_review_changes,
    require_access_observer,
    require_project,
)
from backend.api.admin_access.field_options import field_options
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import CAPABILITY_CATALOG
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.assets.registry import get_kind
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.principal_options import list_principals
from backend.modules.permissions.view_as.check_attention import unapproved_by_project

router = APIRouter()


@router.get("/projects/{project_id}/options")
def access_options(
    project_id: uuid.UUID,
    _user: AuthUser = Depends(require_access_observer),
) -> dict[str, Any]:
    with get_session() as session:
        project = require_project(session, get_tenant_id(), project_id, _user)
        principals = list_principals(session, project.tenant_id, _user.user_id)
        named = {
            "users": principals["users"],
            "groups": [
                dict(row)
                for row in session.execute(
                    text(
                        "SELECT id, name FROM groups "
                        "WHERE tenant_id IS NOT DISTINCT FROM :tenant ORDER BY name"
                    ),
                    {"tenant": project.tenant_id},
                ).mappings()
            ],
            "service_accounts": principals["service_accounts"],
            "guests": principals["guests"],
        }
        named["roles"] = [
            dict(row)
            for row in session.execute(
                text(
                    "SELECT r.id, r.name || ' (' || CASE "
                    "WHEN r.project_id IS NOT NULL THEN 'project: ' || p.name "
                    "WHEN r.tenant_id IS NOT NULL THEN 'tenant: ' || t.name "
                    "ELSE 'all tenants' END || ')' AS name "
                    "FROM role_definitions r LEFT JOIN tenants t ON t.id = r.tenant_id "
                    "LEFT JOIN projects p ON p.id = r.project_id "
                    "WHERE (r.tenant_id IS NOT DISTINCT FROM :tenant OR r.tenant_id IS NULL) "
                    "AND (r.project_id IS NULL OR r.project_id = :project) ORDER BY name, r.id"
                ),
                {"tenant": project.tenant_id, "project": project_id},
            ).mappings()
        ]
        named["identity_namespaces"] = []
        if session.scalar(text("SELECT to_regclass('identity_namespaces')")):
            named["identity_namespaces"] = [
                dict(row)
                for row in session.execute(
                    text(
                        "SELECT id, display_name AS name, name AS key FROM identity_namespaces "
                        "WHERE tenant_id IS NOT DISTINCT FROM :tenant AND active ORDER BY name"
                    ),
                    {"tenant": project.tenant_id},
                ).mappings()
            ]
        return {
            **named,
            "field_options": field_options(session, project_id),
            "capabilities": [
                {"id": spec.name.value, "key": spec.name.value, "name": spec.description}
                for spec in CAPABILITY_CATALOG
                if spec.scope == "project"
            ],
            "asset_kinds": [
                {"id": kind.value, "name": get_kind(kind).display_name}
                for kind in AssetKind
                if kind != AssetKind.MODEL_STUDIO
            ],
        }


@router.get("/projects")
def access_projects(user: AuthUser = Depends(require_access_observer)) -> dict[str, Any]:
    """The tenant's projects. ``unapproved_changes`` counts the persona-check changes
    waiting for approval, and is 0 for a caller who cannot review and accept them."""
    with get_session() as session:
        rows = [
            dict(row)
            for row in session.execute(
                text(
                    "SELECT id,name FROM projects WHERE tenant_id IS NOT DISTINCT FROM "
                    ":tenant ORDER BY name"
                ),
                {"tenant": get_tenant_id()},
            ).mappings()
        ]
        waiting = (
            unapproved_by_project(session, [row["id"] for row in rows])
            if can_review_changes(user)
            else {}
        )
        return {
            "projects": [{**row, "unapproved_changes": waiting.get(row["id"], 0)} for row in rows]
        }
