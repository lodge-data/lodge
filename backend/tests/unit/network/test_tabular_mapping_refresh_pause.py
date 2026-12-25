"""An operator can pause one mapping's automatic re-runs without retiring it.

Nov 10 2026: a customer's mapping kept failing with a transient error and the
freshness sweep, every source sync and automatic repair re-queued it, each run
holding the single shared materialization slot. Retiring was the only lever.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.asset_graph.runtime.runner import RunContext
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.projection.materialization_run_cancellation import (
    AUTOMATIC_REFRESH_PAUSED_MESSAGE,
    MaterializationRefreshPaused,
)
from backend.modules.ontology.tabular_mapping.materialization import automatic_repair
from backend.modules.ontology.tabular_mapping.materialization.freshness import (
    refresh_stale_tabular_materializations,
)
from backend.modules.ontology.tabular_mapping.materialization.freshness_overview import (
    project_active_mapping_materialization_freshness,
)
from backend.modules.ontology.tabular_mapping.refresh_pause import (
    PAUSED_VERB,
    RESUMED_VERB,
    MappingRefreshPauseError,
    set_automatic_refresh_paused,
)
from backend.modules.ontology.tabular_mapping.retirement import retire_tabular_mapping
from backend.tests.unit.tabular.test_async_materialization import _fixture
from backend.tests.unit.tabular.test_tabular_materialization_freshness import _seed_stale_mapping

pytestmark = pytest.mark.integration

AUTOMATIC_TRIGGERS = ["scheduled", "event", "asset_graph", "pipeline"]


def _pause(session: Session, project: Project, mapping, *, paused: bool = True):
    result = set_automatic_refresh_paused(
        session, mapping=mapping, tenant_id=project.tenant_id, actor_id=None, paused=paused
    )
    session.commit()
    return result


def _reload(session: Session, run_id: uuid.UUID) -> TabularOntologyMaterializationRun:
    session.expire_all()
    run = session.get(TabularOntologyMaterializationRun, run_id)
    assert run is not None
    return run


def _events(session: Session, verb: str, mapping_id: uuid.UUID) -> list[DomainEvent]:
    rows = session.exec(select(DomainEvent).where(col(DomainEvent.verb) == verb)).all()
    return [row for row in rows if (row.payload or {}).get("mapping_id") == str(mapping_id)]


@pytest.mark.parametrize("trigger", AUTOMATIC_TRIGGERS)
def test_a_paused_mapping_refuses_every_automatic_trigger_but_runs_manually(
    db_session: Session, project: Project, trigger: str
) -> None:
    mapping, table = _fixture(db_session, project)
    args = dict(mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None)
    _pause(db_session, project, mapping)

    # Never run before: the pause must hold even with no previous run to read.
    with pytest.raises(MaterializationRefreshPaused, match="paused by an operator"):
        enqueue_materialization_run(db_session, **args, trigger_kind=trigger)
    db_session.rollback()

    manual = enqueue_materialization_run(db_session, **args)
    db_session.commit()
    assert manual.status == "queued"


def test_an_enqueue_holding_a_stale_mapping_still_sees_the_pause(
    db_session: Session, project: Project
) -> None:
    mapping, table = _fixture(db_session, project)
    assert mapping.automatic_refresh_paused_at is None
    # A pause committed after this caller loaded the mapping: the loaded
    # object still reads unpaused, as a sweep's mapping list would.
    db_session.execute(
        text(
            "UPDATE tabular_ontology_mappings SET automatic_refresh_paused_at = now() "
            "WHERE id = :id"
        ),
        {"id": mapping.id},
    )

    with pytest.raises(MaterializationRefreshPaused, match="paused by an operator"):
        enqueue_materialization_run(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
            trigger_kind="scheduled",
        )


def test_pausing_cancels_waiting_automatic_runs_without_an_operator_hold(
    db_session: Session, project: Project
) -> None:
    mapping, table = _fixture(db_session, project)
    args = dict(mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None)
    waiting = enqueue_materialization_run(db_session, **args, trigger_kind="scheduled")
    db_session.commit()

    _pause(db_session, project, mapping)

    cancelled = _reload(db_session, waiting.id)
    assert cancelled.status == "cancelled"
    assert cancelled.completed_at is not None
    assert "paused automatic materialization" in (cancelled.error or "")
    # The operator-cancellation stamp would keep automatic refresh held after resume.
    assert cancelled.cancel_requested_at is None
    [event] = _events(db_session, PAUSED_VERB, mapping.id)
    assert event.payload["cancelled_run_ids"] == [str(waiting.id)]


def test_pausing_keeps_a_waiting_manual_run(db_session: Session, project: Project) -> None:
    mapping, table = _fixture(db_session, project)
    manual = enqueue_materialization_run(
        db_session, mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None
    )
    db_session.commit()

    _pause(db_session, project, mapping)

    assert _reload(db_session, manual.id).status == "queued"
    [event] = _events(db_session, PAUSED_VERB, mapping.id)
    assert event.payload["cancelled_run_ids"] == []


def test_pausing_lets_a_running_run_finish(db_session: Session, project: Project) -> None:
    mapping, table = _fixture(db_session, project)
    running = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        trigger_kind="scheduled",
    )
    running.status = "running"
    db_session.add(running)
    db_session.commit()

    _pause(db_session, project, mapping)

    kept = _reload(db_session, running.id)
    assert kept.status == "running"
    assert kept.cancel_requested_at is None


def test_resuming_lets_automatic_refresh_run_again(db_session: Session, project: Project) -> None:
    mapping, table = _fixture(db_session, project)
    args = dict(mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None)
    waiting = enqueue_materialization_run(db_session, **args, trigger_kind="scheduled")
    db_session.commit()
    _pause(db_session, project, mapping)

    resumed = _pause(db_session, project, mapping, paused=False)

    assert resumed.automatic_refresh_paused_at is None
    assert resumed.automatic_refresh_paused_by is None
    # The run the pause cancelled must not hold the mapping like an operator cancel.
    retry = enqueue_materialization_run(db_session, **args, trigger_kind="scheduled")
    db_session.commit()
    assert retry.id != waiting.id
    assert retry.status == "queued"
    assert len(_events(db_session, RESUMED_VERB, mapping.id)) == 1


def test_repeating_a_pause_or_resume_records_nothing(db_session: Session, project: Project) -> None:
    mapping, _table = _fixture(db_session, project)
    first = _pause(db_session, project, mapping)
    paused_at = first.automatic_refresh_paused_at

    again = _pause(db_session, project, first)
    assert again.automatic_refresh_paused_at == paused_at
    assert len(_events(db_session, PAUSED_VERB, mapping.id)) == 1

    _pause(db_session, project, again, paused=False)
    _pause(db_session, project, again, paused=False)
    assert len(_events(db_session, RESUMED_VERB, mapping.id)) == 1


def test_deleting_the_user_who_paused_keeps_the_pause(
    db_session: Session, project: Project
) -> None:
    mapping, _table = _fixture(db_session, project)
    operator = User(
        email=f"operator-{uuid.uuid4().hex}@lodge.test",
        display_name="Operator",
        tenant_id=project.tenant_id,
    )
    db_session.add(operator)
    db_session.commit()
    paused = set_automatic_refresh_paused(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=operator.id,
        paused=True,
    )
    db_session.commit()
    assert paused.automatic_refresh_paused_by == operator.id
    # Domain events hold their own reference to the actor; clear it so the
    # delete exercises only the pause column's rule.
    db_session.execute(text("DELETE FROM domain_events WHERE actor_id = :id"), {"id": operator.id})

    db_session.delete(operator)
    db_session.commit()

    db_session.expire_all()
    db_session.refresh(paused)
    assert paused.automatic_refresh_paused_at is not None
    assert paused.automatic_refresh_paused_by is None


def test_only_an_active_mapping_can_be_paused(db_session: Session, project: Project) -> None:
    mapping, _table = _fixture(db_session, project)
    retire_tabular_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=None,
        confirm_mapping_name=mapping.name,
    )
    db_session.commit()

    with pytest.raises(MappingRefreshPauseError, match="retired"):
        set_automatic_refresh_paused(
            db_session, mapping=mapping, tenant_id=project.tenant_id, actor_id=None, paused=True
        )


def test_the_freshness_sweep_skips_a_paused_mapping_before_any_repair(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = _seed_stale_mapping(db_session, project, name="Orders")
    mapping = fixture["mapping"]
    _pause(db_session, project, mapping)
    dispatched: list[tuple] = []
    monkeypatch.setattr(
        "backend.workers.tabular_materialization.enqueue_tabular_materialization_run",
        lambda *args: dispatched.append(args),
    )

    result = refresh_stale_tabular_materializations(db_session, project=project, actor_id=None)

    assert result["queued_mappings"] == 0
    assert result["failures"] == []
    assert result["before"]["target_mapping_ids"] == []
    assert result["before"]["paused_mapping_ids_not_auto_refreshed"] == [str(mapping.id)]
    assert dispatched == []
    overview = project_active_mapping_materialization_freshness(db_session, project=project)
    assert overview["paused_mappings"] == 1
    [detail] = overview["details"]
    assert detail["automatic_refresh_paused"] is True

    _pause(db_session, project, mapping, paused=False)
    resumed = refresh_stale_tabular_materializations(db_session, project=project, actor_id=None)
    assert resumed["queued_mappings"] == 1
    assert len(dispatched) == 1


def test_a_source_sync_skips_a_paused_mapping(db_session: Session, project: Project) -> None:
    from backend.modules.asset_graph.assets.tabular_ontology import materialize_tabular_ontology

    mapping, _table = _fixture(db_session, project)
    _pause(db_session, project, mapping)

    result = materialize_tabular_ontology(
        context=RunContext(
            session=db_session, upstream={}, now=utcnow(), partition_key=str(mapping.id)
        )
    )

    assert result["status"] == "skipped"
    assert result["reason"] == "automatic_refresh_held"
    assert result["detail"] == AUTOMATIC_REFRESH_PAUSED_MESSAGE
    assert (
        db_session.exec(
            select(TabularOntologyMaterializationRun).where(
                col(TabularOntologyMaterializationRun.mapping_id) == mapping.id
            )
        ).all()
        == []
    )


def test_automatic_repair_stops_at_the_pause(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    mapping, table = _fixture(db_session, project)
    failed = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        trigger_kind="scheduled",
    )
    failed.status = "failed"
    failed.error = "canceling statement due to statement timeout"
    db_session.add(failed)
    db_session.commit()
    _pause(db_session, project, mapping)

    def must_not_repair(*args, **kwargs):
        raise AssertionError("a paused mapping must not be repaired for an automatic retry")

    monkeypatch.setattr(automatic_repair, "consecutive_automatic_repairs", must_not_repair)
    monkeypatch.setattr(automatic_repair, "try_source_row_identity_repair", must_not_repair)

    assert (
        automatic_repair.enqueue_repaired_materialization_retry(db_session, failed_run_id=failed.id)
        is None
    )
