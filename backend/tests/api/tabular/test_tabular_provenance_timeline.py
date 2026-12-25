"""Canonical component and snapshot pins at the actual timeline API boundary."""

from datetime import datetime

import pyarrow as pa
import pytest
from sqlmodel import select

from backend.core.tables.duckdb import single
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.project_branches import ProjectBranch
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesPropertyDefinition
from backend.modules.ontology.tabular_mapping.materialization.time_series import (
    _definition_fingerprint,
)
from backend.tests.api.tabular.test_tabular_virtual_property_provenance import fixture, get

pytestmark = pytest.mark.api


def test_canonical_property_evidence_drills_into_member_timeline(
    db_session, project, admin_client, monkeypatch
):
    member, _, source, _, _, _, accepted, tx = fixture(db_session, project)
    tx.schema_snapshot = [
        {"name": "played_at", "type": "TIMESTAMP"},
        {"name": "points", "type": "DOUBLE"},
        {"name": "playerid", "type": "INTEGER"},
    ]
    canonical = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        canonical_name="Canonical",
        properties={"score": 4},
    )
    revision = EntityGraphRevision(
        project_id=project.id,
        tenant_id=project.tenant_id,
        revision_number=1,
        status="active",
        source_kind="test",
        metadata_json={"membership_count": 1},
    )
    db_session.add_all([canonical, revision, tx])
    db_session.flush()
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.add(
        EntityGraphRevisionMembership(
            project_id=project.id,
            tenant_id=project.tenant_id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=member.id,
            membership_status="merged",
        )
    )
    db_session.commit()
    evidence = get(admin_client, canonical, "score")
    assert evidence.status_code == 200, evidence.text
    record = evidence.json()["records"][0]
    assert record["timeline"]["source_ref_id"] == str(source.id)
    queries = []

    def files(session, datatable, transaction_id, *, columns=None):
        queries.append(transaction_id)
        yield pa.table(
            {"playerid": [1, 1], "points": [3.0, 5.0], "played_at": [datetime(2026, 1, 1)] * 2}
        )

    monkeypatch.setattr(single, "_active_arrow_tables", files)
    params = {
        key: record["timeline"][key]
        for key in ("source_ref_id", "materialization_run_id", "transaction_id")
    }
    params.update(start="2026-01-01T00:00:00", end="2026-01-02T00:00:00")
    response = admin_client.get(
        f"/api/ontology/entities/{canonical.id}/timeseries/score", params=params
    )
    assert response.status_code == 200, response.text
    assert response.json()["point_count"] == 2
    assert queries == [tx.id]
    unrelated, *_ = fixture(db_session, project)
    denied = admin_client.get(
        f"/api/ontology/entities/{unrelated.id}/timeseries/score", params=params
    )
    assert denied.status_code == 410, denied.text
    assert queries == [tx.id]


@pytest.mark.parametrize("which", ["producer", "accepted"])
def test_run_attribution_requires_the_same_source_table(db_session, project, admin_client, which):
    entity, _, _, _, _, producer, accepted, _ = fixture(db_session, project)
    other = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Other",
        pg_table_name="other_table",
        columns=[],
    )
    db_session.add(other)
    db_session.flush()
    run = producer if which == "producer" else accepted
    run.datatable_id = other.id
    db_session.add(run)
    db_session.commit()
    response = get(admin_client, entity, "fullname")
    assert response.status_code == 200, response.text
    assert response.json()["records"] == []


def test_approved_whitespace_and_falsey_shadow_normalization(db_session, project, admin_client):
    entity, _, source, coverage, mapping, _, _, _ = fixture(db_session, project)
    config = dict(mapping.mapping_config)
    config["property_mappings"] = [
        {"property": " fullname ", "column": " fullname ", "type": " string "}
    ]
    config["time_series_properties"] = [
        {
            "property": " score ",
            "timestamp_column": " played_at ",
            "value_column": " points ",
            "value_type": " number ",
            "shadow": None,
        }
    ]
    mapping.mapping_config = config
    normalized = [
        {
            "property": "score",
            "timestamp_column": "played_at",
            "value_column": "points",
            "value_type": "number",
            "shadow": "latest",
        }
    ]
    fingerprint = _definition_fingerprint(normalized)
    definition = db_session.exec(
        select(EntityTimeSeriesPropertyDefinition).where(
            EntityTimeSeriesPropertyDefinition.mapping_id == mapping.id
        )
    ).one()
    definition.shadow = "latest"
    definition.definition_fingerprint = fingerprint
    source.definition_fingerprint = fingerprint
    coverage.definition_fingerprint = fingerprint
    # Keep approval older than acceptance; only the stored input representation differs.
    db_session.add_all([mapping, definition, source, coverage])
    db_session.flush()
    from sqlalchemy import text

    db_session.execute(
        text("UPDATE tabular_ontology_mappings SET updated_at=created_at WHERE id=:id"),
        {"id": mapping.id},
    )
    db_session.commit()
    scalar = get(admin_client, entity, "fullname")
    assert scalar.status_code == 200, scalar.text
    assert scalar.json()["records"][0]["source_columns"] == ["fullname"]
    series = get(admin_client, entity, "score")
    assert series.status_code == 200, series.text
    assert series.json()["records"][0]["derivation"]["reduction"] == "latest"


def test_foreign_branch_table_is_not_evidence(db_session, project, admin_client):
    from sqlalchemy import text

    entity, c, _, _, _, _, _, _ = fixture(db_session, project)
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Other")
    db_session.add(branch)
    db_session.flush()
    table = db_session.get(DataTable, c.datatable_id)
    db_session.execute(
        text("UPDATE data_tables SET project_branch_id=:branch WHERE id=:id"),
        {"branch": branch.id, "id": table.id},
    )
    db_session.commit()
    for name in ("fullname", "score"):
        response = get(admin_client, entity, name)
        assert response.status_code == 200, response.text
        assert response.json()["records"] == []


@pytest.mark.parametrize("confidence", [0.4, None])
def test_virtual_evidence_preserves_confidence(db_session, project, admin_client, confidence):
    entity, c, _, _, _, _, _, _ = fixture(db_session, project)
    c.confidence = confidence
    db_session.add(c)
    db_session.commit()
    scalar = get(admin_client, entity, "fullname")
    assert scalar.status_code == 200, scalar.text
    assert scalar.json()["records"][0]["confidence"] == confidence
    series = get(admin_client, entity, "score")
    assert series.status_code == 200, series.text
    assert series.json()["records"][0]["confidence"] is None


@pytest.mark.parametrize(
    "column_type,value,expected",
    [
        ("DATE", "2026-01-02", "string"),
        ("TIMESTAMP WITH TIME ZONE", "2026-01-02T03:04:05+00:00", "string"),
    ],
)
def test_source_snapshot_preserves_temporal_value_type(
    db_session, project, admin_client, column_type, value, expected
):
    from sqlalchemy import text

    entity, c, _, _, mapping, _, _, tx = fixture(db_session, project)
    mapping.mapping_config = {
        **mapping.mapping_config,
        "property_mappings": [{"property": "observed", "column": "observed", "type": "string"}],
    }
    c.source_columns = {**c.source_columns, "observed": value}
    c.output_locator = {"properties": ["observed"]}
    tx.schema_snapshot = [{"name": "observed", "type": column_type}]
    db_session.add_all([mapping, c, tx])
    db_session.flush()
    db_session.execute(
        text("UPDATE tabular_ontology_mappings SET updated_at=created_at WHERE id=:id"),
        {"id": mapping.id},
    )
    db_session.commit()
    response = get(admin_client, entity, "observed")
    assert response.status_code == 200, response.text
    assert response.json()["records"][0]["value_type"] == expected
    assert response.json()["records"][0]["source"]["column_types"] == {"observed": column_type}


@pytest.mark.parametrize("persist_policy", [True, False])
def test_implicit_row_mode_is_discoverable(db_session, project, admin_client, persist_policy):
    from sqlalchemy import text

    entity, _, _, _, mapping, _, accepted, _ = fixture(db_session, project)
    mapping.mapping_config = {
        key: value
        for key, value in mapping.mapping_config.items()
        if key != "property_provenance_mode"
    }
    if persist_policy:
        accepted.execution_options = {
            "large_run_policy": {"effective": {"property_provenance_mode": "row"}}
        }
    db_session.add_all([mapping, accepted])
    db_session.flush()
    db_session.execute(
        text("UPDATE tabular_ontology_mappings SET updated_at=created_at WHERE id=:id"),
        {"id": mapping.id},
    )
    db_session.commit()
    response = get(admin_client, entity, "fullname")
    assert response.status_code == 200, response.text
    assert len(response.json()["records"]) == 1
