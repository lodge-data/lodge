"""Shared helpers for publication API tests."""

# ruff: noqa: F401

from __future__ import annotations

import json
import uuid
from unittest.mock import patch

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.assets.embed_tokens import AssetEmbedToken
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.models.workspaces.network_mappings import NetworkMapping
from backend.modules.embeds import issue_embed_token
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration


def _scope_project_to_user(session: Session, project: Project, user: User) -> Project:
    user.tenant_id = DEFAULT_TEST_TENANT_ID
    project.tenant_id = DEFAULT_TEST_TENANT_ID
    session.add(user)
    session.add(project)
    session.commit()
    session.refresh(user)
    session.refresh(project)
    return project


def _seed_workspace(session: Session, project: Project) -> DocumentWorkspace:
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="Workspace for publishing",
        content_format="plain_text",
        materialized_text="Published operational evidence.",
    )
    session.add(workspace)
    session.commit()
    session.refresh(workspace)
    return workspace


def _seed_transform(session: Session, project: Project, user: User) -> Transform:
    transform = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="Transform for chat seed",
        description="Transform seeded into a conversation",
        kind="sql",
        source_code="select 1 as id",
        inputs=[],
        created_by=user.id,
    )
    session.add(transform)
    session.commit()
    session.refresh(transform)
    return transform


def _seed_network_mapping(
    session: Session, project: Project
) -> tuple[NetworkMapping, DataTable, DataTable]:
    node_dt = create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name="pub-nodes",
        df=pd.DataFrame(
            {
                "person_id": [1, 2, 3],
                "name": ["Alice", "Bob", "Carol"],
                "dept": ["eng", "eng", "ops"],
            }
        ),
        source_filename="nodes.csv",
    )
    edge_dt = create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name="pub-edges",
        df=pd.DataFrame({"src": [1, 2], "dst": [2, 3]}),
        source_filename="edges.csv",
    )
    mapping = NetworkMapping(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="Publishable network",
        node_table_id=node_dt.id,
        edge_table_id=edge_dt.id,
        node_id_col="person_id",
        node_label_col="name",
        edge_source_col="src",
        edge_target_col="dst",
        filters=[{"col": "dept", "type": "multi", "display_name": "Dept"}],
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping, node_dt, edge_dt


def _auth_headers(user: User) -> dict[str, str]:
    """Return a Bearer header dict for a user.

    Preferred over mutating ``client.headers`` — admin_client and
    user_client share the underlying ``client`` fixture, so mutating
    its headers clobbers other clients' tokens in the same test.
    """
    import backend.core.auth.tokens as tokens

    pair = tokens.issue_token_pair(user)
    return {"Authorization": f"Bearer {pair.access_token}"}


def _assert_seed_pair(body: dict, *, kind: str, workspace_id: uuid.UUID | str) -> None:
    assert body["tabs"] == []
    assert body["active_tab_id"] is None
    assert body["seed"] == {
        "workspace_kind": kind,
        "workspace_id": str(workspace_id),
    }


__all__ = [name for name in globals() if not name.startswith("__")]
