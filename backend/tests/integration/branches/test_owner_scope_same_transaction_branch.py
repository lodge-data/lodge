"""A branch created earlier in the same transaction is its project's own, for every reader.

``owner_main_scope`` reads the selected branch's project on the caller's session.
A lookup on another connection would not see a branch this transaction created,
would call it foreign, and would read the project's own branch work on Main.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_lookup import branch_project_and_status
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.cross_project import foreign_main_entity
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def test_a_record_of_a_branch_made_in_this_transaction_is_read_on_that_branch(
    db_session: Session, project: Project
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"same-tx-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.flush()
    with selected_branch_scope(branch.id):
        record = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=branch.id,
            entity_type="team",
            canonical_name="Branch-only team",
        )
        db_session.add(record)
        db_session.flush()
        # Another connection cannot see the branch yet: this is the case at issue.
        assert branch_project_and_status(branch.id) is None

        found = foreign_main_entity(db_session, record.id, project.id)

    assert found is not None and found.id == record.id
