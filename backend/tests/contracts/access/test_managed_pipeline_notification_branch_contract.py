"""Managed-pipeline approval notifications must not cross branch scope."""

from __future__ import annotations

import ast
import uuid
from pathlib import Path

import pytest
from sqlmodel import Session, select

import backend.modules.managed_pipelines.runtime.writeback as writeback_runtime
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.communications.notifications import Notification
from backend.models.events.domain_events import DomainEvent
from backend.models.pipelines.runs import ManagedPipelineWritebackEffect
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project

pytestmark = pytest.mark.contract

_BACKEND_ROOT = Path(__file__).resolve().parents[3]
_REVIEWED_NOTIFICATION_BULK_WRITER = Path("modules/notifications/dispatch.py")


def _notification_core_insert_sites() -> list[Path]:
    sites: list[Path] = []
    for path in _BACKEND_ROOT.rglob("*.py"):
        if "tests" in path.parts:
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        postgres_insert_names: set[str] = set()
        notification_names: set[str] = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            if node.module == "sqlalchemy.dialects.postgresql":
                postgres_insert_names.update(
                    alias.asname or alias.name for alias in node.names if alias.name == "insert"
                )
            if node.module == "backend.models.communications.notifications":
                notification_names.update(
                    alias.asname or alias.name
                    for alias in node.names
                    if alias.name == "Notification"
                )
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            if node.func.id not in postgres_insert_names or not node.args:
                continue
            model = node.args[0]
            if isinstance(model, ast.Name) and model.id in notification_names:
                sites.append(path.relative_to(_BACKEND_ROOT))
    return sites


def test_notification_core_bulk_insert_has_one_reviewed_owner() -> None:
    assert _notification_core_insert_sites() == [_REVIEWED_NOTIFICATION_BULK_WRITER]


def test_approval_notification_is_written_on_main_from_a_branch(
    db_session: Session,
    project: Project,
    normal_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Approval notification branch {uuid.uuid4()}",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.flush()

    effect = ManagedPipelineWritebackEffect(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        run_node_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        effect_key="approval-notification",
        status="pending_review",
        target_kind="notification",
        payload={},
    )
    monkeypatch.setattr(
        writeback_runtime,
        "_approver_ids",
        lambda _session, _project: {normal_user.id},
    )

    with project_branch_scope(branch.id):
        writeback_runtime._notify_approvers(
            db_session,
            project=project,
            effect=effect,
            actor_id=None,
        )

    db_session.commit()

    with project_branch_scope(branch.id):
        event = db_session.exec(select(DomainEvent).where(DomainEvent.asset_id == effect.id)).one()
    notification = db_session.exec(
        select(Notification).where(Notification.event_id == event.id)
    ).one()
    assert notification.user_id == normal_user.id
    assert notification.project_id == project.id
    assert notification.project_branch_id is None
