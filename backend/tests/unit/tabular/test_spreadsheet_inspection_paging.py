"""Spreadsheet inspection refuses oversized reads and exposes complete pages."""

import uuid
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from backend.core.agent.spreadsheet.query_tools import QuerySpreadsheetWorkspaceTool
from backend.core.spreadsheets import workbook_action_queries
from backend.core.spreadsheets.workbook_action_budget import validate_workbook_action_shape
from backend.core.spreadsheets.workbook_action_types import SpreadsheetActionError
from backend.core.spreadsheets.workbook_actions import SpreadsheetWorkbookActionService


def _workbook(count: int) -> dict:
    return {
        "id": "book",
        "name": "Book",
        "sheetOrder": ["sheet"],
        "sheets": {
            "sheet": {
                "id": "sheet",
                "name": "Sheet",
                "cellData": {
                    str(row): {"0": {"f": "=1", "v": 1, "s": "style"}} for row in range(count)
                },
            }
        },
        "styles": {"style": {"bl": 1}},
    }


@pytest.mark.parametrize(
    "action,key", [("read_formulas", "formulas"), ("read_styles", "styled_cells")]
)
def test_inspection_refuses_unpaged_overflow_and_pages_without_losing_cells(action, key):
    service = SpreadsheetWorkbookActionService(workspace_id="book", workbook_name="Book")
    state = _workbook(10_001)
    refused = service.query(state, {"action": action})
    assert refused["code"] == "spreadsheet_read_limit"
    first = service.query(state, {"action": action, "page_size": 10_000})
    assert len(first[key]) == 10_000
    assert first["next_offset"] == 10_000
    last = service.query(
        state,
        {"action": action, "page_size": 10_000, "offset": 10_000, "expected_revision": "revision"},
    )
    assert [cell["row"] for cell in last[key]] == [10_000]
    assert last["next_offset"] is None
    if action == "read_styles":
        assert first["styles"] == last["styles"] == {"style": {"bl": 1}}


@pytest.mark.parametrize(
    "action,key", [("read_formulas", "formulas"), ("read_styles", "styled_cells")]
)
def test_inspection_accepts_the_inclusive_unpaged_boundary(action, key):
    service = SpreadsheetWorkbookActionService(workspace_id="book", workbook_name="Book")
    result = service.query(_workbook(10_000), {"action": action})
    assert len(result[key]) == 10_000
    assert "next_offset" not in result


@pytest.mark.parametrize("action", ["read_formulas", "read_styles"])
@pytest.mark.parametrize(
    "field,value",
    [
        ("page_size", 0),
        ("page_size", 10_001),
        ("page_size", True),
        ("offset", -1),
        ("offset", True),
    ],
)
def test_invalid_inspection_page_is_refused_by_preflight(action, field, value):
    with pytest.raises(SpreadsheetActionError):
        validate_workbook_action_shape(
            {"action": action, "input": {field: value}, "expected_revision": "revision"}
        )


@pytest.mark.parametrize("action", ["read_formulas", "read_styles"])
def test_continuation_requires_the_original_revision(action):
    with pytest.raises(SpreadsheetActionError, match="expected_revision"):
        validate_workbook_action_shape({"action": action, "input": {"offset": 1}})


@pytest.mark.parametrize("action", ["read_formulas", "read_styles"])
def test_inspection_stops_iterating_after_one_page(monkeypatch, action):
    def cells(*args, **kwargs):
        for row in range(4):
            if row == 3:
                raise AssertionError("read past the single lookahead cell")
            yield {"row": row}

    monkeypatch.setattr(workbook_action_queries, "_inspection_cells", cells)
    service = SpreadsheetWorkbookActionService(workspace_id="book", workbook_name="Book")
    result = service.query(_workbook(0), {"action": action, "page_size": 2})
    assert result["next_offset"] == 2


def test_invalid_page_is_refused_before_workbook_normalization(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("workbook loaded before page validation")

    monkeypatch.setattr(
        "backend.core.spreadsheets.workbook_actions.normalize_workbook_bounds", fail
    )
    service = SpreadsheetWorkbookActionService(workspace_id="book", workbook_name="Book")
    result = service.query({}, {"action": "read_formulas", "input": {"page_size": 10_001}})
    assert "page_size" in result["error"]


@pytest.mark.parametrize("action", ["read_formulas", "read_styles"])
def test_inspection_refuses_invalid_saved_cells_before_normalization(monkeypatch, action):
    state = _workbook(0)
    state["sheets"]["sheet"]["cellData"] = {"-1": {"0": {"f": "=1", "s": "style"}}}
    workspace_id = uuid.uuid4()
    tool = QuerySpreadsheetWorkspaceTool(lambda: nullcontext(), uuid.uuid4())
    monkeypatch.setattr(
        tool,
        "_resolve",
        lambda *_: SimpleNamespace(id=workspace_id, name="Book", state_json=state),
    )
    with pytest.raises(ValueError, match="invalid cell row"):
        tool._query_workbook_action(workspace_id, {"action": action})


def test_continuation_rejects_a_changed_workbook(monkeypatch):
    workspace_id = uuid.uuid4()
    tool = QuerySpreadsheetWorkspaceTool(lambda: nullcontext(), uuid.uuid4())
    monkeypatch.setattr(
        tool,
        "_resolve",
        lambda *_: SimpleNamespace(id=workspace_id, name="Book", state_json=_workbook(2)),
    )
    result = tool._query_workbook_action(
        workspace_id,
        {
            "action": "read_formulas",
            "input": {"page_size": 1, "offset": 1},
            "expected_revision": "stale",
        },
    )
    assert "changed" in result["error"]
