"""Discoverable agent control for project asset archive and soft deletion."""

from __future__ import annotations

import uuid
from typing import Any, cast

from fastapi import HTTPException

from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.provenance import provenance_marker
from backend.core.auth.asset_capability import require_assets_write, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import KNOWN_CAPABILITIES, UnknownCapabilityError
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
)
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle import AssetLifecycleAction, apply_asset_lifecycle
from backend.modules.events.bus import build_domain_event, publish_and_persist

#: Lifecycle action -> the DomainEvent verb it emits.
#:
#: This mapping is explicit rather than an ``f"asset.{action}"`` template
#: because the template silently produced two verbs the registry does not
#: define. ``build_domain_event`` validates against the registry, so
#: ``delete`` and ``restore_deleted`` raised "Unregistered DomainEvent verb"
#: at emit time and took the whole governed delete down with them. A literal
#: table cannot drift: adding an action without its verb fails the action
#: check below instead of failing mid-write.
_ACTION_EVENT_VERBS: dict[str, str] = {
    "archive": "asset.archive",
    "restore": "asset.restore",
    "delete": "asset.delete",
    "restore_deleted": "asset.restore_deleted",
}


# An agent write must gate on the capability the equivalent human write gates
# on, or the tool is a bypass by construction. The human lifecycle routes do not
# all use one capability: archiving an app workspace goes through app.write
# (api/workspaces/app.py) and an ontology workspace through
# ontology.workspace.write (api/workspaces/ontology.py), while the generic
# archive route and the document routes use asset.write.content. Gating every
# kind on the generic one would let a custom role holding it archive an app
# workspace here that the UI refuses.
_LIFECYCLE_CAPABILITY_BY_KIND: dict[AssetKind, str] = {
    AssetKind.APP_WORKSPACE: "app.write",
    AssetKind.ONTOLOGY_WORKSPACE: "ontology.workspace.write",
}
_DEFAULT_LIFECYCLE_CAPABILITY = "asset.write.content"

# Validated at import, because the static contract cannot see these. It resolves
# a capability argument through literals, keywords and module-level maps, but
# here the value reaches the gate through a set comprehension inside sorted(),
# which it deliberately refuses to walk -- a call's arguments are not statically
# knowable. A typo would otherwise surface only as a request-time
# UnknownCapabilityError on whichever kind was mistyped.
_UNKNOWN_LIFECYCLE_CAPABILITIES = (
    set(_LIFECYCLE_CAPABILITY_BY_KIND.values()) | {_DEFAULT_LIFECYCLE_CAPABILITY}
) - KNOWN_CAPABILITIES
if _UNKNOWN_LIFECYCLE_CAPABILITIES:
    raise UnknownCapabilityError(
        f"asset lifecycle capability map names unknown capabilities: "
        f"{sorted(_UNKNOWN_LIFECYCLE_CAPABILITIES)}"
    )


class ManageProjectAssetsTool(Tool):
    """Archive, restore, or retention-delete registered project assets."""

    def __init__(
        self,
        session_factory,
        *,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        auth_user: AuthUser | None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "manage_project_assets"

    def search_hint(self) -> str | None:
        return (
            "Archive, restore, soft-delete, or restore project assets and workspaces; "
            "clean test, run, and verification artifacts."
        )

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Manage project assets and workspaces in the checked-out branch. "
                "Archive is reversible. Delete uses the asset's retention-aware "
                "soft-delete state when available and otherwise archives it; it "
                "never substitutes an unsafe generic hard delete. Use "
                "control_project_branch action=delete to purge an entire discarded "
                "feature branch, including its blobs, tables, lineage, embeddings, "
                "approvals, and runtime state. Accepts a reviewed batch so cleanup "
                "does not require one tool call per asset."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["archive", "restore", "delete", "restore_deleted"],
                    },
                    "assets": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 100,
                        "items": {
                            "type": "object",
                            "properties": {
                                "kind": {
                                    "type": "string",
                                    "enum": [kind.value for kind in AssetKind],
                                },
                                "id": {"type": "string", "format": "uuid"},
                            },
                            "required": ["kind", "id"],
                            "additionalProperties": False,
                        },
                    },
                    "reason": {
                        "type": "string",
                        "description": "Operator-readable reason for the cleanup.",
                        "maxLength": 1000,
                    },
                },
                "required": ["action", "assets", "reason"],
                "additionalProperties": False,
            },
        }

    async def execute(self, tool_input: dict[str, Any]) -> Any:
        raw_action = str(tool_input.get("action"))
        if raw_action not in _ACTION_EVENT_VERBS:
            return {"ok": False, "error": "Unsupported asset lifecycle action"}
        action = cast(AssetLifecycleAction, raw_action)

        requested = tool_input.get("assets")
        if not isinstance(requested, list) or not requested or len(requested) > 100:
            return {"ok": False, "error": "assets must contain between 1 and 100 items"}

        parsed: list[tuple[AssetKind, uuid.UUID]] = []
        try:
            for item in requested:
                parsed.append((AssetKind(str(item["kind"])), uuid.UUID(str(item["id"]))))
        except (KeyError, TypeError, ValueError):
            return {"ok": False, "error": "Each asset requires a valid kind and UUID id"}
        reason = str(tool_input.get("reason") or "").strip()
        if not reason:
            return {"ok": False, "error": "reason is required"}

        with self._session_factory() as session:
            try:
                for required in sorted(
                    {
                        _LIFECYCLE_CAPABILITY_BY_KIND.get(kind, _DEFAULT_LIFECYCLE_CAPABILITY)
                        for kind, _ in parsed
                    }
                ):
                    verify_project_capability(
                        session,
                        self._project_id,
                        self._auth_user or self._user_id,
                        required,
                        is_admin=bool(self._auth_user and self._auth_user.is_admin),
                    )
                verify_project_export_controls(
                    session,
                    self._project_id,
                    self._auth_user or self._user_id,
                    operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
                )
                # Archiving or restoring changes the item, so an item's editor
                # restriction applies, exactly as on the archive routes.
                by_kind: dict[AssetKind, list[uuid.UUID]] = {}
                for kind, asset_id in parsed:
                    by_kind.setdefault(kind, []).append(asset_id)
                for kind, asset_ids in by_kind.items():
                    require_assets_write(
                        session,
                        project_id=self._project_id,
                        asset_kind=kind,
                        asset_ids=asset_ids,
                    )
                results = []
                for kind, asset_id in parsed:
                    result = apply_asset_lifecycle(
                        session,
                        kind=kind,
                        asset_id=asset_id,
                        project_id=self._project_id,
                        action=action,
                        actor_id=self._user_id,
                    )
                    if result.changed:
                        publish_and_persist(
                            session,
                            build_domain_event(
                                verb=_ACTION_EVENT_VERBS[action],
                                asset_kind=kind.value,
                                asset_id=result.asset.id,
                                project_id=self._project_id,
                                actor_id=self._user_id,
                                payload={
                                    "reason": reason,
                                    "logical_asset_id": str(result.logical_asset_id),
                                },
                            ),
                        )
                    results.append(
                        {
                            "kind": kind.value,
                            "requested_id": str(asset_id),
                            "working_id": str(result.asset.id),
                            "changed": result.changed,
                            "action": result.action,
                        }
                    )
                session.commit()
            except (HTTPException, LookupError, ValueError) as exc:
                session.rollback()
                detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
                return {"ok": False, "error": detail}

        return provenance_marker(
            {
                "ok": True,
                "action": action,
                "reason": reason,
                "results": results,
            },
            records=len(results),
        )

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return "asset_lifecycle"

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        action = str(tool_input.get("action") or "manage")
        raw_assets = tool_input.get("assets")
        assets: list[Any] = raw_assets if isinstance(raw_assets, list) else []
        details = [
            ("Assets", f"{len(assets)} selected"),
            ("Reason", str(tool_input.get("reason") or "")),
        ]
        details.extend(
            ("Target", f"{item.get('kind')}:{item.get('id')}")
            for item in assets[:20]
            if isinstance(item, dict)
        )
        return ToolPreview(
            summary=f"{action.replace('_', ' ').capitalize()} {len(assets)} project assets",
            subject=f"project-assets:{self._project_id}",
            details=details,
            reversible=True,
        )


__all__ = ["ManageProjectAssetsTool"]
