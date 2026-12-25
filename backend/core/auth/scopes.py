"""API scope matrix for service accounts and personal API keys.

Defines the scope vocabulary that programmatic principals (API
keys, service accounts) can be granted, plus a FastAPI dependency
that enforces the matrix at request time.

Cookie/JWT-authenticated requests are NOT restricted by scopes —
the matrix only narrows programmatic access. A logged-in user
acting through their own browser session sees the full ladder
their role permits; the same user's API key can be issued with a
narrow slice (e.g., ``read:projects``) that even an admin user can
voluntarily limit themselves to for safety.

Scope strings follow ``<verb>:<resource>`` (lowercase, no
underscores). The vocabulary is intentionally narrow at K08; new
scopes land additively in later PRs and require no migration —
the column is JSONB and the runtime gate is string-equal.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from fastapi import Depends, HTTPException, status

from backend.core.auth.base import AuthUser


@dataclass(frozen=True)
class Scope:
    """Catalog entry for a single scope. ``description`` is what
    the admin UI surfaces next to the checkbox."""

    name: str
    description: str


# Each entry is what the admin UI checkbox will show. The full
# matrix is intentionally compact — large taxonomies confuse
# operators, and adding new scopes is cheap (no migration). Group
# by resource so the UI can render them as folders.
_CATALOG: tuple[Scope, ...] = (
    Scope("read:users", "List users and read user profile data."),
    Scope("write:users", "Create, update, deactivate users."),
    Scope("read:projects", "List and read project metadata + members."),
    Scope("write:projects", "Create projects in the organization."),
    Scope("read:library", "Browse visible Library folders and their contents."),
    Scope(
        "write:library", "Create and rename Library folders, and preview and move visible items."
    ),
    Scope("write:branches", "Create branches and prepare commits in allowed projects."),
    Scope(
        "merge:branches",
        "Merge a committed branch into Main through Check & merge, where your role allows it.",
    ),
    Scope("read:documents", "Read documents, chunks, and entities."),
    Scope("write:documents", "Upload, update, delete documents."),
    Scope("read:entities", "Read entities, relationships, ontology."),
    Scope("write:entities", "Create, merge, delete entities + relationships."),
    Scope("read:resolution", "Read entity-resolution runs, candidates, and decisions."),
    Scope("write:resolution", "Start, cancel, retry, resume, and adjudicate resolution."),
    Scope("read:models", "Read model configuration, versions, runs, and compute availability."),
    Scope("write:models", "Configure models, upload candidate versions, and start or cancel runs."),
    Scope("read:apps", "Read App Workspace source, metadata, and publication state."),
    Scope("write:apps", "Create and update App Workspace source, and publish or unpublish apps."),
    Scope(
        "manage:external-apps",
        "Register and manage externally hosted apps and their access to project data.",
    ),
    Scope(
        "manage:app-domains",
        "Manage published organization app destinations on verified tenant domains.",
    ),
    Scope("read:connectors", "Read connector configuration, status, and sync history."),
    Scope("write:connectors", "Create, configure, rotate credentials for, and sync connectors."),
    Scope("read:pipelines", "Read functions, pipelines, their runs, and agent tasks."),
    Scope(
        "write:pipelines", "Author functions, pipelines, and agent tasks; start and cancel runs."
    ),
    Scope(
        "read:input_requests",
        "Read a project's setup state and the decision cards its agents posted.",
    ),
    Scope(
        "write:input_requests",
        "Set a project's setup goal and chosen AI, and post decision cards for a person to "
        "answer. Answering stays with signed-in people.",
    ),
    Scope(
        "read:access",
        "Read a project's access setup, drafted access changes, and who sees what.",
    ),
    Scope(
        "write:access",
        "Draft access changes for a person to approve. Approving stays with signed-in people.",
    ),
    Scope("read:audit", "Read the audit log + admin reports."),
    Scope("admin:tenants", "Provision, suspend, restore tenants."),
    Scope("admin:users", "Admin-only user lifecycle (force-logout, etc.)."),
    Scope("admin:scim", "Manage SCIM mappings + drift report (K04)."),
    Scope("manage:keys", "Create, rotate, delete API keys for self or others."),
)


SCOPE_CATALOG: tuple[Scope, ...] = _CATALOG

#: Merging a branch into Main. No API-key preset grants it, and only a person
#: signed in to Lodge can grant it: an administrator on a key
#: (``backend/api/api_keys/tenancy.py``) or the person approving an app's
#: connection, for their own role (``backend/api/oauth``).
BRANCH_MERGE_SCOPE = "merge:branches"
BRANCH_MERGE_DENIED = (
    "Merging a branch into Main through the API requires the merge:branches "
    "permission on this API key. A Lodge administrator can grant it on the key "
    "under Admin > API Keys, or the person who connected an app can reconnect it "
    "with merging allowed. Until then, commit your work on the branch and ask an "
    "operator to run Check & merge on it in Lodge."
)
BRANCH_MERGE_ORIGIN_DENIED = (
    "This work was started through an API key that is not granted merge:branches, "
    "so the agent cannot merge the branch into Main. Commit the work and ask an "
    "operator to run Check & merge on the branch in Lodge, or ask a Lodge "
    "administrator to grant merge:branches to that key."
)
KNOWN_SCOPES: frozenset[str] = frozenset(s.name for s in _CATALOG)


def validate_scope_list(scopes: Iterable[str]) -> list[str]:
    """Normalize + validate a scope list. Strips whitespace,
    lowercases, drops duplicates and empties. Unknown scope
    strings raise ``ValueError`` so the operator can't typo their
    way to a permissive grant. Returns the deduped, sorted list.
    """
    cleaned: set[str] = set()
    for raw in scopes:
        token = (raw or "").strip().lower()
        if not token:
            continue
        if token not in KNOWN_SCOPES:
            raise ValueError(f"Unknown scope {token!r}. Valid scopes: {sorted(KNOWN_SCOPES)}")
        cleaned.add(token)
    return sorted(cleaned)


def _user_satisfies(user: AuthUser, *, required: Iterable[str]) -> bool:
    """Return True iff the calling principal has every required scope.

    Cookie/JWT users (``principal_kind != "service_account"`` AND
    no scope contextvar) are admitted unconditionally — see module
    docstring. The contextvar is set by the API-key resolver so
    only programmatic callers go through the strict path.
    """
    granted = getattr(user, "granted_scopes", None)
    if granted is None:
        # Cookie/JWT path — no contextvar set, full pass-through.
        return True
    granted_set = set(granted)
    needed = list(required)
    return all(scope in granted_set for scope in needed)


def require_scopes(*needed: str):
    """FastAPI dependency that enforces ``needed`` scopes.

    Usage in an endpoint::

        @router.get(..., dependencies=[Depends(require_scopes("read:users"))])
        def list_users(...): ...

    A logged-in user calling via their browser session passes
    automatically. A request authenticated via API key / service
    account passes only when the key's ``scopes`` contains every
    listed scope. Empty ``needed`` is a no-op (admit everyone).
    """
    needed_validated = list(needed)
    for token in needed_validated:
        if token not in KNOWN_SCOPES:
            # Catch typos in endpoint declarations at app-startup
            # time rather than at request-time. Fail loud — a
            # misspelled scope would otherwise admit nobody.
            raise ValueError(
                f"Endpoint declared unknown scope {token!r}. Valid scopes: {sorted(KNOWN_SCOPES)}"
            )

    # Lazy import to avoid auth.py <-> scopes.py cycle at module
    # load. The dep closes over ``get_current_user`` once at
    # endpoint-declaration time so the resolution cost is paid once.
    from backend.api.auth import get_current_user

    async def _enforce(
        user: AuthUser = Depends(get_current_user),
    ) -> AuthUser:
        if not _user_satisfies(user, required=needed_validated):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "API key is missing one or more required scopes: "
                    f"{sorted(set(needed_validated))}."
                ),
            )
        return user

    return _enforce


__all__ = [
    "BRANCH_MERGE_DENIED",
    "BRANCH_MERGE_ORIGIN_DENIED",
    "BRANCH_MERGE_SCOPE",
    "KNOWN_SCOPES",
    "SCOPE_CATALOG",
    "Scope",
    "require_scopes",
    "validate_scope_list",
]
