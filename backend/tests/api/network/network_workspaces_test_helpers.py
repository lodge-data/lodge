from __future__ import annotations

import uuid

import pandas as pd
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.workspaces.network_mappings import NetworkMapping


def seed_mapping(session: Session, project: Project) -> NetworkMapping:
    node_dt = create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name="nw-nodes",
        df=pd.DataFrame({"id": [1, 2, 3], "name": ["A", "B", "C"]}),
        source_filename="nodes.csv",
    )
    edge_dt = create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name="nw-edges",
        df=pd.DataFrame({"src": [1, 2], "dst": [2, 3]}),
        source_filename="edges.csv",
    )
    mapping = NetworkMapping(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="Test mapping",
        node_table_id=node_dt.id,
        edge_table_id=edge_dt.id,
        node_id_col="id",
        node_label_col="name",
        edge_source_col="src",
        edge_target_col="dst",
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def seed_entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
        source_documents=[],
        context_summary="",
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def create_workspace(
    client: TestClient,
    project: Project,
    name: str = "Pinned WS",
) -> uuid.UUID:
    res = client.post(
        "/api/network/workspaces",
        json={
            "project_id": str(project.id),
            "name": name,
            "source_type": "entities",
        },
    )
    assert res.status_code == 201, res.text
    return uuid.UUID(res.json()["id"])
