"""What a person's portability export and erasure cover: one entry per user reference.

Every user-FK column in the schema maps to an :class:`ExportSpec`. Adding a
user-owned entity means appending one entry here; ``user_export`` builds the
bundle from it and ``user_erasure`` erases by it. The administrative export
keeps a frozen copy (``backend/migrations/sql/0738_admin_export_manifest.json``)
that only grows at the end, so new entries are appended last.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Literal, Optional

from sqlmodel import Session, col, select

from backend.models.access.api_keys import ApiKey
from backend.models.access.email_change_requests import EmailChangeRequest
from backend.models.access.groups import Group, GroupMember, ProjectGroupMember
from backend.models.access.requests import AccessRequest
from backend.models.access.users import User
from backend.models.assets.custom_fields import AssetCustomFieldValue
from backend.models.assets.edges import AssetEdge
from backend.models.assets.notes import AssetNote
from backend.models.assets.permissions import AssetPermission
from backend.models.assets.sync_previews import ConnectorSyncPreview
from backend.models.assets.tags import AssetTag
from backend.models.assets.versions import AssetVersion
from backend.models.audit.logs import AuditLog
from backend.models.communications.broadcast_messages import BroadcastMessage
from backend.models.communications.conversations import Conversation, Message
from backend.models.communications.email_digest_prefs import EmailDigestPref
from backend.models.communications.notification_subscriptions import NotificationSubscription
from backend.models.communications.notifications import Notification
from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.documents.reports import Report
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.models.search.clicks import SearchClickEvent
from backend.models.search.queries import SearchQuery
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.models.usage.token_usage import TokenUsage
from backend.models.workspaces.snapshots import WorkspaceSnapshot

# Erasure strategies. Each manifest entry declares
# what happens to matching rows when the user is erased:
#
# - ``delete`` — drop the row entirely (default, correct for
#   personal data: api_keys, conversations, notifications,
#   telemetry).
# - ``nullify`` — set the user-FK column to NULL, keep the row.
#   Requires the column to be NULLABLE. Correct for
#   attribution-only references on records that survive the
#   user (AssetTag.created_by, Report.created_by).
# - ``reassign`` — set the user-FK column to the caller-supplied
#   ``heir_user_id``. Required for NOT-NULL columns on records
#   that must survive (``Project.owner_id``).
# - ``retain`` — do nothing. Used where erasure conflicts with
#   another legal/technical obligation (audit_log, domain_events
#   — GDPR Art 17(3) legal-claims exemption + the audit hash
#   chain requires the actor fields to stay immutable or the
#   chain breaks).
EraseStrategy = Literal["delete", "nullify", "reassign", "retain"]


@dataclass(frozen=True)
class ExportSpec:
    """One entry in the export manifest.

    ``label`` is the key under which matching rows are returned
    — a single model can appear multiple times with different
    ``column``s (e.g. ``AccessRequest.requested_by`` vs
    ``AccessRequest.decided_by``) so each role is clearly
    separated in the bundle.

    ``exclude`` drops per-column values from the serialized
    output. Use for secret-bearing columns that the normal
    read-schema excludes (``User.hashed_password``,
    ``WebhookSubscription.secret`` — each of which has its
    own ``Read`` model that omits these, but the blanket
    ``model_dump(mode="json")`` on the ORM row bypasses those
    read models). A portability export must ship EVERYTHING
    the user owns; it must NEVER ship credentials they already
    had access to ONCE.

    ``custom_query`` overrides the default ``col == user_id``
    filter for entries that don't fit the simple single-column
    pattern (e.g. ``Message`` rows scoped through
    ``Conversation.user_id``). Signature: ``(session, user_id)
    -> Iterable[model]``. When set, ``column`` may be empty.
    """

    model: type
    column: str
    label: str
    exclude: frozenset[str] = frozenset()
    custom_query: Optional[Any] = None
    erase: EraseStrategy = "delete"


# ----------------------------------------------------------------------
# The manifest. Every user-FK in the schema gets one entry here.
# When a new user-referencing column is added later, append
# a spec and the erasure flow automatically picks it up.
# ----------------------------------------------------------------------
def _messages_for_user(session: Session, user_id: uuid.UUID):
    """Messages don't carry user_id directly — they're scoped
    through ``Conversation.user_id``. Returns every message in
    a conversation the user authored. For GDPR portability,
    the chat content is arguably the most user-relevant
    payload, so it MUST be in the bundle even though it lives
    one hop away.
    """
    stmt = (
        select(Message)
        .join(Conversation, col(Message.conversation_id) == col(Conversation.id))
        .where(Conversation.user_id == user_id)
    )
    return session.scalars(stmt).all()


EXPORT_MANIFEST: tuple[ExportSpec, ...] = (
    # 1. The user's own row. Exclude credentials — there's a
    # ``UserRead`` schema that drops these in normal API
    # surfaces; the export sidesteps it by construction.
    # ``erase="retain"`` in the manifest: the erase executor
    # special-cases the User row + deletes it FINAL (after all
    # child refs are cleared), not mid-iteration.
    ExportSpec(
        model=User,
        column="id",
        label="user",
        exclude=frozenset({"hashed_password", "external_id"}),
        erase="retain",
    ),
    # 2. Content the user owns / authored.
    #
    # Projects + Published datasets are the "survive-the-user"
    # category: owner_id / published_by are NOT NULL, and both
    # records are institutional assets that mustn't vanish on
    # researcher departure. ``reassign`` transfers them to the
    # caller-provided heir (another admin).
    ExportSpec(
        model=Project,
        column="owner_id",
        label="owned_projects",
        erase="reassign",
    ),
    ExportSpec(
        model=PublishedDataset,
        column="published_by",
        label="published_datasets",
        erase="reassign",
    ),
    # Messages scoped through Conversation — the chat content
    # the user actually authored. Custom query since Message
    # has no direct user_id column. Listed BEFORE Conversation
    # so the delete phase drops child messages first; the
    # Message → Conversation FK has no ON DELETE CASCADE, so
    # conversation-first ordering would raise on the still-
    # referenced Message rows.
    ExportSpec(
        model=Message,
        column="",
        label="messages",
        custom_query=_messages_for_user,
        erase="delete",
    ),
    ExportSpec(model=Conversation, column="user_id", label="conversations"),
    ExportSpec(model=ApiKey, column="user_id", label="api_keys"),
    ExportSpec(
        model=WebhookSubscription,
        column="user_id",
        label="webhook_subscriptions",
        exclude=frozenset({"secret"}),
    ),
    ExportSpec(
        model=WorkspaceSnapshot,
        column="created_by",
        label="workspace_snapshots",
        erase="nullify",
    ),
    # 3. Audit + activity stream. **RETAINED** — Art 17(3)(b)
    # "legal obligation" + 17(3)(e) "legal claims" exemption
    # for compliance/audit record retention. The audit hash
    # chain over audit_log canonicalizes ``actor_user_id`` +
    # ``actor_email``, so nullifying would break the chain on
    # every row referencing this user. Pseudonymization via a
    # separate mapping table is a dedicated follow-up; for now
    # the erasure response explicitly lists these as retained.
    ExportSpec(
        model=AuditLog,
        column="actor_user_id",
        label="audit_entries_as_actor",
        erase="retain",
    ),
    ExportSpec(
        model=DomainEvent,
        column="actor_id",
        label="domain_events_as_actor",
        erase="retain",
    ),
    ExportSpec(
        model=IngestionJob,
        column="started_by",
        label="jobs_started",
    ),
    ExportSpec(
        model=ConnectorSyncPreview,
        column="requested_by",
        label="sync_previews_requested",
        erase="nullify",
    ),
    ExportSpec(
        model=TokenUsage,
        column="user_id",
        label="token_usage",
        # Anonymize for billing continuity — aggregates stay,
        # attribution removed. TokenUsage.user_id is nullable.
        erase="nullify",
    ),
    # 4. Cross-cutting metadata created by the user. Nullify
    # ``created_by`` / ``updated_by`` on rows that belong to the
    # project, not the user — the user's identity is stripped
    # but the row (tag, note, version, etc.) remains attached
    # to its parent asset.
    ExportSpec(
        model=AssetTag,
        column="created_by",
        label="asset_tags_created",
        erase="nullify",
    ),
    ExportSpec(
        model=AssetNote,
        column="updated_by",
        label="asset_notes_authored",
        erase="nullify",
    ),
    ExportSpec(
        model=AssetVersion,
        column="created_by",
        label="asset_versions_created",
        erase="nullify",
    ),
    ExportSpec(
        model=AssetEdge,
        column="created_by",
        label="asset_edges_created",
        erase="nullify",
    ),
    ExportSpec(
        model=DataQualityRule,
        column="created_by",
        label="quality_rules_created",
        erase="nullify",
    ),
    ExportSpec(
        model=GlossaryTerm,
        column="owner_id",
        label="glossary_terms_owned",
        # owner_id is nullable on GlossaryTerm; anonymize.
        erase="nullify",
    ),
    ExportSpec(
        model=Report,
        column="created_by",
        label="reports_created",
        erase="nullify",
    ),
    ExportSpec(
        model=BroadcastMessage,
        column="created_by",
        label="broadcasts_created",
        erase="nullify",
    ),
    ExportSpec(
        model=AssetCustomFieldValue,
        column="updated_by",
        label="custom_field_values_authored",
        erase="nullify",
    ),
    # 5. Permission / membership — the user IS the subject, so
    # membership rows vanish. ``added_by`` refs (who granted
    # the permission) are nullified instead; the grant itself
    # may belong to another user whom we don't touch.
    ExportSpec(
        model=ProjectMember,
        column="user_id",
        label="project_memberships",
    ),
    ExportSpec(
        model=GroupMember,
        column="user_id",
        label="group_memberships",
    ),
    ExportSpec(
        model=AssetPermission,
        column="user_id",
        label="asset_permissions_granted_to_me",
    ),
    ExportSpec(
        model=AssetPermission,
        column="added_by",
        label="asset_permissions_i_granted",
        erase="nullify",
    ),
    ExportSpec(
        model=ProjectGroupMember,
        column="added_by",
        label="project_group_grants_i_made",
        erase="nullify",
    ),
    ExportSpec(
        model=Group,
        column="created_by",
        label="groups_created",
        erase="nullify",
    ),
    ExportSpec(
        model=AccessRequest,
        column="requested_by",
        label="access_requests_submitted",
    ),
    ExportSpec(
        model=AccessRequest,
        column="decided_by",
        label="access_requests_decided",
        erase="nullify",
    ),
    # 6. User-targeted communication + preferences. These are
    # per-user rows — delete.
    ExportSpec(model=Notification, column="user_id", label="notifications"),
    # The actor copied from the notification's event; the recipient's row
    # stays, the erased user's id leaves it.
    ExportSpec(
        model=Notification, column="actor_id", label="notifications_as_actor", erase="nullify"
    ),
    ExportSpec(
        model=NotificationSubscription,
        column="user_id",
        label="notification_subscriptions",
    ),
    ExportSpec(model=EmailDigestPref, column="user_id", label="email_digest_prefs"),
    # 7. Behavioural telemetry — delete outright.
    ExportSpec(model=SearchQuery, column="user_id", label="search_queries"),
    ExportSpec(model=SearchClickEvent, column="user_id", label="search_clicks"),
    # 8. Login email change requests. Appended last: the administrative
    #    export's frozen manifest (0738 JSON) only grows at the end.
    ExportSpec(
        model=EmailChangeRequest,
        column="user_id",
        label="email_change_requests",
        exclude=frozenset({"token_hash"}),
    ),
    ExportSpec(
        model=EmailChangeRequest,
        column="requested_by_user_id",
        label="email_changes_i_started",
        exclude=frozenset({"token_hash"}),
        erase="nullify",
    ),
)


__all__ = ["EXPORT_MANIFEST", "EraseStrategy", "ExportSpec"]
