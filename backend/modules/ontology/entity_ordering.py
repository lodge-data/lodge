"""Server-side ordering and keyset cursors for entity listings.

An app that wants "the 40 highest-rated players" must not page an entire
entity type into the browser and sort there. ``order_by`` sorts the id query
on one canonical property (through the typed sidecar) or on a built-in
column, and a cursor continues from the last row without OFFSET, so deep
pages cost the same as the first one.

A cursor names only the last row's id; the boundary value is re-derived on
the server under the same guards as the sort itself. Row position therefore
never reveals a value the caller may not read: the sort reads the typed
sidecar under row-level security, which withholds every value row of a record
whose protected value the caller is not cleared for, and a non-read operation
sorts a property it may not use as if the value were absent.
"""

from __future__ import annotations

import base64
import json
import uuid
from dataclasses import dataclass
from typing import Any, Literal, Mapping

from backend.core.security.sql_safety import validate_identifier
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.property_filters import (
    PROJECT_ENTITY_IDS_SQL,
    TYPED_SIDECAR_COLUMNS,
)
from backend.modules.ontology.property_values.definitions import PropertyDefinition
from backend.modules.ontology.property_values.scope import visible_property_sql
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql
from backend.modules.permissions.data_access.rules import AccessOperation

Direction = Literal["asc", "desc"]

# Built-in sort columns on the entity row itself. ``mention_count`` descending
# is the historical default order of every entity listing. Every column here
# is NOT NULL; ordering_sql relies on that to omit NULLS LAST.
_BUILTIN_COLUMNS: dict[str, str] = {
    "mention_count": "mention_count",
    "name": "canonical_name",
    "updated_at": "updated_at",
    "created_at": "created_at",
}
MAX_ORDER_KEY_LENGTH = 200
MAX_CURSOR_LENGTH = 400


@dataclass(frozen=True)
class EntityOrder:
    key: str
    direction: Direction
    # "builtin" sorts on an entities column; "property" joins the sidecar.
    kind: Literal["builtin", "property"]
    value_type: str

    @property
    def spec(self) -> str:
        return f"{self.key}:{self.direction}"


@dataclass(frozen=True)
class CursorBoundary:
    """The row a page continues after: its id and its guarded sort value."""

    entity_id: uuid.UUID
    sort_value: Any


@dataclass(frozen=True)
class OrderingSql:
    join: str
    sort_expression: str
    order_clause: str
    cursor_predicate: str
    params: dict[str, Any]
    #: ``order_clause`` over a page's selected ``sort_value`` and ``id``, for
    #: an outer query that merges pages read separately.
    output_order_clause: str = "sort_value, id"


def order_requires_property_definitions(raw: str | None) -> bool:
    """Whether ``parse_entity_order(raw, ...)`` consults canonical property definitions."""

    if not raw:
        return False
    key, _, _ = raw.partition(":")
    return bool(key) and key not in _BUILTIN_COLUMNS


def parse_entity_order(
    raw: str | None,
    *,
    definitions_by_name: Mapping[str, PropertyDefinition],
) -> EntityOrder:
    """Parse ``key`` or ``key:asc|desc``; raise ValueError on bad input."""

    if raw is None or raw == "":
        return EntityOrder(
            key="mention_count", direction="desc", kind="builtin", value_type="number"
        )
    key, _, direction_text = raw.partition(":")
    if direction_text not in ("", "asc", "desc"):
        raise ValueError(f"Invalid order_by {raw!r}: direction must be asc or desc")
    direction: Direction = "desc" if direction_text == "desc" else "asc"
    if not key or len(key) > MAX_ORDER_KEY_LENGTH:
        raise ValueError(f"Invalid order_by {raw!r}: expected 'key' or 'key:asc|desc'")
    if key in _BUILTIN_COLUMNS:
        return EntityOrder(key=key, direction=direction, kind="builtin", value_type="builtin")
    definition = definitions_by_name.get(key)
    value_type = definition.value_type if definition is not None else "string"
    return EntityOrder(key=key, direction=direction, kind="property", value_type=value_type)


def encode_entity_cursor(entity_id: uuid.UUID, order: EntityOrder) -> str:
    """An opaque continuation token: the last row's id, bound to its ordering."""

    payload = json.dumps({"i": str(entity_id), "o": order.spec}, separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")


def decode_entity_cursor(raw: str, *, order: EntityOrder) -> uuid.UUID:
    """The entity id a cursor continues after; ValueError unless minted for ``order``."""

    if len(raw) > MAX_CURSOR_LENGTH:
        raise ValueError("Invalid cursor")
    try:
        padded = raw + "=" * (-len(raw) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        entity_id = uuid.UUID(str(payload["i"]))
        spec = payload["o"]
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid cursor") from exc
    if spec != order.spec:
        raise ValueError("Cursor was issued for a different order_by")
    return entity_id


def sort_value_sql(value_type: str, alias: str) -> str:
    """The value a property order sorts on, read from sidecar row ``alias``.

    A date property usually names an instant. ``value_date`` keeps only the
    day, so sorting on it alone puts everything published today in arbitrary
    order and the newest row is whichever one Postgres reached first. Sort on
    the instant where the value had one, falling back to the day for bare
    dates and for rows written before the sidecar kept the time.
    """

    validate_identifier(alias, "sidecar alias")
    if value_type == "date":
        return f"COALESCE({alias}.value_timestamp, {alias}.value_date::timestamptz)"
    return f"{alias}.{TYPED_SIDECAR_COLUMNS.get(value_type, 'value_text')}"


def direction_sql(order: EntityOrder) -> str:
    return "DESC" if order.direction == "desc" else "ASC"


def ordering_sql(
    order: EntityOrder,
    boundary: CursorBoundary | None,
    *,
    operation: AccessOperation = "read",
    entity_alias: str = "entity_row",
    cursor_name_cte: bool = False,
) -> OrderingSql:
    """SQL fragments for the id query: sort join, ORDER BY and keyset predicate.

    The enclosing statement must bind ``:project_id`` and ``:tenant_id`` (the
    read-model queries do). A record whose sort property is denied for
    ``operation`` sorts as if it had no value. The sort expression is exposed
    so the caller can select it when resolving a cursor boundary.
    """

    validate_identifier(entity_alias, "entity alias")
    if cursor_name_cte and (order.kind != "builtin" or order.key != "name"):
        raise ValueError("Cursor name CTE requires a name order")
    params: dict[str, Any] = {}
    if order.kind == "builtin":
        join = ""
        sort_expression = f"{entity_alias}.{_BUILTIN_COLUMNS[order.key]}"
    else:
        sort_column = sort_value_sql(order.value_type, "sort_row")
        params["order_key"] = order.key
        guard, guard_params = operation_admitted_sql(
            kind=AssetKind.ENTITY,
            id_sql=f"{entity_alias}.id",
            candidate_ids_sql=PROJECT_ENTITY_IDS_SQL,
            operation=operation,
            prefix="order_operation",
            property_param="order_key",
        )
        params.update(guard_params)
        branch_guard, branch_params = visible_property_sql("sort_row")
        params.update(branch_params)
        # One row per entity: the extreme value in the sort direction, so an
        # entity with several values for the key sorts by its best one.
        join = f"""
            LEFT JOIN LATERAL (
              SELECT {sort_column} AS sort_value
              FROM ontology_property_values sort_row
              WHERE sort_row.entity_id = {entity_alias}.id
                AND {branch_guard}
                AND (sort_row.project_id = {entity_alias}.project_id) IS NOT FALSE
                AND (sort_row.tenant_id IS NULL OR sort_row.tenant_id = :tenant_id)
                AND sort_row.property_name = :order_key
                AND {sort_column} IS NOT NULL
                AND {guard}
              ORDER BY {sort_column} {direction_sql(order)}
              LIMIT 1
            ) entity_sort ON TRUE
        """
        sort_expression = "entity_sort.sort_value"
    # Built-in columns are NOT NULL, so NULLS LAST changes no row order there,
    # but it does change the sort key: DESC NULLS LAST does not match an
    # index declared DESC (which means NULLS FIRST), and the page becomes a
    # scan of every visible row plus a top-N sort. Only a property sort, whose
    # value is NULL for entities without it, needs the explicit NULLS LAST.
    nulls = "" if order.kind == "builtin" else " NULLS LAST"
    order_clause = f"{sort_expression} {direction_sql(order)}{nulls}, {entity_alias}.id ASC"
    cursor_predicate = ""
    if boundary is not None:
        params["cursor_entity_id"] = boundary.entity_id
        if boundary.sort_value is None:
            cursor_predicate = (
                f"AND {sort_expression} IS NULL AND {entity_alias}.id > :cursor_entity_id\n"
            )
        else:
            cursor_value = (
                "(SELECT canonical_name FROM ordered_page_cursor)"
                if cursor_name_cte
                else ":cursor_sort_value"
            )
            if not cursor_name_cte:
                params["cursor_sort_value"] = boundary.sort_value
            comparison = "<" if order.direction == "desc" else ">"
            cursor_predicate = f"""
                AND (
                  {sort_expression} IS NULL
                  OR {sort_expression} {comparison} {cursor_value}
                  OR ({sort_expression} = {cursor_value}
                      AND {entity_alias}.id > :cursor_entity_id)
                )
            """
    return OrderingSql(
        join=join,
        sort_expression=sort_expression,
        order_clause=order_clause,
        cursor_predicate=cursor_predicate,
        params=params,
        output_order_clause=f"sort_value {direction_sql(order)}{nulls}, id ASC",
    )


__all__ = [
    "CursorBoundary",
    "EntityOrder",
    "MAX_ORDER_KEY_LENGTH",
    "OrderingSql",
    "decode_entity_cursor",
    "direction_sql",
    "encode_entity_cursor",
    "ordering_sql",
    "parse_entity_order",
    "sort_value_sql",
]
