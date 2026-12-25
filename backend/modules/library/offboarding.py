"""Move a departed person's My files into "Former members / <name>".

Deactivating a person, deleting them, or removing their last route into a
project queues ``library_offboard`` work from database triggers (migration
0749), so every path that ends someone's access is covered. The worker checks
again that the person really lost access before moving anything, because
membership can be restored between the trigger and the run.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.authz.resolver import resolve_project_authz
from backend.models.access.users import User
from backend.modules.permissions.data_access import work
from backend.workers.access_context import require_system_access

FORMER_MEMBERS_RULE = "library:former_members"


def _still_has_access(session: Session, project_id: uuid.UUID, user: User | None) -> bool:
    if user is None or not user.is_active:
        return False
    return resolve_project_authz(session, project_id, user) is not None


def run_offboarding(session: Session, item: work.WorkItem) -> dict[str, Any]:
    require_system_access()
    assert item.project_id is not None
    user_id = uuid.UUID(item.payload["user_id"])
    if _still_has_access(session, item.project_id, session.get(User, user_id)):
        return {"moved": False, "reason": "The person still has access to this project"}
    folder = session.scalar(
        text("SELECT lodge_library_offboard_member(:project, :user)"),
        {"project": item.project_id, "user": user_id},
    )
    if folder is None:
        return {"moved": False, "reason": "No My files folder to move"}
    rule = session.execute(
        text(
            "SELECT id FROM access_rules WHERE project_id = :project AND managed_for = :managed "
            "AND applied_version < version"
        ),
        {"project": item.project_id, "managed": FORMER_MEMBERS_RULE},
    ).first()
    if rule is not None:
        # Administrators receive the Former members key through the ordinary,
        # observable and cancellable rule application.
        work.enqueue_rule_change(
            session, item.project_id, rule.id, "rule_apply", requested_by=None, rule_kind="grant"
        )
    return {"moved": True, "folder_id": str(folder)}
