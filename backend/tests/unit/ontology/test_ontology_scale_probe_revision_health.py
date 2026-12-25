import uuid

from sqlmodel import Session

from backend.core.network.projections.signature import network_graph_signature
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.scripts.ontology.ontology_scale_probe import _exit_code, collect_probe


def test_scale_probe_fails_active_entities_without_active_revision(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        Entity(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="publication",
            canonical_name="Revisionless Paper",
        )
    )
    db_session.commit()
    db_session.add(
        NetworkGraphProjection(
            tenant_id=project.tenant_id,
            project_id=project.id,
            graph_signature=network_graph_signature(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
            ),
            layout_algorithm="test",
            node_count=1,
            edge_count=0,
            community_count=0,
            metadata_json={"active_entity_graph_revision_id": None},
        )
    )
    db_session.commit()

    payload = collect_probe(db_session, project_id=project.id)

    assert payload["gate_status"] == "fail"
    assert payload["projection_health_failures"] == []
    assert payload["active_revision_health_failures"] == [
        "project has active entities but no active entity graph revision"
    ]


def test_scale_probe_project_payload_reports_stale_revision_pointer(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        Entity(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="publication",
            canonical_name="Stale Revision Paper",
        )
    )
    stale_revision = EntityGraphRevision(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_INACTIVE,
        source_kind="test",
    )
    project.active_entity_graph_revision_id = stale_revision.id
    db_session.add_all([stale_revision, project])
    db_session.commit()
    db_session.add(
        NetworkGraphProjection(
            tenant_id=project.tenant_id,
            project_id=project.id,
            graph_signature=network_graph_signature(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
            ),
            layout_algorithm="test",
            node_count=1,
            edge_count=0,
            community_count=0,
            metadata_json={"active_entity_graph_revision_id": None},
        )
    )
    db_session.commit()

    payload = collect_probe(db_session, project_id=project.id)

    assert payload["project"]["active_entity_graph_revision_id"] is None
    assert payload["project"]["project_active_entity_graph_revision_id"] == str(
        stale_revision.id
    )
    assert payload["active_revision_health_failures"] == [
        "project has active entities but no active entity graph revision"
    ]


def test_scale_probe_exit_code_fails_payload_errors() -> None:
    assert _exit_code({"error": "no project with active entities found"}, strict=False) == 2
    assert _exit_code({"error": "no project with active entities found"}, strict=True) == 2
