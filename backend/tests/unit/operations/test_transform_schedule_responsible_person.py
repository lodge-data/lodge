"""A scheduled transform stops when the person it runs for can no longer edit it."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.ops.tasks.pipelines.transforms import run_scheduled_transform_dispatch
from backend.core.transforms.scheduler import dispatch_due_transforms
from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.projects.projects import Project
from backend.models.transforms import Transform
from backend.modules.versions.snapshots.transform import snapshot_transform
from backend.tests.support.asset_sharing_api import member
from backend.tests.unit.operations.transform_scheduler_test_helpers import (
    seed_input,
    seed_transform,
)

pytestmark = pytest.mark.unit


def _scheduled(session: Session, project: Project, **fields) -> Transform:
    upstream = seed_input(
        session, project, suffix=f"rp_{uuid.uuid4().hex[:8]}", rows=[{"id": 1, "label": "x"}]
    )
    return seed_transform(
        session,
        project,
        display_name=f"rp_{uuid.uuid4().hex[:8]}",
        source_code=f'SELECT * FROM "{upstream.pg_table_name}"',
        inputs=[{"kind": "datatable", "id": str(upstream.id)}],
        schedule_cron="*/5 * * * *",
        **fields,
    )


def test_a_current_editor_keeps_the_schedule_running(
    db_session: Session, project: Project, normal_user: User
) -> None:
    member(db_session, project, normal_user, role="editor")
    transform = _scheduled(db_session, project, created_by=normal_user.id)

    result = dispatch_due_transforms(db_session)

    assert (result.dispatched, result.stopped) == (1, ())
    assert transform.schedule_cron == "*/5 * * * *"


@pytest.mark.parametrize("role", [None, "viewer"])
def test_a_person_who_cannot_edit_does_not_run_and_the_schedule_is_turned_off(
    db_session: Session, project: Project, normal_user: User, role: str | None
) -> None:
    if role is not None:
        member(db_session, project, normal_user, role=role)
    transform = _scheduled(
        db_session, project, created_by=normal_user.id, auto_rerun_on_upstream=True
    )

    result = dispatch_due_transforms(db_session)

    assert (result.dispatched, result.failed) == (0, 0)
    [stopped] = result.stopped
    assert (stopped.transform_id, stopped.responsible_user_id) == (transform.id, normal_user.id)
    assert (stopped.schedule_cron, stopped.auto_rerun_on_upstream) == ("*/5 * * * *", True)
    assert transform.last_run_at is None and transform.output_asset_id is None
    assert (transform.schedule_cron, transform.auto_rerun_on_upstream) == (None, False)


def test_a_deactivated_person_and_a_deleted_one_do_not_run(
    db_session: Session, project: Project, normal_user: User
) -> None:
    member(db_session, project, normal_user, role="editor")
    normal_user.is_active = False
    db_session.add(normal_user)
    db_session.commit()
    _scheduled(db_session, project, created_by=normal_user.id)
    # Deleting a person clears ``created_by``.
    _scheduled(db_session, project, created_by=None)

    result = dispatch_due_transforms(db_session)

    assert result.dispatched == 0
    assert {item.responsible_user_id for item in result.stopped} == {normal_user.id, None}


def test_the_last_person_to_save_answers_for_it_not_the_creator(
    db_session: Session, project: Project, normal_user: User, admin_user: User
) -> None:
    taken_over = _scheduled(db_session, project, created_by=normal_user.id)
    snapshot_transform(db_session, taken_over.id, label="created", actor_id=normal_user.id)
    snapshot_transform(db_session, taken_over.id, label="edit", actor_id=admin_user.id)
    left_behind = _scheduled(db_session, project, created_by=admin_user.id)
    snapshot_transform(db_session, left_behind.id, label="edit", actor_id=normal_user.id)

    result = dispatch_due_transforms(db_session)

    assert result.dispatched == 1
    assert [item.transform_id for item in result.stopped] == [left_behind.id]


def test_turning_a_schedule_off_is_audited(
    db_session: Session, project: Project, normal_user: User
) -> None:
    transform = _scheduled(db_session, project, created_by=normal_user.id)

    run_scheduled_transform_dispatch(db_session)

    event = db_session.scalars(
        select(AuditLog).where(col(AuditLog.event_type) == "transform.schedule.stopped")
    ).one()
    assert event.target_id == str(transform.id)
    assert event.details["schedule_cron"] == "*/5 * * * *"
