"""Cleanup advances past retained evidence and resumes after a fenced page."""

import uuid

import pytest
from sqlalchemy import event, text
from sqlmodel import Session, col, select

from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.tabular_mapping.materialization.contribution_cleanup import (
    delete_stale_contribution_rows,
)
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping
from backend.tests.unit.apps.test_stage26_bounded_cleanup import _run


@pytest.mark.parametrize("interrupt", [False, True])
def test_cleanup_cursor_bounds_retained_prefix_and_restarts_after_commit(
    db_session: Session,
    project: Project,
    interrupt: bool,
) -> None:
    table, mapping = source_mapping(
        db_session, project, entity_type="shipment", identity_columns=["id"]
    )
    old = _run(db_session, project, table.id, mapping.id)
    current = _run(db_session, project, table.id, mapping.id)
    # Deliberately interleave unchanged and stale IDs so deleting a page alone
    # cannot remove its retained prefix from subsequent database scans.
    prefix = uuid.uuid4().int & ~255
    ids = [uuid.UUID(int=prefix + offset) for offset in range(1, 9)]
    for index, row_id in enumerate(ids):
        db_session.add(
            EntityTabularContribution(
                id=row_id,
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=current.id if index % 2 == 0 else old.id,
                row_key=str(index // 2),
            )
        )
    db_session.commit()
    selected = []

    def observe(state):
        if state.is_select:
            statement = str(state.statement)
            if statement.startswith("SELECT entity_tabular_contributions.id"):
                selected.append(state.statement.compile().params)

    checkpoints = 0

    def checkpoint():
        nonlocal checkpoints
        db_session.commit()
        checkpoints += 1
        if interrupt and checkpoints == 4:
            raise RuntimeError("simulated worker exit after durable page")

    def cleanup():
        return delete_stale_contribution_rows(
            db_session,
            mapping=mapping,
            tenant_id=project.tenant_id,
            run=current,
            predecessor_mapping_ids=[],
            predecessor_relationship_mapping_ids=[],
            page_size=1,
            phase_checkpoint=checkpoint,
        )

    event.listen(db_session, "do_orm_execute", observe)
    try:
        if interrupt:
            with pytest.raises(RuntimeError, match="simulated worker exit"):
                cleanup()
            assert cleanup() == 2
        else:
            assert cleanup() == 4
    finally:
        event.remove(db_session, "do_orm_execute", observe)

    cursors = [
        next((value for value in params.values() if value in ids), None) for params in selected
    ]
    assert cursors == (
        [None, ids[0], ids[1], ids[2], None, ids[0], ids[2], ids[4], ids[5], ids[6], ids[7]]
        if interrupt
        else [None, *ids]
    )
    assert checkpoints == (10 if interrupt else 8)
    remaining = list(
        db_session.scalars(
            select(EntityTabularContribution.id)
            .where(
                col(EntityTabularContribution.mapping_id) == mapping.id,
            )
            .order_by(col(EntityTabularContribution.id))
        )
    )
    assert remaining == ids[::2]


@pytest.mark.parametrize("cancel_at", [None, 0, 1])
def test_cleanup_reports_before_query_and_after_fenced_pages(db_session, project, cancel_at):
    table, mapping = source_mapping(
        db_session, project, entity_type="parcel", identity_columns=["id"]
    )
    old = _run(db_session, project, table.id, mapping.id)
    current = _run(db_session, project, table.id, mapping.id)
    records = [
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=old.id,
            row_key=str(index),
        )
        for index in range(3)
    ]
    db_session.add_all(records)
    db_session.commit()
    reports, selections, commits = [], [], []

    def progress(stage, completed, total):
        assert stage == "cleaning_record_sources"
        assert total is None
        assert completed <= len(commits)
        reports.append(completed)
        if completed == cancel_at:
            raise RuntimeError("cancelled cleanup")

    def observe(state):
        if state.is_select and str(state.statement).startswith(
            "SELECT entity_tabular_contributions.id"
        ):
            assert reports, "long query began before publishing its phase"
            selections.append(True)

    def checkpoint():
        db_session.commit()
        commits.append(True)

    def cleanup():
        return delete_stale_contribution_rows(
            db_session,
            mapping=mapping,
            tenant_id=project.tenant_id,
            run=current,
            predecessor_mapping_ids=[],
            predecessor_relationship_mapping_ids=[],
            page_size=1,
            phase_checkpoint=checkpoint,
            progress_callback=progress,
        )

    event.listen(db_session, "do_orm_execute", observe)
    try:
        if cancel_at is None:
            assert cleanup() == 3
        else:
            with pytest.raises(RuntimeError, match="cancelled cleanup"):
                cleanup()
    finally:
        event.remove(db_session, "do_orm_execute", observe)
    assert reports == sorted(reports)
    assert len(commits) == (3 if cancel_at is None else cancel_at)
    if cancel_at == 0:
        assert selections == []
    remaining = list(
        db_session.scalars(
            select(EntityTabularContribution.id).where(
                col(EntityTabularContribution.mapping_id) == mapping.id
            )
        )
    )
    assert len(remaining) == 3 - len(commits)
    if cancel_at is None:
        assert reports[-1] == 3


def test_cleanup_progress_accumulates_across_predecessor_statements(db_session, project):
    mappings, runs = [], []
    for index in range(3):
        table, mapping = source_mapping(
            db_session, project, entity_type=f"parcel{index}", identity_columns=["id"]
        )
        old = _run(db_session, project, table.id, mapping.id)
        db_session.add(
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=old.id,
                row_key="stale",
            )
        )
        mappings.append(mapping)
        runs.append(old)
    current = _run(db_session, project, mappings[0].datatable_id, mappings[0].id)
    db_session.commit()
    progress = []
    assert (
        delete_stale_contribution_rows(
            db_session,
            mapping=mappings[0],
            tenant_id=project.tenant_id,
            run=current,
            predecessor_mapping_ids=[mappings[1].id, mappings[2].id],
            predecessor_relationship_mapping_ids=[],
            phase_checkpoint=db_session.commit,
            page_size=1,
            progress_callback=lambda stage, count, total: progress.append(count),
        )
        == 3
    )
    assert progress == sorted(progress)
    assert set(progress) == {0, 1, 2, 3}


def test_bounded_pages_preserve_generation_keys_and_foreign_branch(db_session, project):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch
    from backend.models.projects.projects import Project
    from backend.models.tables.tabular_materialization_scratch import (
        TabularMaterializationRunEntity,
        TabularMaterializationRunKey,
    )

    table, mapping = source_mapping(
        db_session, project, entity_type="bounded", identity_columns=["id"]
    )
    old = _run(db_session, project, table.id, mapping.id)
    current = _run(db_session, project, table.id, mapping.id)
    generation = uuid.uuid4()
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="other")
    db_session.add(branch)
    db_session.flush()
    foreign = Project(name="foreign", tenant_id=project.tenant_id, owner_id=project.owner_id)
    db_session.add(foreign)
    db_session.flush()
    records = []
    for index in range(6):
        record = EntityTabularContribution(
            id=uuid.UUID(int=index),
            tenant_id=project.tenant_id,
            project_id=foreign.id if index == 5 else project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=old.id,
            row_key="same",
            project_branch_id=branch.id if index == 4 else None,
        )
        with selected_branch_scope(branch.id if index == 4 else None):
            db_session.add(record)
            db_session.flush()
        records.append(record)
    db_session.add(
        TabularMaterializationRunEntity(
            run_id=current.id,
            generation=generation,
            ordinal=0,
            row_key="same",
            entity_id=uuid.uuid4(),
            contribution_id=records[0].id,
        )
    )
    db_session.add(
        TabularMaterializationRunKey(
            run_id=current.id, generation=generation, kind="contribution_id", key=str(records[1].id)
        )
    )
    db_session.add(
        TabularMaterializationRunEntity(
            run_id=current.id,
            generation=uuid.uuid4(),
            ordinal=0,
            row_key="same",
            entity_id=uuid.uuid4(),
            contribution_id=records[2].id,
        )
    )
    db_session.commit()
    assert (
        delete_stale_contribution_rows(
            db_session,
            mapping=mapping,
            tenant_id=project.tenant_id,
            run=current,
            predecessor_mapping_ids=[],
            predecessor_relationship_mapping_ids=[],
            active_run_generation=generation,
            phase_checkpoint=db_session.commit,
            page_size=1,
        )
        == 2
    )
    for index in range(6):
        with selected_branch_scope(branch.id if index == 4 else None):
            present = db_session.get(EntityTabularContribution, uuid.UUID(int=index)) is not None
            assert present == (index in (0, 1, 4, 5))


def test_synchronous_cleanup_reaches_stale_row_after_retained_pages(db_session, project):
    table, mapping = source_mapping(
        db_session, project, entity_type="single-stale", identity_columns=["id"]
    )
    old = _run(db_session, project, table.id, mapping.id)
    current = _run(db_session, project, table.id, mapping.id)
    for index in range(4):
        db_session.add(
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=old.id if index == 3 else current.id,
                row_key=str(index),
            )
        )
    db_session.commit()
    assert (
        delete_stale_contribution_rows(
            db_session,
            mapping=mapping,
            tenant_id=project.tenant_id,
            run=current,
            predecessor_mapping_ids=[],
            predecessor_relationship_mapping_ids=[],
            page_size=1,
        )
        == 1
    )


def test_superseded_mapping_rows_delete_in_physical_pages(db_session, project):
    table, mapping = source_mapping(
        db_session, project, entity_type="current", identity_columns=["id"]
    )
    _, superseded = source_mapping(db_session, project, entity_type="old", identity_columns=["id"])
    old = _run(db_session, project, table.id, superseded.id)
    for index in range(7):
        db_session.add(
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=superseded.id,
                materialization_run_id=old.id,
                row_key=f"row-{index}",
            )
        )
    current = _run(db_session, project, table.id, mapping.id)
    db_session.commit()
    deletes, progress = [], []

    def observe(state):
        if str(state.statement).lstrip().startswith("DELETE FROM entity_tabular_contributions"):
            deletes.append(str(state.statement))

    event.listen(db_session, "do_orm_execute", observe)
    try:
        deleted = delete_stale_contribution_rows(
            db_session,
            mapping=mapping,
            tenant_id=project.tenant_id,
            run=current,
            # Production passes the same ids in both lists; the whole-mapping
            # delete must subsume the relationship-only paging pass.
            predecessor_mapping_ids=[superseded.id],
            predecessor_relationship_mapping_ids=[superseded.id],
            phase_checkpoint=db_session.commit,
            page_size=1,
            progress_callback=lambda stage, count, total: progress.append(count),
        )
    finally:
        event.remove(db_session, "do_orm_execute", observe)
    assert deleted == 7
    # One page deletes all seven rows; the second, empty page ends the loop.
    assert len(deletes) == 2
    assert progress[-1] == 7
    remaining = db_session.exec(
        select(EntityTabularContribution).where(
            col(EntityTabularContribution.mapping_id) == superseded.id
        )
    ).all()
    assert remaining == []
    assert str(db_session.execute(text("SHOW enable_indexscan")).scalar()) == "on"
