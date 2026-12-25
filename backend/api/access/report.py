"""Per-asset access report — the "who can see this and why?" debug view.

Walks every grant path that the authz layer resolves (ownership,
system admin, direct project membership, group-based project grants,
and asset-level overrides) and produces a unified list of users
with every source that contributes to their effective role.

Consumers (admin UI, compliance audit, support tooling) can see at a
glance why a given user has access — useful for debugging a
surprising grant and for revocation planning when a user leaves a
group or is removed from the project.

Gated on ``project.member.read`` for the asset's project, matching the
share-management gate. Non-admins get 404 for the asset.
"""

from __future__ import annotations

import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_or_404,
    get_session,
    hydrate_users_by_id,
    verify_asset_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.builtin_roles import strongest_builtin_role_of
from backend.models.access.groups import Group, GroupMember, ProjectGroupMember
from backend.models.access.users import User
from backend.models.assets.permissions import AssetPermission
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, model_for
from backend.modules.permissions.role_lookup import role_keys_for_ids

router = APIRouter(prefix="/assets/{kind}/{asset_id}/access-report", tags=["assets"])

SourceKind = Literal["owner", "sysadmin", "direct", "group", "asset_override"]


class AccessSource(BaseModel):
    kind: SourceKind
    role: str
    # Populated only for ``kind == "group"`` so the UI can show which
    # group is responsible for the grant (and which group to remove
    # the user from when revoking).
    group_id: Optional[uuid.UUID] = None
    group_name: Optional[str] = None


class AccessEntry(BaseModel):
    user_id: uuid.UUID
    email: Optional[str]
    display_name: Optional[str]
    is_system_admin: bool
    effective_role: str
    sources: list[AccessSource]


class AccessAssetRef(BaseModel):
    kind: str
    id: uuid.UUID
    name: Optional[str]


class AccessProjectRef(BaseModel):
    id: uuid.UUID
    name: str
    owner_id: uuid.UUID


class AccessReport(BaseModel):
    asset: AccessAssetRef
    project: AccessProjectRef
    entries: list[AccessEntry]


def _asset_display_name(asset: object, kind: AssetKind) -> Optional[str]:
    """Best-effort label. Different asset models name the field
    differently (``title`` on Document, ``display_name`` on DataTable,
    ``canonical_name`` on Entity, ``name`` elsewhere). The probe tries
    each and falls back to ``None`` — the report is not a
    rendering-critical surface."""
    for attr in ("name", "title", "display_name", "canonical_name"):
        value = getattr(asset, attr, None)
        if isinstance(value, str) and value:
            return value
    return None


@router.get("", response_model=AccessReport)
def access_report(
    kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> AccessReport:
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        verify_asset_capability(
            session,
            project_id=asset.project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="project.member.read",
        )

        # the capability gate already confirmed the project exists; this
        # lookup should always succeed. Raise 500 via an HTTPException
        # rather than a bare ``assert`` which Python -O would strip,
        # turning a concurrent-delete race into a silent AttributeError
        # on project.owner_id below.
        project = session.get(Project, asset.project_id)
        if project is None:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Project disappeared mid-request",
            )

        # Per-user accumulator. Key is user_id → (list[AccessSource], User).
        accum: dict[uuid.UUID, tuple[list[AccessSource], Optional[User]]] = {}

        def _add(user_id: uuid.UUID, source: AccessSource, user_row: Optional[User]) -> None:
            if user_id not in accum:
                accum[user_id] = ([], user_row)
            bucket, existing_user = accum[user_id]
            bucket.append(source)
            # Only replace a None user row with a hydrated one.
            if existing_user is None and user_row is not None:
                accum[user_id] = (bucket, user_row)

        # 1) Owner → admin.
        owner = session.get(User, project.owner_id)
        _add(project.owner_id, AccessSource(kind="owner", role="admin"), owner)

        # 2) System admins — every is_admin user in the project's tenant
        # effectively reaches admin on every project in that tenant.
        # Scope the enum by tenant_id so a cross-tenant sysadmin doesn't
        # get their identity surfaced in the report for a project they
        # don't actually have jurisdiction over. Before tenant scoping
        # existed every row was NULL tenant, matching the rest of the
        # codebase's scoping.
        project_tenant = project.tenant_id
        sysadmin_stmt = select(User).where(col(User.is_admin).is_(True))
        if project_tenant is None:
            sysadmin_stmt = sysadmin_stmt.where(col(User.tenant_id).is_(None))
        else:
            sysadmin_stmt = sysadmin_stmt.where(User.tenant_id == project_tenant)
        sysadmins = list(session.scalars(sysadmin_stmt))
        for sa in sysadmins:
            _add(sa.id, AccessSource(kind="sysadmin", role="admin"), sa)

        # 3) Direct project_members.
        direct_rows = list(
            session.scalars(select(ProjectMember).where(ProjectMember.project_id == project.id))
        )
        direct_user_ids = [r.user_id for r in direct_rows]

        # 4) Group grants — fold every group member through each grant.
        grant_rows = list(
            session.scalars(
                select(ProjectGroupMember).where(ProjectGroupMember.project_id == project.id)
            )
        )
        grant_group_ids = [g.group_id for g in grant_rows]
        group_name_by_id: dict[uuid.UUID, str] = {}
        group_member_rows: list[GroupMember] = []
        if grant_group_ids:
            for g in session.scalars(select(Group).where(col(Group.id).in_(grant_group_ids))):
                group_name_by_id[g.id] = g.name
            group_member_rows = list(
                session.scalars(
                    select(GroupMember).where(col(GroupMember.group_id).in_(grant_group_ids))
                )
            )
        group_user_ids = [r.user_id for r in group_member_rows]

        # 5) Asset-level overrides on this specific asset.
        override_rows = list(
            session.scalars(
                select(AssetPermission).where(
                    AssetPermission.asset_kind == kind.value,
                    AssetPermission.asset_id == asset_id,
                )
            )
        )
        override_user_ids = [r.user_id for r in override_rows]

        # One batched hydrate covers every user the report touches.
        all_user_ids = set(direct_user_ids) | set(group_user_ids) | set(override_user_ids)
        user_by_id = hydrate_users_by_id(session, list(all_user_ids))

        # The report shows a role LABEL, so it resolves ids to names. One batched
        # lookup rather than a query per row: the report already hydrates users in
        # one pass and this is the same shape.
        role_key_by_id = role_keys_for_ids(
            session,
            [r.role_id for r in direct_rows]
            + [g.role_id for g in grant_rows]
            + [o.role_id for o in override_rows],
        )

        for row in direct_rows:
            _add(
                row.user_id,
                AccessSource(kind="direct", role=role_key_by_id.get(row.role_id, "")),
                user_by_id.get(row.user_id),
            )

        grant_role_by_group: dict[uuid.UUID, str] = {
            g.group_id: role_key_by_id.get(g.role_id, "") for g in grant_rows
        }
        for gm in group_member_rows:
            role = grant_role_by_group.get(gm.group_id)
            if role is None:
                continue
            _add(
                gm.user_id,
                AccessSource(
                    kind="group",
                    role=role,
                    group_id=gm.group_id,
                    group_name=group_name_by_id.get(gm.group_id),
                ),
                user_by_id.get(gm.user_id),
            )

        for ov in override_rows:
            _add(
                ov.user_id,
                AccessSource(kind="asset_override", role=role_key_by_id.get(ov.role_id, "")),
                user_by_id.get(ov.user_id),
            )

        entries: list[AccessEntry] = []
        for user_id, (sources, user_row) in accum.items():
            # Effective role = the strongest across every source, decided by the
            # capability subset relation rather than an integer ladder. Same
            # answer for built-ins, because their sets form a chain.
            #
            # The `or` fallback preserves what the old zero-default rank lookup
            # bought: a stray unrecognised role from a DB row predating a
            # role-set change contributes nothing, and if EVERY source is
            # unrecognised the report still names one rather than emitting null
            # into a wire field that has never been nullable.
            effective = strongest_builtin_role_of(s.role for s in sources) or sources[0].role
            is_sysadmin = any(s.kind == "sysadmin" for s in sources)
            entries.append(
                AccessEntry(
                    user_id=user_id,
                    email=user_row.email if user_row else None,
                    display_name=(user_row.display_name or user_row.email) if user_row else None,
                    is_system_admin=is_sysadmin,
                    effective_role=effective,
                    sources=sources,
                )
            )

        # Stable, deterministic ordering — owner first, then sysadmins,
        # then the rest alphabetized by email/display_name.
        def _sort_key(e: AccessEntry) -> tuple[int, str]:
            primary = 0 if e.user_id == project.owner_id else (1 if e.is_system_admin else 2)
            label = (e.email or e.display_name or str(e.user_id)).lower()
            return (primary, label)

        entries.sort(key=_sort_key)

        return AccessReport(
            asset=AccessAssetRef(
                kind=kind.value,
                id=asset_id,
                name=_asset_display_name(asset, kind),
            ),
            project=AccessProjectRef(
                id=project.id,
                name=project.name,
                owner_id=project.owner_id,
            ),
            entries=entries,
        )
