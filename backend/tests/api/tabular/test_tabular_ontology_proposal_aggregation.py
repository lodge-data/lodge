"""Wiring test: POST /projects/{id}/ontology/tabular/proposals seeds
the proposal's mapping_config['aggregation'] from the upstream
connector's Source.DEFAULT_ENTITY_MODEL, so the editor opens with the
same option the aggregation-options endpoint marks as 'recommended'.

Without this wiring the rule layer falls back to row_per_entity and
the editor's selected card disagrees with the Recommended badge --
which is what fix/aggregation-recommender-alignment addresses.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

import backend.api.tabular_ontology as endpoint_mod
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyProfile

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _datatable_with_connector(
    session: Session,
    project: Project,
    *,
    connector_type: str,
    extra_columns: list[dict[str, str]] | None = None,
) -> tuple[DataTable, ConnectorConfig]:
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type=connector_type,
        display_name=f"{connector_type} fixture",
        credentials_encrypted=encrypt_credentials({}),
        status="active",
        config_json={},
    )
    session.add(connector)
    columns = [
        {"name": "id", "type": "TEXT"},
        {"name": "value", "type": "NUMERIC"},
        *(extra_columns or []),
    ]
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="fixture",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=columns,
        row_count=10,
        connector_config_id=connector.id,
    )
    session.add(table)
    # Seed a profile so the handler skips the actual profiler (which
    # would issue real DuckDB queries against the fixture table).
    profile = TabularOntologyProfile(
        id=uuid.uuid4(),
        project_id=project.id,
        datatable_id=table.id,
        tenant_id=project.tenant_id,
        schema_fingerprint=endpoint_mod.schema_fingerprint(table),
        profile_fingerprint="stub",
        row_count=10,
        column_profiles=[
            {
                "name": column["name"],
                "type": column["type"],
                "property_type": "number" if column["type"] == "NUMERIC" else "string",
                "non_null_count": 10,
                "distinct_count": 10,
            }
            for column in columns
        ],
        candidate_keys=[{"columns": ["id"]}],
    )
    session.add(profile)
    session.commit()
    session.refresh(table)
    session.refresh(connector)
    return table, connector


def _spy_proposer(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """Spy on generate_tabular_ontology_proposal to capture kwargs.

    Forwards to the real implementation so session lifecycle stays
    valid (the handler refreshes + serializes the returned proposal).
    Also short-circuits the profiler so the test doesn't issue a real
    DuckDB query against a fixture pg_table that never got created.
    """
    seen: dict[str, object] = {}
    real_proposer = endpoint_mod.generate_tabular_ontology_proposal

    def wrapped(session, **kwargs):
        seen.update(kwargs)
        return real_proposer(session, **kwargs)

    def fake_profiler(session, *, datatable, tenant_id, sample_limit=20):
        # The seeded profile already covers what the proposer needs;
        # short-circuit so we don't re-profile against a real pg_table.
        from sqlmodel import select

        stmt = (
            select(TabularOntologyProfile)
            .where(TabularOntologyProfile.datatable_id == datatable.id)
            .order_by(TabularOntologyProfile.captured_at.desc())
        )
        existing = session.scalars(stmt).first()
        assert existing is not None, "Test fixture must seed a TabularOntologyProfile."
        return existing

    monkeypatch.setattr(endpoint_mod, "generate_tabular_ontology_proposal", wrapped)
    monkeypatch.setattr(endpoint_mod, "profile_datatable_for_ontology", fake_profiler)
    return seen


def test_proposal_handler_forwards_usgs_default(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # USGS earthquakes: each row is a discrete event with a unique id,
    # so the natural model is row_per_entity. The handler must read
    # that off the Source class and forward it as aggregation_default.
    table, _ = _datatable_with_connector(db_session, project, connector_type="usgs_earthquakes")
    seen = _spy_proposer(monkeypatch)

    response = admin_client.post(
        f"/api/projects/{project.id}/ontology/tabular/proposals",
        json={"datatable_id": str(table.id), "use_llm": False},
    )

    assert response.status_code == 201, response.text
    assert seen["aggregation_default"] == "row_per_entity"
    assert response.json()["mapping_config"]["aggregation"] == "row_per_entity"


def test_proposal_handler_forwards_coingecko_default(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # CoinGecko market chart: time-series shape (one coin_id with
    # many price observations indexed by timestamp). Handler should
    # forward time_series so the editor opens with the right card.
    table, _ = _datatable_with_connector(db_session, project, connector_type="coingecko")
    seen = _spy_proposer(monkeypatch)

    response = admin_client.post(
        f"/api/projects/{project.id}/ontology/tabular/proposals",
        json={"datatable_id": str(table.id), "use_llm": False},
    )

    assert response.status_code == 201, response.text
    assert seen["aggregation_default"] == "time_series"
    assert response.json()["mapping_config"]["aggregation"] == "time_series"


def test_strict_ai_proposal_does_not_fall_back_to_rules(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table, _ = _datatable_with_connector(db_session, project, connector_type="usgs_earthquakes")

    async def fake_llm(*args, **kwargs):  # noqa: ANN002, ANN003
        return None, "No active LLM agent configured."

    monkeypatch.setattr(
        "backend.modules.ontology.llm_proposers.service.propose_mapping_via_llm",
        fake_llm,
    )

    response = admin_client.post(
        f"/api/projects/{project.id}/ontology/tabular/proposals",
        json={
            "datatable_id": str(table.id),
            "use_llm": True,
            "require_llm": True,
        },
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "No active LLM agent configured."


def test_manual_mapping_create_activates_operator_config(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table, _ = _datatable_with_connector(db_session, project, connector_type="usgs_earthquakes")

    response = admin_client.post(
        f"/api/projects/{project.id}/ontology/tabular/mappings",
        json={
            "datatable_id": str(table.id),
            "mapping_config": {
                "entity_type": "fixture_contact",
                "stratum": "world",
                "display_name": "Fixture Contact",
                "identity_columns": ["id"],
                "name_column": None,
                "property_mappings": [{"property": "value", "column": "value", "type": "number"}],
                "relationship_mappings": [],
                "aggregation": "row_per_entity",
            },
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "active"
    assert body["proposal_id"] is not None
    assert body["mapping_config"]["entity_type"] == "fixture_contact"
    assert body["mapping_config"]["schema_fingerprint"] == endpoint_mod.schema_fingerprint(table)


def test_manual_mapping_rejects_reserved_metadata_property_before_type_create(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table, _ = _datatable_with_connector(
        db_session,
        project,
        connector_type="icloud_contacts",
        extra_columns=[{"name": "_lodge_document_title", "type": "TEXT"}],
    )

    response = admin_client.post(
        f"/api/projects/{project.id}/ontology/tabular/mappings",
        json={
            "datatable_id": str(table.id),
            "mapping_config": {
                "entity_type": "icloud_contact",
                "display_name": "iCloud Contact",
                "identity_columns": ["id"],
                "name_column": None,
                "property_mappings": [
                    {
                        "property": "_lodge_document_title",
                        "column": "_lodge_document_title",
                        "type": "string",
                    }
                ],
                "relationship_mappings": [],
                "aggregation": "row_per_entity",
            },
        },
    )

    assert response.status_code == 422, response.text
    assert "property_mappings[0].property" in response.json()["detail"]
    created_type = db_session.scalar(
        select(EntityTypeDefinition).where(EntityTypeDefinition.name == "icloud_contact")
    )
    assert created_type is None


def test_proposal_handler_passes_none_when_table_has_no_connector(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Uploaded CSV (no connector_config_id). The handler should pass
    # aggregation_default=None so the rule layer falls back to its
    # own default (row_per_entity).
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="uploaded csv",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "id", "type": "TEXT"}],
        row_count=10,
        connector_config_id=None,
    )
    db_session.add(table)
    profile = TabularOntologyProfile(
        id=uuid.uuid4(),
        project_id=project.id,
        datatable_id=table.id,
        tenant_id=project.tenant_id,
        schema_fingerprint="stub",
        profile_fingerprint="stub",
        row_count=10,
        column_profiles=[
            {"name": "id", "type": "TEXT", "non_null_count": 10, "distinct_count": 10},
        ],
        candidate_keys=[{"columns": ["id"]}],
    )
    db_session.add(profile)
    db_session.commit()
    db_session.refresh(table)
    seen = _spy_proposer(monkeypatch)

    response = admin_client.post(
        f"/api/projects/{project.id}/ontology/tabular/proposals",
        json={"datatable_id": str(table.id), "use_llm": False},
    )

    assert response.status_code == 201, response.text
    assert seen["aggregation_default"] is None
