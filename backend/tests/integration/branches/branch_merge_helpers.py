"""Commit and merge a project branch through the worker path in tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    set_change_staged,
    stage_changes,
)
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_working_copy_change,
)
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.modules.project_branches.stage_state import uncommitted_changes
from backend.tests.support.branch_worker import branch_worker_scope


def data_table(
    project: Project,
    name: str,
    *,
    project_branch_id: uuid.UUID | None = None,
) -> DataTable:
    """Create a minimal table record for branch storage contracts."""
    return DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=project_branch_id,
        display_name=name,
        pg_table_name=f"branch_contract_{uuid.uuid4().hex[:16]}",
        columns=[{"name": "value", "type": "text"}],
        row_count=1,
        source_filename="contract.csv",
    )


def new_branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"authored-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def ledger_kinds(session: Session, branch: ProjectBranch) -> dict[uuid.UUID, str]:
    return {
        change.resource_id: change.resource_kind
        for change in session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == branch.id)
            .execution_options(include_all_project_branches=True)
        ).all()
    }


def commit_kinds(session: Session, branch: ProjectBranch, kinds: set[str]) -> None:
    """Stage exactly the branch's changes of ``kinds`` and commit them."""

    with project_branch_scope(branch.id):
        changes = session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == branch.id)
            .where(col(ProjectBranchChange.resource_kind).in_(kinds))
            .execution_options(include_all_project_branches=True)
        ).all()
        assert changes, f"no {sorted(kinds)} changes recorded"
        for change in changes:
            set_change_staged(
                session, branch=branch, change_id=change.id, staged=True, actor_id=None
            )
        commit_staged_changes(session, branch=branch, actor_id=None, message="Authored work")
        session.commit()


def merge(session: Session, branch: ProjectBranch) -> dict[str, Any]:
    """Merge the commit, leaving what ``commit_kinds`` did not commit out, as asked."""

    merge_run = enqueue_branch_run(
        session,
        branch=branch,
        action="merge",
        actor_id=None,
        leave_uncommitted=uncommitted_changes(session, branch.id, example_limit=0)[0] or None,
    )
    claimed = claim_branch_run(session, run_id=merge_run.id)
    assert claimed is not None
    with branch_worker_scope(session):
        report = execute_branch_run(session, run=claimed)
        complete_branch_run(session, run=claimed, lease_token=claimed.lease_token, report=report)
    session.expire_all()
    return report


def graph_entity(project: Project, name: str, **values: Any) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        aliases=[],
        properties={},
        source_locator={"url": f"https://example.test/{name}"},
        **values,
    )


def stats_mapping(session: Session, project: Project) -> tuple[DataTable, TabularOntologyMapping]:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Stats",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[],
        source_filename="stats.csv",
    )
    session.add(table)
    session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        name="Stats mapping",
        schema_fingerprint="schema",
        mapping_config={},
    )
    session.add(mapping)
    session.commit()
    return table, mapping


def edit_main_entity(session: Session, main: Entity, **properties: Any) -> Entity:
    working = ensure_working_copy(
        session, main, resource_kind="entity", display_name=main.canonical_name
    )
    working.properties = properties
    session.add(working)
    record_working_copy_change(
        session, working, resource_kind="entity", display_name=main.canonical_name
    )
    return working


def commit_everything(session: Session, branch: ProjectBranch) -> None:
    changes = session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch.id)
        .execution_options(include_all_project_branches=True)
    ).all()
    assert changes, "the branch recorded no changes"
    stage_changes(session, branch=branch, changes=changes, staged=True, actor_id=None)
    commit_staged_changes(session, branch=branch, actor_id=None, message="Graph work")
    session.commit()


def materialization_run(
    project: Project, branch: ProjectBranch, table: DataTable, mapping: TabularOntologyMapping
) -> TabularOntologyMaterializationRun:
    return TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="schema",
        status="completed",
    )


def raw_label(session: Session, table: str, row_id: uuid.UUID) -> uuid.UUID | None:
    return session.execute(
        text(f"SELECT project_branch_id FROM {table} WHERE id = :id"), {"id": row_id}
    ).scalar_one()


__all__ = [
    "commit_everything",
    "commit_kinds",
    "edit_main_entity",
    "graph_entity",
    "ledger_kinds",
    "materialization_run",
    "merge",
    "new_branch",
    "raw_label",
    "stats_mapping",
]
