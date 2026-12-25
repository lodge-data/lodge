"""Declared SQL columns narrow decoding without dropping source rows or evidence."""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager

import pandas as pd
import pytest
from sqlmodel import select

from backend.core.tables import duckdb as reader
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.transactions import commit_append
from backend.core.transforms.execution.sql import TransformExecutionError, execute_sql_transform
from backend.core.transforms.sql import stream_inputs
from backend.models.assets.edges import AssetEdge
from backend.models.tables.data_tables import DataTable
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.tests.unit.misc.sql_executor_test_helpers import seed_transform


@pytest.fixture
def source(db_session, project, app, monkeypatch, tmp_path):
    monkeypatch.setattr("backend.config.settings.new_table_storage_format", "native")
    store = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", lambda: store)
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Wide input",
        df=pd.DataFrame([{"id": 1, "label": "first", "unused": "x" * 10000}]),
        source_filename="wide.csv",
    )
    db_session.commit()
    commit_append(
        db_session,
        datatable_id=table.id,
        df=pd.DataFrame([{"id": 2, "label": "second", "unused": "y" * 10000}]),
        schema_snapshot=table.columns,
        idempotency_key=str(uuid.uuid4()),
        enqueue_compaction=False,
    )
    db_session.commit()
    db_session.refresh(table)
    return table


def test_normal_api_reads_all_pinned_rows_but_only_selected_columns(
    db_session, project, admin_client, source, monkeypatch
):
    pinned = source.live_transaction_id
    original_read = reader.read_datatable_arrow
    original_stream = stream_inputs.open_datatable_arrow_stream
    decoded = []

    @contextmanager
    def observed_stream(session, table, **kwargs):
        with original_stream(session, table, **kwargs) as stream:
            original_batches = stream.iter_batches

            def observed_batches(**batch_kwargs):
                total = 0
                column_names = None
                for batch in original_batches(**batch_kwargs):
                    total += batch.num_rows
                    column_names = batch.column_names
                    yield batch
                decoded.append((kwargs, batch_kwargs["columns"], column_names, total))

            stream.iter_batches = observed_batches
            yield stream

    def reject_materialized_source(session, table, **kwargs):
        if table.id == source.id:
            pytest.fail("Named SQL inputs must stream instead of materializing source Arrow tables")
        return original_read(session, table, **kwargs)

    monkeypatch.setattr(stream_inputs, "open_datatable_arrow_stream", observed_stream)
    monkeypatch.setattr(reader, "read_datatable_arrow", reject_materialized_source)
    evidence = {
        "cells": {
            "label": [{"kind": "datatable", "id": str(source.id), "locator": {"column": "label"}}]
        }
    }
    created = admin_client.post(
        "/api/transforms",
        json={
            "project_id": str(project.id),
            "display_name": "Projected input result",
            "kind": "sql",
            "source_code": f"SELECT *, '{json.dumps(evidence)}' AS __lodge_lineage FROM src",
            "inputs": [
                {
                    "kind": "datatable",
                    "id": str(source.id),
                    "name": "src",
                    "columns": ["id", "label"],
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    response = admin_client.post(f"/api/transforms/{created.json()['id']}/run")
    assert response.status_code == 201, response.text
    traced_columns = ["id", "label", "__row_id"]
    assert decoded == [
        ({"transaction_id": pinned}, ["id", "label"], ["id", "label"], 2),
        # The row trace reads the same snapshot again, adding only each row's id.
        ({"transaction_id": pinned}, traced_columns, traced_columns, 2),
    ]
    output_id = uuid.UUID(response.json()["output_datatable_id"])
    output = db_session.get(DataTable, output_id)
    rows = original_read(db_session, output).to_pylist()
    assert [(r["id"], r["label"]) for r in rows] == [(1, "first"), (2, "second")]
    assert all("unused" not in r for r in rows)
    source_rows = original_read(db_session, source).to_pylist()
    for row, source_row in zip(rows, source_rows, strict=True):
        stored = json.loads(row["__lodge_row_sources"])
        if source_row["__row_id"] is None:
            # An appended row carries no id: it is counted, not named.
            assert stored == {"n": 0, "rows": [], "unnamed": {str(source.id): 1}}
        else:
            assert stored["rows"] == [[str(source.id), str(pinned), source_row["__row_id"]]]
    assert original_read(db_session, source).num_rows == 2
    assert "unused" in original_read(db_session, source).column_names
    edges = db_session.exec(select(AssetEdge).where(AssetEdge.downstream_id == output_id)).all()
    cells = [edge for edge in edges if (edge.edge_metadata or {}).get("granularity") == "cell"]
    assert cells
    assert all(edge.locator["transaction_id"] == str(pinned) for edge in cells)


@pytest.mark.parametrize("columns", [[], None, "label", [""], [1], [{}], ["id", "ID"]])
def test_malformed_columns_fail_before_read_or_output(
    db_session, project, source, monkeypatch, columns
):
    def unexpected_read(*args, **kwargs):
        pytest.fail("Malformed columns must be rejected before input decoding")

    monkeypatch.setattr(stream_inputs, "open_datatable_arrow_stream", unexpected_read)
    transform = seed_transform(
        db_session,
        project,
        display_name="Invalid columns",
        source_code="SELECT * FROM src",
        inputs=[{"kind": "datatable", "id": str(source.id), "name": "src", "columns": columns}],
    )
    with pytest.raises(TransformExecutionError, match="non-empty list of unique column names"):
        execute_sql_transform(db_session, transform)
    assert transform.output_asset_id is None


@pytest.mark.parametrize("columns", [["missing"], ["label", "missing"]])
def test_unknown_columns_do_not_expose_fallback_physical_fields(
    db_session, project, source, columns
):
    transform = seed_transform(
        db_session,
        project,
        display_name="Unknown columns",
        source_code="SELECT * FROM src",
        inputs=[{"kind": "datatable", "id": str(source.id), "name": "src", "columns": columns}],
    )
    with pytest.raises(TransformExecutionError, match="unknown or ambiguous column names"):
        execute_sql_transform(db_session, transform)
    assert transform.output_asset_id is None


def test_column_selection_requires_an_explicit_alias(db_session, project, source):
    transform = seed_transform(
        db_session,
        project,
        display_name="Unnamed columns",
        source_code=f'SELECT * FROM "{source.pg_table_name}"',
        inputs=[{"kind": "datatable", "id": str(source.id), "columns": ["id"]}],
    )
    with pytest.raises(TransformExecutionError, match="require a named DataTable"):
        execute_sql_transform(db_session, transform)
    assert transform.output_asset_id is None
