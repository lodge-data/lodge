"""Network projection node-integrity coverage for ontology path audits."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)
from backend.modules.ontology.e2e_path_audit.projection.network import (
    network_projection_node_integrity_payload,
)


def test_network_projection_node_integrity_reports_invalid_projected_nodes(
    db_session: Session,
) -> None:
    project_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as setup_session:
        project = _project(setup_session, project_id=project_id, owner_id=owner_id)
        active = _entity(setup_session, project, entity_type="author", name="Active")
        archived = _entity(
            setup_session,
            project,
            entity_type="author",
            name="Archived",
            archived=True,
        )
        excluded = _entity(
            setup_session,
            project,
            entity_type="derived_trial_evidence_record",
            name="Excluded Evidence",
        )
        deleted = _entity(setup_session, project, entity_type="author", name="Deleted")
        projection = NetworkGraphProjection(
            id=uuid.uuid4(),
            project_id=project.id,
            graph_signature="test",
            layout_algorithm="test",
        )
        projection_id = projection.id
        setup_session.add(projection)
        setup_session.flush()
        for index, entity_id in enumerate((active.id, archived.id, excluded.id, deleted.id)):
            setup_session.add(
                NetworkGraphProjectionNode(
                    id=uuid.uuid4(),
                    projection_id=projection.id,
                    entity_id=entity_id,
                    x=float(index),
                    y=0,
                    lod_rank=index,
                )
            )
        setup_session.flush()
        # A node is only written for a real entity; the entity goes away later.
        setup_session.delete(deleted)
        setup_session.commit()

    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as audit_session:
        project = audit_session.get(Project, project_id)
        assert project is not None
        payload = network_projection_node_integrity_payload(
            audit_session,
            project,
            projection_id=projection_id,
        )

    assert payload == {
        "missing_endpoint_nodes": 1,
        "archived_endpoint_nodes": 1,
        "cross_scope_endpoint_nodes": 0,
        "policy_excluded_endpoint_nodes": 1,
    }


def _project(session: Session, *, project_id: uuid.UUID, owner_id: uuid.UUID) -> Project:
    user = User(
        id=owner_id,
        email=f"ontology-node-integrity-{owner_id}@example.test",
        display_name="Ontology Node Integrity",
        is_admin=True,
    )
    project = Project(
        id=project_id,
        owner_id=owner_id,
        tenant_id=None,
        name="Ontology Node Integrity",
        description="",
    )
    session.add(user)
    session.flush()
    session.add(project)
    session.flush()
    return project


def _entity(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    name: str,
    archived: bool = False,
) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=entity_type,
        canonical_name=name,
        archived_at=None if not archived else datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    session.add(entity)
    session.flush()
    return entity
