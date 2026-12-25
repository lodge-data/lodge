"""A successor must consume the adopted cursor in the actual materialization path."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import select

import backend.modules.ontology.tabular_mapping as service
import backend.modules.ontology.tabular_mapping.materialization.core as core
from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularMaterializationRunCursor,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
    _seed_ontology,
)
from backend.tests.integration.tabular.test_tabular_prepared_retry import (
    committed_project as committed_project,
)
from backend.tests.support.owner_privileges import schema_owner
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]


@pytest.fixture
def pipeline_project(committed_project):
    session, project = committed_project
    project_id, owner_id = project.id, project.owner_id
    try:
        yield session, project
    finally:
        session.rollback()
        session.execute(
            text("DELETE FROM asset_materializations WHERE project_id = :project_id"),
            {"project_id": project_id},
        )
        with schema_owner(session):
            for statement in (
                "DELETE FROM asset_edges WHERE created_by = :owner",
                "DELETE FROM domain_events WHERE actor_id = :owner",
            ):
                session.execute(text(statement), {"owner": owner_id})
        session.commit()


def test_successor_finishes_without_replaying_committed_entities(pipeline_project, monkeypatch):
    session, project = pipeline_project
    _seed_ontology(
        session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["person"]
    )
    rows = [{"identity": str(i), "name": f"Person {i}", "at": "1"} for i in range(3)]
    table = _datatable(
        session,
        project,
        name="Checkpoint pipeline",
        columns=_columns("identity", "name", "at"),
        pk_columns=["identity"],
        row_count=3,
    )
    transaction = DataTableTransaction(
        datatable_id=table.id,
        transaction_type="snapshot",
        parquet_object_key="retry.parquet",
        row_count=3,
        effective_row_count=3,
        committed_at=utcnow(),
        schema_snapshot=[],
        idempotency_key=str(uuid.uuid4()),
    )
    session.add(transaction)
    session.flush()
    table.live_transaction_id = transaction.id
    session.add(table)
    mapping = _mapping(
        session,
        table,
        entity_type="person",
        identity_columns=["identity"],
        name_column="name",
        property_mappings=[],
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "aggregation": "latest_per_identity",
        "latest_recency_column": "at",
    }
    session.add(mapping)
    session.commit()
    monkeypatch.setattr(
        service, "open_row_stream", fake_arrow_open_row_stream_by_table({table.id: rows})
    )
    original_finalize = core.finalize_post_row_outputs

    def fail_after_entities(*args, **kwargs):
        session.commit()
        raise RuntimeError("worker stopped after entity checkpoint")

    monkeypatch.setattr(core, "finalize_post_row_outputs", fail_after_entities)
    with pytest.raises(RuntimeError, match="worker stopped after entity checkpoint"):
        service.materialize_tabular_ontology_mapping(
            session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            phase_checkpoint=session.commit,
        )
    session.rollback()
    prior = session.scalars(
        select(TabularOntologyMaterializationRun).where(
            TabularOntologyMaterializationRun.mapping_id == mapping.id
        )
    ).one()
    cursor = session.get(TabularMaterializationRunCursor, prior.id)
    assert cursor is not None and cursor.rows_committed == 3
    prior.status = "failed"
    prior.lease_token = None
    prior.completed_at = utcnow()
    session.add(prior)
    session.commit()
    monkeypatch.setattr(core, "finalize_post_row_outputs", original_finalize)
    original_rows = core.materialize_rows
    skipped = []

    def check_skip(*args, **kwargs):
        skipped.append(kwargs["skip_rows"])
        return original_rows(*args, **kwargs)

    monkeypatch.setattr(core, "materialize_rows", check_skip)
    completed = service.materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        phase_checkpoint=session.commit,
    )
    session.commit()
    assert completed.id != prior.id
    assert completed.status == "completed", completed.failures
    assert skipped == [3]
    contributions = list(
        session.scalars(
            select(EntityTabularContribution).where(
                EntityTabularContribution.mapping_id == mapping.id
            )
        )
    )
    assert len(contributions) == 3
    assert {item.materialization_run_id for item in contributions} == {prior.id}
