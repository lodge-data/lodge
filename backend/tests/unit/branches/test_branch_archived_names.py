"""Retained historical records do not claim live names during a merge."""

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import insert

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelAsset
from backend.models.project_branches import ProjectBranch
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches.branch_checks_regular import _regular_checks_for_entries


def _datatable(row_id, user) -> dict:
    return dict(pg_table_name=f"archive_name_{row_id.hex}", display_name="Shared name")


def _model(_row_id, user) -> dict:
    # Main keeps one active model per name (uq_model_assets_project_name_active).
    return dict(
        name="Shared name",
        task_type="classification",
        target_column="label",
        input_schema={},
        output_schema={},
        training_spec={},
        release_policy={},
        created_by=user.id,
        updated_by=user.id,
    )


_KINDS = {"datatable": (DataTable, _datatable), "model": (ModelAsset, _model)}


@pytest.mark.parametrize("kind", sorted(_KINDS))
@pytest.mark.parametrize("archived", [True, False])
@pytest.mark.parametrize("change_type", ["created", "updated"])
def test_retained_archive_does_not_reserve_live_name(
    db_session, project, admin_user, kind, archived, change_type
):
    model, columns = _KINDS[kind]
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="History")
    db_session.add(branch)
    db_session.flush()
    main_id, resource_id = uuid.uuid4(), uuid.uuid4()
    db_session.connection().execute(
        insert(model.__table__),
        [
            dict(
                id=row_id,
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=scope,
                archived_at=utcnow() if scope and archived else None,
                **columns(row_id, admin_user),
            )
            for row_id, scope in [(main_id, None), (resource_id, branch.id)]
        ],
    )
    entry = SimpleNamespace(
        resource_kind=kind,
        resource_id=resource_id,
        logical_resource_id=resource_id,
        display_name="Shared name",
        change_type=change_type,
        fingerprint="f" * 64,
        details={},
    )
    with project_branch_scope(branch.id):
        report, conflicts = _regular_checks_for_entries(
            db_session, branch, None, [entry], include_global_checks=False
        )
    names = next(c for c in report["checks"] if c["name"] == "no_live_name_conflicts")
    assert names["status"] == ("passed" if archived else "failed")
    assert any(c.reason == "name_taken_in_main" for c in conflicts) is not archived
