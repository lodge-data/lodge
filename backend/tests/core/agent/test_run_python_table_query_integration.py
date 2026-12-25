"""Integration: real RunPythonTool + QueryProjectSqlTool wiring."""

from __future__ import annotations

import asyncio
import csv
import shutil

import pytest
from sqlmodel import Session

from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
from backend.core.agent.run_python.session_executor import session_workdir
from backend.core.agent.run_python.tool import RunPythonTool
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.integration


def _conversation(db_session: Session, project: Project, user: User) -> Conversation:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=user.id,
        title="run_python project sql integration",
    )
    db_session.add(conversation)
    db_session.flush()
    return conversation


def _tables_meta(*tables: DataTable) -> list[dict]:
    return [
        {
            "id": str(table.id),
            "pg_table_name": table.pg_table_name,
            "display_name": table.display_name,
            "columns": table.columns or [],
            "row_count": table.row_count or 0,
        }
        for table in tables
    ]


def test_stage_query_then_run_reads_real_rows(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    people_table: DataTable,
) -> None:
    conversation = _conversation(db_session, project, admin_user)
    project_sql = QueryProjectSqlTool(
        session_factory,
        project.id,
        _tables_meta(people_table),
        user_id=admin_user.id,
    )
    run_python = RunPythonTool(
        session_factory=session_factory,
        conversation_id=conversation.id,
        project_id=project.id,
        user_id=admin_user.id,
        auth_user=None,
        table_query=project_sql,
    )

    try:
        staged = asyncio.run(
            run_python.execute(
                {
                    "action": "stage_query",
                    "sql": (
                        f'SELECT id, name FROM "{people_table.pg_table_name}" '
                        "ORDER BY id"
                    ),
                    "filename": "people",
                }
            )
        )
        assert "error" not in staged, staged
        assert staged["staged_path"] == "inputs/people.csv"
        assert staged["row_count"] == 2
        assert staged["columns"] == ["id", "name"]
        assert staged["truncated"] is False

        staged_file = session_workdir(conversation.id) / "inputs" / "people.csv"
        with staged_file.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        assert rows == [
            {"id": "1", "name": "Alice"},
            {"id": "2", "name": "Bob"},
        ]

        ran = asyncio.run(
            run_python.execute(
                {
                    "action": "run",
                    "code": (
                        "import pandas as pd\n"
                        "df = pd.read_csv('inputs/people.csv')\n"
                        "print(f'rows={len(df)}')\n"
                        "print('names=' + ','.join(df['name']))\n"
                    ),
                }
            )
        )
        assert ran.get("ok") is True, ran
        assert "rows=2" in ran["stdout"]
        assert "names=Alice,Bob" in ran["stdout"]
    finally:
        shutil.rmtree(session_workdir(conversation.id).parent, ignore_errors=True)
