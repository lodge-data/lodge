"""Row shaping helpers for the tabular row-agent asset."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from backend.models.tables.data_tables import DataTable
from backend.modules.asset_locators import datatable_row_locator


def rows_for_agent(datatable: DataTable, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    visible_columns = agent_columns(datatable, rows)
    output: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        identity = row_identity(datatable, row, index)
        row_key = stable_row_key(datatable.id, identity)
        content = "\n".join(
            f"{column}: {stringify_value(row.get(column))}"
            for column in visible_columns
            if row.get(column) not in (None, "")
        )
        locator = datatable_row_locator(
            row_key=row_key,
            identity=identity,
            row_ids=[index + 1],
            columns=visible_columns,
        )
        if datatable.live_transaction_id is not None:
            locator["transaction_id"] = str(datatable.live_transaction_id)
        output.append(
            {
                "row_number": index + 1,
                "row_key": row_key,
                "identity": identity,
                "locator": locator,
                "content": content,
            }
        )
    return output


def agent_columns(datatable: DataTable, rows: list[dict[str, Any]]) -> list[str]:
    declared = [str(column.get("name")) for column in datatable.columns if column.get("name")]
    if not declared and rows:
        declared = list(rows[0].keys())
    return [column for column in declared if not is_internal_column(column)]


def is_internal_column(column: str) -> bool:
    lower = column.lower()
    return (
        lower.startswith("lodge_")
        or lower.startswith("agent_")
        or lower in {"row_id", "row_id_x", "row_id_y"}
    )


def row_identity(datatable: DataTable, row: dict[str, Any], index: int) -> dict[str, Any]:
    pk_columns = [
        column for column in datatable.pk_columns or [] if row.get(column) not in (None, "")
    ]
    if pk_columns:
        return {column: json_safe(row.get(column)) for column in pk_columns}
    if row.get("row_id") not in (None, ""):
        return {"row_id": json_safe(row.get("row_id"))}
    return {"row_number": index + 1}


def stable_row_key(datatable_id: uuid.UUID, identity: dict[str, Any]) -> str:
    payload = json.dumps(
        {"datatable_id": str(datatable_id), "identity": identity},
        sort_keys=True,
        default=str,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def stringify_value(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    return str(value)
