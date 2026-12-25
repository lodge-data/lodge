"""Project-scoped access resolution for cross-project lineage.

``asset_edges`` aren't constrained to a single project — a derived
table in project B can point at a source document in project A (they
are the same tenant's shared reference data). The lineage API walks
these cross-project edges because seeing "this asset contributes to
work elsewhere" is itself lineage value. What it must NOT do is leak
the other project's metadata to a user who can't reach it.

This module owns two helpers the API uses to honor that:

- :func:`load_project_ids` — batch-load ``project_id`` for a flat list
  of ``(asset_kind, asset_id)`` refs.
- :func:`accessible_project_ids` — filter a set of project ids down to
  the ones the given user has access to today.

Project visibility follows the canonical owner, member, group and tenant grants,
with API-key allowlists and tenant scope preserved. Project Studio neighbors
also require their ontology workspace capability.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Iterable

from sqlmodel import Session, col, select

from backend.core.auth.base import AuthUser
from backend.models.communications.conversations import Conversation
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, model_for


def load_project_ids(
    session: Session,
    refs: Iterable[tuple[AssetKind, uuid.UUID]],
) -> dict[tuple[AssetKind, uuid.UUID], uuid.UUID | None]:
    """Batch-load ``project_id`` for every ``(kind, id)`` ref.

    Missing rows (asset hard-deleted since the edge was recorded) and rows
    row-level security hides from the session's principal map to ``None``.
    One SELECT per distinct kind regardless of how many ids fall into each
    kind, so a wide lineage result costs at most ``len(AssetKind)`` round-trips.
    """
    refs = list(refs)
    result: dict[tuple[AssetKind, uuid.UUID], uuid.UUID | None] = dict.fromkeys(refs, None)
    if not refs:
        return result
    by_kind: dict[AssetKind, list[uuid.UUID]] = defaultdict(list)
    for kind, asset_id in refs:
        by_kind[kind].append(asset_id)
    for kind, ids in by_kind.items():
        model = model_for(kind)
        # SQLModel's class attributes aren't typed with concrete column
        # types on the generic ``type[SQLModel]`` surface, so go through
        # the mapped table for typechecker-friendly column references.
        table = model.__table__  # type: ignore[attr-defined]
        project_column = table.c.id if model is Project else table.c.project_id
        stmt = select(table.c.id, project_column).where(col(table.c.id).in_(ids))
        for row_id, project_id in session.execute(stmt).all():
            result[(kind, row_id)] = project_id
    return result


def accessible_project_ids(
    session: Session,
    project_ids: Iterable[uuid.UUID],
    user: AuthUser,
) -> set[uuid.UUID]:
    """Use the canonical project grants, including narrow member roles and keys."""
    from backend.core.auth.project_access import visible_project_ids

    distinct = {pid for pid in project_ids if pid is not None}
    if user.granted_project_ids is not None:
        distinct &= set(user.granted_project_ids)
    if not distinct:
        return set()
    return distinct & visible_project_ids(session, user)


def existing_asset_refs(
    project_map: dict[tuple[AssetKind, uuid.UUID], uuid.UUID | None],
) -> set[tuple[AssetKind, uuid.UUID]]:
    """Return refs whose asset row still resolves to a project."""
    return {ref for ref, project_id in project_map.items() if project_id is not None}


def owned_conversation_ids(
    session: Session,
    refs: Iterable[tuple[AssetKind, uuid.UUID]],
    user: AuthUser,
) -> set[uuid.UUID]:
    """Return conversation ids from ``refs`` owned by ``user``.

    Conversations are per-user, even when their project is shared. A
    caller may see that a conversation-shaped lineage segment exists,
    but they must not see its metadata or transcript unless they own it.
    """
    conversation_ids = {asset_id for kind, asset_id in refs if kind is AssetKind.CONVERSATION}
    if not conversation_ids:
        return set()
    try:
        user_id = uuid.UUID(str(user.user_id))
    except (ValueError, AttributeError):
        return set()
    stmt = (
        select(Conversation.id)
        .where(col(Conversation.id).in_(conversation_ids))
        .where(Conversation.user_id == user_id)
    )
    return set(session.scalars(stmt).all())


def visible_asset_refs(
    session: Session,
    *,
    refs: Iterable[tuple[AssetKind, uuid.UUID]],
    project_map: dict[tuple[AssetKind, uuid.UUID], uuid.UUID | None],
    visible_project_ids: set[uuid.UUID],
    user: AuthUser,
) -> set[tuple[AssetKind, uuid.UUID]]:
    """Filter refs through project access and conversation ownership.

    ``project_map`` comes from :func:`load_project_ids` on the same governed
    session, so row-level security has already mapped every asset the
    caller cannot read to ``None``.
    """
    refs = set(refs)
    owned_conversations = owned_conversation_ids(session, refs, user)
    from backend.core.authz.resolver import resolve_project_authz

    tool_projects = {
        project_id
        for ref in refs
        if ref[0] == AssetKind.ONTOLOGY_STUDIO
        if (project_id := project_map.get(ref)) is not None
    }
    admitted_tools = set()
    for project_id in tool_projects:
        authz = resolve_project_authz(session, project_id, user)
        if authz is not None and authz.can("ontology.workspace.read"):
            admitted_tools.add(project_id)
    visible: set[tuple[AssetKind, uuid.UUID]] = set()
    for ref in refs:
        kind, asset_id = ref
        project_id = project_map.get(ref)
        if project_id is None or project_id not in visible_project_ids:
            continue
        if kind is AssetKind.CONVERSATION and asset_id not in owned_conversations:
            continue
        if kind is AssetKind.ONTOLOGY_STUDIO and project_id not in admitted_tools:
            continue
        visible.add(ref)
    return visible
