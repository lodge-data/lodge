"""Admit only the exact captured targets of a currently leased reviewed application."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.resolution_authority import (
    require_resolution_authority,
    resolution_rule_versions,
)
from backend.modules.permissions.data_access.rule_store import RuleConflict


def require_review_write(
    session: Session,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    review_id: uuid.UUID,
    kind: str,
    targets: Sequence[uuid.UUID],
) -> None:
    row = session.execute(
        text(
            "SELECT r.approved_by,r.rule_versions FROM lodge_private.resolution_input_reviews r "
            "JOIN access_work w ON w.id=r.apply_work_id WHERE r.id=:review AND r.project_id=:p "
            "AND r.revoked_at IS NULL AND r.approved_at IS NOT NULL AND r.applied_at IS NULL "
            "AND w.status='running' AND w.lease_until>statement_timestamp()"
        ),
        {"review": review_id, "p": project_id},
    ).one_or_none()
    if row is None or row.approved_by != actor_id or kind != "entity":
        raise RuleConflict("The exact reviewed resolution is no longer admitted")
    assert actor_id is not None
    versions = resolution_rule_versions(session, project_id)
    if versions != row.rule_versions:
        raise RuleConflict("Protected input rules changed. Review the current source.")
    require_resolution_authority(session, project_id, actor_id)
    count = session.scalar(
        text(
            "SELECT count(*) FROM lodge_private.resolution_review_inputs WHERE "
            "review_id=:review AND target_kind=:kind AND target_id=ANY(:ids)"
        ),
        {"review": review_id, "kind": kind, "ids": list(set(targets))},
    )
    if count != len(set(targets)):
        raise RuleConflict("The resolution tried to change an input outside its reviewed source")
