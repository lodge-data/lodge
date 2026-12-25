"""A small materialization starts beside a long one instead of waiting behind it.

With one materialization per project at a time, a load of a few rows can wait
hours behind a large one, far longer than it takes to run. Each
project now keeps a lane only small runs may take.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.runtime import Claimed, Refused
from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.async_runs import claim_materialization_run
from backend.modules.ontology.tabular_mapping.writer_admission import (
    BLOCKED_DATATABLE_ADMISSION,
    BLOCKED_PROJECT_ADMISSION,
    oldest_admission_waiter,
)
from backend.tests.unit.tabular.test_tabular_materialization_async_runs import _table_and_mapping

pytestmark = pytest.mark.integration

LARGE = 47_000
SMALL = 86


@pytest.fixture(autouse=True)
def _one_regular_slot_and_one_small_lane(monkeypatch):
    monkeypatch.setattr(settings, "materialization_project_admission_concurrency", 1)
    monkeypatch.setattr(settings, "materialization_tenant_admission_concurrency", 0)
    monkeypatch.setattr(settings, "materialization_small_run_rows", 5000)
    monkeypatch.setattr(settings, "materialization_small_run_lanes", 1)


def _run(session: Session, project, *, rows_total: int, live: bool = False, **fields):
    table, mapping = _table_and_mapping(session, project)
    if live:
        fields.update(
            status="running",
            lease_token=uuid.uuid4(),
            lease_expires_at=utcnow() + timedelta(minutes=10),
        )
    else:
        fields.setdefault("status", "queued")
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="fixture",
        rows_total=rows_total,
        **fields,
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def _claim(session: Session, run: TabularOntologyMaterializationRun):
    result = claim_materialization_run(session, run_id=run.id)
    session.commit()
    session.refresh(run)
    return result


def test_a_small_run_starts_beside_a_long_one(db_session: Session, project) -> None:
    _run(db_session, project, rows_total=LARGE, live=True)
    small = _run(db_session, project, rows_total=SMALL)

    assert isinstance(_claim(db_session, small), Claimed)


def test_a_large_run_still_waits_for_the_regular_slot(db_session: Session, project) -> None:
    _run(db_session, project, rows_total=LARGE, live=True)
    large = _run(db_session, project, rows_total=LARGE)

    assert isinstance(_claim(db_session, large), Refused)
    assert large.blocked_reason == BLOCKED_PROJECT_ADMISSION


def test_the_small_lane_holds_one_small_run_at_a_time(db_session: Session, project) -> None:
    _run(db_session, project, rows_total=LARGE, live=True)
    _run(db_session, project, rows_total=SMALL, live=True)
    second_small = _run(db_session, project, rows_total=SMALL)

    assert isinstance(_claim(db_session, second_small), Refused)
    assert second_small.blocked_reason == BLOCKED_PROJECT_ADMISSION


def test_a_small_run_at_the_threshold_uses_the_lane(db_session: Session, project) -> None:
    _run(db_session, project, rows_total=LARGE, live=True)
    edge = _run(db_session, project, rows_total=5000)

    assert isinstance(_claim(db_session, edge), Claimed)


def test_one_row_over_the_threshold_is_a_large_run(db_session: Session, project) -> None:
    _run(db_session, project, rows_total=LARGE, live=True)
    over = _run(db_session, project, rows_total=5001)

    assert isinstance(_claim(db_session, over), Refused)


def test_no_lanes_restores_strict_serialization(db_session: Session, project, monkeypatch) -> None:
    monkeypatch.setattr(settings, "materialization_small_run_lanes", 0)
    _run(db_session, project, rows_total=LARGE, live=True)
    small = _run(db_session, project, rows_total=SMALL)

    assert isinstance(_claim(db_session, small), Refused)


def test_a_small_run_still_waits_for_the_same_table(db_session: Session, project) -> None:
    live = _run(db_session, project, rows_total=LARGE, live=True)
    # Another mapping of the table the live run is writing: two writers of
    # one table would archive each other's output, lane or not.
    same_table = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=live.datatable_id,
        mapping_id=_table_and_mapping(db_session, project)[1].id,
        schema_fingerprint="fixture",
        rows_total=SMALL,
        status="queued",
    )
    db_session.add(same_table)
    db_session.commit()

    assert isinstance(_claim(db_session, same_table), Refused)
    assert same_table.blocked_reason == BLOCKED_DATATABLE_ADMISSION


def test_a_finished_small_run_hands_its_lane_to_a_small_waiter(
    db_session: Session, project
) -> None:
    live_large = _run(db_session, project, rows_total=LARGE, live=True)
    large_waiter = _run(db_session, project, rows_total=LARGE)
    _claim(db_session, large_waiter)
    small_waiter = _run(db_session, project, rows_total=SMALL)
    small_waiter.blocked_reason = BLOCKED_PROJECT_ADMISSION
    db_session.add(small_waiter)
    db_session.commit()

    # The large waiter is older, but its slot is taken: an offer would be refused.
    for small_only in (False, True):
        found = oldest_admission_waiter(db_session, project.id, small_only=small_only)
        db_session.rollback()
        assert found is not None and found.id == small_waiter.id

    # Once the large run ends, the older large waiter goes first again.
    live_large.status = "completed"
    db_session.add(live_large)
    db_session.commit()
    found = oldest_admission_waiter(db_session, project.id)
    db_session.rollback()
    assert found is not None and found.id == large_waiter.id


def test_a_lone_small_run_leaves_the_regular_slot_free(db_session: Session, project) -> None:
    # A live small run sits in the lane; a large waiter must not idle beside it.
    _run(db_session, project, rows_total=SMALL, live=True)
    large = _run(db_session, project, rows_total=LARGE)

    assert isinstance(_claim(db_session, large), Claimed)


def test_a_second_small_run_spills_into_the_free_regular_slot(db_session: Session, project) -> None:
    _run(db_session, project, rows_total=SMALL, live=True)
    second_small = _run(db_session, project, rows_total=SMALL)

    assert isinstance(_claim(db_session, second_small), Claimed)


def test_small_runs_do_not_take_the_regular_slot_ahead_of_an_older_large_waiter(
    db_session: Session, project
) -> None:
    # The lane is busy, the regular slot is free, and a large run has been
    # waiting for it: a newer small run must not keep jumping in front.
    _run(db_session, project, rows_total=SMALL, live=True)
    large_waiter = _run(
        db_session, project, rows_total=LARGE, blocked_reason=BLOCKED_PROJECT_ADMISSION
    )
    newer_small = _run(db_session, project, rows_total=SMALL)

    assert isinstance(_claim(db_session, newer_small), Refused)
    assert newer_small.blocked_reason == BLOCKED_PROJECT_ADMISSION
    assert isinstance(_claim(db_session, large_waiter), Claimed)


def test_a_run_without_a_row_count_is_treated_as_large(db_session: Session, project) -> None:
    # rows_total 0 can mean the table's count was not known at enqueue.
    _run(db_session, project, rows_total=LARGE, live=True)
    unknown = _run(db_session, project, rows_total=0)

    assert isinstance(_claim(db_session, unknown), Refused)
    assert unknown.blocked_reason == BLOCKED_PROJECT_ADMISSION


def test_the_lane_handoff_skips_small_runs_blocked_by_their_own_table(
    db_session: Session, project
) -> None:
    _run(db_session, project, rows_total=LARGE, live=True)
    same_table_waiter = _run(
        db_session, project, rows_total=SMALL, blocked_reason=BLOCKED_DATATABLE_ADMISSION
    )
    slot_waiter = _run(
        db_session, project, rows_total=SMALL, blocked_reason=BLOCKED_PROJECT_ADMISSION
    )

    found = oldest_admission_waiter(db_session, project.id, small_only=True)
    db_session.rollback()
    assert found is not None and found.id == slot_waiter.id != same_table_waiter.id
