"""Names of the ledger rows kept in ``ontology_entity_contributions``.

Source extractors write contributions whose ``source_asset_kind`` names the
asset they read (a document, a table). Edits made in Lodge itself have no such
asset, so their rows use two further kinds and address the edited entity:

``human_edit``
    What a person (or an agent acting for one) set by hand: a profile
    override, or the creation of a record.
``operation``
    What a governed operation wrote into the action layer, or created.

For both kinds ``source_asset_id`` and ``canonical_entity_id`` are the entity
the row is about. ``write_scope`` says which layer the row feeds and
``contribution_key`` names the field, so a later edit of the same field
replaces the row and the table keeps the latest value with its actor and time.
"""

from __future__ import annotations

HUMAN_EDIT = "human_edit"
OPERATION = "operation"
LEDGER_KINDS: tuple[str, ...] = (HUMAN_EDIT, OPERATION)

#: Layers a ledger row can feed, stored as the row's ``write_scope``.
SCOPE_PROFILE = "profile"
SCOPE_ACTION = "action"
SCOPE_CREATE = "create"

#: ``contribution_key`` of the single creation row of an entity.
CREATE_KEY = "create"

#: ``status`` of a ledger row. Source rows move extracted -> projected; a ledger
#: row is final the moment it is written.
LEDGER_STATUS = "ledgered"

PROPERTY_KEY_PREFIX = "property:"
FIELD_KEY_PREFIX = "field:"
#: Top-level override fields with their own row key.
OVERRIDE_FIELDS = ("display_name", "summary", "aliases")
#: Patch bookkeeping, carried on every row instead of having a row of its own.
PATCH_META_FIELDS = ("updated_by", "updated_at")

EXTRACTOR_PROFILE_EDIT = "profile_edit"
EXTRACTOR_ACTION_WRITE = "operation_writeback"
EXTRACTOR_ENTITY_CREATE = "entity_create"


def is_ledger_kind(source_asset_kind: str | None) -> bool:
    return source_asset_kind in LEDGER_KINDS


def source_kind_sql(column: str) -> str:
    """``column`` is a source kind (document, table, ...), not a ledger kind."""

    kinds = ", ".join(f"'{kind}'" for kind in LEDGER_KINDS)
    return f"{column} NOT IN ({kinds})"
