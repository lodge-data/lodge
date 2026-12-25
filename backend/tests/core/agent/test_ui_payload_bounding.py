"""Bounding for the operator-facing copy of a tool result.

The regression these cover: the ``tool_result`` event carried the full
parsed result to the browser AND into persisted message metadata, so a
tool returning a quarter-million rows streamed all of them, stored all of
them, and asked the client to render all of them.

The contract is a labelled preview, never a silent cut: whatever gets
bounded has to show up in ``_ui_bounded`` with its real total, and the
scalars the client dispatches on have to survive.
"""

import json

from backend.core.agent.loop.ui_payload import (
    MAX_PREVIEW_ITEMS,
    MAX_RESULT_BYTES,
    bound_ui_tool_result,
)


def test_small_result_passes_through_unchanged() -> None:
    result = {"render_hint": "table", "rows": [{"a": 1}], "row_count": 1}
    assert bound_ui_tool_result(result) == result


def test_no_bounding_marker_when_nothing_was_bounded() -> None:
    bounded = bound_ui_tool_result({"render_hint": "table", "rows": []})
    assert "_ui_bounded" not in bounded
    assert "truncated" not in bounded


def test_oversized_rows_are_capped_and_labelled() -> None:
    rows = [{"i": i} for i in range(250_000)]
    bounded = bound_ui_tool_result({"render_hint": "table", "rows": rows})

    assert len(bounded["rows"]) == MAX_PREVIEW_ITEMS
    assert bounded["truncated"] is True
    # The real total survives so the client can say "showing 200 of N".
    assert bounded["_ui_bounded"]["rows"] == {
        "shown": MAX_PREVIEW_ITEMS,
        "total": 250_000,
    }


def test_capped_rows_preserve_order_from_the_front() -> None:
    rows = [{"i": i} for i in range(1_000)]
    bounded = bound_ui_tool_result({"rows": rows})
    assert bounded["rows"][0] == {"i": 0}
    assert bounded["rows"][-1] == {"i": MAX_PREVIEW_ITEMS - 1}


def test_graph_nodes_and_edges_are_both_capped() -> None:
    result = {
        "render_hint": "network",
        "nodes": [{"id": str(i), "name": str(i), "type": "person"} for i in range(5_000)],
        "edges": [{"source": "0", "target": str(i)} for i in range(9_000)],
        "node_count": 5_000,
        "edge_count": 9_000,
    }
    bounded = bound_ui_tool_result(result)

    assert len(bounded["nodes"]) == MAX_PREVIEW_ITEMS
    assert len(bounded["edges"]) == MAX_PREVIEW_ITEMS
    # Counts are scalars, so the header still reports the true graph size.
    assert bounded["node_count"] == 5_000
    assert bounded["edge_count"] == 9_000


def test_render_hint_survives_the_size_backstop() -> None:
    # One giant string that no per-collection cap can reach.
    result = {"render_hint": "table", "blob": "x" * (MAX_RESULT_BYTES * 2)}
    bounded = bound_ui_tool_result(result)

    assert len(json.dumps(bounded, default=str)) <= MAX_RESULT_BYTES
    # Without render_hint the client cannot choose a renderer at all.
    assert bounded["render_hint"] == "table"
    assert bounded["_ui_bounded"]["blob"]["shown"] == 0


def test_error_message_survives_the_size_backstop() -> None:
    result = {"error": "boom", "message": "context", "payload": "y" * (MAX_RESULT_BYTES * 2)}
    bounded = bound_ui_tool_result(result)

    assert bounded["error"] == "boom"
    assert bounded["message"] == "context"
    assert len(json.dumps(bounded, default=str)) <= MAX_RESULT_BYTES


def test_structural_lists_are_not_capped() -> None:
    # Capping columns would silently change the table's shape rather than
    # how much of it is shown; the size backstop covers the pathological case.
    columns = [f"c{i}" for i in range(MAX_PREVIEW_ITEMS + 50)]
    bounded = bound_ui_tool_result({"render_hint": "table", "columns": columns, "rows": []})
    assert bounded["columns"] == columns


def test_nested_collections_are_capped() -> None:
    result = {"data": {"records": [{"i": i} for i in range(5_000)]}}
    bounded = bound_ui_tool_result(result)

    assert len(bounded["data"]["records"]) == MAX_PREVIEW_ITEMS
    assert bounded["_ui_bounded"]["data.records"]["total"] == 5_000


def test_tool_reported_bounds_are_not_overwritten() -> None:
    # project_sql_query_tool already caps its own rows and publishes the
    # real total; this module must not clobber that with a post-cap count.
    result = {
        "render_hint": "table",
        "rows": [{"i": i} for i in range(1_000)],
        "row_count": 999_999,
        "truncated": True,
        "_ui_bounded": {"rows": {"shown": 1_000, "total": 999_999}},
    }
    bounded = bound_ui_tool_result(result)

    assert bounded["row_count"] == 999_999
    assert bounded["_ui_bounded"]["rows"]["total"] == 999_999


def test_non_dict_results_pass_through() -> None:
    assert bound_ui_tool_result("ok") == "ok"
    assert bound_ui_tool_result(None) is None
    assert bound_ui_tool_result(42) == 42


def test_oversized_non_dict_result_is_replaced_with_a_marker() -> None:
    bounded = bound_ui_tool_result("z" * (MAX_RESULT_BYTES * 2))
    assert bounded["truncated"] is True
    assert bounded["_ui_bounded"]["result"]["shown"] == 0
