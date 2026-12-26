"""How a mapping writes Lodge edits of its values back to their source rows.

Stored on the mapping (``TabularOntologyMapping.source_writeback``):

``conflict``
    What happens when the source cell changed after Lodge last read it.
    ``refuse`` (default): nothing is written anywhere and the person sees the
    source's current value beside theirs. ``lodge_wins``: the source cell is
    overwritten and the source's value is kept in the property's history.
``properties``
    Per property, optional: Lodge finds each property's source columns from
    lineage (``targets.py``). Declare them only to override that.

    ``sources``: the synced tables and columns the property's value is read
    from, ``[{"datatable_id": ..., "column": ...}]``. Lodge follows the
    record's stored row lineage down to rows of these tables.
    ``inverse_values``: Lodge value -> source value, for a transform that
    rewrites the value on its way in (``"Scoped": "Work Scoped"``).
    Without it the value is written as Lodge holds it, and only into cells
    that hold the value Lodge read.

An edit that cannot be written is refused: nothing a source syncs is changed
in Lodge only. A value the source leaves blank for a record, with no cell to
put it in (the record has no row there), is not the source's: Lodge keeps the
edit until the source gives a value. Settings stored before that rule may still name
``unwritable``; it is read and ignored.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, Literal, Mapping

from backend.core.calendar_dates import calendar_date_iso
from backend.core.utils.datetime import parse_iso_instant

CONFLICT_REFUSE: Final = "refuse"
CONFLICT_LODGE_WINS: Final = "lodge_wins"
CONFLICT_POLICIES = (CONFLICT_REFUSE, CONFLICT_LODGE_WINS)
#: Bounds that keep one mapping's settings a readable configuration.
MAX_PROPERTIES = 200
MAX_SOURCES_PER_PROPERTY = 50
MAX_INVERSE_VALUES = 500
MAX_TEXT = 1024
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


class SourceWritebackSettingsError(ValueError):
    """The settings cannot be stored as given; the message names the field."""


@dataclass(frozen=True)
class SourceColumn:
    """One synced table and column a property's value is read from."""

    datatable_id: uuid.UUID
    column: str


@dataclass(frozen=True)
class PropertyWriteback:
    """How one mapped property reaches its source cells."""

    sources: tuple[SourceColumn, ...] = ()
    inverse_values: Mapping[str, Any] = field(default_factory=dict)

    def lodge_value(self, source_value: Any) -> Any:
        """The Lodge form of a value read from the source (the declared map reversed)."""
        key = value_key(source_value)
        for lodge, source in self.inverse_values.items():
            if value_key(source) == key:
                return lodge
        return source_value

    def source_value(self, lodge_value: Any) -> tuple[bool, Any]:
        """``(True, value)`` to write for ``lodge_value``, or ``(False, None)``.

        Without a declared map the value is written as Lodge holds it. With
        one, a value the map does not name has no declared source form.
        """
        if not self.inverse_values:
            return True, lodge_value
        key = value_key(lodge_value)
        if key not in self.inverse_values:
            return False, None
        return True, self.inverse_values[key]


@dataclass(frozen=True)
class WritebackSettings:
    conflict: Literal["refuse", "lodge_wins"] = CONFLICT_REFUSE
    properties: Mapping[str, PropertyWriteback] = field(default_factory=dict)

    def for_property(self, name: str) -> PropertyWriteback:
        return self.properties.get(name) or PropertyWriteback()


def value_key(value: Any) -> str:
    """The text a value is matched by in an inverse map (``None`` is empty)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _instant(value: Any) -> datetime | None:
    """A timestamp's moment, reading one without a zone as UTC like the rest of the ontology."""
    if not isinstance(value, str) or not _TIMESTAMP.match(value.strip()):
        return None
    try:
        return parse_iso_instant(value.strip())
    except ValueError:
        return None


def same_value(left: Any, right: Any) -> bool:
    """Whether two cell values match as text, or are the same calendar date or time.

    Lodge stores ``2027-01-06T07:00:00+00:00`` for a source's ``2027-01-06 07:00:00``.
    """
    if value_key(left) == value_key(right):
        return True
    left_date = calendar_date_iso(left)
    if left_date is not None:
        return left_date == calendar_date_iso(right)
    left_time = _instant(left)
    return left_time is not None and left_time == _instant(right)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SourceWritebackSettingsError(f"{label} must be text.")
    if len(value) > MAX_TEXT:
        raise SourceWritebackSettingsError(f"{label} is longer than {MAX_TEXT} characters.")
    return value.strip()


def _scalar(value: Any, label: str) -> Any:
    if value is not None and not isinstance(value, (str, int, float, bool)):
        raise SourceWritebackSettingsError(f"{label} must be text, a number, or true/false.")
    if isinstance(value, str) and len(value) > MAX_TEXT:
        raise SourceWritebackSettingsError(f"{label} is longer than {MAX_TEXT} characters.")
    return value


def _sources(raw: Any, label: str) -> tuple[SourceColumn, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_SOURCES_PER_PROPERTY:
        raise SourceWritebackSettingsError(
            f"{label} must be a list of at most {MAX_SOURCES_PER_PROPERTY} source columns."
        )
    sources: list[SourceColumn] = []
    for index, item in enumerate(raw):
        where = f"{label}[{index}]"
        if not isinstance(item, dict) or set(item) != {"datatable_id", "column"}:
            raise SourceWritebackSettingsError(f"{where} must name datatable_id and column.")
        try:
            table_id = uuid.UUID(str(item["datatable_id"]))
        except ValueError as exc:
            raise SourceWritebackSettingsError(f"{where}.datatable_id is not an id.") from exc
        source = SourceColumn(table_id, _text(item["column"], f"{where}.column"))
        if any(existing.datatable_id == table_id for existing in sources):
            raise SourceWritebackSettingsError(
                f"{where} names a table already listed; one column per table."
            )
        sources.append(source)
    return tuple(sources)


def _inverse(raw: Any, label: str) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or len(raw) > MAX_INVERSE_VALUES:
        raise SourceWritebackSettingsError(
            f"{label} must map at most {MAX_INVERSE_VALUES} Lodge values to source values."
        )
    return {
        value_key(_text(key, f"{label} key")): _scalar(value, f"{label}[{key!r}]")
        for key, value in raw.items()
    }


def parse_settings(raw: Any) -> WritebackSettings:
    """Stored or submitted settings, validated. ``{}`` is every default."""
    if raw in (None, {}):
        return WritebackSettings()
    if not isinstance(raw, dict):
        raise SourceWritebackSettingsError("Write-back settings must be an object.")
    unknown = set(raw) - {"conflict", "unwritable", "properties"}
    if unknown:
        raise SourceWritebackSettingsError(
            f"Write-back settings do not accept {', '.join(sorted(unknown))}."
        )
    conflict = raw.get("conflict", CONFLICT_REFUSE)
    if conflict not in CONFLICT_POLICIES:
        raise SourceWritebackSettingsError("conflict must be refuse or lodge_wins.")
    raw_properties = raw.get("properties") or {}
    if not isinstance(raw_properties, dict) or len(raw_properties) > MAX_PROPERTIES:
        raise SourceWritebackSettingsError(
            f"properties must map at most {MAX_PROPERTIES} property names to settings."
        )
    properties: dict[str, PropertyWriteback] = {}
    for name, item in raw_properties.items():
        label = f"properties[{name!r}]"
        name = _text(name, "A property name")
        if not isinstance(item, dict) or not set(item) <= {"sources", "inverse_values"}:
            raise SourceWritebackSettingsError(f"{label} may only set sources and inverse_values.")
        properties[name] = PropertyWriteback(
            sources=_sources(item.get("sources"), f"{label}.sources"),
            inverse_values=_inverse(item.get("inverse_values"), f"{label}.inverse_values"),
        )
    return WritebackSettings(conflict=conflict, properties=properties)


def settings_payload(settings: WritebackSettings) -> dict[str, Any]:
    """The stored form of ``settings``: what ``parse_settings`` reads back."""
    return {
        "conflict": settings.conflict,
        "properties": {
            name: {
                "sources": [
                    {"datatable_id": str(source.datatable_id), "column": source.column}
                    for source in item.sources
                ],
                "inverse_values": dict(item.inverse_values),
            }
            for name, item in sorted(settings.properties.items())
        },
    }


__all__ = [
    "CONFLICT_LODGE_WINS",
    "CONFLICT_POLICIES",
    "CONFLICT_REFUSE",
    "PropertyWriteback",
    "SourceColumn",
    "SourceWritebackSettingsError",
    "WritebackSettings",
    "parse_settings",
    "settings_payload",
    "value_key",
]
