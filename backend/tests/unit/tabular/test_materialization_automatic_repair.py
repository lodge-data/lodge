"""Automatic repair and scheduled refresh stop where another attempt cannot help."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection import materialization_baseline as baseline
from backend.modules.ontology.tabular_mapping.materialization import automatic_repair
from backend.modules.ontology.tabular_mapping.materialization.automatic_repair import (
    AUTOMATIC_REPAIR_REASON,
    MAX_AUTOMATIC_REPAIRS,
    enqueue_repaired_materialization_retry,
)
from backend.modules.ontology.tabular_mapping.materialization.freshness import (
    refresh_stale_tabular_materializations,
)
from backend.tests.unit.tabular.test_materialization_baseline import _history
from backend.tests.unit.tabular.test_tabular_materialization_freshness import _seed_stale_mapping

_OOM = "latest-row reduction exceeded bounded native capacity; raise the worker memory"


def _failed(session: Session, fixture, *, error: str, repair: bool = False, minutes: int = 5):
    run = TabularOntologyMaterializationRun(
        tenant_id=fixture["mapping"].tenant_id,
        project_id=fixture["mapping"].project_id,
        datatable_id=fixture["datatable"].id,
        mapping_id=fixture["mapping"].id,
        source_transaction_id=fixture["live_tx"].id,
        schema_fingerprint="schema-v1",
        status="failed",
        attempt_count=1,
        error=error,
        created_at=datetime.now(timezone.utc) - timedelta(minutes=minutes),
        execution_options={
            "trigger_kind": "scheduled",
            "materialization_context": (
                {"source": baseline.FRESHNESS_CONTEXT_SOURCE, "reason": AUTOMATIC_REPAIR_REASON}
                if repair
                else {}
            ),
        },
    )
    session.add(run)
    session.commit()
    return run


@pytest.fixture
def repairable(monkeypatch: pytest.MonkeyPatch):
    """Every failure has something to repair, so only the stop rules end the loop."""

    monkeypatch.setattr(
        automatic_repair,
        "try_source_row_identity_repair",
        lambda *_a, **_k: {"kind": "test_repair"},
    )
    monkeypatch.setattr(
        "backend.workers.tabular_materialization.enqueue_tabular_materialization_run",
        lambda _run_id: None,
    )


def test_capacity_failure_is_never_repaired_and_says_why(
    db_session: Session, project: Project, repairable
) -> None:
    fixture = _seed_stale_mapping(db_session, project, name="Fact")
    failed = _failed(db_session, fixture, error=_OOM)

    assert enqueue_repaired_materialization_retry(db_session, failed_run_id=failed.id) is None
    db_session.commit()
    db_session.refresh(failed)
    stop = failed.execution_options["automatic_repair"]
    assert stop["state"] == "stopped"
    assert stop["reason"] == "capacity_failure_needs_operator"


def test_repair_stops_after_consecutive_failed_repairs(
    db_session: Session, project: Project, repairable
) -> None:
    fixture = _seed_stale_mapping(db_session, project, name="Fact")
    first = _failed(db_session, fixture, error="duplicate identity", minutes=30)
    successor = enqueue_repaired_materialization_retry(db_session, failed_run_id=first.id)
    assert successor is not None
    assert successor.execution_options["materialization_context"]["reason"] == (
        AUTOMATIC_REPAIR_REASON
    )
    db_session.delete(successor)
    db_session.commit()

    repairs = [
        _failed(db_session, fixture, error="duplicate identity", repair=True, minutes=20 - i)
        for i in range(MAX_AUTOMATIC_REPAIRS)
    ]
    assert enqueue_repaired_materialization_retry(db_session, failed_run_id=repairs[-1].id) is None
    db_session.commit()
    db_session.refresh(repairs[-1])
    stop = repairs[-1].execution_options["automatic_repair"]
    assert stop["reason"] == "repair_attempts_exhausted"
    assert stop["consecutive_repairs"] == MAX_AUTOMATIC_REPAIRS


def test_scheduled_refresh_holds_a_capacity_failure_for_an_operator(
    db_session: Session, project: Project, repairable
) -> None:
    fixture = _seed_stale_mapping(db_session, project, name="Fact")
    _failed(db_session, fixture, error=_OOM, minutes=600)

    result = refresh_stale_tabular_materializations(db_session, project=project, actor_id=None)

    assert result["queued_mappings"] == 0
    assert result["needs_operator_mappings"] == 1
    assert result["mappings"][0]["status"] == "needs_operator"


def test_superseded_attempt_no_longer_invalidates_the_baseline(
    db_session: Session, project: Project
) -> None:
    table, mapping, prior, current = _history(db_session, project)
    attempt = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=mapping.id,
        datatable_id=table.id,
        schema_fingerprint=mapping.schema_fingerprint,
        source_transaction_id=current.source_transaction_id,
        status="failed",
        attempt_count=1,
        started_at=prior.started_at + timedelta(milliseconds=500),
        execution_options={"force_rebuild": True},
    )
    db_session.add(attempt)
    db_session.commit()
    assert baseline.has_intervening_materialization_attempt(db_session, baseline=prior, run=current)

    attempt.execution_options = {
        **attempt.execution_options,
        baseline.SUPERSEDED_ATTEMPT_OPTION: {"by": "test", "run_id": str(uuid.uuid4())},
    }
    db_session.add(attempt)
    db_session.commit()
    assert not baseline.has_intervening_materialization_attempt(
        db_session, baseline=prior, run=current
    )
    found = baseline.certified_incremental_baseline(
        db_session, run=current, mapping=mapping, datatable=table
    )
    assert found is not None and found.id == prior.id
