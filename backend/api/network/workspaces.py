"""Network workspace CRUD.

A ``NetworkWorkspace`` is the user's persistent handle on a network —
parallel to ``QualitativeWorkspace`` and ``DataAnalysisNotebook``.
It carries a name, a source discriminator (entities / mapping), and
the current view state in ``settings_json``. Chats open a workspace
by reference; edits update ``settings_json`` on the same row.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.models.assets.edges import AssetEdge
from backend.models.assets.provenance_operations import ORIGIN_HUMAN_AUTHORED
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.workspaces.network import (
    NetworkWorkspace,
    NetworkWorkspaceCreate,
    NetworkWorkspaceRead,
    NetworkWorkspaceUpdate,
)
from backend.models.workspaces.network_entities import NetworkWorkspaceEntity
from backend.models.workspaces.network_mappings import NetworkMapping
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle import apply_asset_lifecycle
from backend.modules.assets.lifecycle_events import publish_asset_created
from backend.modules.events.bus import emit_domain_event
from backend.modules.lineage import record_edge
from backend.modules.ontology.entity_survivors import fold_targets, ids_answering_for
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import record_asset_state_write

router = APIRouter(prefix="/network/workspaces", tags=["network"])
logger = logging.getLogger(__name__)


@router.post("", response_model=NetworkWorkspaceRead, status_code=status.HTTP_201_CREATED)
def create_network_workspace(
    body: NetworkWorkspaceCreate,
    user: AuthUser = Depends(get_current_user),
) -> NetworkWorkspaceRead:
    with get_session() as s:
        verify_project_capability(s, body.project_id, user, "asset.write.content")
        project = s.get(Project, body.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        verify_project_irb_active(
            s,
            body.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            s,
            body.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )

        if body.source_type == "mapping":
            if body.mapping_id is None:
                raise HTTPException(
                    status_code=422,
                    detail="mapping_id is required when source_type is 'mapping'",
                )
            mapping = s.get(NetworkMapping, body.mapping_id)
            if mapping is None or mapping.project_id != body.project_id:
                raise HTTPException(status_code=404, detail="Mapping not found")
        elif body.mapping_id is not None:
            raise HTTPException(
                status_code=422,
                detail="mapping_id must be omitted when source_type is 'entities'",
            )

        actor_id = parse_actor(user)
        row = NetworkWorkspace(
            project_id=body.project_id,
            tenant_id=project.tenant_id,
            name=body.name.strip(),
            description=(body.description or "").strip() or None,
            source_type=body.source_type,
            mapping_id=body.mapping_id,
            settings_json=body.settings_json or {},
        )
        s.add(row)
        s.flush()
        publish_asset_created(
            s,
            asset_kind=AssetKind.NETWORK_WORKSPACE,
            asset_id=row.id,
            project_id=row.project_id,
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            payload={
                "name": row.name,
                "source_type": row.source_type,
                "mapping_id": str(row.mapping_id) if row.mapping_id else None,
            },
        )

        # Mapping-bound creation and its lineage edge commit atomically.
        # Entity-source workspaces are implicit project-wide views, so they
        # intentionally have no per-entity source edges until entities are pinned.
        if body.source_type == "mapping" and body.mapping_id is not None:
            record_edge(
                s,
                upstream_kind=AssetKind.NETWORK_MAPPING,
                upstream_id=body.mapping_id,
                downstream_kind=AssetKind.NETWORK_WORKSPACE,
                downstream_id=row.id,
                edge_type="derived_from",
                tenant_id=project.tenant_id,
                created_by=actor_id,
                edge_metadata={"source_type": body.source_type},
            )

        s.commit()
        s.refresh(row)
        return NetworkWorkspaceRead.model_validate(row, from_attributes=True)


@router.get("", response_model=list[NetworkWorkspaceRead])
def list_network_workspaces(
    project_id: uuid.UUID = Query(...),
    include_archived: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> list[NetworkWorkspaceRead]:
    with get_session() as s:
        verify_project_capability(s, project_id, user, "asset.read.metadata")
        project = s.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        verify_project_export_controls(
            s,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        # Row-level security leaves out workspaces the caller cannot read.
        stmt = select(NetworkWorkspace).where(NetworkWorkspace.project_id == project_id)
        if not include_archived:
            stmt = stmt.where(col(NetworkWorkspace.archived_at).is_(None))
        stmt = stmt.order_by(col(NetworkWorkspace.updated_at).desc())
        rows = s.scalars(stmt).all()
        return [NetworkWorkspaceRead.model_validate(r, from_attributes=True) for r in rows]


@router.get("/{workspace_id}", response_model=NetworkWorkspaceRead)
def get_network_workspace(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> NetworkWorkspaceRead:
    with get_session() as s:
        # Resolve through the branch working copy: after a branch edit the
        # caller still holds the Main (logical) id, and reading the Main row
        # back would hand them the pre-edit name and view state.
        row = visible_scoped_row_or_none(s, NetworkWorkspace, workspace_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Network workspace not found")
        verify_asset_capability(
            s,
            project_id=row.project_id,
            asset_kind=AssetKind.NETWORK_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="asset.read.metadata",
            detail="Network workspace not found",
        )
        verify_project_export_controls(
            s,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        return NetworkWorkspaceRead.model_validate(row, from_attributes=True)


@router.patch("/{workspace_id}", response_model=NetworkWorkspaceRead)
def update_network_workspace(
    workspace_id: uuid.UUID,
    body: NetworkWorkspaceUpdate,
    user: AuthUser = Depends(get_current_user),
) -> NetworkWorkspaceRead:
    with get_session() as s:
        row = visible_scoped_row_or_none(s, NetworkWorkspace, workspace_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Network workspace not found")
        verify_asset_capability(
            s,
            project_id=row.project_id,
            asset_kind=AssetKind.NETWORK_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="asset.write.content",
            detail="Network workspace not found",
        )
        verify_project_irb_active(
            s,
            row.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            s,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )

        actor_id = parse_actor(user)
        # Renaming or re-laying-out a Main-owned workspace while a branch is
        # checked out used to reach the flush guard and fail with "cannot
        # mutate a Main resource from this branch": every view-state save from
        # a branch was rejected. Fork into the branch first so the edit lands
        # on a branch-owned copy and merge can promote it.
        row = ensure_working_copy(
            s,
            row,
            resource_kind=AssetKind.NETWORK_WORKSPACE.value,
            display_name=row.name,
            actor_id=actor_id,
        )

        if body.name is not None:
            row.name = body.name.strip()
        if body.description is not None:
            row.description = body.description.strip() or None
        if body.settings_json is not None:
            record_asset_state_write(
                s,
                target_kind=AssetKind.NETWORK_WORKSPACE,
                target_id=row.id,
                project_id=row.project_id,
                tenant_id=row.tenant_id,
                actor_id=actor_id,
                operation_type="user_edit",
                tool_name="network_workspace.patch",
                unit_key="asset:whole",
                locator={},
                origin_class=ORIGIN_HUMAN_AUTHORED,
            )
            row.settings_json = body.settings_json
            emit_domain_event(
                s,
                "network_workspace.update",
                actor_id=actor_id,
                asset_kind=AssetKind.NETWORK_WORKSPACE.value,
                asset_id=row.id,
                project_id=row.project_id,
                tenant_id=row.tenant_id,
            )
        s.add(row)
        s.commit()
        s.refresh(row)
        return NetworkWorkspaceRead.model_validate(row, from_attributes=True)


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_network_workspace(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as s:
        row = visible_scoped_row_or_none(s, NetworkWorkspace, workspace_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Network workspace not found")
        verify_asset_capability(
            s,
            project_id=row.project_id,
            asset_kind=AssetKind.NETWORK_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="asset.write.content",
            detail="Network workspace not found",
        )
        verify_project_irb_active(
            s,
            row.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            s,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        if current_project_branch_id() is not None:
            # The PATCH above already forks into the branch; deleting was left
            # on the raw path and hit the flush guard. A branch may not
            # physically remove a Main row, so record a branch-local delete
            # that merge can promote or discard.
            apply_asset_lifecycle(
                s,
                kind=AssetKind.NETWORK_WORKSPACE,
                asset_id=row.id,
                project_id=row.project_id,
                action="delete",
                actor_id=parse_actor(user),
            )
            s.commit()
            logger.info("Deleted network workspace %s in branch", workspace_id)
            return
        s.delete(row)
        s.commit()
        logger.info("Deleted network workspace %s", workspace_id)


# ---------------------------------------------------------------------------
# Per-entity pin endpoints
# ---------------------------------------------------------------------------


class NetworkWorkspaceEntityPin(BaseModel):
    """Request body for pinning an entity to a network workspace."""

    entity_id: uuid.UUID


class NetworkWorkspaceEntityRead(BaseModel):
    """One pinned entity on a workspace."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    entity_id: uuid.UUID
    created_by: uuid.UUID | None
    created_at: str


def _actor_uuid(user: AuthUser) -> uuid.UUID:
    return parse_actor(user)


def _read_pin(
    row: NetworkWorkspaceEntity, *, entity_id: uuid.UUID | None = None
) -> NetworkWorkspaceEntityRead:
    return NetworkWorkspaceEntityRead(
        id=row.id,
        workspace_id=row.workspace_id,
        entity_id=entity_id or row.entity_id,
        created_by=row.created_by,
        created_at=row.created_at.isoformat(),
    )


@router.post(
    "/{workspace_id}/entities",
    response_model=NetworkWorkspaceEntityRead,
    status_code=status.HTTP_201_CREATED,
)
def pin_entity_to_workspace(
    workspace_id: uuid.UUID,
    body: NetworkWorkspaceEntityPin,
    user: AuthUser = Depends(get_current_user),
) -> NetworkWorkspaceEntityRead:
    """Pin an entity to a network workspace.

    Same-project gate: workspace and entity must share project_id.
    Cross-project pinning would leak entity rows into a workspace
    whose viewers shouldn't see them.

    Idempotent — re-posting the same (workspace, entity) pair returns
    the existing pin rather than 409.

    Emits ``ENTITY -> NETWORK_WORKSPACE`` (edge_type ``placed_on``)
    so lineage walks downstream from an entity surface every
    network workspace where it's been pinned.
    """
    with get_session() as s:
        workspace = s.get(NetworkWorkspace, workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail="Network workspace not found")
        verify_asset_capability(
            s,
            project_id=workspace.project_id,
            asset_kind=AssetKind.NETWORK_WORKSPACE,
            asset_id=workspace.id,
            user=user,
            required_capability="asset.write.content",
            detail="Network workspace not found",
        )
        verify_project_irb_active(
            s,
            workspace.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            s,
            workspace.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        entity = s.get(Entity, body.entity_id)
        if entity is None or entity.project_id != workspace.project_id:
            # 404 not 403 — don't confirm an entity exists in a
            # different project.
            raise HTTPException(status_code=404, detail="Entity not found in this project")

        existing = s.scalars(
            select(NetworkWorkspaceEntity).where(
                NetworkWorkspaceEntity.workspace_id == workspace_id,
                NetworkWorkspaceEntity.entity_id == body.entity_id,
            )
        ).first()
        if existing is not None:
            return _read_pin(existing)

        actor_id = _actor_uuid(user)
        pin = NetworkWorkspaceEntity(
            tenant_id=workspace.tenant_id,
            workspace_id=workspace_id,
            entity_id=body.entity_id,
            created_by=actor_id,
        )
        s.add(pin)
        s.flush()

        # The pin and its lineage edge are the same operation. Commit
        # them atomically so a pinned entity cannot become invisible to
        # downstream lineage walks.
        record_edge(
            s,
            upstream_kind=AssetKind.ENTITY,
            upstream_id=body.entity_id,
            downstream_kind=AssetKind.NETWORK_WORKSPACE,
            downstream_id=workspace_id,
            edge_type="placed_on",
            tenant_id=workspace.tenant_id,
            created_by=actor_id,
            edge_metadata={"pin_id": str(pin.id), "entity_id": str(body.entity_id)},
            downstream_locator={
                "pin_id": str(pin.id),
                "entity_id": str(body.entity_id),
            },
        )
        s.commit()
        s.refresh(pin)

        return _read_pin(pin)


@router.get("/{workspace_id}/entities", response_model=list[NetworkWorkspaceEntityRead])
def list_pinned_entities(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> list[NetworkWorkspaceEntityRead]:
    """List entities pinned to a workspace, ordered by pin time."""
    with get_session() as s:
        workspace = s.get(NetworkWorkspace, workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail="Network workspace not found")
        verify_asset_capability(
            s,
            project_id=workspace.project_id,
            asset_kind=AssetKind.NETWORK_WORKSPACE,
            asset_id=workspace.id,
            user=user,
            required_capability="asset.read.metadata",
            detail="Network workspace not found",
        )
        verify_project_export_controls(
            s,
            workspace.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        rows = s.scalars(
            select(NetworkWorkspaceEntity)
            .where(NetworkWorkspaceEntity.workspace_id == workspace_id)
            .order_by(col(NetworkWorkspaceEntity.created_at).asc())
        ).all()
        # A pin on a merged-away entity presents the survivor that answers for
        # it now, once, at the earliest pin time.
        target_of = fold_targets(
            s, project_id=workspace.project_id, entity_ids=[row.entity_id for row in rows]
        )
        pins: dict[uuid.UUID, NetworkWorkspaceEntityRead] = {}
        for row in rows:
            target = target_of[row.entity_id]
            pins.setdefault(target, _read_pin(row, entity_id=target))
        return list(pins.values())


@router.delete(
    "/{workspace_id}/entities/{entity_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def unpin_entity_from_workspace(
    workspace_id: uuid.UUID,
    entity_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Remove a pinned entity from a workspace and its lineage edge.

    "What's pinned" and "what does this workspace cite via lineage"
    describe the same dependency — they must stay in sync. Mirrors
    the standard workspace reconcile pattern.
    """
    with get_session() as s:
        workspace = s.get(NetworkWorkspace, workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail="Network workspace not found")
        verify_asset_capability(
            s,
            project_id=workspace.project_id,
            asset_kind=AssetKind.NETWORK_WORKSPACE,
            asset_id=workspace.id,
            user=user,
            required_capability="asset.write.content",
            detail="Network workspace not found",
        )
        verify_project_irb_active(
            s,
            workspace.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            s,
            workspace.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )

        # The listing presents a merged-away entity's pin as its survivor, so
        # unpinning the survivor removes the pins stored under its members too.
        pinned_ids = ids_answering_for(s, entity_id=entity_id)
        pins = s.scalars(
            select(NetworkWorkspaceEntity).where(
                NetworkWorkspaceEntity.workspace_id == workspace_id,
                col(NetworkWorkspaceEntity.entity_id).in_(pinned_ids),
            )
        ).all()
        if not pins:
            return

        for pin in pins:
            s.delete(pin)

        edges = s.scalars(
            select(AssetEdge).where(
                AssetEdge.upstream_kind == AssetKind.ENTITY.value,
                col(AssetEdge.upstream_id).in_([pin.entity_id for pin in pins]),
                AssetEdge.downstream_kind == AssetKind.NETWORK_WORKSPACE.value,
                AssetEdge.downstream_id == workspace_id,
                AssetEdge.edge_type == "placed_on",
            )
        ).all()
        for edge in edges:
            s.delete(edge)
        s.commit()
