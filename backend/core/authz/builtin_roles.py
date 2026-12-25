"""The built-in roles, composed from the capability catalog in code.

Why the capability sets are code and not rows
---------------------------------------------
``role_definitions`` rows for built-in roles carry ``capabilities = '[]'`` (a DB
CHECK enforces it) and their real sets are computed here. If the built-ins
stored their capabilities, every new capability would need a data migration
against every tenant, forever.

Composing from ``grade`` gives the asymmetry we want: adding a ``write``
capability to the catalog immediately reaches every tenant's ``editor``, and
never silently widens a role a customer authored by hand.

``viewer`` / ``editor`` / ``admin`` reproduce the previous three-role semantics
exactly, which is what keeps the existing access surface contracts green:
because the sets form a chain, the union that replaced ``max(ROLE_RANK)``
computes the same answer for any grant that only involves built-ins.
"""

from __future__ import annotations

from typing import Iterable, Literal

from backend.core.authz.capabilities import (
    PROJECT_CAPABILITIES,
    TENANT_CAPABILITIES,
    Capability,
    capabilities_by_grade,
    coerce_capability_list,
)

BUILTIN_ROLE_KEYS: tuple[str, ...] = ("viewer", "editor", "admin")

# The one built-in TENANT role. Kept out of BUILTIN_ROLE_KEYS deliberately: that
# tuple is walked wherever code narrows a project capability set back to a role
# name, and a tenant role has no place in that chain.
BUILTIN_TENANT_ROLE_KEY = "tenant_admin"

# Everything a PROJECT role can hold. Now derived from the scope field rather
# than being all of KNOWN_CAPABILITIES, because the catalog gained tenant-scoped
# entries -- and a tenant capability must never be reachable through a project
# grant, which is what `set_asset_override` and the project resolver both assume.
PROJECT_SCOPED_CAPABILITIES: frozenset[str] = PROJECT_CAPABILITIES

_VIEWER: frozenset[str] = capabilities_by_grade("read")
_EDITOR: frozenset[str] = _VIEWER | capabilities_by_grade("write")
_ADMIN: frozenset[str] = _EDITOR | capabilities_by_grade("govern")

# tenant_admin holds EVERY tenant-scoped capability, not a grade slice. That is
# what makes converting a `require_admin` route population-preserving: the route
# admits `users.is_admin` today, migration 0446 grants exactly those users
# tenant_admin, so whichever tenant capability the route names, the same people
# reach it. Composing a NARROWER tenant role is the point of the vocabulary, but
# it is an operator action, not a consequence of this change.
_TENANT_ADMIN: frozenset[str] = TENANT_CAPABILITIES

BUILTIN_ROLE_CAPABILITIES: dict[str, frozenset[str]] = {
    "viewer": _VIEWER,
    "editor": _EDITOR,
    "admin": _ADMIN,
    BUILTIN_TENANT_ROLE_KEY: _TENANT_ADMIN,
}

BUILTIN_ROLE_LABELS: dict[str, tuple[str, str]] = {
    "viewer": ("Viewer", "Read the project's data and work products."),
    "editor": ("Editor", "Read and change the project's data and work products."),
    "admin": ("Admin", "Full control of the project, including who can reach it."),
    BUILTIN_TENANT_ROLE_KEY: (
        "Tenant admin",
        "Administer the tenant: its users, settings, integrations, and governance.",
    ),
}


def capabilities_for(*, builtin: bool, key: str, stored: object) -> frozenset[str]:
    """Resolve one role definition's capability set.

    Built-in roles resolve from code; custom roles resolve from their stored
    JSONB array, leniently (see ``coerce_capability_list``).
    """
    if builtin:
        return BUILTIN_ROLE_CAPABILITIES.get(key, frozenset())
    return coerce_capability_list(stored)


def public_label_for(capabilities: frozenset[str]) -> Literal["member", "admin"]:
    """The product-facing label for a capability set.

    The vocabulary itself lives in
    :mod:`backend.modules.permissions.project_role_labels`; it is annotated
    inline here rather than re-exported, so there is only one copy of it.

    The product has always shown two roles, "member" and "admin", and the
    frontend and the access surface contract both depend on that. Holding
    ``project.member.manage`` is what "admin" means to a user: the authority to
    change who else can reach the project.
    """
    return "admin" if Capability.PROJECT_MEMBER_MANAGE in capabilities else "member"


def strongest_builtin_role_of(roles: Iterable[str]) -> str | None:
    """The strongest of several built-in role NAMES, or ``None`` if none apply.

    Replaces ``max(roles, key=ROLE_RANK.get)``. It answers by unioning the
    capability sets and narrowing the union back to a role, which is the same
    answer for built-ins because their sets form a chain -- and unlike an integer
    ladder it keeps meaning something when a name is not a built-in at all.

    An unrecognised name contributes nothing rather than raising, matching the
    ``ROLE_RANK.get(r, 0)`` default that sorted it lowest. Callers that need an
    unknown name to be an error validate against ``PROJECT_ROLES`` first.
    """
    union: frozenset[str] = frozenset()
    for role in roles:
        union |= BUILTIN_ROLE_CAPABILITIES.get(role, frozenset())
    if not union:
        return None
    return strongest_builtin_role_within(union)


def strongest_builtin_role_within(capabilities: frozenset[str]) -> str | None:
    """The strongest built-in role whose capabilities the set fully contains.

    A capability set is the authority; a role name is a label for one particular
    set, so going that direction is lossy in general. This exists for exactly one
    reason: the ontology operation decision dict persists a ``caller_role`` key
    onto every run row, and rows written before this change already carry it, so
    the key cannot be renamed or dropped without making stored history
    inconsistent with itself. (No production reader of the key exists today -
    stored-history consistency is the whole justification, not a consumer.)

    It is lossless while only built-in roles are grantable, because the caller's
    set is then always exactly one of the three. It stops being lossless once
    custom roles can be granted: a role holding ``ontology.sensitive.read``
    without every other capability of that grade degrades to ``editor`` here.
    That is the reason the grant-table change must not land before the capability
    parameter reaches every call site.

    It exists to label an audit record. It is NOT safe as an authorization
    primitive. The dozen agent gates that used to compare its result to
    ``"admin"`` -- across ``workflow_automation``, ``workspace_build`` and
    ``core/registry/resolvers`` -- have all been converted to capability checks,
    so no authorization decision reads it today. What remains of
    ``effective_role`` is tracked in ``test_legacy_role_helpers_are_gone``'s
    shrink-only list, and is mostly code that legitimately wants a role NAME.

    That matters because of the paragraph above: while only built-ins are
    grantable the narrowing is lossless, so those gates are correct by accident of
    the current grant model rather than by construction. They have to be converted
    before the grant-table change, not after.
    """
    # Chosen by the subset relation rather than by walking BUILTIN_ROLE_KEYS in
    # reverse. The tuple happens to be ordered weakest-to-strongest, but nothing
    # declares that as a contract, and alphabetizing it would silently start
    # labelling every admin decision "viewer" -- viewer's set is a subset of
    # admin's, so an order-dependent scan returns the first match, not the best.
    best: str | None = None
    for key in BUILTIN_ROLE_KEYS:
        candidate = BUILTIN_ROLE_CAPABILITIES[key]
        if not candidate <= capabilities:
            continue
        if best is None or BUILTIN_ROLE_CAPABILITIES[best] < candidate:
            best = key
    return best


def grants_project_read_for(capabilities: frozenset[str]) -> bool:
    """Whether a role lets its holder open the project at all.

    Stored as a derived column on ``role_definitions`` so project listing stays
    one query instead of resolving capability sets per project in Python. It is
    one of exactly two derived columns, both written by the role service on
    every write and pinned by a drift contract.
    """
    return Capability.PROJECT_READ in capabilities


__all__ = [
    "BUILTIN_TENANT_ROLE_KEY",
    "BUILTIN_ROLE_CAPABILITIES",
    "BUILTIN_ROLE_KEYS",
    "BUILTIN_ROLE_LABELS",
    "PROJECT_SCOPED_CAPABILITIES",
    "capabilities_for",
    "grants_project_read_for",
    "public_label_for",
    "strongest_builtin_role_of",
    "strongest_builtin_role_within",
]
