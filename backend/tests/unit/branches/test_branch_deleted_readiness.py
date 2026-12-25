"""Deletion entries must not be validated as new live resources."""

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import insert

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches.branch_checks_regular import _regular_checks_for_entries


@pytest.mark.parametrize("change_type", ["deleted", "created"])
def test_deleted_entity_does_not_require_live_provenance_or_reserve_name(
    db_session, project, change_type
):
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Deletion")
    db_session.add(branch)
    db_session.flush()
    main_id, branch_id = uuid.uuid4(), uuid.uuid4()
    db_session.connection().execute(
        insert(Entity.__table__),
        [
            dict(
                id=row_id,
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=scope,
                entity_type="person",
                canonical_name="Shared name",
                archived_at=utcnow() if scope and change_type == "deleted" else None,
            )
            for row_id, scope in [(main_id, None), (branch_id, branch.id)]
        ],
    )
    entry = SimpleNamespace(
        resource_kind="entity",
        resource_id=branch_id,
        logical_resource_id=branch_id,
        display_name="Shared name",
        change_type=change_type,
        fingerprint="f" * 64,
        details={},
    )
    with project_branch_scope(branch.id):
        report, _ = _regular_checks_for_entries(
            db_session, branch, None, [entry], include_global_checks=False
        )
    checks = {item["name"]: item for item in report["checks"]}
    expected = "passed" if change_type == "deleted" else "failed"
    assert checks["entity_provenance"]["status"] == expected
    assert checks["no_live_name_conflicts"]["status"] == "passed"
    assert checks["commit_matches_worktree"]["status"] == "failed"
    if change_type == "deleted":
        entry.logical_resource_id = main_id
        entry.details = {"base_fingerprint": "outdated"}
        with project_branch_scope(branch.id):
            report, conflicts = _regular_checks_for_entries(
                db_session, branch, None, [entry], include_global_checks=False
            )
        checks = {item["name"]: item for item in report["checks"]}
        assert checks["main_has_not_diverged"]["status"] == "failed"
        assert any(item.reason == "main_diverged" for item in conflicts)


@pytest.mark.parametrize("change_type", ["deleted", "created"])
@pytest.mark.parametrize("kind", ["relationship", "datatable"])
def test_deleted_outputs_do_not_require_live_payload(db_session, project, change_type, kind):
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Outputs")
    db_session.add(branch)
    db_session.flush()
    resource_id = uuid.uuid4()
    common = dict(
        id=resource_id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=branch.id,
    )
    if kind == "datatable":
        db_session.connection().execute(
            insert(DataTable.__table__),
            dict(**common, display_name="Empty", pg_table_name=f"probe_{resource_id.hex}"),
        )
        check_names = ["structured_outputs", "table_provenance"]
    else:
        endpoints = [uuid.uuid4(), uuid.uuid4()]
        db_session.connection().execute(
            insert(Entity.__table__),
            [
                dict(
                    id=endpoint,
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    entity_type="person",
                    canonical_name=str(endpoint),
                )
                for endpoint in endpoints
            ],
        )
        db_session.connection().execute(
            insert(EntityRelationship.__table__),
            dict(
                **common,
                from_entity_id=endpoints[0],
                to_entity_id=endpoints[1],
                relationship_type="knows",
            ),
        )
        check_names = ["relationship_provenance"]
    entry = SimpleNamespace(
        resource_kind=kind,
        resource_id=resource_id,
        logical_resource_id=resource_id,
        display_name="Output",
        change_type=change_type,
        fingerprint="f" * 64,
        details={},
    )
    with project_branch_scope(branch.id):
        report, _ = _regular_checks_for_entries(
            db_session, branch, None, [entry], include_global_checks=False
        )
    checks = {item["name"]: item for item in report["checks"]}
    for name in check_names:
        assert checks[name]["status"] == ("passed" if change_type == "deleted" else "failed")
