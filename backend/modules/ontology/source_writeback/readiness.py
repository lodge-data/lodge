"""Check whether a Lodge edit can reach one source column, from configuration alone.

Nothing here reads rows, credentials or providers. Each check answers in the
words a builder needs ("Lodge can read this sheet but not edit it") and names
the one action that fixes it, so the review can offer that action in place.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import select as sa_select
from sqlmodel import Session, col

from backend.core.connectors.providers.erpnext_writeback import RECORD_TYPE, is_managed
from backend.core.connectors.providers.rest_tables import SOURCE_JSON_COLUMN
from backend.core.connectors.service_state import connection_in_service
from backend.core.connectors.sources.erpnext import record_type_of
from backend.core.connectors.writers import write_action
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.tables.ingestion.column_schema import is_internal_column, sanitize_column_name
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.source_writeback.address_crm import (
    HUBSPOT_READ_ONLY,
    HUBSPOT_RECORD_TYPES,
    SALESLOFT_PEOPLE_PATH,
    SALESLOFT_READ_ONLY,
)
from backend.modules.ontology.source_writeback.address_directory import (
    DIRECTORY_FIELDS,
    DIRECTORY_USERS_PATH,
)
from backend.modules.ontology.source_writeback.address_erp import (
    _BAQ_DATA_PATH,
    _NETSUITE_ORDERS_PATH,
    EPICOR_RESERVED,
    PAPERLESS_QUOTES_PATH,
)
from backend.modules.ontology.source_writeback.address_sheets import _sheet_of
from backend.modules.ontology.source_writeback.address_work import (
    ASANA_FIELDS,
    ASANA_TASKS_PATH,
    CALENDAR_EVENTS_PATH,
    CALENDAR_FIELDS,
    QUO_TASKS_PATH,
    QUO_TEXT_FIELDS,
)
from backend.modules.ontology.source_writeback.addressing import Unaddressable, addresser_for

# Synced record types, distinct from writers that only create or send records.
_RECORDS = {
    "google_drive": "Row",
    "salesloft": "Person",
    "asana": "Task",
    "google_calendar": "Event",
    "google_directory": "User",
    "quo": "Task",
    "epicor": "Row",
    "erpnext": RECORD_TYPE,
    "netsuite": "PurchaseOrder",
    "paperless_parts": "Quote",
}
_PATHS = {
    "salesloft": SALESLOFT_PEOPLE_PATH,
    "asana": ASANA_TASKS_PATH,
    "google_calendar": CALENDAR_EVENTS_PATH,
    "google_directory": DIRECTORY_USERS_PATH,
    "quo": QUO_TASKS_PATH,
    "paperless_parts": PAPERLESS_QUOTES_PATH,
}
_FIELDS = {
    "asana": ASANA_FIELDS,
    "google_calendar": CALENDAR_FIELDS,
    "google_directory": tuple(DIRECTORY_FIELDS),
    "quo": (*QUO_TEXT_FIELDS, "status"),
    "netsuite": ("memo",),
    "paperless_parts": ("status",),
}

#: Stored name of the complete provider record column kept beside synced rows.
_SOURCE_JSON = sanitize_column_name(SOURCE_JSON_COLUMN)
# Synced column names are sanitized on ingest (``updatedAt`` -> ``updatedat``).
_HUBSPOT_READ_ONLY = (
    HUBSPOT_READ_ONLY | {sanitize_column_name(c) for c in HUBSPOT_READ_ONLY} | {_SOURCE_JSON}
)
_SALESLOFT_READ_ONLY = (
    SALESLOFT_READ_ONLY | {sanitize_column_name(c) for c in SALESLOFT_READ_ONLY} | {_SOURCE_JSON}
)

#: Sources whose records are things that happened (a sent email, a call). Lodge never edits them.
_EVENT_SOURCES = frozenset({"gmail", "quo", "twilio", "whatsapp", "slack", "microsoft_outlook"})
EVENT_REASON = (
    "This is a record of something that happened, like a sent email. Lodge doesn't change it."
)

Fix = Literal["allow_edits", "reconnect", "pick_column", "review"]

#: Setup steps after which the source takes the edit unchanged: an edit made
#: meanwhile is kept in Lodge and queued, then written when the step is done.
QUEUED_FIXES: frozenset[str] = frozenset({"allow_edits", "reconnect", "pick_column"})


@dataclass(frozen=True)
class Problem:
    """Why an edit will not reach one source column, and the action that fixes it."""

    reason: str
    fix: Fix
    #: The connection permission ``allow_edits`` requests.
    action: str | None = None


@dataclass(frozen=True)
class ReadOnly:
    """The source can never take this edit; it is not a setup problem."""

    reason: str


def _column_read_only(table: Any, column: str) -> bool:
    """Whether ``column`` of a writable synced ``table`` is inherently read-only in the source."""
    kind = table.connector_type
    if kind in _FIELDS and column not in _FIELDS[kind]:
        return True
    if kind == "hubspot" and column in _HUBSPOT_READ_ONLY:
        return True
    if kind == "salesloft" and column in _SALESLOFT_READ_ONLY:
        return True
    if kind == "erpnext" and (is_managed(column) or column == _SOURCE_JSON):
        return True
    if kind == "epicor":
        keys = table.primary_keys if isinstance(table.primary_keys, list) else ()
        key_names = {str(k) for k in keys} | {sanitize_column_name(str(k)) for k in keys}
        if column.lower() in EPICOR_RESERVED or column == _SOURCE_JSON or column in key_names:
            return True
    return False


def table_read_only(table: Any) -> ReadOnly | None:
    """Why Lodge can never edit any column of synced ``table``, or ``None`` if it can."""
    if table is None or not table.connector_type:
        return None
    kind = table.connector_type
    path = table.source_path or ""
    try:
        addresser_for(kind)
        if kind == "google_drive":
            _sheet_of(table)
    except Unaddressable:
        if kind in _EVENT_SOURCES:
            return ReadOnly(EVENT_REASON)
        return ReadOnly("Lodge can read this source but never edits it.")
    record = HUBSPOT_RECORD_TYPES.get(path) if kind == "hubspot" else _RECORDS.get(kind)
    if (
        not record
        or (kind in _PATHS and path != _PATHS[kind])
        or (kind == "epicor" and not _BAQ_DATA_PATH.search(path))
        or (kind == "erpnext" and record_type_of(path) is None)
        or (kind == "netsuite" and not _NETSUITE_ORDERS_PATH.match(path))
    ):
        if kind in _EVENT_SOURCES:
            return ReadOnly(EVENT_REASON)
        return ReadOnly("Lodge can read these records but never edits them.")
    names = [
        str(c.get("name"))
        for c in table.columns or []
        if c.get("name") and not is_internal_column(str(c.get("name")))
    ]
    if names and all(_column_read_only(table, name) for name in names):
        return ReadOnly("Lodge can read these records but never edits them.")
    return None


def target_read_only(table: Any, column: str) -> ReadOnly | None:
    """Why Lodge can never edit ``column`` in ``table``, regardless of connection state."""
    ro = table_read_only(table)
    if ro is not None:
        return ro
    if table is not None and table.connector_type and _column_read_only(table, column):
        return ReadOnly("This field is read-only in the source.")
    return None


def upstream_read_only(tables: Iterable[Any]) -> ReadOnly | None:
    """Read-only reason when every upstream table is read-only; ``None`` if any is editable."""
    found: list[ReadOnly] = []
    for table in tables:
        ro = table_read_only(table)
        if ro is None:
            return None
        found.append(ro)
    if not found:
        return None
    return next((ro for ro in found if ro.reason == EVENT_REASON), found[0])


def check_target(table: Any, column: str, conflict: str) -> Problem | ReadOnly | None:
    """``None`` when an edit of ``column`` in synced ``table`` would be written."""
    if table is None:
        return Problem("Lodge can no longer see this source table.", "review")
    if not table.connector_type:
        return Problem("This table is not synced from a connection.", "pick_column")
    ro = table_read_only(table)
    if ro is not None:
        return ro
    columns = {c.get("name") for c in table.columns or []}
    if column in columns and _column_read_only(table, column):
        return ReadOnly("This field is read-only in the source.")
    if not connection_in_service(table.status, table.last_error_kind):
        return Problem("The connection that syncs it needs reconnecting.", "reconnect")
    if column not in columns:
        return Problem("The chosen column is no longer in this source.", "pick_column")
    kind = table.connector_type
    path = table.source_path or ""
    writer = addresser_for(kind)
    record = HUBSPOT_RECORD_TYPES[path] if kind == "hubspot" else _RECORDS[kind]
    if kind == "epicor" and not table.primary_keys:
        return Problem("Row keys are not set for this source.", "reconnect")
    if not writer.conflict_checked and conflict == "refuse":
        return Problem(
            "This source cannot check for newer changes, and the mapping refuses to overwrite.",
            "review",
        )
    if table.account_id and table.account_status != "active":
        return Problem("The login that syncs it needs reconnecting.", "reconnect")
    action = write_action(kind, record, "update")
    if table.account_id and action not in (table.allowed_actions or []):
        noun = "sheet" if kind == "google_drive" else "source"
        return Problem(f"Lodge can read this {noun} but not edit it.", "allow_edits", action)
    return None


def source_tables(session: Session, project_id: uuid.UUID, ids: set[uuid.UUID]) -> dict:
    """Each table with its connection and login, keyed by id; one query."""
    if not ids:
        return {}
    t, c, a = DataTable, ConnectorConfig, ConnectorAccount
    query = (
        sa_select(
            col(t.id),
            col(t.display_name),
            col(t.columns),
            col(t.source_path),
            col(t.connector_config_id),
            col(c.connector_type),
            col(c.display_name).label("connection_name"),
            col(c.status),
            col(c.last_error_kind),
            col(c.config_json).op("->")("primary_keys").label("primary_keys"),
            col(c.account_id),
            col(a.allowed_actions),
            col(a.status).label("account_status"),
            col(a.owner_user_id).label("account_owner_id"),
        )
        .select_from(t)
        .outerjoin(
            c,
            (col(t.connector_config_id) == c.id)
            & (col(c.project_id) == t.project_id)
            & col(c.tenant_id).is_not_distinct_from(t.tenant_id)
            & branch_scope_clause(c),
        )
        .outerjoin(
            a,
            (col(c.account_id) == a.id)
            & (col(a.connector_type) == c.connector_type)
            & col(a.tenant_id).is_not_distinct_from(c.tenant_id),
        )
        .where(col(t.project_id) == project_id, branch_scope_clause(t), col(t.id).in_(ids))
    )
    return {row.id: row for row in session.execute(query)}


def queues(found: Problem | ReadOnly | None) -> bool:
    """Whether an edit blocked by ``found`` is kept and queued rather than refused."""
    return isinstance(found, Problem) and found.fix in QUEUED_FIXES


def all_queue(found: Iterable[Problem | ReadOnly | None]) -> bool:
    """Whether every block in ``found`` queues the edit (``None`` blocks nothing)."""
    return all(queues(item) for item in found if item is not None)


__all__ = [
    "EVENT_REASON",
    "QUEUED_FIXES",
    "Fix",
    "Problem",
    "ReadOnly",
    "all_queue",
    "check_target",
    "queues",
    "source_tables",
    "table_read_only",
    "target_read_only",
    "upstream_read_only",
]
