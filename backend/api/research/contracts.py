"""Request and response contracts for research API routes."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from backend.models.communications.conversations import (
    WorkspaceKind,
    WorkspaceTabRead,
)


class ResearchCapabilities(BaseModel):
    agent_configured: bool
    agent_detail: str | None = None
    embeddings_configured: bool
    embeddings_detail: str | None = None
    # Set when the workspace must connect its own AI before chatting: the
    # page where its administrators do that.
    ai_settings_path: str | None = None


class StreamRequest(BaseModel):
    question: str
    project_id: uuid.UUID
    conversation_id: Optional[uuid.UUID] = None
    hidden_user_message: bool = False
    resume_checkpoint: bool = False
    attachment_asset_ids: list[uuid.UUID] = Field(default_factory=list)
    project_branch_id: Optional[uuid.UUID] = None
    run_to_completion: bool = False
    goal_objective: Optional[str] = Field(default=None, max_length=4_000)
    # Chat defaults to AUTO. The operator can still choose PLAN or APPROVE
    # in the composer, and explicit request values remain authoritative.
    permission_mode: Literal["plan", "approve", "auto"] = "auto"
    # Provider-qualified model choice (provider:model_id). Unqualified legacy
    # choices must identify exactly one registered model. Unavailable or
    # ambiguous choices are rejected rather than switching providers.
    model_id: Optional[str] = Field(default=None, max_length=321)

    @model_validator(mode="after")
    def validate_resume(self) -> "StreamRequest":
        if self.resume_checkpoint:
            if self.conversation_id is None:
                raise ValueError("Resuming requires an existing conversation")
            if self.attachment_asset_ids or self.run_to_completion or self.goal_objective:
                raise ValueError("A resumed run cannot replace its input or goal")
        return self


class AgentModelOption(BaseModel):
    """A model the operator may pick for an agent run.

    Deliberately not the admin ``LLMModelRead``: that one is behind
    ``require_system_admin`` and exposes registry bookkeeping (source,
    pricing, tenant) an operator picking a model has no business seeing.
    """

    provider: str
    model_id: str
    display_name: str
    context_window: Optional[int] = None
    supports_vision: bool = False
    # True for whichever model a run would use if none is chosen, so the
    # picker can show the default rather than an arbitrary first entry.
    is_default: bool = False
    # Who pays for a run on it in this organization: ``included`` (Lodge's
    # credits), ``own_key`` (the organization's own provider key) or
    # ``unavailable`` (nothing can, so a run would be refused).
    funding: Literal["included", "own_key", "unavailable"] = "included"


class ResumeGoalRequest(BaseModel):
    # Zero means "remove the cap and resume unbounded"; see resume_goal.
    additional_token_budget: Optional[int] = Field(
        default=None,
        ge=0,
        le=2**63 - 1,
    )


class CreateConversationRequest(BaseModel):
    project_id: uuid.UUID
    title: Optional[str] = None


class SteerRequest(BaseModel):
    """Operator message for a conversation's currently running agent."""

    text: str


class SteerResponse(BaseModel):
    """Acknowledgement that a steering message was queued for the live run."""

    status: Literal["queued"]
    message_id: uuid.UUID
    created_at: str


class ApprovalDecisionRequest(BaseModel):
    """The operator's answer to a pending approval prompt."""

    decision: Literal["approve_once", "approve_session", "deny"]


class ApprovalDecisionResponse(BaseModel):
    status: Literal["recorded"]
    request_id: str


class PendingApproval(BaseModel):
    """A prompt still waiting on an answer.

    Served so a client that reloaded mid-prompt can re-render it. Without
    this the run looks hung: the tool is still blocked, but the event
    that explained why has scrolled out of a stream the client no longer
    has.
    """

    request_id: str
    kind: str
    subject: str
    reason: str
    created_at: str
    tool: str = ""
    details: list[dict[str, str]] = Field(default_factory=list)
    reversible: bool = True


class FromArtifactRequest(BaseModel):
    title: Optional[str] = None


class FromWorkspaceRequest(BaseModel):
    workspace_kind: WorkspaceKind
    workspace_id: uuid.UUID
    title: Optional[str] = None


class ConversationSeedPayload(BaseModel):
    """Workspace seed for a conversation that has no open tabs yet.

    Both fields null when the conversation has no seed. The frontend
    POSTs to ``/tabs`` with this pair to materialize the seed as the
    first tab.
    """

    workspace_kind: Optional[WorkspaceKind] = None
    workspace_id: Optional[uuid.UUID] = None


class ConversationLoadPayload(BaseModel):
    """Combined load shape for opening a conversation.

    On first load the frontend gets all open tabs in one round-trip,
    plus the active-tab pointer. ``seed`` is non-null only when the
    conversation has no open tabs and a ``seeded_workspace_*`` was
    set at create time — the frontend then materializes the seed as
    the first tab via ``POST /tabs``.
    """

    tabs: list[WorkspaceTabRead]
    active_tab_id: Optional[uuid.UUID] = None
    seed: Optional[ConversationSeedPayload] = None


class AgentProjectAssetCreate(BaseModel):
    asset_kind: str
    asset_id: uuid.UUID
    display_name: str = Field(min_length=1, max_length=256)
    summary: Optional[str] = Field(default=None, max_length=4096)
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class AgentProjectAssetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    conversation_id: Optional[uuid.UUID] = None
    asset_kind: str
    asset_id: uuid.UUID
    display_name: str
    summary: Optional[str] = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    use_for: Optional[str] = None


class EgressAllowlistUpdate(BaseModel):
    """Replace a project's sandbox egress allowlist."""

    hosts: list[
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, min_length=1, max_length=253),
        ]
    ] = Field(default_factory=list, max_length=500)
