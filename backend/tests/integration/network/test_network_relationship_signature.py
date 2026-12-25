"""Freshness aggregates must match the canonical logical relationship reader."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from backend.core.network.projections.sql.signatures import (
    _raw_projection_relationship_signature_sql,
    _typed_sql,
)
from backend.core.ontology.logical_relationships import network_relationships_sql
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.tests.integration.network.network_bundled_fixtures import _seed

pytestmark = pytest.mark.integration


def _parity(session, project, branch_id=None, **overrides):
    params = {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "current_project_branch_id": branch_id,
        **overrides,
    }
    canonical = _typed_sql(
        "SELECT count(*)::bigint, max(updated_at), "
        "coalesce(sum(source_observation_count), 0) FROM ("
        + network_relationships_sql()
        + ") relationships",
        include_entity_filters=False,
    )
    expected = tuple(session.execute(canonical, params).one())
    actual = tuple(session.execute(_raw_projection_relationship_signature_sql(), params).one())
    assert actual == expected
    return actual


@pytest.mark.parametrize("on_branch", [False, True])
@pytest.mark.parametrize(
    "mutation",
    ["none", "source", "projection", "mapping", "governance", "null_id"],
)
def test_signature_matches_evidence_visibility(db_session, project, on_branch, mutation):
    branch_id = None
    if on_branch:
        branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Signature")
        db_session.add(branch)
        db_session.flush()
        branch_id = branch.id
    _seed(db_session, project, branch_id)
    before = _parity(db_session, project, branch_id)
    assert (before[0], before[2]) == (3, 5)
    statements = {
        "none": "SELECT 1",
        "source": "DELETE FROM entity_tabular_contributions WHERE project_id=:id",
        "projection": (
            "UPDATE tabular_relationship_bundles SET relationship_projection_run_id=NULL "
            "WHERE project_id=:id"
        ),
        "mapping": "UPDATE tabular_ontology_mappings SET tenant_id=NULL WHERE project_id=:id",
        "governance": (
            "UPDATE entity_relationships SET updated_at='2040-01-01' WHERE project_id=:id"
        ),
        "null_id": (
            "UPDATE tabular_relationship_bundles SET relationship_ids[2]=NULL WHERE project_id=:id"
        ),
    }
    db_session.execute(text(statements[mutation]), {"id": project.id})
    result = _parity(db_session, project, branch_id)
    if mutation in {"source", "projection", "mapping"}:
        assert (result[0], result[2]) == (2, 2)
    assert _parity(db_session, project, branch_id, tenant_id=uuid.uuid4()) == (0, None, 0)
    assert _parity(db_session, project, branch_id, project_id=uuid.uuid4()) == (0, None, 0)


@pytest.mark.parametrize("change_type", ["updated", "deleted"])
def test_signature_main_inheritance_and_overlay(db_session, project, change_type):
    _, _, _, overlap, _, bundled_id = _seed(db_session, project, None)
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Overlay")
    db_session.add(branch)
    db_session.flush()
    assert _parity(db_session, project, branch.id)[0] == 3
    for edge_id in (overlap.id, bundled_id):
        db_session.add(
            ProjectBranchChange(
                tenant_id=project.tenant_id,
                project_id=project.id,
                branch_id=branch.id,
                resource_kind="relationship",
                resource_id=edge_id,
                logical_resource_id=edge_id,
                display_name="Changed relationship",
                change_type=change_type,
            )
        )
    db_session.flush()
    assert _parity(db_session, project, branch.id)[0] == 1
    assert _parity(db_session, project)[0] == 3


def test_signature_null_tenant_evidence(db_session, project):
    _seed(db_session, project, None)
    # A relationship takes its tenant from its endpoints, and an entity from its project.
    db_session.execute(text("UPDATE projects SET tenant_id=NULL WHERE id=:id"), {"id": project.id})
    for table in (
        "entities",
        "entity_relationships",
        "tabular_relationship_bundles",
        "tabular_ontology_mappings",
        "ontology_projection_runs",
        "entity_tabular_contributions",
    ):
        db_session.execute(
            text(f"UPDATE {table} SET tenant_id=NULL WHERE project_id=:id"), {"id": project.id}
        )
    result = _parity(db_session, project, tenant_id=None)
    assert (result[0], result[2]) == (3, 5)
    assert _parity(db_session, project) == (0, None, 0)
