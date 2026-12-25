"""Conversation CRUD and list routes for the research API."""

from __future__ import annotations

import uuid
from dataclasses import asdict
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import col, select

import backend.core.agent.steering as steering
from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.api.research.contracts import (
    AgentProjectAssetCreate,
    AgentProjectAssetRead,
    ApprovalDecisionRequest,
    ApprovalDecisionResponse,
    CreateConversationRequest,
    EgressAllowlistUpdate,
    PendingApproval,
    SteerRequest,
    SteerResponse,
)
from backend.core.agent import approvals
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.core.sandbox.egress_policy import (
    project_egress_allowlist,
    set_project_egress_allowlist,
)
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, EmitterEnvelope
from backend.models.automation import AgentProjectAsset
from backend.models.communications.conversations import (
    Conversation,
    ConversationRead,
    ConversationUpdate,
    ConversationWorkspaceTab,
    Message,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage.service.edges import record_edge

router = APIRouter()


@router.post("/conversations", response_model=ConversationRead)
def create_conversation(
    body: CreateConversationRequest,
    user: AuthUser = Depends(get_current_user),
) -> ConversationRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        project = verify_project_access(session, body.project_id, user, capability="agent.use")
        conv = Conversation(
            tenant_id=project.tenant_id,
            project_id=body.project_id,
            user_id=actor_id,
            title=body.title,
            project_branch_id=current_project_branch_id(),
        )
        session.add(conv)
        session.commit()
        session.refresh(conv)
        return ConversationRead.model_validate(conv)


@router.patch("/conversations/{conversation_id}", response_model=ConversationRead)
def update_conversation(
    conversation_id: uuid.UUID,
    body: ConversationUpdate,
    user: AuthUser = Depends(get_current_user),
) -> ConversationRead:
    """Rename or star a conversation.

    Only the fields explicitly set on the request body are applied -- so
    a rename doesn't clobber the starred flag and vice versa.
    """
    actor_id = parse_actor(user)
    with get_session() as session:
        conv = session.exec(
            select(Conversation).where(Conversation.id == conversation_id)
        ).one_or_none()
        if conv is None or conv.user_id != actor_id:
            raise HTTPException(status_code=404, detail="Conversation not found")
        verify_project_access(session, conv.project_id, user, capability="agent.use")

        data = body.model_dump(exclude_unset=True)
        if "title" in data:
            raw = data["title"]
            title = raw.strip() if isinstance(raw, str) else None
            # Clamp to the column's max_length so a pathological paste
            # can't explode the row.
            conv.title = title[:500] if title else None
        if "starred" in data:
            conv.starred = bool(data["starred"])
        session.add(conv)
        session.commit()
        session.refresh(conv)
        return ConversationRead.model_validate(conv)


@router.get("/conversations/{conversation_id}/metadata", response_model=ConversationRead)
def get_conversation_metadata(
    conversation_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ConversationRead:
    """Return conversation metadata without loading the transcript."""
    actor_id = parse_actor(user)
    with get_session() as session:
        conv = session.exec(
            select(Conversation).where(Conversation.id == conversation_id)
        ).one_or_none()
        if conv is None or conv.user_id != actor_id:
            raise HTTPException(status_code=404, detail="Conversation not found")
        verify_project_access(session, conv.project_id, user, capability="agent.use")
        return ConversationRead.model_validate(conv)


@router.get(
    "/conversations/{conversation_id}/assets",
    response_model=list[AgentProjectAssetRead],
)
def list_conversation_assets(
    conversation_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> list[AgentProjectAssetRead]:
    with get_session() as session:
        conv = _conversation_for_owner(session, conversation_id, user)
        assets = session.exec(
            select(AgentProjectAsset)
            .where(AgentProjectAsset.project_id == conv.project_id)
            .where(AgentProjectAsset.conversation_id == conv.id)
            .order_by(col(AgentProjectAsset.created_at).desc())
        ).all()
        return [_agent_project_asset_read(asset) for asset in assets]


@router.post(
    "/conversations/{conversation_id}/assets",
    response_model=AgentProjectAssetRead,
    status_code=201,
)
def promote_conversation_asset(
    conversation_id: uuid.UUID,
    body: AgentProjectAssetCreate,
    user: AuthUser = Depends(get_current_user),
) -> AgentProjectAssetRead:
    with get_session() as session:
        conv = _conversation_for_owner(session, conversation_id, user)
        display_name = body.display_name.strip()
        if not display_name:
            raise HTTPException(status_code=422, detail="display_name is required")
        _verify_asset_project(
            session,
            project_id=conv.project_id,
            asset_kind=body.asset_kind,
            asset_id=body.asset_id,
        )
        existing = session.exec(
            select(AgentProjectAsset)
            .where(AgentProjectAsset.project_id == conv.project_id)
            .where(AgentProjectAsset.conversation_id == conv.id)
            .where(AgentProjectAsset.asset_kind == body.asset_kind)
            .where(AgentProjectAsset.asset_id == body.asset_id)
        ).first()
        if existing is not None:
            existing.display_name = display_name
            existing.summary = body.summary
            existing.metadata_json = body.metadata_json
            session.add(existing)
            _record_conversation_attachment_lineage(
                session,
                conv=conv,
                asset_kind=body.asset_kind,
                asset_id=body.asset_id,
                user=user,
                metadata=body.metadata_json,
            )
            session.commit()
            session.refresh(existing)
            return _agent_project_asset_read(existing)

        asset = AgentProjectAsset(
            tenant_id=conv.tenant_id,
            project_id=conv.project_id,
            conversation_id=conv.id,
            asset_kind=body.asset_kind,
            asset_id=body.asset_id,
            display_name=display_name,
            summary=body.summary,
            metadata_json=body.metadata_json,
            created_by=uuid.UUID(str(user.user_id)),
        )
        session.add(asset)
        _record_conversation_attachment_lineage(
            session,
            conv=conv,
            asset_kind=body.asset_kind,
            asset_id=body.asset_id,
            user=user,
            metadata=body.metadata_json,
        )
        session.commit()
        session.refresh(asset)
        return _agent_project_asset_read(asset)


@router.post(
    "/conversations/{conversation_id}/steer",
    response_model=SteerResponse,
    status_code=202,
)
def steer_conversation(
    conversation_id: uuid.UUID,
    body: SteerRequest,
    user: AuthUser = Depends(get_current_user),
) -> SteerResponse:
    """Queue a steering message for the conversation's live agent run.

    The running loop drains the queue at the top of its next iteration
    and injects the text as a user turn, so the operator can redirect
    the agent without killing the run. Returns 404 when no run is
    active (e.g. it ended between the operator's submit and this POST);
    the client then falls back to its local queue-and-resubmit path.

    Ordering matters: enqueue first, persist second. If the run ends
    mid-request the enqueue raises and nothing is persisted, so the
    client's fallback resubmission cannot duplicate the message in the
    transcript.
    """
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="text is required")
    with get_session() as session:
        conv = _conversation_for_owner(session, conversation_id, user)
        try:
            entry = steering.enqueue_steering_message(conv.id, text)
        except steering.NoActiveRunError as exc:
            raise HTTPException(
                status_code=404, detail="No active run for this conversation"
            ) from exc
        # Persist as a normal user message so a transcript reload shows
        # the interjection in order; ``steering: true`` lets the client
        # render the steering affordance on replay.
        msg = Message(
            conversation_id=conv.id,
            role="user",
            content=text,
            metadata_json={"steering": True},
        )
        session.add(msg)
        session.commit()
        session.refresh(msg)
        return SteerResponse(
            status="queued",
            message_id=msg.id,
            created_at=entry["created_at"],
        )


@router.get(
    "/conversations/{conversation_id}/approvals",
    response_model=list[PendingApproval],
)
def list_pending_approvals(
    conversation_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> list[PendingApproval]:
    """Prompts this conversation is still blocked on.

    Lets a client that reconnected mid-prompt re-render it instead of
    showing a run that appears hung.
    """
    with get_session() as session:
        conv = _conversation_for_owner(session, conversation_id, user)
    return [
        PendingApproval(**asdict(request))
        for request in approvals.pending_for_conversation(conv.id)
        # conversation_id is on the envelope but not on the wire shape;
        # the caller already knows which conversation it asked about.
        if request.conversation_id == str(conv.id)
    ]


@router.post(
    "/conversations/{conversation_id}/approvals/{request_id}",
    response_model=ApprovalDecisionResponse,
)
def decide_approval(
    conversation_id: uuid.UUID,
    request_id: str,
    body: ApprovalDecisionRequest,
    user: AuthUser = Depends(get_current_user),
) -> ApprovalDecisionResponse:
    """Answer a pending approval, releasing the blocked tool call.

    Ownership is checked against the conversation before the decision is
    recorded: the request id alone is a bearer token for applying a write
    somebody else's agent is waiting on, and it travels through the
    client where it is guessable only by whoever already saw the prompt.
    """
    with get_session() as session:
        conv = _conversation_for_owner(session, conversation_id, user)
        pending = {request.request_id for request in approvals.pending_for_conversation(conv.id)}
    if request_id not in pending:
        # Covers both "never existed" and "belongs to another
        # conversation"; distinguishing them would leak whether an id is
        # real to someone probing.
        raise HTTPException(status_code=404, detail="No such pending approval")
    try:
        approvals.resolve(request_id, decision=body.decision, decided_by=str(user.user_id))
    except approvals.UnknownApprovalError as exc:
        # Raced with a timeout or a run teardown between the check above
        # and here.
        raise HTTPException(status_code=409, detail="Approval is no longer pending") from exc
    return ApprovalDecisionResponse(status="recorded", request_id=request_id)


@router.get("/projects/{project_id}/egress-allowlist", response_model=list[str])
def get_egress_allowlist(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> list[str]:
    """Hosts sandboxed code may reach in this project without a prompt."""
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="agent.use")
    return sorted(project_egress_allowlist(get_session, project_id))


@router.put("/projects/{project_id}/egress-allowlist", response_model=list[str])
def put_egress_allowlist(
    project_id: uuid.UUID,
    body: EgressAllowlistUpdate,
    user: AuthUser = Depends(get_current_user),
) -> list[str]:
    """Replace the project's egress allowlist.

    Requires ``project.egress.write``: this is the whole authority for what an unattended run
    may reach, so widening it is a governance act rather than a
    per-conversation convenience.
    """
    with get_session() as session:
        verify_project_capability(
            session,
            project_id,
            user,
            "project.egress.write",
            detail="Project not found",
        )
    return sorted(set_project_egress_allowlist(get_session, project_id, body.hosts))


def _conversation_for_owner(session, conversation_id: uuid.UUID, user: AuthUser) -> Conversation:
    conv = session.exec(
        select(Conversation).where(Conversation.id == conversation_id)
    ).one_or_none()
    if conv is None or str(conv.user_id) != str(user.user_id):
        raise HTTPException(status_code=404, detail="Conversation not found")
    verify_project_access(session, conv.project_id, user, capability="agent.use")
    return conv


def _agent_project_asset_read(asset: AgentProjectAsset) -> AgentProjectAssetRead:
    from backend.core.agent.agent_project_assets import _use_for

    return AgentProjectAssetRead.model_validate(
        {
            "id": asset.id,
            "project_id": asset.project_id,
            "conversation_id": asset.conversation_id,
            "asset_kind": asset.asset_kind,
            "asset_id": asset.asset_id,
            "display_name": asset.display_name,
            "summary": asset.summary,
            "metadata_json": asset.metadata_json or {},
            "use_for": _use_for(asset.asset_kind, asset.metadata_json or {}),
        }
    )


def _verify_asset_project(
    session,
    *,
    project_id: uuid.UUID,
    asset_kind: str,
    asset_id: uuid.UUID,
) -> None:
    if asset_kind == "document":
        from backend.models.documents.documents import Document

        asset = session.get(Document, asset_id)
    elif asset_kind == "file":
        from backend.models.file_asset import FileAsset

        asset = visible_scoped_row_or_none(session, FileAsset, asset_id)
    elif asset_kind == "datatable":
        from backend.models.tables.data_tables import DataTable

        asset = visible_scoped_row_or_none(session, DataTable, asset_id)
    else:
        raise HTTPException(status_code=422, detail="Unsupported asset kind")
    if asset is None or asset.project_id != project_id:
        raise HTTPException(status_code=404, detail="Asset not found")


def _record_conversation_attachment_lineage(
    session,
    *,
    conv: Conversation,
    asset_kind: str,
    asset_id: uuid.UUID,
    user: AuthUser,
    metadata: dict | None,
) -> None:
    project = session.get(Project, conv.project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    tenant_id = project.tenant_id

    record_edge(
        session,
        upstream_kind=AssetKind.CONVERSATION,
        upstream_id=conv.id,
        downstream_kind=AssetKind(asset_kind),
        downstream_id=asset_id,
        edge_type="generated_from",
        tenant_id=tenant_id,
        created_by=uuid.UUID(str(user.user_id)),
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_USER_DIRECT,
            user_id=uuid.UUID(str(user.user_id)),
            conversation_id=conv.id,
            tool_name="chat_attachment",
            extra={
                "attachment_source": (metadata or {}).get("source") or "chat_upload",
            },
        ),
        edge_metadata={
            "display_surface": "research_chat",
            "attachment": True,
            "attachment_source": (metadata or {}).get("source") or "chat_upload",
        },
    )


@router.get("/conversations", response_model=list[ConversationRead])
def list_conversations(
    project_id: uuid.UUID = Query(...),
    workspace_id: Optional[uuid.UUID] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> list[ConversationRead]:
    """Return the caller's conversations in a project.

    When ``workspace_id`` is supplied, narrow to only conversations
    that touched that workspace — either as the original seed
    (``seeded_workspace_id``) or as an open / previously-open tab
    (``conversation_workspace_tabs.workspace_id``). Replaces the
    legacy ``current_workspace_id`` filter; the tabs table covers
    both the active and inactive cases.

    The response always carries ``message_count`` + ``last_message_at``;
    both come from a single batched aggregate over ``messages`` keyed
    by the page's conversation ids, so the chat sidebar's typical
    20-50-row load adds one extra round-trip instead of N.
    """
    from sqlalchemy import exists, func, or_

    actor_id = parse_actor(user)
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="agent.use")
        stmt = (
            select(Conversation)
            .where(
                Conversation.project_id == project_id,
                Conversation.user_id == actor_id,
                col(Conversation.visible_in_chat_list).is_(True),
            )
            # Starred first so the sidebar can render them in a
            # separate section without a second round-trip; then
            # ordinary recency order.
            .order_by(
                col(Conversation.starred).desc(),
                col(Conversation.updated_at).desc(),
            )
            .limit(50)
        )
        if workspace_id is not None:
            tab_exists = exists(
                select(1).where(
                    col(ConversationWorkspaceTab.conversation_id) == Conversation.id,
                    col(ConversationWorkspaceTab.workspace_id) == workspace_id,
                )
            )
            stmt = stmt.where(
                or_(
                    col(Conversation.seeded_workspace_id) == workspace_id,
                    tab_exists,
                )
            )
        convs = list(session.execute(stmt).scalars().all())

        # Single batched aggregate: one row per conversation_id with
        # COUNT(*) + MAX(created_at). Avoids the N+1 trap of querying
        # messages once per conversation when rendering the hub or
        # the sidebar's enriched list.
        conv_ids = [c.id for c in convs]
        stats: dict[uuid.UUID, tuple[int, Optional[datetime]]] = {}
        if conv_ids:
            agg_stmt = (
                select(
                    Message.conversation_id,
                    func.count().label("message_count"),
                    func.max(Message.created_at).label("last_message_at"),
                )
                .where(col(Message.conversation_id).in_(conv_ids))
                .group_by(col(Message.conversation_id))
            )
            for row in session.execute(agg_stmt).all():
                stats[row[0]] = (int(row[1]), row[2])

        out: list[ConversationRead] = []
        for c in convs:
            count, last_at = stats.get(c.id, (0, None))
            payload = ConversationRead.model_validate(c).model_copy(
                update={"message_count": count, "last_message_at": last_at}
            )
            out.append(payload)
        return out
