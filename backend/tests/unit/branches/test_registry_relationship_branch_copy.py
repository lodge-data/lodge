"""Re-asserting a Main relationship on a branch edits a working copy, never a second edge."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import branch_scope_clause, selected_branch_scope
from backend.core.ontology.branch_visibility import is_main_owned
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    start_projection_run,
)
from backend.modules.project_branches.branches import enqueue_branch_run
from backend.modules.project_branches.merge import claim_branch_run, execute_branch_run
from backend.tests.unit.branches.test_project_branch_relationship_endpoint_promotion import (
    _branch,
    _commit_only_relationship,
    _entity,
)

pytestmark = pytest.mark.unit

_TYPE = "has_research_case"


def _envelope(session: Session, project: Project, **overrides):
    return start_projection_run(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        projector_id="registry_branch_test",
        write_scope=f"registry_branch_test:{uuid.uuid4()}",
        **overrides,
    )[1]


def _edges(session: Session, source_id: uuid.UUID, target_id: uuid.UUID):
    return list(
        session.exec(
            select(EntityRelationship).where(
                EntityRelationship.from_entity_id == source_id,
                EntityRelationship.to_entity_id == target_id,
                EntityRelationship.relationship_type == _TYPE,
                branch_scope_clause(EntityRelationship),
            )
        ).all()
    )


def _main_link(session: Session, project: Project):
    source = _entity(session, project, "Athlete")
    target = _entity(session, project, "Research Case")
    main = create_relationship(
        session,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type=_TYPE,
        properties={"status": "draft"},
        projection_envelope=_envelope(
            session, project, review_status=REVIEW_STATUS_MANUAL_ASSERTED
        ),
    )
    session.commit()
    return source, target, main


def _reassert(session: Session, project: Project, source, target) -> EntityRelationship:
    return create_relationship(
        session,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type=_TYPE,
        projection_envelope=_envelope(session, project),
    )


def test_branch_reassert_of_a_main_link_shows_one_edge_and_leaves_main_untouched(
    db_session: Session, project: Project
) -> None:
    source, target, main = _main_link(db_session, project)
    main_id, main_run = main.id, main.projection_run_id
    branch = _branch(db_session, project, "Reassert")

    with selected_branch_scope(branch.id):
        working = _reassert(db_session, project, source, target)
        db_session.commit()
        visible = _edges(db_session, source.id, target.id)

    assert [row.id for row in visible] == [working.id]
    assert working.id != main_id
    assert working.project_branch_id == branch.id
    assert working.properties == {"status": "draft"}
    db_session.expire_all()
    persisted_main = db_session.get(EntityRelationship, main_id)
    assert persisted_main is not None
    assert persisted_main.projection_run_id == main_run
    assert persisted_main.review_status == REVIEW_STATUS_MANUAL_ASSERTED
    assert [row.id for row in _edges(db_session, source.id, target.id)] == [main_id]


def test_second_branch_reassert_reuses_the_working_copy(
    db_session: Session, project: Project
) -> None:
    source, target, _ = _main_link(db_session, project)
    branch = _branch(db_session, project, "Reassert twice")

    with selected_branch_scope(branch.id):
        first_id = _reassert(db_session, project, source, target).id
        second_id = _reassert(db_session, project, source, target).id
        db_session.commit()

    assert first_id == second_id


def test_merging_a_reasserted_link_keeps_one_edge_on_main(
    db_session: Session, project: Project
) -> None:
    source, target, main = _main_link(db_session, project)
    main_id = main.id
    branch = _branch(db_session, project, "Reassert and merge")

    with selected_branch_scope(branch.id):
        working = _reassert(db_session, project, source, target)
        db_session.flush()
        _commit_only_relationship(db_session, branch, working.id)
        db_session.commit()
        run = enqueue_branch_run(db_session, branch=branch, action="merge", actor_id=None)
        db_session.commit()
        claimed = claim_branch_run(db_session, run_id=run.id)
        assert claimed is not None
        execute_branch_run(db_session, run=claimed)

    db_session.expire_all()
    on_main = _edges(db_session, source.id, target.id)
    assert len(on_main) == 1
    assert on_main[0].id == main_id
    assert is_main_owned(on_main[0], db_session)
