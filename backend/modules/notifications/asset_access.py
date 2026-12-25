"""Evaluate notification sources as their actual, currently active recipient."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Collection
from functools import wraps
from inspect import signature
from typing import Any, TypeVar

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.assets.types import AssetKind

_Result = TypeVar("_Result")


def as_recipient(function: Callable[..., _Result]) -> Callable[..., _Result]:
    """A dispatcher may evaluate many recipients on one system connection."""

    call_signature = signature(function)

    @wraps(function)
    def evaluate(reader: Any, *args: Any, **kwargs: Any) -> _Result:
        if reader.user is None:
            return function(reader, *args, **kwargs)
        with (
            tenant_scope(reader.user.tenant_id),
            principal_scope(AccessPrincipal("user", str(reader.user_id))),
        ):
            project_id = call_signature.bind(reader, *args, **kwargs).arguments.get("project_id")
            project = reader.project(project_id) if project_id is not None else None
            tenant_id = project.tenant_id if project is not None else reader.user.tenant_id
            with tenant_scope(tenant_id):
                return function(reader, *args, **kwargs)

    return evaluate


def visible_notification_assets(
    session: Session, project_id: uuid.UUID, refs: Collection[tuple[str, uuid.UUID]]
) -> set[tuple[str, uuid.UUID]]:
    """Batch admission of complete opaque source requirements, never source content."""
    supported = {kind.value for kind in AssetKind}
    selected = [(kind, identifier) for kind, identifier in refs if kind in supported]
    visible: set[tuple[str, uuid.UUID]] = set()
    for start in range(0, len(selected), 5000):
        rows = session.execute(
            text(
                "SELECT x.kind,x.id FROM jsonb_to_recordset(CAST(:refs AS jsonb)) "
                "AS x(kind text,id uuid) "
                "WHERE lodge_notification_asset_visible(:project,x.kind,x.id)"
            ),
            {
                "project": project_id,
                "refs": json.dumps(
                    [
                        {"kind": kind, "id": str(identifier)}
                        for kind, identifier in selected[start : start + 5000]
                    ]
                ),
            },
        )
        visible.update((kind, identifier) for kind, identifier in rows)
    return visible


def gone_notification_targets(
    session: Session, user_id: uuid.UUID, refs: Collection[tuple[str, uuid.UUID]]
) -> set[tuple[str, uuid.UUID]]:
    """The refs among ``user_id``'s own notifications whose target no longer exists.

    A gone target (deleted, or created on a purged branch) leaves the
    notification readable without its link. Row-level security hides an
    existing but unreadable target exactly as it hides a deleted one, so the
    database answers existence for the recipient's own notification ids only,
    one boolean each, with no content. Two statements per batch.
    """
    selected = sorted({(kind, identifier) for kind, identifier in refs if kind})
    if not selected:
        return set()
    rows = session.execute(
        text(
            "SELECT DISTINCT ON (n.asset_kind, n.asset_id) n.id, n.asset_kind, n.asset_id "
            "FROM notifications n JOIN jsonb_to_recordset(CAST(:refs AS jsonb)) "
            "AS x(kind text, id uuid) ON n.asset_kind = x.kind AND n.asset_id = x.id "
            "WHERE n.user_id = :user"
        ),
        {
            "user": user_id,
            "refs": json.dumps(
                [{"kind": kind, "id": str(identifier)} for kind, identifier in selected]
            ),
        },
    ).all()
    if not rows:
        return set()
    targets = {row.id: (row.asset_kind, row.asset_id) for row in rows}
    exists = session.execute(
        text(
            "SELECT notification_id, target_exists "
            "FROM lodge_notification_targets_exist(CAST(:ids AS uuid[]))"
        ),
        {"ids": list(targets)},
    ).all()
    return {targets[notification_id] for notification_id, present in exists if not present}
