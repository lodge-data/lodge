"""Current recipient authority for inboxes and asynchronous delivery.

A subscription records interest, never authority. Re-resolve authority at each
read or delivery; cache only within that operation. Filter before pagination and
counting so inaccessible rows neither leak a badge nor crowd out visible rows.
"""

from __future__ import annotations

import uuid
from functools import cache

import sqlalchemy as sa
from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import Capability
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
)
from backend.models.access.users import User
from backend.models.communications.notifications import Notification
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, model_for
from backend.modules.events.registry import DOMAIN_EVENT_REGISTRY
from backend.modules.notifications.asset_access import (
    as_recipient,
    gone_notification_targets,
    visible_notification_assets,
)

ONTOLOGY_STATUS_VERBS = (
    "ontology.contract_incomplete",
    "ontology.resolution_needs_review",
    "ontology.relationships_blocked",
)
ACTIONABLE_ONTOLOGY_VERBS = (
    *ONTOLOGY_STATUS_VERBS,
    "ontology.operation.approval_requested",
    "ontology.operation.failed",
)
DEFAULT_ONTOLOGY_PATTERNS = {"include": list(ACTIONABLE_ONTOLOGY_VERBS)}


def effective_patterns(patterns: dict) -> dict:
    """Interpret the former auto-created wildcard as actionable alerts only.

    Exact/custom subscriptions remain explicit opt-ins. This also repairs stored
    defaults without rewriting user configuration or waiting for another event.
    """
    if patterns.get("include") == ["ontology.*"]:
        return {**patterns, "include": list(ACTIONABLE_ONTOLOGY_VERBS)}
    return patterns


class RecipientAccess:
    def __init__(self, session: Session, user_id: uuid.UUID, user: AuthUser | None = None):
        self.project = cache(lambda project_id: session.get(Project, project_id))
        self.project_authority = cache(self._project_authority)
        self.asset_allowed = cache(self._asset_allowed)
        self.allows = cache(self._allows)
        self.prepared_assets: dict[tuple[uuid.UUID, str | None, uuid.UUID | None], bool] = {}
        self.session = session
        self.user_id = user_id
        row = session.get(User, user_id)
        self.muted_preferences = dict(row.notification_preferences or {}) if row is not None else {}
        self.user = None
        if row is not None and row.is_active:
            self.user = (
                AuthUser(
                    user_id=str(row.id),
                    email=row.email,
                    display_name=row.display_name,
                    is_admin=row.is_admin,
                    tenant_id=row.tenant_id,
                )
                if user is None
                else user.model_copy(update={"is_admin": row.is_admin and user.is_admin})
            )
            if user is not None and (
                user.user_id != str(row.id) or user.tenant_id != row.tenant_id
            ):
                self.user = None

    @as_recipient
    def _project_authority(self, project_id: uuid.UUID):
        from backend.core.authz.resolver import resolve_project_authz

        if self.user is None:
            return None
        authz = resolve_project_authz(self.session, project_id, self.user)
        if authz is None or not authz.can(Capability.ASSET_READ_CONTENT):
            return None
        try:
            verify_project_export_controls(
                self.session,
                project_id,
                self.user,
                operation=ProjectPolicyOperation.ASSET_READ_METADATA,
            )
        except HTTPException as exc:
            if exc.status_code not in (403, 404):
                raise
            return None
        return authz

    @as_recipient
    def _asset_allowed(self, project_id: uuid.UUID, kind: str | None, asset_id: uuid.UUID | None):
        if (project_id, kind, asset_id) in self.prepared_assets:
            return self.prepared_assets[project_id, kind, asset_id]
        authz = self.project_authority(project_id)
        project = self.project(project_id)
        if authz is None or project is None or self.user is None:
            return False
        with tenant_scope(project.tenant_id):
            return self._asset_in_project(project_id, kind, asset_id)

    def _asset_in_project(
        self, project_id: uuid.UUID, kind: str | None, asset_id: uuid.UUID | None
    ) -> bool:
        """The recipient may read the complete source, including every field.

        Notifications retain arbitrary event payloads, so a restricted field
        that may appear in an old value or excerpt withholds the whole row. A
        target that no longer exists keeps the notification readable; the
        inbox then shows it without a link.
        """
        if self.user is None:
            return False
        if asset_id is None:
            return True
        if not kind:
            return False
        try:
            AssetKind(kind)
        except ValueError:
            return False
        ref = {(kind, asset_id)}
        if not visible_notification_assets(self.session, project_id, ref):
            return bool(gone_notification_targets(self.session, self.user_id, ref))
        if kind == "conversation":
            from backend.models.communications.conversations import Conversation

            conversation = self.session.get(Conversation, asset_id)
            return (
                conversation is not None
                and conversation.user_id == self.user_id
                and conversation.project_id == project_id
            )
        if kind == "relationship":
            from backend.models.knowledge.entities import EntityRelationship

            target = self.session.get(EntityRelationship, asset_id)
            if target is None or target.project_id != project_id:
                return False
            return all(
                self.asset_allowed(project_id, "entity", entity_id)
                for entity_id in (target.from_entity_id, target.to_entity_id)
            )
        return True

    def _muted(self, verb: str) -> bool:
        spec = DOMAIN_EVENT_REGISTRY.get(verb)
        return verb in self.muted_preferences.get("muted_events", []) or (
            spec is not None and spec.category in self.muted_preferences.get("muted_categories", [])
        )

    def checks_access(self, tenant_id: uuid.UUID | None) -> bool:
        """Whether the recipient still holds access.check, which persona checks reveal."""
        from backend.modules.permissions.tenant_roles import resolve_tenant_capabilities

        if self.user is None:
            return False
        return self.user.is_admin or Capability.ACCESS_CHECK.value in resolve_tenant_capabilities(
            self.session, tenant_id=tenant_id, user_id=self.user_id
        )

    @as_recipient
    def _allows(self, tenant_id, project_id, kind, asset_id, verb) -> bool:
        # Legacy rows without an event verb cannot establish the required capability.
        if not verb:
            return False
        if self._muted(verb):
            return False
        user = self.user
        if user is None or (user.tenant_id is not None and tenant_id not in (None, user.tenant_id)):
            return False
        if project_id is None:
            if user.granted_project_ids is not None:
                return False
            if verb == "saved_search.alert":
                return True  # Addressed only to the saved search owner; API scrubs hit payloads.
            if verb in {"tenant.signup.credits_failed", "tenant.signup.checkout_failed"}:
                return user.is_admin and user.tenant_id is None
            if verb in {
                "tenant.usage.threshold",
                "tenant.invoice.drafted",
                "tenant.billing.state",
                "tenant.billing.trial_ending",
            }:
                return user.is_admin and (user.tenant_id is None or user.tenant_id == tenant_id)
            return False
        project = self.project(project_id)
        if project is None or tenant_id not in (None, project.tenant_id):
            return False
        authz = self.project_authority(project_id)
        if authz is None:
            return False
        for prefix, capability in (
            ("project.member.", Capability.PROJECT_MEMBER_READ),
            ("project.access_request.", Capability.PROJECT_MEMBER_MANAGE),
        ):
            if verb.startswith(prefix) and not authz.can(capability):
                return False
        if verb.startswith("agent.input_") and not authz.can(Capability.AGENT_USE):
            return False
        if verb == "access.check_failed" and not self.checks_access(project.tenant_id):
            return False
        if verb in ONTOLOGY_STATUS_VERBS and not authz.can(Capability.ONTOLOGY_SCHEMA_WRITE):
            return False
        if verb == "ontology.operation.approval_requested" and not authz.can(
            Capability.OPERATION_RUN_APPROVE
        ):
            return False
        if verb.startswith("ontology.operation.") and not authz.can(Capability.OPERATION_RUN_READ):
            return False
        required = {
            "entity": Capability.ONTOLOGY_DATA_READ,
            "relationship": Capability.ONTOLOGY_DATA_READ,
            "connector": Capability.CONNECTOR_READ,
            "tabular_ontology_mapping": Capability.ONTOLOGY_SCHEMA_READ,
            "ontology_workspace": Capability.ONTOLOGY_WORKSPACE_READ,
            "ontology_operation": Capability.OPERATION_TYPE_READ,
            "app_workspace": Capability.APP_READ,
            "model": Capability.MODEL_READ,
        }.get(kind)
        if required is not None and not authz.can(required):
            return False
        return self.asset_allowed(project_id, kind, asset_id)

    @as_recipient
    def prepare(self, scopes):
        """Decide every asset scope of a batch with one admission per project.

        Refs the recipient cannot read are probed for existence in one more
        batch: a gone target is shown without its link, an existing one is
        withheld.
        """
        if self.user is None:
            return
        by_project: dict[uuid.UUID, set[tuple[str, uuid.UUID]]] = {}
        for _, project_id, kind, asset_id, verb in scopes:
            if self._muted(verb):
                continue
            if project_id is not None and kind and asset_id:
                by_project.setdefault(project_id, set()).add((kind, asset_id))
        readable = {}
        for project_id, refs in by_project.items():
            authz = self.project_authority(project_id)
            project = self.project(project_id)
            if authz is None or project is None or self.user is None:
                continue
            with tenant_scope(project.tenant_id):
                admitted = visible_notification_assets(self.session, project_id, refs)
                gone = gone_notification_targets(self.session, self.user_id, refs - admitted)
                readable[project_id] = (refs, admitted, gone)
        # Current ownership belongs to the asset, not to the project a
        # notification names, so it is read once per kind across every project.
        ids_by_kind: dict[str, set[uuid.UUID]] = {}
        for refs, _, _ in readable.values():
            for kind, asset_id in refs:
                ids_by_kind.setdefault(kind, set()).add(asset_id)
        owners = {kind: self._asset_projects(kind, ids) for kind, ids in ids_by_kind.items()}
        for project_id, (refs, allowed, gone) in readable.items():
            for kind, asset_id in refs:
                if (kind, asset_id) in gone:
                    self.prepared_assets[project_id, kind, asset_id] = True
                    continue
                # Private objects and relationship endpoints need additional point gates.
                if kind in {"relationship", "conversation"}:
                    continue
                # An asset that now lives in another project is not this
                # notification's asset any more.
                moved = owners[kind].get(asset_id) not in (None, project_id)
                self.prepared_assets[project_id, kind, asset_id] = (
                    kind,
                    asset_id,
                ) in allowed and not moved

    def _asset_projects(self, kind: str, ids: set[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        """The project each existing asset of ``kind`` belongs to now, by id."""
        try:
            model = model_for(kind)
        except (KeyError, ValueError):
            return {}
        table = model.__table__  # type: ignore[attr-defined]
        if "project_id" not in table.c:
            return {}
        rows = self.session.execute(
            sa.select(table.c.id, table.c.project_id).where(table.c.id.in_(ids))
        ).all()
        return {asset_id: project_id for asset_id, project_id in rows if project_id is not None}

    def allows_row(self, row) -> bool:
        return self.allows(row.tenant_id, row.project_id, row.asset_kind, row.asset_id, row.verb)


def recipients_who_can_read(
    session: Session,
    *,
    project_id: uuid.UUID,
    asset_kind: str,
    asset_id: uuid.UUID,
    recipient_ids: set[uuid.UUID],
) -> set[uuid.UUID]:
    """Active recipients whose current access admits the complete source asset.

    Each recipient is evaluated as itself, so the author's own access never
    lets a notification reach someone who cannot read the asset.
    """
    return {
        recipient_id
        for recipient_id in recipient_ids
        if RecipientAccess(session, recipient_id).asset_allowed(project_id, asset_kind, asset_id)
    }


def notification_scope_columns() -> list[sa.Column]:
    table = Notification.__table__  # type: ignore[attr-defined]
    return [
        table.c.tenant_id,
        table.c.project_id,
        table.c.asset_kind,
        table.c.asset_id,
        table.c.verb,
    ]


def visible_notification_clause(
    session: Session, user_id: uuid.UUID, user: AuthUser | None = None, *, conditions=()
):
    """Authorize only scopes the operation can actually read or update."""
    table = Notification.__table__  # type: ignore[attr-defined]
    columns = notification_scope_columns()
    scopes = session.execute(
        sa.select(*columns).where(table.c.user_id == user_id, *conditions).distinct()
    ).all()
    if not scopes:
        return sa.false()
    policy = RecipientAccess(session, user_id, user)
    policy.prepare(scopes)
    allowed = [
        tuple("" if value is None else str(value) for value in scope)
        for scope in scopes
        if policy.allows(*scope)
    ]
    if not allowed:
        return sa.false()
    # A VALUES subquery lets PostgreSQL use a hash semi-join. A literal tuple
    # IN list expands to thousands of OR clauses on large historical inboxes.
    scopes_table = sa.values(
        *(sa.column(f"scope_{i}", sa.String) for i in range(len(columns))),
        name="visible_scopes",
    ).data(allowed)
    return sa.tuple_(*(sa.func.coalesce(sa.cast(c, sa.String), "") for c in columns)).in_(
        sa.select(*scopes_table.c)
    )


def visible_inbox_ids(
    session: Session,
    user_id: uuid.UUID,
    *,
    unread_only: bool,
    limit: int,
    user: AuthUser | None = None,
) -> list[uuid.UUID]:
    """Scan newest-first in bounded batches, authorizing before pagination.

    Historical read scopes do not need rechecking to render the first page.
    Continue past denied batches until the page is full or the inbox ends.
    The UUID breaks delivery-time ties without offsets or skipped rows.
    """
    table = Notification.__table__  # type: ignore[attr-defined]
    columns = notification_scope_columns()
    limit = max(1, min(limit, 200))
    policy = RecipientAccess(session, user_id, user)
    conditions = [table.c.user_id == user_id, table.c.delivery == "in_app"]
    if unread_only:
        conditions.append(table.c.read_at.is_(None))
    ids: list[uuid.UUID] = []
    cursor = None
    batch_size = max(50, limit)
    while len(ids) < limit:
        stmt = sa.select(table.c.id, table.c.delivered_at, *columns).where(*conditions)
        if cursor is not None:
            stmt = stmt.where(sa.tuple_(table.c.delivered_at, table.c.id) < cursor)
        rows = session.execute(
            stmt.order_by(table.c.delivered_at.desc(), table.c.id.desc()).limit(batch_size)
        ).all()
        if not rows:
            break
        policy.prepare([tuple(row[2:]) for row in rows])
        for row in rows:
            if policy.allows(*row[2:]):
                ids.append(row.id)
                if len(ids) == limit:
                    break
        if len(rows) < batch_size:
            break
        cursor = sa.tuple_(rows[-1].delivered_at, rows[-1].id)
    return ids
