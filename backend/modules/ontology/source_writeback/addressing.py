"""Turn source cells into the registered writer's own update record.

Every connector that can write a source record back has a writer in
``backend.core.connectors.writers``. A writer takes a provider-shaped record
("this HubSpot contact, these properties"); a synced table row knows its
provider record only through what its sync stored. An addresser is that
translation for one connector type: from one synced row and the cells to set
on it, to the writer call that sets exactly them, with the writer's own
conflict check armed against the values Lodge read.

A connector with a writer but no addresser cannot address a single record
from a synced row (it sends messages, creates records, or replaces whole
files); one without a writer is read-only. Both are answered with a reason
the caller shows.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from backend.core.connectors.writers import ConnectorWriteError, write_record_types
from backend.modules.ontology.source_writeback.cells import SourceCell


class Unaddressable(Exception):
    """The row cannot be written through its connector; the message says why."""


@dataclass(frozen=True)
class CellWrite:
    cell: SourceCell
    #: The value to put in the source cell (Lodge's value in its source form).
    value: Any
    #: Refuse the write when the source no longer holds ``cell.read_value``.
    check: bool

    @property
    def connector_id(self) -> uuid.UUID:
        connector_id = self.cell.table.connector_config_id
        if connector_id is None:
            raise Unaddressable("The source table no longer has a connection.")
        return connector_id


@dataclass(frozen=True)
class WriterCall:
    """One writer call that sets the cells of one source record."""

    connector_type: str
    connector_id: uuid.UUID
    record_type: str
    operation: str
    record: dict[str, Any]
    #: Identifies the source record, for the write's receipt.
    target_key: str
    #: Plain words for where the record is, per cell column.
    locations: Mapping[str, str]
    #: The provider field (or sheet column letter) each synced column writes.
    fields: Mapping[str, str]
    writes: tuple[CellWrite, ...]
    #: Direct external URL to each addressed cell/record, per cell column, when known.
    location_urls: Mapping[str, str] = field(default_factory=dict)

    def column_of(self, field: str) -> str | None:
        return next((column for column, name in self.fields.items() if name == field), None)


@dataclass(frozen=True)
class Conflict:
    """The source changed after Lodge read it."""

    #: Current source value per synced column that Lodge was about to set.
    current: Mapping[str, Any]
    #: True when other parts of the record changed too, so the record itself
    #: may no longer be the one Lodge read (a moved row): never overwritten.
    identity_changed: bool
    message: str
    #: The same write armed against the record's current version, for writers
    #: whose check is a whole-record version (HubSpot ``updatedAt``): sent when
    #: the written fields still hold what Lodge read, or when the Lodge edit
    #: wins. ``None`` when the writer checks the cells themselves (Sheets).
    retry_record: dict[str, Any] | None = None


class RowAddresser(Protocol):
    connector_type: str
    #: Whether the writer can refuse a write when the record changed.
    conflict_checked: bool

    def address(self, session: Any, writes: list[CellWrite]) -> WriterCall:
        """The writer call for cells of one synced row; ``Unaddressable`` when impossible."""

    def conflict(self, error: ConnectorWriteError, call: WriterCall) -> Conflict | None:
        """The conflict a refused write reports, or ``None`` for any other failure."""

    def previous(self, response: Mapping[str, Any], call: WriterCall) -> dict[str, Any]:
        """The source's values, per synced column, just before the write replaced them."""

    def preflight(self, context: Any, call: WriterCall) -> None:
        """Checks that need the connection; raise to stop the write.

        Runs beside the write's own reads. Nothing is sent, and nothing read is
        used, until it has passed.
        """


_ADDRESSERS: dict[str, RowAddresser] = {}


def register_addresser(addresser: RowAddresser) -> RowAddresser:
    if addresser.connector_type in _ADDRESSERS:
        raise RuntimeError(f"addresser for {addresser.connector_type!r} is already registered")
    if not write_record_types(addresser.connector_type):
        raise RuntimeError(f"{addresser.connector_type!r} has no registered writer")
    _ADDRESSERS[addresser.connector_type] = addresser
    return addresser


def _load_addressers() -> None:
    # Imported for registration side effects.
    import backend.modules.ontology.source_writeback.address_records  # noqa: F401
    import backend.modules.ontology.source_writeback.address_sheets  # noqa: F401


def addresser_for(connector_type: str) -> RowAddresser:
    _load_addressers()
    addresser = _ADDRESSERS.get(connector_type)
    if addresser is not None:
        return addresser
    if write_record_types(connector_type):
        raise Unaddressable(
            f"{connector_type} connections can send or create records but cannot edit one "
            "synced record, so Lodge cannot write this value back."
        )
    raise Unaddressable(f"{connector_type} connections are read-only in Lodge.")


def row_addressable_connector_types() -> list[str]:
    _load_addressers()
    return sorted(_ADDRESSERS)


def text_value(value: Any) -> Any:
    """A synced cell value as a provider field takes it: scalars as they are."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


__all__ = [
    "CellWrite",
    "Conflict",
    "RowAddresser",
    "Unaddressable",
    "WriterCall",
    "addresser_for",
    "register_addresser",
    "row_addressable_connector_types",
    "text_value",
]
