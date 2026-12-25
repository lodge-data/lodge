"""Durability contract for detached tabular typed-property indexing."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping.materialization.postprocessing as postprocessing
import backend.modules.ontology.tabular_mapping.property_index_runs as index_runs
import backend.workers.runtime as worker_runtime
import backend.workers.tabular_property_index as property_index_worker
from backend.core.runtime import Claimed, Refused, claim_run, sweep_run_kind
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.modules.ontology.tabular_mapping.property_index_runs import (
    PROPERTY_INDEX_RUN_KIND,
    property_index_entity_page,
    request_property_index_cancellation,
    schedule_property_index_run,
)
from backend.workers.tabular_property_index import execute_property_index_run

pytestmark = pytest.mark.integration


def test_property_index_actor_is_owned_by_the_isolated_materialization_queue() -> None:
    assert property_index_worker.run_tabular_property_index_actor.queue_name == (
        "tabular_materialization"
    )


_PROPS = {"label": "value", "score": "12.5", "tier": "Gold ", "untyped": "x"}


def _definitions(session: Session, project: Project) -> None:
    for name, value_type, extra in (
        ("label", "string", {}),
        ("score", "number", {}),
        ("tier", "enum", {"enum_values": ["gold"], "value_aliases": {"Gold": "gold"}}),
    ):
        session.add(
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                value_type=value_type,
                **extra,
            )
        )
    session.commit()


def _typed_rows(session: Session, entity_id: uuid.UUID) -> dict[str, tuple[Any, ...]]:
    return {
        row.property_name: (
            row.value_type,
            row.raw_text,
            row.value_text,
            row.value_number,
            row.value_boolean,
            row.value_date,
            row.parse_status,
        )
        for row in session.scalars(
            select(OntologyPropertyValue).where(col(OntologyPropertyValue.entity_id) == entity_id)
        )
    }


class _Lease:
    def __init__(self) -> None:
        self.checks = 0

    def check(self) -> None:
        self.checks += 1

    def prepare_terminalization(self) -> None:
        return None


def _spy_lanes(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[uuid.UUID]]:
    """Record which lane each entity id takes while still running the real sync."""

    seen: dict[str, list[uuid.UUID]] = {"new": [], "existing": []}
    real_new = postprocessing.sync_property_values_for_new_entity_ids
    real_existing = postprocessing.sync_property_values_for_entity_ids

    def _new(session: Session, **kwargs: Any) -> int:
        seen["new"].extend(kwargs["entity_ids"])
        return real_new(session, **kwargs)

    def _existing(session: Session, **kwargs: Any) -> int:
        seen["existing"].extend(kwargs["entity_ids"])
        return real_existing(session, **kwargs)

    monkeypatch.setattr(postprocessing, "sync_property_values_for_new_entity_ids", _new)
    monkeypatch.setattr(postprocessing, "sync_property_values_for_entity_ids", _existing)
    return seen


def _graph_run(
    session: Session,
    project: Project,
    *,
    entity_count: int = 0,
    properties: dict[str, Any] | None = None,
    existing_count: int = 0,
) -> tuple[TabularOntologyMaterializationRun, list[Entity]]:
    """Build a graph run whose first ``existing_count`` entities predate it."""
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Property index source",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "id", "type": "TEXT"}],
        row_count=entity_count,
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Property index mapping",
        schema_fingerprint="property-index-fixture",
        mapping_config={"entity_type": "fixture", "identity_columns": ["id"]},
    )
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="completed",
    )
    projection = OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=table.id,
        projector_id="fixture",
        write_scope="fixture",
        status="completed",
        metadata_json={"tabular_materialization_run_id": str(run.id)},
    )
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="fixture",
            canonical_name=f"Entity {number}",
            properties=dict(properties) if properties is not None else {"label": f"value-{number}"},
            projection_run_id=projection.id,
            created_at=(
                run.created_at - timedelta(seconds=1)
                if number < existing_count
                else run.created_at + timedelta(seconds=1)
            ),
        )
        for number in range(entity_count)
    ]
    session.add_all([table, mapping, run, projection])
    session.flush()
    session.add_all(entities)
    session.flush()
    session.add_all(
        [
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                entity_id=entity.id,
                row_key=f"row-{number}",
            )
            for number, entity in enumerate(entities)
        ]
    )
    session.commit()
    return run, entities


def test_scheduling_is_transactional_and_idempotent(db_session: Session, project: Project) -> None:
    graph_run, _ = _graph_run(db_session, project, entity_count=3)

    first = schedule_property_index_run(db_session, materialization_run=graph_run)
    second = schedule_property_index_run(db_session, materialization_run=graph_run)
    db_session.commit()

    assert first.id == second.id
    assert first.status == "queued"
    assert first.rows_total == 3
    assert first.dispatch_count == 1
    assert first.deadline_at is not None
    assert (
        len(
            db_session.exec(
                select(TabularOntologyPropertyIndexRun).where(
                    col(TabularOntologyPropertyIndexRun.materialization_run_id) == graph_run.id
                )
            ).all()
        )
        == 1
    )


def test_duplicate_actor_cannot_claim_a_live_property_index_run(
    db_session: Session, project: Project
) -> None:
    graph_run, _ = _graph_run(db_session, project, entity_count=1)
    run = schedule_property_index_run(db_session, materialization_run=graph_run)
    db_session.commit()

    first = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, run.id)
    db_session.commit()
    second = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, run.id)

    assert isinstance(first, Claimed)
    assert isinstance(second, Refused)
    assert second.reason == "lease_live"


def test_recovery_reoffers_a_queued_run_after_broker_delivery_is_lost(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph_run, _ = _graph_run(db_session, project, entity_count=1)
    run = schedule_property_index_run(db_session, materialization_run=graph_run)
    run.created_at = utcnow() - PROPERTY_INDEX_RUN_KIND.queued_grace * 2
    run.dispatch_expires_at = utcnow() - PROPERTY_INDEX_RUN_KIND.dispatch_ttl
    db_session.add(run)
    db_session.commit()
    sent: list[tuple[str, dict[str, str | None]]] = []
    monkeypatch.setattr(
        property_index_worker.run_tabular_property_index_actor,
        "send",
        lambda run_id, **kwargs: sent.append((run_id, kwargs)),
    )

    outcome = sweep_run_kind(db_session, PROPERTY_INDEX_RUN_KIND)

    assert outcome.dispatched == 1
    assert sent == [(str(run.id), {"project_branch_id": None})]
    db_session.expire_all()
    recovered = db_session.get(TabularOntologyPropertyIndexRun, run.id)
    assert recovered is not None
    assert recovered.status == "queued"
    assert recovered.dispatch_count == 2


def test_cursor_survives_chunk_failure_and_resume_skips_committed_prefix(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph_run, entities = _graph_run(db_session, project, entity_count=5)
    run = schedule_property_index_run(db_session, materialization_run=graph_run)
    db_session.commit()
    claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()

    monkeypatch.setattr(index_runs, "PROPERTY_INDEX_CHUNK_SIZE", 2)
    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(property_index_worker, "progress_session", session_factory)
    calls: list[list[uuid.UUID]] = []

    def fail_second_chunk(_session, **kwargs):
        calls.append(list(kwargs["entity_ids"]))
        if len(calls) == 2:
            raise RuntimeError("simulated container death")
        return 0

    monkeypatch.setattr(
        postprocessing, "sync_property_values_for_new_entity_ids", fail_second_chunk
    )

    with pytest.raises(RuntimeError, match="simulated container death"):
        execute_property_index_run(
            run_id=run.id,
            lease=_Lease(),
            lease_token=claim.lease_token,  # type: ignore[arg-type]
        )

    db_session.expire_all()
    interrupted = db_session.get(TabularOntologyPropertyIndexRun, run.id)
    assert interrupted is not None
    assert interrupted.rows_processed == 2
    interrupted_stage_calls = interrupted.telemetry["calls"]["load_entity_page"]
    assert interrupted.telemetry["items"]["index_typed_property_values"] == 2
    assert interrupted.telemetry["attempted_items"]["index_typed_property_values"] == 4
    assert interrupted.telemetry["failed_calls"]["index_typed_property_values"] == 1
    committed_prefix = calls[0]

    monkeypatch.setattr(
        postprocessing,
        "sync_property_values_for_new_entity_ids",
        lambda _session, **kwargs: calls.append(list(kwargs["entity_ids"])) or 0,
    )
    lease = _Lease()
    execute_property_index_run(
        run_id=run.id,
        lease=lease,
        lease_token=claim.lease_token,  # type: ignore[arg-type]
    )

    db_session.expire_all()
    completed = db_session.get(TabularOntologyPropertyIndexRun, run.id)
    assert completed is not None
    assert completed.status == "completed"
    assert completed.rows_processed == 5
    assert completed.telemetry["calls"]["load_entity_page"] > interrupted_stage_calls
    assert completed.telemetry["items"]["index_typed_property_values"] == 5
    assert completed.telemetry["attempted_items"]["index_typed_property_values"] == 7
    resumed_ids = [entity_id for chunk in calls[2:] for entity_id in chunk]
    assert not set(committed_prefix) & set(resumed_ids)
    assert set(resumed_ids) == {entity.id for entity in entities} - set(committed_prefix)


def test_page_classifies_entities_the_run_created_without_typed_rows(
    db_session: Session, project: Project
) -> None:
    """The classification the inline path gets from memory, read back from the run.

    Created after the parent run was enqueued and untyped: new. Predating
    the run: existing. Created by the run but already carrying a typed row
    (a partial fast-lane commit before a crash): existing, because the fast
    lane is a blind insert and would duplicate it.
    """
    _definitions(db_session, project)
    graph_run, entities = _graph_run(
        db_session, project, entity_count=4, properties=_PROPS, existing_count=2
    )
    older_a, older_b, fresh, partially_typed = entities
    sync_entity_property_values(db_session, partially_typed)
    db_session.commit()

    page = property_index_entity_page(
        db_session, schedule_property_index_run(db_session, materialization_run=graph_run)
    )

    assert page.entity_ids == sorted(entity.id for entity in entities)
    assert page.new_entity_ids == {fresh.id}
    assert older_a.id not in page.new_entity_ids
    assert older_b.id not in page.new_entity_ids
    assert partially_typed.id not in page.new_entity_ids


def test_child_output_matches_the_inline_path_for_a_mixed_page(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """New entities take the fast lane, existing ones the diff sync, and the
    typed rows that land are the ones the single-entity reference path writes."""
    _definitions(db_session, project)
    graph_run, entities = _graph_run(
        db_session, project, entity_count=4, properties=_PROPS, existing_count=2
    )
    stale, current, fresh_a, fresh_b = entities
    stale.properties = {**_PROPS, "score": "1", "dropped": "old"}
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="dropped", value_type="string"
        )
    )
    db_session.commit()
    sync_entity_property_values(db_session, stale)
    sync_entity_property_values(db_session, current)
    stale.properties = dict(_PROPS)
    db_session.add(stale)
    db_session.commit()
    reference = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="fixture",
        canonical_name="Reference",
        properties=dict(_PROPS),
    )
    db_session.add(reference)
    db_session.commit()
    sync_entity_property_values(db_session, reference)
    db_session.commit()
    expected = _typed_rows(db_session, reference.id)
    assert set(expected) == {"label", "score", "tier"}

    run = schedule_property_index_run(db_session, materialization_run=graph_run)
    db_session.commit()
    claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(property_index_worker, "progress_session", session_factory)
    lanes = _spy_lanes(monkeypatch)

    lease = _Lease()
    execute_property_index_run(
        run_id=run.id,
        lease=lease,
        lease_token=claim.lease_token,  # type: ignore[arg-type]
    )

    assert sorted(lanes["new"]) == sorted((fresh_a.id, fresh_b.id))
    assert sorted(lanes["existing"]) == sorted((stale.id, current.id))
    db_session.expire_all()
    for entity in entities:
        assert _typed_rows(db_session, entity.id) == expected, entity.canonical_name
    completed = db_session.get(TabularOntologyPropertyIndexRun, run.id)
    assert completed is not None
    assert completed.status == "completed"
    assert completed.rows_processed == 4
    assert completed.active_stage_started_at is not None
    assert completed.active_stage_heartbeat_at is not None
    assert completed.telemetry["items"]["index_typed_property_values"] == 4
    assert completed.telemetry["pages"]["index_typed_property_values"] == 1
    assert completed.telemetry["db_calls"]["index_typed_property_values"] > 0
    assert lease.checks >= 5
    terminal = "terminal_success_transition"
    assert completed.telemetry["calls"][terminal] == 1
    assert completed.telemetry["db_calls"][terminal] >= 1
    assert completed.telemetry["seconds"][terminal] > 0
    assert "terminal_success" not in completed.telemetry["calls"]


def test_child_survives_an_expiring_session_between_pages(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Progress after a page must not touch its expired, detached run row."""
    graph_run, _ = _graph_run(db_session, project, entity_count=3)
    run = schedule_property_index_run(db_session, materialization_run=graph_run)
    db_session.commit()
    claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    monkeypatch.setattr(index_runs, "PROPERTY_INDEX_CHUNK_SIZE", 2)
    bind = db_session.get_bind()

    class _ExpiringSession:
        """A fresh session per page on the test connection, expiring like production."""

        def __init__(self) -> None:
            self._session = Session(bind=bind, join_transaction_mode="create_savepoint")

        def __enter__(self) -> Session:
            return self._session

        def __exit__(self, *_exc: object) -> None:
            self._session.close()

    monkeypatch.setattr(worker_runtime, "get_session", _ExpiringSession)
    monkeypatch.setattr(property_index_worker, "progress_session", _ExpiringSession)

    execute_property_index_run(
        run_id=run.id,
        lease=_Lease(),
        lease_token=claim.lease_token,  # type: ignore[arg-type]
    )

    db_session.expire_all()
    completed = db_session.get(TabularOntologyPropertyIndexRun, run.id)
    assert completed is not None
    assert completed.status == "completed"
    assert completed.rows_processed == 3


def test_cancellation_is_persisted_for_cooperative_chunk_boundary(
    db_session: Session, project: Project
) -> None:
    graph_run, _ = _graph_run(db_session, project, entity_count=1)
    run = schedule_property_index_run(db_session, materialization_run=graph_run)

    request_property_index_cancellation(db_session, run)
    db_session.commit()
    db_session.refresh(run)

    assert run.cancel_requested_at is not None
