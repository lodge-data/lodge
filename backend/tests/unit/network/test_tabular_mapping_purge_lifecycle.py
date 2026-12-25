"""The mapping purge under the shared run lifecycle.

Three failures are pinned here:

- a purge alive inside one long batched DELETE starved its own lease, because
  renewal was driven by the progress callbacks it had nothing to make, and
  recovery then put a second worker on it,
- a purge that stopped moving looked exactly like a purge that was working,
  because the only counter it published was computed once and republished
  unchanged,
- a purge starved behind a live materialization sat at ``queued`` with an
  empty progress blob and no error, indistinguishable from a lost queue
  message.

Rows are created inside ``project_branch_scope`` where they are branch scoped:
a Main-scoped read of a branch row returns nothing, which would let a test pass
on work that never happened.
"""

from __future__ import annotations

import dataclasses
import time
import uuid
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ops.tasks.system.tabular_mapping_purge_cancellation import (
    run_scheduled_mapping_purge_cancellation,
)
from backend.core.runtime.heartbeat import run_lease
from backend.core.runtime.lease import Claimed, Refused, claim_run
from backend.core.runtime.recovery import sweep_run_kind
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.models.tables.tabular_ontology_purge import (
    TabularOntologyMappingPurgeRun,
    TabularOntologyMappingPurgeRunRead,
)
from backend.modules.ontology.tabular_mapping.purge_runs import (
    BLOCKED_BEHIND_MATERIALIZATION,
    MAPPING_PURGE_RUN_KIND,
    PURGE_STAGES,
    claim_mapping_purge_run,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
)

pytestmark = pytest.mark.integration

#: Fast enough that a test finishes well under a second, slow enough that the
#: beat thread is not hammering one pooled connection.
BEAT = 0.05


def _purge_run(
    session: Session,
    project: Project,
    *,
    status: str = "queued",
    dry_run: bool = False,
    project_branch_id: uuid.UUID | None = None,
    **fields: Any,
) -> TabularOntologyMappingPurgeRun:
    run = TabularOntologyMappingPurgeRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=project_branch_id,
        mapping_id=uuid.uuid4(),
        datatable_id=uuid.uuid4(),
        mapping_name="Roster",
        dry_run=dry_run,
        status=status,
        stage=status,
        work_units_total=len(PURGE_STAGES),
        **fields,
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def _recording_kind(calls: list[dict[str, Any]]):
    """The real run kind with its dispatch replaced by a recorder.

    Built with ``dataclasses.replace`` so every timing, predicate and status
    literal under test is the one production runs with. The only number that
    matters for invariant R1 is how many workers got put on the run.
    """

    return dataclasses.replace(
        MAPPING_PURGE_RUN_KIND,
        dispatch=lambda **kwargs: calls.append(kwargs),
    )


def _retired_mapping(db_session: Session, project: Project, name: str = "Roster"):
    table = _datatable(db_session, project, name=name, columns=_columns("id", "name"))
    mapping = _mapping(
        db_session,
        table,
        entity_type="person",
        identity_columns=["id"],
        name_column="name",
    )
    mapping.status = "retired"
    db_session.add(mapping)
    db_session.flush()
    return mapping


def test_the_lease_is_renewed_across_a_long_purge_with_no_progress_to_report(
    db_session: Session, project: Project, session_factory
) -> None:
    """The batched delete stretch reports nothing for minutes and stays alive.

    Renewal driven by progress callbacks is what killed this run: between
    ``deleting_provenance`` and ``deleting_relationships`` the purge makes no
    callback at all, so its lease expired under a healthy worker and recovery
    dispatched a second one onto the same rows.
    """

    run = _purge_run(db_session, project)
    claim = claim_mapping_purge_run(db_session, run_id=run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    db_session.refresh(run)
    claimed_expires_at = run.lease_expires_at
    claimed_progress_at = run.progress_at

    with run_lease(
        MAPPING_PURGE_RUN_KIND,
        run.id,
        lease_token=claim.lease_token,
        session_factory=session_factory,
        interval=BEAT,
    ) as lease:
        time.sleep(BEAT * 8)
        beats = lease.beats

    assert beats >= 2
    db_session.refresh(run)
    assert run.lease_expires_at > claimed_expires_at
    # Alive, and not progressing. Two clocks, separately readable.
    assert run.progress_at == claimed_progress_at


def test_a_purge_that_stops_moving_becomes_visibly_stalled_and_is_never_redispatched(
    db_session: Session, project: Project
) -> None:
    """Invariant R1: silence flags the run, it never authorizes a second worker."""

    dispatches: list[dict[str, Any]] = []
    kind = _recording_kind(dispatches)
    run = _purge_run(db_session, project)
    claim = claim_mapping_purge_run(db_session, run_id=run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)

    # Liveness fresh, progress stale: the heartbeat is beating and the work is
    # wedged, which is the 45-minute DELETE.
    run.lease_expires_at = utcnow() + kind.lease_ttl
    run.progress_at = utcnow() - kind.stall_after * 3
    db_session.add(run)
    db_session.commit()

    for _ in range(5):
        sweep_run_kind(db_session, kind)

    db_session.refresh(run)
    assert run.status == "stalled"
    assert dispatches == [], "a live worker must never be handed a second worker"
    # And the operator can read why without asking anybody.
    health = TabularOntologyMappingPurgeRunRead.model_validate(run).health
    assert health is not None
    assert health.stalled is True
    assert health.seconds_since_progress > kind.stall_after.total_seconds()


def test_a_dead_purge_is_requeued_once_without_consuming_an_attempt(
    db_session: Session, project: Project
) -> None:
    """Recovery acts on evidence of death, and hands over the fence with the work."""

    dispatches: list[dict[str, Any]] = []
    kind = _recording_kind(dispatches)
    run = _purge_run(db_session, project)
    claim = claim_mapping_purge_run(db_session, run_id=run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    db_session.refresh(run)
    first_claimed_at = run.first_claimed_at

    run.lease_expires_at = utcnow() - kind.reclaim_grace * 2
    db_session.add(run)
    db_session.commit()

    for _ in range(3):
        sweep_run_kind(db_session, kind)

    assert len(dispatches) == 1
    db_session.refresh(run)
    assert run.attempt_count == 1
    assert run.status == "queued"
    assert run.lease_token is None
    assert run.first_claimed_at == first_claimed_at
    assert dispatches[0]["run_id"] == run.id
    assert "lease_token" not in dispatches[0]


def test_recovery_reaches_a_purge_inside_a_branch_that_is_merging(
    db_session: Session, project: Project
) -> None:
    """A branch entering ``merging`` used to switch recovery off for its runs."""

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"purge-{uuid.uuid4().hex[:8]}",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()

    dispatches: list[dict[str, Any]] = []
    kind = _recording_kind(dispatches)
    with project_branch_scope(branch.id):
        run = _purge_run(db_session, project, project_branch_id=branch.id)
        claim = claim_run(db_session, kind, run.id)
        db_session.commit()
        assert isinstance(claim, Claimed)
        run.lease_expires_at = utcnow() - kind.reclaim_grace * 2
        db_session.add(run)
        db_session.commit()

    branch.status = "merging"
    db_session.add(branch)
    db_session.commit()

    sweep_run_kind(db_session, kind)

    assert [call["project_branch_id"] for call in dispatches] == [branch.id]


def test_a_cancelled_purge_whose_worker_died_is_ended_rather_than_left_running(
    db_session: Session, project: Project
) -> None:
    """The shared sweep will not re-dispatch a cancelled destructive run.

    That refusal is correct -- restarting deletes an operator asked to stop is
    not a recovery -- but it is also why nothing else ends the row. Left
    alone, it keeps its lease, keeps the mapping's single-flight slot and
    keeps blocking a branch merge until the 6h deadline force-fails it under
    the wrong reason. A run whose worker is merely slow must survive this,
    which is why the finalizer is bounded by ``reclaim_grace`` and not by
    silence.
    """

    kind = MAPPING_PURGE_RUN_KIND
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"purge-cancel-{uuid.uuid4().hex[:8]}",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()

    with project_branch_scope(branch.id):
        dead = _purge_run(db_session, project, project_branch_id=branch.id)
        alive = _purge_run(db_session, project, project_branch_id=branch.id)
        for run in (dead, alive):
            claim = claim_run(db_session, kind, run.id)
            assert isinstance(claim, Claimed)
        db_session.commit()
        db_session.refresh(dead)
        db_session.refresh(alive)
        dead.cancel_requested_at = utcnow()
        dead.lease_expires_at = utcnow() - kind.reclaim_grace * 2
        alive.cancel_requested_at = utcnow()
        alive.lease_expires_at = utcnow() + kind.lease_ttl
        db_session.add(dead)
        db_session.add(alive)
        db_session.commit()

    assert run_scheduled_mapping_purge_cancellation(db_session) >= 1

    with project_branch_scope(branch.id):
        db_session.refresh(dead)
        db_session.refresh(alive)
        assert dead.status == "cancelled"
        assert dead.lease_token is None
        # Still working, still holding its lease: terminalizing it here is
        # what let a concurrent run take the slot while deletes committed.
        assert alive.status == "running"


def test_a_purge_blocked_by_a_live_materialization_says_so_on_its_row(
    db_session: Session, project: Project
) -> None:
    """Admission starvation stops looking like a lost queue message."""

    mapping = _retired_mapping(db_session, project, name="Blocking")
    db_session.add(
        TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=mapping.datatable_id,
            mapping_id=mapping.id,
            schema_fingerprint="fingerprint",
            status="running",
            lease_expires_at=utcnow() + MAPPING_PURGE_RUN_KIND.lease_ttl,
        )
    )
    run = _purge_run(db_session, project)

    result = claim_mapping_purge_run(db_session, run_id=run.id)
    db_session.commit()

    assert isinstance(result, Refused)
    db_session.refresh(run)
    assert run.status == "queued"
    assert run.blocked_reason == BLOCKED_BEHIND_MATERIALIZATION
