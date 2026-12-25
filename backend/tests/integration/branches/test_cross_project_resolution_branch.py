"""Cross-project blocking reads the source overlay and the target's Main."""

import pytest
from fastapi import HTTPException

from backend.api.admin_entity.resolution_run_cross_project import cross_project_request
from backend.api.admin_entity.resolution_run_requests import EntityResolutionRunCreate
from backend.core.ontology.branch_scope import BranchScopeViolation, selected_branch_scope
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.cross_project_resolution.blocking import BlockingScope
from backend.tests.integration.ontology.test_cross_project_resolution import (
    LINK,
    Pair,
    _auth,
    _execute,
    _links,
    _run,
    blocked_for,
)
from backend.tests.integration.ontology.test_cross_project_resolution import (
    pair as pair,
)
from backend.tests.support.branch_main_writes import new_branch
from backend.tests.support.cross_project_world import add_entity, add_project


def test_new_person_on_source_branch_matches_only_published_target(db_session, project):
    target = add_project(db_session, project.owner_id, "Target")
    source_branch = new_branch(db_session, project)
    target_branch = new_branch(db_session, target)
    published = add_entity(db_session, target, "Test Coach", "person")
    with selected_branch_scope(target_branch.id):
        add_entity(db_session, target, "Test Coach", "person")
    with selected_branch_scope(source_branch.id):
        source = add_entity(db_session, project, "Test Coach", "person")
        scope = BlockingScope(
            tenant_id=project.tenant_id,
            source_project_id=project.id,
            target_project_id=target.id,
            source_entity_type="person",
            target_entity_type="person",
            source_tuple_ids=frozenset(),
            target_tuple_ids=frozenset(),
        )
        world = Pair(project, target, _contract(project), {}, {})
        pairs = blocked_for(db_session, world, scope)
        assert set(pairs.pairs) == {(source.id, published.id)}
    main = blocked_for(db_session, world, scope)
    assert main.source_count == 0


def _contract(project) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={"blocking_rules": ["canonical_name_normalized", "name_trigram"]},
    )


def test_branch_worker_applies_matches_once_without_writing_main(
    db_session,
    pair,
    session_factory,
):
    world = pair
    branch = new_branch(db_session, world.project)
    with selected_branch_scope(branch.id):
        first = _execute(db_session, _run(db_session, world), session_factory)
        assert first.status == "completed", first.error_text
        expected = {(world.io[n].id, world.roster[n].id) for n in ("Ana Ruiz", "Cara Diaz")}
        assert _links(db_session) == expected
        second = _execute(db_session, _run(db_session, world), session_factory)
        assert second.status == "completed", second.error_text
        assert second.counts["links_created"] == 0
    assert _links(db_session) == set()


def test_request_uses_only_its_active_source_branch(db_session, pair):
    source_branch = new_branch(db_session, pair.project)
    foreign_branch = new_branch(db_session, pair.hub)
    body = EntityResolutionRunCreate(
        project_id=pair.project.id,
        target_project_id=pair.hub.id,
        link_relationship_type=LINK,
        entity_type_name="person",
    )
    user = _auth(pair.project.owner_id, admin=True)
    with selected_branch_scope(source_branch.id):
        assert (
            cross_project_request(db_session, body=body, user=user)["link_relationship_type"]
            == LINK
        )
    with selected_branch_scope(foreign_branch.id), pytest.raises(HTTPException) as rejected:
        cross_project_request(db_session, body=body, user=user)
    assert rejected.value.status_code == 404


def test_branch_can_review_a_pair_still_open_on_main(db_session, pair, session_factory):
    first = _execute(db_session, _run(db_session, pair, apply=False), session_factory)
    assert first.status == "completed", first.error_text
    with selected_branch_scope(new_branch(db_session, pair.project).id):
        branch_run = _execute(db_session, _run(db_session, pair), session_factory)
        assert branch_run.status == "completed", branch_run.error_text
        assert branch_run.counts["links_created"] == 2
        assert branch_run.counts["review_pairs"] == 1
    assert _links(db_session) == set()


def test_worker_rolls_back_when_source_branch_closes(db_session, pair, session_factory):
    branch = new_branch(db_session, pair.project)
    with selected_branch_scope(branch.id):
        run = _run(db_session, pair)
    branch.status = "merged"
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        with pytest.raises(BranchScopeViolation, match="merged into Main and is read-only"):
            _execute(db_session, run, session_factory)
        db_session.rollback()
        assert _links(db_session) == set()
    assert _links(db_session) == set()
