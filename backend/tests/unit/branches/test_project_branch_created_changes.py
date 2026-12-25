from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.project_branches import created_changes


def test_created_branch_changes_use_one_copy_for_new_resources(monkeypatch: Any) -> None:
    branch_id = uuid.uuid4()
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    resource_ids = [uuid.uuid4(), uuid.uuid4()]
    copied: list[dict[str, Any]] = []

    def fake_copy_insert_values(session: Any, *, table: Any, values: Any) -> int:
        copied.extend(values)
        return len(copied)

    monkeypatch.setattr(created_changes, "copy_insert_values", fake_copy_insert_values)
    session = _Session(
        branch=SimpleNamespace(
            id=branch_id,
            project_id=project_id,
            archived_at=None,
            status="active",
        )
    )
    with selected_branch_scope(branch_id):
        count = created_changes.record_created_branch_changes(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            rows=[
                {
                    "resource_kind": "relationship",
                    "resource_id": resource_id,
                    "display_name": "played at",
                    "details": {"relationship_type": "played_at"},
                }
                for resource_id in resource_ids
            ],
        )

    assert count == 2
    assert len(copied) == 2
    assert [row["resource_id"] for row in copied] == resource_ids
    assert all(row["logical_resource_id"] == row["resource_id"] for row in copied)
    assert all(row["change_type"] == "created" for row in copied)
    assert all(row["after_fingerprint"] for row in copied)
    assert session.info["branch_changes_recorded"] == {
        ("relationship", resource_id) for resource_id in resource_ids
    }


def test_created_branch_changes_persist_the_branch_review_contract(
    db_session: Session,
    project: Project,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"created-copy-{uuid.uuid4().hex}",
    )
    db_session.add(branch)
    db_session.commit()
    resource_id = uuid.uuid4()

    with selected_branch_scope(branch.id):
        created_changes.record_created_branch_changes(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            rows=[
                {
                    "resource_kind": "relationship",
                    "resource_id": resource_id,
                    "display_name": "played at",
                    "details": {"relationship_type": "played_at"},
                }
            ],
        )
        db_session.flush()

    change = db_session.exec(
        select(ProjectBranchChange).where(
            ProjectBranchChange.branch_id == branch.id,
            ProjectBranchChange.resource_id == resource_id,
        )
    ).one()
    assert change.logical_resource_id == resource_id
    assert change.change_type == "created"
    assert change.staged is False
    assert change.details == {"relationship_type": "played_at"}
    assert change.after_fingerprint


def test_failed_branch_update_does_not_suppress_a_later_orm_marker(
    db_session: Session,
    project: Project,
) -> None:
    branch_name = f"transaction-marker-{uuid.uuid4().hex}"
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=branch_name,
    )
    db_session.add(branch)
    db_session.commit()
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        entity_type="marker_test",
        canonical_name="before",
    )
    with selected_branch_scope(branch.id):
        db_session.add(entity)
        db_session.commit()
        created_fingerprint = db_session.exec(
            select(ProjectBranchChange.after_fingerprint).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_id == entity.id,
            )
        ).one()

        entity.canonical_name = "failed-update"
        db_session.flush()

    with selected_branch_scope(None):
        db_session.add(
            ProjectBranch(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=branch_name,
            )
        )
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()

    with selected_branch_scope(branch.id):
        entity = db_session.get(Entity, entity.id)
        assert entity is not None
        entity.canonical_name = "after-failed-update"
        db_session.commit()

        change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_kind == "entity",
                ProjectBranchChange.resource_id == entity.id,
            )
        ).one()
    # A row the branch created stays "created" until its first commit; the new
    # fingerprint and name show the later write was recorded.
    assert change.change_type == "created"
    assert change.display_name == "after-failed-update"
    assert change.after_fingerprint
    assert change.after_fingerprint != created_fingerprint


class _Session:
    def __init__(self, *, branch: Any) -> None:
        self.branch = branch
        self.info: dict[str, Any] = {}

    def get(self, _model: Any, row_id: uuid.UUID) -> Any:
        return self.branch if row_id == self.branch.id else None
