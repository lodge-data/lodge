"""Observed output membership repairs retained evidence without relabeling it."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.db.owner_operations import analyze_table
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge, AssetEdgeSnapshot, EmitterEnvelope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunEntity
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.tabular_mapping.materialization.entity_lineage import (
    write_tabular_entity_lineage_from_contributions,
)
from backend.scripts.repairs.repair_tabular_entity_lineage import repair_page
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import _datatable, _mapping
from backend.tests.integration.ontology.test_entity_profile_native_idempotency import (
    _install_native_profile_migration_helpers as _install_native_profile_migration_helpers,
)
from backend.tests.integration.tabular.test_tabular_materialization_unchanged_rerun import (
    _contribution_state,
    _row_mode_mapping,
    _run,
    _setup,
)


@pytest.mark.parametrize("deferred", [False, True])
def test_rerun_repairs_missing_lineage_without_rewriting_reused_contribution(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, deferred: bool
) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import scale_policy

    table, _ = _setup(db_session, project, monkeypatch)
    mapping = _row_mode_mapping(db_session, table)
    first = _run(db_session, mapping=mapping, table=table, project=project)
    before = _contribution_state(db_session, mapping)
    edges = db_session.exec(
        select(AssetEdge).where(
            AssetEdge.upstream_id == table.id, AssetEdge.downstream_kind == "entity"
        )
    ).all()
    assert len(edges) == 3
    missing_entity_id = edges[0].downstream_id
    db_session.delete(edges[0])
    db_session.commit()
    if deferred:
        monkeypatch.setattr(scale_policy, "LARGE_MATERIALIZATION_ROWS", 1)
    rerun = _run(db_session, mapping=mapping, table=table, project=project)
    assert rerun.id != first.id
    assert _contribution_state(db_session, mapping) == before
    repaired = db_session.exec(
        select(AssetEdge).where(
            AssetEdge.upstream_id == table.id, AssetEdge.downstream_id == missing_entity_id
        )
    ).one()
    assert repaired.edge_metadata["materialization_run_id"] == str(first.id)


@pytest.mark.parametrize("use_repair", [False, True])
def test_scratch_generation_restores_failed_producer_and_pins_trace_transaction(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    admin_user: User,
    use_repair: bool,
) -> None:
    table = _datatable(db_session, project, name="Retained lineage", columns=[], row_count=4)
    mapping = _mapping(
        db_session, table, entity_type="account", identity_columns=["id"], name_column=None
    )
    transaction = DataTableTransaction(
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        transaction_type="snapshot",
        parquet_object_key="test/retained-lineage.parquet",
        committed_at=utcnow(),
        idempotency_key=str(uuid.uuid4()),
    )
    producer = TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="failed",
        actor_id=admin_user.id,
    )
    current = TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="running",
    )
    db_session.add_all([transaction, producer, current])
    db_session.flush()
    contributions = []
    for index in range(4):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="account",
            canonical_name=f"Account {index}",
            properties={},
        )
        db_session.add(entity)
        db_session.flush()
        contribution = EntityTabularContribution(
            project_id=project.id,
            tenant_id=project.tenant_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=producer.id,
            entity_id=entity.id,
            source_transaction_id=transaction.id,
            row_key=f"row-{index}",
            identity_values={"id": index},
        )
        db_session.add(contribution)
        contributions.append(contribution)
    db_session.flush()
    generation = uuid.uuid4()
    # The second source belongs to an obsolete attempt, the third is outside
    # this delta, and the fourth has a corrupted entity reference in scratch.
    for index in (0, 1, 3):
        contribution = contributions[index]
        db_session.add(
            TabularMaterializationRunEntity(
                run_id=current.id,
                generation=generation if index != 1 else uuid.uuid4(),
                ordinal=index,
                row_key=contribution.row_key,
                entity_id=contribution.entity_id if index != 3 else uuid.uuid4(),
                contribution_id=contribution.id,
                is_new=False,
                changed=False,
            )
        )
    db_session.flush()
    # A small delta in a larger mapping must use contribution primary-key
    # probes, not scan all unchanged rows before selecting the observed IDs.
    db_session.execute(
        text("""
            INSERT INTO entity_tabular_contributions
            SELECT (jsonb_populate_record(NULL::entity_tabular_contributions,
                to_jsonb(c) || jsonb_build_object(
                    'id', gen_random_uuid(), 'row_key', 'unobserved-' || n))).*
            FROM entity_tabular_contributions c CROSS JOIN generate_series(1, 2000) n
            WHERE c.id = :id
        """),
        {"id": contributions[0].id},
    )
    analyze_table(db_session, "entity_tabular_contributions")
    kwargs = dict(
        run=current, entity_type="account", emitter=EmitterEnvelope(), generation=generation
    )
    captured = []
    execute = db_session.execute

    def capture(statement, *args, **options):
        if str(statement).lstrip().startswith("WITH selected ("):
            captured.append((statement, args[0]))
        return execute(statement, *args, **options)

    with monkeypatch.context() as patch:
        patch.setattr(db_session, "execute", capture)
        # One row edge and the snapshot pin that observed it.
        assert write_tabular_entity_lineage_from_contributions(db_session, **kwargs) == 2
    statement, parameters = captured[0]
    plan = db_session.execute(
        text("EXPLAIN (FORMAT JSON) " + str(statement)), parameters
    ).scalar_one()[0]["Plan"]

    def nodes(node):
        yield node
        for child in node.get("Plans", []):
            yield from nodes(child)

    contribution_scans = [
        node for node in nodes(plan) if node.get("Relation Name") == "entity_tabular_contributions"
    ]
    assert contribution_scans, plan
    assert all(node["Node Type"] == "Index Scan" for node in contribution_scans), plan
    assert all("id =" in node.get("Index Cond", "") for node in contribution_scans), plan
    edge = db_session.exec(select(AssetEdge).where(AssetEdge.upstream_id == table.id)).one()
    assert edge.downstream_id == contributions[0].entity_id
    assert edge.edge_metadata["materialization_run_id"] == str(producer.id)
    assert edge.locator == {"row_key": "row-0", "identity": {"id": 0}}
    pin = db_session.exec(
        select(AssetEdgeSnapshot).where(AssetEdgeSnapshot.edge_id == edge.id)
    ).one()
    assert pin.transaction_id == transaction.id
    assert pin.materialization_run_id == producer.id
    edge_id, updated_at = edge.id, edge.updated_at
    assert write_tabular_entity_lineage_from_contributions(db_session, **kwargs) == 0
    db_session.refresh(edge)
    assert (edge.id, edge.updated_at) == (edge_id, updated_at)
    db_session.commit()
    response = admin_client.get(
        f"/api/assets/entity/{contributions[0].entity_id}/upstream-evidence"
    )
    assert response.status_code == 200, response.text
    evidence = response.json()["edges"][0]["evidence"]
    assert "transaction_id" not in evidence["source_locator"]
    assert evidence["source_snapshot_count"] == 1
    assert evidence["latest_source_transaction_id"] == str(transaction.id)

    # An older mapping's edge without this transaction's pin cannot certify
    # it. Preserve that historical edge and append the missing exact evidence
    # as a pin carrying the producing run's attribution.
    db_session.execute(
        text("DELETE FROM asset_edge_snapshots WHERE edge_id = :id"), {"id": edge_id}
    )
    old_mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["id"],
        name_column=None,
        version=2,
    )
    old_mapping.status = "retired"
    old_producer = TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=old_mapping.id,
        schema_fingerprint=old_mapping.schema_fingerprint,
        status="completed",
        completed_at=utcnow(),
    )
    db_session.add_all([old_mapping, old_producer])
    db_session.flush()
    db_session.execute(
        text("""UPDATE asset_edges SET
            edge_metadata = jsonb_build_object('mapping_id', CAST(:mapping AS text),
                'materialization_run_id', CAST(:producer AS text)) WHERE id=:id"""),
        {"id": edge_id, "mapping": old_mapping.id, "producer": old_producer.id},
    )
    db_session.refresh(edge)
    legacy = (edge.id, edge.updated_at, edge.locator, edge.edge_metadata, edge.created_by)
    current.status = "completed"
    current.completed_at = utcnow()
    db_session.add(current)
    db_session.flush()
    preview = repair_page(
        db_session,
        run_id=current.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        batch_size=1,
    )
    assert preview["missing"] == 1
    if use_repair:
        assert (
            repair_page(
                db_session,
                run_id=current.id,
                tenant_id=project.tenant_id,
                project_id=project.id,
                batch_size=1,
                apply=True,
            )["inserted"]
            == 1
        )
    else:
        assert write_tabular_entity_lineage_from_contributions(db_session, **kwargs) == 1
    assert write_tabular_entity_lineage_from_contributions(db_session, **kwargs) == 0
    assert db_session.exec(select(AssetEdge).where(AssetEdge.upstream_id == table.id)).one().id == (
        edge_id
    )
    repaired = db_session.exec(
        select(AssetEdgeSnapshot).where(AssetEdgeSnapshot.edge_id == edge_id)
    ).one()
    assert repaired.transaction_id == transaction.id
    assert repaired.edge_metadata["mapping_id"] == str(mapping.id)
    assert repaired.edge_metadata["materialization_run_id"] == str(producer.id)
    assert repaired.created_by == admin_user.id
    db_session.refresh(edge)
    assert (edge.id, edge.updated_at, edge.locator, edge.edge_metadata, edge.created_by) == legacy
    assert (
        repair_page(
            db_session,
            run_id=current.id,
            tenant_id=project.tenant_id,
            project_id=project.id,
            batch_size=1,
            apply=True,
        )["inserted"]
        == 0
    )
