"""Cross-DAG proof harness for ontology projection boundaries."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.asset_graph.assets.tabular_ontology import TABULAR_ONTOLOGY_PARTITION_SPEC
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.asset_graph.dispatch import dispatch_single_asset
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_materialization
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.projection.proof import (
    PROJECTION_PROOF_STATUS_FAILED,
    PROJECTION_PROOF_STATUS_READY,
    evaluate_projection_run_proof,
)
from backend.modules.ontology.projection.runner import (
    CONTEXT_POLICY_ID,
    CONTEXT_POLICY_MODE,
    CONTEXT_TRIGGER_KIND,
    DEFAULT_PROJECTION_STAGE_ORDER,
    PROJECTION_TRIGGER_EVENT,
    PROJECTION_TRIGGER_MANUAL,
    PROJECTION_TRIGGER_PIPELINE,
    PROJECTION_TRIGGER_SCHEDULED,
    run_tabular_mapping_projection,
)
from backend.modules.ontology.relationship_contributions.service import (
    delete_stale_relationship_contributions,
    upsert_relationship_contribution,
)
from backend.modules.ontology.tabular_mapping.projectors.entity import (
    TABULAR_ENTITY_PROJECTOR_KEY,
    tabular_entity_projector_id,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _complete_queued_materialization,
    _datatable,
    _graph_state,
    _mapping,
    _patch_rows,
    _seed_ontology,
)
from backend.tests.support.branch_worker import branch_worker_scope


@pytest.mark.unit
def test_projection_run_proof_evaluator_reports_failed_invariant_names() -> None:
    run = OntologyProjectionRun(
        project_id=uuid.uuid4(),
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=uuid.uuid4(),
        trigger_kind="manual",
        projector_id=f"{TABULAR_ENTITY_PROJECTOR_KEY}:fixture",
        write_scope=f"{TABULAR_ENTITY_PROJECTOR_KEY}:fixture",
        status="completed",
        stage_statuses={
            "entity_projection": {"status": "completed"},
            "relationship_projection": {"status": "completed"},
        },
        metadata_json={"projection_stage_order": ["entity_projection", "relationship_projection"]},
    )

    report = evaluate_projection_run_proof(
        run,
        projector_registered=True,
        counts={"canonical_entities": 1, "proposals": {"proposed": 0}},
    )

    assert report.status == PROJECTION_PROOF_STATUS_FAILED
    assert "stage_manifest" in report.failed_invariant_names
    assert "stage_statuses" in report.failed_invariant_names
    assert "graph_write_coverage" in report.failed_invariant_names


@pytest.mark.unit
def test_projection_run_proof_rejects_terminal_runs_with_pending_stages() -> None:
    run = OntologyProjectionRun(
        project_id=uuid.uuid4(),
        source_asset_kind=AssetKind.ENTITY.value,
        source_asset_id=uuid.uuid4(),
        trigger_kind="manual_assertion",
        projector_id="manual_graph_fact_assertion",
        write_scope="manual_graph_fact_assertion:fixture",
        status="completed",
        stage_statuses={stage: {"status": "pending"} for stage in DEFAULT_PROJECTION_STAGE_ORDER}
        | {"stale_cleanup": {"status": "skipped"}},
        metadata_json={"projection_stage_order": list(DEFAULT_PROJECTION_STAGE_ORDER)},
    )

    report = evaluate_projection_run_proof(
        run,
        projector_registered=True,
        counts={"proposals": {"proposed": 0}},
    )

    assert report.status == PROJECTION_PROOF_STATUS_FAILED
    assert "stage_statuses" in report.failed_invariant_names
    assert "graph_write_coverage" in report.missing_invariant_names
    assert "profile_coverage" in report.missing_invariant_names


@pytest.mark.unit
def test_projection_run_proof_requires_materialization_for_primitive_sources() -> None:
    run = OntologyProjectionRun(
        project_id=uuid.uuid4(),
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=uuid.uuid4(),
        trigger_kind="pipeline",
        projector_id=f"{TABULAR_ENTITY_PROJECTOR_KEY}:fixture",
        write_scope=f"{TABULAR_ENTITY_PROJECTOR_KEY}:fixture",
        status="completed",
        stage_statuses={stage: {"status": "skipped"} for stage in DEFAULT_PROJECTION_STAGE_ORDER},
        metadata_json={"projection_stage_order": list(DEFAULT_PROJECTION_STAGE_ORDER)},
    )

    report = evaluate_projection_run_proof(
        run,
        projector_registered=True,
        counts={"proposals": {"proposed": 0}},
    )

    assert report.status == PROJECTION_PROOF_STATUS_FAILED
    assert "asset_boundary" in report.failed_invariant_names


@pytest.mark.integration
def test_stale_relationship_cleanup_deletes_only_orphaned_edges(
    db_session: Session,
    project: Project,
) -> None:
    first_run, first_envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=uuid.uuid4(),
        trigger_kind="manual",
        projector_id="tabular_relationship_join:first",
        write_scope="tabular_relationship_join:first",
        metadata={"projection_stage_order": list(DEFAULT_PROJECTION_STAGE_ORDER)},
        stage_statuses={stage: {"status": "skipped"} for stage in DEFAULT_PROJECTION_STAGE_ORDER},
    )
    source = create_entity(
        db_session,
        project.id,
        "account",
        "Acme",
        projection_envelope=first_envelope,
    )
    target = create_entity(
        db_session,
        project.id,
        "account",
        "Globex",
        projection_envelope=first_envelope,
    )
    relationship = create_relationship(
        db_session,
        project.id,
        source.id,
        target.id,
        "knows",
        projection_envelope=first_envelope,
    )
    first_contribution = upsert_relationship_contribution(
        db_session,
        project_id=project.id,
        relationship=relationship,
        contribution_key="first",
        relationship_type="knows",
        from_entity_id=source.id,
        to_entity_id=target.id,
        projection_envelope=first_envelope,
    )
    _second_run, second_envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=uuid.uuid4(),
        trigger_kind="manual",
        projector_id="tabular_relationship_join:second",
        write_scope="tabular_relationship_join:second",
        metadata={"projection_stage_order": list(DEFAULT_PROJECTION_STAGE_ORDER)},
        stage_statuses={stage: {"status": "skipped"} for stage in DEFAULT_PROJECTION_STAGE_ORDER},
    )
    second_contribution = upsert_relationship_contribution(
        db_session,
        project_id=project.id,
        relationship=relationship,
        contribution_key="second",
        relationship_type="knows",
        from_entity_id=source.id,
        to_entity_id=target.id,
        projection_envelope=second_envelope,
    )
    db_session.flush()

    deleted_contributions, deleted_edges = delete_stale_relationship_contributions(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        projector_id=first_envelope.projector_id,
        write_scope=first_envelope.write_scope,
        active_contribution_keys=(),
    )

    assert first_run.id
    assert deleted_contributions == 1
    assert deleted_edges == 0
    assert db_session.get(OntologyRelationshipContribution, first_contribution.id) is None
    assert db_session.get(OntologyRelationshipContribution, second_contribution.id) is not None
    assert db_session.get(EntityRelationship, relationship.id) is not None

    deleted_contributions, deleted_edges = delete_stale_relationship_contributions(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        projector_id=second_envelope.projector_id,
        write_scope=second_envelope.write_scope,
        active_contribution_keys=(),
    )

    assert deleted_contributions == 1
    assert deleted_edges == 1
    assert db_session.get(EntityRelationship, relationship.id) is None


@pytest.mark.integration
@pytest.mark.usefixtures("acting_admin")
def test_projection_trigger_paths_converge_to_the_same_golden_graph(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    session_factory,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["account"],
    )
    table = _datatable(
        db_session,
        project,
        name="Proof Accounts",
        columns=_columns("account_id", "name", "region"),
        pk_columns=["account_id"],
        row_count=1,
    )
    source_transaction = DataTableTransaction(
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        transaction_type="snapshot",
        parquet_object_key="projection-proof/source.parquet",
        committed_at=datetime.now(timezone.utc),
        idempotency_key=str(uuid.uuid4()),
    )
    db_session.add(source_transaction)
    db_session.flush()
    table.live_transaction_id = source_transaction.id
    db_session.add(table)
    db_session.commit()
    record_materialization(
        db_session,
        asset_kind=AssetKind.DATATABLE,
        asset_id=table.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        metadata={
            "test": "projection_proof",
            "transaction_id": str(source_transaction.id),
        },
    )
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {
                    "account_id": "acct-1",
                    "name": "Acme",
                    "region": "West",
                }
            ]
        },
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="name",
        property_mappings=[{"property": "region", "column": "region", "type": "string"}],
    )

    add_partition_key(db_session, TABULAR_ONTOLOGY_PARTITION_SPEC, str(mapping.id))
    event_result = dispatch_single_asset(
        db_session,
        "tabular_ontology",
        partition_key=str(mapping.id),
        include_upstream=False,
        metadata={
            CONTEXT_TRIGGER_KIND: PROJECTION_TRIGGER_EVENT,
            CONTEXT_POLICY_ID: "legacy:immediate",
            CONTEXT_POLICY_MODE: "immediate",
        },
    )
    assert event_result.failed == 0
    assert event_result.succeeded == 1
    with branch_worker_scope(db_session):
        _complete_queued_materialization(
            db_session,
            uuid.UUID(event_result.results["tabular_ontology"]["run_id"]),
            session_factory,
            monkeypatch,
        )
    event_state = _graph_state(db_session, project)

    latest_projection = db_session.scalars(
        select(OntologyProjectionRun)
        .where(col(OntologyProjectionRun.project_id) == project.id)
        .order_by(
            col(OntologyProjectionRun.started_at).desc(),
            col(OntologyProjectionRun.id).desc(),
        )
    ).first()
    assert latest_projection is not None
    report = evaluate_projection_run_proof(
        latest_projection,
        projector_registered=latest_projection.projector_id.startswith(
            f"{TABULAR_ENTITY_PROJECTOR_KEY}:"
        ),
        counts={"canonical_entities": 1, "entity_profiles": 1, "proposals": {"proposed": 0}},
    )
    assert latest_projection.trigger_kind == PROJECTION_TRIGGER_EVENT
    assert latest_projection.projector_id == tabular_entity_projector_id(mapping.id)
    assert report.status == PROJECTION_PROOF_STATUS_READY, [
        (check.name, check.status, check.message) for check in report.checks
    ]

    manual_run = run_tabular_mapping_projection(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        trigger_kind=PROJECTION_TRIGGER_MANUAL,
    )
    assert manual_run.status == "completed"
    golden_state = _graph_state(db_session, project)
    assert golden_state == event_state

    scheduled_run = run_tabular_mapping_projection(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        trigger_kind=PROJECTION_TRIGGER_SCHEDULED,
    )
    assert scheduled_run.status == "completed"
    assert _graph_state(db_session, project) == golden_state

    pipeline_run = run_tabular_mapping_projection(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        trigger_kind=PROJECTION_TRIGGER_PIPELINE,
    )
    assert pipeline_run.status == "completed"
    assert _graph_state(db_session, project) == golden_state


@pytest.mark.unit
def test_manual_datatable_projection_fails_asset_boundary_without_a_source_checkpoint() -> None:
    """Reproduces a known symptom: a permanently red asset_boundary.

    ``datatable`` requires a source materialization and plain ``manual`` is
    not one of the exempt triggers, so a run whose source table never
    recorded a checkpoint fails the proof no matter how clean the projection
    itself was. Every other field here is populated.
    """
    run = OntologyProjectionRun(
        project_id=uuid.uuid4(),
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=uuid.uuid4(),
        source_materialization_id=None,
        trigger_kind="manual",
        projector_id=f"{TABULAR_ENTITY_PROJECTOR_KEY}:fixture",
        write_scope=f"{TABULAR_ENTITY_PROJECTOR_KEY}:fixture:entity_type:person",
        status="completed",
    )

    report = evaluate_projection_run_proof(run, projector_registered=True)

    assert "asset_boundary" in report.failed_invariant_names


@pytest.mark.unit
def test_asset_boundary_passes_once_the_source_table_has_a_checkpoint() -> None:
    """The ingest path now records one, so the same run binds its source."""
    run = OntologyProjectionRun(
        project_id=uuid.uuid4(),
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=uuid.uuid4(),
        source_materialization_id=uuid.uuid4(),
        trigger_kind="manual",
        projector_id=f"{TABULAR_ENTITY_PROJECTOR_KEY}:fixture",
        write_scope=f"{TABULAR_ENTITY_PROJECTOR_KEY}:fixture:entity_type:person",
        status="completed",
    )

    report = evaluate_projection_run_proof(run, projector_registered=True)

    assert "asset_boundary" not in report.failed_invariant_names
