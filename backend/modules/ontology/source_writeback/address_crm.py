"""HubSpot and Salesloft: a synced row is one CRM record, written by id.

Both sync one provider record per row and keep the complete record beside the
row (``lodge_source_json``), so each synced column is traced to its exact
provider field. Neither provider offers a conditional write; their writers
compare the record's version (``updatedAt`` / ``updated_at``) just before
sending and, when it moved, report the current value of every field being
set. The executor then retries with the new version when those fields still
hold what Lodge read, and treats it as a conflict when they do not.
"""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.source_writeback.addressing import (
    CellWrite,
    Unaddressable,
    WriterCall,
    register_addresser,
)
from backend.modules.ontology.source_writeback.record_rows import (
    RecordAddresser,
    one_row,
    required_text,
    scalar_values,
    source_record,
)

HUBSPOT_RECORD_TYPES = {
    "hubspot:contacts": "Contact",
    "hubspot:companies": "Company",
    "hubspot:deals": "Deal",
}
#: Record fields HubSpot sets itself; a Lodge edit never writes them.
HUBSPOT_READ_ONLY = frozenset(
    {
        "id",
        "createdAt",
        "updatedAt",
        "archived",
        "associations",
        "hs_object_id",
        "createdate",
        "lastmodifieddate",
    }
)
SALESLOFT_PEOPLE_PATH = "salesloft:people"
#: Person fields Salesloft sets itself.
SALESLOFT_READ_ONLY = frozenset(
    {
        "id",
        "created_at",
        "updated_at",
        "last_contacted_at",
        "last_replied_at",
        "display_name",
        "eu_resident",
        "untouched",
        "hot_lead",
        "bouncing",
        "counts",
    }
)


def _locations(writes: list[CellWrite], provider: str, label: str) -> dict[str, str]:
    return {write.cell.column: f"{provider} {label}, field {write.cell.column}" for write in writes}


class HubSpotAddresser(RecordAddresser):
    connector_type = "hubspot"
    version_field = "updatedAt"

    def address(self, session: Any, writes: list[CellWrite]) -> WriterCall:
        cell = one_row(writes)
        record_type = HUBSPOT_RECORD_TYPES.get(str(cell.table.source_path or ""))
        if record_type is None:
            raise Unaddressable(
                f"{cell.table.display_name!r} is not a HubSpot contacts, companies, or deals "
                "table, so Lodge cannot edit its records."
            )
        record = source_record(cell, "HubSpot")
        record_id = required_text(record, "id", cell, "HubSpot")
        version = required_text(record, "updatedAt", cell, "HubSpot")
        values, fields = scalar_values(
            writes, record, provider="HubSpot", read_only=HUBSPOT_READ_ONLY.__contains__
        )
        return WriterCall(
            connector_type=self.connector_type,
            connector_id=writes[0].connector_id,
            record_type=record_type,
            operation="update",
            record={"id": record_id, "updatedAt": version, **values},
            target_key=f"{record_type}:{record_id}",
            locations=_locations(writes, "HubSpot", f"{record_type.lower()} {record_id}"),
            fields=fields,
            writes=tuple(writes),
        )


class SalesloftAddresser(RecordAddresser):
    connector_type = "salesloft"
    version_field = "updated_at"

    def address(self, session: Any, writes: list[CellWrite]) -> WriterCall:
        cell = one_row(writes)
        if str(cell.table.source_path or "") != SALESLOFT_PEOPLE_PATH:
            raise Unaddressable(
                f"{cell.table.display_name!r} is not the Salesloft people table; Lodge edits "
                "only Salesloft people."
            )
        record = source_record(cell, "Salesloft")
        person_id = required_text(record, "id", cell, "Salesloft")
        version = required_text(record, "updated_at", cell, "Salesloft")
        values, fields = scalar_values(
            writes, record, provider="Salesloft", read_only=SALESLOFT_READ_ONLY.__contains__
        )
        return WriterCall(
            connector_type=self.connector_type,
            connector_id=writes[0].connector_id,
            record_type="Person",
            operation="update",
            record={"id": person_id, "updated_at": version, **values},
            target_key=f"Person:{person_id}",
            locations=_locations(writes, "Salesloft", f"person {person_id}"),
            fields=fields,
            writes=tuple(writes),
        )


register_addresser(HubSpotAddresser())
register_addresser(SalesloftAddresser())

__all__ = ["HubSpotAddresser", "SalesloftAddresser"]
