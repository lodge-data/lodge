"""The actual merge preserves trained model receipts and original table floors."""

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.tables.ingestion.branch_snapshot import create_branch_snapshot
from backend.models.modeling.lifecycle import ModelAsset, ModelRun, ModelVersion
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.modeling.snapshot_access import capture_version, require_run, require_version
from backend.modules.project_branches.copy_on_write import record_working_copy_change
from backend.tests.integration.access.test_model_snapshot_access import model_case
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.branches.branch_merge_helpers import commit_kinds, merge, new_branch
from backend.tests.integration.tabular.test_governed_table_reader import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_governed_table_reader import world as world

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("copy_input", [False, True])
def test_merge_preserves_actual_run_and_derived_version_table_input_floors(
    world, monkeypatch, copy_input
):
    w = world
    w.grant(w.f.first, w.f.second)
    with Session(w.owner_engine) as owner:
        project = owner.get(Project, w.f.project)
        branch = new_branch(owner, project)
        branch_id = branch.id
        if copy_input:
            with (
                tenant_scope(w.f.tenant),
                principal_scope(w.f.principal),
                project_branch_scope(branch_id),
            ):
                working = create_branch_snapshot(owner, branch, owner.get(DataTable, w.table_id))
                input_table_id = working.id
        else:
            # Import these fixture bytes into the branch before the run starts.
            for table in ("data_tables", "data_table_transactions", "data_table_files"):
                key = "id" if table == "data_tables" else "datatable_id"
                owner.execute(
                    text(f"UPDATE {table} SET project_branch_id=:branch WHERE {key}=:id"),
                    {"branch": branch_id, "id": w.table_id},
                )
            input_table_id = w.table_id
        owner.commit()
    with model_case(
        w, monkeypatch, run_kind="train", branch_id=branch_id, table_id=input_table_id
    ) as case:
        with (
            tenant_scope(w.f.tenant),
            principal_scope(w.f.principal),
            project_branch_scope(branch_id),
            Session(w.engine) as reader,
        ):
            run = reader.get(ModelRun, case.run)
            before = require_run(reader, run)
            version = ModelVersion(
                model_id=case.model,
                project_id=w.f.project,
                tenant_id=w.f.tenant,
                project_branch_id=branch_id,
                version=1,
                state="candidate",
                runtime_kind="approved_custom",
                source_kind="training_run",
                training_run_id=run.id,
                artifact_key="bundle",
                artifact_sha256="a" * 64,
                artifact_size_bytes=1,
                manifest_key="manifest",
                manifest_sha256="b" * 64,
                environment_lock_key="environment",
                environment_lock_sha256="c" * 64,
                input_schema={},
                output_schema={},
                metrics_summary={},
                training_summary={},
                created_by=run.requested_by,
            )
            reader.add(version)
            reader.flush()
            capture_version(reader, version)
            version_id = version.id
            record_working_copy_change(
                reader,
                reader.get(ModelAsset, case.model),
                resource_kind="model",
                display_name="Trained branch model",
                change_type="created",
            )
            if not copy_input:
                record_working_copy_change(
                    reader,
                    reader.get(DataTable, input_table_id),
                    resource_kind="datatable",
                    display_name="Branch training input",
                    change_type="created",
                )
            reader.commit()
        with Session(w.owner_engine) as owner:
            branch = owner.get(ProjectBranch, branch_id)
            commit_kinds(owner, branch, {"model", "datatable"})
            merge(owner, branch)
        with w.as_viewer() as reader:
            for kind, identity, guard in (
                (ModelRun, case.run, require_run),
                (ModelVersion, version_id, require_version),
            ):
                row = reader.session.get(kind, identity)
                assert row.project_branch_id is None
                proof = guard(reader.session, row)
                assert proof["captured"] is True
                assert set(before["read_tuples"]) <= set(proof["read_tuples"])
                assert set(before["export_tuples"]) <= set(proof["export_tuples"])
        w.grant()
        with w.as_viewer() as reader:
            for kind, identity, guard in (
                (ModelRun, case.run, require_run),
                (ModelVersion, version_id, require_version),
            ):
                with pytest.raises(HTTPException) as denied:
                    guard(reader.session, reader.session.get(kind, identity))
                assert denied.value.status_code == 403
        with w.owner_engine.connect() as audit:
            assert (
                audit.scalar(
                    text(
                        "SELECT count(*) FROM lodge_private.model_history_promotions "
                        "WHERE project_id=:p AND finished_at IS NOT NULL"
                    ),
                    {"p": w.f.project},
                )
                == 2
            )
