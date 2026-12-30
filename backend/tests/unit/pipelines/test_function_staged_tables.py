"""Tables too large to pass in memory reach function code row by row, as a list."""

from __future__ import annotations

import copy
import json
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import backend.modules.managed_pipelines.function_inputs as function_inputs
import backend.modules.managed_pipelines.function_staged_tables as staged
from backend.core.functions._function_rows import StagedRows
from backend.models.automation import Function
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.function_subprocess import _execute_function_subprocess

pytestmark = pytest.mark.unit

ROWS = [
    {"n": 0, "name": "Zoë\nLee", "tags": ["a", {"k": 1}]},
    {"n": 1, "name": None, "tags": []},
    {"n": 2, "name": "x", "tags": None},
    {"n": 3, "name": "x", "tags": None},
]


@pytest.fixture
def tables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> staged.StagedTables:
    monkeypatch.setattr(staged, "MAX_INLINE_TABLE_BYTES", 40)
    return staged.StagedTables(tmp_path)


@pytest.fixture
def rows(tables: staged.StagedTables) -> StagedRows:
    marker = tables.payload([ROWS[:1], ROWS[1:3], ROWS[3:]])[staged.STAGE_TABLE_KEY]
    table = tables.get(marker["name"])
    assert table is not None
    return StagedRows(str(table.rows_path), str(table.offsets_path))


def _changed_rows(rows: list[dict[str, Any]]) -> Any:
    for row in rows:
        row["name"] = (row["name"] or "").upper()
    rows[1].update(extra=1)
    del rows[2]["tags"]
    rows[3].pop("n")
    first = rows[0]
    first |= {"n": 9}
    return [dict(row) for row in rows]


def _in_place(change: Callable[[list[Any]], Any]) -> Callable[[list[Any]], Any]:
    def run(rows: list[Any]) -> Any:
        return change(rows), list(rows), len(rows)

    return run


@pytest.mark.parametrize(
    "use",
    [
        lambda rows: list(rows),
        lambda rows: [*rows],
        lambda rows: len(rows),
        lambda rows: bool(rows),
        lambda rows: (rows[0], rows[-1], rows[1:3], rows[::-1]),
        lambda rows: list(reversed(rows)),
        lambda rows: sorted(rows, key=lambda row: -row["n"]),
        lambda rows: json.dumps(rows),
        lambda rows: json.dumps(rows, indent=1),
        lambda rows: repr(rows),
        lambda rows: rows + [1],
        lambda rows: [1] + rows,
        lambda rows: rows * 2,
        lambda rows: 2 * rows,
        lambda rows: rows == ROWS,
        lambda rows: ROWS == rows,
        lambda rows: rows != ROWS,
        lambda rows: rows == ROWS[:2],
        lambda rows: ROWS[2] in rows,
        lambda rows: {"n": 8} in rows,
        lambda rows: (rows.index(ROWS[3]), rows.count(ROWS[1])),
        lambda rows: rows.copy(),
        lambda rows: copy.deepcopy(rows),
        lambda rows: isinstance(rows, list) and isinstance(rows[0], dict),
        lambda rows: rows[0] is rows[0],
        lambda rows: [{**row, "k": 1} for row in rows],
        _changed_rows,
        _in_place(lambda rows: rows.append({"n": 5})),
        _in_place(lambda rows: rows.extend([{"n": 5}])),
        _in_place(lambda rows: rows.insert(1, {"n": 5})),
        _in_place(lambda rows: rows.pop()),
        _in_place(lambda rows: rows.remove(ROWS[1])),
        _in_place(lambda rows: rows.sort(key=lambda row: -row["n"])),
        _in_place(lambda rows: rows.reverse()),
        _in_place(lambda rows: rows.clear()),
        _in_place(lambda rows: rows.__setitem__(0, {"n": 7})),
        _in_place(lambda rows: rows.__delitem__(0)),
        _in_place(lambda rows: rows.__iadd__([{"n": 6}]) is rows),
        _in_place(lambda rows: rows.__imul__(2) is rows),
    ],
)
def test_staged_rows_give_what_a_list_gives(rows: StagedRows, use: Callable[[Any], Any]) -> None:
    assert use(rows) == use(copy.deepcopy(ROWS))


def test_a_list_can_be_extended_with_staged_rows(rows: StagedRows) -> None:
    combined: list[Any] = []
    combined.extend(rows)
    combined += rows
    assert combined == ROWS + ROWS


def test_a_changed_row_survives_reordering_the_list(rows: StagedRows) -> None:
    rows[3]["name"] = "changed"
    rows.reverse()
    assert rows[0] == {**ROWS[3], "name": "changed"}


def test_an_index_past_the_end_is_refused(rows: StagedRows) -> None:
    with pytest.raises(IndexError):
        rows[4]
    with pytest.raises(ValueError, match="not in list"):
        rows.index({"n": 8})


def test_a_change_that_could_not_be_kept_is_refused(rows: StagedRows) -> None:
    with pytest.raises(TypeError, match="assign it to the row"):
        rows[0]["tags"].append("b")
    with pytest.raises(TypeError, match="assign it to the row"):
        rows[0]["tags"][1]["k"] = 2
    editable = copy.deepcopy(rows[0]["tags"])
    editable[1]["k"] = 2
    assert editable == ["a", {"k": 2}]
    rows[0]["tags"] = [*rows[0]["tags"], "b"]
    assert rows[0]["tags"] == ["a", {"k": 1}, "b"]


def test_reading_past_the_class_never_looks_like_an_empty_table(rows: StagedRows) -> None:
    assert list.__len__(rows) == len(ROWS)
    with pytest.raises(TypeError):
        list.__getitem__(rows, 0)["n"]


def test_small_tables_stay_in_the_context_until_the_step_is_full(tmp_path: Path) -> None:
    tables = staged.StagedTables(tmp_path)
    assert tables.payload([ROWS]) == {"rows": ROWS}
    assert tables.payload([]) == {"rows": []}
    assert not tables

    tables._inline_bytes = staged.MAX_INLINE_TABLE_BYTES - 10
    assert tables.payload([ROWS])[staged.STAGE_TABLE_KEY]["rows"] == len(ROWS)
    assert tables


def test_changed_rows_change_the_marker(tables: staged.StagedTables) -> None:
    def digest(rows: list[dict[str, Any]]) -> str:
        return tables.payload([rows])[staged.STAGE_TABLE_KEY]["sha256"]

    assert digest(ROWS) == digest(ROWS)
    assert digest(ROWS) != digest([*ROWS[:3], {**ROWS[3], "n": 4}])


def test_a_step_cannot_fill_the_disk(
    tables: staged.StagedTables, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(staged, "MAX_STAGED_TABLE_BYTES", 100)
    with pytest.raises(ManagedPipelineValidationError, match="smaller table"):
        tables.payload([ROWS])


def _function(source: str) -> Function:
    return Function(id=uuid.uuid4(), project_id=uuid.uuid4(), name="read", source_code=source)


def test_a_function_reads_a_staged_table_as_its_rows(tables: staged.StagedTables) -> None:
    source = """
def run(context):
    small, large = context["inputs"]
    rows = large["rows"]
    if not isinstance(rows, list):
        rows = []
    for row in rows:
        row["name"] = str(row.get("name")).strip()
    return {
        "outputs": [],
        "small": small["rows"],
        "count": len(rows),
        "rows": [dict(row) for row in rows],
        "keys": sorted(large),
    }
"""
    inputs = [
        {"rows": [{"n": 1}]},
        {"columns": ["n"], **tables.payload([ROWS])},
    ]
    manifest = _execute_function_subprocess(
        _function(source), {"inputs": inputs}, set(), staged_tables=tables
    )
    assert manifest["small"] == [{"n": 1}]
    assert manifest["count"] == len(ROWS)
    assert manifest["rows"] == [{**row, "name": str(row["name"]).strip()} for row in ROWS]
    assert manifest["keys"] == ["columns", "rows"]


def test_a_marker_for_another_file_reads_nothing(tables: staged.StagedTables) -> None:
    tables.payload([ROWS])
    forged = {staged.STAGE_TABLE_KEY: {"name": "../../etc/passwd"}}
    manifest = _execute_function_subprocess(
        _function("def run(context):\n    return {'entry': context['inputs'][0]}\n"),
        {"inputs": [forged]},
        set(),
        staged_tables=tables,
    )
    assert manifest["entry"] == {}
    assert function_inputs._without_stage_marker(forged) == {}


def test_a_large_input_table_is_staged(
    tables: staged.StagedTables, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project(id=uuid.uuid4(), tenant_id=uuid.uuid4(), name="Pages")
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Pages",
        pg_table_name="data_pages",
        columns=[],
        row_count=len(ROWS),
    )

    @contextmanager
    def stream(_session: Any, opened: DataTable) -> Any:
        assert opened is table
        yield SimpleNamespace(
            columns=["n", "name", "tags"], source="transaction", iter_batches=lambda: iter([ROWS])
        )

    monkeypatch.setattr(function_inputs, "open_row_stream", stream)
    entry = function_inputs._datatable_input_payload(
        SimpleNamespace(get=lambda _model, _key: table),  # type: ignore[arg-type]
        project,
        asset_id=str(table.id),
        staged_tables=tables,
    )
    assert "rows" not in entry
    assert entry[staged.STAGE_TABLE_KEY]["rows"] == entry["row_count"] == len(ROWS)
    assert entry["columns"] == ["n", "name", "tags"]
