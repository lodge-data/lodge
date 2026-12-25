"""``POST /api/transforms/{id}/debug`` previews SQL through the real run engine.

A SQL transform that reads its inputs by alias must preview the rows a real
run would write, and debug must refuse the same reads a real run refuses.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, func, select

from backend.core.security.sql_safety import build_data_table_name
from backend.core.tables.duckdb import read_datatable_arrow
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.tests.api.pipelines.transforms_api_test_helpers import seed_input_datatable

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

ACCESS_TIERS_SQL = (
    "SELECT d.email, d.full_name, m.tier "
    "FROM directory AS d JOIN access_matrix AS m ON m.role = d.role "
    "ORDER BY d.email"
)


def _transform(
    session: Session, project: Project, source_code: str, inputs: list[dict] | None = None
) -> Transform:
    transform = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Access tiers by email",
        kind="sql",
        source_code=source_code,
        inputs=inputs or [],
    )
    session.add(transform)
    session.commit()
    session.refresh(transform)
    return transform


def _datatable_count(session: Session, project: Project) -> int:
    return session.scalar(
        select(func.count()).select_from(DataTable).where(DataTable.project_id == project.id)
    )


def _debug(client: TestClient, transform: Transform) -> dict:
    res = client.post(f"/api/transforms/{transform.id}/debug")
    assert res.status_code == 200, res.text
    return res.json()


@pytest.fixture
def other_project(db_session: Session, project: Project) -> Project:
    other = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other Project",
        description="pytest fixture",
        owner_id=project.owner_id,
    )
    db_session.add(other)
    db_session.commit()
    db_session.refresh(other)
    return other


@pytest.fixture
def access_inputs(db_session: Session, project: Project) -> list[dict]:
    directory = seed_input_datatable(
        db_session,
        project,
        pg_name=build_data_table_name(project.id, "directory"),
        rows=[
            {"email": "ana@example.com", "full_name": "Ana", "role": "coach"},
            {"email": "ben@example.com", "full_name": "Ben", "role": "analyst"},
            {"email": "cy@example.com", "full_name": "Cy", "role": "coach"},
        ],
    )
    access_matrix = seed_input_datatable(
        db_session,
        project,
        pg_name=build_data_table_name(project.id, "access_matrix"),
        rows=[
            {"role": "coach", "tier": "full"},
            {"role": "analyst", "tier": "read"},
        ],
    )
    db_session.commit()
    return [
        {"name": "access_matrix", "kind": "datatable", "id": str(access_matrix.id)},
        {"name": "directory", "kind": "datatable", "id": str(directory.id)},
    ]


class TestDebugAliasedInputs:
    def test_aliased_multi_input_previews_the_rows_a_run_writes(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        access_inputs: list[dict],
    ) -> None:
        transform = _transform(db_session, project, ACCESS_TIERS_SQL, access_inputs)
        tables_before = _datatable_count(db_session, project)

        body = _debug(admin_client, transform)

        assert body["error"] is None
        assert body["kind"] == "sql"
        assert body["preview_rows"] == [
            {"email": "ana@example.com", "full_name": "Ana", "tier": "full"},
            {"email": "ben@example.com", "full_name": "Ben", "tier": "read"},
            {"email": "cy@example.com", "full_name": "Cy", "tier": "full"},
        ]
        # Debug wrote nothing: no output table, no output pointer.
        assert _datatable_count(db_session, project) == tables_before
        db_session.refresh(transform)
        assert transform.output_asset_id is None

        run = admin_client.post(f"/api/transforms/{transform.id}/run")
        assert run.status_code == 201, run.text
        output = db_session.get(DataTable, uuid.UUID(run.json()["output_datatable_id"]))
        assert output is not None
        written = read_datatable_arrow(db_session, output).to_pylist()
        written_rows = sorted(
            ({key: row[key] for key in ("email", "full_name", "tier")} for row in written),
            key=lambda row: row["email"],
        )
        assert written_rows == body["preview_rows"]

    def test_preview_is_capped_at_the_debug_row_limit(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        readings = seed_input_datatable(
            db_session,
            project,
            pg_name=build_data_table_name(project.id, "readings"),
            rows=[{"n": index} for index in range(250)],
        )
        db_session.commit()
        transform = _transform(
            db_session,
            project,
            "SELECT n FROM readings ORDER BY n",
            [{"name": "readings", "kind": "datatable", "id": str(readings.id)}],
        )

        body = _debug(admin_client, transform)

        assert body["error"] is None
        assert [row["n"] for row in body["preview_rows"]] == list(range(100))

    def test_physical_table_name_previews_through_parquet(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input_datatable(
            db_session,
            project,
            pg_name=build_data_table_name(project.id, "debug_physical"),
            rows=[{"id": 1, "label": "a"}, {"id": 2, "label": "b"}],
        )
        db_session.commit()
        transform = _transform(
            db_session,
            project,
            f"SELECT id, label FROM \"{upstream.pg_table_name}\" WHERE label = 'b'",
        )

        body = _debug(admin_client, transform)

        assert body["error"] is None
        assert body["preview_rows"] == [{"id": 2, "label": "b"}]

    def test_missing_values_preview_as_null(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        access_inputs: list[dict],
    ) -> None:
        transform = _transform(
            db_session,
            project,
            "SELECT d.email, m.tier FROM directory AS d "
            "LEFT JOIN access_matrix AS m ON m.role = 'nobody' ORDER BY d.email LIMIT 1",
            access_inputs,
        )

        body = _debug(admin_client, transform)

        assert body["error"] is None
        assert body["preview_rows"] == [{"email": "ana@example.com", "tier": None}]

    def test_unknown_column_reports_the_engine_error(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        access_inputs: list[dict],
    ) -> None:
        transform = _transform(
            db_session, project, "SELECT no_such_column FROM directory", access_inputs
        )

        body = _debug(admin_client, transform)

        assert body["preview_rows"] == []
        assert body["error"] is not None
        assert body["error"].startswith("SQL execution failed")

    def test_select_without_inputs_still_previews_on_postgres(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        transform = _transform(db_session, project, "SELECT 1 AS n")

        body = _debug(admin_client, transform)

        assert body["error"] is None
        assert body["preview_rows"] == [{"n": 1}]
        assert body["explain_plan"]


class TestDebugRefusals:
    def test_cross_project_table_name_is_refused(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        other_project: Project,
    ) -> None:
        foreign = seed_input_datatable(
            db_session,
            other_project,
            pg_name=build_data_table_name(other_project.id, "foreign"),
            rows=[{"id": 1, "secret": "x"}],
        )
        db_session.commit()
        transform = _transform(db_session, project, f'SELECT * FROM "{foreign.pg_table_name}"')

        body = _debug(admin_client, transform)

        assert body["preview_rows"] == []
        assert "outside this project's data namespace" in body["error"]

    def test_cross_project_input_id_is_refused(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        other_project: Project,
    ) -> None:
        foreign = seed_input_datatable(
            db_session,
            other_project,
            pg_name=build_data_table_name(other_project.id, "foreign_input"),
            rows=[{"id": 1, "secret": "x"}],
        )
        db_session.commit()
        transform = _transform(
            db_session,
            project,
            "SELECT * FROM directory",
            [{"name": "directory", "kind": "datatable", "id": str(foreign.id)}],
        )

        body = _debug(admin_client, transform)

        assert body["preview_rows"] == []
        assert body["error"] is not None
        assert "secret" not in body["error"]

    @pytest.mark.parametrize(
        "source_code",
        [
            "SELECT * FROM users",
            "SELECT * FROM pg_catalog.pg_tables",
            "SELECT * FROM information_schema.tables",
        ],
    )
    def test_system_table_reads_are_refused(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        access_inputs: list[dict],
        source_code: str,
    ) -> None:
        transform = _transform(db_session, project, source_code, access_inputs)

        body = _debug(admin_client, transform)

        assert body["preview_rows"] == []
        assert body["error"] is not None
