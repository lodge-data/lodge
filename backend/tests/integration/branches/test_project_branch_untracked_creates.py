"""Glossary terms, reports and operation types a branch creates reach Main.

The write guard named its tracked tables from the asset registry plus a short
hand-kept list, so these explicitly named kinds wrote no ledger row: no commit
carried them, merge never promoted them, and they stayed hidden on the merged
branch. ``repair_hidden_branch_rows`` promotes the rows that bug left behind.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.automation import Function
from backend.models.documents.reports import Report, ReportCreate
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.glossary.service import create_term, update_term
from backend.modules.project_branches.branches import set_change_staged
from backend.modules.reports.service import create_report
from backend.scripts.repairs.repair_hidden_branch_rows import apply_plan, plan_branch
from backend.tests.integration.branches.branch_merge_helpers import (
    commit_kinds,
    ledger_kinds,
    merge,
    new_branch,
)

pytestmark = pytest.mark.integration


def _operation_type(project: Project, name: str) -> OntologyOperationTypeDefinition:
    return OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.replace("_", " ").capitalize(),
        target_entity_type="ticket",
        parameter_schema={},
        effect_schema={},
    )


def _create_each_kind(session: Session, project: Project) -> dict[str, Any]:
    """One glossary term, report and operation type, created in the branch."""

    term = create_term(session, term="Churn", project_id=project.id, tenant_id=project.tenant_id)
    report = create_report(session, project.id, ReportCreate(title="Weekly churn"))
    operation_type = _operation_type(project, "escalate_ticket")
    session.add(operation_type)
    session.flush()
    return {"glossary_term": term, "report": report, "ontology_operation": operation_type}


_MODELS: dict[str, Any] = {
    "glossary_term": GlossaryTerm,
    "report": Report,
    "ontology_operation": OntologyOperationTypeDefinition,
}


def _label(session: Session, kind: str, row_id: uuid.UUID) -> uuid.UUID | None:
    model = _MODELS[kind]
    row = session.exec(
        select(model)
        .where(col(model.id) == row_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    return row.project_branch_id


def test_each_kind_created_in_a_branch_is_tracked_committed_and_merged(
    db_session: Session, project: Project
) -> None:
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        ids = {kind: row.id for kind, row in _create_each_kind(db_session, project).items()}
        db_session.commit()

    ledger = ledger_kinds(db_session, branch)
    assert {kind: ledger.get(row_id) for kind, row_id in ids.items()} == {
        kind: kind for kind in ids
    }
    commit_kinds(db_session, branch, set(ids))
    merge(db_session, branch)

    assert {kind: _label(db_session, kind, row_id) for kind, row_id in ids.items()} == {
        kind: None for kind in ids
    }


def test_editing_a_branch_created_term_records_the_edit(
    db_session: Session, project: Project
) -> None:
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        term = create_term(
            db_session, term="Churn", project_id=project.id, tenant_id=project.tenant_id
        )
        db_session.commit()
        change = db_session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == branch.id)
            .where(ProjectBranchChange.resource_id == term.id)
        ).one()
        set_change_staged(
            db_session, branch=branch, change_id=change.id, staged=True, actor_id=None
        )
        db_session.commit()
        staged_fingerprint = change.after_fingerprint

        update_term(db_session, term.id, definition="Customers lost", tenant_id=project.tenant_id)
        db_session.commit()
        db_session.refresh(change)

    # The edit is branch work the staged selection has not seen yet.
    assert change.staged is False
    assert change.after_fingerprint != staged_fingerprint
    assert change.resource_kind == "glossary_term"


def _merged_branch_with_hidden_rows(
    session: Session, project: Project
) -> tuple[ProjectBranch, dict[str, uuid.UUID]]:
    """A merged branch holding rows created before these kinds were tracked."""

    branch = new_branch(session, project)
    with project_branch_scope(branch.id):
        ids = {kind: row.id for kind, row in _create_each_kind(session, project).items()}
        session.add(
            Function(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="normalize",
                source_code="def run(rows):\n    return rows\n",
            )
        )
        session.commit()
    # What the old write guard left: no ledger row for these kinds. Raw SQL,
    # because ORM DML from Main is fenced away from branch ledger rows.
    session.connection().execute(
        text(
            "DELETE FROM project_branch_changes "
            "WHERE branch_id = :branch AND resource_id = ANY(:ids)"
        ),
        {"branch": branch.id, "ids": list(ids.values())},
    )
    session.commit()
    commit_kinds(session, branch, {"function"})
    merge(session, branch)
    session.refresh(branch)
    assert branch.merged_at is not None
    assert {kind: _label(session, kind, row_id) for kind, row_id in ids.items()} == {
        kind: branch.id for kind in ids
    }
    return branch, ids


def test_repair_dry_run_plans_the_hidden_rows_without_writing(
    db_session: Session, project: Project
) -> None:
    branch, ids = _merged_branch_with_hidden_rows(db_session, project)

    plan = plan_branch(db_session, branch)

    assert {(item.kind, item.resource_id) for item in plan} == {
        (kind, row_id) for kind, row_id in ids.items()
    }
    assert all(item.skip_reason is None and not item.applied for item in plan)
    db_session.rollback()
    assert _label(db_session, "report", ids["report"]) == branch.id


def test_repair_apply_promotes_hidden_rows_and_skips_a_name_main_took(
    db_session: Session, project: Project
) -> None:
    branch, ids = _merged_branch_with_hidden_rows(db_session, project)
    # Main created its own term with the same name after the merge.
    create_term(db_session, term="Churn", project_id=project.id, tenant_id=project.tenant_id)
    db_session.commit()

    plan = plan_branch(db_session, branch)
    apply_plan(db_session, branch, plan)
    db_session.commit()

    outcome = {item.kind: (item.applied, item.skip_reason) for item in plan}
    assert outcome["report"] == (True, None)
    assert outcome["ontology_operation"] == (True, None)
    assert outcome["glossary_term"][0] is False
    assert "Main already has a glossary_term named 'Churn'" in str(outcome["glossary_term"][1])
    assert _label(db_session, "report", ids["report"]) is None
    assert _label(db_session, "ontology_operation", ids["ontology_operation"]) is None
    assert _label(db_session, "glossary_term", ids["glossary_term"]) == branch.id
    # Idempotent: a second pass finds only the row it had to leave.
    assert [item.kind for item in plan_branch(db_session, branch)] == ["glossary_term"]
