"""Migration 0625 stamps existing tables' producers from durable evidence only."""

# ruff: noqa: F403,F405

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from types import ModuleType

import pandas as pd
from sqlalchemy import text

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.transforms import Transform
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403
from backend.tests.api.pipelines.test_managed_pipeline_function_output_ownership import (
    _definition_id,
    _function,
    _run_output_table_id,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _migration() -> ModuleType:
    path = (
        Path(__file__).resolve().parents[3]
        / "migrations"
        / "versions"
        / "0625_datatable_producer_identity.py"
    )
    spec = importlib.util.spec_from_file_location("_migration_0625", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _table(db_session: Session, project: Project, name: str) -> DataTable:
    table = create_table_from_dataframe(
        db_session,
        project.id,
        display_name=name,
        df=pd.DataFrame({"id": [1]}),
        source_filename=f"{name}.csv",
    )
    db_session.commit()
    return table


def _upload_job(db_session: Session, project: Project, user: User, table: DataTable) -> None:
    db_session.add(
        IngestionJob(
            project_id=project.id,
            started_by=user.id,
            job_type="datatable_upload",
            status="complete",
            total_files=1,
            result_details={"datatable_id": str(table.id)},
        )
    )
    db_session.commit()


def _producer(db_session: Session, table_id: uuid.UUID) -> tuple[str | None, str | None]:
    row = db_session.execute(
        text("SELECT producer_kind, producer_ref FROM data_tables WHERE id = :id"),
        {"id": table_id},
    ).one()
    return row[0], row[1]


def test_backfill_stamps_uploads_but_not_transform_or_connector_tables(
    db_session: Session, project: Project, admin_user: User
) -> None:
    migration = _migration()
    upload = _table(db_session, project, "upload")
    transform_output = _table(db_session, project, "transform_output")
    unreported = _table(db_session, project, "unreported")
    for table in (upload, transform_output):
        _upload_job(db_session, project, admin_user, table)
    db_session.add(
        Transform(
            project_id=project.id,
            display_name="shaping",
            kind="sql",
            source_code="SELECT 1",
            output_asset_kind="datatable",
            output_asset_id=transform_output.id,
        )
    )
    db_session.commit()

    db_session.execute(text(migration._BACKFILL_UPLOADS))

    assert _producer(db_session, upload.id) == ("upload", None)
    assert _producer(db_session, transform_output.id) == (None, None)
    assert _producer(db_session, unreported.id) == (None, None)


def test_backfill_stamps_function_outputs_with_their_node(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    migration = _migration()
    function = _function(db_session, project, admin_user)
    definition_id = _definition_id(admin_client, project, function)
    db_session.commit()
    output_id = _run_output_table_id(admin_client, db_session, project, admin_user, definition_id)
    db_session.execute(
        text("UPDATE data_tables SET producer_kind = NULL, producer_ref = NULL WHERE id = :id"),
        {"id": output_id},
    )

    db_session.execute(text(migration._BACKFILL_FUNCTION_OUTPUTS))

    assert _producer(db_session, output_id) == (
        "pipeline_function",
        f"{definition_id}:compile_rows",
    )
