"""Python dependency declarations stay complete and tied to one read version."""

import json
import uuid
from types import SimpleNamespace

import pandas as pd
import pytest

from backend.core.transforms.errors import TransformExecutionError
from backend.core.transforms.lineage.input_snapshots import snapshots_by_table
from backend.core.transforms.lineage.python_column_sources import split_column_sources


def test_declarations_union_without_losing_columns_and_use_the_pinned_schema():
    table, transaction = uuid.uuid4(), uuid.uuid4()
    refs = [{"table_id": str(table), "column": f"field_{i}"} for i in range(20)]
    version = SimpleNamespace(
        id=transaction, datatable_id=table,
        schema_snapshot=[{"name": ref["column"]} for ref in refs],
    )
    session = SimpleNamespace(exec=lambda _: SimpleNamespace(all=lambda: [version]))
    frame = pd.DataFrame({
        "result": ["one", "two", "three"],
        "__lodge_column_sources": [
            {"result": refs[:10]}, json.dumps({"result": refs[8:]}), None,
        ],
    })
    output, dependencies = split_column_sources(session, frame, {"src": (table, transaction)})
    assert output.to_dict('list') == {"result": ["one", "two", "three"]}
    assert dependencies == {"result": sorted(refs, key=lambda ref: ref["column"])}
    version.datatable_id = uuid.uuid4()
    with pytest.raises(TransformExecutionError, match="snapshot is unavailable"):
        split_column_sources(session, frame, {"src": (table, transaction)})


def test_a_table_read_at_two_versions_cannot_claim_one_unqualified_source():
    table, first, second = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    assert snapshots_by_table({"a": (table, first), "b": (table, first)}) == {table: first}
    frame = pd.DataFrame({
        "result": ["value"],
        "__lodge_column_sources": [{"result": [{"table_id": str(table), "column": "field"}]}],
    })
    with pytest.raises(TransformExecutionError, match="multiple versions"):
        split_column_sources(None, frame, {"a": (table, first), "b": (table, second)})


def test_ambiguous_output_names_cannot_receive_column_evidence():
    frame = pd.DataFrame([["a", "b", {}]], columns=["result", "result", "__lodge_column_sources"])
    with pytest.raises(TransformExecutionError, match="distinct output"):
        split_column_sources(None, frame, {})


def test_a_declaration_may_name_its_input_the_way_row_sources_do():
    table, transaction = uuid.uuid4(), uuid.uuid4()
    version = SimpleNamespace(
        id=transaction, datatable_id=table, schema_snapshot=[{"name": "field"}]
    )
    session = SimpleNamespace(exec=lambda _: SimpleNamespace(all=lambda: [version]))
    snapshots = {"src": (table, transaction)}

    def declared(name):
        refs = [{"input": name, "column": "field"}]
        return pd.DataFrame({"result": ["one"], "__lodge_column_sources": [{"result": refs}]})

    _, dependencies = split_column_sources(session, declared("src"), snapshots)
    assert dependencies == {"result": [{"table_id": str(table), "column": "field"}]}
    with pytest.raises(TransformExecutionError, match="unread source"):
        split_column_sources(session, declared("other"), snapshots)
