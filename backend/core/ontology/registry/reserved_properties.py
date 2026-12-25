"""The reserved-key guard for ontology property writes.

Property names beginning with ``__lodge_`` belong to Lodge itself: the database
uses them for internal values (a protected context summary, for example) and
refuses retired access-configuration keys outright. Nothing should reach that
namespace through a property write, whether from the manual-write API, an
extraction a document could steer, or a pipeline.

The guard lives at the registry writers rather than at the API boundary so it
covers every caller. Access is configured through access rules, never inside a
property bag.
"""

from __future__ import annotations

from typing import Any, Mapping

#: Property-name prefix reserved for Lodge's own values.
RESERVED_PROPERTY_PREFIX = "__lodge_"


def is_reserved_property(name: Any) -> bool:
    return str(name).startswith(RESERVED_PROPERTY_PREFIX)


class ReservedPropertyError(ValueError):
    """Raised when a property write tries to set a reserved key."""

    def __init__(self, key: str) -> None:
        super().__init__(
            f"{key!r} is reserved for Lodge and cannot be set through a property write."
        )
        self.key = key


def reject_reserved_properties(properties: Mapping[str, Any] | None) -> None:
    """Raise when ``properties`` carries a reserved key.

    Rejects rather than silently dropping: a caller that believed it was setting
    the key should learn it did not.
    """
    if not properties:
        return
    for key in properties:
        if is_reserved_property(key):
            raise ReservedPropertyError(str(key))


__all__ = [
    "RESERVED_PROPERTY_PREFIX",
    "ReservedPropertyError",
    "is_reserved_property",
    "reject_reserved_properties",
]
