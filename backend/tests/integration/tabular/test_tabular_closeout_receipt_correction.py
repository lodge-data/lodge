"""Corrections append canonical evidence without replaying materialization."""

import copy
import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session, select

from backend.models.assets.edges import EmitterEnvelope
from backend.models.assets.materializations import AssetMaterialization
from backend.models.base import utcnow
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.tabular_mapping.materialization.completion_events import (
    _record_materialization_outputs,
)
from backend.modules.ontology.tabular_mapping.materialization.receipt_correction import (
    CORRECTION_VERB,
    COUNTERS,
    correct_closeout_receipt,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import _datatable, _mapping


def _project_receipts(session: Session, project) -> list[AssetMaterialization]:
    return session.exec(
        select(AssetMaterialization).where(AssetMaterialization.project_id == project.id)
    ).all()


def _project_events(session: Session, project) -> list[DomainEvent]:
    return session.exec(select(DomainEvent).where(DomainEvent.project_id == project.id)).all()


def _evidence(session, project, *, failures=0, old_count=0):
    table = _datatable(session, project, name="Receipt correction", columns=[], row_count=20)
    mapping = _mapping(
        session, table, entity_type="account", identity_columns=["id"], name_column=None
    )
    tx = DataTableTransaction(
        datatable_id=table.id,
        tenant_id=project.tenant_id,
        transaction_type="snapshot",
        parquet_object_key="test.parquet",
        row_count=20,
        committed_at=utcnow(),
        idempotency_key=str(uuid.uuid4()),
    )
    session.add(tx)
    session.flush()
    table.live_transaction_id = tx.id
    run = TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        source_transaction_id=tx.id,
        status="completed_with_errors" if failures else "completed",
        completed_at=utcnow(),
        row_count=20,
        entity_count=18,
        relationship_count=36,
        failed_row_count=failures,
    )
    session.add(run)
    session.flush()
    projection = OntologyProjectionRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind="datatable",
        source_asset_id=table.id,
        projector_id=f"tabular_entity_projector:{mapping.id}",
        write_scope="test",
        status="completed",
        completed_at=utcnow(),
        entity_count=7,
        relationship_count=0,
        metadata_json={
            "tabular_materialization_run_id": str(run.id),
            "tabular_materialization_run_status": run.status,
        },
    )
    session.add(projection)
    session.flush()
    receipt = _record_materialization_outputs(
        session,
        run=run,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        projection_run=projection,
        materialization_context={},
        lineage_emitter=EmitterEnvelope(),
        row_count=20,
        entity_count=18,
        relationship_count=36,
        failure_count=failures,
        materialization_status=run.status,
    )
    event = session.exec(
        select(DomainEvent).where(
            DomainEvent.verb == "ontology.tabular.materialized", DomainEvent.asset_id == table.id
        )
    ).one()
    receipt.metadata_json = {**receipt.metadata_json, **dict.fromkeys(COUNTERS, old_count)}
    projection.metadata_json = {
        **projection.metadata_json,
        "output_materialization_id": str(receipt.id),
    }
    session.commit()
    args = dict(
        run_id=run.id,
        receipt_id=receipt.id,
        event_id=event.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        reason="Reconcile stale receipt against immutable completion evidence",
    )
    return args, run, receipt, event, projection, mapping, table


@pytest.mark.parametrize("failures,old_count", [(0, 0), (2, 7)])
def test_append_correction_preserves_original_evidence_and_is_idempotent(
    db_session, project, failures, old_count
):
    args, run, receipt, event, projection, _, _ = _evidence(
        db_session, project, failures=failures, old_count=old_count
    )
    for row in (run, receipt, event, projection):
        db_session.refresh(row)
    old = [copy.deepcopy(row.model_dump()) for row in (run, receipt, event, projection)]
    assert correct_closeout_receipt(db_session, **args)["status"] == "correction_required"
    assert len(_project_receipts(db_session, project)) == 1
    result = correct_closeout_receipt(db_session, **args, apply=True)
    db_session.commit()
    assert result["status"] == "corrected"
    replacement = db_session.get(AssetMaterialization, uuid.UUID(result["corrected_receipt_id"]))
    assert {k: replacement.metadata_json[k] for k in COUNTERS} == {
        k: getattr(run, k) for k in COUNTERS
    }
    assert replacement.metadata_json["receipt_correction"]["original_receipt_id"] == str(receipt.id)
    assert "provenance_envelope" in replacement.metadata_json
    for row, original in zip((run, receipt, event, projection), old, strict=True):
        db_session.refresh(row)
        assert row.model_dump() == original
    audit = db_session.get(DomainEvent, uuid.UUID(result["audit_event_id"]))
    assert audit.verb == CORRECTION_VERB
    assert audit.payload["corrected_receipt_id"] == str(replacement.id)
    assert [
        e.verb for e in _project_events(db_session, project)
    ].count("ontology.tabular.materialized") == 1
    assert correct_closeout_receipt(db_session, **args, apply=True)["status"] == "already_corrected"
    assert len(_project_receipts(db_session, project)) == 2
    assert len(_project_events(db_session, project)) == 2


@pytest.mark.parametrize(
    "bad",
    [
        "tenant",
        "project",
        "event_count",
        "receipt_pin",
        "projection_pin",
        "projection_status",
        "mapping_updated",
        "source",
        "mapping",
        "running",
    ],
)
def test_correction_rejects_mismatched_evidence_without_appending(db_session, project, bad):
    args, run, receipt, event, projection, mapping, table = _evidence(db_session, project)
    if bad in {"tenant", "project"}:
        args[f"{bad}_id"] = uuid.uuid4()
    elif bad == "event_count":
        event.payload = {**event.payload, "row_count": 21}
    elif bad == "receipt_pin":
        receipt.metadata_json = {**receipt.metadata_json, "transaction_id": str(uuid.uuid4())}
    elif bad == "projection_pin":
        projection.metadata_json = {
            **projection.metadata_json,
            "output_materialization_id": str(uuid.uuid4()),
        }
    elif bad == "projection_status":
        projection.status = "running"
    elif bad == "mapping_updated":
        mapping.updated_at = run.completed_at + timedelta(seconds=1)
    elif bad == "source":
        table.live_transaction_id = None
    elif bad == "mapping":
        mapping.version += 1
    else:
        run.status = "running"
    db_session.flush()
    with pytest.raises(ValueError):
        correct_closeout_receipt(db_session, **args, apply=True)
    assert len(_project_receipts(db_session, project)) == 1
    assert len(_project_events(db_session, project)) == 1


def test_correction_is_atomic_with_callers_transaction(db_session, project):
    args, *_ = _evidence(db_session, project)
    assert correct_closeout_receipt(db_session, **args, apply=True)["status"] == "corrected"
    db_session.rollback()
    assert len(_project_receipts(db_session, project)) == 1
    assert len(_project_events(db_session, project)) == 1


@pytest.mark.parametrize("tenant_null", [False, True])
def test_correction_keeps_branch_and_nullable_tenant_scope(db_session, project, tenant_null):
    from backend.core.ontology.branch_scope import project_branch_scope
    from backend.models.project_branches import ProjectBranch

    if tenant_null:
        project.tenant_id = None
        db_session.commit()
    branch = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="receipt-branch"
    )
    sibling = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="sibling-branch"
    )
    db_session.add_all([branch, sibling])
    db_session.commit()
    with project_branch_scope(branch.id):
        args, run, receipt, event, projection, mapping, table = _evidence(db_session, project)
        # Fixtures explicitly inherit the active branch through canonical writes.
        assert receipt.project_branch_id == branch.id
        result = correct_closeout_receipt(db_session, **args, apply=True)
        replacement = db_session.get(
            AssetMaterialization, uuid.UUID(result["corrected_receipt_id"])
        )
        assert replacement.tenant_id == project.tenant_id
        assert replacement.project_branch_id == branch.id
        db_session.commit()
        payload = copy.deepcopy(event.payload)
        table_id = table.id
    with project_branch_scope(sibling.id):
        sibling_event = DomainEvent(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=sibling.id,
            verb="ontology.tabular.materialized",
            asset_kind="datatable",
            asset_id=table_id,
            payload=payload,
        )
        db_session.add(sibling_event)
        db_session.commit()
        sibling_event_id = sibling_event.id
    # Operator CLI begins in Main; it must resolve and enter the run branch.
    assert correct_closeout_receipt(db_session, **args, apply=True)["status"] == "already_corrected"
    args["event_id"] = sibling_event_id
    with pytest.raises(ValueError, match="scope"):
        correct_closeout_receipt(db_session, **args, apply=True)


def test_newer_run_prevents_stale_receipt_becoming_latest(db_session, project):
    from datetime import timedelta

    args, run, *_ = _evidence(db_session, project)
    newer = TabularOntologyMaterializationRun(
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        datatable_id=run.datatable_id,
        mapping_id=run.mapping_id,
        schema_fingerprint=run.schema_fingerprint,
        status="pending",
        created_at=run.created_at + timedelta(seconds=1),
    )
    db_session.add(newer)
    db_session.flush()
    with pytest.raises(ValueError, match="superseded"):
        correct_closeout_receipt(db_session, **args, apply=True)


def test_already_consistent_receipt_does_not_append(db_session, project):
    args, run, receipt, *_ = _evidence(db_session, project)
    receipt.metadata_json = {**receipt.metadata_json, **{k: getattr(run, k) for k in COUNTERS}}
    db_session.flush()
    assert (
        correct_closeout_receipt(db_session, **args, apply=True)["status"] == "already_consistent"
    )
    assert len(_project_receipts(db_session, project)) == 1


def test_correction_obeys_materialization_admission_lock(db_session, project, engine):
    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    args, _, _, _, _, mapping, _ = _evidence(db_session, project)
    key = f"tabular-materialization:mapping:{mapping.id}"
    with Session(engine) as admission:
        admission.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), {"key": key}
        )
        db_session.execute(text("SET LOCAL lock_timeout='100ms'"))
        with pytest.raises(OperationalError, match="lock timeout"):
            correct_closeout_receipt(db_session, **args, apply=True)
        db_session.rollback()
        admission.rollback()
    assert correct_closeout_receipt(db_session, **args, apply=True)["status"] == "corrected"
