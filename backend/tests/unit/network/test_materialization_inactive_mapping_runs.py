"""A superseded or retired mapping's queued run must not spend the worker slot.

The shared single-slot materialization worker once claimed a run for a mapping
that newer versions had already superseded, while live mappings waited behind
it.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.runtime import Claimed, Refused, delivery_outcome
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.async_runs import (
    claim_materialization_run,
    enqueue_materialization_run,
)
from backend.modules.ontology.tabular_mapping.approval.core import _supersede
from backend.modules.ontology.tabular_mapping.retirement import retire_tabular_mapping
from backend.modules.ontology.tabular_mapping.sources.health import (
    deactivate_unreadable_active_mappings,
)
from backend.tests.unit.tabular.test_async_materialization import _fixture
from backend.tests.unit.tabular.test_tabular_source_health import _seed_unreadable_mapping


def _queued_run(session: Session, project: Project, mapping, table):
    run = enqueue_materialization_run(
        session, mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None
    )
    session.commit()
    return run


def _reload(session: Session, run_id: uuid.UUID) -> TabularOntologyMaterializationRun:
    session.expire_all()
    run = session.get(TabularOntologyMaterializationRun, run_id)
    assert run is not None
    return run


def test_superseding_a_mapping_cancels_its_queued_run(
    db_session: Session, project: Project
) -> None:
    mapping, table = _fixture(db_session, project)
    run = _queued_run(db_session, project, mapping, table)

    _supersede(db_session, mapping, actor_id=None)
    db_session.commit()

    cancelled = _reload(db_session, run.id)
    assert cancelled.status == "cancelled"
    assert cancelled.completed_at is not None
    assert "mapping version 1 is superseded" in (cancelled.error or "")


def test_retiring_a_mapping_cancels_its_queued_run(db_session: Session, project: Project) -> None:
    mapping, table = _fixture(db_session, project)
    run = _queued_run(db_session, project, mapping, table)

    retire_tabular_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=None,
        confirm_mapping_name=mapping.name,
    )
    db_session.commit()

    cancelled = _reload(db_session, run.id)
    assert cancelled.status == "cancelled"
    assert "is retired" in (cancelled.error or "")


def test_deactivating_an_unreadable_source_cancels_its_queued_run(
    db_session: Session, project: Project
) -> None:
    mapping = _seed_unreadable_mapping(db_session, project)
    table = db_session.get(DataTable, mapping.datatable_id)
    run = _queued_run(db_session, project, mapping, table)

    result = deactivate_unreadable_active_mappings(db_session, project=project, actor_id=None)
    db_session.commit()

    assert result["deactivated_mappings"] == 1
    assert _reload(db_session, run.id).status == "cancelled"


def test_a_running_run_of_a_superseded_mapping_finishes(
    db_session: Session, project: Project
) -> None:
    mapping, table = _fixture(db_session, project)
    run = _queued_run(db_session, project, mapping, table)
    assert isinstance(claim_materialization_run(db_session, run_id=run.id), Claimed)
    db_session.commit()

    _supersede(db_session, mapping, actor_id=None)
    db_session.commit()

    running = _reload(db_session, run.id)
    assert running.status == "running"
    assert running.cancel_requested_at is None


def test_other_mappings_keep_their_queued_runs(db_session: Session, project: Project) -> None:
    mapping, table = _fixture(db_session, project)
    other, other_table = _fixture(db_session, project)
    _queued_run(db_session, project, mapping, table)
    sibling = _queued_run(db_session, project, other, other_table)

    _supersede(db_session, mapping, actor_id=None)
    db_session.commit()

    assert _reload(db_session, sibling.id).status == "queued"


def test_claim_cancels_a_delivered_run_whose_mapping_became_inactive(
    db_session: Session, project: Project
) -> None:
    # A status change that bypassed the approval and retirement paths (a
    # branch merge promoting a supersede) leaves the run queued in the broker.
    mapping, table = _fixture(db_session, project)
    run = _queued_run(db_session, project, mapping, table)
    mapping.status = "superseded"
    db_session.add(mapping)
    db_session.commit()
    delivery_outcome.reset()

    result = claim_materialization_run(db_session, run_id=run.id)
    db_session.commit()

    assert isinstance(result, Refused)
    assert not result.reoffer
    # The Job treats the delivery as a no-op instead of spending its budget.
    assert delivery_outcome.refused_only()
    cancelled = _reload(db_session, run.id)
    assert cancelled.status == "cancelled"
    assert cancelled.first_claimed_at is None
    assert cancelled.attempt_count == 0


def test_claim_of_an_active_mapping_run_is_unchanged(db_session: Session, project: Project) -> None:
    mapping, table = _fixture(db_session, project)
    run = _queued_run(db_session, project, mapping, table)

    assert isinstance(claim_materialization_run(db_session, run_id=run.id), Claimed)


def test_branch_supersede_of_a_main_mapping_keeps_mains_queued_run(
    db_session: Session, project: Project
) -> None:
    mapping, table = _fixture(db_session, project)
    main_run = _queued_run(db_session, project, mapping, table)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()

    with selected_branch_scope(branch.id):
        _supersede(db_session, mapping, actor_id=None)
        db_session.commit()

    # Main keeps materializing its mapping until the branch merges.
    assert _reload(db_session, main_run.id).status == "queued"


def test_main_supersede_cancels_inherited_mapping_runs_in_their_own_branches(
    db_session: Session, project: Project
) -> None:
    mapping, table = _fixture(db_session, project)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        run = _queued_run(db_session, project, mapping, table)
        run_id = run.id
    _supersede(db_session, mapping, actor_id=None)
    db_session.commit()
    with selected_branch_scope(branch.id):
        assert _reload(db_session, run_id).status == "cancelled"
