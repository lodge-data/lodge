"""A tabular mapping over an empty DataTable is created and materializes to nothing.

A managed-pipeline function that emits no rows still publishes its declared
columns. An empty native table reads back as an Arrow table with no columns,
which DuckDB refuses to register, so profiling it for the manual mapping
returned a bare 500.
"""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.profile import profile_datatable_for_ontology
from backend.modules.ontology.tabular_mapping.service import materialize_tabular_ontology_mapping
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest
from backend.tests.support.iceberg_warehouse import warehouse  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

ALERT_COLUMNS = [
    "alert_key",
    "alert_type",
    "severity",
    "target_date",
    "message",
    "recommended_action",
    "raised_at",
    "facility_name",
    "state",
]


@pytest.mark.parametrize("storage_format", ["native", "iceberg"])
def test_mapping_over_an_empty_table_is_created_and_materializes_nothing(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    storage_format: str,
) -> None:
    if storage_format == "native":
        monkeypatch.setattr(settings, "iceberg_enabled", False)
    else:
        request.getfixturevalue("warehouse")
    monkeypatch.setattr(settings, "new_table_storage_format", storage_format)
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="operational_alert",
            display_name="Operational Alert",
            stratum=STRATUM_OPERATIONAL,
            properties=[
                {"name": "alert_key", "type": "string"},
                {"name": "alert_type", "type": "enum", "enum_values": ["price_spike", "low"]},
                {"name": "severity", "type": "enum", "enum_values": ["info", "critical"]},
                {"name": "message", "type": "string"},
            ],
        )
    )
    db_session.commit()
    facilities = ingest(
        db_session,
        project,
        pd.DataFrame({"name": ["Mill A"], "state": ["WI"]}),
        f"facility_hourly_{uuid.uuid4().hex[:6]}",
    )
    alerts = ingest(
        db_session,
        project,
        pd.DataFrame([], columns=ALERT_COLUMNS),
        f"operational_alerts_{uuid.uuid4().hex[:6]}",
    )
    assert alerts.storage_format == storage_format

    response = admin_client.post(
        f"/api/projects/{project.id}/ontology/tabular/mappings",
        json={
            "datatable_id": str(alerts.id),
            "mapping_config": {
                "entity_type": "operational_alert",
                "aggregation": "row_per_entity",
                "identity_columns": ["alert_key"],
                "name_column": "message",
                "property_mappings": [
                    {"column": column, "property": column, "type": "string"}
                    for column in ALERT_COLUMNS[:-1]
                ],
                "relationship_mappings": [
                    {
                        "relationship_type": "alert_for_facility",
                        "source_columns": ["facility_name"],
                        "target_entity_type": "facility",
                        "target_datatable_id": str(facilities.id),
                        "target_identity_columns": ["name"],
                        "confidence": 1.0,
                    }
                ],
            },
        },
    )

    assert response.status_code == 201, response.text
    mapping = db_session.get(TabularOntologyMapping, uuid.UUID(response.json()["id"]))
    assert mapping is not None and mapping.status == "active"
    db_session.refresh(alerts)
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=alerts,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert run.status == "completed", run.failures
    assert run.entity_count == 0


@pytest.mark.usefixtures("app")
def test_relationship_discovery_skips_an_empty_native_target(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "iceberg_enabled", False)
    monkeypatch.setattr(settings, "new_table_storage_format", "native")
    ingest(
        db_session,
        project,
        pd.DataFrame([], columns=["id", "name"]),
        f"facilities_{uuid.uuid4().hex[:6]}",
    )
    source = ingest(
        db_session,
        project,
        pd.DataFrame({"facility_id": ["f1", "f2"], "reading": [1.0, 2.0]}),
        f"readings_{uuid.uuid4().hex[:6]}",
    )

    profile = profile_datatable_for_ontology(
        db_session,
        datatable=source,
        tenant_id=project.tenant_id,
        discover_relationships=True,
    )

    assert profile.row_count == 2
    assert profile.candidate_relationships == []
