"""Real PostgreSQL evidence reads over sparse tabular provenance."""

import uuid
from datetime import timedelta

import pytest
from sqlmodel import select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRef,
    EntityTimeSeriesSourceRefCoverage,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.tabular_mapping.materialization.time_series import (
    _definition_fingerprint,
)

pytestmark = pytest.mark.api


def fixture(session, project):
    now = utcnow()
    table = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Observations",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[],
    )
    session.add(table)
    session.flush()
    tx = DataTableTransaction(
        datatable_id=table.id,
        tenant_id=project.tenant_id,
        transaction_type="snapshot",
        parquet_object_key="test/snapshot.parquet",
        committed_at=now,
        idempotency_key=str(uuid.uuid4()),
    )
    session.add(tx)
    session.flush()
    config = {
        "identity_columns": ["playerid"],
        "name_column": "fullname",
        "property_provenance_mode": "row",
        "aggregation": "time_series",
        "property_mappings": [{"column": "fullname", "property": "fullname"}],
        "time_series_properties": [
            {
                "property": "score",
                "value_column": "points",
                "timestamp_column": "played_at",
                "value_type": "number",
                "shadow": "mean",
            }
        ],
    }
    mapping = TabularOntologyMapping(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        name="People",
        mapping_config=config,
        schema_fingerprint="schema",
        created_at=now - timedelta(days=3),
        updated_at=now - timedelta(days=3),
    )
    session.add(mapping)
    session.flush()
    producer = TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        source_transaction_id=tx.id,
        schema_fingerprint="schema",
        status="failed",
        created_at=now - timedelta(days=2),
    )
    accepted = TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        source_transaction_id=tx.id,
        schema_fingerprint="schema",
        status="completed",
        completed_at=now,
        created_at=now - timedelta(days=1),
    )
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        canonical_name="A Player",
        properties={"fullname": "A Player", "score": 4},
    )
    session.add_all([producer, accepted, entity])
    session.flush()
    contribution = EntityTabularContribution(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        materialization_run_id=producer.id,
        entity_id=entity.id,
        row_key="player-1",
        identity_values={"playerid": 1},
        source_columns={"playerid": 1, "fullname": "A Player"},
        source_transaction_id=tx.id,
        output_locator={"properties": ["canonical_name", "fullname"]},
    )
    fingerprint = _definition_fingerprint(config["time_series_properties"])
    definition = EntityTimeSeriesPropertyDefinition(
        project_id=project.id,
        tenant_id=project.tenant_id,
        mapping_id=mapping.id,
        definition_fingerprint=fingerprint,
        property_name="score",
        value_column="points",
        timestamp_column="played_at",
        value_type="number",
        shadow="mean",
    )
    source = EntityTimeSeriesSourceRef(
        project_id=project.id,
        tenant_id=project.tenant_id,
        mapping_id=mapping.id,
        datatable_id=table.id,
        entity_id=entity.id,
        definition_fingerprint=fingerprint,
        identity_filter_key="player-1",
        identity_filter={"playerid": 1},
    )
    coverage = EntityTimeSeriesSourceRefCoverage(
        project_id=project.id,
        tenant_id=project.tenant_id,
        mapping_id=mapping.id,
        materialization_run_id=accepted.id,
        definition_fingerprint=fingerprint,
        source_count=1,
        definition_count=1,
    )
    session.add_all([contribution, definition, source, coverage])
    session.commit()
    return entity, contribution, source, coverage, mapping, producer, accepted, tx


def get(client, entity, name, **params):
    return client.get(
        f"/api/ontology/entities/{entity.id}/properties/{name}/provenance", params=params
    )


def test_row_evidence_retains_old_failed_producer(db_session, project, admin_client):
    entity, c, _, _, _, producer, accepted, tx = fixture(db_session, project)
    response = get(admin_client, entity, "fullname")
    assert response.status_code == 200, response.text
    record = response.json()["records"][0]
    assert record["materialization_run_id"] == str(producer.id)
    assert record["accepted_run_id"] == str(accepted.id)
    assert record["source"]["locator"] == {
        "row_key": c.row_key,
        "identity": {"playerid": 1},
        "columns": ["fullname"],
        "transaction_id": str(tx.id),
    }
    assert record["output"]["locator"] == {"property": "fullname"}
    assert not db_session.exec(select(OntologyPropertyProvenance)).all()


def test_series_explains_exact_reduction_source_set(db_session, project, admin_client):
    entity, _, source, _, _, _, accepted, tx = fixture(db_session, project)
    response = get(admin_client, entity, "score")
    assert response.status_code == 200, response.text
    record = response.json()["records"][0]
    assert record["evidence_kind"] == "source_set"
    assert record["source"]["locator"] == {
        "identity": {"playerid": 1},
        "columns": ["points", "played_at"],
        "transaction_id": str(tx.id),
    }
    assert record["derivation"]["reduction"] == "mean"
    assert record["derivation"]["point_count_status"] == "lazy"
    assert record["timeline"]["source_ref_id"] == str(source.id)
    assert record["timeline"]["materialization_run_id"] == str(accepted.id)


@pytest.mark.parametrize("invalid", ["missing", "fingerprint", "run", "count"])
def test_uncertified_series_fails_closed(db_session, project, admin_client, invalid):
    entity, _, _, coverage, _, producer, _, _ = fixture(db_session, project)
    if invalid == "missing":
        db_session.delete(coverage)
    elif invalid == "fingerprint":
        coverage.definition_fingerprint = "wrong"
    elif invalid == "run":
        coverage.materialization_run_id = producer.id
    else:
        coverage.definition_count = 2
    db_session.add(coverage) if invalid != "missing" else None
    db_session.commit()
    response = get(admin_client, entity, "score")
    assert response.status_code == 422, response.text


def test_changed_unaccepted_mapping_does_not_relabel_source(db_session, project, admin_client):
    entity, _, _, _, mapping, _, _, _ = fixture(db_session, project)
    mapping.updated_at = utcnow() + timedelta(days=1)
    db_session.add(mapping)
    db_session.commit()
    assert get(admin_client, entity, "fullname").json()["records"] == []


def test_virtual_source_keyset_complete_and_stable(db_session, project, admin_client):
    entity, c, _, _, _, _, _, _ = fixture(db_session, project)
    ids = {str(c.id)}
    for index in range(4):
        values = c.model_dump(exclude={"id", "created_at", "updated_at"})
        values["row_key"] = f"row-{index}"
        item = EntityTabularContribution(**values)
        db_session.add(item)
        ids.add(str(item.id))
    db_session.commit()
    seen = []
    cursor = None
    while True:
        response = get(
            admin_client, entity, "fullname", limit=2, **({"cursor": cursor} if cursor else {})
        )
        assert response.status_code == 200, response.text
        page = response.json()
        seen.extend(row["id"] for row in page["records"])
        cursor = page["pagination"]["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == len(ids) and set(seen) == ids


def test_physical_evidence_wins_without_duplicate_virtual_record(db_session, project, admin_client):
    from backend.core.ontology.provenance.properties import record_entity_property_provenance
    from backend.modules.assets import AssetKind
    from backend.modules.ontology.projection.contract import start_projection_run

    entity, c, _, _, _, _, _, _ = fixture(db_session, project)
    _, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=c.datatable_id,
        trigger_kind="test",
        projector_id="test",
        write_scope="test",
    )
    physical = record_entity_property_provenance(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_id=entity.id,
        property_name="fullname",
        value="A Player",
        source_kind=AssetKind.DATATABLE,
        source_id=c.datatable_id,
        entity_tabular_contribution_id=c.id,
        source_transaction_id=c.source_transaction_id,
        projection_envelope=envelope,
    )
    db_session.commit()
    records = get(admin_client, entity, "fullname").json()["records"]
    assert [row["id"] for row in records] == [str(physical.id)]


@pytest.mark.parametrize("field", ["tenant_id", "project_id", "project_branch_id"])
def test_cross_scope_sources_never_disclosed(db_session, project, admin_client, field):
    from sqlalchemy import text

    from backend.models.project_branches import ProjectBranch
    from backend.models.projects.projects import Project
    from backend.models.tenants.tenants import Tenant

    entity, c, source, _, _, _, _, _ = fixture(db_session, project)
    if field == "project_id":
        other = Project(name="Other", tenant_id=project.tenant_id, owner_id=project.owner_id)
    elif field == "project_branch_id":
        other = ProjectBranch(project_id=project.id, name="Other", tenant_id=project.tenant_id)
    else:
        other = Tenant(name="Other", slug=f"other-{uuid.uuid4().hex}")
    db_session.add(other)
    db_session.flush()
    # Deliberately inconsistent child scope proves the reader's own guard.
    for table, row_id in (
        ("entity_tabular_contributions", c.id),
        ("entity_timeseries_source_refs", source.id),
    ):
        db_session.execute(
            text(f"UPDATE {table} SET {field}=:value WHERE id=:id"),
            {"value": other.id, "id": row_id},
        )
    db_session.commit()
    for name in ("fullname", "score"):
        response = get(admin_client, entity, name)
        assert response.status_code == 200, response.text
        assert response.json()["records"] == []


def test_pinned_timeline_reads_old_snapshot_and_keeps_duplicate_points(
    db_session, project, admin_client, monkeypatch, tmp_path
):
    from datetime import datetime

    import pyarrow as pa
    import pyarrow.parquet as pq

    from backend.core.tables.duckdb import single

    entity, c, source, _, _, _, accepted, tx = fixture(db_session, project)
    tx.schema_snapshot = [
        {"name": "played_at", "type": "TIMESTAMP"},
        {"name": "points", "type": "DOUBLE"},
        {"name": "playerid", "type": "INTEGER"},
    ]
    table = db_session.get(DataTable, c.datatable_id)
    table.columns = [{"name": "renamed_timestamp", "type": "TEXT"}]
    db_session.add_all([tx, table])
    db_session.commit()
    path = tmp_path / "observations.parquet"
    pq.write_table(
        pa.table(
            {
                "playerid": [1, 1, 2],
                "points": [3.0, 5.0, 99.0],
                "played_at": [datetime(2026, 1, 1)] * 3,
            }
        ),
        path,
    )
    called = []

    def files(session, datatable, transaction_id, *, columns):
        called.append(transaction_id)
        assert datatable.id == table.id
        assert set(columns) == {"played_at", "points", "playerid"}
        yield pq.read_table(path, columns=columns)

    monkeypatch.setattr(single, "_active_arrow_tables", files)
    params = {
        "start": "2026-01-01T00:00:00",
        "end": "2026-01-02T00:00:00",
        "source_ref_id": str(source.id),
        "transaction_id": str(tx.id),
        "materialization_run_id": str(accepted.id),
    }
    response = admin_client.get(
        f"/api/ontology/entities/{entity.id}/timeseries/score", params=params
    )
    assert response.status_code == 200, response.text
    assert sorted(point["value"] for point in response.json()["points"]) == [3.0, 5.0]
    assert called == [tx.id]
    params["transaction_id"] = str(uuid.uuid4())
    rejected = admin_client.get(
        f"/api/ontology/entities/{entity.id}/timeseries/score", params=params
    )
    assert rejected.status_code == 410, rejected.text
    assert called == [tx.id]


@pytest.mark.parametrize("name", ["fullname", "score"])
def test_virtual_evidence_of_a_protected_property_is_withheld(db_session, project, client, name):
    from collections.abc import Iterator
    from contextlib import contextmanager

    from backend.core.middleware.principal_context import AccessPrincipal
    from backend.models.access.users import User
    from backend.modules.assets.types import AssetKind
    from backend.modules.permissions import add_member
    from backend.modules.permissions.data_access.governance_worker import drain
    from backend.modules.permissions.data_access.property_values import set_rule_properties
    from backend.modules.permissions.data_access.tuples import (
        AccessRequirements,
        ScopeRequirement,
    )
    from backend.tests.conftest import _token_for
    from backend.tests.support.guest_access import (
        define_dimension,
        grant_principal,
        owner_role,
    )

    entity, c, _, _, _, _, _, _ = fixture(db_session, project)
    datatable_id = str(c.datatable_id)
    viewer = User(
        tenant_id=project.tenant_id,
        email=f"viewer-{uuid.uuid4().hex}@example.test",
        display_name="Viewer",
    )
    db_session.add(viewer)
    db_session.flush()
    add_member(db_session, project_id=project.id, user_id=viewer.id, role="viewer")
    keys = define_dimension(db_session, project, "team", ["staff"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(keys.dimension, frozenset({keys.keys["staff"]}))})
    )
    with owner_role(db_session):
        set_rule_properties(
            db_session, project.id, AssetKind.ENTITY, entity.id, uuid.uuid4(), {name: requirement}
        )

    @contextmanager
    def system_session() -> Iterator:
        with owner_role(db_session):
            yield db_session

    drain(system_session)
    db_session.commit()
    client.headers.update(
        {"Authorization": f"Bearer {_token_for(viewer)}", "X-Tenant-Id": str(project.tenant_id)}
    )

    response = get(client, entity, name)
    assert response.status_code == 200, response.text
    assert response.json()["records"] == []
    assert datatable_id not in response.text

    grant_principal(db_session, keys, AccessPrincipal("user", str(viewer.id)), "staff")
    db_session.commit()
    granted = get(client, entity, name)
    assert granted.status_code == 200 and datatable_id in granted.text


def test_canonical_component_reads_merge_virtual_source_evidence(db_session, project, admin_client):
    from backend.models.knowledge.identity_resolution import (
        EntityGraphRevision,
        EntityGraphRevisionMembership,
    )

    entity, c, _, _, _, _, _, _ = fixture(db_session, project)
    canonical = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        canonical_name="Canonical",
        properties={"fullname": "A Player"},
    )
    revision = EntityGraphRevision(
        project_id=project.id,
        tenant_id=project.tenant_id,
        revision_number=1,
        status="active",
        source_kind="test",
        metadata_json={"membership_count": 1},
    )
    db_session.add_all([canonical, revision])
    db_session.flush()
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.add(
        EntityGraphRevisionMembership(
            project_id=project.id,
            tenant_id=project.tenant_id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=entity.id,
            membership_status="merged",
        )
    )
    db_session.commit()
    response = get(admin_client, canonical, "fullname")
    assert response.status_code == 200, response.text
    assert [record["id"] for record in response.json()["records"]] == [str(c.id)]


def test_unrelated_same_project_entities_are_not_evidence(db_session, project, admin_client):
    entity, c, _, _, _, _, _, _ = fixture(db_session, project)
    fixture(db_session, project)
    response = get(admin_client, entity, "fullname")
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["records"]] == [str(c.id)]


def test_definition_payload_must_match_certified_mapping(db_session, project, admin_client):
    entity, _, _, _, mapping, _, _, _ = fixture(db_session, project)
    definition = db_session.exec(
        select(EntityTimeSeriesPropertyDefinition).where(
            EntityTimeSeriesPropertyDefinition.mapping_id == mapping.id
        )
    ).one()
    definition.shadow = "sum"
    db_session.add(definition)
    db_session.commit()
    response = get(admin_client, entity, "score")
    assert response.status_code == 422, response.text
