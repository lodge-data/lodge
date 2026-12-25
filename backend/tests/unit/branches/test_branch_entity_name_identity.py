"""A display name cannot replace entity identity during branch promotion."""

import pytest
from sqlmodel import select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.project_branches import ProjectBranchChange
from backend.modules.project_branches.branch_checks import branch_checks
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    set_change_staged,
)
from backend.modules.project_branches.merge import claim_branch_run, execute_branch_run
from backend.tests.unit.branches.test_project_branch_bulk_checks import _commit_resource
from backend.tests.unit.branches.test_project_branch_relationship_endpoint_promotion import _branch, _entity


@pytest.mark.parametrize("bulk", [False, True])
def test_merge_preserves_same_name_source_assertions(db_session, project, monkeypatch, bulk):
    monkeypatch.setattr(
        "backend.modules.project_branches.branch_checks_bulk_graph.should_use_bulk_graph_checks",
        lambda *args, **kwargs: bulk,
    )
    main = _entity(db_session, project, "Shared name")
    main.properties = {"registry_identifier": "first-source"}
    db_session.add(main)
    db_session.commit()
    target = _entity(db_session, project, "Research Case")
    branch = _branch(db_session, project, "Independent identities")
    with selected_branch_scope(branch.id):
        person = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=branch.id,
            entity_type=main.entity_type,
            canonical_name=main.canonical_name,
            properties={"registry_identifier": "second-source"},
            source_locator={"url": "https://example.test/second-source"},
        )
        db_session.add(person)
        db_session.flush()
        edge = EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=branch.id,
            from_entity_id=person.id,
            to_entity_id=target.id,
            relationship_type="has_research_case",
            source_locator={"url": "https://example.test/relationship"},
        )
        db_session.add(edge)
        db_session.flush()
        changes = db_session.exec(
            select(ProjectBranchChange).where(ProjectBranchChange.branch_id == branch.id)
        ).all()
        assert len(changes) == 2
        for change in changes:
            set_change_staged(
                db_session, branch=branch, change_id=change.id, staged=True, actor_id=None
            )
        commit = commit_staged_changes(
            db_session, branch=branch, actor_id=None, message="Preserve source assertions"
        )
        db_session.commit()
        run = enqueue_branch_run(db_session, branch=branch, action="merge", actor_id=None)
        db_session.commit()
        claimed = claim_branch_run(db_session, run_id=run.id)
        assert claimed is not None
        report = execute_branch_run(db_session, run=claimed)
        assert report["promoted"]["entity"] == 1
        assert report["promoted"]["relationship"] == 1
        assert report["retain_source"] is True
        assert str(commit.id) == report["commit_id"]
    db_session.expire_all()
    for entity_id, identifier in [(main.id, "first-source"), (person.id, "second-source")]:
        row = db_session.get(Entity, entity_id)
        assert row is not None and is_main_owned(row, db_session)
        assert row.canonical_name == "Shared name"
        assert row.properties["registry_identifier"] == identifier
        if entity_id == person.id:
            assert row.source_locator == {"url": "https://example.test/second-source"}
    persisted_edge = db_session.get(EntityRelationship, edge.id)
    assert persisted_edge is not None and is_main_owned(persisted_edge, db_session)
    assert persisted_edge.from_entity_id == person.id
    assert persisted_edge.to_entity_id == target.id
    assert persisted_edge.source_locator == {"url": "https://example.test/relationship"}


@pytest.mark.parametrize("bulk", [False, True])
def test_unique_glossary_name_still_blocks_merge(db_session, project, monkeypatch, bulk):
    monkeypatch.setattr(
        "backend.modules.project_branches.branch_checks_bulk_graph.should_use_bulk_graph_checks",
        lambda *args, **kwargs: bulk,
    )
    main = GlossaryTerm(project_id=project.id, tenant_id=project.tenant_id, term="Shared term")
    db_session.add(main)
    db_session.flush()
    branch = _branch(db_session, project, "Unique names")
    with selected_branch_scope(branch.id):
        term = GlossaryTerm(
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=branch.id,
            term=main.term,
        )
        db_session.add(term)
        db_session.flush()
        _commit_resource(
            db_session,
            branch=branch,
            kind="glossary_term",
            resource_id=term.id,
            display_name=term.term,
        )
        checks = branch_checks(db_session, branch)
    assert checks["ready"] is False
    names = next(c for c in checks["checks"] if c["name"] == "no_live_name_conflicts")
    assert names["status"] == "failed"
    assert term.project_branch_id == branch.id
    assert main.project_branch_id is None
