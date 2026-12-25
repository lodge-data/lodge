"""Relationship targets found by an identifier rather than by a target mapping's rows.

A relationship entry that names ``target_identifier_namespace`` links each source
row to the one live entity of ``target_entity_type`` that holds the row's value as
a valid identifier claim in that namespace, in the mapping's own project or in
``target_project_id``. Which mapping or source wrote the claim does not matter: a
team created by an all-history teams table is found by a roster table that never
mapped it. A value no live entity holds, or one that several hold, stays
unresolved; the run never creates a target.

The entry names exactly one source column (the value) and none of the
mapping-based keys (``target_mapping_id``, ``target_datatable_id``,
``target_identity_columns``, the join-table keys, ``unresolved_target_policy``).

The source column may hold record ids instead of identifier values. An entry
that names ``source_record_entity_type`` reads each cell as the id of a record of
that type, in the mapping's own project or in ``source_record_project_id``, and
uses the value that record claims in ``target_identifier_namespace`` (its own
claims, and its survivor's when it was merged). A cell that is not a record id,
names no readable record of the type, or a record that claims no value or
several different values there, stays unresolved with that reason.

An entry that sets ``row_requires_target`` gates the row itself. When a mapping
has such entries, a source row becomes a record only if at least one of them
links it to a target. A row none of them resolves writes no record, and a
record an earlier run wrote for it is cleaned up as stale. A log of calls and
emails becomes touchpoints only for the calls and emails that name a known
person, without matching names or values outside resolution.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

TARGET_IDENTIFIER_NAMESPACE_KEY = "target_identifier_namespace"
SOURCE_RECORD_TYPE_KEY = "source_record_entity_type"
SOURCE_RECORD_PROJECT_KEY = "source_record_project_id"
ROW_REQUIRES_TARGET_KEY = "row_requires_target"
#: The target identity key of an entry whose cells hold record ids.
SOURCE_RECORD_ID_COLUMN = "record_id"

#: Keys that select a target through a mapping's rows; an identifier entry has none.
MAPPING_TARGET_KEYS = (
    "target_mapping_id",
    "target_datatable_id",
    "target_identity_columns",
    "join_table_id",
    "join_source_columns",
    "join_target_columns",
)


def identifier_target_namespace(relationship: Mapping[str, Any]) -> str | None:
    """The claim namespace an entry resolves its targets by, or ``None``."""

    value = relationship.get(TARGET_IDENTIFIER_NAMESPACE_KEY)
    if value in (None, ""):
        return None
    return str(value)


def row_requires_target(relationship: Mapping[str, Any]) -> bool:
    """Whether a source row becomes a record only when this entry links it."""

    return relationship.get(ROW_REQUIRES_TARGET_KEY) is True


def source_record_type(relationship: Mapping[str, Any]) -> str | None:
    """The type of the records an entry's cells name by id, or ``None`` for values."""

    value = relationship.get(SOURCE_RECORD_TYPE_KEY)
    if value in (None, ""):
        return None
    return str(value)


def source_record_project(
    relationship: Mapping[str, Any], source_project_id: uuid.UUID
) -> uuid.UUID:
    """The project whose records an entry's cells name; the mapping's own by default."""

    raw = relationship.get(SOURCE_RECORD_PROJECT_KEY)
    if raw in (None, ""):
        return source_project_id
    try:
        return uuid.UUID(str(raw))
    except ValueError as exc:
        raise ValueError(f"{SOURCE_RECORD_PROJECT_KEY} {raw!r} is not a valid UUID.") from exc


def relationship_target_columns(relationship: Mapping[str, Any]) -> list[str]:
    """The keys of the target identity one source row names.

    A mapping target is named by its identity columns. An identifier target is
    named by its namespace, so an unresolved one reads ``{namespace: value}``,
    or ``{"record_id": id}`` when its cells hold record ids.
    """

    if source_record_type(relationship) is not None:
        return [SOURCE_RECORD_ID_COLUMN]
    namespace = identifier_target_namespace(relationship)
    if namespace is not None:
        return [namespace]
    return list(relationship["target_identity_columns"])


__all__ = [
    "MAPPING_TARGET_KEYS",
    "ROW_REQUIRES_TARGET_KEY",
    "SOURCE_RECORD_ID_COLUMN",
    "SOURCE_RECORD_PROJECT_KEY",
    "SOURCE_RECORD_TYPE_KEY",
    "TARGET_IDENTIFIER_NAMESPACE_KEY",
    "identifier_target_namespace",
    "relationship_target_columns",
    "row_requires_target",
    "source_record_project",
    "source_record_type",
]
