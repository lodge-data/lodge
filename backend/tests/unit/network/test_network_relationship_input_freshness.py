"""Graph cache invalidation follows stored relationship dependencies."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from backend.core.network.projections.signature import network_graph_signature
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.tests.unit.network.network_graph_projection_helpers import _seed_graph
from backend.tests.unit.network.test_network_graph_signature_counter_state import _tabular_source_row

pytestmark = pytest.mark.unit


@pytest.fixture
def dependencies(db_session, project):
    source, _, relationship = _seed_graph(db_session, project)
    contribution = _tabular_source_row(db_session, project)
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Selected")
    db_session.add(branch)
    db_session.flush()
    projection = OntologyProjectionRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind="data_table",
        source_asset_id=contribution.datatable_id,
        projector_id="tabular",
        write_scope="test",
    )
    bundle = TabularRelationshipBundle(
        branch_scope_id=uuid.UUID(int=0),
        bundle_id=uuid.uuid4(),
        created_at=utcnow(),
        updated_at=utcnow(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        mapping_id=contribution.mapping_id,
        relationship_projection_run_id=projection.id,
        source_entity_id=source.id,
        row_key="source",
        relationship_ids=[relationship.id],
        target_entity_ids=[relationship.to_entity_id],
        evidence_ids=[uuid.uuid4()],
        mapping_ordinals=[0],
        valid_from_values=[None],
        valid_to_values=[None],
    )
    ledger = ProjectBranchChange(
        project_id=project.id,
        tenant_id=project.tenant_id,
        branch_id=branch.id,
        resource_kind="relationship",
        resource_id=relationship.id,
        logical_resource_id=relationship.id,
        display_name="Relationship",
    )
    db_session.add_all([projection, bundle, ledger])
    db_session.flush()
    return branch, {
        "entity_relationships": ("id", relationship.id),
        "tabular_relationship_bundles": ("bundle_id", bundle.bundle_id),
        "entity_tabular_contributions": ("id", contribution.id),
        "tabular_ontology_mappings": ("id", contribution.mapping_id),
        "ontology_projection_runs": ("id", projection.id),
        "project_branch_changes": ("id", ledger.id),
    }


def _signature(session, project):
    return network_graph_signature(session, project_id=project.id, tenant_id=project.tenant_id)


@pytest.mark.parametrize(
    "table",
    [
        "entity_relationships",
        "tabular_relationship_bundles",
        "entity_tabular_contributions",
        "tabular_ontology_mappings",
        "ontology_projection_runs",
        "project_branch_changes",
    ],
)
@pytest.mark.parametrize("operation", ["update", "delete"])
def test_cache_tracks_each_relationship_input(db_session, project, dependencies, table, operation):
    branch, records = dependencies
    key, identifier = records[table]
    with selected_branch_scope(branch.id):
        before = _signature(db_session, project)
        statement = (
            f"UPDATE {table} SET updated_at=:updated WHERE {key}=:id"
            if operation == "update"
            else f"DELETE FROM {table} WHERE {key}=:id"
        )
        db_session.execute(
            text(statement), {"id": identifier, "updated": utcnow() + timedelta(days=1)}
        )
        assert _signature(db_session, project) != before


@pytest.mark.parametrize("scope", ["other_tenant", "other_project", "other_branch"])
def test_bundle_edits_outside_scope_do_not_invalidate(db_session, project, dependencies, scope):
    branch, records = dependencies
    _, identifier = records["tabular_relationship_bundles"]
    other = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Other")
    db_session.add(other)
    db_session.flush()
    column = {
        "other_tenant": "tenant_id",
        "other_project": "project_id",
        "other_branch": "project_branch_id",
    }[scope]
    foreign_project = Project(
        name="Foreign", owner_id=project.owner_id, tenant_id=project.tenant_id
    )
    db_session.add(foreign_project)
    db_session.flush()
    value = (
        other.id
        if scope == "other_branch"
        else foreign_project.id
        if scope == "other_project"
        else uuid.uuid4()
    )
    extra = ",branch_scope_id=:scope" if scope == "other_branch" else ""
    db_session.execute(
        text(f"UPDATE tabular_relationship_bundles SET {column}=:scope{extra} WHERE bundle_id=:id"),
        {"scope": value, "id": identifier},
    )
    with selected_branch_scope(branch.id):
        before = _signature(db_session, project)
        db_session.execute(
            text("UPDATE tabular_relationship_bundles SET updated_at=:updated WHERE bundle_id=:id"),
            {"updated": utcnow() + timedelta(days=1), "id": identifier},
        )
        assert _signature(db_session, project) == before


def test_mapping_reference_can_cross_branches(db_session, project, dependencies):
    branch, records = dependencies
    other = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Mapping branch")
    db_session.add(other)
    db_session.flush()
    identifier = records["tabular_ontology_mappings"][1]
    db_session.execute(
        text("UPDATE tabular_ontology_mappings SET project_branch_id=:branch WHERE id=:id"),
        {"branch": other.id, "id": identifier},
    )
    with selected_branch_scope(branch.id):
        before = _signature(db_session, project)
        db_session.execute(
            text("UPDATE tabular_ontology_mappings SET updated_at=:updated WHERE id=:id"),
            {"updated": utcnow() + timedelta(days=1), "id": identifier},
        )
        assert _signature(db_session, project) != before


def _unread_run(project, **overrides):
    """A provenance projection run: recorded without any graph input changing."""

    values = dict(
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind="workflow_automation",
        source_asset_id=uuid.uuid4(),
        projector_id="property_writeback:write_score",
        write_scope="managed_pipeline_run:test",
        trigger_kind="managed_pipeline",
        status="completed",
    )
    values.update(overrides)
    return OntologyProjectionRun(**values)


@pytest.mark.parametrize(
    "run_overrides",
    [
        {},
        {
            "source_asset_kind": "ontology_contract",
            "projector_id": "ontology_contract",
            "status": "blocked",
        },
    ],
    ids=["provenance", "blocked_contract"],
)
@pytest.mark.parametrize("on_branch", [False, True], ids=["main", "branch"])
def test_provenance_and_blocked_runs_do_not_change_the_signature(
    db_session, project, dependencies, run_overrides, on_branch
):
    branch, _ = dependencies
    with selected_branch_scope(branch.id if on_branch else None):
        before = _signature(db_session, project)
        run = _unread_run(project, **run_overrides)
        db_session.add(run)
        db_session.flush()
        assert _signature(db_session, project) == before
        db_session.execute(
            text("UPDATE ontology_projection_runs SET updated_at=:updated WHERE id=:id"),
            {"id": run.id, "updated": utcnow() + timedelta(days=1)},
        )
        assert _signature(db_session, project) == before
        db_session.execute(
            text("DELETE FROM ontology_projection_runs WHERE id=:id"), {"id": run.id}
        )
        assert _signature(db_session, project) == before


def test_other_projection_runs_still_change_the_signature(db_session, project, dependencies):
    before = _signature(db_session, project)
    run = _unread_run(project, projector_id="tabular_relationship_join:mapping")
    db_session.add(run)
    db_session.flush()
    assert _signature(db_session, project) != before


def test_a_run_merged_to_main_changes_mains_signature(db_session, project, dependencies):
    branch, _ = dependencies
    with selected_branch_scope(branch.id):
        run = _unread_run(project, projector_id="tabular_relationship_join:mapping")
        db_session.add(run)
        db_session.flush()
    assert run.project_branch_id == branch.id
    before = _signature(db_session, project)
    # A merge relabels the run without touching updated_at.
    db_session.execute(
        text("UPDATE ontology_projection_runs SET project_branch_id=NULL WHERE id=:id"),
        {"id": run.id},
    )
    assert _signature(db_session, project) != before
