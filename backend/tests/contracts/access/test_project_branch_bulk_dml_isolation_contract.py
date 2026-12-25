from __future__ import annotations

import uuid

import pytest
from sqlalchemy import insert, update
from sqlmodel import Session

from backend.core.ontology.branch_scope import (
    BranchScopeViolation,
)
from backend.core.ontology.branch_scope import (
    project_branch_scope as branch_scope,
)
from backend.models.base import utcnow
from backend.models.communications.conversations import Conversation
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable


def _table(project: Project, name: str) -> DataTable:
    return DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"branch_contract_{uuid.uuid4().hex[:16]}",
        columns=[{"name": "value", "type": "text"}],
        row_count=1,
        source_filename="contract.csv",
    )


def test_bulk_orm_dml_is_stamped_and_cannot_mutate_main(
    db_session: Session,
    project: Project,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Bulk DML branch",
        clock_at=utcnow(),
    )
    main_table = _table(project, "Main bulk table")
    db_session.add_all((branch, main_table))
    db_session.commit()

    branch_table_id = uuid.uuid4()
    with branch_scope(branch.id):
        db_session.execute(
            insert(DataTable),
            [
                {
                    "id": branch_table_id,
                    "tenant_id": project.tenant_id,
                    "project_id": project.id,
                    "display_name": "Branch bulk table",
                    "pg_table_name": f"branch_contract_{uuid.uuid4().hex[:16]}",
                    "columns": [{"name": "value", "type": "text"}],
                    "row_count": 1,
                    "source_filename": "contract.csv",
                }
            ],
        )
        db_session.execute(
            update(DataTable)
            .where(DataTable.id.in_((main_table.id, branch_table_id)))
            .values(display_name="Branch mutation")
        )
        with pytest.raises(BranchScopeViolation, match="cannot move"):
            db_session.execute(
                update(DataTable)
                .where(DataTable.id == branch_table_id)
                .values(project_branch_id=None)
            )
        db_session.commit()

    db_session.expire_all()
    assert db_session.get(DataTable, main_table.id).display_name == "Main bulk table"
    assert db_session.get(DataTable, branch_table_id) is None
    with branch_scope(branch.id):
        branch_table = db_session.get(DataTable, branch_table_id)
        assert branch_table is not None
        assert branch_table.display_name == "Branch mutation"


def test_bulk_conversation_updates_follow_the_user_across_branches(
    db_session: Session,
    project: Project,
    normal_user,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Conversation DML branch",
        clock_at=utcnow(),
    )
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=normal_user.id,
        title="Main title",
    )
    db_session.add_all((branch, conversation))
    db_session.commit()

    with branch_scope(branch.id):
        db_session.execute(
            update(Conversation)
            .where(Conversation.id == conversation.id)
            .values(title="Branch-visible title")
        )
        db_session.commit()

    db_session.refresh(conversation)
    assert conversation.title == "Branch-visible title"
