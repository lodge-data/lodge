"""SQL execution certifies cell evidence against the snapshots it actually read."""

from __future__ import annotations

import json
import uuid

import pandas as pd
import pytest
from sqlmodel import select

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.transforms.execution.sql import TransformExecutionError, execute_sql_transform
from backend.models.assets.edges import AssetEdge
from backend.models.tables.data_tables import DataTable
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.tests.unit.misc.sql_executor_test_helpers import seed_transform


def _cell(table_id, *, transaction_id=None):
    locator = {"identity": {"id": 1}, "cell": {"row_key": "1", "column": "label"}}
    if transaction_id is not None:
        locator["transaction_id"] = str(transaction_id)
    return {"cells": {"label": [{"kind": "datatable", "id": str(table_id), "locator": locator}]}}


def _source(session, project, name):
    table = create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name=name,
        df=pd.DataFrame([{"id": 1, "label": name}]),
        source_filename=name + ".csv",
    )
    session.commit()
    return table


@pytest.fixture
def local_store(monkeypatch, tmp_path):
    monkeypatch.setattr("backend.config.settings.new_table_storage_format", "native")
    store = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", lambda: store)
    return store


@pytest.mark.parametrize("aliased,projected", [(False, False), (True, False), (True, True)])
def test_union_cells_keep_both_input_snapshots_when_source_advances(
    db_session,
    project,
    app,
    local_store,
    monkeypatch,
    aliased,
    projected,
):
    from backend.core.tables import duckdb as reader
    from backend.core.tables.transactions import commit_snapshot

    a = _source(db_session, project, "snapshot_a")
    b = _source(db_session, project, "snapshot_b")
    pins = {a.id: a.live_transaction_id, b.id: b.live_transaction_id}
    names = ["first_input", "second_input"] if aliased else [a.pg_table_name, b.pg_table_name]
    source = " UNION ALL ".join(
        f"SELECT id, label, '{json.dumps(_cell(table.id))}' AS __lodge_lineage FROM \"{name}\""
        for table, name in zip([a, b], names)
    )
    transform = seed_transform(
        db_session,
        project,
        display_name="snapshot_output",
        source_code=source,
        inputs=[
            {
                "kind": "datatable",
                "id": str(table.id),
                **({"name": name} if aliased else {}),
                **({"columns": ["id", "label"]} if projected else {}),
            }
            for table, name in zip([a, b], names)
        ],
    )
    advanced = False

    def advance():
        nonlocal advanced
        if advanced:
            return
        advanced = True
        commit_snapshot(
            db_session,
            datatable_id=a.id,
            df=pd.DataFrame([{"id": 1, "label": "newer"}]),
            schema_snapshot=a.columns,
            idempotency_key=str(uuid.uuid4()),
            message="Concurrent source update",
        )
        db_session.flush()
        db_session.refresh(a)

    from backend.core.transforms.sql import stream_inputs

    owner = stream_inputs if aliased else reader
    name = "open_datatable_arrow_stream" if aliased else "query_multi_table_arrow"
    original = getattr(owner, name)

    def concurrent(*args, **kwargs):
        advance()
        return original(*args, **kwargs)

    monkeypatch.setattr(owner, name, concurrent)
    result = execute_sql_transform(db_session, transform)
    db_session.flush()
    output = db_session.get(DataTable, result.output_datatable_id)
    assert output is not None
    actual = reader.read_datatable_arrow(db_session, output).to_pylist()
    assert sorted(row["label"] for row in actual) == ["snapshot_a", "snapshot_b"]
    edges = db_session.exec(select(AssetEdge).where(AssetEdge.downstream_id == output.id)).all()
    cells = [edge for edge in edges if (edge.edge_metadata or {}).get("granularity") == "cell"]
    assert len(cells) == 2
    assert {edge.upstream_id: edge.locator["transaction_id"] for edge in cells} == {
        table_id: str(transaction_id) for table_id, transaction_id in pins.items()
    }
    assert a.live_transaction_id != pins[a.id]


@pytest.mark.parametrize("bad_reference", ["wrong_transaction", "unread_table"])
def test_invalid_source_evidence_rejected_before_output_write(
    db_session,
    project,
    app,
    local_store,
    bad_reference,
):
    source = _source(db_session, project, "read_source")
    other = _source(db_session, project, "unread_source")
    evidence = _cell(
        other.id if bad_reference == "unread_table" else source.id,
        transaction_id=uuid.uuid4() if bad_reference == "wrong_transaction" else None,
    )
    transform = seed_transform(
        db_session,
        project,
        display_name="invalid_source_output",
        source_code=(
            f"SELECT id, label, '{json.dumps(evidence)}' AS __lodge_lineage "
            f'FROM "{source.pg_table_name}"'
        ),
        inputs=[
            {"kind": "datatable", "id": str(source.id)},
            {"kind": "datatable", "id": str(other.id)},
        ],
    )
    with pytest.raises(TransformExecutionError, match="snapshot read|was not read"):
        execute_sql_transform(db_session, transform)
    assert transform.output_asset_id is None


@pytest.mark.parametrize("branch", [False, True])
def test_join_cell_pins_follow_branch_scoped_inputs(db_session, project, app, local_store, branch):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    scope = None
    if branch:
        fork = ProjectBranch(
            project_id=project.id, tenant_id=project.tenant_id, name="SQL source fork"
        )
        db_session.add(fork)
        db_session.commit()
        scope = fork.id
    with selected_branch_scope(scope):
        a = _source(db_session, project, "join_left")
        b = _source(db_session, project, "join_right")
        evidence = _cell(a.id)
        evidence["cells"]["label"].append(_cell(b.id)["cells"]["label"][0])
        transform = seed_transform(
            db_session,
            project,
            display_name="join_output",
            source_code=(
                f"SELECT a.id, a.label || b.label AS label, '{json.dumps(evidence)}' "
                f'AS __lodge_lineage FROM "{a.pg_table_name}" a '
                f'JOIN "{b.pg_table_name}" b ON a.id=b.id'
            ),
            inputs=[{"kind": "datatable", "id": str(a.id)}, {"kind": "datatable", "id": str(b.id)}],
        )
        result = execute_sql_transform(db_session, transform)
        db_session.flush()
        edges = db_session.exec(
            select(AssetEdge).where(AssetEdge.downstream_id == result.output_datatable_id)
        ).all()
        cells = [edge for edge in edges if (edge.edge_metadata or {}).get("granularity") == "cell"]
        assert len(cells) == 2
        assert {edge.locator["transaction_id"] for edge in cells} == {
            str(a.live_transaction_id),
            str(b.live_transaction_id),
        }
        assert all(edge.project_branch_id == scope for edge in cells)


def test_archived_readable_input_keeps_its_pinned_cell_lineage(
    db_session, project, app, local_store
):
    from backend.models.base import utcnow

    source = _source(db_session, project, "archived_input")
    transform = seed_transform(
        db_session,
        project,
        display_name="archived_output",
        source_code=(
            f"SELECT id, label, '{json.dumps(_cell(source.id))}' AS __lodge_lineage "
            f'FROM "{source.pg_table_name}"'
        ),
        inputs=[{"kind": "datatable", "id": str(source.id)}],
    )
    transform_id = transform.id
    transaction_id = source.live_transaction_id
    source.archived_at = utcnow()
    db_session.add(source)
    db_session.commit()
    db_session.expunge_all()
    from backend.models.transforms import Transform

    transform = db_session.get(Transform, transform_id)
    result = execute_sql_transform(db_session, transform)
    db_session.flush()
    edges = db_session.exec(
        select(AssetEdge).where(AssetEdge.downstream_id == result.output_datatable_id)
    ).all()
    cells = [edge for edge in edges if (edge.edge_metadata or {}).get("granularity") == "cell"]
    assert len(cells) == 1
    assert cells[0].locator["transaction_id"] == str(transaction_id)


def test_normal_transform_api_materializes_snapshot_bound_cells(
    db_session,
    project,
    admin_client,
    local_store,
):
    source = _source(db_session, project, "api_source")
    body = {
        "project_id": str(project.id),
        "display_name": "API snapshot output",
        "kind": "sql",
        "source_code": (
            f"SELECT id, label, '{json.dumps(_cell(source.id))}' AS __lodge_lineage "
            f'FROM "{source.pg_table_name}"'
        ),
        "inputs": [{"kind": "datatable", "id": str(source.id)}],
    }
    created = admin_client.post("/api/transforms", json=body)
    assert created.status_code == 201, created.text
    response = admin_client.post(f"/api/transforms/{created.json()['id']}/run")
    assert response.status_code == 201, response.text
    output_id = uuid.UUID(response.json()["output_datatable_id"])
    edges = db_session.exec(select(AssetEdge).where(AssetEdge.downstream_id == output_id)).all()
    cells = [edge for edge in edges if (edge.edge_metadata or {}).get("granularity") == "cell"]
    assert len(cells) == 1
    assert cells[0].locator["transaction_id"] == str(source.live_transaction_id)
