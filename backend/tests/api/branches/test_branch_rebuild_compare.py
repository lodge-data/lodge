"""A branch working copy rebuilds from the Main entity's ledger rows plus its own."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope, visible_scoped_row_or_none
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_ledger.fold import fold_user_overrides
from backend.modules.ontology.entity_ledger.store import load_ledger_rows
from backend.modules.ontology.rebuild_compare.scan import rebuild_compare
from backend.tests.api.branches.test_branch_entity_profile_writes import _branch, _main_person, _patch
from backend.tests.support.database_roles import owner_role

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_edit_on_main_fork_on_a_branch_edit_the_copy_both_rebuild_exactly(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = _main_person(db_session, project)
    entity_id = entity.id
    main_edit = _patch(admin_client, entity_id, {"middle_name": "Christine"}, {})
    assert main_edit.status_code == 200, main_edit.text
    branch = _branch(db_session, project)
    headers = {"X-Lodge-Branch-Id": str(branch.id)}
    branch_edit = _patch(admin_client, entity_id, {"family_name": "Shaffer"}, headers)
    assert branch_edit.status_code == 200, branch_edit.text
    db_session.expire_all()
    with selected_branch_scope(branch.id):
        copy = visible_scoped_row_or_none(db_session, Entity, entity_id)
    assert copy is not None and copy.id != entity_id

    with owner_role(db_session):
        main_report = rebuild_compare(db_session.connection(), project.id)
        branch_report = rebuild_compare(db_session.connection(), project.id, branch_id=branch.id)
        with selected_branch_scope(branch.id):
            rows = load_ledger_rows(db_session, [copy])[copy.id]
    from backend.modules.ontology.entity_ledger.store import logical_entity_ids

    print("LOGICAL", logical_entity_ids(db_session, [copy]), copy.project_branch_id, branch.id)
    print("ROWS", [(r.write_scope, r.contribution_key) for r in rows])
    assert main_report.ok, main_report.as_dict()
    assert branch_report.ok, branch_report.as_dict()
    # The copy was compared (not the Main row it forked), and sees both edits.
    assert branch_report.entities_scanned == 1
    assert fold_user_overrides(rows)["properties"] == {
        "middle_name": "Christine",
        "family_name": "Shaffer",
    }
    # Main's own rebuild does not see the branch edit.
    main_rows = load_ledger_rows(db_session, [db_session.get(Entity, entity_id)])[entity_id]
    assert fold_user_overrides(main_rows)["properties"] == {"middle_name": "Christine"}
