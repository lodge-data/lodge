"""Interactive freshness probes must detect tabular changes without graph folds."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.api.network.projection_state import (
    NETWORK_GRAPH_LAYOUT_ALGORITHM,
    _projection_inputs_changed_since_sql,
    _projection_status,
)
from backend.core.db.owner_operations import analyze_table
from backend.core.network.projections.inputs_watermark import INPUTS_AS_OF_KEY
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.tests.integration.tabular.test_tabular_relationship_bundle_atomicity import _bundle_mapping

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("changed", ["bundle", "mapping"])
@pytest.mark.parametrize(
    "scope", ["main", "selected", "other_branch", "other_tenant", "other_project"]
)
def test_projection_status_detects_only_visible_tabular_changes(
    db_session: Session, project: Project, changed: str, scope: str
) -> None:
    mapping = _bundle_mapping(db_session, project)
    selected = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Selected")
    other = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Other")
    db_session.add(selected)
    db_session.add(other)
    db_session.flush()
    timestamp = utcnow()
    mapping.updated_at = timestamp - timedelta(days=1)
    bundle = TabularRelationshipBundle(
        branch_scope_id=uuid.UUID(int=0),
        bundle_id=uuid.uuid4(),
        created_at=timestamp - timedelta(days=1),
        updated_at=timestamp - timedelta(days=1),
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=mapping.id,
        source_entity_id=uuid.uuid4(),
        row_key="source",
        relationship_ids=[],
        target_entity_ids=[],
        evidence_ids=[],
        mapping_ordinals=[],
        valid_from_values=[],
        valid_to_values=[],
    )
    projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=selected.id,
        graph_signature="stored",
        layout_algorithm=NETWORK_GRAPH_LAYOUT_ALGORITHM,
        metadata_json={
            "active_entity_graph_revision_id": None,
            INPUTS_AS_OF_KEY: timestamp.isoformat(),
        },
    )
    db_session.add(bundle)
    db_session.flush()
    with selected_branch_scope(selected.id):
        db_session.add(projection)
        db_session.flush()
        assert (
            _projection_status(db_session, project_id=project.id, tenant_id=project.tenant_id)[1]
            == "fresh"
        )
    branch = selected.id if scope == "selected" else other.id if scope == "other_branch" else None
    tenant = uuid.uuid4() if scope == "other_tenant" else project.tenant_id
    changed_project = project.id
    if scope == "other_project":
        foreign = Project(
            name="Other project", owner_id=project.owner_id, tenant_id=project.tenant_id
        )
        db_session.add(foreign)
        db_session.flush()
        changed_project = foreign.id
    table, key, identifier = (
        ("tabular_relationship_bundles", "bundle_id", bundle.bundle_id)
        if changed == "bundle"
        else ("tabular_ontology_mappings", "id", mapping.id)
    )
    branch_assignment = ", branch_scope_id=:branch_scope" if changed == "bundle" else ""
    db_session.execute(
        text(
            f"UPDATE {table} SET updated_at=:updated,tenant_id=:tenant,project_id=:project,"
            f"project_branch_id=:branch{branch_assignment} WHERE {key}=:id"
        ),
        {
            "updated": timestamp + timedelta(seconds=1),
            "tenant": tenant,
            "project": changed_project,
            "branch": branch,
            "branch_scope": branch or uuid.UUID(int=0),
            "id": identifier,
        },
    )
    with selected_branch_scope(selected.id):
        loaded, status, signature = _projection_status(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
    assert loaded is not None and loaded.id == projection.id
    assert status == ("stale" if scope in {"main", "selected"} else "fresh")
    assert signature == "stored"


def test_unchanged_bundle_probe_uses_timestamp_index(db_session: Session, project: Project) -> None:
    mapping = _bundle_mapping(db_session, project)
    timestamp = utcnow() + timedelta(days=1)
    db_session.execute(
        text("""
        INSERT INTO tabular_relationship_bundles (
            branch_scope_id, bundle_id, created_at, updated_at, tenant_id, project_id,
            mapping_id, source_entity_id, row_key, relationship_ids,target_entity_ids,
            evidence_ids,mapping_ordinals,valid_from_values,valid_to_values)
        SELECT '00000000-0000-0000-0000-000000000000'::uuid,gen_random_uuid(),now(),now(),
            :tenant,:project,:mapping,gen_random_uuid(),number::text,
            '{}'::uuid[],'{}'::uuid[],'{}'::uuid[],'{}'::smallint[],
            '{}'::timestamptz[],'{}'::timestamptz[]
        FROM generate_series(1,20000) number
    """),
        {"tenant": project.tenant_id, "project": project.id, "mapping": mapping.id},
    )
    analyze_table(db_session, "tabular_relationship_bundles")
    statement = _projection_inputs_changed_since_sql()
    result = db_session.execute(
        text("EXPLAIN (ANALYZE, FORMAT JSON) " + str(statement)),
        {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "inputs_as_of": timestamp,
            "branch_id": None,
        },
    ).scalar_one()

    def plans(plan):
        yield plan
        for child in plan.get("Plans", []):
            yield from plans(child)

    scans = [
        p
        for p in plans(result[0]["Plan"])
        if p.get("Relation Name") == "tabular_relationship_bundles"
    ]
    assert len(scans) == 1
    assert scans[0].get("Index Name") == "ix_tabular_bundle_graph_freshness", scans
    assert "updated_at" in scans[0]["Index Cond"]
    assert scans[0]["Actual Rows"] == 0
    assert scans[0].get("Rows Removed by Filter", 0) == 0
