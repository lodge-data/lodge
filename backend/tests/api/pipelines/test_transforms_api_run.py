"""Run endpoint coverage for /api/transforms."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.security.sql_safety import build_data_table_name
from backend.core.tables.duckdb import read_datatable_arrow
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.tests.api.pipelines.transforms_api_test_helpers import seed_input_datatable
from backend.tests.support.owner_privileges import schema_owner

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestRunTransform:
    def test_run_materializes_output_201(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input_datatable(
            db_session,
            project,
            pg_name=build_data_table_name(project.id, "t14_api_run"),
            rows=[
                {"id": 1, "label": "a"},
                {"id": 2, "label": "b"},
            ],
        )
        # Create transform via API to exercise the create path too.
        create_res = admin_client.post(
            "/api/transforms",
            json={
                "project_id": str(project.id),
                "display_name": "filter_a",
                "kind": "sql",
                "source_code": (f"SELECT * FROM \"{upstream.pg_table_name}\" WHERE label = 'a'"),
            },
        )
        assert create_res.status_code == 201
        transform_id = create_res.json()["id"]

        run_res = admin_client.post(f"/api/transforms/{transform_id}/run")
        assert run_res.status_code == 201, run_res.text
        body = run_res.json()
        assert body["row_count"] == 1
        assert body["transform_id"] == transform_id

        output = db_session.get(DataTable, uuid.UUID(body["output_datatable_id"]))
        assert output is not None
        rows = read_datatable_arrow(db_session, output).to_pylist()
        assert [(row["id"], row["label"]) for row in rows] == [(1, "a")]

    def test_run_oversized_sql_is_400_not_500(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A query past the validation token cap is a clear 400 on /run."""
        from backend.core.transforms.sql import parse_limits

        monkeypatch.setattr(parse_limits, "MAX_SQL_TOKENS", 50)
        t = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="oversized_sql",
            kind="sql",
            source_code="SELECT " + ", ".join(f"{i} AS c{i}" for i in range(60)),
        )
        db_session.add(t)
        db_session.commit()

        res = admin_client.post(f"/api/transforms/{t.id}/run")
        assert res.status_code == 400, res.text
        assert "too large to validate" in res.json()["detail"]

    def test_run_python_transform_400(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """The /run dispatch routes 'python' transforms through
        the Python executor. A python transform whose
        source doesn't define ``transform()`` returns 400 with a
        clear message — same posture as the SQL executor."""
        t = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="py_trans_no_fn",
            kind="python",
            source_code="x = 1",  # no transform() defined
        )
        db_session.add(t)
        db_session.commit()

        res = admin_client.post(f"/api/transforms/{t.id}/run")
        assert res.status_code == 400
        assert "must define" in res.json()["detail"]

    def test_run_python_happy_path(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """End-to-end: create a Python transform via API, run it,
        confirm the output DataTable materializes."""
        upstream = seed_input_datatable(
            db_session,
            project,
            pg_name=build_data_table_name(project.id, "py_api_up"),
            rows=[
                {"id": 1, "label": "alpha"},
                {"id": 2, "label": "beta"},
            ],
        )
        # Create transform via API.
        create_res = admin_client.post(
            "/api/transforms",
            json={
                "project_id": str(project.id),
                "display_name": "py_filter",
                "kind": "python",
                "source_code": (
                    "def transform(inputs):\n"
                    "    df = inputs['src']\n"
                    "    return df[df['label'] == 'alpha'].reset_index(drop=True)\n"
                ),
                "inputs": [
                    {
                        "kind": "datatable",
                        "id": str(upstream.id),
                        "name": "src",
                    }
                ],
            },
        )
        assert create_res.status_code == 201, create_res.text
        transform_id = create_res.json()["id"]

        run_res = admin_client.post(f"/api/transforms/{transform_id}/run")
        assert run_res.status_code == 201, run_res.text
        body = run_res.json()
        assert body["row_count"] == 1

        output = db_session.get(DataTable, uuid.UUID(body["output_datatable_id"]))
        assert output is not None
        rows = read_datatable_arrow(db_session, output).to_pylist()
        assert [(row["id"], row["label"]) for row in rows] == [(1, "alpha")]

    def test_run_python_cross_project_input_400(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user,
    ) -> None:
        """End-to-end pin on the cross-project input guard. A
        transform's declared inputs MUST belong to the same
        project — otherwise PHI from another project would
        materialize into THIS project's namespace."""
        other = Project(
            id=uuid.uuid4(),
            name="other",
            description="",
            owner_id=admin_user.id,
        )
        db_session.add(other)
        db_session.commit()

        other_pg = build_data_table_name(other.id, "secrets")
        with schema_owner(db_session):
            db_session.execute(text(f'CREATE TABLE "{other_pg}" (id INTEGER, label TEXT)'))
        db_session.execute(text(f"INSERT INTO \"{other_pg}\" VALUES (1, 'secret')"))
        other_dt = DataTable(
            id=uuid.uuid4(),
            project_id=other.id,
            display_name="secrets",
            pg_table_name=other_pg,
            columns=[
                {"name": "id", "type": "INTEGER"},
                {"name": "label", "type": "TEXT"},
            ],
            row_count=1,
            source_filename="x.csv",
        )
        db_session.add(other_dt)
        db_session.commit()

        # Bypass the API write-boundary validation so the executor's
        # defense-in-depth guard remains pinned for legacy/bad rows.
        transform = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="exfil",
            kind="python",
            source_code="def transform(inputs): return inputs['x']",
            inputs=[{"kind": "datatable", "id": str(other_dt.id), "name": "x"}],
        )
        db_session.add(transform)
        db_session.commit()

        run_res = admin_client.post(f"/api/transforms/{transform.id}/run")
        assert run_res.status_code == 400
        assert "different project" in run_res.json()["detail"]

    def test_run_validation_failure_400_with_clean_message(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """Source-code rejections must surface as 400 with the
        helper's hardcoded message, NOT 500 with raw psycopg2
        text."""
        t = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="bad_dml",
            kind="sql",
            source_code="DELETE FROM upstream",
        )
        db_session.add(t)
        db_session.commit()

        res = admin_client.post(f"/api/transforms/{t.id}/run")
        assert res.status_code == 400
        # Top-level DELETE fails at the type check; the DML-token
        # walk message is for CTE-hidden DELETE inside a SELECT
        # wrapper (covered in the unit-test suite).
        assert "SELECT statement" in res.json()["detail"]

    def test_run_runtime_failure_reports_user_sql_error(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """A bad column in the caller's SELECT returns a useful DuckDB error."""
        upstream = seed_input_datatable(
            db_session,
            project,
            pg_name=build_data_table_name(project.id, "rt_err_api"),
            rows=[{"id": 1, "label": "a"}],
        )
        t = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="bad_runtime",
            kind="sql",
            source_code=f'SELECT no_such_column FROM "{upstream.pg_table_name}"',
        )
        db_session.add(t)
        db_session.commit()

        res = admin_client.post(f"/api/transforms/{t.id}/run")
        assert res.status_code == 400
        detail = res.json()["detail"]
        assert "no_such_column" in detail
        assert "BinderException" in detail
        assert "Traceback" not in detail

    def test_run_missing_404(self, admin_client: TestClient) -> None:
        res = admin_client.post(f"/api/transforms/{uuid.uuid4()}/run")
        assert res.status_code == 404

    def test_run_cte_hidden_delete_rejected_400(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """The canonical injection vector documented in the
        executor module: ``WITH d AS (DELETE FROM x RETURNING *)
        SELECT * FROM d`` reports as SELECT at the top level but
        the CTE writes. The token-walk catches it; pin that the
        endpoint maps the rejection to 400, not 500, and the
        caller-facing message names the offending DML keyword."""
        upstream = seed_input_datatable(
            db_session,
            project,
            pg_name=build_data_table_name(project.id, "t14_cte"),
            rows=[{"id": 1, "label": "x"}],
        )
        t = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="cte_attack",
            kind="sql",
            source_code=(
                f'WITH d AS (DELETE FROM "{upstream.pg_table_name}" RETURNING *) SELECT * FROM d'
            ),
        )
        db_session.add(t)
        db_session.commit()

        res = admin_client.post(f"/api/transforms/{t.id}/run")
        assert res.status_code == 400
        assert "DML" in res.json()["detail"]

        # Defense-in-depth: confirm the upstream rows were NOT
        # deleted. The rejection MUST happen before any SQL runs.
        remaining = read_datatable_arrow(db_session, upstream).num_rows
        assert remaining == 1

    def test_run_cross_project_read_rejected_400(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """The PHI-leak vector — a transform's source_code MUST
        only reference tables in the transform's own project's
        ``data_<short>_*`` namespace. Cross-project + system-
        table reads return 400 with a clear message."""
        t = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="cross_proj_attack",
            kind="sql",
            source_code="SELECT * FROM users",
        )
        db_session.add(t)
        db_session.commit()
        res = admin_client.post(f"/api/transforms/{t.id}/run")
        assert res.status_code == 400
        assert "outside this project" in res.json()["detail"]
