"""Conversation and message models for the research agent."""

import uuid
from datetime import datetime
from typing import List, Literal, Optional

from sqlalchemy import Boolean, CheckConstraint, Column, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.core.auth.api_key_origin import register_api_key_origin
from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin, utcnow

# Workspace kinds that can seed a chat. ``publication`` is the
# read-only snapshot case; the rest are live workspace entities
# whose current state is the seed.
WorkspaceKind = Literal[
    "document",
    "document_workspace",
    "network",
    "transform",
    "spreadsheet",
    "ontology",
    "app",
    "publication",
    "workflow_automation",
    "model_studio",
    "video",
]
WORKSPACE_KINDS: tuple[WorkspaceKind, ...] = (
    "document",
    "document_workspace",
    "network",
    "transform",
    "spreadsheet",
    "ontology",
    "app",
    "publication",
    "workflow_automation",
    "model_studio",
    "video",
)

# Soft cap on open workspace tabs per conversation. Both the HTTP
# CRUD endpoints and the agent's ``open_workspace_tab`` tool reject
# beyond this so neither code path can bypass the other. Picked to
# balance "the user never legitimately needs more" with "an
# adversarial loop can't fill the table."
MAX_OPEN_TABS_PER_CONVERSATION = 50

# Durable model replay state belongs to the server-side agent harness. It can
# contain system prompts, tool payloads, and opaque provider context, so no API
# or export serializer may expose these metadata fields.
NATIVE_MODEL_ADMISSIONS_KEY = "native_model_admissions"
INTERNAL_MESSAGE_METADATA_KEYS = frozenset(
    {"full_messages", "model_session_state", NATIVE_MODEL_ADMISSIONS_KEY}
)


class Conversation(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "conversations"

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            # SET NULL, not CASCADE: a conversation belongs to the person, not
            # to whichever branch was checked out when they opened it. Deleting a
            # branch used to delete the transcript with it, defeating the
            # CONVERSATION_PLANE_TABLES exclusion the purge honours (see 0404).
            ForeignKey("project_branches.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    title: Optional[str] = Field(default=None, max_length=500)
    starred: bool = Field(default=False, index=True)
    # Automation agent-node transcripts are durable audit records, not user
    # chats. Keep them directly addressable by id while excluding them from
    # normal chat discovery from the instant they are created.
    visible_in_chat_list: bool = Field(
        default=True,
        sa_column=Column(Boolean, nullable=False, server_default="true"),
    )
    # Lineage link for copy-on-open when the seed is a published artifact.
    # If a conversation is seeded from a publication and later publishes,
    # the new row gets ``parent_publication_id`` set so the publication
    # DAG grows naturally.
    seeded_from_artifact_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("published_datasets.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    # Polymorphic pointer to any workspace kind that seeded this chat.
    # No FK because the target table depends on ``seeded_workspace_kind``;
    # validation happens at the seed endpoint. On conversation load the
    # frontend opens the referenced workspace with its current state.
    seeded_workspace_kind: Optional[str] = Field(default=None, max_length=32)
    seeded_workspace_id: Optional[uuid.UUID] = Field(default=None, index=True)
    # Pointer to the currently-active workspace tab for this
    # conversation. NULL when no tabs are open. The FK uses
    # ``ON DELETE SET NULL`` (see migration 0166) so closing the active
    # tab transparently flips this to NULL and the application picks a
    # fallback.
    #
    # ``use_alter=True`` breaks the create/drop ordering cycle with
    # ``conversation_workspace_tabs.conversation_id`` (which FKs back
    # to this table). At the database level the cycle is benign — both
    # CASCADE/SET NULL resolve at runtime — but SQLAlchemy's topological
    # sort for create_all/drop_all needs the alter-table emission to
    # break the cycle.
    active_tab_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey(
                "conversation_workspace_tabs.id",
                ondelete="SET NULL",
                use_alter=True,
                name="fk_conversations_active_tab_id",
            ),
            nullable=True,
            index=True,
        ),
    )
    # Latest agent checklist/task plan for long-running work. This is a compact
    # state snapshot, not a message log; message metadata still records emitted
    # events for replay.
    agent_plan_state: Optional[dict] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    # API keys this row's work traces back to; see backend/core/auth/api_key_origin.py.
    origin_api_key_ids: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )


register_api_key_origin(Conversation)


class ConversationWorkspaceTab(UUIDMixin, ProjectBranchMixin, SQLModel, table=True):
    """A workspace tab within a single conversation.

    Tabs are an ordered list per conversation. ``closed_at`` soft-deletes
    a tab so the same workspace can re-enter the conversation later, and
    so the "recently closed" surface has a natural source. The unique
    indexes in 0166 are partial on ``closed_at IS NULL`` so soft-closed
    rows don't collide with new ones at the same slot or workspace.
    """

    __tablename__ = "conversation_workspace_tabs"

    # Overrides ProjectBranchMixin's CASCADE. That default is right for genuine
    # branch-scoped state -- a branch's working copies should die with it -- but
    # the conversation plane is exempt from branch scoping and must outlive the
    # branch it was opened in, or deleting a branch destroys the transcript
    # (see migration 0404).
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )

    __table_args__ = (
        CheckConstraint(
            "workspace_kind IN ("
            "'document', 'document_workspace', 'network', 'transform', "
            "'spreadsheet', 'ontology', 'publication', "
            "'workflow_automation', 'app', 'model_studio'"
            ", 'video'"
            ")",
            name="ck_conversation_workspace_tabs_kind",
        ),
        Index(
            "uq_conversation_workspace_tabs_position",
            "conversation_id",
            "position",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("closed_at IS NULL"),
        ),
        Index(
            "uq_conversation_workspace_tabs_workspace",
            "conversation_id",
            "workspace_kind",
            "workspace_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("closed_at IS NULL AND workspace_kind <> 'ontology'"),
        ),
    )

    conversation_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    position: int = Field(nullable=False)
    workspace_kind: str = Field(max_length=32, nullable=False)
    # No FK on workspace_id — same polymorphic pattern as
    # workspace_snapshots; the target table depends on workspace_kind.
    workspace_id: uuid.UUID = Field(nullable=False)
    opened_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"nullable": False},
    )
    closed_at: Optional[datetime] = Field(default=None)


class Message(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    __tablename__ = "messages"

    # Overrides ProjectBranchMixin's CASCADE. That default is right for genuine
    # branch-scoped state -- a branch's working copies should die with it -- but
    # the conversation plane is exempt from branch scoping and must outlive the
    # branch it was opened in, or deleting a branch destroys the transcript
    # (see migration 0404).
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )

    conversation_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    role: str = Field(max_length=20)  # "user", "assistant", "system"
    content: str = Field(sa_column=Column(Text))
    metadata_json: Optional[dict] = Field(default=None, sa_column=Column("metadata", JSONB))


class ConversationRead(SQLModel):
    id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: Optional[uuid.UUID]
    title: Optional[str]
    starred: bool = False
    created_at: datetime
    updated_at: datetime
    seeded_from_artifact_id: Optional[uuid.UUID] = None
    seeded_workspace_kind: Optional[WorkspaceKind] = None
    seeded_workspace_id: Optional[uuid.UUID] = None
    active_tab_id: Optional[uuid.UUID] = None
    #: Total messages in the conversation. Populated by the list
    #: endpoint via a single batched COUNT — kept off the model
    #: itself so a per-conversation lookup doesn't fan out into N+1
    #: queries on the chat sidebar's normal load path. ``None`` when
    #: the caller didn't request the enrichment (legacy clients).
    message_count: Optional[int] = None
    #: Timestamp of the most recent message in the conversation,
    #: separately from ``updated_at`` (which also bumps on rename /
    #: star). Lets the workspace-hub UI sort and
    #: label "12 messages · last reply 3h ago" without a follow-up
    #: per-conversation query.
    last_message_at: Optional[datetime] = None


class ConversationUpdate(SQLModel):
    """PATCH body for ``/research/conversations/{id}``.

    Every field is optional; only the ones supplied are applied. Used
    for rename (title) and star toggle (starred).
    """

    title: Optional[str] = None
    starred: Optional[bool] = None


class MessageRead(SQLModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    role: str
    content: str
    metadata_json: Optional[dict] = None
    created_at: datetime


class WorkspaceTabRead(SQLModel):
    """One open tab on a conversation.

    ``workspace_name`` is the target workspace's own name (resolved
    live from its row, not stored on the tab) so the tab strip can
    label tabs the way the user named them. ``None`` when the kind
    declares no name column or the row's name is blank — the client
    falls back to the workspace-kind label.
    """

    id: uuid.UUID
    conversation_id: uuid.UUID
    position: int
    workspace_kind: WorkspaceKind
    workspace_id: uuid.UUID
    workspace_name: Optional[str] = None
    opened_at: datetime
    is_active: bool = False


class WorkspaceTabCreate(SQLModel):
    """POST body for ``/research/conversations/{cid}/tabs``.

    ``workspace_id`` must reference an existing workspace of
    ``workspace_kind``. Create-then-open semantics for the agent's
    "make me a fresh workspace" flow are handled separately alongside
    the per-capability blank-workspace factories.
    """

    workspace_kind: WorkspaceKind
    workspace_id: uuid.UUID
    position: Optional[int] = None
    set_active: bool = True
    new_tab: bool = False


class WorkspaceTabReorder(SQLModel):
    """PATCH body for ``/research/conversations/{cid}/tabs/order``."""

    ordered_tab_ids: List[uuid.UUID]


class WorkspaceTabActivate(SQLModel):
    """PATCH body for ``/research/conversations/{cid}/tabs/active``."""

    tab_id: uuid.UUID


class WorkspaceTabsState(SQLModel):
    """Aggregate view of a conversation's open tabs + active pointer."""

    tabs: List[WorkspaceTabRead]
    active_tab_id: Optional[uuid.UUID] = None
