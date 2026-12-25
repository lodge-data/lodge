"""Creating a mapping with source-file header names returns an actionable 422.

Upload stores ``CustID`` as ``custid``. A caller that sent the original
header hit a raw ``ValueError`` in the identifier guard, which became an
HTTP 500 with no detail (and, through MCP, an unresponsive server).
"""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.security.sql_safety import InvalidIdentifierError, validate_identifier
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _mapping_config(*, identity: str, name: str, tier: str, group: str) -> dict[str, object]:
    return {
        "entity_type": "customer",
        "aggregation": "row_per_entity",
        "identity_columns": [identity],
        "name_column": name,
        "property_mappings": [
            {"property": "customer_id", "column": identity, "type": "string"},
            {"property": "tier", "column": tier, "type": "string"},
            {"property": "customer_type", "column": group, "type": "string"},
        ],
    }


def test_source_header_names_return_422_naming_the_stored_column(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="customer",
            display_name="Customer",
            stratum=STRATUM_WORLD,
            properties=[
                {"name": "customer_id", "type": "string"},
                {"name": "tier", "type": "string"},
                {"name": "customer_type", "type": "string"},
            ],
        )
    )
    db_session.commit()
    table = ingest(
        db_session,
        project,
        pd.DataFrame(
            {
                "CustID": ["C001", "C002"],
                "Name": ["Acme Fab", "Badger Steel"],
                "CustTier_c": ["A", "B"],
                "GroupCode": ["OEM", "DIST"],
            }
        ),
        f"epicor_customer_{uuid.uuid4().hex[:6]}",
    )
    url = f"/api/projects/{project.id}/ontology/tabular/mappings"

    rejected = admin_client.post(
        url,
        json={
            "datatable_id": str(table.id),
            "mapping_config": _mapping_config(
                identity="CustID", name="Name", tier="CustTier_c", group="GroupCode"
            ),
        },
    )
    assert rejected.status_code == 422, rejected.text
    assert "'CustID' is not on this DataTable" in rejected.json()["detail"]
    assert "use 'custid'" in rejected.json()["detail"]

    created = admin_client.post(
        url,
        json={
            "datatable_id": str(table.id),
            "mapping_config": _mapping_config(
                identity="custid", name="name", tier="custtier_c", group="groupcode"
            ),
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "active"


@pytest.mark.asyncio
async def test_app_answers_an_unsafe_identifier_with_422() -> None:
    from backend.main import app

    handler = app.exception_handlers[InvalidIdentifierError]
    try:
        validate_identifier("Bad Name", "column name")
    except InvalidIdentifierError as exc:
        response = await handler(None, exc)
    assert response.status_code == 422
    assert b"Invalid column name: 'Bad Name'" in response.body
