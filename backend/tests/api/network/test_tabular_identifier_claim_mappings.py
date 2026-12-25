"""A mapping declares a new identifier claim and another mapping links through it.

Orders carry ``custnum`` while customers are keyed by ``custid``. Over the API
the customer mapping could not claim ``custnum``: a lone claim removed the
mapping's identity (422 about resolution contracts), ``"entity_unique": true``
was silently ignored, and a new namespace needed an admin-only registration.
"""

from __future__ import annotations

import uuid
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _types(db_session: Session, project: Project) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="customer",
            display_name="Customer",
            stratum=STRATUM_WORLD,
            properties=[
                {"name": "customer_id", "type": "string"},
                {"name": "customer_number", "type": "string"},
            ],
        )
    )
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="sales_order",
            display_name="Sales Order",
            stratum=STRATUM_OPERATIONAL,
            properties=[{"name": "order_number", "type": "string"}],
        )
    )
    db_session.commit()


def _customers(db_session: Session, project: Project) -> DataTable:
    return ingest(
        db_session,
        project,
        pd.DataFrame(
            {"CustID": ["C-1001", "C-1002"], "CustNum": [100, 101], "Name": ["Acme", "Badger"]}
        ),
        f"epicor_customer_{uuid.uuid4().hex[:6]}",
    )


def _customer_mapping(table: DataTable, claim: dict[str, Any]) -> dict[str, Any]:
    return {
        "datatable_id": str(table.id),
        "mapping_config": {
            "entity_type": "customer",
            "identity_columns": ["custid"],
            "name_column": "name",
            "property_mappings": [
                {"property": "customer_id", "column": "custid", "type": "string"},
                {"property": "customer_number", "column": "custnum", "type": "string"},
            ],
            "identity_resolution": {"identifier_claims": [claim]},
        },
    }


def test_orders_link_to_customers_through_a_mapping_declared_claim(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _types(db_session, project)
    customers = _customers(db_session, project)
    orders = ingest(
        db_session,
        project,
        pd.DataFrame({"OrderNum": ["SO-1", "SO-2"], "CustNum": [100, 101]}),
        f"epicor_orderhed_{uuid.uuid4().hex[:6]}",
    )
    url = f"/api/projects/{project.id}/ontology/tabular/mappings"

    created = admin_client.post(
        url,
        json=_customer_mapping(
            customers,
            {"namespace": "customer_number", "column": "custnum", "role": "entity_unique"},
        ),
    )
    assert created.status_code == 201, created.text
    registered = db_session.exec(
        select(IdentityNamespace).where(col(IdentityNamespace.name) == "customer_number")
    ).all()
    assert [row.tenant_id for row in registered] == [project.tenant_id]

    linked = admin_client.post(
        url,
        json={
            "datatable_id": str(orders.id),
            "mapping_config": {
                "entity_type": "sales_order",
                "identity_columns": ["ordernum"],
                "property_mappings": [
                    {"property": "order_number", "column": "ordernum", "type": "string"}
                ],
                "relationship_mappings": [
                    {
                        "relationship_type": "ordered_by",
                        "source_columns": ["custnum"],
                        "target_entity_type": "customer",
                        "target_identifier_namespace": "customer_number",
                    }
                ],
            },
        },
    )
    assert linked.status_code == 201, linked.text


def test_a_claim_without_a_role_keeps_the_mapping_identity(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _types(db_session, project)
    customers = _customers(db_session, project)
    response = admin_client.post(
        f"/api/projects/{project.id}/ontology/tabular/mappings",
        json=_customer_mapping(customers, {"namespace": "customer_number", "column": "custnum"}),
    )
    assert response.status_code == 201, response.text


@pytest.mark.parametrize(
    ("claim", "expected"),
    [
        (
            {"namespace": "customer_number", "column": "custnum", "entity_unique": True},
            "write \"role\": 'entity_unique'",
        ),
        (
            {"namespace": "cert_code_test", "column": "custnum", "role": "entity_unique"},
            "name it after the property its column maps to",
        ),
    ],
)
def test_claim_mistakes_return_422_naming_the_fix(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    claim: dict[str, Any],
    expected: str,
) -> None:
    _types(db_session, project)
    customers = _customers(db_session, project)
    response = admin_client.post(
        f"/api/projects/{project.id}/ontology/tabular/mappings",
        json=_customer_mapping(customers, claim),
    )
    assert response.status_code == 422, response.text
    assert expected in response.json()["detail"]
    assert not db_session.exec(
        select(IdentityNamespace).where(col(IdentityNamespace.name) == "cert_code_test")
    ).all()
