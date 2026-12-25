"""Creating an object with the file it came from.

An app that takes a receipt photo uploads the file and creates the receipt in
one write that names the photo as its evidence. The object's lifecycle starts
at the same time, so rules keyed to the initial state fire for it just as they
do for objects created by an operation.
"""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.authz.capabilities import KNOWN_CAPABILITIES, Capability
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_definitions import create_role
from backend.tests.support.alert_seed_helpers import operational_facility_type


def _file(session: Session, project: Project, *, project_id: uuid.UUID | None = None) -> FileAsset:
    row = FileAsset(
        tenant_id=project.tenant_id,
        project_id=project_id or project.id,
        name="receipt.jpg",
        filename="receipt.jpg",
        content_type="image/jpeg",
        size_bytes=3,
        blob_key=f"test/{uuid.uuid4()}/receipt.jpg",
    )
    session.add(row)
    session.commit()
    return row


def test_the_new_object_cites_its_file_and_enters_its_initial_state(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    operational_facility_type(db_session, project, name="receipt")
    db_session.commit()
    photo = _file(db_session, project)

    response = admin_client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": "receipt",
            "canonical_name": "Receipt",
            "evidence_file_ids": [str(photo.id)],
        },
    )

    assert response.status_code == 201, response.text
    entity_id = uuid.UUID(response.json()["id"])
    edges = db_session.exec(
        select(AssetEdge)
        .where(AssetEdge.downstream_kind == "entity")
        .where(AssetEdge.downstream_id == entity_id)
    ).all()
    assert [(e.upstream_kind, e.upstream_id, e.edge_type) for e in edges] == [
        ("file", photo.id, "evidence_for")
    ]
    state = db_session.exec(
        select(OntologyObjectState).where(OntologyObjectState.entity_id == entity_id)
    ).one()
    assert state.state == "running"


def test_a_file_from_elsewhere_is_refused_and_nothing_is_created(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    operational_facility_type(db_session, project, name="receipt")
    other = Project(name="Other", owner_id=project.owner_id, tenant_id=project.tenant_id)
    db_session.add(other)
    db_session.commit()
    elsewhere = _file(db_session, project, project_id=other.id)

    response = admin_client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": "receipt",
            "canonical_name": "Receipt",
            "evidence_file_ids": [str(elsewhere.id)],
        },
    )

    assert response.status_code == 422
    assert "file in this project" in response.json()["detail"]
    assert (
        db_session.exec(
            select(Entity)
            .where(Entity.project_id == project.id)
            .where(Entity.entity_type == "receipt")
        ).first()
        is None
    )


def _writer_without(db_session: Session, project: Project, user: User, *, missing: str) -> None:
    """A member who may write objects but lacks one capability."""
    role = create_role(
        db_session,
        tenant_id=project.tenant_id,
        actor_capabilities=frozenset(KNOWN_CAPABILITIES),
        key=f"writer_without_{missing.replace('.', '_')}",
        name="Writer",
        capabilities=[
            c
            for c in (
                Capability.PROJECT_READ,
                Capability.ONTOLOGY_DATA_READ,
                Capability.ONTOLOGY_DATA_WRITE,
                Capability.ASSET_READ_CONTENT,
                Capability.OPERATION_RUN_PROPOSE,
            )
            if c.value != missing
        ],
    )
    db_session.add(ProjectMember(project_id=project.id, user_id=user.id, role_id=role.id))
    db_session.commit()


def test_attaching_a_file_requires_reading_it(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    operational_facility_type(db_session, project, name="receipt")
    photo = _file(db_session, project)
    _writer_without(db_session, project, normal_user, missing="asset.read.content")

    response = user_client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": "receipt",
            "canonical_name": "Receipt",
            "evidence_file_ids": [str(photo.id)],
        },
    )

    assert response.status_code == 403
    assert "Reading project files" in response.json()["detail"]


def test_only_a_caller_who_may_propose_operations_starts_the_lifecycle(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    operational_facility_type(db_session, project, name="receipt")
    db_session.commit()
    _writer_without(db_session, project, normal_user, missing="operation.run.propose")

    response = user_client.post(
        "/api/ontology/entities",
        json={"project_id": str(project.id), "entity_type": "receipt", "canonical_name": "R"},
    )

    assert response.status_code == 201, response.text
    entity_id = uuid.UUID(response.json()["id"])
    assert (
        db_session.exec(
            select(OntologyObjectState).where(OntologyObjectState.entity_id == entity_id)
        ).first()
        is None
    )
