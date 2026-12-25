"""Entity contribution reruns write only when source-derived evidence changes."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.tabular_mapping.materialization.entity_contribution_writes import (
    persist_entity_tabular_contribution_values,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContributionRef,
    contribution_id_for_scope,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    entity_tabular_entity_contribution_value,
)
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping


def test_contribution_id_is_reused_only_in_exact_mapping_and_branch_scope() -> None:
    contribution_id = uuid.uuid4()
    mapping_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    prior = ExistingContributionRef(
        id=contribution_id,
        row_key="game-1",
        entity_id=uuid.uuid4(),
        mapping_id=mapping_id,
        project_branch_id=branch_id,
    )

    assert (
        contribution_id_for_scope(
            prior,
            mapping_id=mapping_id,
            project_branch_id=branch_id,
        )
        == contribution_id
    )
    assert (
        contribution_id_for_scope(
            prior,
            mapping_id=uuid.uuid4(),
            project_branch_id=branch_id,
        )
        != contribution_id
    )
    assert (
        contribution_id_for_scope(
            prior,
            mapping_id=mapping_id,
            project_branch_id=uuid.uuid4(),
        )
        != contribution_id
    )


@pytest.mark.parametrize("has_source_transaction", [False, True])
def test_unchanged_contribution_preserves_tuple_and_changed_evidence_updates_once(
    db_session,
    project: Project,
    has_source_transaction: bool,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="game",
        identity_columns=["game_id"],
    )
    transaction_id = None
    if has_source_transaction:
        transaction = DataTableTransaction(
            datatable_id=table.id,
            transaction_type="snapshot",
            parquet_object_key="delta-evidence.parquet",
            row_count=1,
            effective_row_count=1,
            committed_at=utcnow(),
            schema_snapshot=[],
            idempotency_key="delta-evidence",
        )
        db_session.add(transaction)
        db_session.flush()
        transaction_id = transaction.id
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="game",
        canonical_name="Game 1",
        properties={},
    )
    db_session.add(entity)
    db_session.flush()

    def run_and_envelope():
        run = TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint="schema",
            status="running",
        )
        db_session.add(run)
        db_session.flush()
        _projection, envelope = start_projection_run(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            source_asset_kind=AssetKind.DATATABLE,
            source_asset_id=table.id,
            projector_id=f"tabular_mapping:{mapping.id}",
            write_scope=f"tabular_mapping:{mapping.id}",
        )
        db_session.flush()
        return run, envelope

    first_run, first_envelope = run_and_envelope()
    contribution_id = uuid.uuid4()
    original_value = entity_tabular_entity_contribution_value(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        materialization_run_id=first_run.id,
        entity_id=entity.id,
        source_transaction_id=transaction_id,
        row_key="game-1",
        source_columns={"game_id": "1", "score": 10},
        identity_values={"game_id": "1"},
        projection_envelope=first_envelope,
        output_properties=("score",),
        contribution_id=contribution_id,
    )
    db_session.add(EntityTabularContribution.model_validate(original_value))
    db_session.flush()
    original_location = db_session.execute(
        text("SELECT ctid::text FROM entity_tabular_contributions WHERE id=:id"),
        {"id": contribution_id},
    ).scalar_one()
    original_row = db_session.get(EntityTabularContribution, contribution_id)
    assert original_row is not None
    original_stamps = (
        original_row.created_at,
        original_row.updated_at,
        original_row.materialization_run_id,
        original_row.projection_run_id,
    )

    first_run.status = "completed"
    first_run.completed_at = utcnow()
    db_session.flush()
    second_run, second_envelope = run_and_envelope()
    unchanged_value = entity_tabular_entity_contribution_value(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        materialization_run_id=second_run.id,
        entity_id=entity.id,
        source_transaction_id=transaction_id,
        row_key="game-1",
        source_columns={"game_id": "1", "score": 10},
        identity_values={"game_id": "1"},
        projection_envelope=second_envelope,
        output_properties=("score",),
        contribution_id=contribution_id,
    )
    persist_entity_tabular_contribution_values(db_session, [unchanged_value])
    db_session.flush()
    unchanged_location = db_session.execute(
        text("SELECT ctid::text FROM entity_tabular_contributions WHERE id=:id"),
        {"id": contribution_id},
    ).scalar_one()
    db_session.expire_all()
    unchanged_row = db_session.get(EntityTabularContribution, contribution_id)
    assert unchanged_row is not None
    assert unchanged_location == original_location
    assert (
        unchanged_row.created_at,
        unchanged_row.updated_at,
        unchanged_row.materialization_run_id,
        unchanged_row.projection_run_id,
    ) == original_stamps

    changed_value = {**unchanged_value, "source_columns": {"game_id": "1", "score": 11}}
    persist_entity_tabular_contribution_values(db_session, [changed_value])
    db_session.flush()
    changed_location = db_session.execute(
        text("SELECT ctid::text FROM entity_tabular_contributions WHERE id=:id"),
        {"id": contribution_id},
    ).scalar_one()
    db_session.expire_all()
    changed_row = db_session.get(EntityTabularContribution, contribution_id)
    assert changed_row is not None
    assert changed_location != unchanged_location
    assert changed_row.source_columns["score"] == 11
    assert changed_row.materialization_run_id == second_run.id
    assert changed_row.projection_run_id == second_envelope.run_id

    new_transaction = DataTableTransaction(
        datatable_id=table.id,
        transaction_type="snapshot",
        parquet_object_key="same-values-new-snapshot.parquet",
        row_count=1,
        effective_row_count=1,
        committed_at=utcnow(),
        schema_snapshot=[],
        idempotency_key="same-values-new-snapshot",
    )
    db_session.add(new_transaction)
    second_run.status = "completed"
    second_run.completed_at = utcnow()
    db_session.flush()
    third_run, third_envelope = run_and_envelope()
    refreshed_value = {
        **changed_value,
        "source_transaction_id": new_transaction.id,
        "materialization_run_id": third_run.id,
        "projection_run_id": third_envelope.run_id,
    }
    persist_entity_tabular_contribution_values(db_session, [refreshed_value])
    db_session.flush()
    refreshed_location = db_session.execute(
        text("SELECT ctid::text FROM entity_tabular_contributions WHERE id=:id"),
        {"id": contribution_id},
    ).scalar_one()
    db_session.expire_all()
    refreshed_row = db_session.get(EntityTabularContribution, contribution_id)
    assert refreshed_row is not None
    assert refreshed_location != changed_location
    assert refreshed_row.source_columns == {"game_id": "1", "score": 11}
    assert refreshed_row.source_transaction_id == new_transaction.id
    assert refreshed_row.materialization_run_id == third_run.id
    assert refreshed_row.projection_run_id == third_envelope.run_id
    assert refreshed_row.created_at == original_stamps[0]

    persist_entity_tabular_contribution_values(db_session, [refreshed_value])
    db_session.flush()
    assert db_session.execute(
        text("SELECT ctid::text FROM entity_tabular_contributions WHERE id=:id"),
        {"id": contribution_id},
    ).scalar_one() == refreshed_location
