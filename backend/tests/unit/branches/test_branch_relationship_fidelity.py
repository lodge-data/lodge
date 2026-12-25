"""Only fully identical relationship records may be skipped during a merge."""

from datetime import datetime, timezone

import pytest
from sqlmodel import select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.knowledge.entities import EntityRelationship
from backend.modules.project_branches.branch_checks_bulk_support import (
    relationship_conflicts as bulk_conflicts,
)
from backend.modules.project_branches.branch_conflicts import relationship_conflicts
from backend.modules.project_branches.branches import enqueue_branch_run
from backend.modules.project_branches.merge import claim_branch_run, execute_branch_run
from backend.tests.unit.branches.test_project_branch_relationship_endpoint_promotion import (
    _branch,
    _commit_only_relationship,
    _entity,
)


@pytest.mark.parametrize("bulk", [False, True])
@pytest.mark.parametrize(
    "difference", [None, "properties", "source_locator", "valid_from", "confidence"]
)
def test_relationship_content_equality(db_session, project, bulk, difference):
    source = _entity(db_session, project, "Athlete")
    target = _entity(db_session, project, "Research Case")
    content = dict(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="has_research_case",
        properties={"status": "draft"},
        source_locator={"url": "https://example.test/evidence"},
    )
    # Multiple identical Main rows must still yield only one skipped branch row.
    db_session.add_all([EntityRelationship(**content), EntityRelationship(**content)])
    db_session.commit()
    branch = _branch(db_session, project, "Content fidelity")
    with selected_branch_scope(branch.id):
        row = EntityRelationship(**content, project_branch_id=branch.id)
        if difference:
            setattr(
                row,
                difference,
                {
                    "properties": {"status": "terminal"},
                    "source_locator": {"url": "https://example.test/other-evidence"},
                    "valid_from": datetime(2024, 1, 1, tzinfo=timezone.utc),
                    "confidence": 0.75,
                }[difference],
            )
        db_session.add(row)
        db_session.flush()
        commit = _commit_only_relationship(db_session, branch, row.id)
        db_session.commit()
        conflicts = (
            bulk_conflicts(db_session, branch, commit)
            if bulk
            else relationship_conflicts(db_session, branch, [row])
        )
        assert len(conflicts) == int(difference is None)
        assert all(item.auto_skippable for item in conflicts)
        row_id = row.id
        expected = getattr(row, difference) if difference else None
        run = enqueue_branch_run(db_session, branch=branch, action="merge", actor_id=None)
        db_session.commit()
        claimed = claim_branch_run(db_session, run_id=run.id)
        assert claimed is not None
        report = execute_branch_run(db_session, run=claimed)
        assert report["promoted"].get("relationship", 0) == int(difference is not None)
        assert len(report["skipped_already_in_main"]) == int(difference is None)
        persisted = db_session.exec(
            select(EntityRelationship)
            .where(EntityRelationship.id == row_id)
            .execution_options(include_all_project_branches=True, populate_existing=True)
        ).one()
        assert is_main_owned(persisted, db_session) == (difference is not None)
        if difference:
            assert getattr(persisted, difference) == expected
