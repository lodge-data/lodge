"""A SQL transform that names a column its input no longer has says why."""

from __future__ import annotations

import pandas as pd
import pytest

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.transforms.execution.sql import TransformExecutionError, execute_sql_transform
from backend.core.transforms.sql.missing_columns import missing_column_name
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.tests.unit.misc.sql_executor_test_helpers import seed_transform

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("app")]


@pytest.fixture
def sheet(db_session, project, monkeypatch, tmp_path):
    """A synced sheet tab whose blank first header cell was later typed into."""
    monkeypatch.setattr("backend.config.settings.new_table_storage_format", "native")
    store = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", lambda: store)
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Pipeline Sheet",
        df=pd.DataFrame([{"col_": "Player Name", "unnamed_1": "Sport", "notes": "x"}]),
        source_filename="pipeline.xlsx#Pipeline Sheet",
    )
    db_session.commit()
    return table


def _resync(db_session, project, table, rows: list[dict]) -> None:
    create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name=table.display_name,
        df=pd.DataFrame(rows),
        source_filename=table.source_filename,
        target_datatable_id=table.id,
        physical_name_hint=table.pg_table_name,
    )
    db_session.commit()
    db_session.refresh(table)


def _run(db_session, project, table, sql: str) -> str:
    transform = seed_transform(
        db_session,
        project,
        display_name="clean athletes",
        source_code=sql,
        inputs=[{"kind": "datatable", "id": str(table.id), "name": "pipeline_sheet"}],
    )
    with pytest.raises(TransformExecutionError) as caught:
        execute_sql_transform(db_session, transform)
    db_session.rollback()
    return str(caught.value)


def test_renamed_source_header_names_the_new_column(db_session, project, sheet):
    _resync(db_session, project, sheet, [{"w": "Player Name", "unnamed_1": "Sport", "notes": "x"}])

    message = _run(db_session, project, sheet, "SELECT col_ AS player FROM pipeline_sheet")

    assert message.startswith(
        'Input "pipeline_sheet" (Pipeline Sheet) no longer has column "col_": '
        'its source renamed column 1 to "w" on '
    )
    assert 'Update the transform to read "w", or restore the original header' in message
    # DuckDB's own report stays attached for the expert reader.
    assert 'Referenced column "col_" not found' in message


def test_removed_source_column_says_it_was_removed(db_session, project, sheet):
    _resync(db_session, project, sheet, [{"col_": "Player Name", "unnamed_1": "Sport"}])

    message = _run(db_session, project, sheet, "SELECT r.notes FROM pipeline_sheet r")

    assert message.startswith(
        'Input "pipeline_sheet" (Pipeline Sheet) no longer has column "notes": '
        "the column was removed from its source on "
    )


def test_column_the_input_never_had_keeps_the_duckdb_message(db_session, project, sheet):
    message = _run(db_session, project, sheet, "SELECT colx FROM pipeline_sheet")

    assert message.startswith("SQL execution failed: BinderException")
    assert "no longer has column" not in message


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('Binder Error: Referenced column "col_" not found in FROM clause!', "col_"),
        ('Binder Error: Table "r" does not have a column named "notes"', "notes"),
        ("Parser Error: syntax error at or near FROM", None),
    ],
)
def test_missing_column_name(text, expected):
    assert missing_column_name(text) == expected
