"""The one place project authorization is resolved.

Everything that asks "what may this principal do in this project" comes through
:func:`resolve_project_authz`. ``effective_role`` and ``verify_project_role`` are
now spellings of this function rather than separate implementations, so there is
a single precedence order to reason about and a single place to change it.

The precedence is unchanged from the role-string implementation it replaces, and
the order matters at every step:

1. **API-key or agent-run project allowlist.** Checked before the admin short-circuit on
   purpose: a project-scoped key must not widen to every project just because the
   user row behind it is an admin. The key is the narrower grant and wins.
2. **Project missing, or tenant mismatch** -> no access.
   A public-app principal (an anonymous visitor of a published app) resolves
   here, inside its one-project allowlist, to the built-in viewer set and no
   role; it never reaches the steps below.
3. **Admin principal** -> every project capability.
4. **Project owner** -> every project capability.
5. **Union of tenant-wide, direct membership, and group grants.**
6. **Union without ``project.read``** -> no access.

Narrowing step 3 to
``is_system_admin_request`` requires the writers of ``users.is_admin`` to
maintain the tenant role grant that restores a tenant administrator's authority,
or newly provisioned admins are locked out and demoted ones keep access.

Step 6 is what "may open the project" means: "has a membership row" is a
different question, and ``project.read`` answers this one. A grant holding other
capabilities without it -- or none at all -- resolves to no access, so every
gate built on this function refuses it the same way.

Capabilities combine by union, never by rank. With the built-in roles that is the
same answer ``max(ROLE_RANK[...])`` gave, because their sets form a chain; with
two custom roles it is the intended RBAC semantic.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Literal, Optional

from sqlmodel import Session

from backend.core.auth.project_access import tenant_mismatch
from backend.core.auth.viewer_principal import APP_VIEWER_KINDS, GUEST_PRINCIPAL_KIND
from backend.core.authz.builtin_roles import (
    BUILTIN_ROLE_CAPABILITIES,
    PROJECT_SCOPED_CAPABILITIES,
    public_label_for,
)
from backend.core.authz.memo import get_cached, memo_key, set_cached
from backend.core.db.session_pins import get_pinned
from backend.models.access.role_definitions import RoleDefinition
from backend.modules.permissions.role_definitions import resolved_capabilities

AuthzSource = Literal[
    "system_admin", "owner", "tenant", "direct", "group", "mixed", "public", "guest", "view_as"
]


@dataclass(frozen=True)
class ProjectAuthz:
    """A principal's resolved authority in one project."""

    project_id: uuid.UUID
    capabilities: frozenset[str]
    role_keys: tuple[str, ...]
    role_ids: tuple[uuid.UUID, ...]
    public_label: str
    source: AuthzSource

    def can(self, capability: str) -> bool:
        """Set membership, not a rank comparison."""
        return capability in self.capabilities


@dataclass(frozen=True)
class _Principal:
    """The caller facts authorization depends on, from either call shape."""

    user_id: str
    is_admin: bool
    tenant_id: Optional[uuid.UUID]
    granted_project_ids: Optional[list[uuid.UUID]]
    kind: str
    # An agent run's principal: inside its allowlist it resolves as the
    # underlying user (``key_owner_is_admin`` carries their real admin flag).
    delegated: bool
    owner_is_admin: bool
    # Which call shape produced these facts. Part of the memo key, because the two
    # shapes do not resolve identically for otherwise identical facts: only the
    # AuthUser path can consult the ambient tenant.
    shape: str
    app_viewer: bool = False
    # A hypothetical member being viewed: the role and groups they would hold.
    view_as_role: Optional[uuid.UUID] = None
    view_as_groups: tuple[uuid.UUID, ...] = ()


def _principal_facts(user_or_id: Any, *, is_admin: bool) -> _Principal:
    """Normalize the shapes callers pass: an AuthUser, a ``User`` row, or a bare id.

    Anything else is a caller bug and raises. Rendering an unknown object with
    ``str()`` and parsing it as an id used to fail quietly into "no access":
    an executor's ``User`` row resolved as nobody, so only admins could run a
    function operation that reads a graph snapshot.
    """
    from backend.core.auth.base import AuthUser
    from backend.models.access.users import User

    if isinstance(user_or_id, AuthUser):
        return _Principal(
            user_id=user_or_id.view_as_user_id or user_or_id.user_id,
            is_admin=user_or_id.is_admin,
            tenant_id=user_or_id.tenant_id,
            granted_project_ids=user_or_id.granted_project_ids,
            kind=user_or_id.principal_kind,
            app_viewer=user_or_id.public_app_viewer,
            delegated=user_or_id.delegated_project_authority,
            owner_is_admin=user_or_id.key_owner_is_admin,
            view_as_role=user_or_id.view_as_role_id,
            view_as_groups=user_or_id.view_as_group_ids,
            shape=(
                "app_viewer"
                if user_or_id.public_app_viewer
                else "authuser_delegated"
                if user_or_id.delegated_project_authority
                else "authuser"
            ),
        )
    if isinstance(user_or_id, User):
        return _Principal(
            user_id=str(user_or_id.id),
            is_admin=is_admin or bool(user_or_id.is_admin),
            tenant_id=user_or_id.tenant_id,
            granted_project_ids=None,
            kind="user",
            delegated=False,
            owner_is_admin=False,
            shape="user_row",
        )
    if not isinstance(user_or_id, (uuid.UUID, str)):
        raise TypeError(
            "resolve_project_authz takes an AuthUser, a User row, or a user id, "
            f"not {type(user_or_id).__name__}"
        )
    return _Principal(
        user_id=str(user_or_id),
        is_admin=is_admin,
        tenant_id=None,
        granted_project_ids=None,
        kind="user",
        delegated=False,
        owner_is_admin=False,
        shape="raw_id",
    )


def resolve_project_authz(
    session: Session,
    project_id: uuid.UUID,
    user_or_id: Any,
    *,
    is_admin: bool = False,
) -> Optional[ProjectAuthz]:
    """Resolve a principal's authority in a project, or ``None`` for no access."""
    from backend.core.middleware.tenant_context import get_tenant_id

    if user_or_id is None:
        return None

    principal = _principal_facts(user_or_id, is_admin=is_admin)
    key = memo_key(
        shape=principal.shape,
        user_id=principal.user_id,
        principal_kind=principal.kind,
        is_admin=principal.is_admin,
        home_tenant_id=principal.tenant_id,
        ambient_tenant_id=get_tenant_id(),
        granted_project_ids=principal.granted_project_ids,
        project_id=project_id,
    )
    hit, cached = get_cached(key)
    if hit:
        return cached

    resolved = _resolve_uncached(session, project_id, user_or_id, principal, is_admin=is_admin)
    set_cached(key, resolved)
    return resolved


def _resolve_uncached(
    session: Session,
    project_id: uuid.UUID,
    user_or_id: Any,
    principal: _Principal,
    *,
    is_admin: bool,
) -> Optional[ProjectAuthz]:
    from backend.models.projects.projects import Project
    from backend.modules.permissions import (
        group_grants_for_user_on_project,
        member_row,
        resolve_tenant_capabilities,
    )

    # 1. The API-key allowlist is the narrower grant and is checked first.
    if (
        principal.granted_project_ids is not None
        and project_id not in principal.granted_project_ids
    ):
        return None

    # Pinned: the compliance gates, the FERPA check and the tenant lookup that
    # follow in the same request read this row again through ``session.get``.
    project = get_pinned(session, Project, project_id)
    if project is None:
        return None

    if tenant_mismatch(principal.tenant_id, project.tenant_id):
        return None

    if principal.kind in APP_VIEWER_KINDS or principal.app_viewer:
        # Past the allowlist, so this is the publication's own project. Viewer
        # capabilities and no role id: role-scoped subject policies admit
        # nothing they govern, and what a guest sees beyond open records comes
        # from its own grants, enforced by row-level security.
        if principal.granted_project_ids is None:
            return None
        label: AuthzSource = "guest" if principal.kind == GUEST_PRINCIPAL_KIND else "public"
        return ProjectAuthz(
            project_id=project_id,
            capabilities=BUILTIN_ROLE_CAPABILITIES["viewer"],
            role_keys=(label,),
            role_ids=(),
            public_label=label,
            source=label,
        )

    if principal.view_as_role is not None or principal.view_as_groups:
        # Past the allowlist, so this is the viewed project. Only the role and
        # groups the administrator chose count: no owner, admin or tenant grant.
        if principal.granted_project_ids is None:
            return None
        return _hypothetical(session, project_id, principal)

    def _everything(source: AuthzSource) -> ProjectAuthz:
        return ProjectAuthz(
            project_id=project_id,
            capabilities=PROJECT_SCOPED_CAPABILITIES,
            role_keys=("admin",),
            role_ids=(),
            public_label="admin",
            source=source,
        )

    # Any admin principal, tenant-scoped or not. Narrowing this to
    # ``is_system_admin_request`` is the intended end state, but it cannot ship
    # until the writers of ``users.is_admin`` maintain the tenant role grant that
    # restores a tenant administrator's authority, and until
    # ``visible_project_ids`` narrows in the same commit. See the plan's progress
    # log; this refactor deliberately preserves today's behavior.
    # A delegated agent principal is past the allowlist here, so the project is
    # the run's own and it answers as the user it acts for.
    # A project-scoped key (an API key, or an OAuth connection limited to one
    # project) acts as its owner inside its allowlist, which was checked above.
    # ``get_current_user`` clears ``is_admin`` on such a key so no tenant or
    # platform admin surface opens to it; inside its own projects it answers
    # as the administrator who holds it, exactly as their browser session does.
    # Without this, an administrator's one-project connection reached nothing:
    # consent offered the project, and every call to it answered 404.
    if principal.is_admin or (
        principal.owner_is_admin
        and (principal.delegated or principal.granted_project_ids is not None)
    ):
        return _everything("system_admin")

    if str(project.owner_id) == principal.user_id:
        return _everything("owner")

    try:
        user_uuid = uuid.UUID(principal.user_id)
    except (ValueError, AttributeError):
        return None

    # Resolve the ROW, not a role name. This is the read that makes a
    # tenant-authored role mean something: a built-in resolves from code, a custom
    # role from its stored list, and going via the name would collapse every
    # custom role to whichever built-in it most resembled, or to nothing. An id
    # that no longer resolves yields nothing, which narrows rather than widens --
    # the same failure direction the string lookup had.
    direct_row = member_row(session, project_id=project_id, user_id=user_uuid)
    # One read of the role row answers both what it confers and its label.
    direct_role = (
        session.get(RoleDefinition, direct_row.role_id) if direct_row is not None else None
    )
    direct_capabilities = (
        resolved_capabilities(direct_role) if direct_role is not None else frozenset()
    )
    # UNION across every group grant, not the strongest one. Two groups can carry
    # roles whose capability sets are disjoint, and there is no strongest among
    # them; picking a winner was only expressible while the three built-in sets
    # formed a chain. One query answers the capabilities, ids and label.
    group_grants = group_grants_for_user_on_project(
        session, project_id=project_id, user_id=user_uuid
    )
    group_capabilities = group_grants.capabilities
    group_role_ids = group_grants.role_ids
    tenant_capabilities = (
        resolve_tenant_capabilities(
            session,
            tenant_id=project.tenant_id,
            user_id=user_uuid,
            principal_kind=("service_account" if principal.kind == "service_account" else "user"),
        )
        if principal.granted_project_ids is None or principal.delegated
        else frozenset()
    )

    capabilities = direct_capabilities | group_capabilities | tenant_capabilities
    # The labels are for the audit record and the access report, so they still
    # resolve to names. Authorization above reads the sets, never these.
    direct_key = direct_role.key if direct_role is not None else None
    group_key = group_grants.strongest_role
    role_keys = [key for key in (direct_key, group_key) if key]
    sources: list[AuthzSource] = []
    if direct_capabilities:
        sources.append("direct")
    if group_capabilities:
        sources.append("group")
    if tenant_capabilities:
        sources.append("tenant")
        role_keys.append("tenant")

    # A grant without `project.read` is not access, however much else it holds.
    # Membership and access are different questions, and `project.read` answers
    # the second one; the empty set is only the most obvious such grant.
    if "project.read" not in capabilities:
        return None

    return ProjectAuthz(
        project_id=project_id,
        capabilities=frozenset(capabilities),
        role_keys=tuple(sorted(set(role_keys))),
        role_ids=tuple(
            sorted(group_role_ids | ({direct_row.role_id} if direct_row is not None else set()))
        ),
        public_label=public_label_for(frozenset(capabilities)),
        source=sources[0] if len(sources) == 1 else "mixed",
    )


def _hypothetical(
    session: Session, project_id: uuid.UUID, principal: _Principal
) -> Optional[ProjectAuthz]:
    """What a hypothetical member with ``principal``'s role and groups would hold."""
    from backend.modules.permissions import group_grants_for_groups_on_project

    role = (
        session.get(RoleDefinition, principal.view_as_role)
        if principal.view_as_role is not None
        else None
    )
    groups = group_grants_for_groups_on_project(
        session, project_id=project_id, group_ids=principal.view_as_groups
    )
    capabilities = (
        resolved_capabilities(role) if role is not None else frozenset()
    ) | groups.capabilities
    if "project.read" not in capabilities:
        return None
    role_keys = {key for key in (role.key if role else None, groups.strongest_role) if key}
    return ProjectAuthz(
        project_id=project_id,
        capabilities=frozenset(capabilities),
        role_keys=tuple(sorted(role_keys)),
        role_ids=tuple(sorted(set(groups.role_ids) | ({role.id} if role is not None else set()))),
        public_label=public_label_for(frozenset(capabilities)),
        source="view_as",
    )


def has_capability(
    session: Session,
    project_id: uuid.UUID,
    user_or_id: Any,
    capability: str,
    *,
    is_admin: bool = False,
) -> bool:
    """Whether the principal holds one capability in the project."""
    authz = resolve_project_authz(session, project_id, user_or_id, is_admin=is_admin)
    return authz is not None and authz.can(capability)


__all__ = [
    "AuthzSource",
    "ProjectAuthz",
    "has_capability",
    "resolve_project_authz",
]
