"""Purge and materialization admission must exclude each other while alive."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.runtime import Claimed, Refused
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.async_runs import claim_materialization_run
from backend.modules.ontology.tabular_mapping.purge_admission import (
    BLOCKED_BEHIND_MATERIALIZATION,
    BLOCKED_YIELDING_TO_PURGE,
)
from backend.modules.ontology.tabular_mapping.purge_runs import claim_mapping_purge_run
from backend.tests.unit.tabular.materialization_fair_queue_fixtures import fair_project
from backend.tests.unit.network.test_tabular_mapping_purge_lifecycle import _purge_run
from backend.tests.unit.tabular.test_tabular_materialization_async_runs import _table_and_mapping

pytestmark = pytest.mark.integration


def _materialization(session, project, **fields):
    table, mapping = _table_and_mapping(session, project)
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="fixture",
        **fields,
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


@pytest.mark.parametrize("first_kind", ["materialization", "purge"])
@pytest.mark.parametrize("status", ["running", "stalled"])
@pytest.mark.parametrize("other_branch", [False, True])
def test_live_writer_blocks_the_other_kind_across_scopes(
    db_session: Session, project, first_kind: str, status: str, other_branch: bool
) -> None:
    branch_id = None
    if other_branch:
        branch = ProjectBranch(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="writer-admission",
            clock_at=utcnow(),
        )
        db_session.add(branch)
        db_session.commit()
        branch_id = branch.id
    with project_branch_scope(branch_id):
        fields = dict(
            status=status,
            lease_token=uuid.uuid4(),
            lease_expires_at=utcnow() + timedelta(minutes=10),
            project_branch_id=branch_id,
        )
        if first_kind == "materialization":
            _materialization(db_session, project, **fields)
        else:
            _purge_run(db_session, project, **fields)

    if first_kind == "materialization":
        waiting = _purge_run(db_session, project)
        claim = claim_mapping_purge_run
    else:
        waiting = _materialization(db_session, project, status="queued")
        claim = claim_materialization_run
    result = claim(db_session, run_id=waiting.id)
    db_session.commit()
    assert isinstance(result, Refused)
    db_session.refresh(waiting)
    assert waiting.status == "queued"
    assert waiting.lease_token is None
    assert waiting.attempt_count == 0
    assert waiting.blocked_reason


@pytest.mark.parametrize("first_kind", ["materialization", "purge"])
def test_expired_writer_does_not_block_the_other_kind(db_session, project, first_kind):
    fields = dict(
        status="stalled",
        lease_token=uuid.uuid4(),
        lease_expires_at=utcnow() - timedelta(minutes=10),
    )
    if first_kind == "materialization":
        _materialization(db_session, project, **fields)
        waiting = _purge_run(db_session, project)
        claim = claim_mapping_purge_run
    else:
        _purge_run(db_session, project, **fields)
        waiting = _materialization(db_session, project, status="queued")
        claim = claim_materialization_run
    assert isinstance(claim(db_session, run_id=waiting.id), Claimed)


@pytest.mark.parametrize("status", ["running", "stalled"])
def test_live_purge_in_another_branch_blocks_a_second_purge(db_session, project, status):
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="purge-admission",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        _purge_run(
            db_session,
            project,
            project_branch_id=branch.id,
            status=status,
            lease_token=uuid.uuid4(),
            lease_expires_at=utcnow() + timedelta(minutes=10),
        )
    waiting = _purge_run(db_session, project)
    assert isinstance(claim_mapping_purge_run(db_session, run_id=waiting.id), Refused)


@pytest.mark.parametrize("kind", ["materialization", "purge"])
def test_both_claim_paths_hold_the_same_transaction_lock(db_session, project, engine, kind):
    if kind == "materialization":
        run = _materialization(db_session, project, status="queued")
        claim = claim_materialization_run
    else:
        run = _purge_run(db_session, project)
        claim = claim_mapping_purge_run
    assert isinstance(claim(db_session, run_id=run.id), Claimed)
    with engine.connect() as competitor:
        assert (
            competitor.execute(
                text(
                    "SELECT pg_try_advisory_xact_lock("
                    "hashtextextended('tabular-materialization:global-admission', 0))"
                )
            ).scalar_one()
            is False
        )
        assert competitor.execute(
            text(
                "SELECT pg_try_advisory_xact_lock_shared("
                "hashtextextended('tabular-materialization:global-admission', 0))"
            )
        ).scalar_one() is (kind == "materialization")


def _live(**extra):
    return dict(
        status="running",
        lease_token=uuid.uuid4(),
        lease_expires_at=utcnow() + timedelta(minutes=10),
        **extra,
    )


@pytest.mark.parametrize("first_kind", ["materialization", "purge"])
def test_a_live_writer_of_another_tenant_never_blocks(db_session, project, first_kind):
    # Purge writes stay in their project and every purge statement is tenant
    # filtered, so a live writer elsewhere cannot conflict with this tenant.
    elsewhere = fair_project(db_session, uuid.uuid4(), project.owner_id)
    if first_kind == "materialization":
        _materialization(db_session, elsewhere, **_live())
        waiting = _purge_run(db_session, project)
        claim = claim_mapping_purge_run
    else:
        _purge_run(db_session, elsewhere, **_live())
        waiting = _materialization(db_session, project, status="queued")
        claim = claim_materialization_run
    assert isinstance(claim(db_session, run_id=waiting.id), Claimed)


def _purge_waiting_behind_a_live_materialization(db_session, project):
    _materialization(db_session, project, **_live())
    purge = _purge_run(db_session, project)
    refused = claim_mapping_purge_run(db_session, run_id=purge.id)
    db_session.commit()
    assert isinstance(refused, Refused)
    db_session.refresh(purge)
    assert purge.blocked_reason == BLOCKED_BEHIND_MATERIALIZATION
    return purge


def test_a_waiting_purge_makes_its_tenants_new_materializations_yield(db_session, project):
    _purge_waiting_behind_a_live_materialization(db_session, project)
    sibling = fair_project(db_session, project.tenant_id, project.owner_id)
    yielding = _materialization(db_session, sibling, status="queued")

    result = claim_materialization_run(db_session, run_id=yielding.id)
    db_session.commit()

    assert isinstance(result, Refused)
    db_session.refresh(yielding)
    assert yielding.blocked_reason == BLOCKED_YIELDING_TO_PURGE
    assert yielding.attempt_count == 0


def test_another_tenant_does_not_yield_to_a_waiting_purge(db_session, project):
    _purge_waiting_behind_a_live_materialization(db_session, project)
    elsewhere = fair_project(db_session, uuid.uuid4(), project.owner_id)
    outsider = _materialization(db_session, elsewhere, status="queued")

    assert isinstance(claim_materialization_run(db_session, run_id=outsider.id), Claimed)


@pytest.mark.parametrize("state", ["undelivered", "cancel_requested", "past_deadline"])
def test_only_a_delivered_live_purge_makes_writers_yield(db_session, project, state):
    # A purge no worker has received (its lane down, its offer lost) must not
    # stall its whole tenant; nor may one that is being cancelled or is past
    # its deadline.
    _materialization(db_session, project, **_live())
    fields: dict = {"blocked_reason": BLOCKED_BEHIND_MATERIALIZATION}
    if state == "undelivered":
        fields = {}
    elif state == "cancel_requested":
        fields["cancel_requested_at"] = utcnow()
    else:
        fields["deadline_at"] = utcnow() - timedelta(seconds=1)
    _purge_run(db_session, project, **fields)
    sibling = fair_project(db_session, project.tenant_id, project.owner_id)
    writer = _materialization(db_session, sibling, status="queued")

    assert isinstance(claim_materialization_run(db_session, run_id=writer.id), Claimed)
