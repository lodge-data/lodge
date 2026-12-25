from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches.branch_checks import branch_checks
from backend.modules.project_branches.branch_checks_bulk_graph import (
    should_use_bulk_graph_checks,
)
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    latest_branch_commit,
    record_branch_change,
    set_change_staged,
)


def _branch(db_session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Bulk check branch",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    db_session.add(branch)
    db_session.flush()
    return branch


def _commit_resource(
    db_session: Session,
    *,
    branch: ProjectBranch,
    kind: str,
    resource_id,
    display_name: str,
) -> None:
    with project_branch_scope(branch.id):
        change = record_branch_change(
            db_session,
            project_id=branch.project_id,
            tenant_id=branch.tenant_id,
            resource_kind=kind,
            resource_id=resource_id,
            display_name=display_name,
        )
    assert change is not None
    set_change_staged(
        db_session,
        branch=branch,
        change_id=change.id,
        staged=True,
        actor_id=None,
    )
    commit_staged_changes(
        db_session,
        branch=branch,
        actor_id=None,
        message=f"Commit {kind}",
    )


def _check_status(checks: dict, name: str) -> str:
    return next(item["status"] for item in checks["checks"] if item["name"] == name)


def test_bulk_checks_reject_entity_without_evidence(
    db_session: Session,
    project: Project,
) -> None:
    branch = _branch(db_session, project)
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        entity_type="athlete",
        canonical_name="Unproven athlete",
    )
    with project_branch_scope(branch.id):
        db_session.add(entity)
        db_session.flush()
    _commit_resource(
        db_session,
        branch=branch,
        kind="entity",
        resource_id=entity.id,
        display_name=entity.canonical_name,
    )
    commit = latest_branch_commit(db_session, branch)
    assert commit is not None
    assert should_use_bulk_graph_checks(db_session, commit=commit)
    db_session.execute(
        text(
            "UPDATE entities SET source_asset_id=NULL, source_mapping_id=NULL, "
            "source_locator=NULL, source_documents=ARRAY[]::varchar[] "
            "WHERE id=(SELECT resource_id FROM project_branch_commit_entries "
            "WHERE branch_id=:branch_id AND resource_kind='entity' LIMIT 1)"
        ),
        {"branch_id": branch.id},
    )

    checks = branch_checks(db_session, branch)

    assert _check_status(checks, "entity_provenance") == "failed", checks["checks"]
    assert checks["ready"] is False


@pytest.mark.parametrize("archived", [False, True])
def test_bulk_checks_preserve_independent_same_name_entities(
    db_session: Session,
    project: Project,
    archived: bool,
) -> None:
    main = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="athlete",
        canonical_name="Shared athlete",
        source_locator={"source": "main"},
    )
    db_session.add(main)
    branch = _branch(db_session, project)
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        entity_type="athlete",
        canonical_name=main.canonical_name,
        source_locator={"source": "branch"},
        archived_at=datetime.now(timezone.utc) if archived else None,
    )
    with project_branch_scope(branch.id):
        db_session.add(entity)
        db_session.flush()
    _commit_resource(
        db_session,
        branch=branch,
        kind="entity",
        resource_id=entity.id,
        display_name=entity.canonical_name,
    )

    checks = branch_checks(db_session, branch)

    assert _check_status(checks, "no_live_name_conflicts") == "passed"


def test_bulk_checks_reject_relationship_with_uncommitted_endpoints(
    db_session: Session,
    project: Project,
) -> None:
    branch = _branch(db_session, project)
    endpoints = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="athlete",
            canonical_name=f"Endpoint {index}",
            source_locator={"row": index},
        )
        for index in range(2)
    ]
    with project_branch_scope(branch.id):
        db_session.add_all(endpoints)
        db_session.flush()
        relationship = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            from_entity_id=endpoints[0].id,
            to_entity_id=endpoints[1].id,
            relationship_type="teammate",
            source_locator={"row": 1},
        )
        db_session.add(relationship)
        db_session.flush()
    _commit_resource(
        db_session,
        branch=branch,
        kind="relationship",
        resource_id=relationship.id,
        display_name=relationship.relationship_type,
    )

    checks = branch_checks(db_session, branch)

    assert checks["ready"] is False
    assert _check_status(checks, "relationship_endpoints") == "failed"


def test_bulk_checks_auto_skip_a_graph_tombstone_already_absent_from_main(
    db_session: Session,
    project: Project,
) -> None:
    branch = _branch(db_session, project)
    missing_relationship_id = uuid.uuid4()
    with project_branch_scope(branch.id):
        change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="relationship",
            resource_id=missing_relationship_id,
            display_name="obsolete relationship",
            change_type="deleted",
            details={"relationship_type": "obsolete"},
        )
    assert change is not None
    set_change_staged(
        db_session,
        branch=branch,
        change_id=change.id,
        staged=True,
        actor_id=None,
    )
    commit_staged_changes(
        db_session,
        branch=branch,
        actor_id=None,
        message="Commit relationship tombstone",
    )

    checks = branch_checks(db_session, branch)

    assert checks["ready"] is True, checks["checks"]
    assert checks["conflict_summary"] == {
        "total": 1,
        "auto_skippable": 1,
        "by_reason": {"already_absent_from_main": 1},
    }


def test_large_uncommitted_worktree_counts_without_full_ledger(
    db_session: Session,
    project: Project,
) -> None:
    branch = _branch(db_session, project)
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        display_name="Committed source",
        pg_table_name=f"test_source_{uuid.uuid4().hex[:12]}",
        columns=[{"name": "name", "type": "text"}],
        row_count=1,
        source_filename="source.csv",
    )
    with project_branch_scope(branch.id):
        db_session.add(table)
        db_session.flush()
    _commit_resource(
        db_session,
        branch=branch,
        kind="datatable",
        resource_id=table.id,
        display_name=table.display_name,
    )
    with project_branch_scope(branch.id):
        for index in range(2):
            entity = Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                entity_type="athlete",
                canonical_name=f"Uncommitted athlete {index}",
                source_locator={"row": index},
            )
            db_session.add(entity)
            db_session.flush()
            record_branch_change(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                resource_kind="entity",
                resource_id=entity.id,
                display_name=entity.canonical_name,
            )

    checks = branch_checks(db_session, branch)

    # The two uncommitted entities are the only obstacle: a merge leaves them
    # out only when asked to for that count.
    failed = [check for check in checks["checks"] if check["status"] != "passed"]
    assert [(check["name"], check["count"]) for check in failed] == [("all_changes_committed", 2)]
    assert checks["committed_count"] == 1
    assert checks["untracked_count"] == 2
