"""Whole saved payloads retain restrictions on their constituent records."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.network_entities import NetworkWorkspaceEntity
from backend.modules.versions.core.service import create_version
from backend.tests.integration.access.test_history_data_access_inheritance import _classify, _grant, _read
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("family", ["property", "chunk", "network"])
@pytest.mark.parametrize("classify_after_capture", [False, True])
def test_saved_payload_requires_its_private_children(
    engine, owner_engine, access_fixture, family, classify_after_capture
):
    f = access_fixture
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="record", canonical_name="Source"
        )
        session.add(entity)
        session.flush()
        if family == "property":
            source, kind = entity, "entity"
            child = OntologyPropertyValue(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_id=entity.id,
                target_kind="entity",
                property_name="detail",
                raw_text="Private detail",
                value_text="Private detail",
            )
        elif family == "chunk":
            source, kind = (
                Document(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    title="Source",
                    source_path="source.txt",
                ),
                "document",
            )
            session.add(source)
            session.flush()
            child = DocumentChunk(
                document_id=source.id, tenant_id=f.tenant, chunk_index=0, content="Private detail"
            )
        else:
            source, kind = (
                NetworkWorkspace(
                    project_id=f.project, tenant_id=f.tenant, name="Source", source_type="entities"
                ),
                "network_workspace",
            )
            session.add(source)
            session.flush()
            child = NetworkWorkspaceEntity(
                workspace_id=source.id, entity_id=entity.id, tenant_id=f.tenant
            )
        session.add(child)
        session.commit()
        source_id, child_id, entity_id, child_table = (
            source.id,
            child.id,
            entity.id,
            child.__tablename__,
        )

    def classify():
        _classify(
            owner_engine,
            f,
            entity_id if family == "network" else child_id,
            restricted=True,
            table="entities" if family == "network" else child_table,
        )

    if not classify_after_capture:
        classify()
    with Session(owner_engine) as session:
        version = create_version(session, kind, source_id, {"detail": "Private detail"})
        session.commit()
        version_id = version.id
    if classify_after_capture:
        classify()
    assert _read(engine, f, source_id, version_id)[1] is None
    grant = uuid.uuid4()
    _grant(owner_engine, f, grant, allowed=True)
    assert _read(engine, f, source_id, version_id)[1] == {"detail": "Private detail"}
    with owner_engine.begin() as connection:
        connection.execute(text(f"DELETE FROM {child_table} WHERE id=:id"), {"id": child_id})
    _grant(owner_engine, f, grant, allowed=False)
    assert _read(engine, f, source_id, version_id)[1] is None
