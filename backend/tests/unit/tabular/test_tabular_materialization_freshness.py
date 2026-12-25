"""Tests for active tabular ontology materialization freshness."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlmodel import Session

import backend.modules.ontology.tabular_mapping.materialization.freshness as freshness
from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import TRANSACTION_TYPE_SNAPSHOT, DataTableTransaction
from backend.modules.ontology.e2e_path_audit import collect_ontology_e2e_path_audit
from backend.modules.ontology.tabular_mapping.common import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization.freshness import (
    plan_project_tabular_materialization_refresh,
    project_active_mapping_materialization_freshness,
    refresh_stale_tabular_materializations,
)
from backend.modules.ontology.tabular_mapping.validation.core import (
    validate_tabular_ontology_mapping,
)

SOURCE_RECOVERY_MODES = ("ontology_provenance_snapshot",)


def test_freshness_marks_active_mapping_stale_when_source_transaction_advances(
    db_session: Session,
    project: Project,
) -> None:
    fixture = _seed_stale_mapping(db_session, project, name="Trial")

    payload = project_active_mapping_materialization_freshness(
        db_session,
        project=project,
    )

    assert payload["active_mappings_scanned"] == 1
    assert payload["stale_mappings"] == 1
    assert payload["fresh_mappings"] == 0
    detail = payload["details"][0]
    assert detail["mapping_id"] == str(fixture["mapping"].id)
    assert detail["materialization_source_transaction_id"] == str(fixture["old_tx"].id)
    assert detail["live_transaction_id"] == str(fixture["live_tx"].id)


@pytest.mark.parametrize("recovery_mode", SOURCE_RECOVERY_MODES)
def test_freshness_treats_exact_source_recovery_as_fresh(
    db_session: Session,
    project: Project,
    recovery_mode: str,
) -> None:
    fixture = _seed_stale_mapping(db_session, project, name="Trial")
    fixture["run"].row_count = fixture["datatable"].row_count
    fixture["mapping"].mapping_config = {
        **fixture["mapping"].mapping_config,
        "_source_recovery": {
            "mode": recovery_mode,
            "old_transaction_id": str(fixture["live_tx"].id),
            "source_transaction_id": str(fixture["old_tx"].id),
            "new_transaction_id": str(fixture["live_tx"].id),
            "row_count": fixture["datatable"].row_count,
        },
    }
    db_session.add(fixture["mapping"])
    db_session.add(fixture["run"])
    db_session.commit()

    payload = project_active_mapping_materialization_freshness(
        db_session,
        project=project,
    )

    assert payload["fresh_mappings"] == 1
    assert payload["stale_mappings"] == 0
    assert payload["details"] == []


def test_e2e_audit_fails_when_active_mapping_materialization_is_stale(
    db_session: Session,
    project: Project,
) -> None:
    _seed_stale_mapping(db_session, project, name="Evidence")

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        sample_size=0,
        limit=5,
    )

    assert payload["gate_status"] == "fail"
    assert any(
        finding["code"] == "active_mapping_materialization_source_stale"
        for finding in payload["findings"]
    )


def test_refresh_plan_orders_target_mappings_before_dependent_relationships(
    db_session: Session,
    project: Project,
) -> None:
    dependent = _seed_stale_mapping(
        db_session,
        project,
        name="Authorship",
        approved_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
    )
    target = _seed_stale_mapping(
        db_session,
        project,
        name="Author",
        approved_at=datetime(2024, 1, 2, tzinfo=timezone.utc),
    )
    dependent_mapping = dependent["mapping"]
    dependent_mapping.mapping_config = {
        **dependent_mapping.mapping_config,
        "relationship_mappings": [
            {
                "relationship_type": "AUTHORED_BY",
                "source_columns": ["author_id"],
                "target_mapping_id": str(target["mapping"].id),
                "target_identity_columns": ["author_id"],
            }
        ],
    }
    db_session.add(dependent_mapping)
    db_session.commit()

    plan = plan_project_tabular_materialization_refresh(db_session, project=project)

    assert plan["target_mapping_ids"] == [
        str(target["mapping"].id),
        str(dependent["mapping"].id),
    ]


def test_refresh_plan_includes_failed_current_source_mapping(
    db_session: Session,
    project: Project,
) -> None:
    fixture = _seed_stale_mapping(db_session, project, name="Fact")
    run = fixture["run"]
    run.status = "failed"
    run.source_transaction_id = fixture["live_tx"].id
    run.failures = [{"error": "failed on current source"}]
    db_session.add(run)
    db_session.commit()

    plan = plan_project_tabular_materialization_refresh(db_session, project=project)

    assert plan["stale_mappings"] == 0
    assert plan["refreshable_mappings"] == 1
    assert plan["details"][0]["status"] == "not_terminal"


def test_a_live_pipeline_keeps_a_mapping_current_but_never_hides_its_failure(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = _seed_stale_mapping(db_session, project, name="Agreement")
    live = {(fixture["mapping"].id, fixture["mapping"].datatable_id)}
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.materialization.freshness_snapshots."
        "_recently_advanced_cursors",
        lambda *_args, **_kwargs: live,
    )

    # A live pipeline window applies the mapping itself: the sweep leaves it.
    plan = plan_project_tabular_materialization_refresh(db_session, project=project)
    assert plan["refreshable_mappings"] == 0

    # Its run failed, and the pipeline's cursor has already moved past that
    # window: only the sweep can retry it now.
    run = fixture["run"]
    run.status = "failed"
    run.failures = [{"error": "canceling statement due to lock timeout"}]
    db_session.add(run)
    db_session.commit()

    plan = plan_project_tabular_materialization_refresh(db_session, project=project)
    assert plan["target_mapping_ids"] == [str(fixture["mapping"].id)]
    assert plan["details"][0]["status"] == "not_terminal"


def test_refresh_plan_includes_completed_run_with_row_errors(
    db_session: Session,
    project: Project,
) -> None:
    fixture = _seed_stale_mapping(db_session, project, name="Fact")
    run = fixture["run"]
    run.status = "completed_with_errors"
    run.source_transaction_id = fixture["live_tx"].id
    run.failed_row_count = 7
    run.failures = [{"error": "identity columns contain blank values"}]
    db_session.add(run)
    db_session.commit()

    freshness_payload = project_active_mapping_materialization_freshness(
        db_session,
        project=project,
    )
    plan = plan_project_tabular_materialization_refresh(db_session, project=project)

    assert freshness_payload["fresh_mappings"] == 0
    assert freshness_payload["row_error_mappings"] == 1
    assert freshness_payload["details"][0]["status"] == "row_errors"
    assert plan["stale_mappings"] == 0
    assert plan["row_error_mappings"] == 1
    assert plan["refreshable_mappings"] == 1
    assert plan["details"][0]["status"] == "row_errors"


def test_refresh_queues_stale_mappings_in_dependency_order(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = _seed_stale_mapping(db_session, project, name="Trial")
    second = _seed_stale_mapping(
        db_session,
        project,
        name="Outcome",
        approved_at=first["mapping"].approved_at + timedelta(seconds=1),
    )
    call_order: list[uuid.UUID] = []
    dispatched: list[str] = []
    real_enqueue = freshness.enqueue_materialization_run

    def recording_enqueue(session: Session, **kwargs: Any) -> TabularOntologyMaterializationRun:
        call_order.append(kwargs["mapping"].id)
        return real_enqueue(session, **kwargs)

    def recording_dispatch(run_id: str) -> None:
        dispatched.append(run_id)
        if len(dispatched) == 1:
            raise RuntimeError("broker temporarily unavailable")

    monkeypatch.setattr(freshness, "enqueue_materialization_run", recording_enqueue)
    monkeypatch.setattr(
        "backend.workers.tabular_materialization.enqueue_tabular_materialization_run",
        recording_dispatch,
    )

    result = refresh_stale_tabular_materializations(
        db_session,
        project=project,
        actor_id=None,
    )

    assert result["status"] == "queued"
    assert result["before"]["stale_mappings"] == 2
    assert result["queued_mappings"] == 2
    assert result["after"]["not_terminal_mappings"] == 2
    assert call_order == [first["mapping"].id, second["mapping"].id]
    assert dispatched == [row["run_id"] for row in result["mappings"]]
    # A refresh keeps the semantics of the output it refreshes (these outputs
    # have no inferred relationships) and lets the certified baseline choose
    # between skip, delta and full instead of forcing a rebuild.
    assert all(
        row["execution_options"]["include_inferred_relationships"] is False
        and row["execution_options"]["trigger_kind"] == "scheduled"
        and "force_rebuild" not in row["execution_options"]
        for row in result["mappings"]
    )


def test_refresh_repairs_row_fact_identity_with_source_row_id(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = _seed_stale_mapping(
        db_session,
        project,
        name="Derived Evidence",
        entity_type="derived_evidence_record",
        include_row_id=True,
    )
    fixture["mapping"].mapping_config = {
        **fixture["mapping"].mapping_config,
        "identity_resolution": {
            "composite_keys": [
                {
                    "name": "wide_source_identity",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "source_asset_id"},
                        {"kind": "property", "path": ["_tabular", "identity", "id"]},
                        {"kind": "property", "path": ["source_property_1"]},
                        {"kind": "property", "path": ["source_property_2"]},
                        {"kind": "property", "path": ["source_property_3"]},
                        {"kind": "property", "path": ["source_property_4"]},
                        {"kind": "property", "path": ["source_property_5"]},
                        {"kind": "property", "path": ["source_property_6"]},
                    ],
                }
            ]
        },
    }
    fixture["run"].status = "failed"
    fixture["run"].failed_row_count = 1
    fixture["run"].failures = [
        {
            "error": (
                "row_per_entity mappings for row/fact entity types require identity_columns "
                "that uniquely determine the projected row payload."
            )
        }
    ]
    db_session.add(fixture["mapping"])
    db_session.add(fixture["run"])
    db_session.commit()
    monkeypatch.setattr(
        "backend.workers.tabular_materialization.enqueue_tabular_materialization_run",
        lambda _run_id: None,
    )

    result = refresh_stale_tabular_materializations(
        db_session,
        project=project,
        actor_id=None,
    )
    db_session.refresh(fixture["mapping"])

    assert result["status"] == "queued"
    assert result["mappings"][0]["auto_repair"]["added_identity_column"] == INTERNAL_ROW_ID_COLUMN
    assert fixture["mapping"].mapping_config["identity_columns"] == [
        "id",
        INTERNAL_ROW_ID_COLUMN,
    ]
    assert "composite_keys" not in fixture["mapping"].mapping_config["identity_resolution"]
    assert (
        fixture["mapping"].mapping_config["identity_resolution"]["composite_from_identity_columns"]
        is True
    )
    assert result["after"]["not_terminal_mappings"] == 1


def test_validation_allows_source_row_id_for_identity_only(
    db_session: Session,
    project: Project,
) -> None:
    fixture = _seed_stale_mapping(
        db_session,
        project,
        name="Derived Evidence",
        entity_type="derived_evidence_record",
        include_row_id=True,
    )
    mapping = fixture["mapping"]
    datatable = fixture["datatable"]
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="derived_evidence_record",
            display_name="Derived Evidence Record",
            properties=[],
        )
    )
    db_session.commit()
    mapping.mapping_config = {
        **mapping.mapping_config,
        "identity_columns": ["id", INTERNAL_ROW_ID_COLUMN],
        "schema_fingerprint": schema_fingerprint(datatable),
    }

    validation = validate_tabular_ontology_mapping(
        db_session,
        datatable=datatable,
        tenant_id=project.tenant_id,
        mapping_config=mapping.mapping_config,
        allow_stale_schema=False,
    )

    assert validation.identity_columns == ["id", INTERNAL_ROW_ID_COLUMN]


def _seed_stale_mapping(
    session: Session,
    project: Project,
    *,
    name: str,
    entity_type: str | None = None,
    include_row_id: bool = False,
    approved_at: datetime | None = None,
) -> dict[str, Any]:
    columns = [{"name": "id", "type": "TEXT"}]
    if include_row_id:
        columns.append({"name": INTERNAL_ROW_ID_COLUMN, "type": "TEXT"})
    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"{name} Source",
        pg_table_name=f"data_{uuid.uuid4().hex[:16]}",
        columns=columns,
        row_count=7,
        source_filename=f"{name}.csv",
    )
    session.add(datatable)
    session.flush()
    old_tx = _transaction(session, project, datatable, row_count=5)
    live_tx = _transaction(session, project, datatable, row_count=7)
    datatable.live_transaction_id = live_tx.id
    session.add(datatable)
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        version=1,
        status="active",
        name=name,
        schema_fingerprint="schema-v1",
        mapping_config={
            "entity_type": entity_type or name.lower(),
            "identity_columns": ["id"],
            "aggregation": "row_per_entity",
        },
        approved_at=approved_at or datetime.now(timezone.utc),
    )
    session.add(mapping)
    session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        mapping_id=mapping.id,
        source_transaction_id=old_tx.id,
        schema_fingerprint="schema-v1",
        status="completed",
        row_count=5,
        entity_count=5,
        relationship_count=0,
        failed_row_count=0,
        completed_at=datetime.now(timezone.utc),
        failures=[],
    )
    session.add(run)
    session.commit()
    return {
        "datatable": datatable,
        "mapping": mapping,
        "old_tx": old_tx,
        "live_tx": live_tx,
        "run": run,
    }


def _transaction(
    session: Session,
    project: Project,
    datatable: DataTable,
    *,
    row_count: int,
) -> DataTableTransaction:
    tx = DataTableTransaction(
        tenant_id=project.tenant_id,
        datatable_id=datatable.id,
        transaction_type=TRANSACTION_TYPE_SNAPSHOT,
        parquet_object_key=f"tables/{datatable.id}/{uuid.uuid4()}.parquet",
        row_count=row_count,
        committed_at=datetime.now(timezone.utc),
        schema_snapshot=datatable.columns,
        idempotency_key=uuid.uuid4().hex,
    )
    session.add(tx)
    session.flush()
    return tx


def test_a_run_that_failed_on_the_current_source_is_retried_with_a_doubling_wait(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every tick used to re-queue a mapping that fails the same way each time.
    The first retry waits 15 minutes after the failure, the next 30, then 60;
    a run that has not waited long enough is reported as backoff, not queued."""
    fixture = _seed_stale_mapping(db_session, project, name="Fact")
    run = fixture["run"]
    run.status = "failed"
    run.source_transaction_id = fixture["live_tx"].id
    run.error = "relationship_mappings[0].target_mapping_id is not active."
    run.created_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    db_session.add(run)
    db_session.commit()
    dispatched: list[str] = []
    monkeypatch.setattr(
        "backend.workers.tabular_materialization.enqueue_tabular_materialization_run",
        lambda run_id: dispatched.append(run_id),
    )

    held = refresh_stale_tabular_materializations(db_session, project=project, actor_id=None)
    assert held["queued_mappings"] == 0
    assert held["backoff_mappings"] == 1
    assert held["mappings"][0]["status"] == "backoff"
    assert held["mappings"][0]["consecutive_failures"] == 1
    assert dispatched == []

    run.created_at = datetime.now(timezone.utc) - timedelta(minutes=16)
    db_session.add(run)
    db_session.commit()
    retried = refresh_stale_tabular_materializations(db_session, project=project, actor_id=None)
    assert retried["queued_mappings"] == 1
    assert len(dispatched) == 1

    # A second failure on the same source doubles the wait to thirty minutes.
    second = db_session.get(TabularOntologyMaterializationRun, uuid.UUID(dispatched[0]))
    assert second is not None
    second.status = "failed"
    second.error = run.error
    second.created_at = datetime.now(timezone.utc) - timedelta(minutes=20)
    db_session.add(second)
    db_session.commit()
    streak, due_at = freshness.failed_retry_due_at(
        db_session, mapping_id=fixture["mapping"].id, source_transaction_id=fixture["live_tx"].id
    )
    assert streak == 2
    assert due_at is not None and due_at > datetime.now(timezone.utc)
    again = refresh_stale_tabular_materializations(db_session, project=project, actor_id=None)
    assert again["backoff_mappings"] == 1 and again["mappings"][0]["consecutive_failures"] == 2


def test_a_contract_failure_recorded_as_one_failure_still_waits(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runner records a contract error as one failure entry, which read as
    a row error to repair: a mapping whose relationship points at a deleted
    target mapping was re-queued every sweep. With
    nothing repaired, it waits like any other repeated failure."""
    fixture = _seed_stale_mapping(db_session, project, name="Fact")
    run = fixture["run"]
    run.status = "failed"
    run.source_transaction_id = fixture["live_tx"].id
    run.error = "relationship_mappings[0].target_mapping_id is not active."
    run.failures = [{"error": run.error}]
    run.failed_row_count = 1
    run.created_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    db_session.add(run)
    db_session.commit()
    dispatched: list[str] = []
    monkeypatch.setattr(
        "backend.workers.tabular_materialization.enqueue_tabular_materialization_run",
        lambda run_id: dispatched.append(run_id),
    )

    held = refresh_stale_tabular_materializations(db_session, project=project, actor_id=None)

    assert held["queued_mappings"] == 0
    assert held["backoff_mappings"] == 1
    assert held["mappings"][0]["status"] == "backoff"
    assert dispatched == []


def test_every_freshness_entry_point_restores_the_tenant_scope_it_found(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The scheduled sweep walks every tenant's projects in one process and
    the worker retries failed runs of any tenant: a stamp left behind misfiles
    the next unit of work (every feed sync was refused for hours). Each entry
    point scopes itself and leaves the context exactly as it found it."""
    from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
    from backend.modules.ontology.tabular_mapping.materialization.automatic_repair import (
        enqueue_repaired_materialization_retry,
    )
    from backend.modules.ontology.tabular_mapping.materialization.freshness import (
        plan_project_tabular_materialization_refresh,
        project_active_mapping_materialization_freshness,
    )

    fixture = _seed_stale_mapping(db_session, project, name="Fact")
    monkeypatch.setattr(
        "backend.workers.tabular_materialization.enqueue_tabular_materialization_run",
        lambda run_id: None,
    )
    assert get_tenant_id() is None
    project_active_mapping_materialization_freshness(db_session, project=project)
    assert get_tenant_id() is None
    plan_project_tabular_materialization_refresh(db_session, project=project)
    assert get_tenant_id() is None
    refresh_stale_tabular_materializations(db_session, project=project, actor_id=None)
    assert get_tenant_id() is None

    run = fixture["run"]
    run.status = "failed"
    run.source_transaction_id = fixture["live_tx"].id
    run.created_at = datetime.now(timezone.utc) - timedelta(hours=2)
    db_session.add(run)
    db_session.commit()
    enqueue_repaired_materialization_retry(db_session, failed_run_id=run.id)
    assert get_tenant_id() is None

    # Inside another tenant's scope the work runs as its own tenant and the
    # outer scope comes back untouched. The project is loaded first: row
    # security hides it from the other tenant, as it hides every tenant's rows
    # from the others.
    db_session.refresh(project)
    other = uuid.uuid4()
    with tenant_scope(other):
        plan_project_tabular_materialization_refresh(db_session, project=project)
        assert get_tenant_id() == other
