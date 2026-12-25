"""Acknowledge failing tasks in the Library tasks list, or take that back.

A dismissal names a source and the failure the person saw. Only sources in
the caller's own current attention list can be dismissed or restored, so a key
for something the caller cannot see changes nothing and reveals nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

import sqlalchemy as sa
from sqlmodel import Session, col

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.run_attention_dismissals import RunAttentionDismissal
from backend.modules.activity.attention import (
    AttentionItem,
    checkout_dismissals,
    checkout_scope,
)


def dismiss_attention(
    session: Session,
    project: Project,
    items: Iterable[AttentionItem],
    source_keys: set[str],
    *,
    user_id: uuid.UUID | None,
) -> int:
    """Record the current failure of each named source as seen. Returns how many."""
    existing = checkout_dismissals(session, project)
    now = utcnow()
    dismissed = 0
    for item in items:
        if item.source_key not in source_keys or item.state == "dismissed":
            continue
        row = existing.get(item.source_key) or RunAttentionDismissal(
            tenant_id=project.tenant_id,
            project_id=project.id,
            checkout_branch_id=current_project_branch_id(),
            source_key=item.source_key,
        )
        row.dismissed_through = item.occurred_at
        row.dismissed_run_id = item.run_id
        row.dismissed_by_user_id = user_id
        row.dismissed_at = now
        session.add(row)
        dismissed += 1
    return dismissed


def restore_attention(
    session: Session,
    project: Project,
    items: Iterable[AttentionItem],
    source_keys: set[str],
) -> int:
    """Count the named dismissed sources as failing again. Returns how many."""
    restorable = [
        item.source_key
        for item in items
        if item.state == "dismissed" and item.source_key in source_keys
    ]
    if not restorable:
        return 0
    session.execute(
        sa.delete(RunAttentionDismissal).where(
            *checkout_scope(project),
            col(RunAttentionDismissal.source_key).in_(restorable),
        )
    )
    return len(restorable)
