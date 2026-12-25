"""Public-safe manifests for asset and workspace modules.

The frontend used to hardcode every workspace kind across half a dozen
files (hub page wrappers, gallery New menu, badge color maps, CRUD
URL templates). These endpoints expose the registry's public fields
as JSON so the frontend can discover types at runtime instead — adding
a new workspace becomes a single backend module file plus its React
component, with no frontend type-list edit.

Only fields safe to ship to a logged-in user appear in the response:
display strings, icon names, route templates, the manifest discriminators
(creatable, gallery_visible, is_workspace), and — for workspaces —
the agent capability label, the chat-seedable flag, and the hub page
key the frontend resolves to a React component. Callables (resolvers,
factories, snapshot recorders), Pydantic schema classes, and the
SQLModel itself never cross the wire.

Authentication: requires a logged-in user, same as every other API
route. The shape of the manifest could be made tenant-specific in
the future (operator-disabled workspaces); today it's global.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from backend.api.auth import get_current_user
from backend.core.auth.base import AuthUser
from backend.core.registry import all_workspace_modules
from backend.modules.assets.registry import all_kinds

router = APIRouter(prefix="/manifest", tags=["manifest"])


def _asset_module_payload(module) -> dict[str, Any]:
    return {
        "kind": module.kind.value,
        "table_name": module.table_name,
        "display_name": module.display_name,
        "display_plural": module.display_plural,
        "icon": module.icon,
        "is_project_scoped": module.is_project_scoped,
        "route_template": module.route_template,
        "creatable": module.creatable,
        "gallery_visible": module.gallery_visible,
        "is_workspace": module.is_workspace,
    }


def _workspace_module_payload(module) -> dict[str, Any]:
    capability_label = module.capability.label if module.capability else None
    return {
        **_asset_module_payload(module),
        "workspace_kind": module.workspace_kind,
        "workspace_type": module.workspace_type,
        "capability_label": capability_label,
        "hub_page_key": module.hub_page_key,
        "badge_color": module.badge_color,
        "chat_seedable": module.chat_seedable,
        "consumed_asset_kinds": sorted(k.value for k in module.consumed_asset_kinds),
        "produced_asset_kinds": sorted(k.value for k in module.produced_asset_kinds),
        "mutating": module.mutating,
        "materialization_targets": [
            {
                "asset_kind": target.asset_kind.value,
                "modes": sorted(target.modes),
                "default_mode": target.default_mode,
                "label": target.label,
                "description": target.description,
                "registry_materializer": module.materializer_factory is not None,
            }
            for target in module.materialization_targets
        ],
    }


@router.get("/assets")
def get_asset_manifest(
    _user: AuthUser = Depends(get_current_user),
) -> dict[str, list[dict[str, Any]]]:
    """Return the registry's public-safe view of every asset kind."""
    return {"assets": [_asset_module_payload(m) for m in all_kinds()]}


@router.get("/workspaces")
def get_workspace_manifest(
    _user: AuthUser = Depends(get_current_user),
) -> dict[str, list[dict[str, Any]]]:
    """Return the registry's public-safe view of every workspace module."""
    return {"workspaces": [_workspace_module_payload(m) for m in all_workspace_modules()]}
