"""Epicor BAQ rows, NetSuite memos, Paperless Parts quote statuses and ERPNext fields.

ERPNext checks the time a record was last changed, so its edits never overwrite
a newer change. None of the other three writers can check that the record is
unchanged before it writes: an Epicor BAQ update is a plain PATCH of the row,
and NetSuite has no version for its memo edit. So they are
``conflict_checked = False``: a mapping whose policy refuses to overwrite
source changes never writes through them (the planner says why), and one whose
policy lets the Lodge edit win writes the value as the latest.
"""

from __future__ import annotations

import re
from typing import Any

from backend.core.connectors.providers.erpnext_writeback import RECORD_TYPE, is_managed
from backend.core.connectors.sources.erpnext import record_type_of, resource_url
from backend.models.connectors.configs import ConnectorConfig
from backend.modules.ontology.source_writeback.addressing import (
    CellWrite,
    Unaddressable,
    WriterCall,
    register_addresser,
    text_value,
)
from backend.modules.ontology.source_writeback.record_rows import (
    RecordAddresser,
    one_row,
    provider_field,
    required_text,
    scalar_field,
    scalar_values,
    source_record,
)

_BAQ_DATA_PATH = re.compile(r"/api/v2/odata/[^/]+/BaqSvc/[^/]+/Data$")
#: The synced Paperless Parts quotes table (``PaperlessPartsSource.source_path("quotes")``).
PAPERLESS_QUOTES_PATH = "https://api.paperlessparts.com/v1/quotes/public"
#: The quote statuses Paperless Parts lets an integration set.
PAPERLESS_QUOTE_STATUSES = ("outstanding", "cancelled", "lost", "trash")
_NETSUITE_ORDERS_PATH = re.compile(
    r"^https://[a-z0-9-]+\.suitetalk\.api\.netsuite\.com/services/rest/record/v1/purchaseOrder$"
)
#: Epicor row-state fields the BAQ service manages.
EPICOR_RESERVED = frozenset({"rowmod", "rowmode", "sysrowid", "sysrevid"})


class EpicorAddresser(RecordAddresser):
    connector_type = "epicor"
    conflict_checked = False

    def address(self, session: Any, writes: list[CellWrite]) -> WriterCall:
        cell = one_row(writes)
        if not _BAQ_DATA_PATH.search(str(cell.table.source_path or "")):
            raise Unaddressable(
                f"{cell.table.display_name!r} is not an Epicor BAQ results table, so Lodge "
                "cannot edit its rows."
            )
        connector = session.get(ConnectorConfig, cell.table.connector_config_id)
        keys = (connector.config_json or {}).get("primary_keys") if connector is not None else None
        if not isinstance(keys, list) or not keys or not all(isinstance(k, str) for k in keys):
            raise Unaddressable(
                "This Epicor connection does not name the BAQ's key columns, so Lodge cannot "
                "address one row."
            )
        record = source_record(cell, "Epicor")
        row: dict[str, Any] = {}
        for key in keys:
            if record.get(key) in (None, ""):
                raise Unaddressable(
                    f"The Epicor row behind this record has no {key!r} key value, so Lodge "
                    "cannot address it."
                )
            row[key] = record[key]
        fields: dict[str, str] = {}
        for write in writes:
            column = write.cell.column
            field = provider_field(record, column, write.cell, "Epicor")
            if field in keys or field.lower() in EPICOR_RESERVED:
                raise Unaddressable(
                    f"Epicor field {field!r} identifies or tracks the row, so Lodge does not "
                    "write it."
                )
            scalar_field(record, field, column, "Epicor")
            row[field] = text_value(write.value)
            fields[column] = field
        key_text = ",".join(f"{key}={row[key]}" for key in keys)
        return WriterCall(
            connector_type=self.connector_type,
            connector_id=writes[0].connector_id,
            record_type="Row",
            operation="update",
            record={"row": row},
            target_key=f"Row:{key_text}",
            locations={
                write.cell.column: f"Epicor BAQ row {key_text}, {fields[write.cell.column]}"
                for write in writes
            },
            fields=fields,
            writes=tuple(writes),
        )


class NetSuiteAddresser(RecordAddresser):
    connector_type = "netsuite"
    conflict_checked = False

    def address(self, session: Any, writes: list[CellWrite]) -> WriterCall:
        cell = one_row(writes)
        if not _NETSUITE_ORDERS_PATH.match(str(cell.table.source_path or "")):
            raise Unaddressable(
                f"{cell.table.display_name!r} is not the NetSuite purchase orders table, so "
                "Lodge cannot edit its records."
            )
        record = source_record(cell, "NetSuite")
        order_id = required_text(record, "id", cell, "NetSuite")
        if len(writes) != 1 or provider_field(record, cell.column, cell, "NetSuite") != "memo":
            raise Unaddressable("Lodge writes only a purchase order's memo back to NetSuite.")
        value = text_value(writes[0].value)
        return WriterCall(
            connector_type=self.connector_type,
            connector_id=writes[0].connector_id,
            record_type="PurchaseOrder",
            operation="update",
            record={"id": order_id, "memo": "" if value is None else str(value)},
            target_key=f"PurchaseOrder:{order_id}",
            locations={cell.column: f"NetSuite purchase order {order_id}, memo"},
            fields={cell.column: "memo"},
            writes=tuple(writes),
        )


class PaperlessQuoteAddresser(RecordAddresser):
    connector_type = "paperless_parts"
    conflict_checked = False

    def address(self, session: Any, writes: list[CellWrite]) -> WriterCall:
        cell = one_row(writes)
        if str(cell.table.source_path or "") != PAPERLESS_QUOTES_PATH:
            raise Unaddressable(
                f"{cell.table.display_name!r} is not the Paperless Parts quotes table; Lodge "
                "edits only a quote's status there."
            )
        record = source_record(cell, "Paperless Parts")
        number = required_text(record, "number", cell, "Paperless Parts")
        revision = record.get("revision_number")
        if not isinstance(revision, int) or isinstance(revision, bool) or revision < 0:
            raise Unaddressable(
                "The Paperless Parts quote behind this row has no revision number, which Lodge "
                "needs to address it. Sync it again, then retry."
            )
        if len(writes) != 1 or provider_field(record, cell.column, cell, "Paperless Parts") != (
            "status"
        ):
            raise Unaddressable("Lodge writes only a quote's status back to Paperless Parts.")
        status = str(text_value(writes[0].value) or "").strip().lower()
        if status not in PAPERLESS_QUOTE_STATUSES:
            raise Unaddressable(
                f"Paperless Parts accepts a quote status of {', '.join(PAPERLESS_QUOTE_STATUSES)}, "
                f"not {writes[0].value!r}."
            )
        return WriterCall(
            connector_type=self.connector_type,
            connector_id=writes[0].connector_id,
            record_type="Quote",
            operation="update",
            record={"number": number, "revision": revision, "status": status},
            target_key=f"Quote:{number}:{revision}",
            locations={cell.column: f"Paperless Parts quote {number} revision {revision}, status"},
            fields={cell.column: "status"},
            writes=tuple(writes),
        )


class ERPNextAddresser(RecordAddresser):
    connector_type = "erpnext"
    version_field = "modified"

    def address(self, session: Any, writes: list[CellWrite]) -> WriterCall:
        cell = one_row(writes)
        path = str(cell.table.source_path or "")
        names = record_type_of(path)
        if names is None:
            raise Unaddressable(
                f"{cell.table.display_name!r} is not a table of ERPNext records, so Lodge "
                "cannot edit its rows."
            )
        connector = session.get(ConnectorConfig, cell.table.connector_config_id)
        site = resource_url(connector.config_json or {}) if connector is not None else None
        if site is None or not path.startswith(site + "/"):
            raise Unaddressable(
                f"{cell.table.display_name!r} was read from a different ERPNext site than this "
                "connection now uses. Sync it again, then retry."
            )
        doctype, *line_type = names
        record = source_record(cell, "ERPNext")
        row_id = required_text(record, "name", cell, "ERPNext")
        values, fields = scalar_values(writes, record, provider="ERPNext", read_only=is_managed)
        body: dict[str, Any] = {
            "doctype": doctype,
            "name": row_id,
            "values": values,
            "modified": required_text(record, "modified", cell, "ERPNext"),
        }
        if line_type:
            body["name"] = required_text(record, "parent", cell, "ERPNext")
            body["line"] = row_id
            body["line_table"] = required_text(record, "parentfield", cell, "ERPNext")
        where = f"ERPNext {doctype} {body['name']}" + (
            f", line {record.get('idx') or row_id}" if line_type else ""
        )
        return WriterCall(
            connector_type=self.connector_type,
            connector_id=writes[0].connector_id,
            record_type=RECORD_TYPE,
            operation="update",
            record=body,
            target_key=f"{names[-1]}:{row_id}",
            locations={column: f"{where}, {field}" for column, field in fields.items()},
            fields=fields,
            writes=tuple(writes),
        )


register_addresser(EpicorAddresser())
register_addresser(ERPNextAddresser())
register_addresser(NetSuiteAddresser())
register_addresser(PaperlessQuoteAddresser())

__all__ = ["ERPNextAddresser", "EpicorAddresser", "NetSuiteAddresser", "PaperlessQuoteAddresser"]
