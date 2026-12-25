"""Conversation seed routes for opening artifacts and workspaces in research."""

from __future__ import annotations

import logging
import uuid
from typing import Optional, cast

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_access,
    verify_project_capability,
)
from backend.api.research.contracts import (
    ConversationLoadPayload,
    ConversationSeedPayload,
    FromArtifactRequest,
    FromWorkspaceRequest,
)
from backend.api.research.tabs import _list_open_tabs, _tabs_state
from backend.core.agent.workflow_automation.scope import (
    WORKFLOW_AUTOMATION_KIND,
    ensure_workflow_automation_definition,
    has_workflow_automation_reference,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.models.communications.conversations import (
    WORKSPACE_KINDS,
    Conversation,
    ConversationRead,
    WorkspaceKind,
)
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.publishing import PublishedDataset
from backend.models.workspaces.network import NetworkWorkspace
from backend.modules.assets import AssetKind

router = APIRouter()
logger = logging.getLogger(__name__)


def _resolve_workspace_seed(
    session,
    kind: WorkspaceKind,
    workspace_id: uuid.UUID,
    user: AuthUser,
) -> tuple[uuid.UUID, str, Optional[uuid.UUID]]:
    """Verify the seed exists, the caller can see it, and return
    ``(project_id, display_name, publication_parent_id)``.

    ``publication_parent_id`` is non-None only for ``publication``
    seeds; the lineage DAG on ``published_datasets.parent_publication_id``
    is populated from it when the chat later publishes.
    """
    if kind == "publication":
        row = session.get(PublishedDataset, workspace_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        verify_project_access(session, row.project_id, user, capability="asset.read.metadata")
        if row.visibility == "personal" and row.published_by != parse_actor(user):
            raise HTTPException(status_code=404, detail="Artifact not found")
        return row.project_id, row.label, row.id

    if kind == "network":
        net = session.get(NetworkWorkspace, workspace_id)
        if net is None:
            raise HTTPException(status_code=404, detail="Network workspace not found")
        verify_asset_capability(
            session,
            project_id=net.project_id,
            asset_kind=AssetKind.NETWORK_WORKSPACE,
            asset_id=net.id,
            user=user,
            required_capability="asset.read.metadata",
            detail="Network workspace not found",
        )
        return net.project_id, net.name, None

    if kind == "document_workspace":
        doc_ws = session.get(DocumentWorkspace, workspace_id)
        if doc_ws is None:
            raise HTTPException(status_code=404, detail="Document workspace not found")
        verify_asset_capability(
            session,
            project_id=doc_ws.project_id,
            asset_kind=AssetKind.DOCUMENT_WORKSPACE,
            asset_id=doc_ws.id,
            user=user,
            required_capability="asset.read.metadata",
            detail="Document workspace not found",
        )
        return doc_ws.project_id, doc_ws.name, None

    if kind == "transform":
        from backend.models.transforms.storage import Transform

        tr = session.get(Transform, workspace_id)
        if tr is None:
            raise HTTPException(status_code=404, detail="Transform not found")
        verify_asset_capability(
            session,
            project_id=tr.project_id,
            asset_kind=AssetKind.TRANSFORM,
            asset_id=tr.id,
            user=user,
            required_capability="asset.read.metadata",
            detail="Transform not found",
        )
        return tr.project_id, tr.display_name, None

    if kind == "spreadsheet":
        from backend.models.tables.spreadsheets import SpreadsheetWorkspace

        ws = session.get(SpreadsheetWorkspace, workspace_id)
        if ws is None:
            raise HTTPException(status_code=404, detail="Spreadsheet workspace not found")
        verify_asset_capability(
            session,
            project_id=ws.project_id,
            asset_kind=AssetKind.SPREADSHEET_WORKSPACE,
            asset_id=ws.id,
            user=user,
            required_capability="asset.read.metadata",
            detail="Spreadsheet workspace not found",
        )
        return ws.project_id, ws.name, None

    if kind == "ontology":
        from backend.modules.ontology.studio import resolve_studio_project

        project = resolve_studio_project(session, workspace_id, user, "ontology.workspace.read")
        return project.id, "Data Map", None

    if kind == "workflow_automation":
        definition = visible_scoped_row_or_none(
            session,
            ManagedPipelineDefinition,
            workspace_id,
        )
        if definition is None:
            raise HTTPException(status_code=404, detail="Pipeline not found")
        verify_asset_capability(
            session,
            project_id=definition.project_id,
            asset_kind=AssetKind.WORKFLOW_AUTOMATION,
            asset_id=definition.id,
            user=user,
            required_capability="asset.read.metadata",
            detail="Pipeline not found",
        )
        if not ensure_workflow_automation_definition(
            session,
            definition,
            allow_legacy_stamp=has_workflow_automation_reference(
                session,
                workspace_id,
            ),
        ):
            raise HTTPException(status_code=404, detail="Pipeline not found")
        if definition.workspace_kind != WORKFLOW_AUTOMATION_KIND:
            raise HTTPException(status_code=404, detail="Pipeline not found")
        return definition.project_id, definition.name, None

    return _resolve_registered_workspace_seed(session, kind, workspace_id, user)


@router.post(
    "/conversations/from-workspace",
    response_model=ConversationRead,
    status_code=status.HTTP_201_CREATED,
)
def create_conversation_from_workspace(
    body: FromWorkspaceRequest,
    user: AuthUser = Depends(get_current_user),
) -> ConversationRead:
    """Open a supported workspace in a new conversation. The conversation records the seed via
    ``seeded_workspace_kind`` + ``seeded_workspace_id``; the frontend
    uses these on load to open the referenced workspace. Publications
    additionally stamp ``seeded_from_artifact_id`` so the publication
    lineage DAG keeps working when the chat re-publishes.
    """
    return _create_conversation_from_workspace(body, user=user)


def _create_conversation_from_workspace(
    body: FromWorkspaceRequest,
    *,
    user: AuthUser,
) -> ConversationRead:
    if body.workspace_kind not in WORKSPACE_KINDS:
        raise HTTPException(status_code=422, detail="Invalid workspace_kind")

    actor_id = parse_actor(user)
    with get_session() as session:
        project_id, name, pub_parent_id = _resolve_workspace_seed(
            session, body.workspace_kind, body.workspace_id, user
        )
        if body.workspace_kind == "ontology":
            body.workspace_id = project_id
        verify_project_capability(
            session,
            project_id,
            user,
            "agent.use",
            detail="Project not found",
        )
        existing = session.exec(
            select(Conversation)
            .where(
                Conversation.project_id == project_id,
                Conversation.user_id == actor_id,
                Conversation.seeded_workspace_kind == body.workspace_kind,
                Conversation.seeded_workspace_id == body.workspace_id,
            )
            .order_by(col(Conversation.updated_at).desc())
            .limit(1)
        ).first()
        if existing is not None:
            return ConversationRead.model_validate(existing)
        title = body.title or f"From: {name}"
        conv = Conversation(
            project_id=project_id,
            user_id=actor_id,
            title=title,
            seeded_workspace_kind=body.workspace_kind,
            seeded_workspace_id=body.workspace_id,
            seeded_from_artifact_id=pub_parent_id,
            project_branch_id=current_project_branch_id(),
        )
        session.add(conv)
        session.commit()
        session.refresh(conv)
        logger.info(
            "Created conversation %s seeded from %s:%s",
            conv.id,
            body.workspace_kind,
            body.workspace_id,
        )
        return ConversationRead.model_validate(conv)


@router.post(
    "/conversations/from-artifact/{artifact_id}",
    response_model=ConversationRead,
    status_code=status.HTTP_201_CREATED,
)
def create_conversation_from_artifact(
    artifact_id: uuid.UUID,
    body: FromArtifactRequest,
    user: AuthUser = Depends(get_current_user),
) -> ConversationRead:
    """Thin back-compat wrapper over ``/from-workspace`` for clients
    still calling the artifact-specific endpoint. New callers should
    use the generalized endpoint directly.
    """
    return _create_conversation_from_workspace(
        body=FromWorkspaceRequest(
            workspace_kind="publication",
            workspace_id=artifact_id,
            title=body.title,
        ),
        user=user,
    )


@router.get(
    "/conversations/{conversation_id}/seed",
    response_model=ConversationLoadPayload,
)
def get_conversation_seed(
    conversation_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ConversationLoadPayload:
    """Return the conversation's accessible open tabs + (when no tabs) the seed.

    Replaces the legacy single-pointer + initial_data shape: the
    frontend used to receive a fully-resolved workspace payload here
    and feed it to ``useWorkspaceState.openWorkspace``. Now each open
    tab is a row in ``conversation_workspace_tabs`` and the frontend
    hydrates each tab's panel via the per-workspace render path. This
    endpoint just delivers the tab list.
    """
    actor_id = parse_actor(user)
    with get_session() as session:
        conv = session.get(Conversation, conversation_id)
        if conv is None or conv.user_id != actor_id:
            raise HTTPException(status_code=404, detail="Conversation not found")
        verify_project_access(session, conv.project_id, user, capability="agent.use")

        open_tabs = _list_open_tabs(session, conversation_id)
        if open_tabs:
            state = _tabs_state(session, conv, open_tabs, user)
            return ConversationLoadPayload(
                tabs=state.tabs,
                active_tab_id=state.active_tab_id,
                seed=None,
            )

        # No tabs yet — surface the create-time seed for materialization.
        if not conv.seeded_workspace_kind or not conv.seeded_workspace_id:
            return ConversationLoadPayload(tabs=[], active_tab_id=None, seed=None)

        try:
            _resolve_workspace_seed(
                session,
                cast(WorkspaceKind, conv.seeded_workspace_kind),
                conv.seeded_workspace_id,
                user,
            )
        except HTTPException:
            return ConversationLoadPayload(tabs=[], active_tab_id=None, seed=None)

        return ConversationLoadPayload(
            tabs=[],
            active_tab_id=None,
            seed=ConversationSeedPayload(
                workspace_kind=conv.seeded_workspace_kind,  # type: ignore[arg-type]
                workspace_id=conv.seeded_workspace_id,
            ),
        )


def _resolve_registered_workspace_seed(
    session,
    kind: WorkspaceKind,
    workspace_id: uuid.UUID,
    user: AuthUser,
) -> tuple[uuid.UUID, str, None]:
    from backend.core.registry import get_workspace_module_by_kind

    module = get_workspace_module_by_kind(kind)
    if module is None or not module.chat_seedable:
        raise HTTPException(status_code=422, detail=f"Unknown workspace kind: {kind}")
    project_id = module.project_resolver(session, workspace_id, user)
    workspace = session.get(module.model_loader(), workspace_id)
    if workspace is None or getattr(workspace, "archived_at", None) is not None:
        raise HTTPException(status_code=404, detail=f"{module.display_name} not found")
    display_name = getattr(workspace, module.name_column, module.display_name)
    return project_id, str(display_name), None
