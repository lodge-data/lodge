"""Datatable and workflow-automation forks rebase field by field.

Both forks recorded only ``base_fingerprint``. Once Main moved, rebase could
not tell a branch edit from a Main edit and refused the change, leaving a
whole-row keep-branch/keep-main choice as the only way through. They now record
the branch point snapshot like every other fork, so an edit on the branch copy
and an unrelated edit on Main both survive the rebase.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pandas as pd
import pytest
from sqlmodel import Session, select

from backend.core.ontology.branch_fingerprint import (
    fork_point_details,
    scoped_object_fingerprint,
    scoped_object_snapshot,
    snapshot_fingerprint,
)
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.ingestion.branching import require_branch_owned_table
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.pipelines import ManagedPipelineDefinition
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.managed_pipelines.definitions.branching import ensure_branch_owned
from backend.modules.project_branches.branch_checks import NAMED_MODELS
from backend.modules.project_branches.copy_on_write import record_working_copy_change
from backend.modules.project_branches.rebase import rebase_branch_edits
from backend.tests.support.isolated_reader_fixtures import (
    db_session as db_session,
)
from backend.tests.support.isolated_reader_fixtures import (
    engine as engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    owner_engine as owner_engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"fork-point-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def _change(session: Session, branch: ProjectBranch, working_id: uuid.UUID) -> ProjectBranchChange:
    session.expire_all()
    return session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch.id)
        .where(ProjectBranchChange.resource_id == working_id)
        .execution_options(include_all_project_branches=True)
    ).one()


def _assert_fork_point(change: ProjectBranchChange, main_snapshot: dict) -> None:
    assert change.details["base_snapshot"] == main_snapshot
    assert change.details["base_fingerprint"] == snapshot_fingerprint(main_snapshot)
    assert change.before_fingerprint == change.details["base_fingerprint"]


def _rebase(session: Session, branch: ProjectBranch):
    with selected_branch_scope(branch.id):
        outcomes = rebase_branch_edits(
            session, branch=branch, named_models=NAMED_MODELS, actor_id=None
        )
        session.commit()
    assert len(outcomes) == 1
    return outcomes[0]


def test_fork_point_details_is_the_snapshot_rebase_compares(
    db_session: Session, project: Project
) -> None:
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id, project_id=project.id, name="Snapshot"
    )
    db_session.add(definition)
    db_session.commit()
    assert fork_point_details(definition) == {
        "base_fingerprint": scoped_object_fingerprint(definition),
        "base_snapshot": scoped_object_snapshot(definition),
    }


def test_a_forked_datatable_rebases_field_by_field(db_session: Session, project: Project) -> None:
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Shipments",
        df=pd.DataFrame({"x": [1, 2]}),
        source_filename="shipments.csv",
    )
    db_session.commit()
    main_snapshot = scoped_object_snapshot(table)
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        working = require_branch_owned_table(db_session, branch, table, action="edit")
        db_session.commit()
        working_id = working.id
    _assert_fork_point(_change(db_session, branch, working_id), main_snapshot)

    # A later write from a new transaction merges details; the branch point stays.
    with selected_branch_scope(branch.id):
        working = db_session.get(DataTable, working_id)
        working.schema_overrides = {"x": {"type": "BIGINT"}}
        record_working_copy_change(
            db_session,
            working,
            resource_kind="datatable",
            display_name=working.display_name,
            details={"source": "schema_edit"},
        )
        db_session.commit()
    change = _change(db_session, branch, working_id)
    assert change.details["source"] == "schema_edit"
    _assert_fork_point(change, main_snapshot)

    main = db_session.get(DataTable, table.id)
    main.source_path = "s3://bucket/shipments.csv"
    db_session.add(main)
    db_session.commit()

    outcome = _rebase(db_session, branch)
    assert outcome.rebased is True
    assert outcome.reason is None
    assert outcome.conflicted == []
    assert outcome.adopted == ["source_path"]
    assert "schema_overrides" in outcome.kept
    with selected_branch_scope(branch.id):
        working = db_session.get(DataTable, working_id)
        assert working.source_path == "s3://bucket/shipments.csv"
        assert working.schema_overrides == {"x": {"type": "BIGINT"}}


def test_a_forked_workflow_automation_rebases_field_by_field(
    db_session: Session, project: Project
) -> None:
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Nightly sync",
        description="Main description",
    )
    db_session.add(definition)
    db_session.commit()
    main_snapshot = scoped_object_snapshot(definition)
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        working = ensure_branch_owned(db_session, definition, actor_id=None)
        db_session.commit()
        working_id = working.id
    _assert_fork_point(_change(db_session, branch, working_id), main_snapshot)

    # The write guard records this edit in a new transaction.
    with selected_branch_scope(branch.id):
        working = db_session.get(ManagedPipelineDefinition, working_id)
        working.description = "Branch description"
        db_session.add(working)
        db_session.commit()
    _assert_fork_point(_change(db_session, branch, working_id), main_snapshot)

    main = db_session.get(ManagedPipelineDefinition, definition.id)
    main.retry_policy = {"max_attempts": 5}
    db_session.add(main)
    db_session.commit()

    outcome = _rebase(db_session, branch)
    assert outcome.rebased is True
    assert outcome.reason is None
    assert outcome.conflicted == []
    assert outcome.adopted == ["retry_policy"]
    assert outcome.kept == ["description"]
    with selected_branch_scope(branch.id):
        working = db_session.get(ManagedPipelineDefinition, working_id)
        assert working.description == "Branch description"
        assert working.retry_policy == {"max_attempts": 5}
