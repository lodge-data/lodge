"""Actual row-agent entry points retain snapshot and execution ownership."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from sqlmodel import select

from backend.core.ontology.tabular.commit import CommitTabularEntityTool
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.transactions import commit_snapshot
from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.modules.asset_graph.assets import tabular_agent_entities as asset
from backend.modules.asset_graph.assets.tabular_agent_entities_control import RowAgentExecution
from backend.modules.asset_graph.runtime.deadline import GraphExecutionCancelled
from backend.modules.asset_graph.runtime.runner import RunContext
from backend.modules.object_storage.local import LocalFilesystemBackend


@pytest.fixture
def source(db_session, project, monkeypatch, tmp_path):
    monkeypatch.setattr("backend.config.settings.new_table_storage_format", "native")
    store = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", lambda: store)
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Contacts",
        df=pd.DataFrame([{"id": 1, "label": "Original"}]),
        source_filename="contacts.csv",
    )
    table.pk_columns = ["id"]
    db_session.add(table)
    db_session.commit()
    return table


def _execution(session, table, factory):
    now = datetime.now(timezone.utc)
    row = AssetGraphExecution(
        tenant_id=table.tenant_id,
        asset_key="tabular_agent_entities",
        partition_key=str(table.id),
        dedupe_key=str(uuid.uuid4()),
        status="running",
        attempts=1,
        last_started_at=now,
    )
    session.add(row)
    session.commit()
    context = RunContext(
        session=session,
        upstream={},
        now=now,
        partition_key=str(table.id),
        metadata={"asset_graph_execution_id": str(row.id)},
    )
    return row, context, RowAgentExecution.capture(context, table, factory)


def test_real_reader_keeps_transaction_and_identity_after_source_advances(
    db_session,
    source,
    session_factory,
    monkeypatch,
):
    old_tx = source.live_transaction_id
    captured = {}
    original = asset.read_rows

    def concurrent(session, table, **kwargs):
        from backend.modules.assets import AssetKind
        from backend.modules.lineage import record_materialization

        commit_snapshot(
            db_session,
            datatable_id=source.id,
            df=pd.DataFrame([{"id": 2, "label": "Newer"}]),
            schema_snapshot=source.columns,
            idempotency_key=str(uuid.uuid4()),
        )
        source.pk_columns = ["label"]
        db_session.add(source)
        newer_materialization = record_materialization(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=source.id,
            tenant_id=source.tenant_id,
            project_id=source.project_id,
            metadata={"transaction_id": str(source.live_transaction_id)},
        )
        captured["newer_materialization_id"] = newer_materialization.id
        db_session.commit()
        return original(session, table, **kwargs)

    async def resolve(**kwargs):
        captured.update(kwargs)
        shaped = kwargs["rows"][0]
        tool = CommitTabularEntityTool(
            session_factory,
            source.project_id,
            source.id,
            source.tenant_id,
            row_locators={shaped["row_key"]: shaped["locator"]},
            execution=kwargs["execution"],
            parent_projection_run_id=kwargs["parent_projection_run_id"],
        )
        result = tool._execute_sync(
            {
                "action": "create",
                "row_key": shaped["row_key"],
                "name": "Original",
                "type": "person",
            }
        )
        return {
            "failed_batches": [],
            "created": 1,
            "contribution_keys": [result["contribution_key"]],
        }

    monkeypatch.setattr(asset, "read_rows", concurrent)
    monkeypatch.setattr(asset, "_resolve_fn", resolve)
    monkeypatch.setattr(asset, "_session_factory_override", session_factory)
    row, context, _control = _execution(db_session, source, session_factory)
    result = asset.materialize_tabular_agent_entities(context=context)
    proof = db_session.get(OntologyProjectionRun, uuid.UUID(result["projection_run_id"]))
    assert proof.metadata_json["source_transaction_id"] == str(old_tx)
    assert proof.metadata_json["asset_graph_execution_id"] == str(row.id)
    assert proof.metadata_json["asset_graph_execution_attempt"] == 1
    assert captured["rows"][0]["identity"] == {"id": 1}
    assert captured["rows"][0]["locator"]["transaction_id"] == str(old_tx)
    assert "Original" in captured["rows"][0]["content"]
    assert "Newer" not in captured["rows"][0]["content"]
    assert source.live_transaction_id != old_tx
    children = db_session.exec(
        select(OntologyProjectionRun).where(
            OntologyProjectionRun.source_asset_id == source.id,
            OntologyProjectionRun.id != proof.id,
        )
    ).all()
    assert len(children) == 1
    assert children[0].source_materialization_id == proof.source_materialization_id
    assert children[0].source_materialization_id != captured["newer_materialization_id"]
    assert children[0].metadata_json["parent_projection_run_id"] == str(proof.id)


@pytest.mark.parametrize("change", ["cancel", "attempt", "started", "partition", "asset"])
def test_commit_tool_rejects_cancelled_or_repurposed_execution(
    db_session,
    source,
    session_factory,
    change,
):
    row, _context, control = _execution(db_session, source, session_factory)
    if change == "cancel":
        row.cancel_requested_at = datetime.now(timezone.utc)
    elif change == "attempt":
        row.attempts += 1
    elif change == "started":
        row.last_started_at += timedelta(seconds=1)
    elif change == "partition":
        row.partition_key = str(uuid.uuid4())
    else:
        row.asset_key = "another_asset"
    db_session.add(row)
    db_session.commit()
    shaped = asset._rows_for_agent(source, [{"id": 1, "label": "Original"}])[0]
    tool = CommitTabularEntityTool(
        session_factory,
        source.project_id,
        source.id,
        source.tenant_id,
        row_locators={shaped["row_key"]: shaped["locator"]},
        execution=control,
    )
    with pytest.raises(GraphExecutionCancelled):
        tool._execute_sync(
            {
                "action": "create",
                "row_key": shaped["row_key"],
                "name": "Original",
                "type": "person",
            }
        )
    assert not db_session.exec(select(Entity).where(Entity.project_id == source.project_id)).all()


def test_cancellation_after_resolver_prevents_cleanup_and_terminal_success(
    db_session,
    source,
    session_factory,
    monkeypatch,
):
    row, context, _control = _execution(db_session, source, session_factory)

    async def resolve(**_kwargs):
        row.cancel_requested_at = datetime.now(timezone.utc)
        db_session.add(row)
        db_session.commit()
        return {"failed_batches": [], "contribution_keys": []}

    def forbidden(*_args, **_kwargs):
        pytest.fail("Cancellation must prevent stale-output cleanup")

    monkeypatch.setattr(asset, "_resolve_fn", resolve)
    monkeypatch.setattr(asset, "_session_factory_override", session_factory)
    monkeypatch.setattr(asset, "_cleanup_stale_row_agent_contributions", forbidden)
    with pytest.raises(GraphExecutionCancelled):
        asset.materialize_tabular_agent_entities(context=context)
    proofs = db_session.exec(
        select(OntologyProjectionRun).where(
            OntologyProjectionRun.source_asset_id == source.id,
        )
    ).all()
    assert len(proofs) == 1
    assert proofs[0].status == "failed"


def test_commit_checks_cancellation_again_after_writes_before_commit(
    db_session,
    source,
    session_factory,
    monkeypatch,
):
    from backend.core.ontology.tabular import commit

    row, _context, control = _execution(db_session, source, session_factory)
    shaped = asset._rows_for_agent(source, [{"id": 1, "label": "Original"}])[0]
    writes_seen = []

    def cancel_before_commit(session, **_kwargs):
        writes_seen.extend(
            session.exec(
                select(Entity).where(
                    Entity.project_id == source.project_id,
                )
            ).all()
        )
        row.cancel_requested_at = datetime.now(timezone.utc)
        session.add(row)
        session.flush()

    monkeypatch.setattr(commit, "_emit_tabular_agent_entity_lineage", cancel_before_commit)
    tool = CommitTabularEntityTool(
        session_factory,
        source.project_id,
        source.id,
        source.tenant_id,
        row_locators={shaped["row_key"]: shaped["locator"]},
        execution=control,
    )
    with pytest.raises(GraphExecutionCancelled):
        tool._execute_sync(
            {
                "action": "create",
                "row_key": shaped["row_key"],
                "name": "Original",
                "type": "person",
            }
        )
    assert writes_seen
    # Production's owned Session context rolls this transaction back on error.
    # The shared test factory deliberately does not close its fixture session.
    db_session.rollback()
    assert not db_session.exec(select(Entity).where(Entity.project_id == source.project_id)).all()


def test_failed_batch_does_not_remove_prior_source_evidence(
    db_session,
    source,
    session_factory,
    monkeypatch,
):
    async def resolve(**_kwargs):
        return {
            "failed_batches": [{"batch": 1, "error": "model failed"}],
            "contribution_keys": ["partial-output"],
        }

    def forbidden(*_args, **_kwargs):
        pytest.fail("A partial extraction cannot certify stale contribution removal")

    monkeypatch.setattr(asset, "_resolve_fn", resolve)
    monkeypatch.setattr(asset, "_session_factory_override", session_factory)
    monkeypatch.setattr(asset, "_cleanup_stale_row_agent_contributions", forbidden)
    _row, context, _control = _execution(db_session, source, session_factory)
    result = asset.materialize_tabular_agent_entities(context=context)
    proof = db_session.get(OntologyProjectionRun, uuid.UUID(result["projection_run_id"]))
    assert proof.status == "completed_with_errors"


@pytest.mark.parametrize(
    ("summary_values", "expected"),
    [
        ({"enabled_relationship_types": 1, "model_failures": 1}, "completed_with_errors"),
        (
            {"enabled_relationship_types": 1, "skipped_reason": "No active inference model"},
            "failed",
        ),
        ({"enabled_relationship_types": 1, "needs_review": 1}, "blocked"),
        ({"enabled_relationship_types": 0, "skipped_reason": "No configured types"}, "completed"),
    ],
)
def test_wrapper_cannot_certify_incomplete_relationship_inference(
    db_session,
    source,
    session_factory,
    monkeypatch,
    summary_values,
    expected,
):
    from types import SimpleNamespace

    from backend.modules.asset_graph.assets import tabular_agent_entities_projection as projection
    from backend.modules.ontology.inferred_relationships.contracts import (
        InferredRelationshipProjectionSummary,
    )

    contract = SimpleNamespace(
        mode="entities_and_relationships",
        to_dict=lambda: {"mode": "entities_and_relationships"},
    )

    async def resolve(**_kwargs):
        return {"failed_batches": [], "contribution_keys": []}

    monkeypatch.setattr(asset, "compile_ontology_contract", lambda *args, **kwargs: contract)
    monkeypatch.setattr(asset, "_resolve_fn", resolve)
    monkeypatch.setattr(asset, "_session_factory_override", session_factory)
    monkeypatch.setattr(
        projection,
        "run_inferred_relationship_projection_stage",
        lambda *args, **kwargs: InferredRelationshipProjectionSummary(**summary_values),
    )
    _row, context, _control = _execution(db_session, source, session_factory)
    result = asset.materialize_tabular_agent_entities(context=context)
    proof = db_session.get(OntologyProjectionRun, uuid.UUID(result["projection_run_id"]))
    assert proof.status == expected
