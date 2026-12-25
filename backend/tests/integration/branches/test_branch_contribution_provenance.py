"""Both merge-check paths recognize scoped accepted source contributions."""

import uuid

import pytest
from sqlmodel import select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches import branch_checks_bulk_graph
from backend.modules.project_branches.branch_checks import branch_checks
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    set_change_staged,
)
from backend.modules.project_branches.merge import claim_branch_run, execute_branch_run


@pytest.mark.integration
@pytest.mark.parametrize("bulk", [False, True])
@pytest.mark.parametrize(
    "variant",
    [
        "accepted",
        "tenantless",
        "inline",
        "none",
        "tenant",
        "project",
        "branch",
        "main",
        "stale",
        "rejected",
        "negated",
    ],
)
def test_contribution_evidence_at_merge_check_call_sites(
    db_session, project, monkeypatch, bulk, variant
):
    if variant == "tenantless":
        project.tenant_id = None
        db_session.add(project)
        db_session.flush()
    accepted = variant in {"accepted", "tenantless"}
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Evidence")
    other_branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Other")
    other_project = Project(name="Other", owner_id=project.owner_id, tenant_id=project.tenant_id)
    entities = [
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="fixture",
            canonical_name=name,
            source_locator={"row": name},
        )
        for name in ("One", "Two")
    ]
    source = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Evidence source",
        pg_table_name=f"data_{uuid.uuid4().hex}",
        row_count=1,
    )
    db_session.add_all([branch, other_branch, other_project, source, *entities])
    db_session.flush()
    with project_branch_scope(branch.id):
        edge = EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=entities[0].id,
            to_entity_id=entities[1].id,
            relationship_type="supports",
            source_locator={"row": 1} if variant == "inline" else None,
        )
        db_session.add(edge)
        db_session.flush()
        if variant not in {"none", "inline"}:
            contribution = OntologyRelationshipContribution(
                project_id=other_project.id if variant == "project" else project.id,
                tenant_id=uuid.uuid4() if variant == "tenant" else project.tenant_id,
                project_branch_id=(
                    None
                    if variant == "main"
                    else other_branch.id
                    if variant == "branch"
                    else branch.id
                ),
                relationship_id=edge.id,
                relationship_type=edge.relationship_type,
                from_entity_id=edge.from_entity_id,
                to_entity_id=edge.to_entity_id,
                source_asset_kind="datatable",
                source_asset_id=source.id,
                source_locator={"row": 1},
                contribution_key="source-row-1",
                status="stale" if variant == "stale" else "active",
                review_status="rejected" if variant == "rejected" else "accepted",
                polarity="negated" if variant == "negated" else "asserted",
            )
            # Deliberately seed cross-scope assertions to test the read boundary,
            # independently of the ORM's write guard.
            db_session.connection().execute(
                OntologyRelationshipContribution.__table__.insert(), contribution.model_dump()
            )
        changes = db_session.exec(
            select(ProjectBranchChange).where(ProjectBranchChange.branch_id == branch.id)
        ).all()
        assert changes
        for change in changes:
            set_change_staged(
                db_session, branch=branch, change_id=change.id, staged=True, actor_id=None
            )
        commit_staged_changes(db_session, branch=branch, actor_id=None, message="Source evidence")
        monkeypatch.setattr(
            branch_checks_bulk_graph, "should_use_bulk_graph_checks", lambda *args, **kwargs: bulk
        )
        verdict = branch_checks(db_session, branch)
        if accepted:
            assert verdict["ready"], verdict
            run = enqueue_branch_run(db_session, branch=branch, action="merge", actor_id=None)
            db_session.commit()
            claimed = claim_branch_run(db_session, run_id=run.id)
            assert claimed is not None
            execute_branch_run(db_session, run=claimed)
    check = next(row for row in verdict["checks"] if row["name"] == "relationship_provenance")
    assert check["status"] == ("passed" if accepted or variant == "inline" else "failed"), check
    if not accepted and variant != "inline":
        assert str(edge.id) in check["examples"]
    elif accepted:
        db_session.expire_all()
        saved = db_session.get(OntologyRelationshipContribution, contribution.id)
        assert saved is not None and is_main_owned(saved, db_session)
        assert saved.source_asset_id == source.id and saved.source_locator == {"row": 1}
        assert is_main_owned(db_session.get(EntityRelationship, edge.id), db_session)


@pytest.mark.integration
@pytest.mark.parametrize("bulk", [False, True])
@pytest.mark.parametrize("review_status", ["accepted", "rejected"])
def test_entity_edit_working_copies_keep_main_contribution_evidence(
    db_session, project, monkeypatch, bulk, review_status
):
    """Editing teams on a branch copied their coaching
    edges onto the branch. The edges' evidence was Main contributions, which
    stay on the Main rows, so relationship_provenance refused the merge."""

    from backend.modules.ontology.operations.object_state import ensure_branch_entity

    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Rename")
    coach, team = (
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="fixture",
            canonical_name=name,
            source_locator={"row": name},
        )
        for name in ("Coach", "Team")
    )
    source = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Coaching staff",
        pg_table_name=f"data_{uuid.uuid4().hex}",
        row_count=1,
    )
    db_session.add_all([branch, coach, team, source])
    db_session.flush()
    edge = EntityRelationship(
        project_id=project.id,
        tenant_id=project.tenant_id,
        from_entity_id=coach.id,
        to_entity_id=team.id,
        relationship_type="coaches_team",
    )
    db_session.add(edge)
    db_session.flush()
    contribution = OntologyRelationshipContribution(
        project_id=project.id,
        tenant_id=project.tenant_id,
        relationship_id=edge.id,
        relationship_type=edge.relationship_type,
        from_entity_id=coach.id,
        to_entity_id=team.id,
        source_asset_kind="datatable",
        source_asset_id=source.id,
        source_locator={"row": 1},
        contribution_key="staff-row-1",
        status="active",
        review_status=review_status,
        polarity="asserted",
    )
    db_session.add(contribution)
    db_session.flush()

    with project_branch_scope(branch.id):
        working_team = ensure_branch_entity(db_session, team)
        working_team.canonical_name = "Team (renamed)"
        db_session.add(working_team)
        db_session.flush()
        changes = db_session.exec(
            select(ProjectBranchChange).where(ProjectBranchChange.branch_id == branch.id)
        ).all()
        copied = next(c for c in changes if c.resource_kind == "relationship")
        assert copied.logical_resource_id == edge.id and copied.resource_id != edge.id
        for change in changes:
            set_change_staged(
                db_session, branch=branch, change_id=change.id, staged=True, actor_id=None
            )
        commit_staged_changes(db_session, branch=branch, actor_id=None, message="Rename team")
        monkeypatch.setattr(
            branch_checks_bulk_graph, "should_use_bulk_graph_checks", lambda *args, **kwargs: bulk
        )
        verdict = branch_checks(db_session, branch)
        check = next(row for row in verdict["checks"] if row["name"] == "relationship_provenance")
        if review_status != "accepted":
            assert check["status"] == "failed", check
            assert str(copied.resource_id) in check["examples"]
            return
        assert check["status"] == "passed", check
        assert verdict["ready"], verdict
        run = enqueue_branch_run(db_session, branch=branch, action="merge", actor_id=None)
        db_session.commit()
        claimed = claim_branch_run(db_session, run_id=run.id)
        assert claimed is not None
        execute_branch_run(db_session, run=claimed)
    db_session.expire_all()
    merged_edge = db_session.get(EntityRelationship, edge.id)
    assert merged_edge is not None and is_main_owned(merged_edge, db_session)
    assert merged_edge.to_entity_id == team.id
    saved = db_session.get(OntologyRelationshipContribution, contribution.id)
    assert saved is not None and saved.relationship_id == edge.id
    assert db_session.get(Entity, team.id).canonical_name == "Team (renamed)"
